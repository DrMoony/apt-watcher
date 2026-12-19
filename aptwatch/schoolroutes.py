"""Collect walking routes for official school-zone candidates, then apply them.

python -m aptwatch.schoolroutes REQUESTS --out ROUTES
python -m aptwatch.schoolroutes REQUESTS --out ROUTES --apply
Collection needs public OSRM/Overpass access; --apply is strictly offline.
"""
import argparse
import copy
import datetime as dt
import hashlib
import json
from pathlib import Path

from . import places


def request_digest(requests):
    return hashlib.sha256(json.dumps(requests, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def collect_level(start, allocation):
    """Try candidates by air distance; stop only when no remaining one can be closer.

    A failed query leaves nearest-candidate selection incomplete. High schools
    retain their existing nearby-school route without implying allocation.
    """
    if allocation.get("selection") == "unresolved" or allocation.get("status") == "pending" or allocation.get("missing"):
        return {"complete": False, "reason": "allocation_unresolved"}
    best, failed = None, []
    for school in allocation.get("candidates", []):
        if best and school["air"] > best["walk"] + 100:
            break
        try:
            w = places.walk(start, (school["lat"], school["lon"]))
            if not w:
                raise ValueError("No walking route")
        except Exception as exc:
            failed.append({"id": school["id"], "error": type(exc).__name__})
            continue
        if best is None or w["m"] < best["walk"]:
            best = {**school, "walk": w["m"], "min": max(1, round(w["m"] / places.WALK_M_PER_MIN)),
                    "nodes": w["nodes"]}
    result = {"complete": best is not None and not failed, "failed": failed}
    if best:
        nodes = best.pop("nodes")
        try:
            best["crossings"] = places.crossings(nodes) if nodes else None
        except Exception as exc:
            result["crossing_error"] = type(exc).__name__
        best["route_date"] = dt.date.today().isoformat()
        result["school"] = best
    return result


def collect(requests, out):
    result = {"request_digest": request_digest(requests), "complexes": {}}
    if out.exists():
        old = json.loads(out.read_text())
        if old.get("request_digest") == result["request_digest"]:
            result = old
    for cid, entry in requests["complexes"].items():
        levels = result["complexes"].setdefault(cid, {})
        for level, allocation in entry["levels"].items():
            if level in levels and ((levels[level].get("complete") and not levels[level].get("crossing_error")) or level == "high"):
                continue
            levels[level] = collect_level((entry["lat"], entry["lon"]), allocation)
            out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n")
            print(cid, level, levels[level].get("school", {}).get("name"),
                  levels[level].get("complete"), flush=True)
    return result


def apply(data, requests, routes):
    """Keep the previous nearby school whenever assignment or routing is unresolved.

    Never attach a new school's assignment label to an old school's distance.
    Academies, unrelated neighborhoods and other fields survive the update.
    """
    if routes.get("request_digest") != request_digest(requests):
        raise ValueError("Routes were collected for a different school-zone request")
    result = copy.deepcopy(data)
    for cid, request in requests["complexes"].items():
        entry = result["complexes"].get(cid)
        if not entry:
            continue
        if (entry["lat"], entry["lon"]) != (request["lat"], request["lon"]):
            raise ValueError(f"Route origin changed: {cid}")
        entry["school_zones"] = copy.deepcopy(request["levels"])
        for level, allocation in request["levels"].items():
            route = routes.get("complexes", {}).get(cid, {}).get(level, {})
            school = route.get("school")
            candidates = {s["id"]: s for s in allocation.get("candidates", [])}
            selected = candidates.get(school.get("id")) if school else None
            valid = selected and all(school.get(k) == selected.get(k) for k in ("name", "lat", "lon"))
            if allocation.get("selection") != "unresolved" and allocation.get("status") != "pending" and route.get("complete") and valid:
                entry["schools"][level] = {**school, "basis": "zone_candidate"}
            else:
                # Existing route is still a nearby-school route, even if its name
                # happens to coincide with one candidate in the zone.
                if level in entry.get("schools", {}):
                    old_basis = entry["schools"][level].get("basis")
                    entry["schools"][level]["basis"] = "previous" if old_basis in {"previous", "zone_candidate"} else "nearest"
                entry["school_zones"][level]["route_pending"] = True
        entry["allocation_checked"] = requests["checked"]
    result["generated"] = dt.date.today().isoformat()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("requests", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    requests = json.loads(args.requests.read_text())
    if args.apply:
        data = apply(places.load(), requests, json.loads(args.out.read_text()))
        places.OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    else:
        collect(requests, args.out)


if __name__ == "__main__":
    main()
