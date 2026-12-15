"""월별 S&P 500과 아파트 지수 비교. 달력상 월 번호를 쓰고 아파트 표는 끝까지 분리한다."""
from __future__ import annotations

import csv
import math
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "macro"
REGIONS = ("전국", "서울", "송파", "강동")
HORIZONS = (6, 12, 18)
BAND = 5  # 전년 대비 등락률 차이, %p
PERIODS = (
    ("2008 금융위기", "2008-01", "2008-12"),
    ("2020~2021 유동성 확대", "2020-01", "2021-12"),
    ("2022 금리 인상", "2022-01", "2022-12"),
    ("2024~2026", "2024-01", "2026-12"),
)


def month(ym):
    year, m = map(int, ym.split("-"))
    return year * 12 + m - 1


def label(t):
    return f"{t // 12:04d}-{t % 12 + 1:02d}"


def read_series(path, column, cutoff):
    series = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            t = month(row["month"])
            if t > cutoff:
                continue
            values = series.setdefault(row.get("region"), {})
            value = float(row[column])
            if t in values or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{path.name}: {row['month']} 값 또는 중복 확인")
            values[t] = value
    return series


def change(start, end):
    return (end / start - 1) * 100


def returns(levels, span=12):
    return {t: change(levels[t - span], v) for t, v in levels.items() if t - span in levels}


def correlation(pairs, minimum=3):
    """피어슨 상관. n은 짝의 수이며, 독립 표본 수가 아니다."""
    n = len(pairs)
    result = {"n": n, "r": None}
    if n < minimum:
        return result
    x, y = zip(*pairs)
    mx, my = statistics.fmean(x), statistics.fmean(y)
    dx = [v - mx for v in x]
    dy = [v - my for v in y]
    scale = math.sqrt(sum(v*v for v in dx) * sum(v*v for v in dy))
    if scale and min(x) != max(x) and min(y) != max(y):
        result["r"] = max(-1., min(1., sum(a*b for a, b in zip(dx, dy)) / scale))
    return result


def aligned(stock, apt, lag):
    # 아파트 달을 고정한다. 양수면 그만큼 앞선 S&P 수익률을 대응시킨다.
    return {t: (stock[t - lag], apt[t]) for t in sorted(apt) if t - lag in stock}


def lag_profile(stock, apt):
    rows = []
    for lag in range(-12, 25):
        pairs = aligned(stock, apt, lag)
        annual = correlation([p for t, p in pairs.items() if t % 12 == 11])
        rows.append({"lag": lag, **correlation(list(pairs.values())), "annual": annual})
    peak = max((r for r in rows if r["r"] is not None),
               key=lambda r: (r["r"], -abs(r["lag"])), default=None)
    return rows, peak


def rolling(pairs, window=36):
    result = {}
    for end in sorted(pairs):
        dates = range(end - window + 1, end + 1)
        if all(t in pairs for t in dates):
            result[end] = correlation([pairs[t] for t in dates])["r"]
    return result


def regimes(stock, apt, lag):
    rows = []
    for name, start, end in PERIODS:
        subset = {t: v for t, v in apt.items() if month(start) <= t <= month(end)}
        now = aligned(stock, subset, 0)
        if not now:
            continue
        x, y = zip(*now.values())
        rows.append({"name": name, "start": label(min(now)), "end": label(max(now)),
                     "stock": statistics.fmean(x), "apt": statistics.fmean(y),
                     "same": correlation(list(now.values()), minimum=12),
                     "shifted": correlation(list(aligned(stock, subset, lag).values()), minimum=12)})
    return rows


def forward(levels, t, horizon):
    if t in levels and t + horizon in levels:
        return change(levels[t], levels[t + horizon])
    return None


def drawdowns(stock):
    """처음 15% 하락한 달만 센다. 이전 고점을 회복해야 다음 사례가 된다."""
    high = 0
    active = False
    for t, value in sorted(stock.items()):
        if value >= high:
            high, active = value, False
        elif not active and value <= high * .85:
            active = True
            yield t, change(high, value)


def cases(stock, tables):
    first = min(tables[0]["전국"])
    boundary = min(tables[1]["전국"])
    rows = []
    for t, fall in drawdowns(stock):
        if t < first:
            continue
        index = int(t >= boundary)
        table = tables[index]
        rows.append({"date": label(t), "fall": fall, "table": index,
                     "outcomes": {r: [forward(table[r], t, h) for h in HORIZONS] for r in REGIONS}})
    return rows


def similar(stock_yoy, levels, horizon, band=BAND):
    """각 기간별 최초 일치부터 전년비 및 후속 관측 기간이 서로 겹치지 않게 고른다."""
    latest = max(stock_yoy)
    values = []
    next_date = min(stock_yoy)
    for t in sorted(stock_yoy):
        if t < next_date or t >= latest or abs(stock_yoy[t] - stock_yoy[latest]) > band:
            continue
        value = forward(levels, t, horizon)
        if value is not None:
            values.append(value)
            next_date = t + max(12, horizon)
    return {"months": horizon, "n": len(values), "up": sum(v > 0 for v in values),
            "min": min(values, default=None), "max": max(values, default=None),
            "median": statistics.median(values) if values else None}


def points(series):
    return {label(t): round(v, 5) if v is not None else None for t, v in sorted(series.items())}


def analyze(stock_yoy, tables):
    old, new = [returns(levels) for levels in tables]
    lags, peak = lag_profile(stock_yoy, old)
    lag = peak["lag"] if peak else 0
    monthly = returns(tables[0], 1)
    return {
        "lags": lags, "peak": peak,
        "auto": correlation(list(aligned(monthly, monthly, 1).values())),
        "rolling": points(rolling(aligned(stock_yoy, old, 0))),
        "rollingLag": points(rolling(aligned(stock_yoy, old, lag))),
        "segments": [{"yoy": points(yoy), "regimes": regimes(stock_yoy, yoy, lag),
                      "similar": [similar(stock_yoy, levels, h) for h in HORIZONS]}
                     for levels, yoy in zip(tables, (old, new))],
    }


def recent_trades(complexes, cutoff):
    """아직 신고 중인 두 달은 제외하고 주력 평형의 같은 달끼리 비교한다."""
    districts = {"11710": "송파", "11740": "강동"}
    rows = []
    for c in complexes:
        if c["lawd"] not in districts:
            continue
        for w in c["watches"]:
            if w["type"] != "84":
                continue
            good = {m["ym"]: {"n": m["n"], "median": m["median"]}
                    for m in w["monthly"] if m["n"] >= 3 and m["median"]}
            prev = good.get(label(cutoff - 14).replace("-", ""))
            last = good.get(label(cutoff - 2).replace("-", ""))
            if prev and last:
                rows.append({"region": districts[c["lawd"]], "name": c["label"], "area": w["areaLabel"],
                             "prev": prev, "last": last, "change": change(prev["median"], last["median"])})
    return {"date": label(cutoff - 2), "rows": rows}


def build(today, complexes=()):
    cutoff = month(today.isoformat()[:7])
    usd = read_series(ROOT / "sp500_monthly.csv", "sp500_avg_close", cutoff)[None]
    fx = read_series(ROOT / "usdkrw_monthly.csv", "usdkrw_avg", cutoff)[None]
    krw = {t: v * fx[t] for t, v in usd.items() if t in fx}
    tables = [read_series(ROOT / f"kr_apt_index_{suffix}.csv", "index", cutoff)
              for suffix in ("2003_2025", "2025_2026")]
    if not all(tables):
        return None
    start = min(tables[0]["전국"]) + 12
    result = {"regions": REGIONS, "band": BAND, "horizons": HORIZONS,
              "boundary": label(min(tables[1]["전국"])), "trades": recent_trades(complexes, cutoff)}
    for unit, stock in (("usd", usd), ("krw", krw)):
        yoy = returns(stock)
        result[unit] = {
            "months": [label(t) for t in range(start, max(yoy) + 1)],
            "stock": points({t: v for t, v in yoy.items() if t >= start}),
            "cases": cases(stock, tables),
            "areas": {r: analyze(yoy, [table[r] for table in tables]) for r in REGIONS},
        }
    return result
