"""크롬 익스텐션이 저장한 호가 스냅샷(asks/날짜/단지번호-시각.json)을 읽어 평형별로 정리한다.

같은 날 같은 단지를 여러 번 저장하면 마지막 것만 쓴다. 같은 집을 여러 중개사가 올린 경우는 한 집으로 묶고,
저층·세 낀 매물을 뺀 값을 전체 값과 나란히 낸다.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import statistics
from pathlib import Path
from typing import Dict, List, Optional

from . import report


IDS_FILE = "_ids.json"  # 검색으로 찾은 네이버 단지번호를 기억해 두는 파일 (호가 저장소 asks/ 안)


def load_ids(root: Path) -> Dict:
    try:
        d = json.loads((root / IDS_FILE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def with_ids(complexes: List[Dict], root: Path) -> List[Dict]:
    """설정에 naver_ids가 없는 단지에 기억해 둔 단지번호를 붙인다."""
    ids = load_ids(root)
    return [dict(c, naver_ids=[ids[c["id"]]["no"]]) if not c.get("naver_ids") and c.get("id") in ids else c
            for c in complexes]


def load_snapshots(root: Path) -> List[Dict]:
    snaps = []
    if not root.exists():
        return snaps
    for p in sorted(root.rglob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or not isinstance(d.get("articles"), list):
            continue
        d["_date"] = d.get("localDate") or str(d.get("capturedAt", ""))[:10] or p.parent.name
        d["_path"] = str(p)
        snaps.append(d)
    # 날짜·단지별 마지막 스냅샷만
    latest: Dict = {}
    for s in sorted(snaps, key=lambda s: (s["_date"], s.get("capturedAt", ""))):
        latest[(s["_date"], s.get("complexNo") or s.get("complexName"))] = s
    return sorted(latest.values(), key=lambda s: s["_date"])


def matches(snap: Dict, complex_cfg: Dict) -> bool:
    ids = {str(x) for x in complex_cfg.get("naver_ids", [])}
    if ids:
        return str(snap.get("complexNo")) in ids
    name = report.norm_name(snap.get("complexName") or "")
    if not name:
        return False
    cands = {report.norm_name(complex_cfg.get("label", ""))} | {report.norm_name(n) for n in complex_cfg.get("apt_names", [])}
    cands.discard("")
    return name in cands


LOW_FLOOR_MAX = 3  # 이 층 이하와 "저"층 표기는 저층으로 본다
_TENANT = re.compile(r"세\s*안고|세\s*끼고|전세\s*낀|월세\s*낀|갭\s*투자|갭\s*가능|승계|세입자|임차인|임대\s*중")
_VACANT = re.compile(r"입주\s*가능|즉시\s*입주|공실|주인\s*거주")
SAME_HOME_PCT = 0.02  # 같은 동·층·면적에서 가격 차이가 이 안이면 같은 집으로 본다


def is_low_floor(floor) -> bool:
    s = str(floor or "").strip()
    if s in ("저", "저층"):
        return True
    return s.isdigit() and int(s) <= LOW_FLOOR_MAX


def is_tenant(a: Dict) -> bool:
    """세입자를 안고 파는 매물인지 (설명·태그 문구로 판단). 입주 가능이라고 적혀 있으면 아니다."""
    text = " ".join([str(a.get("desc") or "")] + [str(t) for t in (a.get("tags") or [])])
    return bool(_TENANT.search(text)) and not _VACANT.search(text)


def _dedupe(arts: List[Dict]) -> List[Dict]:
    """같은 집을 여러 중개사가 올린 경우를 한 집으로 묶는다.

    동과 층(숫자)이 모두 있으면 같은 동·층·면적에서 가격 차이 2% 안쪽을 한 집으로 보고 가장 싼 값을 남긴다.
    층이 저·중·고로만 나오거나 동이 없으면 서로 다른 집일 수 있어 가격까지 같을 때만 묶는다.
    """
    exact, buckets = {}, {}
    for a in arts:
        dong, floor = str(a.get("dong") or "").strip(), str(a.get("floor") or "").strip()
        if dong and floor.isdigit():
            buckets.setdefault((dong, floor, round(float(a["area"]))), []).append(a)
        else:
            exact.setdefault((dong, floor, a.get("area"), a.get("price")), a)
    out = list(exact.values())
    for group in buckets.values():
        group.sort(key=lambda a: a["price"])
        base = None
        for a in group:
            if base is None or a["price"] > base["price"] * (1 + SAME_HOME_PCT):
                base = dict(a)
                out.append(base)
            elif is_tenant(a) and not is_tenant(base):
                base["desc"] = f'{base.get("desc") or ""} {a.get("desc") or ""}'.strip()
    return out


MIN_FOR_P25 = 4  # 매물이 이보다 적으면 하위 25%를 내지 않는다


def p25(prices: List[float]) -> Optional[float]:
    """하위 25% 지점 가격 (선형 보간). 최저호가는 미끼·1층·세안고 매물에 끌려가므로 이 값을 기준으로 본다."""
    if len(prices) < MIN_FOR_P25:
        return None
    return statistics.quantiles(sorted(prices), n=4, method="inclusive")[0]


LOWS_KEPT = 5     # 가장 싼 매물 몇 건의 가격을 요약에 같이 싣는다 (가격만, 동·층·설명 없음)
MIN_FOR_P10 = 10  # 매물이 이보다 적으면 하위 10% 지점은 최저가와 거의 같아서 내지 않는다


def p10(prices: List[float]) -> Optional[float]:
    """하위 10% 지점 가격 (선형 보간). 최저가 바로 위, 실제로 살 만한 가장 싼 매물대를 본다."""
    if len(prices) < MIN_FOR_P10:
        return None
    return round(statistics.quantiles(sorted(prices), n=10, method="inclusive")[0])


def low_avg(prices: List[float]) -> Optional[float]:
    """싼 쪽 25% 매물(올림)의 평균 가격."""
    if len(prices) < MIN_FOR_P25:
        return None
    k = math.ceil(len(prices) / 4)
    return round(statistics.fmean(sorted(prices)[:k]))


def _summary(prices: List[float]) -> Dict:
    prices = sorted(prices)
    return {"min": prices[0], "p10": p10(prices), "p25": p25(prices), "lowAvg": low_avg(prices),
            "median": statistics.median(prices), "n": len(prices), "lows": prices[:LOWS_KEPT]}


def watch_series(snaps: List[Dict], complex_cfg: Optional[Dict], w: report.Watch,
                 keep_prices: int = 2) -> List[Dict]:
    """평형 하나의 날짜별 최저·하위10% 지점·하위25% 지점·싼 쪽 25% 평균·중앙 호가와 매물 수.

    저층이나 세 낀 매물이 있으면 그것을 뺀 값을 `f`에, 그 매물만 따로 집계한 값을 `x`에 넣고,
    건수와 종류별 최저가를 `ex`에 적는다. 화면에서 일반 매물·전체·저층·세 낀 매물 기준을 골라 본다.
    분포 그래프용 개별 가격(prices)은 최근 기록 하나와 그보다 4주 이상 앞선 기록 하나에만 넣는다
    (공개 페이지에 매물 가격 목록을 모두 싣지 않으려고).
    """
    if not complex_cfg:
        return []
    out = []
    for s in snaps:
        if not matches(s, complex_cfg):
            continue
        arts = [a for a in s["articles"]
                if isinstance(a.get("price"), (int, float)) and a.get("area") is not None
                and w.area_min <= float(a["area"]) <= w.area_max]
        arts = _dedupe(arts)
        if not arts:
            out.append({"date": s["_date"], "min": None, "p10": None, "p25": None, "lowAvg": None, "median": None, "n": 0})
            continue
        row = {"date": s["_date"], **_summary([a["price"] for a in arts])}
        row["_prices"] = sorted(a["price"] for a in arts)
        low = [a for a in arts if is_low_floor(a.get("floor"))]
        tenant = [a for a in arts if is_tenant(a) and not is_low_floor(a.get("floor"))]
        if low or tenant:
            kept = [a["price"] for a in arts if not is_low_floor(a.get("floor")) and not is_tenant(a)]
            row["ex"] = {"low": len(low), "tenant": len(tenant)}
            if low:
                row["ex"]["lowMin"] = min(a["price"] for a in low)
            if tenant:
                row["ex"]["tenantMin"] = min(a["price"] for a in tenant)
            row["f"] = _summary(kept) if kept else None
            row["x"] = _summary([a["price"] for a in low + tenant])  # 저층·세 낀 매물만 따로 집계
        out.append(row)
    with_prices = [x for x in out if x["n"]]
    keep = set()
    if with_prices and keep_prices:
        last = with_prices[-1]
        keep.add(id(last))
        if keep_prices > 1:
            cut = (dt.date.fromisoformat(last["date"]) - dt.timedelta(days=28)).isoformat()
            older = [x for x in with_prices if x["date"] <= cut]
            if older:
                keep.add(id(older[-1]))
    for x in out:
        prices = x.pop("_prices", None)
        if id(x) in keep and prices:
            x["prices"] = prices
    return out


def unmatched(snaps: List[Dict], complexes: List[Dict]) -> List[Dict]:
    """어느 관심 단지에도 연결되지 않은 스냅샷 (설정에 naver_ids를 넣을 때 참고)."""
    return [{"date": s["_date"], "complexNo": s.get("complexNo"), "complexName": s.get("complexName"),
             "articles": len(s["articles"])}
            for s in snaps if not any(matches(s, c) for c in complexes)]
