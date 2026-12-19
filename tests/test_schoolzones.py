import copy
import unittest
from unittest.mock import patch

from aptwatch import places, schoolroutes, schoolzones, web

try:
    from shapely.geometry import Point, Polygon
except ImportError:
    Point = Polygon = None


@unittest.skipIf(Point is None, "Optional GIS packages are not installed")
class SchoolPolygonTest(unittest.TestCase):
    def zone(self, geom, key="a", kind="0"):
        return {"id": key, "name": key, "kind": kind, "date": "2026-09-20", "geometry": geom}

    def test_interior_hole_and_boundary(self):
        geom = Polygon([(0, 0), (1000, 0), (1000, 1000), (0, 1000)],
                       holes=[[(400, 400), (600, 400), (600, 600), (400, 600)]])
        self.assertEqual(schoolzones.match_zones(Point(100, 100), [self.zone(geom)])["status"], "estimated")
        self.assertEqual(schoolzones.match_zones(Point(500, 500), [self.zone(geom)])["zones"], [])
        self.assertTrue(schoolzones.match_zones(Point(0, 500), [self.zone(geom)])["boundary"])

    def test_shared_and_footprint_split_are_pending(self):
        a = Polygon([(0, 0), (1000, 0), (1000, 1000), (0, 1000)])
        b = Polygon([(1000, 0), (2000, 0), (2000, 1000), (1000, 1000)])
        shared = schoolzones.match_zones(Point(500, 500), [self.zone(a, kind="1")])
        self.assertEqual((shared["status"], shared["multiple"]), ("pending", True))
        footprint = Polygon([(900, 400), (1100, 400), (1100, 600), (900, 600)])
        split = schoolzones.match_zones(Point(950, 500), [self.zone(a), self.zone(b, key="b")], footprint,
                                        building_points=[Point(950, 500), Point(1050, 500)])
        self.assertTrue(split["split"])
        self.assertEqual(split["status"], "pending")
        touched = schoolzones.match_zones(Point(950, 500), [self.zone(a), self.zone(b, key="b")], footprint)
        self.assertFalse(touched["split"])


class SchoolRouteTest(unittest.TestCase):
    def setUp(self):
        self.school = {"id": "a", "name": "배정초등학교", "lat": 37.51, "lon": 127.01, "air": 100}
        self.zone = {"status": "estimated", "selection": "zone_school", "candidates": [self.school]}
        self.requests = {"checked": "2026-12-19", "complexes": {
            "x": {"lat": 37.5, "lon": 127., "levels": {"elem": self.zone}}}}
        self.data = {"complexes": {"x": {"lat": 37.5, "lon": 127.,
            "academies": {"n": 2}, "schools": {"elem": {"name": "가까운초등학교", "walk": 100, "min": 2}}}}}

    def route(self, row):
        return {"request_digest": schoolroutes.request_digest(self.requests), "complexes": {"x": {"elem": row}}}

    def test_failed_route_never_relabels_previous_distance(self):
        out = schoolroutes.apply(self.data, self.requests, self.route({"complete": False}))
        self.assertEqual(out["complexes"]["x"]["schools"]["elem"]["name"], "가까운초등학교")
        self.assertEqual(out["complexes"]["x"]["schools"]["elem"]["basis"], "nearest")
        self.assertTrue(out["complexes"]["x"]["school_zones"]["elem"]["route_pending"])
        self.assertEqual(out["complexes"]["x"]["academies"], {"n": 2})

    def test_only_matching_route_is_applied_and_public_summary_keeps_status(self):
        good = {"complete": True, "school": {**self.school, "walk": 200, "min": 3}}
        out = schoolroutes.apply(self.data, self.requests, self.route(good))
        row = out["complexes"]["x"]
        self.assertEqual(row["schools"]["elem"]["walk"], 200)
        self.assertEqual(row["schools"]["elem"]["basis"], "zone_candidate")
        public = web._town(row)
        self.assertEqual(public["school_zones"]["elem"]["status"], "estimated")
        self.assertNotIn("lat", public["school_zones"]["elem"]["candidates"][0])
        uncertain = copy.deepcopy(self.requests)
        uncertain["complexes"]["x"]["levels"]["elem"]["status"] = "pending"
        route = {"request_digest": schoolroutes.request_digest(uncertain), "complexes": {"x": {"elem": good}}}
        out = schoolroutes.apply(self.data, uncertain, route)
        self.assertEqual(out["complexes"]["x"]["schools"]["elem"]["name"], "가까운초등학교")
        good["school"]["lat"] += 1
        out = schoolroutes.apply(self.data, self.requests, self.route(good))
        self.assertEqual(out["complexes"]["x"]["schools"]["elem"]["name"], "가까운초등학교")
        with self.assertRaises(ValueError):
            schoolroutes.apply(self.data, self.requests, {"request_digest": "stale"})
        changed = copy.deepcopy(self.requests)
        changed["complexes"]["x"]["lat"] += 1
        with self.assertRaises(ValueError):
            schoolroutes.apply(self.data, changed, {"request_digest": schoolroutes.request_digest(changed)})

    def test_route_failures_and_missing_crossing_data_stay_explicit(self):
        with patch("aptwatch.places.walk", return_value={"m": 200, "nodes": [1, 2]}), \
             patch("aptwatch.places.crossings", side_effect=RuntimeError("offline")):
            result = schoolroutes.collect_level((37.5, 127), self.zone)
        self.assertTrue(result["complete"])
        self.assertNotIn("crossings", result["school"])
        with patch("aptwatch.places.walk", side_effect=RuntimeError("offline")):
            self.assertFalse(schoolroutes.collect_level((37.5, 127), self.zone)["complete"])
        with patch("aptwatch.places.walk") as walk:
            schoolroutes.collect_level((37.5, 127), {**self.zone, "selection": "unresolved"})
            schoolroutes.collect_level((37.5, 127), {**self.zone, "status": "pending", "multiple": True})
            walk.assert_not_called()

    def test_export_includes_local_map_assets(self):
        html = web.render_html({"complexes": []})
        self.assertIn("Leaflet 1.9.4", html)
        self.assertNotIn("/*__LEAFLET_CSS__*/", html)
        # The sentinel in loadMapLibrary is intentionally retained as a string;
        # the inert script itself must contain the vendored library.
        self.assertIn('<script type="text/plain" id="leaflet-code">/* @preserve', html)
        self.assertNotIn('<script src="https://', html)

    def test_node_only_crossings_are_marked_partial_and_outage_is_not_retried(self):
        previous = places._CROSSING_WAY_RETRY_AT
        places._CROSSING_WAY_RETRY_AT = 0
        try:
            nodes = {"elements": [
                {"type": "node", "id": 1, "lat": 37.5, "lon": 127,
                 "tags": {"highway": "crossing", "crossing:signals": "yes"}},
                {"type": "node", "id": 2, "lat": 37.51, "lon": 127, "tags": {}}]}
            with patch("aptwatch.places.overpass", side_effect=RuntimeError("unavailable")) as overpass, \
                 patch("aptwatch.places._get", return_value=nodes):
                self.assertEqual(places.crossings([1, 2]), {"n": 1, "signals": 1, "partial": True})
                self.assertEqual(places.crossings([1, 2]), {"n": 1, "signals": 1, "partial": True})
                self.assertEqual(overpass.call_count, 1)
        finally:
            places._CROSSING_WAY_RETRY_AT = previous


if __name__ == "__main__":
    unittest.main()
