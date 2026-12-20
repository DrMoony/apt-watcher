from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from aptwatch.academies_radius import address_key, apply, measure, public_address_points


class AcademyRadiusTest(TestCase):
    def test_exact_address_join_rejects_conflicting_coordinates(self):
        first = "서울특별시 강동구 고덕로 25"
        ambiguous = "경기도 하남시 미사강변대로 14-2"
        with TemporaryDirectory() as tmp:
            archive = Path(tmp) / "source.zip"
            with ZipFile(archive, "w") as z:
                z.writestr("store_서울_202609.csv", f"도로명주소,경도,위도\n{first},127.15,37.55\n")
                z.writestr("store_경기_202609.csv", "도로명주소,경도,위도\n"
                           f"{ambiguous},127.19,37.56\n{ambiguous},127.19,37.58\n")
            alias = address_key("서울 강동구 고덕로 025, 2층")
            conflict = address_key(ambiguous)
            points, rejected, month = public_address_points(archive, {alias, conflict})
        self.assertEqual(points, {address_key(first): (37.55, 127.15)})
        self.assertEqual(rejected, {conflict})
        self.assertEqual(month, "202609")
        self.assertNotEqual(address_key("서울 강동구 고덕로 지하25"), alias)
        self.assertNotEqual(address_key(ambiguous), address_key("경기도 하남시 미사강변대로 14"))

    def test_counts_use_distance_and_prep_only_for_cluster(self):
        center = (37.5, 127.0)
        nearby = {
            (37.502, 127.0): Counter(all=20, prep=0),
            (37.507, 127.0): Counter(all=7, prep=6),
            (37.5075, 127.0): Counter(all=5, prep=4),
            (37.52, 127.0): Counter(all=60, prep=60),
        }
        result = measure(center, nearby)
        self.assertEqual(result["radii_m"], {"500": {"all": 20, "prep": 0}, "1000": {"all": 32, "prep": 10}})
        self.assertEqual(result["nearest_prep_cluster"], {"distance_m": 778, "prep": 10})

    def test_apply_replaces_dong_count_and_flags_low_match(self):
        preview = {"collected": "2026-12-20",
                   "coverage": {"서울특별시 송파구": {"registered": 100, "matched": 86},
                                "서울특별시 성동구": {"registered": 100, "matched": 76}},
                   "complexes": {
                       "helio": {"radii_m": {"500": {"all": 74, "prep": 41}, "1000": {"all": 177, "prep": 80}},
                                 "nearest_prep_cluster": {"distance_m": 316, "prep": 28}},
                       "hi-river": {"radii_m": {"500": {"all": 1, "prep": 0}, "1000": {"all": 2, "prep": 1}},
                                    "nearest_prep_cluster": None}}}
        data = {"complexes": {"helio": {"academies": {"dong": "가락동", "n": 9, "prep": 1}, "lat": 1},
                              "hi-river": {}, "unknown": {"keep": True}}}
        out = apply(data, preview)["complexes"]
        self.assertEqual(out["helio"]["academies"], {
            "basis": "radius", "r500": 74, "prep500": 41, "r1000": 177, "prep1000": 80,
            "cluster_m": 316, "cluster_prep": 28, "area": "서울특별시 송파구", "match": 0.86,
            "partial": False, "date": "2026-12-20"})
        self.assertEqual(out["helio"]["lat"], 1)
        self.assertTrue(out["hi-river"]["academies"]["partial"])
        self.assertIsNone(out["hi-river"]["academies"]["cluster_m"])
        self.assertEqual(out["unknown"], {"keep": True})
        self.assertEqual(data["complexes"]["helio"]["academies"]["dong"], "가락동")

    def test_famous_center_is_densest_prep_point_inside_listed_dongs(self):
        from aptwatch import academies_radius as ar
        a, b, c, outside = (37.5, 127.0), (37.5005, 127.0), (37.51, 127.0), (37.5003, 127.0)
        points = {"A": a, "B": b, "C": c, "X": outside}
        regs = ([(("서울특별시", "강남구"), "A", True, "대치동")] * 3 +
                [(("서울특별시", "강남구"), "B", True, "대치동")] * 2 +
                [(("서울특별시", "강남구"), "C", True, "대치동")] * 4 +
                [(("서울특별시", "강남구"), "X", True, "역삼동")] * 50 +
                [(("서울특별시", "강남구"), "missing", True, "대치동")])
        old = ar.FAMOUS
        ar.FAMOUS = (("daechi", "대치", "서울특별시", "강남구", ("대치동",)),)
        try:
            (center,) = ar.famous_centers(regs, points)
        finally:
            ar.FAMOUS = old
        # A (3) + B (2) lie within 300m of each other; C (4) is alone; 역삼동 is ignored
        self.assertEqual((center["lat"], center["lon"]), a)
        self.assertEqual((center["prep_within_m"], center["dong_registered"], center["dong_matched"]), (5, 10, 9))
        rows = ar.famous_distances((37.509, 127.0), [center, {"id": "x", "name": "가", "lat": 37.509, "lon": 127.001}])
        self.assertEqual([r["id"] for r in rows], ["x", "daechi"])

    def test_apply_keeps_only_nearest_famous_with_matching_walk(self):
        from aptwatch.academies_radius import apply as apply_
        preview = {"collected": "2026-12-20", "coverage": {"서울특별시 송파구": {"registered": 1, "matched": 1}},
                   "famous": [{"id": "bangi", "name": "방이", "lat": 37.51, "lon": 127.12},
                              {"id": "daechi", "name": "대치", "lat": 37.5, "lon": 127.06}],
                   "complexes": {"helio": {"radii_m": {"500": {"all": 1, "prep": 1}, "1000": {"all": 2, "prep": 1}},
                                           "nearest_prep_cluster": None,
                                           "famous": [{"id": "bangi", "name": "방이", "distance_m": 2124},
                                                      {"id": "daechi", "name": "대치", "distance_m": 4300}]}}}
        data = {"complexes": {"helio": {"lat": 37.4974, "lon": 127.1074}}}
        walk = {"famous": "bangi", "start": [37.4974, 127.1074], "end": [37.51, 127.12], "date": "2026-12-20",
                "tmap": {"m": 2761, "min": 36}}
        out = apply_(data, preview, {"helio": walk})["complexes"]["helio"]["academies"]["famous"]
        self.assertEqual(out, {"name": "방이", "air": 2124, "m": 2761, "min": 36, "date": "2026-12-20"})
        moved = apply_(data, preview, {"helio": {**walk, "end": [0, 0]}})["complexes"]["helio"]["academies"]["famous"]
        self.assertEqual(moved, {"name": "방이", "air": 2124})
