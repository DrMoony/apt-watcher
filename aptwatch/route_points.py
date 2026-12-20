"""One coordinate per school for every walk from a complex.

python -m aptwatch.route_points LOC_CSV [--seed OLD_NEIGHBORHOOD_JSON] --plan   # count TMAP calls, no network
python -m aptwatch.route_points LOC_CSV [--seed OLD_NEIGHBORHOOD_JSON]          # call TMAP for new pairs, rebuild

LOC_CSV is the official school location file (학교ID, 학교명, 학교급구분, 위도, 경도), kept outside the
repository.

Rules, in order:
1. Every school record (schools.*, gender_schools.*, apply_schools.*) takes its point from the location
   file. OSM-only records are matched by name (with or without the 서울 prefix) within 1km, otherwise to
   the one same-level school within 300m.
2. The legacy nearby high school (schools.high) never shows a 특성화고 or 특목고: it is replaced by the
   nearest 일반고/자공고 assignment candidate.
3. Walks start at the complex representative point (entry lat/lon), as before.
4. A cached TMAP route is reused when its start and end are both within MOVED_M of the pair; the nearest
   end wins, so every record of one school gets the same walk. --seed adds the walks of an earlier
   neighborhood.json to the cache. TMAP is called once per remaining (complex, school), hard cap MAX_CALLS.
   If TMAP refuses a pair (HTTP 400), the record keeps only its straight distance (tmap_refused).
Run this again after school_types (which re-picks schools from the candidates' coordinates).
"""
import argparse
import copy
import csv
import datetime as dt
import json
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from . import places, school_types

CACHE = school_types.CACHE.parent / "route-points-tmap.json"
MAX_CALLS = 80
MOVED_M = 30  # same threshold school_types uses to treat two points as the same school
REFUSED = "HTTP 400"  # TMAP refuses start/end pairs it considers too close
TMAP_KEYS = ("crosswalk", "footbridge", "underpass", "m", "min")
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


def unify(data: Dict, locations: Dict[str, Dict]) -> Dict:
    """Official school points, walks from the complex representative point. Walks are re-attached by attach()."""
    result = copy.deepcopy(data)
    result["route_points"] = {"unmatched": []}
    for cid, entry in result["complexes"].items():
        center = [entry["lat"], entry["lon"]]
        high = entry.get("schools", {}).get("high")
        if high and high.get("type") in NOT_NEARBY_HIGH and nearby_high(entry):
            entry["schools"]["high"] = nearby_high(entry)
        for _, level, s, _ in records(entry):
            loc = official(s, level, locations)
            if loc:
                s.update(id=loc["id"], name=loc["name"], lat=loc["lat"], lon=loc["lon"])
                s.pop("neis_name", None)
            else:
                result["route_points"]["unmatched"].append(f"{cid}:{s['name']}")
            for k in ("tmap", "tmap_refused", "start_basis", "adjacent"):
                s.pop(k, None)
            s["start"] = list(center)
            s["air"] = round(places.meters(center, (s["lat"], s["lon"])))
    result["route_points"]["checked"] = dt.date.today().isoformat()
    return result


def _key(cid: str, s: Dict) -> str:
    return f"{cid}|{s.get('id') or s['name']}"


def _match(cache: Dict, cid: str, s: Dict) -> Optional[Dict]:
    """The cached route of this complex whose start and end are both within MOVED_M, nearest end first."""
    end, best = (s["lat"], s["lon"]), None
    for key, row in cache.items():
        if not key.startswith(cid + "|") or places.meters(row["start"], s["start"]) > MOVED_M:
            continue
        d = places.meters(row["end"], end)
        if d <= MOVED_M and (row.get("tmap") or row.get("error") == REFUSED):
            rank = (0 if row.get("tmap") else 1, d)  # a real route beats a refusal
            if best is None or rank < best[0]:
                best = (rank, row)
    return best[1] if best else None


def route_needs(data: Dict, cache: Dict) -> List[Dict]:
    needs, seen = [], set()
    for cid, entry in data["complexes"].items():
        for _, _, s, walkable in records(entry):
            key = _key(cid, s)
            if not walkable or key in seen or _match(cache, cid, s):
                continue
            seen.add(key)
            needs.append({"key": key, "id": cid, "label": cid, "school": s["name"], "start": s["start"],
                          "end": [s["lat"], s["lon"]]})
    return needs


def attach(data: Dict, cache: Dict) -> Dict:
    """Same route for every record of a school; a TMAP refusal leaves only the straight distance."""
    result = copy.deepcopy(data)
    for cid, entry in result["complexes"].items():
        for _, _, s, walkable in records(entry):
            row = walkable and _match(cache, cid, s)
            if row and row.get("tmap"):
                s["tmap"] = {**{k: row["tmap"][k] for k in TMAP_KEYS}, "date": row["date"]}
            elif row:
                s["tmap_refused"] = True
    return result


def seed(cache: Dict, old: Dict) -> int:
    """Add the walks already in an earlier neighborhood.json (representative start) as cache rows."""
    added = 0
    for cid, entry in old["complexes"].items():
        for n, (group, level, s, _) in enumerate(records(entry)):
            t = s.get("tmap")
            key = f"{cid}|seed|{group}|{level}|{n}"
            if t and key not in cache:
                cache[key] = {"start": s.get("start") or [entry["lat"], entry["lon"]], "end": [s["lat"], s["lon"]],
                              "date": t["date"], "school": s["name"], "tmap": {k: t[k] for k in TMAP_KEYS}}
                added += 1
    return added


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("locations", type=Path)
    parser.add_argument("--seed", type=Path, help="earlier neighborhood.json whose walks can be reused")
    parser.add_argument("--max-calls", type=int, default=MAX_CALLS)
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    if args.seed:
        print(f"seeded {seed(cache, json.loads(args.seed.read_text()))} earlier walks", flush=True)
    data = unify(places.load(), read_locations(args.locations))
    needs = route_needs(data, cache)
    print(f"{len(needs)} new routes; unmatched {data['route_points']['unmatched']}", flush=True)
    if args.plan:
        return
    run = school_types.fetch_walks(needs, cache, min(args.max_calls, MAX_CALLS))
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    places.OUT.write_text(json.dumps(attach(data, cache), ensure_ascii=False, indent=1) + "\n")
    print(f"{run['calls']} calls, {len(run['failed'])} failed {run['failed']}", flush=True)


if __name__ == "__main__":
    main()
