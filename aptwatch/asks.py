"""크롬 익스텐션이 저장한 호가 스냅샷(asks/날짜/단지번호-시각.json)을 읽어 평형별로 정리한다.

같은 날 같은 단지를 여러 번 저장하면 마지막 것만 쓴다. 같은 집을 여러 중개사가 올린 경우는
동·층·면적·가격이 같으면 한 집으로 묶는다.
"""
from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Dict, List, Optional

from . import report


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


def _dedupe(arts: List[Dict]) -> List[Dict]:
    seen = {}
    for a in arts:
        k = (a.get("dong") or "", str(a.get("floor") or ""), a.get("area"), a.get("price"))
        seen.setdefault(k, a)
    return list(seen.values())


MIN_FOR_P25 = 4  # 매물이 이보다 적으면 하위 25%를 내지 않는다


def p25(prices: List[float]) -> Optional[float]:
    """하위 25% 가격 (선형 보간). 최저호가는 미끼·1층·세안고 매물에 끌려가므로 이 값을 기준으로 본다."""
    if len(prices) < MIN_FOR_P25:
        return None
    return statistics.quantiles(sorted(prices), n=4, method="inclusive")[0]


def watch_series(snaps: List[Dict], complex_cfg: Optional[Dict], w: report.Watch,
                 keep_prices: int = 2) -> List[Dict]:
    """평형 하나의 날짜별 최저·하위25%·중앙 호가와 매물 수.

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
            out.append({"date": s["_date"], "min": None, "p25": None, "median": None, "n": 0})
            continue
        prices = sorted(a["price"] for a in arts)
        out.append({"date": s["_date"], "min": prices[0], "p25": p25(prices),
                    "median": statistics.median(prices), "n": len(prices), "_prices": prices})
    with_prices = [x for x in out if x["n"]]
    keep = set()
    if with_prices and keep_prices:
        last = with_prices[-1]
        keep.add(id(last))
        if keep_prices > 1:
            import datetime as _dt
            cut = (_dt.date.fromisoformat(last["date"]) - _dt.timedelta(days=28)).isoformat()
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
