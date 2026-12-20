from unittest import TestCase

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from aptwatch.tmap_routes import apply, collect, facility_counts, markdown, pedestrian_facilities


def point(turn, kind="GP"):
    return {"geometry": {"type": "Point", "coordinates": [127, 37.5]},
            "properties": {"turnType": turn, "pointType": kind}}


def line(facility=None):
    return {"geometry": {"type": "LineString", "coordinates": [[127, 37.5], [127.001, 37.501]]},
            "properties": {} if facility is None else {"facilityType": facility}}


def route(*steps, facility=None):
    start = point(200, "SP")
    start["properties"].update(totalDistance=1242, totalTime=1036)
    return {"type": "FeatureCollection", "features": [start, *steps, line(facility), point(201, "EP")]}


class TmapPedestrianMockTest(TestCase):
    def test_crosswalk_turns_and_footbridge_segment(self):
        for turn in range(211, 218):
            with self.subTest(turn=turn):
                flags = pedestrian_facilities(route(point(turn), facility="12"))
                self.assertEqual(flags, {"crosswalk_indicated": True, "footbridge_indicated": True})

    def test_footbridge_turn_and_crosswalk_segment(self):
        flags = pedestrian_facilities(route(point("125"), facility=15))
        self.assertEqual(flags, {"crosswalk_indicated": True, "footbridge_indicated": True})

    def test_underpass_and_elevator_do_not_count_as_bridge(self):
        flags = pedestrian_facilities(route(point(126), point(218), facility=14))
        self.assertEqual(flags, {"crosswalk_indicated": False, "footbridge_indicated": False})

    def test_no_facility_metadata_and_truncation_are_distinct(self):
        self.assertEqual(pedestrian_facilities(route()), {"crosswalk_indicated": None, "footbridge_indicated": None})
        partial = route(point(212), facility=12)
        partial["features"].insert(-2, route()["features"][1])
        self.assertEqual(pedestrian_facilities(partial), {"crosswalk_indicated": True, "footbridge_indicated": True})
        partial["features"][-2]["properties"]["facilityType"] = 11
        self.assertEqual(pedestrian_facilities(partial), {"crosswalk_indicated": True, "footbridge_indicated": None})
        broken = route()
        broken["features"].pop()
        with self.assertRaises(ValueError):
            pedestrian_facilities(broken)

    def test_counts_merge_point_and_segment_of_same_facility(self):
        # crosswalk point + its segment, a second crosswalk, a footbridge seen only as a
        # segment run of two, and an underpass seen only as a guidance point.
        r = route(point(211), line(15), point(11), line(11), point(216), line(15), line(12), line(12),
                  point(126), line(11), facility=11)
        c = facility_counts(r)
        self.assertEqual((c["crosswalk"], c["footbridge"], c["underpass"]), (2, 1, 1))
        self.assertEqual((c["m"], c["min"]), (1242, 17))
        # two crosswalks back to back: one segment run, two guidance points
        back = route(point(211), line(15), point(212), line(15), facility=11)
        self.assertEqual(facility_counts(back)["crosswalk"], 2)
        no_totals = route()
        del no_totals["features"][0]["properties"]["totalTime"]
        with self.assertRaises(ValueError):
            facility_counts(no_totals)

    def data(self):
        return {"complexes": {"helio": {"lat": 37.4974, "lon": 127.1074, "schools": {
            "elem": {"name": "가락초", "lat": 37.49, "lon": 127.10, "walk": 143},
            "middle": {"name": "해누리중", "lat": 37.498, "lon": 127.102, "walk": 621}}}}}

    def test_collect_records_failures_and_respects_call_cap(self):
        calls = []
        def fetch(target):
            calls.append(target["school"])
            if target["level"] == "middle":
                raise TimeoutError("secret-looking message")
            return route(point(211), line(15))
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "c.json"
            result = collect(self.data(), out, fetch=fetch, sleep=lambda s: None)
            saved = json.loads(out.read_text())
            with self.assertRaises(ValueError):
                collect(self.data(), out, max_calls=1, fetch=fetch, sleep=lambda s: None)
        self.assertEqual(calls, ["가락초", "해누리중"])
        self.assertEqual(saved["calls"], 2)
        self.assertEqual(result["routes"][0]["tmap"]["crosswalk"], 1)
        self.assertEqual(result["routes"][1]["error"], "TimeoutError")
        self.assertNotIn("secret", json.dumps(saved))
        self.assertIn("실패 (TimeoutError)", markdown(result))

    def test_apply_only_where_route_endpoints_still_match(self):
        data = self.data()
        rows = [{"id": "helio", "level": "elem", "school": "가락초", "start": [37.4974, 127.1074], "end": [37.49, 127.10],
                 "tmap": {"crosswalk": 1, "footbridge": 0, "underpass": 0, "m": 380, "min": 5, "turns": {}, "segments": {}}},
                {"id": "helio", "level": "middle", "school": "다른중", "start": [37.4974, 127.1074], "end": [37.498, 127.102],
                 "tmap": {"crosswalk": 3, "footbridge": 0, "underpass": 0, "m": 1, "min": 1}}]
        data["complexes"]["helio"]["schools"]["middle"]["tmap"] = {"crosswalk": 9}
        out = apply(data, {"collected": "2026-12-20", "routes": rows})["complexes"]["helio"]["schools"]
        self.assertEqual(out["elem"]["tmap"], {"crosswalk": 1, "footbridge": 0, "underpass": 0, "m": 380, "min": 5,
                                               "date": "2026-12-20"})
        self.assertNotIn("tmap", out["middle"])
        self.assertEqual(out["elem"]["walk"], 143)
