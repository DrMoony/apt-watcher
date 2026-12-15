import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from aptwatch import asks, db, report, web


class CheapestTest(unittest.TestCase):
    watch = report.Watch(id="x-84", label="x", lawd_cd="1", apt_names=["x"], area_min=83, area_max=85)
    home = dict(id="private-id", price=200000, area=84, dong="private-building", floor="21",
                floors=30, dir="남향", same="5", confirmed="20261214", desc="급매 즉시 입주 가능 private-text")

    def series(self, *days):
        snaps = [{"complexName": "x", "_date": f"2026-12-{15 + i}", "articles": arts}
                 for i, arts in enumerate(days) if arts is not None]
        return asks.watch_series(snaps[::-1], {"label": "x"}, self.watch)

    def test_public_fields_and_ties(self):
        older = dict(self.home, id="old", floor="10", dir="동향", same=9, confirmed="20261213",
                     desc="올수리", tags=["private-tag"])
        higher = dict(older, id="high", floor="11", price=202000)
        row, = self.series([older, self.home, higher, dict(self.home, price=201000)])
        self.assertEqual(row["cheapest"], dict(floorBand="고", direction="남향", agents=5,
                         confirmedDays=1, tenant=False, tags=["급매", "입주 가능"], days=1, ties=2,
                         nextGap=0, higherGap=2000, delta=None))
        self.assertEqual((row["rawCount"], row["n"]), (4, 3))
        self.assertNotIn("private", json.dumps(row))
        self.assertNotIn('"21"', json.dumps(row))
        self.assertNotIn("f", row)

    def test_each_scope_and_general_only_transition(self):
        low = dict(self.home, id="low", price=190000, floor="저", desc="전세 낀 매물, 즉시 입주 불가")
        first, second, third = self.series([self.home, low], [self.home, dict(low, price=188000)], [self.home])
        self.assertTrue(first["x"]["cheapest"]["tenant"])
        self.assertEqual(first["x"]["cheapest"]["tags"], [])
        self.assertEqual(second["cheapest"]["delta"], -2000)
        self.assertEqual(second["x"]["cheapest"]["days"], 1)
        self.assertEqual(second["x"]["cheapest"]["delta"], -2000)
        self.assertEqual(second["f"]["cheapest"]["delta"], 0)
        self.assertEqual(second["f"]["cheapest"]["days"], 2)
        self.assertEqual(third["cheapest"]["delta"], 12000)
        self.assertEqual(third["f"]["cheapest"]["delta"], 0)
        self.assertNotIn("x", third)

    def test_all_excluded_and_new_regular(self):
        low = dict(self.home, id="low", floor="3", price=180000)
        first, second = self.series([low], [self.home])
        self.assertIsNone(first["f"])
        self.assertEqual(first["x"]["cheapest"]["floorBand"], "저")
        self.assertIsNone(second["f"]["cheapest"]["delta"])

    def test_previous_nonminimum_and_relisted_home(self):
        old = dict(self.home, id="old", price=190000, floor="11")
        _, second, third = self.series([old, self.home], [dict(self.home, id="new")],
                                        [dict(self.home, id="other", dir="동향")])
        self.assertEqual((second["cheapest"]["days"], second["cheapest"]["delta"]), (2, 10000))
        self.assertEqual(third["cheapest"]["days"], 1)
        self.assertNotIn("_days", self.home)

    def test_duplicate_ads_keep_latest_confirmation_and_prior_id(self):
        first = dict(self.home, floor="고", confirmed="20261215")
        other = dict(first, id="other", confirmed="20261210")
        yesterday, today = self.series([other, first], [dict(other, confirmed="20261216"), first])
        self.assertEqual(yesterday["n"], 1)
        self.assertEqual(yesterday["cheapest"]["confirmedDays"], 0)
        self.assertEqual(today["cheapest"]["days"], 2)
        self.assertEqual(today["cheapest"]["confirmedDays"], 0)

    def test_band_only_needs_same_id_and_consecutive_dates(self):
        a = dict(self.home, floor="중")
        b = dict(a, id="new")
        rows = self.series([a], [a], [b], None, [b], [], [b])
        self.assertEqual([r["cheapest"]["days"] for r in rows if r["n"]], [1, 2, 1, 1, 1])
        self.assertIsNone(rows[3]["cheapest"]["delta"])
        self.assertIsNone(rows[-1]["cheapest"]["delta"])
        self.assertNotIn("cheapest", rows[4])

    def test_unavailable_values(self):
        for day in ("20260230", "20261216", None):
            row, = self.series([dict(self.home, floor="private", confirmed=day, same=0, dir="private")])
            for field in ("floorBand", "confirmedDays", "agents", "direction", "nextGap", "higherGap"):
                self.assertIsNone(row["cheapest"][field])

    def test_dashboard_ids_and_optional_indicators(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "_ids.json").write_text('{"x":{"no":"123","name":"private"}}')
            cfg = {"asks_dir": tmp, "complexes": [dict(id="x", label="x", apt_names=["x"], lawd_cd="1")]}
            d = web.build_dashboard(db.connect(":memory:"), cfg, dt.date(2026, 12, 16))
            self.assertEqual(d["complexes"][0]["naverId"], "123")
            self.assertEqual(d["complexes"][0]["lawd"], "1")
            self.assertEqual(d["macro"], [])
            self.assertNotIn("private", json.dumps(d))
