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
_TENANT = re.compile(r"세\s*안고|세\s*끼고|세\s*낀|갭\s*투자|갭\s*가능|승계|세입자|임차인|임대\s*중")
_LABELS = {
    "급매": r"급매(?!\s*아님)",
    "입주 가능": r"입주\s*가능|즉시\s*입주(?!\s*(?:불가|안|어려))",
    "공실": r"공실(?!\s*아님)",
    "주인 거주": r"주인\s*거주",
    "올수리": r"올\s*수리",
}
_VACANT = re.compile("|".join(_LABELS[k] for k in ("입주 가능", "공실", "주인 거주")))
SAME_HOME_PCT = 0.02  # 같은 동·층·면적에서 가격 차이가 이 안이면 같은 집으로 본다


def is_low_floor(floor) -> bool:
    s = str(floor or "").strip()
    if s in ("저", "저층"):
        return True
    return s.isdigit() and int(s) <= LOW_FLOOR_MAX


def _text(a: Dict) -> str:
    return " ".join([str(a.get("desc") or "")] + [str(t) for t in (a.get("tags") or [])])


def is_tenant(a: Dict) -> bool:
    """세입자를 안고 파는 매물인지 (설명·태그 문구로 판단). 입주 가능이라고 적혀 있으면 아니다."""
    text = _text(a)
    return bool(_TENANT.search(text)) and not _VACANT.search(text)


def _third(a: Dict) -> str:
    """네이버의 저·중·고 표기(총층의 1/3씩)로 맞춘 층. 중개사마다 "2층"과 "저"로 다르게 적는다."""
    floor = str(a.get("floor") or "").strip()
    n, total = _positive_int(floor), _positive_int(a.get("floors"))
    if not n:
        return floor[:1]
    if not total or n > total:
        return floor
    return "저" if n * 3 <= total else "중" if n * 3 <= total * 2 else "고"


def _ident(a: Dict) -> set:
    """가격과 상관없이 같은 집을 알아보는 키: 매물번호, 그리고 동·층(숫자)·면적."""
    if "_ids" in a:
        return a["_ids"]
    keys = set()
    if a.get("id"):
        keys.add(("id", str(a["id"])))
    dong, floor = str(a.get("dong") or "").strip(), _positive_int(a.get("floor"))
    if dong and floor:
        keys.add(("home", dong, floor, float(a["area"])))
    return keys


def _one_home(group: List[Dict]) -> Dict:
    """한 집으로 확인된 광고들에서 가장 싼 광고를 대표로 삼고, 층 숫자와 세 낀 표시를 채운다."""
    base = dict(min(group, key=lambda a: a["price"]))
    base["_ids"] = set().union(*(_ident(a) for a in group))
    floors = [a["floor"] for a in group if _positive_int(a.get("floor"))]
    if floors:
        base["floor"] = floors[0]
    tied = [a for a in group if a["price"] == base["price"]]
    if "_days" in base:
        base["_days"] = max(a["_days"] for a in tied)
    tenant = next((a for a in tied if is_tenant(a)), None)
    if tenant and not is_tenant(base):
        base["desc"] = f'{base.get("desc") or ""} {tenant.get("desc") or ""}'.strip()
    return base


def _naver_groups(arts: List[Dict]) -> List[Dict]:
    """네이버가 알려준 "같은 매물 N건"과 실제로 모인 광고 수가 N으로 맞으면 값이 달라도 한 집으로 묶는다."""
    groups: Dict = {}
    for a in arts:
        groups.setdefault((str(a.get("dong") or "").strip(), _third(a), a.get("area"), _positive_int(a.get("same"))), []).append(a)
    out = []
    for (dong, _, _, same), group in groups.items():
        floors = {str(a["floor"]) for a in group if _positive_int(a.get("floor"))}
        if dong and same and same > 1 and len(group) == same and len(floors) <= 1:
            out.append(_one_home(group))
        else:
            out.extend(group)
    return out


def _dedupe(arts: List[Dict]) -> List[Dict]:
    """같은 집을 여러 중개사가 올린 경우를 한 집으로 묶는다. 규칙만 쓰고 LLM은 쓰지 않는다.

    1) 네이버의 같은 매물 수로 확인되는 묶음을 먼저 합친다.
    2) 동과 층(숫자)이 모두 있으면 같은 동·층·면적에서 가격 차이 2% 안쪽을 한 집으로 본다.
    3) 층이 저·중·고로만 나오거나 동이 없으면 서로 다른 집일 수 있어 가격까지 같을 때만 묶는다.
    """
    exact, buckets = {}, {}
    for a in _naver_groups(arts):
        dong, floor = str(a.get("dong") or "").strip(), str(a.get("floor") or "").strip()
        if dong and floor.isdigit():
            buckets.setdefault((dong, floor, round(float(a["area"]))), []).append(a)
        else:
            exact.setdefault((dong, floor, a.get("area"), a.get("price")), []).append(a)
    homes = []
    for group in buckets.values():
        group.sort(key=lambda a: a["price"])
        part: List[Dict] = []
        for a in group:
            if part and a["price"] > part[0]["price"] * (1 + SAME_HOME_PCT):
                homes.append(_one_home(part))
                part = []
            part.append(a)
        homes.append(_one_home(part))
    # "저"로만 적은 광고가 층 숫자를 적은 광고와 동·면적·가격이 같으면 같은 집이다
    known = {(str(a["dong"]).strip(), _third(a), a.get("area"), a["price"]) for a in homes}
    for (dong, floor, area, price), group in exact.items():
        if not (dong and floor and (dong, floor[:1], area, price) in known):
            homes.append(_one_home(group))
    return homes


MIN_FOR_P25 = 4  # 매물이 이보다 적으면 하위 25%를 내지 않는다


def p25(prices: List[float]) -> Optional[float]:
    """하위 25% 지점 가격 (선형 보간)."""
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


_DIRECTIONS = {"동향", "서향", "남향", "북향", "남동향", "남서향", "북동향", "북서향"}


def _positive_int(value) -> Optional[int]:
    s = str(value).strip()
    return int(s) if re.fullmatch(r"[0-9]{1,6}", s) and int(s) > 0 else None


def _floor_band(a: Dict) -> Optional[str]:
    """기존 저층 제외 기준을 유지하고, 총층을 알 때 위쪽 1/3을 고층으로 본다."""
    floor = str(a.get("floor") or "").strip()
    if floor in ("저", "저층", "중", "중층", "고", "고층"):
        return floor[0]
    n, total = _positive_int(floor), _positive_int(a.get("floors"))
    if not n or (total and n > total):
        return None
    if n <= LOW_FLOOR_MAX:
        return "저"
    if total:
        return "고" if n > math.ceil(total * 2 / 3) else "중"
    return None


def _confirmed_days(a: Dict, day: dt.date) -> Optional[int]:
    s = str(a.get("confirmed") or "")
    if not re.fullmatch(r"[0-9]{8}", s):
        return None
    try:
        age = (day - dt.date(int(s[:4]), int(s[4:6]), int(s[6:]))).days
        return age if age >= 0 else None
    except ValueError:
        return None


def _home_keys(a: Dict):
    """같은 가격의 연속 기록을 찾는 내부 키. 저·중·고만 알 때는 매물번호로만 잇는다."""
    if a.get("id"):
        yield ("id", str(a["id"]), a["price"])
    dong = str(a.get("dong") or "").strip()
    floor = _positive_int(a.get("floor"))
    if dong and floor:
        yield ("home", dong, floor, float(a["area"]), a.get("dir") or "", a["price"])


def _priority(a: Dict, day: dt.date):
    """같은 가격의 광고 중 확인일이 최근인 것, 중개사가 많은 것 순으로 고른다."""
    age = _confirmed_days(a, day)
    return (age if age is not None else math.inf, -(_positive_int(a.get("same")) or 0), str(a.get("id") or ""))


def _summary(arts: List[Dict], day: dt.date, yesterday: Optional[Dict]) -> Dict:
    prices = sorted(a["price"] for a in arts)
    ties = [a for a in arts if a["price"] == prices[0]]
    a = min(ties, key=lambda item: _priority(item, day))
    text = _text(a)
    prev = yesterday.get("min") if yesterday else None
    cheapest = {
        "floorBand": _floor_band(a),
        "direction": a.get("dir") if a.get("dir") in _DIRECTIONS else None,
        "confirmedDays": _confirmed_days(a, day),
        "agents": _positive_int(a.get("same")),
        "tenant": is_tenant(a),
        "tags": [label for label, pattern in _LABELS.items() if re.search(pattern, text)],
        "days": a["_days"],
        "ties": len(ties),
        "nextGap": prices[1] - prices[0] if len(prices) > 1 else None,
        "higherGap": prices[len(ties)] - prices[0] if len(ties) < len(prices) else None,
        "delta": prices[0] - prev if prev is not None else None,
    }
    return {"min": prices[0], "p10": p10(prices), "p25": p25(prices), "lowAvg": low_avg(prices),
            "median": statistics.median(prices), "n": len(prices), "lows": prices[:LOWS_KEPT],
            "cheapest": cheapest}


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
    history = {}
    for s in sorted(snaps, key=lambda snap: snap["_date"]):
        if not matches(s, complex_cfg):
            continue
        day = dt.date.fromisoformat(s["_date"])
        source = str(s.get("complexNo") or report.norm_name(s.get("complexName") or ""))
        prev, streaks = history.get(source, ({}, {}))
        if prev.get("date") != (day - dt.timedelta(days=1)).isoformat():
            prev, streaks = {}, {}
        arts = [dict(a) for a in s["articles"]
                if isinstance(a.get("price"), (int, float)) and a.get("area") is not None
                and w.area_min <= float(a["area"]) <= w.area_max]
        # 어제는 최저가가 아니었거나 중복으로 묶인 광고도 오늘의 대표 매물이 될 수 있다.
        current = {}
        for a in arts:
            keys = list(_home_keys(a))
            a["_days"] = 1 + max((streaks.get(k, 0) for k in keys), default=0)
            for k in keys:
                current[k] = a["_days"]
        ads = len(arts)  # 중복을 묶기 전 광고 수. KB 매물 수와 견줘 덜 읽혔는지 본다
        # 중복 광고도 파일에 먼저 나온 항목 대신 같은 기준으로 대표를 고른다.
        arts.sort(key=lambda a: _priority(a, day))
        arts = _dedupe(arts)
        row = {"date": s["_date"], "rawCount": len(s["articles"]), "ads": ads}
        if s.get("complete") is False:
            row["partial"] = True
        if not arts:
            out.append({**row, "min": None, "p10": None, "p25": None, "lowAvg": None, "median": None, "n": 0})
            history.pop(source, None)
            continue
        row.update(_summary(arts, day, prev))
        # 호가 소진: 어제 있던 집이 오늘 빠졌는지, 최저가 집이 빠진 뒤 다음 최저가가 어디인지.
        # 빠진 매물은 팔렸거나 내린 것이라 거래와 같지는 않다. 덜 읽힌 날은 세지 않는다.
        homes = [_ident(a) for a in arts]
        row["_homes"] = homes
        row["_cheap"] = set().union(*(h for a, h in zip(arts, homes) if a["price"] == row["min"]))
        if prev.get("_homes") is not None and not row.get("partial") and not prev.get("partial"):
            now_keys = set().union(*homes)
            old_keys = set().union(*prev["_homes"])
            row["out"] = sum(1 for h in prev["_homes"] if h and not h & now_keys)
            row["in"] = sum(1 for h in homes if h and not h & old_keys)
            if prev["_cheap"] and not prev["_cheap"] & now_keys:
                row["gone"] = {"from": prev["min"], "to": row["min"]}
        row["_prices"] = sorted(a["price"] for a in arts)
        low = [a for a in arts if is_low_floor(a.get("floor"))]
        tenant = [a for a in arts if is_tenant(a) and not is_low_floor(a.get("floor"))]
        prev_regular = prev.get("f", prev)
        if low or tenant:
            kept = [a for a in arts if not is_low_floor(a.get("floor")) and not is_tenant(a)]
            row["ex"] = {"low": len(low), "tenant": len(tenant)}
            if low:
                row["ex"]["lowMin"] = min(a["price"] for a in low)
            if tenant:
                row["ex"]["tenantMin"] = min(a["price"] for a in tenant)
            row["f"] = _summary(kept, day, prev_regular) if kept else None
            row["x"] = _summary(low + tenant, day, prev.get("x"))
        elif prev.get("ex"):
            # 오늘은 전부 일반 매물이어도 어제의 기준별 최저가는 다를 수 있다.
            row["f"] = _summary(arts, day, prev_regular)
        history[source] = row, current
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
        x.pop("_homes", None)
        x.pop("_cheap", None)
        prices = x.pop("_prices", None)
        if id(x) in keep and prices:
            x["prices"] = prices
    return out


def unmatched(snaps: List[Dict], complexes: List[Dict]) -> List[Dict]:
    """어느 관심 단지에도 연결되지 않은 스냅샷 (설정에 naver_ids를 넣을 때 참고)."""
    return [{"date": s["_date"], "complexNo": s.get("complexNo"), "complexName": s.get("complexName"),
             "articles": len(s["articles"])}
            for s in snaps if not any(matches(s, c) for c in complexes)]
