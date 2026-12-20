"""One coordinate per school, and walks that start at the complex edge nearest the school.

python -m aptwatch.route_points LOC_CSV --footprints FOOTPRINTS --plan   # count TMAP calls, no network
python -m aptwatch.route_points LOC_CSV --footprints FOOTPRINTS          # call TMAP for changed routes, rebuild

LOC_CSV is the official school location file (학교ID, 학교명, 학교급구분, 위도, 경도), kept outside the
repository. FOOTPRINTS is the complex outline GeoJSON by complex id (_preview/footprints.json, from OSM).

Rules, in order:
1. Every school record (schools.*, gender_schools.*, apply_schools.*) takes its point from the location
   file. OSM-only records are matched by name (with or without the 서울 prefix) within 1km, otherwise to
   the one same-level school within 300m.
2. The legacy nearby high school (schools.high) never shows a 특성화고 or 특목고: it is replaced by the
   nearest 일반고/자공고 assignment candidate.
3. A walk starts at the point of the complex outline nearest the school. OSM has no entrance nodes for
   these outlines, so the edge point stands in for the nearest gate. Schools more than LONG_M away keep the
   complex representative point (and their existing walk): the start moves little against the whole walk.
4. A school touching the outline gets "adjacent" instead of a walk: TMAP answers a few meters (both ends
   snapped to one road) or refuses a pair that close. No crossing count is claimed for it.
5. TMAP is called only when the start or the school point moved more than MOVED_M; one call per
   (complex, school) serves every record of that school. Hard cap MAX_CALLS.
Run this again after school_types (which re-picks schools from the candidates' coordinates).
"""
import argparse
import copy
import csv
import datetime as dt
import json
import math
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from . import places, school_types

CACHE = school_types.CACHE.parent / "route-points-tmap.json"
MAX_CALLS = 80
MOVED_M = 30  # same threshold school_types uses to treat two points as the same school
LONG_M = 1500
ADJACENT_WALK_M, ADJACENT_AIR_M = 30, 50
NAME_M, NEAR_M = 1000, 300
KIND = {"elem": "초등학교", "middle": "중학교", "high": "고등학교"}
NOT_NEARBY_HIGH = {"특성화고", "특목고"}


def read_locations(path: Path) -> Dict[str, Dict]:
    """All operating Seoul/Gyeonggi schools (every level) by 학교ID."""
    out = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r["시도교육청명"] not in school_types.OFFICES.values() or r.get("운영상태") != "운영":
                continue
            try:
                lat, lon = float(r["위도"]), float(r["경도"])
            except ValueError:
                continue
            out[r["학교ID"]] = {"id": r["학교ID"], "name": r["학교명"], "kind": r["학교급구분"], "lat": lat, "lon": lon}
    return out


def official(school: Dict, level: str, locations: Dict[str, Dict]) -> Optional[Dict]:
    if school.get("id") in locations:
        return locations[school["id"]]
    point, kind = (school["lat"], school["lon"]), KIND[level]
    names = {school["name"], "서울" + school["name"], school["name"].removeprefix("서울")}
    if school.get("neis_name"):
        names.add(school["neis_name"])
    near = lambda limit: [s for s in locations.values() if s["kind"] == kind
                          and places.meters(point, (s["lat"], s["lon"])) <= limit]
    named = [s for s in near(NAME_M) if s["name"] in names]
    if named:
        return min(named, key=lambda s: places.meters(point, (s["lat"], s["lon"])))
    close = near(NEAR_M)
    if len(close) > 1:  # e.g. 상일여자중고등학교 (OSM) shares one campus point with 상일미디어고
        close = [s for s in close if s["name"][:4] == school["name"][:4]]
    return close[0] if len(close) == 1 else None


def _xy(origin, lonlat) -> Tuple[float, float]:
    return ((lonlat[0] - origin[1]) * math.cos(math.radians(origin[0])) * 111320, (lonlat[1] - origin[0]) * 110540)


def _inside(ring, x=0.0, y=0.0) -> bool:
    hit = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


def nearest_edge(outline: Dict, target) -> Tuple[Tuple[float, float], bool]:
    """Point of the outline (all rings, holes too) nearest target (lat, lon); flag if target is inside."""
    polygons = [outline["coordinates"]] if outline["type"] == "Polygon" else outline["coordinates"]
    best, inside = None, False
    for poly in polygons:
        rings = [[_xy(target, p) for p in ring] for ring in poly]
        inside |= _inside(rings[0]) and not any(_inside(hole) for hole in rings[1:])
        for ring in rings:
            for (ax, ay), (bx, by) in zip(ring, ring[1:]):
                dx, dy = bx - ax, by - ay
                t = max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy))) if dx or dy else 0.0
                px, py = ax + t * dx, ay + t * dy
                if best is None or math.hypot(px, py) < best[0]:
                    best = (math.hypot(px, py), px, py)
    lat = target[0] + best[2] / 110540
    lon = target[1] + best[1] / (math.cos(math.radians(target[0])) * 111320)
    return (round(lat, 7), round(lon, 7)), inside


def records(entry: Dict) -> Iterator[Tuple[str, str, Dict, bool]]:
    """(group, level, record, walkable) for every school shown with a distance."""
    for level, s in entry.get("schools", {}).items():
        yield "schools", level, s, True
    for level, picks in entry.get("gender_schools", {}).items():
        for s in picks.values():
            yield "gender_schools", level, s, True
    for kind, picks in entry.get("apply_schools", {}).items():
        for s in picks.values():
            yield "apply_schools", "high", s, s["air"] <= school_types.WALK_LIMIT_M


def nearby_high(entry: Dict) -> Optional[Dict]:
    pool = [c for c in entry.get("school_zones", {}).get("high", {}).get("candidates", [])
            if c.get("type") in school_types.POOL["high"]]
    if not pool:
        return None
    c = min(pool, key=lambda s: (s["air"], s["id"]))
    return {k: c[k] for k in ("id", "name", "lat", "lon", "air", "gender", "type")} | {"basis": "nearest"}


def unify(data: Dict, locations: Dict[str, Dict], footprints: Dict) -> Dict:
    """Return data with official school points and per-record walk starts. Stale walks are dropped."""
    result = copy.deepcopy(data)
    result["route_points"] = {"unmatched": [], "inside": []}
    for cid, entry in result["complexes"].items():
        center = (entry["lat"], entry["lon"])
        high = entry.get("schools", {}).get("high")
        if high and high.get("type") in NOT_NEARBY_HIGH and nearby_high(entry):
            entry["schools"]["high"] = nearby_high(entry)
        for group, level, s, _ in records(entry):
            old_end, old_start = (s["lat"], s["lon"]), tuple(s.get("start") or center)
            loc = official(s, level, locations)
            if loc:
                s.update(id=loc["id"], name=loc["name"], lat=loc["lat"], lon=loc["lon"])
                s.pop("neis_name", None)
            else:
                result["route_points"]["unmatched"].append(f"{cid}:{s['name']}")
            end = (s["lat"], s["lon"])
            start, inside = nearest_edge(footprints[cid], end) if cid in footprints else (center, False)
            if inside:
                result["route_points"]["inside"].append(f"{cid}:{s['name']}")
            far = places.meters(start, end) > LONG_M
            if far or cid not in footprints:
                start = center
            s["start"] = [start[0], start[1]]
            s["start_basis"] = "center" if far or cid not in footprints else "edge"
            s["air"] = round(places.meters(start, end))
            moved = places.meters(old_start, start) > MOVED_M or places.meters(old_end, end) > MOVED_M
            if moved:
                s.pop("tmap", None)
                s.pop("adjacent", None)
        # One walk per school: a kept walk serves the records whose own walk was dropped.
        kept = {}
        for _, _, s, _ in records(entry):
            if s.get("tmap") and s.get("id"):
                kept.setdefault(s["id"], s["tmap"])
        for _, _, s, walkable in records(entry):
            if walkable and not s.get("tmap") and s.get("id") in kept:
                s["tmap"] = dict(kept[s["id"]])
    result["route_points"]["checked"] = dt.date.today().isoformat()
    return result


def _key(cid: str, s: Dict) -> str:
    return f"{cid}|{s.get('id') or s['name']}"


def _cached(cache: Dict, key: str, s: Dict) -> Optional[Dict]:
    """The stored walk for this start and end, {"adjacent": True} next to the edge, else None."""
    row = cache.get(key)
    if not row or row["start"] != s["start"] or row["end"] != [s["lat"], s["lon"]]:
        return None
    tmap = row.get("tmap")
    # A school on the complex edge: TMAP snaps both ends to one road (a few meters) or refuses the request.
    if (tmap and tmap["m"] < ADJACENT_WALK_M) or (not tmap and row.get("error") and s["air"] < ADJACENT_AIR_M):
        return {"adjacent": True}
    return {**tmap, "date": row["date"]} if tmap else None


def route_needs(data: Dict, cache: Dict) -> List[Dict]:
    needs, seen = [], set()
    for cid, entry in data["complexes"].items():
        for _, _, s, walkable in records(entry):
            key = _key(cid, s)
            if not walkable or s.get("tmap") or s.get("adjacent") or key in seen or _cached(cache, key, s):
                continue
            seen.add(key)
            needs.append({"key": key, "id": cid, "label": cid, "school": s["name"], "start": s["start"],
                          "end": [s["lat"], s["lon"]]})
    return needs


def attach(data: Dict, cache: Dict) -> Dict:
    result = copy.deepcopy(data)
    for cid, entry in result["complexes"].items():
        for _, _, s, walkable in records(entry):
            if s.get("tmap") and s["tmap"]["m"] < ADJACENT_WALK_M:
                s.pop("tmap")
            walk = walkable and not s.get("tmap") and _cached(cache, _key(cid, s), s)
            if walk and walk.get("adjacent"):
                s["adjacent"] = True
            elif walk:
                s["tmap"] = walk
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("locations", type=Path)
    parser.add_argument("--footprints", type=Path, required=True)
    parser.add_argument("--max-calls", type=int, default=MAX_CALLS)
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    before = places.load()
    data = unify(before, read_locations(args.locations), json.loads(args.footprints.read_text()))
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    needs = route_needs(data, cache)
    print(f"{len(needs)} new routes; unmatched {data['route_points']['unmatched']}; "
          f"inside {data['route_points']['inside']}", flush=True)
    if args.plan:
        return
    run = school_types.fetch_walks(needs, cache, min(args.max_calls, MAX_CALLS))
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    places.OUT.write_text(json.dumps(attach(data, cache), ensure_ascii=False, indent=1) + "\n")
    print(f"{run['calls']} calls, {len(run['failed'])} failed {run['failed']}", flush=True)


if __name__ == "__main__":
    main()
