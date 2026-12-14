"""관심 평형별 실거래 요약과 가격선 알림."""
from __future__ import annotations

import datetime as dt
import sqlite3
import statistics
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class Watch:
    id: str
    label: str
    lawd_cd: str
    apt_names: List[str]
    area_min: float
    area_max: float
    apt_seqs: List[str] = field(default_factory=list)
    lines_manwon: List[int] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: Dict, default_lines: List[int]) -> "Watch":
        return cls(
            id=d["id"], label=d.get("label", d["id"]), lawd_cd=str(d["lawd_cd"]),
            apt_names=list(d.get("apt_names", [])), apt_seqs=list(d.get("apt_seqs", [])),
            area_min=float(d["area_min"]), area_max=float(d["area_max"]),
            lines_manwon=list(d.get("lines_manwon", default_lines)),
        )


def eok(manwon: Optional[float]) -> str:
    if manwon is None:
        return "-"
    return f"{manwon / 10000:.2f}억"


def watch_trades(conn: sqlite3.Connection, w: Watch, since: str) -> List[sqlite3.Row]:
    conds, params = [], []
    if w.apt_seqs:
        conds.append(f"apt_seq IN ({','.join('?' * len(w.apt_seqs))})")
        params += w.apt_seqs
    if w.apt_names:
        conds.append(f"apt_nm IN ({','.join('?' * len(w.apt_names))})")
        params += w.apt_names
    if not conds:
        return []
    sql = (f"SELECT * FROM trade WHERE lawd_cd=? AND ({' OR '.join(conds)})"
           " AND excl_area BETWEEN ? AND ? AND deal_date >= ? AND removed_at IS NULL"
           " ORDER BY deal_date DESC, price_manwon")
    return conn.execute(sql, [w.lawd_cd] + params + [w.area_min, w.area_max, since]).fetchall()


def valid(rows: List[sqlite3.Row]) -> List[sqlite3.Row]:
    """기준가 계산용: 해제·직거래 제외."""
    return [r for r in rows if not r["is_cancelled"] and not r["is_direct"]]


@dataclass
class WatchSummary:
    watch: Watch
    median_90: Optional[float]
    n_90: int
    median_180: Optional[float]
    n_180: int
    recent: List[sqlite3.Row]
    new_reports: List[sqlite3.Row]
    cancelled_90: int
    direct_90: int
    thin: bool


def summarize(conn: sqlite3.Connection, w: Watch, today: dt.date, min_trades: int) -> WatchSummary:
    d90 = (today - dt.timedelta(days=90)).isoformat()
    d180 = (today - dt.timedelta(days=180)).isoformat()
    rows180 = watch_trades(conn, w, d180)
    rows90 = [r for r in rows180 if r["deal_date"] >= d90]
    v90, v180 = valid(rows90), valid(rows180)
    med = lambda rs: statistics.median(r["price_manwon"] for r in rs) if rs else None  # noqa: E731
    new = [r for r in rows180 if r["first_seen"] == today.isoformat() and not r["first_seen_is_backfill"]]
    return WatchSummary(
        watch=w, median_90=med(v90), n_90=len(v90), median_180=med(v180), n_180=len(v180),
        recent=v180[:5], new_reports=new,
        cancelled_90=sum(1 for r in rows90 if r["is_cancelled"]),
        direct_90=sum(1 for r in rows90 if r["is_direct"]),
        thin=len(v90) < min_trades,
    )


def check_lines(conn: sqlite3.Connection, w: Watch, today: dt.date, lookback_days: int = 60) -> List[str]:
    """가격선 이하 실거래(해제·직거래 제외)가 새로 확인되면 알림. 같은 거래로는 한 번만.

    첫 수집(backfill)으로 들어온 과거 거래는 알림 없이 '이미 본 것'으로만 기록한다.
    """
    since = (today - dt.timedelta(days=lookback_days)).isoformat()
    fired = []
    for line in sorted(w.lines_manwon, reverse=True):
        rule_id = f"line_{line}"
        for r in valid(watch_trades(conn, w, since)):
            if r["price_manwon"] > line:
                continue
            detail = (f"{w.label}: {r['deal_date']} {r['floor']}층 {eok(r['price_manwon'])}"
                      f" ≤ {eok(line)} 선")
            with conn:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO alert_event (rule_id, watch_id, trade_id, fired_at, detail)"
                    " VALUES (?,?,?,?,?)", (rule_id, w.id, r["id"], today.isoformat(), detail))
            if cur.rowcount and not r["first_seen_is_backfill"]:
                fired.append(detail)
    return fired


def district_volume(conn: sqlite3.Connection, lawd_cd: str, months: List[str]) -> Dict[str, int]:
    out = {}
    for ym in months:
        out[ym] = conn.execute(
            "SELECT COUNT(*) FROM trade WHERE lawd_cd=? AND deal_ym=? AND is_cancelled=0"
            " AND removed_at IS NULL", (lawd_cd, ym)).fetchone()[0]
    return out


def recent_months(today: dt.date, n: int) -> List[str]:
    y, m = today.year, today.month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out


def render(summaries: List[WatchSummary], alerts: List[str],
           volumes: Dict[str, Dict[str, int]], district_names: Dict[str, str],
           today: dt.date) -> str:
    lines = [f"# 실거래 요약 {today.isoformat()}", ""]
    if alerts:
        lines += ["## 알림"] + [f"- {a}" for a in alerts] + [""]
    lines.append("## 관심 평형 (해제·직거래 제외, 계약일 기준)")
    for s in summaries:
        w = s.watch
        lines.append(f"### {w.label}  [{w.area_min:g}–{w.area_max:g}㎡]")
        lines.append(f"- 90일 중앙값 {eok(s.median_90)} (n={s.n_90})"
                     f" / 180일 중앙값 {eok(s.median_180)} (n={s.n_180})"
                     + ("  ⚠ 표본 부족: 180일 값을 같이 볼 것" if s.thin else ""))
        lines.append(f"- 최근 90일 해제 {s.cancelled_90}건, 직거래 {s.direct_90}건")
        if s.new_reports:
            lines.append("- 오늘 새로 신고된 거래:")
            for r in s.new_reports:
                tag = " [해제]" if r["is_cancelled"] else (" [직거래]" if r["is_direct"] else "")
                lines.append(f"  - {r['deal_date']} {r['floor']}층 {r['excl_area']}㎡ {eok(r['price_manwon'])}{tag}")
        if s.recent:
            lines.append("- 최근 거래: " + ", ".join(
                f"{r['deal_date'][5:]} {r['floor']}층 {eok(r['price_manwon'])}" for r in s.recent))
        if not s.n_180:
            lines.append("- 180일 내 거래 없음. 단지명/면적 범위가 맞는지 `names` 명령으로 확인할 것")
        lines.append("")
    if volumes:
        lines.append("## 구별 월간 거래량 (해제 제외, 최근 2개월은 신고 지연으로 미완)")
        for lawd, vol in volumes.items():
            cells = " · ".join(f"{ym[2:4]}.{ym[4:]} {n}" for ym, n in sorted(vol.items()))
            lines.append(f"- {district_names.get(lawd, lawd)}: {cells}")
    return "\n".join(lines) + "\n"
