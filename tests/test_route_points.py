from unittest import TestCase

from aptwatch.route_points import attach, official, route_needs, seed, unify

LOCS = {
    "E1": {"id": "E1", "name": "서울가락초등학교", "kind": "초등학교", "lat": 37.5, "lon": 127.003},
    "H1": {"id": "H1", "name": "상일여자고등학교", "kind": "고등학교", "lat": 37.51, "lon": 127.0},
    "H2": {"id": "H2", "name": "상일미디어고등학교", "kind": "고등학교", "lat": 37.51, "lon": 127.0},
    "H3": {"id": "H3", "name": "금호고등학교", "kind": "고등학교", "lat": 37.5, "lon": 126.997},
    "J1": {"id": "J1", "name": "중동고등학교", "kind": "고등학교", "lat": 37.52, "lon": 127.0},
}
WALK = {"crosswalk": 1, "footbridge": 0, "underpass": 0, "m": 999, "min": 15, "date": "2026-12-20"}


class RoutePointsTest(TestCase):
    def test_official_point_by_id_name_prefix_or_shared_campus(self):
        self.assertEqual(official({"id": "H3", "name": "x", "lat": 0, "lon": 0}, "high", LOCS)["id"], "H3")
        self.assertEqual(official({"name": "가락초등학교", "lat": 37.5005, "lon": 127.003}, "elem", LOCS)["id"], "E1")
        # Two high schools on one campus point: the one sharing the name's start.
        self.assertEqual(official({"name": "상일여자중고등학교", "lat": 37.5101, "lon": 127.0}, "high", LOCS)["id"], "H1")
        self.assertIsNone(official({"name": "없는고등학교", "lat": 37.6, "lon": 127.0}, "high", LOCS))

    def data(self):
        near_h3 = {"crosswalk": 2, "footbridge": 0, "underpass": 0, "m": 651, "min": 9, "date": "2026-12-20"}
        return {"complexes": {"c": {
            "lat": 37.5, "lon": 127.0,
            "schools": {"elem": {"name": "가락초등학교", "lat": 37.5005, "lon": 127.003, "air": 270, "walk": 400,
                                 "min": 6, "tmap": WALK},  # OSM point 56m from the official one
                        "high": {"name": "금호고등학교", "lat": 37.50005, "lon": 126.99705, "air": 270,
                                 "type": "일반고", "basis": "nearest", "tmap": near_h3}},
            # same school as the pick below, OSM point 7m off: a different walk before
            "school_zones": {"high": {"candidates": [
                {"id": "H3", "name": "금호고등학교", "lat": 37.5, "lon": 126.997, "air": 265, "gender": "공학", "type": "일반고"},
                {"id": "H2", "name": "상일미디어고등학교", "lat": 37.51, "lon": 127.0, "air": 1100, "type": "특성화고"}]}},
            "gender_schools": {"high": {"son": {"id": "H3", "name": "금호고등학교", "lat": 37.5, "lon": 126.997,
                                                 "air": 265, "gender": "공학", "type": "일반고",
                                                 "tmap": {**WALK, "m": 1067}}}},
            "apply_schools": {"jasa": {"son": {"id": "J1", "name": "중동고등학교", "lat": 37.52, "lon": 127.0,
                                               "air": 2222, "gender": "공학", "type": "자사고", "tmap": WALK}}}}}}

    def test_unify_points_and_reuse_earlier_walks_by_nearest_end(self):
        cache = {}
        self.assertEqual(seed(cache, self.data()), 4)
        out = unify(self.data(), LOCS)
        e = out["complexes"]["c"]
        elem = e["schools"]["elem"]
        self.assertEqual((elem["id"], elem["name"], elem["lat"], elem["start"]), ("E1", "서울가락초등학교", 37.5, [37.5, 127.0]))
        self.assertNotIn("tmap", elem)
        # Only the school whose point moved more than 30m needs TMAP.
        self.assertEqual([n["key"] for n in route_needs(out, cache)], ["c|E1"])
        e = attach(out, cache)["complexes"]["c"]
        # Every record of 금호고 takes the walk that ended exactly at the official point.
        self.assertEqual({e["schools"]["high"]["tmap"]["m"], e["gender_schools"]["high"]["son"]["tmap"]["m"]}, {1067})
        self.assertEqual(e["apply_schools"]["jasa"]["son"]["tmap"]["m"], 999)

    def test_legacy_high_is_never_vocational(self):
        data = self.data()
        data["complexes"]["c"]["schools"]["high"] = {"name": "대경정보산업고등학교", "lat": 37.49, "lon": 127.0,
                                                     "air": 1100, "type": "특성화고", "basis": "nearest", "tmap": WALK}
        high = unify(data, LOCS)["complexes"]["c"]["schools"]["high"]
        self.assertEqual((high["id"], high["type"], high["basis"]), ("H3", "일반고", "nearest"))

    def test_refused_walk_keeps_straight_distance_and_rerun_is_stable(self):
        cache = {}
        seed(cache, self.data())
        out = unify(self.data(), LOCS)
        cache["c|E1"] = {"start": [37.5, 127.0], "end": [37.5, 127.003], "date": "2026-12-21", "error": "HTTP 400"}
        first = attach(out, cache)
        elem = first["complexes"]["c"]["schools"]["elem"]
        self.assertTrue(elem["tmap_refused"])
        self.assertNotIn("tmap", elem)
        again = unify(first, LOCS)
        self.assertEqual(route_needs(again, cache), [])
        self.assertEqual(attach(again, cache)["complexes"], first["complexes"])
