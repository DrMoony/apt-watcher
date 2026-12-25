"""아침 알림에 실을 "바뀐 일" 목록을 만들고 구독 서버(push/worker.js)로 넘긴다.

누가 구독했는지는 여기서 알 수 없다. 모든 관심 단지의 바뀐 일을 넘기면, 서버가 구독자의 즐겨찾기와
설정에 맞는 것만 골라 하루 한 번 한 건으로 보낸다. 목록에는 대시보드에 이미 공개된 값만 들어간다.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
import urllib.request
from typing import Dict, List, Optional

LOOKBACK_DAYS = 3  # 어느 날 발송이 통째로 실패해도 다음 날 이어서 보낸다. 같은 일은 id로 한 번만 나간다
MAX_PAGES = 200


def won(manwon: float) -> str:
    big, small = divmod(int(round(manwon)), 10000)
    return " ".join([f"{big:,}억"] * bool(big) + [f"{small:,}만원"] * bool(small or not big))


def _id(*parts) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:16]


def _ask_drop(w: Dict, today: dt.date) -> Optional[Dict]:
    """화면과 같은 규칙: 바로 전날 기록과만 비교하고, 덜 읽힌 날은 비교하지 않는다."""
    rows = w.get("asks") or []
    if len(rows) < 2:
        return None
    now, old = rows[-1], rows[-2]
    day = dt.date.fromisoformat(now["date"])
    if not 0 <= (today - day).days <= 1 or old["date"] != (day - dt.timedelta(days=1)).isoformat():
        return None
    if now.get("partial") or old.get("partial") or now["rawCount"] < old["rawCount"] / 2:
        return None
    if now.get("min") is None or old.get("min") is None or now["min"] >= old["min"]:
        return None
    return {"kind": "ask", "id": _id("ask", w["id"], now["date"]), "date": now["date"], "drop": old["min"] - now["min"],
            "text": f"{w['label']} 최저 호가가 {won(old['min'] - now['min'])} 내려 {won(now['min'])}"}


def build_events(conn: sqlite3.Connection, dashboard: Dict, today: dt.date) -> List[Dict]:
    since = (today - dt.timedelta(days=LOOKBACK_DAYS - 1)).isoformat()
    watches = {w["id"]: (c, w) for c in dashboard["complexes"] for w in c["watches"]}
    out: Dict[str, Dict] = {}
    trade_key = lambda wid, day, price, floor, area: _id("trade", wid, day, price, floor, area)  # noqa: E731
    for wid, (c, w) in watches.items():
        for t in w["trades"]:
            # 나중에 붙는 동 정보는 id에 넣지 않는다. 같은 거래가 다시 새 일로 잡히지 않게
            if t["backfill"] or t["cancelled"] or t["suspect"] or not since <= t["firstSeen"] <= today.isoformat():
                continue
            key = trade_key(wid, t["date"], t["price"], t["floor"], t["area"])
            floor = f" ({t['floor']}층{', 직거래' if t['direct'] else ''})" if t["floor"] is not None else ""
            out[key] = {"kind": "trade", "id": key, "date": t["firstSeen"], "complex": c["id"], "watch": wid,
                        "label": c["label"], "text": f"{w['label']} 새 실거래 {won(t['price'])}{floor}"}
        drop = _ask_drop(w, today)
        if drop:
            out[drop["id"]] = {**drop, "complex": c["id"], "watch": wid, "label": c["label"]}
    for r in conn.execute(
            "SELECT a.rule_id, a.watch_id, a.fired_at, t.deal_date, t.price_manwon, t.floor, t.excl_area FROM alert_event a"
            " JOIN trade t ON t.id = a.trade_id WHERE t.first_seen_is_backfill = 0 AND t.is_cancelled = 0"
            " AND t.removed_at IS NULL AND a.fired_at BETWEEN ? AND ?", (since, today.isoformat())):
        if r["watch_id"] not in watches:
            continue
        c, w = watches[r["watch_id"]]
        line = int(r["rule_id"].rsplit("_", 1)[1])
        # 새 실거래와 같은 거래면 한 줄로 합친다. 두 선을 한 번에 지나면 낮은 선을 적는다
        key = trade_key(w["id"], r["deal_date"], r["price_manwon"], r["floor"], r["excl_area"])
        line = min(line, out.get(key, {}).get("line", line))
        floor = f" ({r['floor']}층)" if r["floor"] is not None else ""
        out[key] = {"kind": out.get(key, {}).get("kind", "line"), "id": key, "date": out.get(key, {}).get("date", r["fired_at"]),
                    "complex": c["id"], "watch": w["id"], "label": c["label"], "line": line,
                    "text": f"{w['label']} {won(line)} 아래로 거래 {won(r['price_manwon'])}{floor}"}
    rank = lambda e: (0 if "line" in e else 1 if e["kind"] == "ask" else 2, -e.get("drop", 0), e["text"])  # noqa: E731
    return [{k: v for k, v in e.items() if k != "drop"} for e in sorted(out.values(), key=rank)]


def send(api: str, key: str, payload: Dict, opener=urllib.request.urlopen) -> Dict:
    """서버가 한 번에 몇 명씩만 보내므로 끝날 때까지 이어서 부른다. 같은 날 다시 불러도 두 번 나가지 않는다."""
    if not api.startswith(("https://", "http://127.0.0.1:", "http://localhost:")):
        raise ValueError("알림 서버 주소는 https여야 합니다")
    total: Dict[str, int] = {"sent": 0, "skipped": 0, "removed": 0, "failed": 0}
    cursor = ""
    for _ in range(MAX_PAGES):
        req = urllib.request.Request(
            api.rstrip("/") + "/send", data=json.dumps({**payload, "cursor": cursor}, ensure_ascii=False).encode("utf-8"),
            method="POST", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "aptwatch"})
        with opener(req, timeout=60) as res:
            r = json.loads(res.read().decode("utf-8"))
        for k in total:
            total[k] += int(r.get(k, 0))
        cursor = r.get("next") or ""
        if not cursor:
            return total
    raise RuntimeError("알림 서버가 끝을 알려 주지 않습니다")
