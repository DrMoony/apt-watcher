"""TMAP pedestrian routes for complex-to-school walks: crosswalk, footbridge and underpass counts.

python -m aptwatch.tmap_routes collect   # calls TMAP once per route (hard cap), writes _preview
python -m aptwatch.tmap_routes apply     # offline: puts the counts into places/neighborhood.json
python -m aptwatch.tmap_routes famous    # one walk per complex to its nearest named 학원가 (cap 30)

The pedestrian point/segment codes are from the provider's route examples:
https://tmap-skopenapi.readme.io/reference/경로안내-샘플예제
Only derived counts, distance and time are kept. Route geometry is not stored.
The app key comes from ~/.aptwatch-secrets/tmap.env (TMAP_APP_KEY) and is never written out.
"""
import argparse
import copy
import datetime as dt
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

from . import places

URL = "https://apis.openapi.sk.com/tmap/routes/pedestrian?version=1"
SECRET = Path.home() / ".aptwatch-secrets" / "tmap.env"
PREVIEW = places.OUT.parent.parent / "_preview" / "crossings-tmap.json"
MAX_CALLS = 100
FAMOUS_PREVIEW = PREVIEW.parent / "famous-tmap.json"
FAMOUS_MAX_CALLS = 30
SLEEP_S = 0.3

CROSSWALK_TURNS = frozenset(str(code) for code in range(211, 218))
FOOTBRIDGE_TURN, UNDERPASS_TURN = "125", "126"
# facilityType: 1 교량, 2 터널, 3 고가도로, 11 일반보행자도로, 12 육교, 14 지하보도,
# 15 횡단보도, 16 대형시설물이동통로, 17 계단
FACILITY_TYPES = {"1", "2", "3", "11", "12", "14", "15", "16", "17"}
CROSSWALK_FACILITY, FOOTBRIDGE_FACILITY, UNDERPASS_FACILITY = "15", "12", "14"


def _checked(response: Dict) -> List[Dict]:
    features = response.get("features") if response.get("type") == "FeatureCollection" else None
    if not isinstance(features, list) or not features:
        raise ValueError("Missing pedestrian route")
    return features


def pedestrian_facilities(response: Dict) -> Dict:
    """Return route presence only; point and segment signs can describe the same facility."""
    features = _checked(response)
    crosswalk = footbridge = has_line = has_start = has_end = False
    all_segments_annotated = True
    for feature in features:
        geometry = feature.get("geometry") or {}
        properties = feature.get("properties") or {}
        if geometry.get("type") == "Point":
            turn = str(properties.get("turnType", ""))
            point = properties.get("pointType")
            has_start |= point == "SP" or turn == "200"
            has_end |= point == "EP" or turn == "201"
            crosswalk |= turn in CROSSWALK_TURNS
            footbridge |= turn == FOOTBRIDGE_TURN
        elif geometry.get("type") == "LineString" and len(geometry.get("coordinates") or []) >= 2:
            has_line = True
            facility = str(properties.get("facilityType", ""))
            all_segments_annotated &= facility in FACILITY_TYPES
            crosswalk |= facility == CROSSWALK_FACILITY
            footbridge |= facility == FOOTBRIDGE_FACILITY
    if not (has_line and has_start and has_end):
        raise ValueError("Incomplete pedestrian route")
    # Negative evidence is only an absence of an annotation, never a site check.
    # Missing metadata has its own state and must not turn into 'no crossing'.
    absent = False if all_segments_annotated else None
    return {"crosswalk_indicated": True if crosswalk else absent,
            "footbridge_indicated": True if footbridge else absent}


def facility_counts(response: Dict) -> Dict:
    """Count crosswalks, footbridges and underpasses on one route.

    A guidance point (turnType) and the segment after it (facilityType) usually
    describe the same facility, so each kind takes the larger of the two counts:
    guidance points, and runs of consecutive segments with that facility type.
    """
    features = _checked(response)
    pedestrian_facilities(response)  # raises on a truncated route
    turns = {"crosswalk": 0, "footbridge": 0, "underpass": 0}
    runs = dict(turns)
    previous = None
    total_m = total_s = None
    for feature in features:
        geometry = feature.get("geometry") or {}
        properties = feature.get("properties") or {}
        if geometry.get("type") == "Point":
            turn = str(properties.get("turnType", ""))
            if properties.get("pointType") == "SP" or turn == "200":
                total_m = properties.get("totalDistance", total_m)
                total_s = properties.get("totalTime", total_s)
            kind = ("crosswalk" if turn in CROSSWALK_TURNS else "footbridge" if turn == FOOTBRIDGE_TURN
                    else "underpass" if turn == UNDERPASS_TURN else None)
            if kind:
                turns[kind] += 1
        elif geometry.get("type") == "LineString":
            facility = str(properties.get("facilityType", ""))
            kind = {CROSSWALK_FACILITY: "crosswalk", FOOTBRIDGE_FACILITY: "footbridge",
                    UNDERPASS_FACILITY: "underpass"}.get(facility)
            if kind and kind != previous:
                runs[kind] += 1
            previous = kind
    if total_m is None or total_s is None:
        raise ValueError("Missing route totals")
    out = {kind: max(turns[kind], runs[kind]) for kind in turns}
    out.update({"m": int(total_m), "min": max(1, round(int(total_s) / 60)),
                "turns": turns, "segments": runs})
    return out


def app_key() -> str:
    if os.environ.get("TMAP_APP_KEY"):
        return os.environ["TMAP_APP_KEY"]
    for line in SECRET.read_text().splitlines():
        if line.startswith("TMAP_APP_KEY="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError(f"TMAP key missing in {SECRET}")


def request_route(key: str, start, end, start_name: str, end_name: str) -> Dict:
    """start/end are (lat, lon). TMAP takes X=lon, Y=lat in WGS84."""
    body = json.dumps({"startX": str(start[1]), "startY": str(start[0]), "endX": str(end[1]), "endY": str(end[0]),
                       "startName": start_name, "endName": end_name,
                       "reqCoordType": "WGS84GEO", "resCoordType": "WGS84GEO"}).encode()
    req = urllib.request.Request(URL, data=body, method="POST", headers={
        "appKey": key, "Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def route_targets(data: Dict) -> List[Dict]:
    labels = {}
    try:
        cfg = json.loads((places.OUT.parent.parent / "config.example.json").read_text())
        labels = {c["id"]: c["label"] for c in cfg["complexes"]}
    except (OSError, ValueError, KeyError):
        pass
    out = []
    for cid, entry in data.get("complexes", {}).items():
        for level, school in entry.get("schools", {}).items():
            out.append({"id": cid, "label": labels.get(cid, cid), "level": level, "school": school["name"],
                        "start": school.get("start") or [entry["lat"], entry["lon"]],
                        "end": [school["lat"], school["lon"]]})
    return out


def famous_targets(preview: Dict, data: Dict) -> List[Dict]:
    """Nearest named academy district (straight line) for each complex in the radius preview."""
    centers = {f["id"]: f for f in preview["famous"]}
    out = []
    for cid, row in preview["complexes"].items():
        entry = data.get("complexes", {}).get(cid)
        if not entry or not row.get("famous"):
            continue
        first = centers[row["famous"][0]["id"]]
        out.append({"id": cid, "label": row["label"], "famous": first["id"], "school": first["name"] + " 학원가",
                    "air": row["famous"][0]["distance_m"],
                    "start": [entry["lat"], entry["lon"]], "end": [first["lat"], first["lon"]]})
    return out


def collect(data: Dict, out: Path = PREVIEW, max_calls: int = MAX_CALLS, fetch=None, sleep=time.sleep,
            targets: Optional[List[Dict]] = None) -> Dict:
    """One call per route. Stops before max_calls; failures are recorded, not retried."""
    targets = route_targets(data) if targets is None else targets
    if len(targets) > max_calls:
        raise ValueError(f"{len(targets)} routes exceed the {max_calls}-call limit")
    if fetch is None:
        key = app_key()
        fetch = lambda t: request_route(key, t["start"], t["end"], t["label"], t["school"])
    result = {"collected": dt.date.today().isoformat(), "source": "TMAP 보행자 경로 (SK open API)",
              "calls": 0, "routes": []}
    for target in targets:
        if result["calls"] >= max_calls:
            break
        if result["calls"]:
            sleep(SLEEP_S)
        result["calls"] += 1
        row = dict(target)
        try:
            row["tmap"] = facility_counts(fetch(target))
        except urllib.error.HTTPError as exc:
            row["error"] = f"HTTP {exc.code}"
        except Exception as exc:  # noqa: BLE001 - record and move on, message may echo request
            row["error"] = type(exc).__name__
        result["routes"].append(row)
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return result


def apply(data: Dict, collected: Dict) -> Dict:
    """Attach counts only where the stored route still starts and ends at the same points."""
    result = copy.deepcopy(data)
    for row in collected.get("routes", []):
        entry = result.get("complexes", {}).get(row["id"])
        school = (entry or {}).get("schools", {}).get(row["level"])
        if not school:
            continue
        start = school.get("start") or [entry["lat"], entry["lon"]]  # route_points: complex edge nearest the school
        same = (school["name"] == row["school"] and start == row["start"]
                and [school["lat"], school["lon"]] == row["end"])
        if same and row.get("tmap"):
            t = row["tmap"]
            school["tmap"] = {k: t[k] for k in ("crosswalk", "footbridge", "underpass", "m", "min")}
            school["tmap"]["date"] = collected["collected"]
        else:
            school.pop("tmap", None)
    return result


def markdown(collected: Dict) -> str:
    level_names = {"elem": "초", "middle": "중", "high": "고"}
    rows = ["# 단지에서 학교까지 TMAP 보행 경로", "",
            f"{collected['collected']}에 TMAP 보행자 경로로 단지 대표점에서 학교 대표점까지 한 번씩 물어봤어요. "
            f"모두 {collected['calls']}번 불렀고, 경로 모양은 저장하지 않고 개수와 거리만 남겼어요.", "",
            "| 단지 | 학교 | 횡단보도 | 육교 | 지하보도 | 도보 |", "|---|---|---:|---:|---:|---:|"]
    for r in collected["routes"]:
        school = f"{r['school']} ({level_names.get(r['level'], r['level'])})"
        if r.get("tmap"):
            t = r["tmap"]
            rows.append(f"| {r['label']} | {school} | {t['crosswalk']} | {t['footbridge']} | {t['underpass']} | "
                        f"{t['m']:,}m · {t['min']}분 |")
        else:
            rows.append(f"| {r['label']} | {school} | 실패 ({r['error']}) | | | |")
    return "\n".join(rows) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("collect", "apply", "famous"))
    args = parser.parse_args()
    if args.command == "famous":
        preview = json.loads((PREVIEW.parent / "academies-radius.json").read_text())
        collected = collect({}, FAMOUS_PREVIEW, FAMOUS_MAX_CALLS,
                            targets=famous_targets(preview, places.load()))
        failed = sum(1 for r in collected["routes"] if r.get("error"))
        print(f"{collected['calls']} calls, {failed} failed", flush=True)
    elif args.command == "collect":
        collected = collect(places.load())
        PREVIEW.with_suffix(".md").write_text(markdown(collected), encoding="utf-8")
        failed = sum(1 for r in collected["routes"] if r.get("error"))
        print(f"{collected['calls']} calls, {failed} failed", flush=True)
    else:
        collected = json.loads(PREVIEW.read_text())
        places.OUT.write_text(json.dumps(apply(places.load(), collected), ensure_ascii=False, indent=1) + "\n")


if __name__ == "__main__":
    main()
