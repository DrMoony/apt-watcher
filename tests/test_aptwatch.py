import datetime as dt
import sqlite3
import unittest
import urllib.error
import urllib.parse
from pathlib import Path

from aptwatch import db, molit, report

FIX = Path(__file__).parent / "fixtures"


def item(**kw):
    base = {"aptNm": "올림픽파크포레온", "aptSeq": "11740-9999", "umdNm": "둔촌동", "jibun": "170-1",
            "excluUseAr": "84.97", "floor": "12", "dealYear": "2026", "dealMonth": "11",
            "dealDay": "3", "dealAmount": "290,000", "dealingGbn": "중개거래", "cdealType": ""}
    base.update(kw)
    return base


def mem():
    return db.connect(":memory:")


class ParseTest(unittest.TestCase):
    def test_ok_page(self):
        page = molit.parse_page((FIX / "page_ok.xml").read_bytes())
        self.assertEqual(page.total_count, 3)
        self.assertEqual(len(page.items), 3)
        self.assertEqual(page.items[0]["aptNm"], "올림픽파크포레온")

    def test_key_error_raises(self):
        with self.assertRaisesRegex(molit.ApiError, "SERVICE_KEY_IS_NOT_REGISTERED"):
            molit.parse_page((FIX / "page_key_error.xml").read_bytes())

    def test_non_xml_raises(self):
        with self.assertRaises(molit.ApiError):
            molit.parse_page(b"<html>gateway error")

    def test_normalize(self):
        page = molit.parse_page((FIX / "page_ok.xml").read_bytes())
        a, b = db.normalize(page.items[0]), db.normalize(page.items[1])
        self.assertEqual(a["price_manwon"], 290000)
        self.assertEqual(a["deal_date"], "2026-11-03")
        self.assertIsNone(a["apt_dong"])
        self.assertEqual((a["is_direct"], a["is_cancelled"]), (0, 0))
        self.assertEqual((b["is_direct"], b["is_cancelled"]), (1, 1))

    def test_key_normalized(self):
        enc = urllib.parse.quote("abc+def/==", safe="")
        self.assertEqual(molit.normalize_key(enc), "abc+def/==")
        url = molit.build_url(enc, "11740", "202611", 1)
        self.assertIn("serviceKey=abc%2Bdef%2F%3D%3D", url)  # 이중 인코딩 없음


class FetchTest(unittest.TestCase):
    def test_pagination(self):
        def page_xml(n, total, page_no):
            items = "".join(
                f"<item><aptNm>A</aptNm><dealAmount>1</dealAmount><dealYear>2026</dealYear>"
                f"<dealMonth>1</dealMonth><dealDay>{i + 1}</dealDay></item>" for i in range(n))
            return (f"<response><header><resultCode>000</resultCode></header><body><items>{items}"
                    f"</items><pageNo>{page_no}</pageNo><totalCount>{total}</totalCount></body></response>").encode()
        calls = []

        def transport(url, timeout):
            page_no = int(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["pageNo"][0])
            calls.append(page_no)
            return page_xml(2 if page_no == 1 else 1, 3, page_no)

        res = molit.fetch_month("k", "11740", "202601", transport=transport)
        self.assertEqual(calls, [1, 2])
        self.assertTrue(res.complete)
        self.assertEqual(len(res.items), 3)

    def test_retry_then_fail(self):
        n = []

        def transport(url, timeout):
            n.append(1)
            raise urllib.error.URLError("reset")

        with self.assertRaises(ConnectionError):
            molit.fetch_page("k", "11740", "202601", 1, transport=transport, retries=2, sleep=lambda s: None)
        self.assertEqual(len(n), 3)

    def test_api_error_not_retried(self):
        n = []

        def transport(url, timeout):
            n.append(1)
            return (FIX / "page_key_error.xml").read_bytes()

        with self.assertRaises(molit.ApiError):
            molit.fetch_page("k", "11740", "202601", 1, transport=transport, sleep=lambda s: None)
        self.assertEqual(len(n), 1)


class SyncTest(unittest.TestCase):
    def test_first_pull_marked_backfill_then_new_report(self):
        conn = mem()
        db.sync_month(conn, "11740", "202611", [item()], 1, "2026-12-01")
        db.sync_month(conn, "11740", "202611", [item(), item(dealDay="20", dealAmount="245,000")], 2, "2026-12-02")
        rows = conn.execute("SELECT deal_date, first_seen, first_seen_is_backfill FROM trade ORDER BY deal_date").fetchall()
        self.assertEqual([tuple(r) for r in rows],
                         [("2026-11-03", "2026-12-01", 1), ("2026-11-20", "2026-12-02", 0)])

    def test_cancellation_and_dong_update_keep_identity(self):
        conn = mem()
        db.sync_month(conn, "11740", "202611", [item()], 1, "2026-12-01")
        st = db.sync_month(conn, "11740", "202611", [item(cdealType="O", cdealDay="26.12.05", aptDong="301")], 1, "2026-12-06")
        self.assertEqual((st["new"], st["cancelled"]), (0, 1))
        r = conn.execute("SELECT * FROM trade").fetchone()
        self.assertEqual((r["is_cancelled"], r["cancel_seen"], r["apt_dong"], r["first_seen"]),
                         (1, "2026-12-06", "301", "2026-12-01"))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM trade").fetchone()[0], 1)

    def test_removed_only_when_complete(self):
        conn = mem()
        db.sync_month(conn, "11740", "202611", [item(), item(floor="5")], 2, "2026-12-01")
        st = db.sync_month(conn, "11740", "202611", [item()], 2, "2026-12-02")  # 불완전 응답
        self.assertEqual(st["removed"], 0)
        st = db.sync_month(conn, "11740", "202611", [item()], 1, "2026-12-03")  # 완전 응답
        self.assertEqual(st["removed"], 1)
        log = [r["status"] for r in conn.execute("SELECT status FROM fetch_log ORDER BY id")]
        self.assertEqual(log, ["ok", "incomplete", "ok"])

    def test_identical_trades_kept_separately(self):
        conn = mem()
        st = db.sync_month(conn, "11740", "202611", [item(), item()], 2, "2026-12-01")
        self.assertEqual(st["new"], 2)
        st = db.sync_month(conn, "11740", "202611", [item(), item()], 2, "2026-12-02")
        self.assertEqual(st["new"], 0)

    def test_raw_payload_stored(self):
        conn = mem()
        db.sync_month(conn, "11740", "202611", [item()], 1, "2026-12-01", raw_pages=[b"<x/>"])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM raw_payload").fetchone()[0], 1)


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.conn = mem()
        self.today = dt.date(2026, 12, 13)
        items = [
            item(dealDay="3", dealAmount="290,000"),
            item(dealDay="5", dealAmount="300,000", floor="20"),
            item(dealDay="10", dealAmount="248,000", floor="3", dealingGbn="직거래"),   # 직거래: 제외
            item(dealDay="12", dealAmount="240,000", floor="2", cdealType="O"),        # 해제: 제외
            item(dealDay="15", dealAmount="249,000", floor="8"),                       # 25억 이하 유효
            item(dealDay="16", dealAmount="150,000", excluUseAr="59.98", floor="9"),   # 다른 평형
            item(aptNm="다른단지", aptSeq="11740-1", dealDay="16", dealAmount="100,000"),
        ]
        # 전날 빈 응답으로 첫 수집을 마친 상태 → 오늘 들어온 거래는 backfill이 아닌 '신규 신고'
        db.sync_month(self.conn, "11740", "202611", [], 0, "2026-12-12")
        db.sync_month(self.conn, "11740", "202611", items, len(items), "2026-12-13")
        self.w = report.Watch.from_dict(
            {"id": "f84", "lawd_cd": "11740", "apt_names": ["올림픽파크포레온"],
             "area_min": 83.5, "area_max": 86.0}, [250000])

    def test_summary_excludes_direct_and_cancelled(self):
        s = report.summarize(self.conn, self.w, self.today, min_trades=3)
        self.assertEqual(s.n_90, 3)
        self.assertEqual(s.median_90, 290000)
        self.assertEqual((s.cancelled_90, s.direct_90), (1, 1))
        self.assertFalse(s.thin)
        self.assertEqual(len(s.new_reports), 5)  # 59㎡·다른 단지 제외, 해제·직거래 포함

    def test_line_alert_fires_once(self):
        fired = report.check_lines(self.conn, self.w, self.today)
        self.assertEqual(len(fired), 1)
        self.assertIn("24.90억 ≤ 25.00억 선", fired[0])
        self.assertEqual(report.check_lines(self.conn, self.w, self.today), [])

    def test_backfill_trades_do_not_alert(self):
        conn = mem()
        db.sync_month(conn, "11740", "202611", [item(dealAmount="240,000")], 1, "2026-12-13")
        self.assertEqual(report.check_lines(conn, self.w, self.today), [])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM alert_event").fetchone()[0], 1)

    def test_render_and_volume(self):
        s = report.summarize(self.conn, self.w, self.today, 3)
        vol = {"11740": report.district_volume(self.conn, "11740", report.recent_months(self.today, 2))}
        text = report.render([s], ["x"], vol, {"11740": "강동구"}, self.today)
        self.assertIn("90일 중앙값 29.00억 (n=3)", text)
        self.assertIn("강동구: 26.11 6 · 26.12 0", text)

    def test_recent_months(self):
        self.assertEqual(report.recent_months(dt.date(2026, 2, 1), 3), ["202602", "202601", "202512"])


class WebTest(unittest.TestCase):
    def setUp(self):
        self.conn = mem()
        items = [item(dealDay="3", dealAmount="290,000"), item(dealDay="5", dealAmount="300,000", floor="20"),
                 item(dealDay="12", dealAmount="240,000", floor="2", cdealType="O")]
        db.sync_month(self.conn, "11740", "202611", items, len(items), "2026-12-13")
        self.cfg = {"districts": [{"lawd_cd": "11740", "name": "강동구"}],
                    "watch": [{"id": "f84", "label": "포레온 84", "lawd_cd": "11740",
                               "apt_names": ["올림픽파크포레온"], "area_min": 83.5, "area_max": 86.0,
                               "lines_manwon": [250000]}]}
        self.today = dt.date(2026, 12, 13)

    def test_build_dashboard(self):
        from aptwatch import web
        d = web.build_dashboard(self.conn, self.cfg, self.today)
        w = d["watches"][0]
        self.assertEqual((w["n90"], w["median90"], w["lines"]), (2, 295000, [250000]))
        self.assertEqual(len(w["trades"]), 3)  # 해제 거래도 점으로는 보여준다
        nov = next(m for m in w["monthly"] if m["ym"] == "202611")
        self.assertEqual((nov["n"], nov["median"]), (2, 295000))
        self.assertEqual(len(d["volume"]["months"]), 24)
        self.assertEqual(d["volume"]["counts"]["11740"][-2], 2)
        self.assertEqual(d["fetch"]["ok"], 1)

    def test_render_html_embeds_data_safely(self):
        from aptwatch import web
        d = web.build_dashboard(self.conn, self.cfg, self.today)
        d["watches"][0]["label"] = "</script><b>x"
        html = web.render_html(d)
        self.assertNotIn(web.DATA_PLACEHOLDER, html)
        self.assertNotIn("</script><b>x", html)
        self.assertIn('"today": "2026-12-13"', html)

    def test_server_endpoints(self):
        import json as _json
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer
        from aptwatch import web
        import tempfile, os
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False); tmp.close()
        conn = db.connect(tmp.name)
        db.sync_month(conn, "11740", "202611", [item()], 1, "2026-12-13"); conn.close()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(lambda: db.connect(tmp.name), self.cfg))
        th = threading.Thread(target=srv.serve_forever, daemon=True); th.start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            api = _json.loads(urllib.request.urlopen(base + "/api/dashboard").read())
            self.assertEqual(api["totalTrades"], 1)
            page = urllib.request.urlopen(base + "/").read().decode()
            self.assertIn("실거래 감시", page)
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(base + "/../config.json")
        finally:
            srv.shutdown(); srv.server_close(); os.unlink(tmp.name)


if __name__ == "__main__":
    unittest.main()
