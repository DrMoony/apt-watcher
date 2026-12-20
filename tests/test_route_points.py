from unittest import TestCase

from aptwatch import places
from aptwatch.route_points import attach, nearest_edge, official, route_needs, unify

# A 200m x 200m complex around (37.5, 127.0), with a school-site hole in its north-east corner.
D_LAT, D_LON = 0.0009, 0.00113
SQUARE = [[127.0 - D_LON, 37.5 - D_LAT], [127.0 + D_LON, 37.5 - D_LAT], [127.0 + D_LON, 37.5 + D_LAT],
          [127.0 - D_LON, 37.5 + D_LAT], [127.0 - D_LON, 37.5 - D_LAT]]
HOLE = [[127.0004, 37.5004], [127.0008, 37.5004], [127.0008, 37.5008], [127.0004, 37.5008], [127.0004, 37.5004]]
FOOT = {"c": {"type": "Polygon", "coordinates": [SQUARE, HOLE]}}

LOCS = {
    "E1": {"id": "E1", "name": "서울가락초등학교", "kind": "초등학교", "lat": 37.5, "lon": 127.003},
    "H1": {"id": "H1", "name": "상일여자고등학교", "kind": "고등학교", "lat": 37.51, "lon": 127.0},
    "H2": {"id": "H2", "name": "상일미디어고등학교", "kind": "고등학교", "lat": 37.51, "lon": 127.0},
    "H3": {"id": "H3", "name": "금호고등학교", "kind": "고등학교", "lat": 37.5, "lon": 126.997},
    "J1": {"id": "J1", "name": "중동고등학교", "kind": "고등학교", "lat": 37.52, "lon": 127.0},
}


class RoutePointsTest(TestCase):
    def test_official_point_by_id_name_prefix_or_shared_campus(self):
        self.assertEqual(official({"id": "H3", "name": "x", "lat": 0, "lon": 0}, "high", LOCS)["id"], "H3")
        self.assertEqual(official({"name": "가락초등학교", "lat": 37.5005, "lon": 127.003}, "elem", LOCS)["id"], "E1")
        # Two high schools on one campus point: the one sharing the name's start.
        self.assertEqual(official({"name": "상일여자중고등학교", "lat": 37.5101, "lon": 127.0}, "high", LOCS)["id"], "H1")
        self.assertIsNone(official({"name": "없는고등학교", "lat": 37.6, "lon": 127.0}, "high", LOCS))

    def test_nearest_edge_uses_outer_ring_and_school_holes(self):
        (lat, lon), inside = nearest_edge(FOOT["c"], (37.5, 127.003))  # east of the complex
        self.assertFalse(inside)
        self.assertAlmostEqual(lat, 37.5, places=5)
        self.assertAlmostEqual(lon, 127.0 + D_LON, places=5)
        (lat, lon), inside = nearest_edge(FOOT["c"], (37.5006, 127.0006))  # in the school hole
        self.assertFalse(inside)
        self.assertLess(places.meters((lat, lon), (37.5006, 127.0006)), 25)
        self.assertTrue(nearest_edge(FOOT["c"], (37.5, 127.0))[1])

    def data(self):
        tmap = {"crosswalk": 1, "footbridge": 0, "underpass": 0, "m": 999, "min": 15, "date": "2026-12-20"}
        return {"complexes": {"c": {
            "lat": 37.5, "lon": 127.0,
            "schools": {"elem": {"name": "가락초등학교", "lat": 37.5005, "lon": 127.003, "air": 270, "walk": 400,
                                 "min": 6, "tmap": tmap},
                        "high": {"name": "대경정보산업고등학교", "lat": 37.49, "lon": 127.0, "air": 1100,
                                 "type": "특성화고", "basis": "nearest", "tmap": tmap}},
            "school_zones": {"high": {"candidates": [
                {"id": "H3", "name": "금호고등학교", "lat": 37.5, "lon": 126.997, "air": 265, "gender": "공학", "type": "일반고"},
                {"id": "H2", "name": "상일미디어고등학교", "lat": 37.51, "lon": 127.0, "air": 1100, "type": "특성화고"}]}},
            "gender_schools": {"high": {"son": {"id": "H3", "name": "금호고등학교", "lat": 37.5, "lon": 126.997,
                                                 "air": 265, "gender": "공학", "type": "일반고", "tmap": tmap}}},
            "apply_schools": {"jasa": {"son": {"id": "J1", "name": "중동고등학교", "lat": 37.52, "lon": 127.0,
                                               "air": 2222, "gender": "공학", "type": "자사고", "tmap": tmap}}}}}}

    def test_unify_moves_points_drops_stale_walks_and_keeps_far_ones(self):
        out = unify(self.data(), LOCS, FOOT)
        e = out["complexes"]["c"]
        elem = e["schools"]["elem"]
        self.assertEqual((elem["id"], elem["name"], elem["lat"]), ("E1", "서울가락초등학교", 37.5))
        self.assertEqual(elem["start_basis"], "edge")
        self.assertNotIn("tmap", elem)
        self.assertLess(elem["air"], 200)
        # The legacy nearby high school is never a vocational school; it shares the pick's start.
        self.assertEqual(e["schools"]["high"]["name"], "금호고등학교")
        self.assertEqual(e["schools"]["high"]["start"], e["gender_schools"]["high"]["son"]["start"])
        far = e["apply_schools"]["jasa"]["son"]
        self.assertEqual((far["start"], far["start_basis"], far["tmap"]["m"]), ([37.5, 127.0], "center", 999))
        needs = route_needs(out, {})
        self.assertEqual(sorted(n["key"] for n in needs), ["c|E1", "c|H3"])  # one call per school

    def test_attach_shares_walks_and_marks_edge_schools(self):
        out = unify(self.data(), LOCS, FOOT)
        needs = {n["key"]: n for n in route_needs(out, {})}
        walk = {"crosswalk": 2, "footbridge": 0, "underpass": 0, "m": 410, "min": 6}
        cache = {"c|H3": {**{k: needs["c|H3"][k] for k in ("start", "end")}, "date": "2026-12-21", "tmap": walk},
                 "c|E1": {**{k: needs["c|E1"][k] for k in ("start", "end")}, "date": "2026-12-21",
                          "tmap": {**walk, "m": 3}}}
        e = attach(out, cache)["complexes"]["c"]
        self.assertEqual(e["schools"]["high"]["tmap"]["m"], 410)
        self.assertEqual(e["gender_schools"]["high"]["son"]["tmap"]["date"], "2026-12-21")
        self.assertTrue(e["schools"]["elem"]["adjacent"])
        self.assertNotIn("tmap", e["schools"]["elem"])
        # A second run with the same inputs asks for nothing and changes nothing.
        again = unify(attach(out, cache), LOCS, FOOT)
        self.assertEqual(route_needs(again, cache), [])
        self.assertEqual(attach(again, cache)["complexes"], attach(out, cache)["complexes"])
