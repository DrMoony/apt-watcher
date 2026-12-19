"""단지 주변 정보: 걸어서 가는 초·중·고 거리와 초등학교 가는 길의 횡단보도.

키 없이 쓰는 공공 자료만 쓴다.
- 학교 위치: OpenStreetMap (Overpass API)
- 도보 경로: FOSSGIS OSRM 도보 경로(routing.openstreetmap.de), 지나는 OSM 지점 번호 포함
- 횡단보도: 경로가 지나는 OSM 지점 중 highway=crossing, 또는 footway=crossing 길을 지나는지
결과는 places/neighborhood.json에 저장해 저장소에 함께 둔다. 학교는 잘 안 바뀌어서 가끔만 다시 만든다.
"""
import datetime as dt
import json
import math
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

UA = "apt-watcher-script"
OVERPASS = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter")
ROUTE = "https://routing.openstreetmap.de/routed-foot/route/v1/foot/"
OUT = Path(__file__).resolve().parent.parent / "places" / "neighborhood.json"
WALK_M_PER_MIN = 67  # 시속 4km

# 단지 대표 위치(위도, 경도)와 근거. OSM 단지 경계의 중심, 없으면 단지 안 상가·출입구 지점 근처.
COMPLEXES: Dict[str, tuple] = {
    "gracium": (37.55804, 127.16370, "OSM relation 고덕 그라시움"),
    "arteon": (37.55533, 127.16767, "OSM relation 고덕아르테온"),
    "gd-raemian-hillstate": (37.55933, 127.14839, "OSM way 고덕래미안힐스테이트"),
    "gd-shindonga": (37.55367, 127.15206, "OSM way 명일신동아아파트"),
    "foreon": (37.52650, 127.13850, "OSM 포레온 단지 안 상가 지점들의 가운데"),
    "athletes": (37.51419, 127.13378, "OSM way 올림픽선수기자촌2단지"),
    "helio": (37.49740, 127.10742, "OSM way 송파헬리오시티"),
    "parkrio": (37.52094, 127.10996, "OSM way 잠실 파크리오"),
    "els": (37.51450, 127.08150, "OSM 잠실엘스 출입구 지점들의 가운데"),
    "ricenz": (37.51433, 127.08849, "OSM relation 잠실 리센츠"),
    "trizium": (37.50969, 127.08955, "OSM relation 잠실 트리지움"),
    "jamsil-raemian-ipark": (37.51823, 127.11110, "OSM way 잠실래미안아이파크"),
    "misa-paragon": (37.56437, 127.19386, "OSM way 미사역파라곤아파트"),
    "misa-hoban": (37.56495, 127.19612, "OSM way 미사역호반써밋"),
    "hanshin-thehue": (37.55507, 127.03542, "OSM 서울숲한신더휴 단지 안 상가 지점"),
    "singeumho-xi": (37.55540, 127.01866, "OSM way 신금호파크자이아파트"),
    "geumho-parkhills": (37.55410, 127.02286, "OSM relation e편한세상금호파크힐스아파트"),
    "hi-river": (37.55138, 127.02424, "OSM way 래미안하이리버아파트"),
    "seoulsup-prugio": (37.54493, 127.02264, "OSM way 서울숲푸르지오아파트"),
    "geumho-byucksan": (37.55254, 127.02675, "OSM way 금호벽산아파트"),
}
LEVELS = (("elem", "초등학교"), ("middle", "중학교"), ("high", "고등학교"))

# 학원 수는 NEIS 학원·교습소 정보(키 필요)를 단지의 법정동으로 센다. 법정동은 그 단지 실거래 신고의 법정동이다.
NEIS = "https://open.neis.go.kr/hub/acaInsTiInfo"
SECRET = Path.home() / ".aptwatch-secrets" / "neis.env"  # NEIS_KEY=... (저장소 밖, 비공개)
ZONES = {"11710": ("B10", "송파구"), "11740": ("B10", "강동구"), "11200": ("B10", "성동구"), "41450": ("J10", "하남시")}
DONGS: Dict[str, tuple] = {
    "gracium": ("11740", "고덕동"), "arteon": ("11740", "상일동"), "gd-raemian-hillstate": ("11740", "고덕동"),
    "gd-shindonga": ("11740", "명일동"), "foreon": ("11740", "둔촌동"), "athletes": ("11710", "방이동"),
    "helio": ("11710", "가락동"), "parkrio": ("11710", "신천동"), "els": ("11710", "잠실동"), "ricenz": ("11710", "잠실동"),
    "trizium": ("11710", "잠실동"), "jamsil-raemian-ipark": ("11710", "신천동"), "misa-paragon": ("41450", "망월동"),
    "misa-hoban": ("41450", "망월동"), "hanshin-thehue": ("11200", "행당동"), "singeumho-xi": ("11200", "금호동2가"),
    "geumho-parkhills": ("11200", "금호동1가"), "hi-river": ("11200", "금호동2가"), "seoulsup-prugio": ("11200", "금호동4가"),
    "geumho-byucksan": ("11200", "금호동1가"),
}


def _get(url: str, data: Optional[bytes] = None) -> Dict:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except Exception:
            if attempt == 3:
                raise
            time.sleep(10 * (attempt + 1))


def overpass(query: str) -> List[Dict]:
    """공개 Overpass 서버가 바쁘면(504) 다른 공개 서버로 한 번 더 묻는다."""
    body = urllib.parse.urlencode({"data": query}).encode()
    for i, url in enumerate(OVERPASS):
        time.sleep(2)
        try:
            return _get(url, body)["elements"]
        except Exception:
            if i == len(OVERPASS) - 1:
                raise


def meters(a, b) -> float:
    la, lb = math.radians(a[0]), math.radians(b[0])
    x = math.radians(b[1] - a[1]) * math.cos((la + lb) / 2)
    return 6371000 * math.hypot(x, lb - la)


def schools_near(lat: float, lon: float, radius: int = 2500) -> Dict[str, List[Dict]]:
    els = overpass(f'[out:json][timeout:90];nwr["amenity"="school"]["name"](around:{radius},{lat},{lon});out center tags;')
    found: Dict[str, Dict] = {}
    for e in els:
        name = e["tags"]["name"].replace(" ", "")
        c = e.get("center") or e
        p = (c["lat"], c["lon"])
        d = meters((lat, lon), p)
        if name not in found or d < found[name]["air"]:
            found[name] = {"name": name, "lat": p[0], "lon": p[1], "air": round(d)}
    out = {}
    for key, suffix in LEVELS:
        out[key] = sorted((s for s in found.values() if s["name"].endswith(suffix)), key=lambda s: s["air"])
    return out


def walk(a, b) -> Optional[Dict]:
    time.sleep(1)
    d = _get(f"{ROUTE}{a[1]},{a[0]};{b[1]},{b[0]}?overview=false&annotations=nodes&steps=false")
    if d.get("code") != "Ok" or not d.get("routes"):
        return None
    r = d["routes"][0]
    nodes = []
    for leg in r["legs"]:
        for n in leg["annotation"]["nodes"]:
            n = int(n)
            if not nodes or nodes[-1] != n:
                nodes.append(n)
    return {"m": round(r["distance"]), "nodes": nodes}


def crossings(nodes: List[int]) -> Dict:
    """경로가 지나는 횡단보도 수. 같은 횡단보도의 양 끝·가운데 지점은 한 번만 센다."""
    if not nodes:
        return {"n": 0, "signals": 0}
    ids = ",".join(map(str, nodes))
    els = overpass(f'[out:json][timeout:90];node(id:{ids})->.r;'
                   f'(node.r["highway"="crossing"];way(bn.r)["footway"="crossing"];way(bn.r)["highway"="crossing"];);out tags geom;')
    route = set(nodes)
    places, signals = [], []
    def add(p, signal):
        if all(meters(p, q) > 20 for q in places):
            places.append(p)
            signals.append(signal)
    for e in els:
        t = e.get("tags", {})
        signal = t.get("crossing") == "traffic_signals" or t.get("crossing_ref") == "traffic_signals"
        if e["type"] == "node":
            add((e["lat"], e["lon"]), signal)
        else:
            # 횡단보도 길은 경로가 그 길의 두 지점 이상을 지날 때만 건넌 것으로 본다
            on = [g for n, g in zip(e.get("nodes", []), e.get("geometry", [])) if n in route]
            if len(on) >= 2:
                add((on[0]["lat"], on[0]["lon"]), signal)
    return {"n": len(places), "signals": sum(signals)}


def build(ids: Optional[List[str]] = None) -> Dict:
    """ids를 주면 그 단지만 다시 만든다. 안 주면 아직 없는 단지만 만든다. 단지마다 바로 저장한다."""
    data = json.loads(OUT.read_text()) if OUT.exists() else {"complexes": {}}
    for cid, (lat, lon, source) in COMPLEXES.items():
        if (ids and cid not in ids) or (not ids and cid in data["complexes"]):
            continue
        near = schools_near(lat, lon)
        entry = {"lat": lat, "lon": lon, "source": source, "schools": {}}
        for key, _ in LEVELS:
            best = None
            for s in near[key][:3]:  # 직선으로 가까운 세 곳을 걸어 보고 가장 가까운 곳
                w = walk((lat, lon), (s["lat"], s["lon"]))
                if w and (best is None or w["m"] < best["walk"]["m"]):
                    best = {**s, "walk": w}
            if not best:
                continue
            row = {"name": best["name"], "walk": best["walk"]["m"], "min": max(1, round(best["walk"]["m"] / WALK_M_PER_MIN)),
                   "air": best["air"], "lat": best["lat"], "lon": best["lon"]}
            if key == "elem":
                row["crossings"] = crossings(best["walk"]["nodes"])
            entry["schools"][key] = row
        data["complexes"][cid] = entry
        data["generated"] = dt.date.today().isoformat()
        OUT.parent.mkdir(exist_ok=True)
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
        print(cid, {k: (v["name"], v["walk"], v.get("crossings")) for k, v in entry["schools"].items()}, flush=True)
    return data


def neis_key() -> str:
    import os
    if os.environ.get("NEIS_KEY"):
        return os.environ["NEIS_KEY"]
    for line in SECRET.read_text().splitlines():
        if line.startswith("NEIS_KEY="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError(f"NEIS 키가 없어요: {SECRET}")


def academies(office: str, zone: str, key: str) -> List[Dict]:
    """한 구(시)의 학원·교습소 전체. 1,000건씩 넘겨 받는다."""
    rows, page = [], 1
    while True:
        q = urllib.parse.urlencode({"KEY": key, "Type": "json", "pIndex": page, "pSize": 1000,
                                    "ATPT_OFCDC_SC_CODE": office, "ADMST_ZONE_NM": zone})
        d = _get(f"{NEIS}?{q}")
        body = d.get("acaInsTiInfo")
        if not body:
            code = (d.get("RESULT") or {}).get("CODE")
            if code == "INFO-200":  # 더 없음
                break
            raise RuntimeError(f"NEIS 응답 이상: {code} {(d.get('RESULT') or {}).get('MESSAGE')}")
        part = body[1]["row"]
        rows += part
        if len(rows) >= body[0]["head"][0]["list_total_count"] or not part:
            break
        page += 1
        time.sleep(0.5)
    return rows


def academy_dong(row: Dict) -> Optional[str]:
    """도로명주소 뒤 괄호의 법정동. 예: ", 101호(장지동)" → 장지동, "(금호동2가, 래미안하이리버)" → 금호동2가"""
    m = re.search(r"\(([^,()]*?(?:동|가))(?:[,)])", row.get("FA_RDNDA") or "")
    return m.group(1).strip() if m else None


def count_academies(rows: List[Dict]) -> Dict[str, Dict[str, int]]:
    out: Dict[str, Dict[str, int]] = {}
    for r in rows:
        if r.get("REG_STTUS_NM") != "개원":
            continue
        dong = academy_dong(r)
        if not dong:
            continue
        c = out.setdefault(dong, {"n": 0, "prep": 0})
        c["n"] += 1
        c["prep"] += r.get("REALM_SC_NM") == "입시.검정 및 보습"
    return out


def build_academies() -> Dict:
    """단지마다 같은 법정동의 학원·교습소 수(개원)를 places/neighborhood.json에 넣는다."""
    data = json.loads(OUT.read_text()) if OUT.exists() else {"complexes": {}}
    key = neis_key()
    counts = {}
    for lawd, (office, zone) in ZONES.items():
        counts[lawd] = count_academies(academies(office, zone, key))
        print(zone, sum(c["n"] for c in counts[lawd].values()), "곳", flush=True)
    today = dt.date.today().isoformat()
    for cid, (lawd, dong) in DONGS.items():
        if cid not in data["complexes"]:
            continue
        c = counts[lawd].get(dong, {"n": 0, "prep": 0})
        data["complexes"][cid]["academies"] = {"dong": dong, "n": c["n"], "prep": c["prep"], "date": today}
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    return data


def load() -> Dict:
    return json.loads(OUT.read_text()) if OUT.exists() else {}


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["academies"]:
        build_academies()
    else:
        build(sys.argv[1:] or None)
