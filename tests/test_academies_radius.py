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
