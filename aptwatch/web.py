"""대시보드: SQLite를 읽어 JSON을 만들고, web/index.html과 함께 내보낸다.

- serve: 로컬 HTTP 서버 (기본 127.0.0.1). /api/dashboard 가 JSON을 준다.
- export: 데이터를 박아 넣은 HTML 한 파일을 만든다. 서버 없이 더블클릭으로 연다.
읽기 전용이며 DB를 바꾸지 않는다 (가격선 알림 판정은 report/daily가 한다).
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import statistics
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional

from . import report

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
HISTORY_MONTHS = 24
DATA_PLACEHOLDER = "/*__APTWATCH_DATA__*/null"


def _median(values: List[int]) -> Optional[float]:
    return statistics.median(values) if values else None


def _ym_add(ym: str, delta: int) -> str:
    y, m = int(ym[:4]), int(ym[4:])
    idx = y * 12 + (m - 1) + delta
    return f"{idx // 12:04d}{idx % 12 + 1:02d}"


def watch_block(conn: sqlite3.Connection, w: report.Watch, today: dt.date,
                min_trades: int, months: List[str]) -> Dict:
    since = f"{months[0][:4]}-{months[0][4:]}-01"
    rows = report.watch_trades(conn, w, since)
    d90 = (today - dt.timedelta(days=90)).isoformat()
    d180 = (today - dt.timedelta(days=180)).isoformat()
    valid = report.valid(rows)
    last90 = [r["price_manwon"] for r in valid if r["deal_date"] >= d90]
    prev90 = [r["price_manwon"] for r in valid if d180 <= r["deal_date"] < d90]
    by_month: Dict[str, List[int]] = {}
    for r in valid:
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
        "direct": bool(r["is_direct"]), "firstSeen": r["first_seen"],
        "backfill": bool(r["first_seen_is_backfill"]),
    } for r in rows]
    return {
        "id": w.id, "label": w.label, "areaMin": w.area_min, "areaMax": w.area_max,
        "lines": sorted(w.lines_manwon, reverse=True),
        "median90": _median(last90), "n90": len(last90),
        "medianPrev90": _median(prev90), "nPrev90": len(prev90),
        "thin": len(last90) < min_trades,
        "trades": trades, "monthly": monthly,
    }


def build_dashboard(conn: sqlite3.Connection, cfg: Dict, today: dt.date) -> Dict:
    months = list(reversed(report.recent_months(today, HISTORY_MONTHS)))
    min_trades = cfg.get("min_trades", 3)
    default_lines = cfg.get("lines_manwon", [])
    watches = [report.Watch.from_dict(w, default_lines) for w in cfg.get("watch", [])]

    last = conn.execute("SELECT MAX(fetched_at) FROM fetch_log").fetchone()[0]
    fetch = {"lastRun": last, "ok": 0, "incomplete": 0, "error": 0, "lastError": None}
    if last:
        for r in conn.execute("SELECT status, COUNT(*) n FROM fetch_log WHERE fetched_at=? GROUP BY status", (last,)):
            fetch[r["status"]] = r["n"]
        err = conn.execute("SELECT message FROM fetch_log WHERE fetched_at=? AND status='error'"
                           " ORDER BY id DESC LIMIT 1", (last,)).fetchone()
        fetch["lastError"] = err["message"] if err else None
    total = conn.execute("SELECT COUNT(*) FROM trade").fetchone()[0]

    alerts = [dict(r) for r in conn.execute(
        "SELECT a.fired_at firedAt, a.watch_id watchId, a.detail FROM alert_event a"
        " JOIN trade t ON t.id = a.trade_id WHERE t.first_seen_is_backfill = 0"
        " ORDER BY a.fired_at DESC, a.id DESC LIMIT 20")]

    districts = [{"lawd": str(d["lawd_cd"]), "name": d.get("name", str(d["lawd_cd"]))}
                 for d in cfg.get("districts", [])]
    volume = {d["lawd"]: [report.district_volume(conn, d["lawd"], [ym])[ym] for ym in months]
              for d in districts}

    return {
        "today": today.isoformat(), "generatedAt": dt.datetime.now().isoformat(timespec="minutes"),
        "totalTrades": total, "fetch": fetch, "alerts": alerts,
        "watches": [watch_block(conn, w, today, min_trades, months) for w in watches],
        "volume": {"months": months, "districts": districts, "counts": volume,
                   "incompleteFrom": months[-2]},
    }


def render_html(data: Dict) -> str:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return html.replace(DATA_PLACEHOLDER, payload, 1)


def make_handler(open_conn, cfg: Dict):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                body = (WEB_DIR / "index.html").read_bytes()
                self._send(200, body, "text/html; charset=utf-8")
            elif path == "/api/dashboard":
                conn = open_conn()
                try:
                    data = build_dashboard(conn, cfg, dt.date.today())
                finally:
                    conn.close()
                self._send(200, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")
            else:
                self._send(404, b"not found", "text/plain")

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
