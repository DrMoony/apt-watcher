"""대시보드: SQLite를 읽어 JSON을 만들고, web/index.html과 함께 내보낸다.

- serve: 로컬 HTTP 서버 (기본 127.0.0.1). GET /api/dashboard, POST /api/favorites
- export: 데이터를 박아 넣은 HTML 한 파일. 서버 없이 열며, 즐겨찾기는 보기만 된다.
즐겨찾기 저장 외에는 DB를 바꾸지 않는다 (가격선 알림 판정은 report/daily가 한다).
"""
from __future__ import annotations

import datetime as dt
import json
import shutil
import sqlite3
import statistics
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional

from . import asks, db, macro, places, reb, report

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
APP_DIR = WEB_DIR / "app"    # manifest·아이콘·서비스워커. index.html과 같은 폴더에 놓여야 한다
HISTORY_MONTHS = 24          # 구별 거래량 막대 개수
HISTORY_FROM = "201801"      # 단지 차트를 그릴 수 있는 가장 이른 달 (config history_from)
DATA_PLACEHOLDER = "/*__APTWATCH_DATA__*/null"


def _iso_day(s: Optional[str]) -> Optional[str]:
    """API 날짜 '26.11.25'·'2026.11.25'·'20261125' → '2026-11-25'. 모르는 모양은 그대로 둔다."""
    if not s:
        return None
    digits = "".join(ch for ch in s if ch.isdigit())
    if len(digits) == 6:
        digits = "20" + digits
    if len(digits) == 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:]}"
    return s


def _month_span(start: str, end: str) -> List[str]:
    out, ym = [], start
    while ym <= end:
        out.append(ym)
        ym = _ym_add(ym, 1)
    return out


def _median(values: List[int]) -> Optional[float]:
    return statistics.median(values) if values else None


def _ym_add(ym: str, delta: int) -> str:
    y, m = int(ym[:4]), int(ym[4:])
    idx = y * 12 + (m - 1) + delta
    return f"{idx // 12:04d}{idx % 12 + 1:02d}"


def watch_block(conn: sqlite3.Connection, w: report.Watch, today: dt.date,
                min_trades: int, months: List[str], ask_series: Optional[List[Dict]] = None) -> Dict:
    since = f"{months[0][:4]}-{months[0][4:]}-01"
    rows = report.watch_trades(conn, w, since)
    suspects = report.duplicate_suspects(rows)
    good = report.usable(rows, suspects)
    d90 = (today - dt.timedelta(days=90)).isoformat()
    d180 = (today - dt.timedelta(days=180)).isoformat()
    last90 = [r["price_manwon"] for r in good if r["deal_date"] >= d90]
    prev90 = [r["price_manwon"] for r in good if d180 <= r["deal_date"] < d90]
    by_month: Dict[str, List[int]] = {}
    for r in good:
        by_month.setdefault(r["deal_date"][:7].replace("-", ""), []).append(r["price_manwon"])
    monthly = []
    for ym in months:
        window = [p for k in (_ym_add(ym, -2), _ym_add(ym, -1), ym) for p in by_month.get(k, [])]
        monthly.append({"ym": ym, "n": len(by_month.get(ym, [])),
                        "median": _median(by_month.get(ym, [])),
                        "rolling3": _median(window) if len(window) >= 2 else None})
    trades = [{
        "date": r["deal_date"], "price": r["price_manwon"], "floor": r["floor"],
        "area": r["excl_area"], "dong": r["apt_dong"], "cancelled": bool(r["is_cancelled"]),
        "direct": bool(r["is_direct"]), "suspect": suspects.get(r["id"]),
        "firstSeen": r["first_seen"], "backfill": bool(r["first_seen_is_backfill"]),
        "rgst": _iso_day(r["rgst_date"]), "cancelDay": _iso_day(r["cdeal_day"]),
    } for r in rows]
    return {
        "id": w.id, "label": w.label, "type": w.area_type, "areaLabel": w.area_label or f"{w.area_type}㎡", "areaMin": w.area_min, "areaMax": w.area_max,
        "lines": sorted(w.lines_manwon, reverse=True),
        "configured": bool(w.apt_names or w.apt_seqs),
        "median90": _median(last90), "n90": len(last90),
        "medianPrev90": _median(prev90), "nPrev90": len(prev90),
        "thin": len(last90) < min_trades,
        "trades": trades, "monthly": monthly, "asks": ask_series or [],
    }


def _town(p: Optional[Dict]) -> Optional[Dict]:
    if not p:
        return None
    keep = ("name", "walk", "min", "crossings", "tmap", "tmap_refused", "basis", "route_date", "gender", "type")
    # TMAP refused the walk (route_points): only the straight distance is shown.
    school = lambda v: {f: v[f] for f in keep + (("air",) if v.get("tmap_refused") else ()) if f in v}
    out = {"lat": p["lat"], "lon": p["lon"],
           "schools": {k: school(v) for k, v in p.get("schools", {}).items()}}
    if p.get("academies"):
        out["academies"] = p["academies"]
    pick_keep = ("id", "name", "air", "gender", "type", "sub", "basis", "tmap", "tmap_refused")
    trim = lambda group: {who: {f: s[f] for f in pick_keep if f in s} for who, s in group.items()}
    if p.get("gender_schools"):
        out["gender_schools"] = {level: trim(g) for level, g in p["gender_schools"].items()}
    if p.get("apply_schools"):
        out["apply_schools"] = {kind: trim(g) for kind, g in p["apply_schools"].items()}
    if p.get("school_zones"):
        keep_zone = ("status", "multiple", "split", "boundary", "scope", "zones", "source", "checked", "route_pending")
        out["school_zones"] = {
            level: {**{k: row[k] for k in keep_zone if k in row},
                    "candidates": [{"id": s["id"], "name": s["name"]} for s in row.get("candidates", [])]}
            for level, row in p["school_zones"].items()}
    return out


def build_dashboard(conn: sqlite3.Connection, cfg: Dict, today: dt.date) -> Dict:
    # 차트 기간: history_from과 DB에 있는 가장 이른 달 중 늦은 쪽부터 이번 달까지
    first = conn.execute("SELECT MIN(deal_ym) FROM trade").fetchone()[0] or today.strftime("%Y%m")
    start = max(str(cfg.get("history_from", HISTORY_FROM)), first)
    months = _month_span(min(start, _ym_add(today.strftime("%Y%m"), -(HISTORY_MONTHS - 1))), today.strftime("%Y%m"))
    vol_months = months[-HISTORY_MONTHS:]
    min_trades = cfg.get("min_trades", 3)
    push_cfg = cfg.get("push") or {}
    favs = db.favorites(conn)
    town = places.load().get("complexes", {})

    asks_root = Path(cfg.get("asks_dir") or (Path(__file__).resolve().parent.parent / "asks"))
    snaps = asks.load_snapshots(asks_root)
    cfg_complexes = asks.with_ids(cfg.get("complexes", []), asks_root)
    cfg_by_id = {c["id"]: c for c in cfg_complexes}

    complexes: List[Dict] = []
    by_id: Dict[str, Dict] = {}
    for w in report.load_watches(cfg):
        c = by_id.get(w.complex_id)
        if c is None:
            settings = cfg_by_id.get(w.complex_id) or {}
            naver_id = next((str(n) for n in settings.get("naver_ids", [])
                             if str(n).isascii() and str(n).isdigit()), None)
            c = {"id": w.complex_id, "label": w.complex_label, "region": w.region or "기타",
                 "favorite": w.complex_id in favs, "watches": [],
                 "naverId": naver_id, "lawd": str(w.lawd_cd),
                 # KB 단지 번호. 시세는 저장하지 않고, 보는 사람의 브라우저가 펼칠 때 KB에서 직접 받는다.
                 "kbId": settings.get("kb_id"),
                 # 걸어서 가는 학교 거리와 지도 링크용 위치 (places/neighborhood.json)
                 "places": _town(town.get(w.complex_id))}
            by_id[w.complex_id] = c
            complexes.append(c)
        series = asks.watch_series(snaps, cfg_by_id.get(w.complex_id), w)
        c["watches"].append(watch_block(conn, w, today, min_trades, months, series))
    regions: List[str] = []
    for c in complexes:
        if c["region"] not in regions:
            regions.append(c["region"])
    # 지역 안에서의 순번 = 색 슬롯. 즐겨찾기나 필터가 바뀌어도 단지 색은 그대로다.
    for r in regions:
        for i, c in enumerate([c for c in complexes if c["region"] == r]):
            c["slot"] = i

    last = conn.execute("SELECT MAX(fetched_at) FROM fetch_log WHERE lawd_cd != 'reb'").fetchone()[0]
    fetch = {"lastRun": last, "ok": 0, "incomplete": 0, "error": 0, "lastError": None}
    if last:
        for r in conn.execute("SELECT status, COUNT(*) n FROM fetch_log WHERE fetched_at=? AND lawd_cd != 'reb' GROUP BY status", (last,)):
            fetch[r["status"]] = r["n"]
        err = conn.execute("SELECT message FROM fetch_log WHERE fetched_at=? AND status='error' AND lawd_cd != 'reb'"
                           " ORDER BY id DESC LIMIT 1", (last,)).fetchone()
        fetch["lastError"] = err["message"] if err else None
    total = conn.execute("SELECT COUNT(*) FROM trade").fetchone()[0]

    alerts = [dict(r) for r in conn.execute(
        "SELECT a.fired_at firedAt, a.watch_id watchId, a.detail FROM alert_event a"
        " JOIN trade t ON t.id = a.trade_id WHERE t.first_seen_is_backfill = 0"
        " ORDER BY a.fired_at DESC, a.id DESC LIMIT 30")]

    districts = [{"lawd": str(d["lawd_cd"]), "name": d.get("name", str(d["lawd_cd"]))}
                 for d in cfg.get("districts", [])]
    volume = {d["lawd"]: [report.district_volume(conn, d["lawd"], [ym])[ym] for ym in vol_months]
              for d in districts}

    return {
        "today": today.isoformat(), "generatedAt": dt.datetime.now().isoformat(timespec="minutes"),
        "totalTrades": total, "fetch": fetch, "alerts": alerts,
        "regions": regions, "complexes": complexes,
        "months": months,
        "volume": {"months": vol_months, "districts": districts, "counts": volume,
                   "incompleteFrom": vol_months[-2]},
        "supply": supply_block(conn, cfg, today),
        # 추가 지표는 {label, unit, points: [[YYYY-MM-DD, 숫자], ...]} 형태로 넣는다.
        "macro": [],
        "sp500": macro.build(today, complexes),
        "asksUnmatched": asks.unmatched(snaps, cfg_complexes)[-10:],
        # 알림 서버 주소와 공개키. 비어 있으면 화면에서 알림을 켤 수 없고 나머지는 그대로 동작한다.
        "push": {k: push_cfg[k] for k in ("api", "key")} if push_cfg.get("api") and push_cfg.get("key") else None,
    }


def supply_block(conn: sqlite3.Connection, cfg: Dict, today: dt.date) -> Dict:
    """부동산원 주간 매매수급지수 (최근 3년)."""
    regions = cfg.get("supply_regions", [])
    last = conn.execute("SELECT fetched_at, status, message FROM fetch_log WHERE lawd_cd='reb'"
                        " ORDER BY id DESC LIMIT 1").fetchone()
    status = {"lastRun": last["fetched_at"], "ok": last["status"] == "ok", "error": last["message"]} if last else None
    rows = db.reb_rows(conn, "supply")
    since = (today - dt.timedelta(days=3 * 365)).isoformat()
    data, info = reb.series(rows, regions, since)
    return {"regions": regions, "series": {k: [[d, v] for d, v in pts] for k, pts in data.items()},
            "status": status, "info": info}


def html_template() -> str:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    vendor = WEB_DIR / "vendor" / "leaflet"
    css = (vendor / "leaflet.css").read_text(encoding="utf-8")
    script = (vendor / "leaflet.js").read_text(encoding="utf-8").replace("</script", "<\\/script")
    script += "\n/*\n" + (vendor / "LICENSE").read_text(encoding="utf-8") + "\n*/\n"
    return html.replace("/*__LEAFLET_CSS__*/", css, 1).replace("/*__LEAFLET_JS__*/", script, 1)


def write_app_files(site: Path, data: Dict) -> None:
    for f in sorted(APP_DIR.iterdir()):
        if f.is_file() and not f.name.startswith("."):
            shutil.copyfile(f, site / f.name)
    # 앱을 오래 열어 둔 사람이 새 화면이 나왔는지 가볍게 확인하는 파일
    (site / "version.json").write_text(json.dumps({"generatedAt": data["generatedAt"]}), encoding="utf-8")


def render_html(data: Dict) -> str:
    html = html_template()
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return html.replace(DATA_PLACEHOLDER, payload, 1)


def make_handler(open_conn, cfg: Dict):
    known = {c["id"] for c in cfg.get("complexes", [])} | {w["id"] for w in cfg.get("watch", [])}

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                self._send(200, html_template().encode("utf-8"), "text/html; charset=utf-8")
            elif path == "/api/dashboard":
                conn = open_conn()
                try:
                    data = build_dashboard(conn, cfg, dt.date.today())
                finally:
                    conn.close()
                self._json(200, data)
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):  # noqa: N802
            if self.path.split("?", 1)[0] != "/api/favorites":
                return self._send(404, b"not found", "text/plain")
            # 다른 사이트가 브라우저를 통해 몰래 보내는 요청(CSRF)을 막는다. 사용자 정의 헤더는
            # 다른 출처에서 보내려면 CORS 사전 요청이 필요한데, 이 서버는 그것을 허용하지 않는다.
            # (Tailscale 같은 프록시가 Host를 바꿔도 동작하도록 Origin 비교 대신 이 방식을 쓴다)
            if self.headers.get("X-Aptwatch") != "1":
                return self._json(403, {"error": "missing header"})
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 4096)
                body = json.loads(self.rfile.read(length) or b"{}")
                cid, on = str(body["complexId"]), bool(body["on"])
            except (ValueError, KeyError, TypeError):
                return self._json(400, {"error": "bad request"})
            if cid not in known:
                return self._json(404, {"error": "unknown complex"})
            conn = open_conn()
            try:
                db.set_favorite(conn, cid, on, dt.datetime.now().isoformat(timespec="seconds"))
                favs = db.favorites(conn)
            finally:
                conn.close()
            self._json(200, {"favorites": favs})

        def log_message(self, fmt, *args):  # 접속 로그는 남기지 않는다
            pass

    return Handler


def serve(open_conn, cfg: Dict, host: str, port: int) -> None:
    server = ThreadingHTTPServer((host, port), make_handler(open_conn, cfg))
    shown = "localhost" if host in ("127.0.0.1", "0.0.0.0") else host
    print(f"대시보드: http://{shown}:{port}  (종료: Ctrl+C)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
