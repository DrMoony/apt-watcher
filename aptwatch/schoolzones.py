"""Offline school-zone matching; optional GIS packages are only needed by this command.

python -m aptwatch.schoolzones SOURCE_DIR --out requests.json [--footprints footprints.json]
Official SHP/CSV files stay outside the repository. The output also serves as a
route collection request; a representative point alone never confirms allocation.
"""
import argparse
import csv
import datetime as dt
import json
from pathlib import Path

from .places import COMPLEXES, LEVELS, meters

SOURCE = "https://schoolzone.emac.kr/publicData/publicDataList.do"


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read_zones(root, subdir):
    import shapefile
    from pyproj import CRS
    from shapely.geometry import shape
    from shapely.validation import make_valid

    base = Path(root) / subdir / subdir
    crs = CRS.from_wkt(base.with_suffix(".prj").read_text())
    if crs.to_epsg() != 5186:
        raise ValueError(f"Unexpected school-zone CRS: {crs}")
    zones = []
    with shapefile.Reader(str(base), encoding="euc_kr") as reader:
        for sr in reader.iterShapeRecords():
            r = sr.record.as_dict()
            if r["SD_CD"] not in {"11", "41"}:
                continue
            geom = shape(sr.shape.__geo_interface__)
            repaired = not geom.is_valid
            if repaired:
                geom = make_valid(geom)
            if geom.is_empty:
                raise ValueError(f"Empty zone geometry: {r['HAKGUDO_ID']}")
            zones.append({"id": r["HAKGUDO_ID"], "name": r["HAKGUDO_NM"],
                          "kind": r["HAKGUDO_GB"], "date": r["BASE_DT"], "geometry": geom, "repaired": repaired})
    return zones


def match_zones(point, zones, footprint=None, boundary_m=20, building_points=None):
    """A polygon footprint detects split allocation; a centroid only yields an estimate.

    Touching a zone boundary never establishes allocation. Shared/one-way zones
    are retained as alternatives rather than silently merged into one school.
    """
    target = footprint if footprint is not None else point
    found = [z for z in zones if z["geometry"].intersects(target)]
    distance = min((z["geometry"].boundary.distance(target) for z in found), default=None)
    # A complete outline can run close to a zone edge without crossing it.
    # The larger uncertainty margin is only for an approximate lone point.
    margin = 0.01 if footprint is not None else boundary_m
    boundary = distance is not None and distance <= margin
    shared = any(z["kind"] != "0" for z in found)
    building_zones = set()
    for building in building_points or []:
        containing = [z["id"] for z in found if z["kind"] == "0" and z["geometry"].contains(building)]
        if len(containing) == 1:
            building_zones.add(containing[0])
    # A landuse boundary touching two zones alone does not prove block allocation.
    split = len(building_zones) > 1
    uncertain = not found or boundary or shared or len(found) > 1 or any(z.get("repaired") for z in found)
    return {"status": "pending" if uncertain else "estimated", "multiple": shared or len(found) > 1,
            "split": split, "boundary": boundary, "boundary_m": round(distance, 1) if distance is not None else None,
            "scope": "complex_footprint" if footprint is not None else "representative_point",
            "building_sample_count": len(building_points or []),
            "split_zone_ids": sorted(building_zones),
            "zones": [{k: z[k] for k in ("id", "name", "kind", "date", "repaired") if k in z} for z in found]}


def build_requests(root, footprints=None):
    from pyproj import Transformer
    from shapely.geometry import Point, shape
    from shapely.ops import transform

    project = Transformer.from_crs(4326, 5186, always_xy=True).transform
    locations = {r["학교ID"]: r for r in read_csv(Path(root) / "loc/loc.csv")}
    links = read_csv(Path(root) / "link/link.csv")
    by_zone = {}
    for row in links:
        by_zone.setdefault(row["학구ID"], []).append(row)
    polygons = {"elem": read_zones(root, "elem"), "middle": read_zones(root, "mid"), "high": read_zones(root, "high")}
    data = {"checked": dt.date.today().isoformat(), "source": SOURCE, "complexes": {}}
    for cid, (lat, lon, _) in COMPLEXES.items():
        point = Point(*project(lon, lat))
        outline = (footprints or {}).get(cid)
        footprint = transform(project, shape(outline)) if outline else None
        buildings = [Point(*project(*p)) for p in outline.get("building_points", [])] if outline else []
        # Large complexes can have several landuse polygons separated by a road;
        # their representative shop/entrance point may lie in that small gap.
        if footprint is not None and (not footprint.is_valid or footprint.is_empty or footprint.distance(point) > 100):
            raise ValueError(f"Invalid footprint or far from representative point: {cid}")
        entry = {"lat": lat, "lon": lon, "levels": {}}
        for level, label in LEVELS:
            matched = match_zones(point, polygons[level], footprint, building_points=buildings)
            candidates, missing = {}, []
            for zone in matched["zones"]:
                rows = by_zone.get(zone["id"], [])
                if not rows:
                    missing.append(zone["id"])
                for row in rows:
                    if row["데이터기준일자"] != zone["date"]:
                        missing.append(zone["id"] + ":source_date_mismatch")
                    if row["학교급구분"] != label:
                        continue
                    sid = row["학교ID"]
                    loc = locations.get(sid)
                    if not loc or not loc.get("위도") or not loc.get("경도") or loc.get("운영상태") != "운영":
                        missing.append(sid)
                        continue
                    a, b = float(loc["위도"]), float(loc["경도"])
                    candidates[sid] = {"id": sid, "name": loc["학교명"], "lat": a, "lon": b,
                                       "air": round(meters((lat, lon), (a, b))), "date": loc["데이터기준일자"]}
            matched["candidates"] = sorted(candidates.values(), key=lambda s: (s["air"], s["id"]))
            matched["missing"] = sorted(set(missing))
            matched["source"] = SOURCE
            matched["checked"] = data["checked"]
            if level == "elem" and len(candidates) > 1:
                matched["multiple"] = True
                matched["status"] = "pending"
            if missing or not candidates or level == "high":
                matched["status"] = "pending"
            # School-group membership is not an individual assignment (sex,
            # primary school, applications and lottery rules can still apply).
            matched["selection"] = "zone_candidate" if level == "middle" else "zone_school"
            if level == "high":
                matched["selection"] = "unresolved"
            entry["levels"][level] = matched
        data["complexes"][cid] = entry
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--footprints", type=Path)
    args = parser.parse_args()
    footprints = json.loads(args.footprints.read_text()) if args.footprints else None
    data = build_requests(args.source, footprints)
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    for cid, entry in data["complexes"].items():
        print(cid, {level: {"status": row["status"], "zones": [z["name"] for z in row["zones"]],
                            "schools": [s["name"] for s in row["candidates"]], "boundary_m": row["boundary_m"]}
                    for level, row in entry["levels"].items()})


if __name__ == "__main__":
    main()
