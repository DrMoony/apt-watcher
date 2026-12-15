import datetime as dt
import json
import math
import unittest

from aptwatch import db, macro, web


class MacroMathTest(unittest.TestCase):
    def test_calendar_returns_and_missing_month(self):
        jan = macro.month("2025-01")
        self.assertEqual(macro.label(jan - 1), "2024-12")
        result = macro.returns({jan: 80, jan + 11: 90, jan + 12: 100, jan + 13: 105})
        self.assertEqual(result, {jan + 12: 25})
        self.assertIsNone(macro.forward({jan: 80, jan + 11: 90}, jan, 12))

    def test_pearson_and_degenerate_inputs(self):
        self.assertAlmostEqual(macro.correlation([(1, 2), (2, 4), (3, 3)])["r"], .5)
        self.assertEqual(macro.correlation([(1, 2)]), {"r": None, "n": 1})
        self.assertIsNone(macro.correlation([(1, v) for v in range(12)])["r"])

    def test_lag_direction_and_nonoverlapping_decembers(self):
        stock = {i: math.sin(i * i) for i in range(120)}
        for lag in (-12, 0, 7, 24):
            apt = {i: stock[i - lag] for i in range(24, 108)}
            rows, peak = macro.lag_profile(stock, apt)
            self.assertEqual([r["lag"] for r in rows], list(range(-12, 25)))
            self.assertEqual((peak["lag"], peak["n"], peak["annual"]["n"]), (lag, 84, 7))
            self.assertAlmostEqual(peak["r"], 1)
            self.assertAlmostEqual(peak["annual"]["r"], 1)
        # 12월 이외의 달만 반대 방향으로 바꾼다.
        apt = {i: v if i % 12 == 11 else -v for i, v in stock.items()}
        rows, _ = macro.lag_profile(stock, apt)
        self.assertLess(rows[12]["r"], 0)
        self.assertAlmostEqual(rows[12]["annual"]["r"], 1)

    def test_rolling_needs_consecutive_months(self):
        pairs = {i: (i, -i) for i in range(73) if i != 36}
        self.assertEqual(macro.rolling(pairs), {35: -1, 72: -1})

    def test_drawdown_counts_one_event_until_recovery(self):
        prices = dict(enumerate([100, 85, 70, 91, 80, 100, 110, 93]))
        events = list(macro.drawdowns(prices))
        self.assertEqual([t for t, _ in events], [1, 7])
        self.assertAlmostEqual(events[0][1], -15)

    def test_forward_never_rebases_across_tables(self):
        old = {r: {0: 100, 1: 80, 7: 100, 8: 105} for r in macro.REGIONS}
        new = {r: {8: 10, 13: 11, 14: 12, 19: 13} for r in macro.REGIONS}
        events = macro.cases({0: 100, 1: 85, 2: 100, 8: 80}, [old, new])
        self.assertEqual(events[0]["outcomes"]["서울"], [25, None, None])
        self.assertAlmostEqual(events[1]["outcomes"]["강동"][0], 20)
        self.assertEqual(events[1]["table"], 1)

    def test_similar_band_spacing_and_unobserved_outcomes(self):
        stocks = {0: 5, 1: 10, 11: 10, 12: 15, 24: 15.1, 42: 10, 48: 10}
        levels = {0: 100, 1: 90, 11: 95, 12: 125, 13: 100, 23: 104, 24: 100, 36: 200, 48: 100}
        d = macro.similar(stocks, levels, 12)
        self.assertEqual((d["n"], d["up"]), (2, 1))
        self.assertAlmostEqual(d["min"], -20)
        self.assertAlmostEqual(d["max"], 25)
        self.assertAlmostEqual(d["median"], 2.5)
        self.assertIsNone(macro.similar(stocks, {}, 6)["median"])

    def test_trades_require_three_sales_each_month(self):
        last = {"ym": "202610", "n": 3, "median": 125}
        prev = {"ym": "202510", "n": 2, "median": 100}
        c = {"lawd": "11710", "label": "단지", "watches": [
            {"type": "84", "areaLabel": "83㎡", "monthly": [prev, last]}]}
        cutoff = macro.month("2026-12")
        self.assertFalse(macro.recent_trades([c], cutoff)["rows"])
        prev["n"] = 3
        row, = macro.recent_trades([c], cutoff)["rows"]
        self.assertEqual((row["change"], row["area"]), (25, "83㎡"))


class MacroExportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = macro.build(dt.date(2026, 12, 16))

    def test_table_gap_and_recent_window(self):
        for unit in ("usd", "krw"):
            for area in self.data[unit]["areas"].values():
                old, new = area["segments"]
                self.assertEqual((min(old["yoy"]), max(old["yoy"])), ("2004-11", "2025-03"))
                self.assertEqual(list(new["yoy"]), ["2026-03", "2026-04", "2026-05", "2026-06"])
                self.assertEqual([p["same"]["n"] for p in old["regimes"]], [12, 24, 12, 15])
                self.assertEqual(new["regimes"][0]["same"], {"r": None, "n": 4})
                self.assertEqual(len(area["rolling"]), 245 - 35)
                self.assertEqual(max(area["rollingLag"]), "2025-03")
        json.dumps(self.data, allow_nan=False)

    def test_stock_currency_and_peak(self):
        usd, krw = self.data["usd"], self.data["krw"]
        cutoff = macro.month("2026-12")
        sp = macro.read_series(macro.ROOT / "sp500_monthly.csv", "sp500_avg_close", cutoff)[None]
        fx = macro.read_series(macro.ROOT / "usdkrw_monthly.csv", "usdkrw_avg", cutoff)[None]
        expected = 100 * (sp[cutoff] * fx[cutoff] / (sp[cutoff-12] * fx[cutoff-12]) - 1)
        self.assertAlmostEqual(krw["stock"]["2026-12"], expected, places=5)
        peak = usd["areas"]["서울"]["peak"]
        self.assertEqual((peak["lag"], peak["n"], peak["annual"]["n"]), (6, 245, 21))
        self.assertAlmostEqual(peak["r"], .176414, places=6)
        self.assertAlmostEqual(peak["annual"]["r"], .070017, places=6)

    def test_export_does_not_use_future_rows(self):
        data = macro.build(dt.date(2025, 12, 1))
        self.assertEqual(max(data["usd"]["stock"]), "2025-12")
        self.assertFalse(data["usd"]["areas"]["서울"]["segments"][1]["yoy"])

    def test_embedded_dashboard_even_without_trades(self):
        conn = db.connect(":memory:")
        self.addCleanup(conn.close)
        dashboard = web.build_dashboard(conn, {}, dt.date(2026, 12, 16))
        html = web.render_html(dashboard)
        data, _ = json.JSONDecoder().raw_decode(html.split("const EMBEDDED = ", 1)[1])
        self.assertEqual(data["sp500"]["usd"]["areas"]["송파"]["peak"]["lag"], 2)
        self.assertFalse(data["sp500"]["trades"]["rows"])
        self.assertNotIn(web.DATA_PLACEHOLDER, html)
