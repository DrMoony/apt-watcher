"""한국부동산원 주간 아파트 매매수급지수 (공공데이터포털 odcloud API).

수급지수는 100이 균형, 100보다 낮으면 매도자가 많다(팔려는 쪽이 우위)는 뜻이다.
호가가 꺾이는 국면을 지역 단위로 먼저 보여주는 보조 지표로 쓴다.

응답 열 이름을 미리 확인할 수 없어(이 프로젝트를 만든 환경에서 API 접속 불가),
원본 행을 그대로 DB에 저장하고, 날짜·지역·지수 열은 값의 모양으로 찾아낸다.
찾지 못하면 대시보드에 열 이름 목록을 보여 주어 바로 고칠 수 있게 한다.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
from typing import Callable, Dict, List, Optional, Tuple

from .molit import ApiError, default_transport, normalize_key

URL = "https://api.odcloud.kr/api/WeeklyAptTrendSvc/v1/getAptTradingMarketTrend"
PER_PAGE = 1000

DATE_RE = re.compile(r"^(\d{4})[-./]?(\d{2})[-./]?(\d{2})")


def fetch_all(service_key: str, transport: Callable[[str, float], bytes] = default_transport,
              timeout: float = 30.0, max_pages: int = 200, sleep: float = 0.2) -> List[Dict]:
    key = normalize_key(service_key)
    rows: List[Dict] = []
    page = 1
    while page <= max_pages:
        q = urllib.parse.urlencode({"serviceKey": key, "page": page, "perPage": PER_PAGE, "returnType": "json"})
        try:
            body = transport(f"{URL}?{q}", timeout)
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode("utf-8", "replace") if hasattr(exc, "read") else ""
            raise ApiError(f"HTTP {exc.code}: {detail}") from exc
        try:
            doc = json.loads(body)
        except ValueError as exc:
            raise ApiError("JSON이 아닌 응답: " + body[:200].decode("utf-8", "replace")) from exc
        if "data" not in doc:
            raise ApiError("예상과 다른 응답: " + json.dumps(doc, ensure_ascii=False)[:300])
        data = doc.get("data") or []
        rows.extend(data)
        total = int(doc.get("matchCount") or doc.get("totalCount") or 0)
        if not data or len(rows) >= total:
            break
        page += 1
        time.sleep(sleep)
    return rows


def _as_date(v) -> Optional[str]:
    m = DATE_RE.match(str(v).strip()) if v is not None else None
    if not m:
        return None
    y, mo, d = (int(x) for x in m.groups())
    if not (2000 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return f"{y:04d}-{mo:02d}-{d:02d}"


def _as_num(v) -> Optional[float]:
    try:
        f = float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return f


def detect_columns(rows: List[Dict]) -> Dict[str, Optional[str]]:
    """날짜·지역·수급지수 열을 값의 모양으로 찾는다."""
    sample = rows[:200]
    if not sample:
        return {"date": None, "region": None, "value": None}
    keys = list(sample[0].keys())

    def share(k, fn):
        vals = [r.get(k) for r in sample]
        return sum(1 for v in vals if fn(v) is not None) / len(vals)

    date_col = next((k for k in keys if share(k, _as_date) > 0.9), None)
    num_keys = [k for k in keys if k != date_col and share(k, _as_num) > 0.9]
    # 수급지수는 대체로 40~200 사이에 있다. 이름에 '수급'·'지수'·INDEX가 있으면 우선.
    def in_range(k):
        vals = [_as_num(r.get(k)) for r in sample]
        vals = [v for v in vals if v is not None]
        return vals and 20 <= min(vals) and max(vals) <= 250
    named = [k for k in num_keys if re.search(r"수급|지수|INDEX|IDX", k, re.I) and in_range(k)]
    value_col = named[0] if named else next((k for k in num_keys if in_range(k)), None)
    text_keys = [k for k in keys if k not in (date_col, value_col) and share(k, _as_num) < 0.5]
    named_region = [k for k in text_keys if re.search(r"지역|권역|REGION|AREA|NM", k, re.I)]
    region_col = named_region[0] if named_region else (text_keys[0] if text_keys else None)
    return {"date": date_col, "region": region_col, "value": value_col}


def series(rows: List[Dict], regions: List[str], since: str) -> Tuple[Dict[str, List[Tuple[str, float]]], Dict]:
    """설정한 지역들의 (날짜, 지수) 시계열과, 진단 정보를 돌려준다."""
    cols = detect_columns(rows)
    info = {"columns": list(rows[0].keys()) if rows else [], "detected": cols, "rows": len(rows)}
    out: Dict[str, List[Tuple[str, float]]] = {}
    if not all(cols.values()):
        return out, info
    norm = lambda s: re.sub(r"\s+", "", str(s))
    wanted = {norm(r): r for r in regions}
    found_regions = set()
    for r in rows:
        name = norm(r.get(cols["region"]))
        found_regions.add(name)
        if name not in wanted:
            continue
        d, v = _as_date(r.get(cols["date"])), _as_num(r.get(cols["value"]))
        if d and v is not None and d >= since:
            out.setdefault(wanted[name], []).append((d, v))
    for k in out:
        out[k] = sorted(set(out[k]))
    info["regionsAvailable"] = sorted(found_regions)[:80]
    return out, info
