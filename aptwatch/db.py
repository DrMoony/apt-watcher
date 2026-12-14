"""SQLite 저장소.

API에는 거래 고유 ID가 없다. 그래서 바뀌지 않는 필드로 자연키를 만들고,
같은 달을 매일 다시 받아서 비교한다.
- 새로 보이는 거래: first_seen = 오늘 (신고 시점의 근사치)
- 해제(cdealType=O)로 바뀐 거래: is_cancelled=1, cancel_seen = 오늘
- 응답에서 사라진 거래(정정·삭제): removed_at = 오늘. 지우지 않고 남긴다.
응답이 불완전하면(totalCount와 받은 건수 불일치) 사라짐 판정을 하지 않는다.
"""
from __future__ import annotations

import json
import datetime as dt
import sqlite3
import zlib
from collections import Counter
from typing import Dict, Iterable, List, Optional, Tuple

SCHEMA = """
CREATE TABLE IF NOT EXISTS trade (
    id               INTEGER PRIMARY KEY,
    lawd_cd          TEXT NOT NULL,
    deal_ym          TEXT NOT NULL,
    natural_key      TEXT NOT NULL,
    occurrence       INTEGER NOT NULL,
    apt_seq          TEXT,
    apt_nm           TEXT,
    umd_nm           TEXT,
    jibun            TEXT,
    apt_dong         TEXT,
    excl_area        REAL,
    floor            INTEGER,
    build_year       INTEGER,
    deal_date        TEXT NOT NULL,
    price_manwon     INTEGER NOT NULL,
    dealing_gbn      TEXT,
    is_direct        INTEGER NOT NULL DEFAULT 0,
    is_cancelled     INTEGER NOT NULL DEFAULT 0,
    cdeal_day        TEXT,
    rgst_date        TEXT,
    sler_gbn         TEXT,
    buyer_gbn        TEXT,
    agent_sgg        TEXT,
    first_seen       TEXT NOT NULL,
    first_seen_is_backfill INTEGER NOT NULL DEFAULT 0,
    last_seen        TEXT NOT NULL,
    cancel_seen      TEXT,
    removed_at       TEXT,
    raw_json         TEXT NOT NULL,
    UNIQUE (lawd_cd, deal_ym, natural_key, occurrence)
);
CREATE INDEX IF NOT EXISTS trade_apt ON trade (apt_nm, deal_date);
CREATE INDEX IF NOT EXISTS trade_seq ON trade (apt_seq, deal_date);

CREATE TABLE IF NOT EXISTS fetch_log (
    id          INTEGER PRIMARY KEY,
    lawd_cd     TEXT NOT NULL,
    deal_ym     TEXT NOT NULL,
    fetched_at  TEXT NOT NULL,
    status      TEXT NOT NULL,
    total_count INTEGER,
    received    INTEGER,
    new_rows    INTEGER,
    cancelled   INTEGER,
    removed     INTEGER,
    message     TEXT
);

CREATE TABLE IF NOT EXISTS raw_payload (
    id          INTEGER PRIMARY KEY,
    lawd_cd     TEXT NOT NULL,
    deal_ym     TEXT NOT NULL,
    page_no     INTEGER NOT NULL,
    fetched_at  TEXT NOT NULL,
    body_zlib   BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS reb_row (
    id          INTEGER PRIMARY KEY,
    svc         TEXT NOT NULL,
    row_hash    TEXT NOT NULL,
    first_seen  TEXT NOT NULL,
    raw_json    TEXT NOT NULL,
    UNIQUE (svc, row_hash)
);

CREATE TABLE IF NOT EXISTS favorite (
    complex_id  TEXT PRIMARY KEY,
    added_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alert_event (
    id          INTEGER PRIMARY KEY,
    rule_id     TEXT NOT NULL,
    watch_id    TEXT NOT NULL,
    trade_id    INTEGER NOT NULL,
    fired_at    TEXT NOT NULL,
    detail      TEXT,
    UNIQUE (rule_id, trade_id)
);
"""

# 바뀔 수 있는 필드(해제 여부, 등기일, 동 정보)는 자연키에서 뺀다.
KEY_FIELDS = ("apt_ident", "excl_area", "floor", "deal_date", "price_manwon")


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def parse_amount(text: str) -> int:
    """'  290,000' (만원) -> 290000"""
    digits = text.replace(",", "").strip()
    if not digits:
        raise ValueError("거래금액이 비어 있음")
    return int(digits)


def _int(text: str) -> Optional[int]:
    text = (text or "").strip()
    try:
        return int(text)
    except ValueError:
        return None


def _float(text: str) -> Optional[float]:
    text = (text or "").strip()
    try:
        return float(text)
    except ValueError:
        return None


def normalize(item: Dict[str, str]) -> Dict:
    year, month, day = _int(item.get("dealYear", "")), _int(item.get("dealMonth", "")), _int(item.get("dealDay", ""))
    if not (year and month and day):
        raise ValueError(f"계약일 누락: {item}")
    apt_seq = item.get("aptSeq", "").strip()
    apt_nm = item.get("aptNm", "").strip()
    dealing = item.get("dealingGbn", "").strip()
    row = {
        "apt_seq": apt_seq or None,
        "apt_nm": apt_nm,
        "umd_nm": item.get("umdNm", "").strip(),
        "jibun": item.get("jibun", "").strip(),
        "apt_dong": item.get("aptDong", "").strip() or None,
        "excl_area": _float(item.get("excluUseAr", "")),
        "floor": _int(item.get("floor", "")),
        "build_year": _int(item.get("buildYear", "")),
        "deal_date": f"{year:04d}-{month:02d}-{day:02d}",
        "price_manwon": parse_amount(item.get("dealAmount", "")),
        "dealing_gbn": dealing or None,
        "is_direct": 1 if dealing == "직거래" else 0,
        "is_cancelled": 1 if item.get("cdealType", "").strip().upper() == "O" else 0,
        "cdeal_day": item.get("cdealDay", "").strip() or None,
        "rgst_date": item.get("rgstDate", "").strip() or None,
        "sler_gbn": item.get("slerGbn", "").strip() or None,
        "buyer_gbn": item.get("buyerGbn", "").strip() or None,
        "agent_sgg": item.get("estateAgentSggNm", "").strip() or None,
        "raw_json": json.dumps(item, ensure_ascii=False, sort_keys=True),
    }
    row["apt_ident"] = apt_seq or f"{apt_nm}|{row['umd_nm']}|{row['jibun']}"
    return row


def natural_key(row: Dict) -> str:
    return "|".join(str(row[f]) for f in KEY_FIELDS)


def keyed_rows(items: Iterable[Dict[str, str]]) -> List[Tuple[str, int, Dict]]:
    """같은 자연키가 여러 번 나오면 occurrence 0,1,2...로 구분한다."""
    rows = [normalize(it) for it in items]
    rows.sort(key=lambda r: (natural_key(r), r["raw_json"]))
    seen: Counter = Counter()
    out = []
    for r in rows:
        k = natural_key(r)
        out.append((k, seen[k], r))
        seen[k] += 1
    return out


UPDATABLE = ("apt_dong", "is_cancelled", "cdeal_day", "rgst_date", "dealing_gbn",
             "is_direct", "sler_gbn", "buyer_gbn", "agent_sgg", "raw_json")


def sync_month(conn: sqlite3.Connection, lawd_cd: str, deal_ym: str,
               items: List[Dict[str, str]], total_count: int, today: str,
               raw_pages: Optional[List[bytes]] = None, lean: bool = False) -> Dict[str, int]:
    """한 달치 응답을 DB에 반영한다. 반환값은 집계."""
    complete = len(items) == total_count
    stats = {"received": len(items), "new": 0, "cancelled": 0, "removed": 0,
             "complete": int(complete)}
    with conn:
        first_pull = conn.execute(
            "SELECT 1 FROM fetch_log WHERE lawd_cd=? AND deal_ym=? AND status='ok' LIMIT 1",
            (lawd_cd, deal_ym)).fetchone() is None

        existing = {
            (r["natural_key"], r["occurrence"]): r
            for r in conn.execute(
                "SELECT * FROM trade WHERE lawd_cd=? AND deal_ym=?", (lawd_cd, deal_ym))
        }
        seen_keys = set()
        for key, occ, row in keyed_rows(items):
            if lean:
                row["raw_json"] = ""  # 과거 일괄 수집: 거래별 원문을 빼서 DB 크기를 줄인다
            seen_keys.add((key, occ))
            old = existing.get((key, occ))
            if old is None:
                conn.execute(
                    """INSERT INTO trade (lawd_cd, deal_ym, natural_key, occurrence, apt_seq, apt_nm,
                       umd_nm, jibun, apt_dong, excl_area, floor, build_year, deal_date, price_manwon,
                       dealing_gbn, is_direct, is_cancelled, cdeal_day, rgst_date, sler_gbn, buyer_gbn,
                       agent_sgg, first_seen, first_seen_is_backfill, last_seen, cancel_seen, raw_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (lawd_cd, deal_ym, key, occ, row["apt_seq"], row["apt_nm"], row["umd_nm"],
                     row["jibun"], row["apt_dong"], row["excl_area"], row["floor"], row["build_year"],
                     row["deal_date"], row["price_manwon"], row["dealing_gbn"], row["is_direct"],
                     row["is_cancelled"], row["cdeal_day"], row["rgst_date"], row["sler_gbn"],
                     row["buyer_gbn"], row["agent_sgg"], today, int(first_pull), today,
                     today if row["is_cancelled"] else None, row["raw_json"]))
                stats["new"] += 1
                continue
            newly_cancelled = row["is_cancelled"] and not old["is_cancelled"]
            sets = ", ".join(f"{c}=?" for c in UPDATABLE)
            conn.execute(
                f"UPDATE trade SET {sets}, last_seen=?, removed_at=NULL,"
                " cancel_seen=COALESCE(cancel_seen, ?) WHERE id=?",
                [row[c] for c in UPDATABLE] + [today, today if row["is_cancelled"] else None, old["id"]])
            if newly_cancelled:
                stats["cancelled"] += 1

        if complete:
            for k, old in existing.items():
                if k not in seen_keys and old["removed_at"] is None:
                    conn.execute("UPDATE trade SET removed_at=? WHERE id=?", (today, old["id"]))
                    stats["removed"] += 1

        for page_no, raw in enumerate(raw_pages or [], start=1):
            # 직전에 저장한 같은 페이지와 내용이 같으면 다시 저장하지 않는다 (매일 3개월 재수집으로 DB가 불어나는 것 방지)
            prev = conn.execute(
                "SELECT body_zlib FROM raw_payload WHERE lawd_cd=? AND deal_ym=? AND page_no=?"
                " ORDER BY id DESC LIMIT 1", (lawd_cd, deal_ym, page_no)).fetchone()
            if prev is not None and zlib.decompress(prev[0]) == raw:
                continue
            conn.execute(
                "INSERT INTO raw_payload (lawd_cd, deal_ym, page_no, fetched_at, body_zlib)"
                " VALUES (?,?,?,?,?)", (lawd_cd, deal_ym, page_no, today, zlib.compress(raw)))

        conn.execute(
            "INSERT INTO fetch_log (lawd_cd, deal_ym, fetched_at, status, total_count, received,"
            " new_rows, cancelled, removed, message) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (lawd_cd, deal_ym, today, "ok" if complete else "incomplete", total_count,
             len(items), stats["new"], stats["cancelled"], stats["removed"], None))
    return stats


def prune_raw(conn: sqlite3.Connection, keep_days: int, today: str) -> int:
    """keep_days보다 오래된 원본 응답을 지운다. 각 (구, 연월, 페이지)의 가장 최근 것은 남긴다."""
    cutoff = (dt.date.fromisoformat(today) - dt.timedelta(days=keep_days)).isoformat()
    with conn:
        cur = conn.execute(
            "DELETE FROM raw_payload WHERE fetched_at < ? AND id NOT IN"
            " (SELECT MAX(id) FROM raw_payload GROUP BY lawd_cd, deal_ym, page_no)", (cutoff,))
    return cur.rowcount


def save_reb_rows(conn: sqlite3.Connection, svc: str, rows: List[Dict], today: str) -> int:
    """부동산원 통계 행을 원본 그대로 저장한다. 이미 있는 행은 건너뛴다."""
    import hashlib
    new = 0
    with conn:
        for r in rows:
            raw = json.dumps(r, ensure_ascii=False, sort_keys=True)
            h = hashlib.sha1(raw.encode("utf-8")).hexdigest()
            cur = conn.execute("INSERT OR IGNORE INTO reb_row (svc, row_hash, first_seen, raw_json) VALUES (?,?,?,?)",
                               (svc, h, today, raw))
            new += cur.rowcount
    return new


def reb_rows(conn: sqlite3.Connection, svc: str) -> List[Dict]:
    return [json.loads(r[0]) for r in conn.execute("SELECT raw_json FROM reb_row WHERE svc=? ORDER BY id", (svc,))]


def log_failure(conn: sqlite3.Connection, lawd_cd: str, deal_ym: str, today: str, message: str) -> None:
    with conn:
        conn.execute(
            "INSERT INTO fetch_log (lawd_cd, deal_ym, fetched_at, status, message) VALUES (?,?,?,?,?)",
            (lawd_cd, deal_ym, today, "error", message[:500]))


def favorites(conn: sqlite3.Connection) -> List[str]:
    return [r[0] for r in conn.execute("SELECT complex_id FROM favorite ORDER BY added_at, complex_id")]


def set_favorite(conn: sqlite3.Connection, complex_id: str, on: bool, now: str) -> None:
    with conn:
        if on:
            conn.execute("INSERT OR IGNORE INTO favorite (complex_id, added_at) VALUES (?, ?)", (complex_id, now))
        else:
            conn.execute("DELETE FROM favorite WHERE complex_id=?", (complex_id,))
