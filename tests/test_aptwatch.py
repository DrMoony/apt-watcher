import datetime as dt
import os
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


    def test_raw_payload_deduplicated_and_pruned(self):
        conn = mem()
        db.sync_month(conn, "11740", "202611", [item()], 1, "2026-09-01", raw_pages=[b"<a/>"])
        db.sync_month(conn, "11740", "202611", [item()], 1, "2026-09-02", raw_pages=[b"<a/>"])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM raw_payload").fetchone()[0], 1)
        db.sync_month(conn, "11740", "202611", [item()], 1, "2026-09-03", raw_pages=[b"<b/>"])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM raw_payload").fetchone()[0], 2)
        # 오래된 것은 지우되 최신본은 남긴다
        self.assertEqual(db.prune_raw(conn, 30, "2026-12-14"), 1)
        left = conn.execute("SELECT fetched_at FROM raw_payload").fetchall()
        self.assertEqual([r[0] for r in left], ["2026-09-03"])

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
        db.sync_month(conn, "11740", "202611", [item(dealDay="1"), item(dealDay="9", floor="3", dealAmount="240,000")],
                      2, "2026-12-13")
        self.assertEqual(report.check_lines(conn, self.w, self.today), [])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM alert_event").fetchone()[0], 1)

    def test_no_alert_when_complex_already_below_line(self):
        conn = mem()
        db.sync_month(conn, "11740", "202611", [], 0, "2026-12-12")
        db.sync_month(conn, "11740", "202611", [item(dealDay="1", dealAmount="175,000"),
                                                item(dealDay="9", floor="3", dealAmount="172,000")], 2, "2026-12-13")
        self.assertEqual(report.check_lines(conn, self.w, self.today), [])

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
        self.cfg = {"districts": [{"lawd_cd": "11740", "name": "강동구"}], "lines_manwon": [250000],
                    "complexes": [{"id": "foreon", "label": "포레온", "region": "둔촌", "lawd_cd": "11740",
                                   "apt_names": ["올림픽 파크 포레온"], "kb_id": 724555},
                                  {"id": "x", "label": "미확정", "region": "둔촌", "lawd_cd": "11740", "apt_names": []}]}
        self.today = dt.date(2026, 12, 13)

    def test_build_dashboard(self):
        from aptwatch import web
        d = web.build_dashboard(self.conn, self.cfg, self.today)
        self.assertEqual(d["regions"], ["둔촌"])
        c = d["complexes"][0]
        self.assertEqual([w["id"] for w in c["watches"]], ["foreon-84", "foreon-59"])
        self.assertEqual((c["slot"], d["complexes"][1]["slot"]), (0, 1))
        self.assertFalse(d["complexes"][1]["watches"][0]["configured"])
        w = c["watches"][0]  # 단지명 공백이 달라도 같은 단지로 잡힌다
        self.assertEqual((w["n90"], w["median90"], w["lines"]), (2, 295000, [250000]))
        self.assertEqual(len(w["trades"]), 3)  # 해제 거래도 점으로는 보여준다
        nov = next(m for m in w["monthly"] if m["ym"] == "202611")
        self.assertEqual((nov["n"], nov["median"]), (2, 295000))
        self.assertEqual(len(d["volume"]["months"]), 24)
        self.assertEqual(d["volume"]["counts"]["11740"][-2], 2)
        self.assertEqual(d["fetch"]["ok"], 1)
        self.assertEqual((c["kbId"], d["complexes"][1]["kbId"]), (724555, None))

    def test_render_html_embeds_data_safely(self):
        from aptwatch import web
        d = web.build_dashboard(self.conn, self.cfg, self.today)
        d["complexes"][0]["label"] = "</script><b>x"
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
            self.assertIn("아파트 호가", page)
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(base + "/../config.json")

            def post(body, header=True):
                req = urllib.request.Request(base + "/api/favorites", data=_json.dumps(body).encode(), method="POST",
                                             headers={"Content-Type": "application/json", **({"X-Aptwatch": "1"} if header else {})})
                return _json.loads(urllib.request.urlopen(req).read())
            self.assertEqual(post({"complexId": "foreon", "on": True})["favorites"], ["foreon"])
            api = _json.loads(urllib.request.urlopen(base + "/api/dashboard").read())
            self.assertTrue(api["complexes"][0]["favorite"])
            self.assertEqual(post({"complexId": "foreon", "on": False})["favorites"], [])
            for body, header, code in (({"complexId": "foreon", "on": True}, False, 403),
                                       ({"complexId": "nope", "on": True}, True, 404),
                                       ({"bad": 1}, True, 400)):
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    post(body, header)
                self.assertEqual(cm.exception.code, code)
        finally:
            srv.shutdown(); srv.server_close(); os.unlink(tmp.name)



class DuplicateTest(unittest.TestCase):
    def rows(self, items):
        conn = mem()
        db.sync_month(conn, "11740", "202611", items, len(items), "2026-12-01")
        return conn.execute("SELECT * FROM trade ORDER BY deal_date").fetchall()

    def test_same_dong_same_floor_is_suspect(self):
        rows = self.rows([item(dealDay="3", aptDong="301", dealAmount="290,000"),
                          item(dealDay="20", aptDong="301", dealAmount="280,000")])
        sus = report.duplicate_suspects(rows)
        self.assertEqual(list(sus), [rows[0]["id"]])  # 먼저 계약된 쪽

    def test_different_dong_same_floor_kept(self):
        rows = self.rows([item(dealDay="3", aptDong="301"), item(dealDay="20", aptDong="302")])
        self.assertEqual(report.duplicate_suspects(rows), {})

    def test_no_dong_needs_same_floor_and_close_price(self):
        rows = self.rows([item(dealDay="3", dealAmount="290,000"), item(dealDay="10", dealAmount="291,000"),
                          item(dealDay="12", dealAmount="270,000")])
        sus = report.duplicate_suspects(rows)
        self.assertEqual(set(sus), {rows[0]["id"]})  # 27억은 금액이 달라 별개 거래로 둔다

    def test_no_dong_far_apart_kept(self):
        rows = self.rows([item(dealMonth="11", dealDay="1"), item(dealMonth="11", dealDay="28")])
        self.assertEqual(len(report.duplicate_suspects(rows)), 1)
        conn = mem()
        db.sync_month(conn, "11740", "202609", [item(dealMonth="9", dealDay="1")], 1, "2026-12-01")
        db.sync_month(conn, "11740", "202611", [item(dealMonth="11", dealDay="28")], 1, "2026-12-01")
        rows = conn.execute("SELECT * FROM trade").fetchall()
        self.assertEqual(report.duplicate_suspects(rows), {})

    def test_suspect_excluded_from_median(self):
        rows = self.rows([item(dealDay="3", aptDong="301", dealAmount="200,000"),
                          item(dealDay="20", aptDong="301", dealAmount="300,000")])
        self.assertEqual([r["price_manwon"] for r in report.usable(rows)], [300000])


class ConfigTest(unittest.TestCase):
    def test_load_watches_expands_types(self):
        ws = report.load_watches({"lines_manwon": [1], "complexes": [
            {"id": "a", "label": "에이", "region": "R", "lawd_cd": "1", "apt_names": ["에이"]},
            {"id": "b", "label": "비", "lawd_cd": "1", "apt_names": [], "types": ["59"]}]})
        self.assertEqual([(w.id, w.area_min, w.area_max, w.region) for w in ws],
                         [("a-84", 83.5, 86.0, "R"), ("a-59", 58.5, 61.0, "R"), ("b-59", 58.5, 61.0, "")])
        self.assertEqual(ws[0].lines_manwon, [1])

    def test_example_config_is_valid(self):
        import json as _json
        cfg = _json.loads((Path(__file__).parent.parent / "config.example.json").read_text(encoding="utf-8"))
        ws = report.load_watches(cfg)
        self.assertEqual(len(ws), sum(len(c.get("types", list(c.get("areas", {})) or ["84", "59"]))
                                      for c in cfg["complexes"]))
        lawds = {d["lawd_cd"] for d in cfg["districts"]}
        self.assertTrue(all(w.lawd_cd in lawds for w in ws))

    def test_custom_area_band(self):
        cfg = {"complexes": [{"id": "x", "label": "선수촌", "lawd_cd": "11710", "apt_names": ["a"],
                              "areas": {"84": {"min": 82.5, "max": 85.5, "label": "83㎡"}}}]}
        ws = report.load_watches(cfg)
        self.assertEqual(len(ws), 1)
        self.assertEqual((ws[0].area_min, ws[0].area_max, ws[0].area_type), (82.5, 85.5, "84"))
        self.assertEqual(ws[0].label, "선수촌 83㎡")

    def test_norm_name(self):
        self.assertEqual(report.norm_name("미사역 파라곤"), report.norm_name("미사역파라곤"))


if __name__ == "__main__":
    unittest.main()


class CollectBreakerTest(unittest.TestCase):
    def test_stops_after_two_connection_failures(self):
        import argparse, tempfile
        from unittest import mock
        from aptwatch import cli, molit
        calls = []
        def boom(key, lawd, ym, **kw):
            calls.append((lawd, ym))
            raise ConnectionError("timeout")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"MOLIT_SERVICE_KEY": "k"}), \
                mock.patch.object(molit, "fetch_month", boom):
            cfg = {"db_path": tmp + "/t.db", "districts": [{"lawd_cd": "11710"}, {"lawd_cd": "11740"}]}
            args = argparse.Namespace(ym=["202611", "202612"], months=None, raw_keep_days=None)
            self.assertEqual(cli.cmd_collect(args, cfg), 1)
            self.assertEqual(len(calls), 2)  # 4개월치 중 2번 실패 후 나머지는 요청하지 않는다
            n = sqlite3.connect(tmp + "/t.db").execute("SELECT COUNT(*) FROM fetch_log WHERE status != 'ok'").fetchone()[0]
            self.assertEqual(n, 4)


class NewDistrictTest(unittest.TestCase):
    def test_backfills_district_without_trades(self):
        import argparse, tempfile
        from unittest import mock
        from aptwatch import cli, molit
        calls = []
        def empty(key, lawd, ym, **kw):
            calls.append(lawd)
            return molit.MonthResult(lawd_cd=lawd, deal_ym=ym)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"MOLIT_SERVICE_KEY": "k"}), \
                mock.patch.object(molit, "fetch_month", empty):
            cfg = {"db_path": tmp + "/t.db", "districts": [{"lawd_cd": "11200"}]}
            cli.cmd_collect(argparse.Namespace(ym=None, months=None, raw_keep_days=None), cfg)
            self.assertEqual(len(calls), 24)
            calls.clear()
            cli.cmd_collect(argparse.Namespace(ym=["202612"], months=None, raw_keep_days=None), cfg)
            self.assertEqual(len(calls), 1)


class HistoryTest(unittest.TestCase):
    def test_month_range_and_iso_day(self):
        from aptwatch import cli, web
        self.assertEqual(cli.month_range("201711", "201802"), ["201711", "201712", "201801", "201802"])
        self.assertEqual(web._iso_day("26.11.25"), "2026-11-25")
        self.assertEqual(web._iso_day("20190305"), "2019-03-05")
        self.assertIsNone(web._iso_day(""))

    def test_lean_sync_drops_raw_json(self):
        conn = db.connect(":memory:")
        item = {"aptNm": "헬리오시티", "aptSeq": "1", "umdNm": "가락동", "jibun": "913", "excluUseAr": "84.9",
                "floor": "10", "dealYear": "2018", "dealMonth": "3", "dealDay": "5", "dealAmount": "150,000",
                "buildYear": "2018", "sggCd": "11710"}
        db.sync_month(conn, "11710", "201803", [item], 1, "2026-12-14", lean=True)
        self.assertEqual(conn.execute("SELECT raw_json FROM trade").fetchone()[0], "")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM raw_payload").fetchone()[0], 0)


class AskPercentileTest(unittest.TestCase):
    def test_p25_and_price_lists(self):
        from aptwatch import asks
        self.assertIsNone(asks.p25([1, 2, 3]))
        self.assertEqual(asks.p25([200000, 210000, 220000, 230000, 240000]), 210000)
        w = report.Watch(id="x-84", label="x", lawd_cd="1", apt_names=["x"], area_min=83.5, area_max=86)
        def snap(day, prices):
            return {"_date": day, "complexName": "x", "articles": [
                {"price": p, "area": 84.9, "floor": str(i), "dong": "1"} for i, p in enumerate(prices)]}
        snaps = [snap("2026-10-01", [250000] * 1 + [251000, 252000, 253000]), snap("2026-11-20", [240000, 241000]),
                 snap("2026-12-10", [230000, 235000, 238000, 239000, 260000])]
        s = asks.watch_series(snaps, {"label": "x"}, w)
        self.assertEqual([x.get("p25") for x in s], [250750, None, 235000])
        # 개별 가격은 최근 기록과 4주 이상 앞선 기록 하나에만 (11-20은 4주 안이라 10-01이 비교 대상)
        self.assertEqual([("prices" in x) for x in s], [True, False, True])


class BoundedReadTest(unittest.TestCase):
    def test_slow_read_falls_back(self):
        import time
        from aptwatch import asks_recv
        self.assertEqual(asks_recv.bounded(lambda: {"a": 1}, {}), ({"a": 1}, True))
        self.assertEqual(asks_recv.bounded(lambda: time.sleep(1) or 1, "old", seconds=0.05), ("old", False))


class PlacesTest(unittest.TestCase):
    def test_crossings_count_once_per_place(self):
        from aptwatch import places
        fake = [
            {"type": "node", "id": 1, "lat": 37.5, "lon": 127.0, "tags": {"highway": "crossing", "crossing": "traffic_signals"}},
            # 같은 횡단보도의 길: 경로가 두 지점을 지나고 위치가 1번과 같다
            {"type": "way", "id": 9, "tags": {"footway": "crossing"}, "nodes": [1, 2],
             "geometry": [{"lat": 37.5, "lon": 127.0}, {"lat": 37.50005, "lon": 127.0}]},
            # 경로가 한 지점만 스친 횡단보도 길은 건넌 게 아니다
            {"type": "way", "id": 8, "tags": {"footway": "crossing"}, "nodes": [3, 4],
             "geometry": [{"lat": 37.51, "lon": 127.0}, {"lat": 37.5101, "lon": 127.0}]},
        ]
        orig = places.overpass
        places.overpass = lambda q: fake
        try:
            self.assertEqual(places.crossings([1, 2, 3]), {"n": 1, "signals": 1})
            self.assertEqual(places.crossings([]), {"n": 0, "signals": 0})
        finally:
            places.overpass = orig

    def test_academy_counts_by_dong(self):
        from aptwatch import places
        rows = [{"REG_STTUS_NM": "개원", "FA_RDNDA": ", 2층(가락동, 헬리오시티)", "REALM_SC_NM": "입시.검정 및 보습"},
                {"REG_STTUS_NM": "개원", "FA_RDNDA": "(가락동)", "REALM_SC_NM": "예능(대)"},
                {"REG_STTUS_NM": "폐원", "FA_RDNDA": "(가락동)", "REALM_SC_NM": "입시.검정 및 보습"},
                {"REG_STTUS_NM": "개원", "FA_RDNDA": "(금호동2가)", "REALM_SC_NM": "입시.검정 및 보습"},
                {"REG_STTUS_NM": "개원", "FA_RDNDA": "3층", "REALM_SC_NM": "입시.검정 및 보습"}]
        self.assertEqual(places.count_academies(rows), {"가락동": {"n": 2, "prep": 1}, "금호동2가": {"n": 1, "prep": 1}})

    def test_town_block_keeps_public_fields(self):
        from aptwatch import web
        t = web._town({"lat": 1, "lon": 2, "source": "x", "schools": {"elem": {"name": "a", "walk": 100, "min": 2, "air": 80,
                                                                                "lat": 1, "lon": 2, "crossings": {"n": 0, "signals": 0}}}})
        self.assertEqual(t, {"lat": 1, "lon": 2, "schools": {"elem": {"name": "a", "walk": 100, "min": 2, "crossings": {"n": 0, "signals": 0}}}})
        self.assertIsNone(web._town(None))
        tmap = {"crosswalk": 1, "footbridge": 0, "underpass": 0, "m": 120, "min": 2, "date": "2026-12-20"}
        t = web._town({"lat": 1, "lon": 2, "schools": {"elem": {"name": "a", "walk": 100, "min": 2, "tmap": tmap}}})
        self.assertEqual(t["schools"]["elem"]["tmap"], tmap)
        pick = {"id": "g", "name": "가락고", "lat": 1, "lon": 2, "air": 900, "gender": "공학", "type": "일반고",
                "basis": "zone_candidate", "tmap": tmap}
        t = web._town({"lat": 1, "lon": 2, "schools": {}, "gender_schools": {"high": {"son": pick}},
                       "apply_schools": {"jasa": {"son": {**pick, "type": "자사고"}}}})
        self.assertNotIn("lat", t["gender_schools"]["high"]["son"])
        self.assertEqual(t["gender_schools"]["high"]["son"]["tmap"], tmap)
        self.assertEqual(t["apply_schools"]["jasa"]["son"]["type"], "자사고")


class AskAbsorbTest(unittest.TestCase):
    def test_gone_and_new_homes(self):
        from aptwatch import asks
        w = report.Watch(id="x-84", label="x", lawd_cd="1", apt_names=["x"], area_min=83.5, area_max=86)
        def snap(day, arts, complete=True):
            return {"_date": day, "complexName": "x", "complete": complete, "articles": [
                {"id": i, "price": p, "area": 84.9, "floor": f, "dong": "101"} for i, p, f in arts]}
        s = asks.watch_series([
            snap("2026-12-15", [(1, 200000, "3"), (2, 210000, "7"), (3, 220000, "9")]),
            # 최저가 집(1)이 빠지고, 2는 다른 중개사 광고로 남고, 3은 값을 내려도 같은 집, 4는 새 매물
            snap("2026-12-16", [(9, 210000, "7"), (3, 215000, "9"), (4, 230000, "12")]),
            snap("2026-12-17", [(9, 210000, "7")], complete=False),
            snap("2026-12-18", [(9, 210000, "7")]),
        ], {"label": "x"}, w)
        self.assertNotIn("out", s[0])
        self.assertEqual((s[1]["out"], s[1]["in"], s[1]["gone"]), (1, 1, {"from": 200000, "to": 210000}))
        self.assertNotIn("out", s[2])  # 덜 읽힌 날과 그다음 날은 세지 않는다
        self.assertNotIn("out", s[3])
        self.assertFalse(any(k.startswith("_") for x in s for k in x))


class AskLowQuarterTest(unittest.TestCase):
    W = report.Watch(id="x-84", label="x", lawd_cd="1", apt_names=["x"], area_min=83.5, area_max=86)

    def _series(self, arts):
        from aptwatch import asks
        return asks.watch_series([{"_date": "2026-12-15", "complexName": "x", "articles": arts}], {"label": "x"}, self.W)[0]

    def test_low_avg_is_mean_of_cheapest_quarter(self):
        from aptwatch import asks
        self.assertIsNone(asks.low_avg([1, 2, 3]))
        self.assertEqual(asks.low_avg([200000, 210000, 220000, 230000]), 200000)          # 4건 → 가장 싼 1건
        self.assertEqual(asks.low_avg([200000, 210000, 220000, 230000, 240000]), 205000)  # 5건 → 올림해서 2건 평균

    def test_low_floor_and_tenant_listings_are_also_summarised_alone(self):
        arts = [{"price": 200000 + i * 1000, "area": 84.9, "dong": "101", "floor": str(10 + i)} for i in range(6)]
        arts += [{"price": 180000, "area": 84.9, "dong": "102", "floor": "2"},
                 {"price": 185000, "area": 84.9, "dong": "103", "floor": "15", "desc": "세안고 매매"}]
        row = self._series(arts)
        self.assertEqual(row["min"], 180000)
        self.assertEqual(row["f"]["min"], 200000)
        self.assertEqual(row["x"]["min"], 180000)
        self.assertEqual(row["x"]["n"], 2)
        self.assertEqual(row["ex"], {"low": 1, "tenant": 1, "lowMin": 180000, "tenantMin": 185000})

    def test_p10_needs_ten_listings(self):
        from aptwatch import asks
        self.assertIsNone(asks.p10(list(range(9))))
        self.assertEqual(asks.p10([200000 + 10000 * i for i in range(11)]), 210000)   # 11건 → 둘째로 싼 값
        arts = [{"price": 200000 + 10000 * i, "area": 84.9, "floor": str(10 + i), "dong": str(i)} for i in range(11)]
        self.assertEqual(self._series(arts)["p10"], 210000)
        self.assertIsNone(self._series(arts[:5])["p10"])

    def test_same_home_listed_by_several_agents(self):
        a = {"price": 240000, "area": 84.9, "floor": "12", "dong": "101동"}
        row = self._series([a, dict(a, price=242000), dict(a, price=260000),   # 2% 안쪽은 한 집, 26억은 같은 층의 다른 집
                            dict(a, floor="고", price=250000), dict(a, floor="고", price=250000),  # 층이 '고'면 가격까지 같아야 묶음
                            dict(a, floor="고", price=251000)])
        self.assertEqual(row["n"], 4)
        self.assertEqual(row["min"], 240000)

    def test_low_floor_and_tenant_listings_reported_separately(self):
        from aptwatch import asks
        self.assertTrue(asks.is_low_floor("저")); self.assertTrue(asks.is_low_floor("3")); self.assertFalse(asks.is_low_floor("4"))
        self.assertFalse(asks.is_low_floor("중")); self.assertFalse(asks.is_low_floor(None))
        self.assertTrue(asks.is_tenant({"desc": "전세안고 매매, 갭 9억"}))
        self.assertTrue(asks.is_tenant({"tags": ["세끼고", "대단지"]}))
        self.assertFalse(asks.is_tenant({"desc": "세입자 이사 예정, 즉시 입주 가능"}))
        self.assertFalse(asks.is_tenant({"desc": "올수리 로얄동"}))
        arts = [{"price": 200000, "area": 84.9, "floor": "1", "dong": "1"},
                {"price": 210000, "area": 84.9, "floor": "9", "dong": "2", "desc": "세안고"},
                {"price": 230000, "area": 84.9, "floor": "10", "dong": "3"},
                {"price": 235000, "area": 84.9, "floor": "11", "dong": "4"},
                {"price": 240000, "area": 84.9, "floor": "12", "dong": "5"},
                {"price": 250000, "area": 84.9, "floor": "13", "dong": "6"}]
        row = self._series(arts)
        self.assertEqual((row["n"], row["min"]), (6, 200000))
        self.assertEqual(row["ex"], {"low": 1, "tenant": 1, "lowMin": 200000, "tenantMin": 210000})
        self.assertEqual(row["x"]["n"], 2)
        self.assertEqual((row["f"]["n"], row["f"]["min"], row["f"]["p25"], row["f"]["lowAvg"]), (4, 230000, 233750, 230000))
        clean = self._series(arts[2:])
        self.assertNotIn("f", clean)   # 뺄 매물이 없으면 전체 값 하나만


class AsksReceiverTest(unittest.TestCase):
    CFG = {"complexes": [
        {"id": "helio", "label": "헬리오시티", "lawd_cd": "11710", "apt_names": ["헬리오시티"]},
        {"id": "ath", "label": "올림픽선수촌", "naver_query": "올림픽선수기자촌", "lawd_cd": "11710", "apt_names": ["올림픽선수기자촌1단지"]},
        {"id": "els", "label": "잠실엘스", "lawd_cd": "11710", "apt_names": ["잠실엘스"], "naver_ids": ["22627"]}]}

    def test_watch_list_and_remembered_ids(self):
        import tempfile
        from aptwatch import asks, asks_recv
        with tempfile.TemporaryDirectory() as tmp:
            rc = asks_recv.Receiver(self.CFG, Path(tmp), "x/y", push=False)
            w = asks_recv.watch_list(self.CFG, asks.load_ids(rc.root))
            self.assertEqual([(x["id"], x["no"], x["query"]) for x in w],
                             [("helio", None, "헬리오시티"), ("ath", None, "올림픽선수기자촌"), ("els", "22627", "잠실엘스")])
            art = {"id": "1", "price": 250000, "area": 84.9, "floor": "12"}
            r = rc.save({"complexNo": "111515", "complexName": "헬리오시티", "watchId": "helio", "articles": [art]})
            self.assertEqual((r["n"], r["remembered"]), (1, True))
            # 이름이 다르면 저장하지 않는다 (엉뚱한 단지로 간 경우). 지도에 같이 뜬 관심 단지 번호는 기억한다
            with self.assertRaises(ValueError):
                rc.save({"complexNo": "999", "complexName": "전혀다른아파트", "watchId": "ath", "articles": [art],
                         "nearby": {"올림픽선수기자촌": "634", "헬리오시티상가": "5"}})
            self.assertEqual(asks.load_ids(rc.root), {"helio": {"no": "111515", "name": "헬리오시티"}, "ath": {"no": "634", "name": "올림픽선수기자촌"}})
            self.assertEqual(sum(1 for _ in rc.root.rglob("999-*.json")), 0)
            self.assertEqual(asks_recv.watch_list(self.CFG, asks.load_ids(rc.root))[0]["no"], "111515")
            with self.assertRaises(ValueError):
                rc.save({"complexNo": "../x", "articles": [art]})
            with self.assertRaises(ValueError):
                rc.save({"complexNo": "1", "articles": []})
            # 기억한 번호로 대시보드가 연결하고, 기억 파일·결과 파일은 호가 기록으로 읽지 않는다
            rc.done({"results": []})
            snaps = asks.load_snapshots(rc.root)
            self.assertEqual(len(snaps), 1)
            cx = asks.with_ids(self.CFG["complexes"], rc.root)
            self.assertEqual(cx[0]["naver_ids"], ["111515"])
            self.assertTrue(asks.matches(snaps[0], cx[0]))

    def test_missing_name_requires_preexisting_number_and_matching_page(self):
        import json, tempfile
        from aptwatch import asks, asks_recv
        with tempfile.TemporaryDirectory() as tmp:
            rc = asks_recv.Receiver(self.CFG, Path(tmp), "x/y", push=False)
            snap = {"complexNo": "111515", "complexName": None, "watchId": "helio",
                    "url": "https://new.land.naver.com/complexes/111515?b=A1", "articles": [{"price": 1}]}
            # A marker in the same response is not an existing verified number.
            with self.assertRaises(ValueError):
                rc.save(dict(snap, nearby={"헬리오시티": "111515"}))
            self.assertEqual(asks.load_ids(rc.root), {})
            yesterday = dt.date.today() - dt.timedelta(days=1)
            prior = rc.root / yesterday.isoformat()
            prior.mkdir(parents=True)
            (prior / "111515-070000.json").write_text(json.dumps({"articles": [{}] * 5}))
            rc.save(dict(snap, complexName="헬리오시티"))
            for url in ("https://new.land.naver.com/map",
                        "https://new.land.naver.com/complexes/999",
                        "https://example.org/complexes/111515"):
                with self.assertRaises(ValueError):
                    rc.save(dict(snap, url=url))
            result = rc.save(dict(snap))
            self.assertTrue(result["complexNameMissing"])
            self.assertFalse(result["remembered"])
            self.assertEqual(result["volumeCheck"], {"previousDayCount": 5, "largeDrop": True})
            self.assertEqual(asks.load_ids(rc.root)["helio"], {"no": "111515", "name": "헬리오시티"})
            today = rc.root / dt.date.today().isoformat()
            saved = [json.loads(p.read_text()) for p in today.glob("111515-*.json")]
            self.assertTrue(any(d.get("complexNameMissing") and d["complexName"] is None for d in saved))
            with self.assertRaisesRegex(ValueError, "단지 이름이 다릅니다"):
                rc.save(dict(snap, complexName="다른아파트"))

    def test_http_requires_extension_header(self):
        import json as _json, tempfile, threading, urllib.error, urllib.request
        from http.server import ThreadingHTTPServer
        from aptwatch import asks_recv
        with tempfile.TemporaryDirectory() as tmp:
            rc = asks_recv.Receiver(self.CFG, Path(tmp), "x/y", push=False)
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), asks_recv.make_handler(rc))
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{httpd.server_address[1]}"
            try:
                self.assertEqual(len(_json.load(urllib.request.urlopen(base + "/watch"))["watch"]), 3)
                body = _json.dumps({"complexNo": "1", "complexName": "예시단지", "articles": [{"price": 1}]}).encode()
                with self.assertRaises(urllib.error.HTTPError) as e:
                    urllib.request.urlopen(urllib.request.Request(base + "/snapshot", data=body))
                self.assertEqual(e.exception.code, 403)
                ok = urllib.request.urlopen(urllib.request.Request(base + "/snapshot", data=body, headers={"X-AW-Ext": "1"}))
                self.assertTrue(_json.load(ok)["ok"])
            finally:
                httpd.shutdown()


class RebTest(unittest.TestCase):
    ROWS = [{"지역명": "서울", "기준일자": "2026-11-24", "매매수급지수": "88.4", "지역코드": "11"},
            {"지역명": "동남권", "기준일자": "2026-11-24", "매매수급지수": "85.1", "지역코드": "1171"},
            {"지역명": "서울", "기준일자": "2026-12-01", "매매수급지수": "87.9", "지역코드": "11"},
            {"지역명": "동남권", "기준일자": "2026-12-01", "매매수급지수": "84.0", "지역코드": "1171"}]

    def test_detect_and_series(self):
        from aptwatch import reb
        cols = reb.detect_columns(self.ROWS)
        self.assertEqual(cols, {"date": "기준일자", "region": "지역명", "value": "매매수급지수"})
        data, info = reb.series(self.ROWS, ["동남권", "경기"], "2026-01-01")
        self.assertEqual(data["동남권"], [("2026-11-24", 85.1), ("2026-12-01", 84.0)])
        self.assertNotIn("경기", data)
        self.assertIn("서울", info["regionsAvailable"])

    def test_fetch_pages(self):
        import json as _json
        from aptwatch import reb
        calls = []

        def transport(url, timeout):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            calls.append(q["page"][0])
            page = int(q["page"][0])
            data = self.ROWS[:2] if page == 1 else self.ROWS[2:]
            return _json.dumps({"page": page, "data": data, "matchCount": 4, "totalCount": 4}).encode()

        old = reb.PER_PAGE
        reb.PER_PAGE = 2
        try:
            rows = reb.fetch_all("k%2Bey", transport=transport, sleep=0)
        finally:
            reb.PER_PAGE = old
        self.assertEqual(len(rows), 4)
        self.assertEqual(calls, ["1", "2"])

    def test_error_response_raises(self):
        from aptwatch import reb
        with self.assertRaises(molit.ApiError):
            reb.fetch_all("k", transport=lambda u, t: b'{"code": -4, "msg": "unregistered key"}', sleep=0)

    def test_dashboard_supply_and_status_split(self):
        from aptwatch import reb, web
        conn = mem()
        db.save_reb_rows(conn, "supply", self.ROWS, "2026-12-14")
        self.assertEqual(db.save_reb_rows(conn, "supply", self.ROWS, "2026-12-15"), 0)  # 중복 저장 안 함
        db.log_failure(conn, "reb", "-", "2026-12-14", "수급지수: 테스트 실패")
        cfg = {"complexes": [], "districts": [], "supply_regions": ["동남권"]}
        d = web.build_dashboard(conn, cfg, dt.date(2026, 12, 14))
        self.assertEqual(len(d["supply"]["series"]["동남권"]), 2)
        self.assertIsNone(d["fetch"]["lastRun"])  # 수급지수 실패가 실거래 수집 상태를 덮지 않는다


class AsksTest(unittest.TestCase):
    def _write(self, root, date, no, name, arts, t="09:00:00"):
        import json as _json
        d = Path(root) / date
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{no}-{t.replace(':', '')}.json").write_text(_json.dumps(
            {"version": 1, "capturedAt": f"{date}T{t}Z", "localDate": date, "complexNo": no,
             "complexName": name, "articles": arts}, ensure_ascii=False), encoding="utf-8")

    def test_naver_same_count_groups_one_home(self):
        from aptwatch import asks
        ad = {"area": 84, "dong": "109동", "floor": "중", "floors": 30, "same": 3}
        three = [dict(ad, id=str(i), price=p) for i, p in enumerate((245000, 250000, 255000))]
        self.assertEqual([a["price"] for a in asks._dedupe(three)], [245000])
        self.assertEqual(len(asks._dedupe(three[:2])), 2)  # 모인 수가 다르면 묶지 않는다
        mixed = [dict(three[0], floor="15"), three[1], three[2]]
        self.assertEqual([(a["price"], a["floor"]) for a in asks._dedupe(mixed)], [(245000, "15")])
        two_homes = [dict(three[0], floor="15"), dict(three[1], floor="16"), three[2]]
        self.assertEqual(len(asks._dedupe(two_homes)), 3)

    def test_floor_word_joins_floor_number_at_same_price(self):
        from aptwatch import asks
        a = {"area": 59, "dong": "127동", "floors": 15, "price": 179000, "same": 1}
        self.assertEqual(len(asks._dedupe([dict(a, id="1", floor="1"), dict(a, id="2", floor="저")])), 1)
        self.assertEqual(len(asks._dedupe([dict(a, id="1", floor="1"), dict(a, id="2", floor="고")])), 2)

    def test_series_by_name_and_dedupe(self):
        import tempfile
        from aptwatch import asks
        with tempfile.TemporaryDirectory() as tmp:
            a = {"id": "1", "price": 245000, "area": 84, "floor": "12", "dong": "101동"}
            self._write(tmp, "2026-12-01", "123", "고덕그라시움", [a, dict(a, id="2"), {"id": "3", "price": 230000, "area": 84, "floor": "3"}])
            self._write(tmp, "2026-12-01", "123", "고덕그라시움", [a], t="10:00:00")  # 같은 날 나중 것이 이김
            self._write(tmp, "2026-12-08", "123", "고덕 그라시움", [a, {"id": "9", "price": 198000, "area": 59, "floor": "7"}])
            self._write(tmp, "2026-12-08", "999", "모르는단지", [a])
            snaps = asks.load_snapshots(Path(tmp))
            cfg = {"id": "gr", "label": "고덕그라시움", "apt_names": ["고덕그라시움"]}
            w84 = report.load_watches({"complexes": [dict(cfg, lawd_cd="11740")]})[0]
            s = asks.watch_series(snaps, cfg, w84)
            self.assertEqual([(x["date"], x["min"], x["n"]) for x in s], [("2026-12-01", 245000, 1), ("2026-12-08", 245000, 1)])
            un = asks.unmatched(snaps, [cfg])
            self.assertEqual([u["complexNo"] for u in un], ["999"])
            self.assertTrue(asks.matches(snaps[-1], {"naver_ids": ["999"]}))

    def test_dashboard_includes_asks(self):
        import tempfile
        from aptwatch import web
        with tempfile.TemporaryDirectory() as tmp:
            self._write(tmp, "2026-12-08", "123", "고덕그라시움", [{"id": "1", "price": 240000, "area": 84.9, "floor": "5"}])
            cfg = {"asks_dir": tmp, "districts": [],
                   "complexes": [{"id": "gr", "label": "고덕그라시움", "region": "고덕", "lawd_cd": "11740", "apt_names": ["고덕그라시움"]}]}
            d = web.build_dashboard(mem(), cfg, dt.date(2026, 12, 14))
            w84 = d["complexes"][0]["watches"][0]
            self.assertEqual(w84["asks"][0]["min"], 240000)
            self.assertEqual(d["asksUnmatched"], [])

    def test_extension_parser(self):
        import shutil, subprocess
        if not shutil.which("node"):
            self.skipTest("node 없음")
        for name in ("extension_parse.test.js", "extension_auto.test.js"):
            r = subprocess.run(["node", str(Path(__file__).parent / name)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
