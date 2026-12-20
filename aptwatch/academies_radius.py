"""Preview registered academy counts using NEIS and a public address-coordinate file.

Run python3 -m aptwatch.academies_radius PATH_TO_SBIZ_ZIP.
The two report files go to _preview. Source rows are processed in memory.
python3 -m aptwatch.academies_radius --apply puts the preview counts into
places/neighborhood.json (offline).
"""
import argparse
from collections import Counter, defaultdict
import csv
import datetime as dt
from io import TextIOWrapper
import json
from pathlib import Path
import re
from statistics import median
from zipfile import ZipFile

from . import places

SBIZ = "https://www.data.go.kr/data/15083033/fileData.do"
NEIS = "https://www.data.go.kr/data/15096277/standard.do"
RADII = (500, 1000)
CLUSTER_SEARCH_M = 1500
CLUSTER_RADIUS_M = 150
CLUSTER_MIN = 10
PREP = "입시.검정 및 보습"
# The monitored districts plus nearby areas for circles that cross a border.
AREAS = {
    "B10": ("송파구", "강동구", "성동구", "광진구", "강남구", "동대문구", "중구", "용산구", "양천구", "노원구"),
    "J10": ("하남시", "구리시", "남양주시", "성남시"),
}
PROVINCE = {"B10": "서울특별시", "J10": "경기도"}
ADDRESS = re.compile(r"^(서울특별시|서울시|서울|경기도|경기)\s+(.+?)\s+([^\s]+)\s+(지하\s*)?(\d+)(?:\s*-\s*(\d+))?(?=\s|[,()]|$)")
ALIASES = {"서울": "서울특별시", "서울시": "서울특별시", "경기": "경기도"}
# Well-known academy districts. Each center is computed from the data, never typed in:
# the matched address with the most 입시·보습 registrations within FAMOUS_RADIUS_M,
# counting only registrations in the listed 법정동 of that district.
FAMOUS = (
    ("daechi", "대치", "서울특별시", "강남구", ("대치동",)),
    ("myeongil", "명일", "서울특별시", "강동구", ("명일동",)),
    ("bangi", "방이", "서울특별시", "송파구", ("방이동",)),
    ("mokdong", "목동", "서울특별시", "양천구", ("목동",)),
    ("junggye", "중계", "서울특별시", "노원구", ("중계동",)),
    ("sunae-jeongja", "수내·정자", "경기도", "성남시", ("수내동", "정자동")),
)
FAMOUS_RADIUS_M = 300
FAMOUS_TMAP = "famous-tmap.json"  # written by python -m aptwatch.tmap_routes famous


def address_key(value):
    match = ADDRESS.match(" ".join((value or "").split()))
    if not match:
        return None
    region, district, street, underground, main, sub = match.groups()
    return (ALIASES.get(region, region), district, street, bool(underground), int(main), int(sub or 0))


def registered_academies():
    key = places.neis_key()
    seen = set()
    for office, districts in AREAS.items():
        for district in districts:
            try:
                rows = places.academies(office, district, key)
            except Exception as exc:
                raise RuntimeError(f"NEIS fetch failed for {district} ({type(exc).__name__})") from None
            for row in rows:
                if row["REG_STTUS_NM"] != "개원":
                    continue
                identifier = (office, row.get("ACA_ASNUM"))
                if not identifier[1]:
                    raise ValueError(f"Missing NEIS registration number in {district}")
                if identifier in seen:
                    continue
                seen.add(identifier)
                address = row.get("FA_RDNMA")
                # NEIS can return the top-level city as the zone for a city
                # with districts. Keep the returned road address intact.
                yield ((PROVINCE[office], district), address_key(address), row.get("REALM_SC_NM") == PREP,
                       places.academy_dong(row))


def public_address_points(archive, wanted):
    """Join exact road/building numbers; reject locations with conflicting points."""
    candidates = defaultdict(set)
    dates = set()
    with ZipFile(archive) as z:
        for region in ("서울", "경기"):
            matches = [name for name in z.namelist() if re.search(rf"_{region}_(\d{{6}})\.csv$", name)]
            if len(matches) != 1:
                raise ValueError(f"Expected one SBIZ CSV for {region}")
            member = matches[0]
            dates.add(member[-10:-4])
            with z.open(member) as f:
                for row in csv.DictReader(TextIOWrapper(f, encoding="utf-8-sig")):
                    address = address_key(row["도로명주소"])
                    if address not in wanted:
                        continue
                    try:
                        lat, lon = float(row["위도"]), float(row["경도"])
                    except (TypeError, ValueError):
                        continue
                    if 36.8 < lat < 38.4 and 125.9 < lon < 128.0:
                        candidates[address].add((lat, lon))
    if len(dates) != 1:
        raise ValueError("Seoul and Gyeonggi files have different reference months")
    points, conflicted = {}, set()
    for address, found in candidates.items():
        center = (median(p[0] for p in found), median(p[1] for p in found))
        if max(places.meters(center, p) for p in found) > 50:
            conflicted.add(address)
            continue
        points[address] = min(found, key=lambda p: (places.meters(center, p), p))
    return points, conflicted, dates.pop()


def measure(center, counts):
    """Counts and the nearest qualifying prep-academy location in straight-line distance."""
    nearby = [(p, counts[p], places.meters(center, p)) for p in counts]
    radii = {}
    for radius in RADII:
        in_range = [count for _, count, distance in nearby if distance <= radius]
        radii[str(radius)] = {"all": sum(c["all"] for c in in_range),
                             "prep": sum(c["prep"] for c in in_range)}
    prep = [(p, c["prep"], distance) for p, c, distance in nearby
            if c["prep"] and distance <= CLUSTER_SEARCH_M + CLUSTER_RADIUS_M]
    cluster = None
    for point, _, distance in sorted(prep, key=lambda row: row[2]):
        if distance > CLUSTER_SEARCH_M:
            break
        count = sum(n for other, n, _ in prep if places.meters(point, other) <= CLUSTER_RADIUS_M)
        if count >= CLUSTER_MIN:
            cluster = {"distance_m": round(distance), "prep": count}
            break
    return {"radii_m": radii, "nearest_prep_cluster": cluster}


def famous_centers(registrations, points):
    """Center of each named district: densest 입시·보습 address within that 법정동 set."""
    out = []
    for fid, name, province, district, dongs in FAMOUS:
        prep_at, registered, matched = Counter(), 0, 0
        for area, address, prep, dong in registrations:
            if area != (province, district) or dong not in dongs:
                continue
            registered += 1
            if address not in points:
                continue
            matched += 1
            prep_at[points[address]] += prep
        prep_points = sorted(p for p, n in prep_at.items() if n)
        if not prep_points:
            raise ValueError(f"No matched 입시·보습 registrations for {name}")
        def density(p):
            return sum(prep_at[q] for q in prep_points if places.meters(p, q) <= FAMOUS_RADIUS_M)
        center = max(prep_points, key=density)
        out.append({"id": fid, "name": name, "area": f"{province} {district}", "dongs": list(dongs),
                    "lat": round(center[0], 6), "lon": round(center[1], 6),
                    "prep_within_m": density(center), "radius_m": FAMOUS_RADIUS_M,
                    "dong_registered": registered, "dong_matched": matched,
                    "dong_prep_matched": sum(prep_at.values())})
    return out


def famous_distances(center, famous):
    rows = [{"id": f["id"], "name": f["name"], "distance_m": round(places.meters(center, (f["lat"], f["lon"])))}
            for f in famous]
    return sorted(rows, key=lambda r: (r["distance_m"], r["id"]))


def build(archive):
    registrations = list(registered_academies())
    wanted = {address for _, address, _, _ in registrations if address}
    points, conflicted, month = public_address_points(archive, wanted)
    coverage = defaultdict(Counter)
    counts = defaultdict(Counter)
    for (province, district), address, prep, _ in registrations:
        row = coverage[f"{province} {district}"]
        row["registered"] += 1
        if address not in points:
            row["coordinate_conflict" if address in conflicted else
                "address_unmatched" if address else "address_unusable"] += 1
            continue
        row["matched"] += 1
        count = counts[points[address]]
        count["all"] += 1
        count["prep"] += prep
    expected = {f"{PROVINCE[office]} {district}" for office, districts in AREAS.items()
                for district in districts}
    if set(coverage) != expected or any(not row["matched"] for row in coverage.values()):
        raise ValueError("NEIS registrations or address matches missing for one or more requested districts")
    famous = famous_centers(registrations, points)
    root = places.OUT.parent.parent
    cfg = json.loads((root / "config.example.json").read_text())
    labels = {c["id"]: c["label"] for c in cfg["complexes"]}
    if set(labels) != set(places.COMPLEXES):
        raise ValueError("Complex labels and coordinates differ")
    return {
        "collected": dt.date.today().isoformat(),
        "sources": {"registry": NEIS, "addresses": SBIZ, "address_month": month},
        "method": {"distance": "straight_line", "radii_m": list(RADII),
                   "cluster_radius_m": CLUSTER_RADIUS_M, "cluster_min_prep": CLUSTER_MIN,
                   "cluster_search_m": CLUSTER_SEARCH_M, "famous_radius_m": FAMOUS_RADIUS_M},
        "famous": famous,
        "coverage": dict(sorted(coverage.items())),
        "complexes": {cid: {"label": labels[cid], **measure((lat, lon), counts),
                            "famous": famous_distances((lat, lon), famous)}
                      for cid, (lat, lon, _) in places.COMPLEXES.items()},
    }


def markdown(data):
    rows = [
        "# 단지별 학원 반경 미리보기", "",
        f"NEIS 개원 등록 자료를 {data['collected']}에 조회하고 소상공인시장진흥공단 "
        f"{data['sources']['address_month']} 자료에서 같은 도로명주소의 좌표를 연결했어요. "
        "좌표를 찾지 못한 등록은 반경 집계에서 빠져요.",
        f"[NEIS 학원·교습소]({NEIS}) · [공공 상가 주소 좌표]({SBIZ})", "",
        f"단지 대표점에서 직선거리로 쟀어요. 입시·보습 밀집지는 반경 {CLUSTER_RADIUS_M}m 안에 "
        f"입시·검정 및 보습 등록이 {CLUSTER_MIN}곳 이상 잡히는 학원 주소를 뜻해요. "
        f"{CLUSTER_SEARCH_M:,}m 안에서 가장 가까운 곳을 찾아요.", "",
        "| 단지 | 500m 전체 / 입시·보습 | 1km 전체 / 입시·보습 | 밀집지까지 |",
        "|---|---:|---:|---:|",
    ]
    for c in data["complexes"].values():
        short, long = (c["radii_m"][str(r)] for r in RADII)
        cluster = c["nearest_prep_cluster"]
        distance = f"{cluster['distance_m']:,}m ({cluster['prep']}곳)" if cluster else "범위 내 미확인"
        rows.append(f"| {c['label']} | {short['all']} / {short['prep']} | "
                    f"{long['all']} / {long['prep']} | {distance} |")
    rows.extend(["", "| 구·시 | 개원 | 좌표 연결 | 연결률 |", "|---|---:|---:|---:|"])
    for area, c in data["coverage"].items():
        rows.append(f"| {area} | {c['registered']:,} | {c['matched']:,} | {c['matched']/c['registered']:.1%} |")
    return "\n".join(rows) + "\n"


LOW_MATCH = 0.85  # below this share of matched addresses the counts may miss academies


def complex_area(cid):
    lawd, _ = places.DONGS[cid]
    office, zone = places.ZONES[lawd]
    return f"{PROVINCE[office]} {zone}"


def nearest_famous(cid, entry, preview, walks):
    """Nearest named district by straight line, with the TMAP walk if it was routed to the same points."""
    rows = preview["complexes"][cid].get("famous") or []
    if not rows:
        return None
    first = rows[0]
    center = next(f for f in preview["famous"] if f["id"] == first["id"])
    out = {"name": first["name"], "air": first["distance_m"]}
    walk = (walks or {}).get(cid)
    if (walk and walk.get("famous") == first["id"] and walk.get("tmap")
            and walk["start"] == [entry["lat"], entry["lon"]] and walk["end"] == [center["lat"], center["lon"]]):
        out.update(m=walk["tmap"]["m"], min=walk["tmap"]["min"], date=walk["date"])
    return out


def apply(data, preview, walks=None):
    """Replace the old same-dong count with radius counts for each complex.

    walks maps complex id to a TMAP walk to its nearest named district.
    """
    result = json.loads(json.dumps(data))
    for cid, entry in result.get("complexes", {}).items():
        row = preview["complexes"].get(cid)
        if not row:
            continue
        area = complex_area(cid)
        coverage = preview["coverage"][area]
        match = coverage["matched"] / coverage["registered"]
        cluster = row["nearest_prep_cluster"]
        entry["academies"] = {
            "basis": "radius",
            "r500": row["radii_m"]["500"]["all"], "prep500": row["radii_m"]["500"]["prep"],
            "r1000": row["radii_m"]["1000"]["all"], "prep1000": row["radii_m"]["1000"]["prep"],
            "cluster_m": cluster["distance_m"] if cluster else None,
            "cluster_prep": cluster["prep"] if cluster else None,
            "area": area, "match": round(match, 3), "partial": match < LOW_MATCH,
            "date": preview["collected"],
        }
        famous = nearest_famous(cid, entry, preview, walks)
        if famous:
            entry["academies"]["famous"] = famous
    return result


def famous_markdown(data, walks=None):
    rows = ["# 유명 학원가 중심점 검토", "",
            f"NEIS 개원 등록({data['collected']} 조회)과 공공 상가 주소 좌표({data['sources']['address_month']})를 "
            "도로명주소로 이어 붙인 뒤, 표의 법정동에 있는 학원만 놓고 반경 "
            f"{data['method']['famous_radius_m']}m 안에 입시·보습 등록이 가장 많이 모인 주소를 중심점으로 잡았어요. "
            "좌표는 손으로 넣지 않았어요.", "",
            "| 학원가 | 구·시 | 법정동 | 중심점 (위도, 경도) | 중심 300m 입시·보습 | 동 안 등록 / 좌표 연결 | 동 안 입시·보습(연결) |",
            "|---|---|---|---|---:|---:|---:|"]
    for f in data["famous"]:
        rows.append(f"| {f['name']} | {f['area']} | {'·'.join(f['dongs'])} | {f['lat']:.5f}, {f['lon']:.5f} | "
                    f"{f['prep_within_m']} | {f['dong_registered']:,} / {f['dong_matched']:,} | {f['dong_prep_matched']:,} |")
    rows.extend(["", "단지마다 직선거리로 가장 가까운 곳을 고르고, 그곳까지만 TMAP 보행 경로로 다시 쟀어요.", "",
                 "| 단지 | 가까운 유명 학원가 | 직선 | TMAP 도보 | 다음으로 가까운 곳 |", "|---|---|---:|---:|---|"])
    for cid, c in data["complexes"].items():
        first, *rest = c["famous"]
        walk = (walks or {}).get(cid) or {}
        t = walk.get("tmap") if walk.get("famous") == first["id"] else None
        shown = f"{t['m']:,}m · {t['min']}분" if t else f"실패 ({walk.get('error', '미조회')})"
        nxt = " · ".join(f"{r['name']} {r['distance_m'] / 1000:.1f}km" for r in rest[:2])
        rows.append(f"| {c['label']} | {first['name']} | {first['distance_m']:,}m | {shown} | {nxt} |")
    return "\n".join(rows) + "\n"


def load_walks(out):
    path = out / FAMOUS_TMAP
    if not path.exists():
        return None
    return {r["id"]: {**r, "date": json.loads(path.read_text())["collected"]}
            for r in json.loads(path.read_text())["routes"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, nargs="?")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.apply:
        out = places.OUT.parent.parent / "_preview"
        preview = json.loads((out / "academies-radius.json").read_text())
        walks = load_walks(out)
        places.OUT.write_text(json.dumps(apply(places.load(), preview, walks), ensure_ascii=False, indent=1) + "\n")
        (out / "famous-academy-districts.md").write_text(famous_markdown(preview, walks), encoding="utf-8")
        return
    if not args.archive:
        parser.error("archive is required unless --apply")
    data = build(args.archive)
    out = places.OUT.parent.parent / "_preview"
    out.mkdir(exist_ok=True)
    (out / "academies-radius.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "academies-radius.md").write_text(markdown(data), encoding="utf-8")
    (out / "famous-academy-districts.md").write_text(famous_markdown(data), encoding="utf-8")
    print("Wrote preview for", len(data["complexes"]), "complexes")


if __name__ == "__main__":
    main()
