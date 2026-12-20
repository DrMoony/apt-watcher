"""Middle/high school gender and type from NEIS 학교기본정보, and picks per student gender.

python -m aptwatch.school_types LOC_CSV [--max-calls 80] [--plan]

LOC_CSV is the official school location file (학교ID, 학교명, 시도교육청명, 위도, 경도),
kept outside the repository. NEIS fields: COEDU_SC_NM (남/여/남여공학), HS_SC_NM
(일반고/자율고/특목고/특성화고), FOND_SC_NM (사립 자율고 = 자사고, 공립 = 자공고) and
SPCLY_PURPS_HS_ORD_NM (특목고 계열). Only derived tags, picks and TMAP counts are stored.
"""
import argparse
import copy
import csv
import datetime as dt
import json
import re
import time
import urllib.parse
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

from . import places, tmap_routes

NEIS_SCHOOL = "https://open.neis.go.kr/hub/schoolInfo"
OFFICES = {"B10": "서울특별시교육청", "J10": "경기도교육청"}
KINDS = (("middle", "중학교"), ("high", "고등학교"))
GENDER = {"남": "남", "여": "여", "남여공학": "공학"}
SPECIAL = {"외국어계열": "외고", "과학계열": "과고", "국제계열": "국제고", "예술계열": "예고", "체육계열": "체고",
           "산업수요 맞춤형 고등학교": "마이스터고"}
APPLY_SPECIAL = {"외고", "과고", "국제고"}
POOL = {"middle": {"일반중"}, "high": {"일반고", "자공고"}}
STUDENTS = {"son": {"남", "공학"}, "daughter": {"여", "공학"}}
WALK_LIMIT_M = 3000  # 지원해서 가는 학교는 이보다 멀면 직선거리만 둔다
CACHE = tmap_routes.PREVIEW.parent / "school-gender-tmap.json"
MAX_CALLS = 80


def classify(row: Dict) -> Dict:
    name = row["SCHUL_NM"]
    gender = GENDER.get(row.get("COEDU_SC_NM") or "")
    if row["SCHUL_KND_SC_NM"] == "중학교":
        kind = next((k for k in ("국제중", "예술중", "체육중") if k in name), "일반중")
        return {"gender": gender, "type": kind}
    hs = row.get("HS_SC_NM")
    if hs == "자율고":
        kind, sub = ("자사고" if row.get("FOND_SC_NM") == "사립" else "자공고"), None
    elif hs == "특목고":
        kind, sub = "특목고", SPECIAL.get(row.get("SPCLY_PURPS_HS_ORD_NM") or "")
    elif hs in ("일반고", "특성화고"):
        kind, sub = hs, None
    else:
        kind, sub = None, None
    out = {"gender": gender, "type": kind}
    if sub:
        out["sub"] = sub
    return out


def fetch_neis(key: str, get=None) -> List[Dict]:
    get = get or places._get
    rows = []
    for office in OFFICES:
        for _, kind in KINDS:
            page = 1
            while True:
                q = urllib.parse.urlencode({"KEY": key, "Type": "json", "pIndex": page, "pSize": 1000,
                                            "ATPT_OFCDC_SC_CODE": office, "SCHUL_KND_SC_NM": kind})
                body = get(f"{NEIS_SCHOOL}?{q}").get("schoolInfo")
                if not body:
                    raise RuntimeError(f"NEIS schoolInfo failed for {office} {kind}")
                part = body[1]["row"]
                rows += part
                if page * 1000 >= body[0]["head"][0]["list_total_count"] or not part:
                    break
                page += 1
                time.sleep(0.5)
    return rows


def read_locations(path: Path) -> Dict[str, Dict]:
    offices = {v: k for k, v in OFFICES.items()}
    out = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            office = offices.get(r["시도교육청명"])
            if not office or r.get("운영상태") != "운영" or r["학교급구분"] not in ("중학교", "고등학교"):
                continue
            try:
                lat, lon = float(r["위도"]), float(r["경도"])
            except ValueError:
                continue
            out[r["학교ID"]] = {"id": r["학교ID"], "name": r["학교명"], "office": office, "lat": lat, "lon": lon,
                                "address": r.get("소재지도로명주소", "")}
    return out


def directory(neis_rows: List[Dict], locations: Dict[str, Dict]) -> Dict:
    """Join NEIS tags to location ids by (office, exact name). Ambiguous names stay untagged."""
    by_name: Dict[tuple, List[Dict]] = {}
    for row in neis_rows:
        by_name.setdefault((row["ATPT_OFCDC_SC_CODE"], row["SCHUL_NM"]), []).append(row)
    tags = {key: classify(rows[0]) for key, rows in by_name.items() if len(rows) == 1}
    schools = []
    for loc in locations.values():
        tag = tags.get((loc["office"], loc["name"]))
        if tag:
            schools.append({**loc, **tag})
    return {"tags": tags, "schools": schools}


def complex_office(cid: str) -> str:
    return places.ZONES[places.DONGS[cid][0]][0]


def complex_city(cid: str) -> str:
    return places.ZONES[places.DONGS[cid][0]][1]


def tag_of(directory_: Dict, office: str, name: str, point=None) -> Optional[Dict]:
    """Exact (office, name) first; map names (e.g. OSM) fall back to the one same-level school within 150m."""
    tag = directory_["tags"].get((office, name))
    if tag or point is None:
        return tag
    kind = "중학교" if name.endswith("중학교") else "고등학교"
    near = [s for s in directory_["schools"] if s["office"] == office and s["name"].endswith(kind)
            and places.meters(point, (s["lat"], s["lon"])) <= 150]
    if len(near) != 1:
        return None
    return {k: near[0][k] for k in ("gender", "type", "sub") if k in near[0]} | {"neis_name": near[0]["name"]}


def _pick(pool: List[Dict], allowed: set) -> Optional[Dict]:
    eligible = [s for s in pool if s.get("gender") in allowed]
    return min(eligible, key=lambda s: (s["air"], s["id"])) if eligible else None


def plan(data: Dict, directory_: Dict) -> Dict:
    """Tag schools, then choose per complex: son/daughter picks per level and the nearest 지원 schools."""
    result = copy.deepcopy(data)
    untagged = set()
    by_id = {s["id"]: s for s in directory_["schools"]}
    for cid, entry in result["complexes"].items():
        office = complex_office(cid)
        start = (entry["lat"], entry["lon"])
        for level, _ in KINDS:
            school = entry.get("schools", {}).get(level)
            if school:
                tag = tag_of(directory_, office, school["name"], (school["lat"], school["lon"]))
                if tag:
                    school.update(tag)
                else:
                    untagged.add(school["name"])
            zone = entry.get("school_zones", {}).get(level, {})
            pool, basis = [], "zone_candidate"
            for cand in zone.get("candidates", []):
                tag = tag_of(directory_, office, cand["name"])
                if tag:
                    cand.update(tag)
                else:
                    untagged.add(cand["name"])
                if tag and tag["type"] in POOL[level]:
                    pool.append(cand)
            if not zone.get("candidates"):
                # No assignment pool (e.g. a non-equalized city): nearby general schools in the same city.
                basis = "nearby"
                kind = "중학교" if level == "middle" else "고등학교"
                pool = [{"id": s["id"], "name": s["name"], "lat": s["lat"], "lon": s["lon"],
                         "air": round(places.meters(start, (s["lat"], s["lon"]))), "gender": s["gender"],
                         "type": s["type"]}
                        for s in directory_["schools"]
                        if s["office"] == office and complex_city(cid) in s["address"]
                        and s["name"].endswith(kind) and s["type"] in POOL[level]]
            picks = {}
            routed = entry.get("schools", {}).get(level)
            for student, allowed in STUDENTS.items():
                # The routed zone school was chosen by walking distance; keep it when it fits.
                same = [c for c in pool if routed and routed.get("basis") == "zone_candidate"
                        and c.get("id") == routed.get("id") and c.get("gender") in allowed]
                p = same[0] if same else _pick(pool, allowed)
                if p:
                    picks[student] = {k: p[k] for k in ("id", "name", "lat", "lon", "air", "gender", "type")}
                    picks[student]["basis"] = basis
            entry.setdefault("gender_schools", {})[level] = picks
        applied = {}
        for key, test in (("jasa", lambda s: s["type"] == "자사고"),
                          ("special", lambda s: s["type"] == "특목고" and s.get("sub") in APPLY_SPECIAL)):
            options = [{**s, "air": round(places.meters(start, (s["lat"], s["lon"])))}
                       for s in directory_["schools"] if test(s) and s["name"].endswith("고등학교")]
            for student, allowed in STUDENTS.items():
                best = _pick(options, allowed)
                if best:
                    row = {k: best[k] for k in ("id", "name", "lat", "lon", "air", "gender", "type")}
                    if best.get("sub"):
                        row["sub"] = best["sub"]
                    applied.setdefault(key, {})[student] = row
        entry["apply_schools"] = applied
    result["school_types_checked"] = dt.date.today().isoformat()
    return {"data": result, "untagged": sorted(untagged)}


def _close(a, b, limit=30) -> bool:
    return places.meters(tuple(a), tuple(b)) <= limit


def route_needs(data: Dict, cache: Dict) -> List[Dict]:
    """Routes still missing: not cached and not the same as an already routed school."""
    needs, seen = [], set()
    for cid, entry in data["complexes"].items():
        start = [entry["lat"], entry["lon"]]
        picks = [p for level in entry.get("gender_schools", {}).values() for p in level.values()]
        picks += [p for kind in entry.get("apply_schools", {}).values() for p in kind.values()
                  if p["air"] <= WALK_LIMIT_M]
        for p in picks:
            key = f"{cid}|{p['id']}"
            if key in seen or existing_walk(entry, p) or cached(cache, key, p.get("start") or start, p):
                continue
            seen.add(key)
            needs.append({"key": key, "id": cid, "label": cid, "school": p["name"], "start": p.get("start") or start,
                          "end": [p["lat"], p["lon"]]})
    return needs


def existing_walk(entry: Dict, pick: Dict) -> Optional[Dict]:
    for school in entry.get("schools", {}).values():
        if school.get("tmap") and school["name"] == pick["name"] and _close([school["lat"], school["lon"]],
                                                                             [pick["lat"], pick["lon"]]) \
                and school.get("start") == pick.get("start"):
            return school["tmap"]
    return None


def cached(cache: Dict, key: str, start, pick: Dict) -> Optional[Dict]:
    row = cache.get(key)
    if row and row.get("tmap") and row["start"] == start and row["end"] == [pick["lat"], pick["lon"]]:
        return {**row["tmap"], "date": row["date"]}
    return None


def attach_walks(data: Dict, cache: Dict) -> Dict:
    result = copy.deepcopy(data)
    keep = ("crosswalk", "footbridge", "underpass", "m", "min", "date")
    for cid, entry in result["complexes"].items():
        start = [entry["lat"], entry["lon"]]
        picks = [(p, True) for level in entry.get("gender_schools", {}).values() for p in level.values()]
        picks += [(p, p["air"] <= WALK_LIMIT_M) for kind in entry.get("apply_schools", {}).values()
                  for p in kind.values()]
        for p, walkable in picks:
            walk = walkable and (existing_walk(entry, p) or cached(cache, f"{cid}|{p['id']}", p.get("start") or start, p))
            if walk:
                p["tmap"] = {k: walk[k] for k in keep if k in walk}
            else:
                p.pop("tmap", None)
    return result


def fetch_walks(needs: List[Dict], cache: Dict, max_calls: int = MAX_CALLS, fetch=None, sleep=time.sleep) -> Dict:
    if len(needs) > max_calls:
        raise ValueError(f"{len(needs)} new routes exceed the {max_calls}-call limit")
    if not needs:
        return {"calls": 0, "failed": []}
    tmp = tmap_routes.PREVIEW.parent / "_school-gender-run.json"
    run = tmap_routes.collect({}, tmp, max_calls, fetch=fetch, sleep=sleep, targets=needs)
    tmp.unlink()
    failed = []
    for target, row in zip(needs, run["routes"]):
        entry = {"start": target["start"], "end": target["end"], "date": run["collected"], "school": target["school"]}
        if row.get("tmap"):
            entry["tmap"] = {k: row["tmap"][k] for k in ("crosswalk", "footbridge", "underpass", "m", "min")}
        else:
            entry["error"] = row.get("error")
            failed.append(target["key"])
        cache[target["key"]] = entry
    return {"calls": run["calls"], "failed": failed}


def markdown(data: Dict, untagged: List[str], neis_rows: List[Dict], calls: int, failed: List[str]) -> str:
    level_counts = {level: Counter() for level, _ in KINDS}
    seen = set()
    for entry in data["complexes"].values():
        for level, _ in KINDS:
            schools = list(entry.get("school_zones", {}).get(level, {}).get("candidates", []))
            if entry.get("schools", {}).get(level):
                schools.append(entry["schools"][level])
            for s in schools:
                if (level, s["name"]) in seen or not s.get("type"):
                    continue
                seen.add((level, s["name"]))
                level_counts[level][(s["type"], s.get("gender"))] += 1
    rows = ["# 중·고등학교 성별·유형 검토", "",
            f"NEIS 학교기본정보({data['school_types_checked']} 조회, 서울·경기 중·고 {len(neis_rows):,}곳)에서 "
            "남녀공학 구분과 고등학교 구분을 가져와 단지 화면에 나오는 학교에 붙였어요. "
            "사립 자율고는 자사고, 공립 자율고는 자공고로 나눴어요.", "",
            "| 학교급 | 유형 | 남 | 여 | 공학 |", "|---|---|---:|---:|---:|"]
    for level, label in KINDS:
        types = sorted({t for t, _ in level_counts[level]})
        for t in types:
            c = level_counts[level]
            rows.append(f"| {label} | {t} | {c[(t, '남')]} | {c[(t, '여')]} | {c[(t, '공학')]} |")
    rows += ["", f"새로 부른 TMAP 경로는 {calls}번이에요." + (f" 실패: {', '.join(failed)}" if failed else ""), ""]
    rows += ["NEIS에서 유형을 찾지 못한 학교(이름이 정확히 맞지 않거나 같은 이름이 여럿인 곳): "
             + (", ".join(untagged) if untagged else "없어요"), ""]
    rows += ["| 단지 | 아들 중 | 딸 중 | 아들 고 | 딸 고 | 자사고 아들/딸 | 특목고 아들/딸 |", "|---|---|---|---|---|---|---|"]

    def cell(p):
        if not p:
            return "-"
        t = p.get("tmap")
        dist = f"{t['m']:,}m·횡단 {t['crosswalk']}" if t else f"직선 {p['air']:,}m"
        return f"{p['name']}({p['gender']}) {dist}"
    def pair(kind):
        kind = kind or {}
        son, daughter = kind.get("son"), kind.get("daughter")
        if son and daughter and son["id"] == daughter["id"]:
            return cell(son)
        return f"{cell(son)} / {cell(daughter)}"
    for cid, entry in data["complexes"].items():
        g, a = entry.get("gender_schools", {}), entry.get("apply_schools", {})
        rows.append(f"| {cid} | {cell(g.get('middle', {}).get('son'))} | {cell(g.get('middle', {}).get('daughter'))} | "
                    f"{cell(g.get('high', {}).get('son'))} | {cell(g.get('high', {}).get('daughter'))} | "
                    f"{pair(a.get('jasa'))} | {pair(a.get('special'))} |")
    return "\n".join(rows) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("locations", type=Path)
    parser.add_argument("--max-calls", type=int, default=MAX_CALLS)
    parser.add_argument("--plan", action="store_true", help="count new TMAP routes without calling TMAP")
    args = parser.parse_args()
    neis_rows = fetch_neis(places.neis_key())
    directory_ = directory(neis_rows, read_locations(args.locations))
    planned = plan(places.load(), directory_)
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    needs = route_needs(planned["data"], cache)
    print(f"{len(needs)} new routes, untagged {len(planned['untagged'])}", flush=True)
    if args.plan:
        return
    run = fetch_walks(needs, cache, args.max_calls)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    data = attach_walks(planned["data"], cache)
    places.OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    (CACHE.parent / "school-gender-type.md").write_text(
        markdown(data, planned["untagged"], neis_rows, run["calls"], run["failed"]), encoding="utf-8")
    print(f"{run['calls']} calls, {len(run['failed'])} failed", flush=True)


if __name__ == "__main__":
    main()
