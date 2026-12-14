"""관심 평형별 실거래 요약, 중복 의심 판정, 가격선 알림."""
from __future__ import annotations

import datetime as dt
import re
import sqlite3
import statistics
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

# 평형 이름 → 전용면적 범위(㎡). 84㎡ 타입은 실제로 84.xx, 59㎡ 타입은 59.xx로 신고된다.
AREA_TYPES = {"84": (83.5, 86.0), "59": (58.5, 61.0)}


def norm_name(name: str) -> str:
    """단지명 비교용: 공백·가운뎃점·괄호 등을 지운다 ('미사역 파라곤' == '미사역파라곤')."""
    return re.sub(r"[\s·.\-()（）]", "", name or "")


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
    complex_id: str = ""
    complex_label: str = ""
    region: str = ""
    area_type: str = ""
    area_label: str = ""

    @classmethod
    def from_dict(cls, d: Dict, default_lines: List[int]) -> "Watch":
        return cls(
            id=d["id"], label=d.get("label", d["id"]), lawd_cd=str(d["lawd_cd"]),
            apt_names=list(d.get("apt_names", [])), apt_seqs=list(d.get("apt_seqs", [])),
            area_min=float(d["area_min"]), area_max=float(d["area_max"]),
            lines_manwon=list(d.get("lines_manwon", default_lines)),
            complex_id=d.get("complex_id", d["id"]), complex_label=d.get("complex_label", d.get("label", d["id"])),
            region=d.get("region", ""), area_type=d.get("area_type", ""),
        )


def load_watches(cfg: Dict) -> List[Watch]:
    """config의 complexes(단지 × 평형)를 펼친다. 예전 형식의 watch 목록도 받는다."""
    default_lines = cfg.get("lines_manwon", [])
    out: List[Watch] = []
    for c in cfg.get("complexes", []):
        # areas: 84·59㎡가 없는 단지(구축·대형 평형)는 평형 구간과 표시 이름을 단지별로 정한다.
        # 키 "84"는 주력(중형) 평형, "59"는 소형 평형 자리로 쓴다.
        areas = c.get("areas", {})
        for t in c.get("types", list(areas) or ["84", "59"]):
            band = areas.get(str(t))
            if band:
                lo, hi = float(band["min"]), float(band["max"])
                alabel = band.get("label", f"{t}㎡")
            else:
                lo, hi = AREA_TYPES[str(t)]
                alabel = f"{t}㎡"
            out.append(Watch(
                id=f"{c['id']}-{t}", label=f"{c['label']} {alabel}", lawd_cd=str(c["lawd_cd"]),
                apt_names=list(c.get("apt_names", [])), apt_seqs=list(c.get("apt_seqs", [])),
                area_min=lo, area_max=hi, lines_manwon=list(c.get("lines_manwon", default_lines)),
                complex_id=c["id"], complex_label=c["label"], region=c.get("region", ""), area_type=str(t),
                area_label=alabel,
            ))
    out += [Watch.from_dict(w, default_lines) for w in cfg.get("watch", [])]
    return out


def eok(manwon: Optional[float]) -> str:
    if manwon is None:
        return "-"
    return f"{manwon / 10000:.2f}억"


def watch_trades(conn: sqlite3.Connection, w: Watch, since: str) -> List[sqlite3.Row]:
    names = sorted({norm_name(n) for n in w.apt_names if norm_name(n)})
    if not names and not w.apt_seqs:
        return []
    rows = conn.execute(
        "SELECT * FROM trade WHERE lawd_cd=? AND excl_area BETWEEN ? AND ? AND deal_date >= ?"
        " AND removed_at IS NULL ORDER BY deal_date DESC, price_manwon",
        (w.lawd_cd, w.area_min, w.area_max, since)).fetchall()
    seqs = set(w.apt_seqs)
    return [r for r in rows if (r["apt_seq"] in seqs) or (norm_name(r["apt_nm"]) in names)]


def _days(a: str, b: str) -> int:
    return abs((dt.date.fromisoformat(a) - dt.date.fromisoformat(b)).days)


def duplicate_suspects(rows: List[sqlite3.Row]) -> Dict[int, str]:
    """같은 세대가 두 번 잡혔을 가능성이 높은 거래를 고른다. {trade id: 이유}

    - 동 정보가 둘 다 있고 같으며 층도 같고 90일 이내: 같은 세대로 본다.
    - 동 정보가 없으면 층만으로는 판단하지 않는다 (대단지는 같은 층이 수십 세대).
      층·면적이 같고 금액 차이 1% 이내, 30일 이내일 때만 의심한다.
    둘 중 먼저 계약된 쪽을 의심 거래로 표시한다 (나중 것이 정정·재신고본일 가능성이 높다).
    해제 거래는 이미 따로 빠지므로 비교 대상에서 뺀다.
    """
    live = sorted((r for r in rows if not r["is_cancelled"] and r["floor"] is not None),
                  key=lambda r: (r["deal_date"], r["id"]))
    out: Dict[int, str] = {}
    for i, a in enumerate(live):
        for b in live[i + 1:]:
            gap = _days(a["deal_date"], b["deal_date"])
            if gap > 90:
                break
            if a["floor"] != b["floor"]:
                continue
            if a["apt_dong"] and b["apt_dong"]:
                if a["apt_dong"] == b["apt_dong"]:
                    out[a["id"]] = f"{b['deal_date']} 같은 동·층 거래와 중복 의심"
                    break
                continue
            same_area = abs((a["excl_area"] or 0) - (b["excl_area"] or 0)) < 0.1
            close_price = abs(a["price_manwon"] - b["price_manwon"]) <= 0.01 * b["price_manwon"]
            if gap <= 30 and same_area and close_price:
                out[a["id"]] = f"{b['deal_date']} 같은 층·비슷한 금액 거래와 중복 의심"
                break
    return out


def usable(rows: List[sqlite3.Row], suspects: Optional[Dict[int, str]] = None) -> List[sqlite3.Row]:
    """기준가 계산용: 해제·직거래·중복 의심 제외."""
    suspects = duplicate_suspects(rows) if suspects is None else suspects
    return [r for r in rows if not r["is_cancelled"] and not r["is_direct"] and r["id"] not in suspects]


# 예전 이름 유지
def valid(rows: List[sqlite3.Row]) -> List[sqlite3.Row]:
    return usable(rows)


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
    suspect_90: int
    thin: bool


def summarize(conn: sqlite3.Connection, w: Watch, today: dt.date, min_trades: int) -> WatchSummary:
    d90 = (today - dt.timedelta(days=90)).isoformat()
    d180 = (today - dt.timedelta(days=180)).isoformat()
    rows180 = watch_trades(conn, w, d180)
    sus = duplicate_suspects(rows180)
    rows90 = [r for r in rows180 if r["deal_date"] >= d90]
    v90, v180 = usable(rows90, sus), usable(rows180, sus)
    med = lambda rs: statistics.median(r["price_manwon"] for r in rs) if rs else None  # noqa: E731
    new = [r for r in rows180 if r["first_seen"] == today.isoformat() and not r["first_seen_is_backfill"]]
    return WatchSummary(
        watch=w, median_90=med(v90), n_90=len(v90), median_180=med(v180), n_180=len(v180),
        recent=v180[:5], new_reports=new,
        cancelled_90=sum(1 for r in rows90 if r["is_cancelled"]),
        direct_90=sum(1 for r in rows90 if r["is_direct"]),
        suspect_90=sum(1 for r in rows90 if r["id"] in sus),
        thin=len(v90) < min_trades,
    )


def check_lines(conn: sqlite3.Connection, w: Watch, today: dt.date, lookback_days: int = 60) -> List[str]:
    """가격선을 '뚫고 내려온' 실거래가 새로 확인되면 알림. 같은 거래로는 한 번만.

    직전 180일 중앙값이 가격선보다 위였을 때만 의미가 있다. 원래 그 아래에서 거래되는
    단지(예: 17억대 단지의 25억 선)는 알리지 않는다. 첫 수집(backfill)으로 들어온 과거
    거래는 알림 없이 '이미 본 것'으로만 기록한다.
    """
    since = (today - dt.timedelta(days=lookback_days)).isoformat()
    history = watch_trades(conn, w, (today - dt.timedelta(days=lookback_days + 180)).isoformat())
    good = usable(history)
    fired = []
    for line in sorted(w.lines_manwon, reverse=True):
        rule_id = f"line_{line}"
        for r in good:
            if r["deal_date"] < since or r["price_manwon"] > line:
                continue
            ref_from = (dt.date.fromisoformat(r["deal_date"]) - dt.timedelta(days=180)).isoformat()
            ref = [x["price_manwon"] for x in good if ref_from <= x["deal_date"] < r["deal_date"]]
            if not ref or statistics.median(ref) <= line:
                continue
            detail = (f"{w.label}: {r['deal_date']} {r['floor']}층 {eok(r['price_manwon'])}"
                      f" ≤ {eok(line)} 선 (직전 180일 중앙값 {eok(statistics.median(ref))})")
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
    lines.append("## 관심 평형 (해제·직거래·중복 의심 제외, 계약일 기준)")
    region = None
    for s in summaries:
        w = s.watch
        if w.region and w.region != region:
            region = w.region
            lines.append(f"### [{region}]")
        if not w.apt_names and not w.apt_seqs:
            lines.append(f"#### {w.label}: 단지명 미확정. `names` 명령으로 찾아 config에 넣을 것")
            continue
        lines.append(f"#### {w.label}  [{w.area_min:g}–{w.area_max:g}㎡]")
        lines.append(f"- 90일 중앙값 {eok(s.median_90)} (n={s.n_90})"
                     f" / 180일 중앙값 {eok(s.median_180)} (n={s.n_180})"
                     + ("  ⚠ 표본 부족: 180일 값을 같이 볼 것" if s.thin else ""))
        lines.append(f"- 최근 90일 해제 {s.cancelled_90}건, 직거래 {s.direct_90}건, 중복 의심 {s.suspect_90}건")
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
