import datetime as dt
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from aptwatch import push, web

TODAY = dt.date(2026, 12, 25)


def trade(**kw):
    return {"date": "2026-12-10", "price": 240000, "floor": 12, "area": 84.9, "dong": None, "cancelled": False,
            "direct": False, "suspect": None, "firstSeen": "2026-12-25", "backfill": False, **kw}


def ask(date, low, **kw):
    return {"date": date, "min": low, "rawCount": 100, "n": 10, **kw}


def board(trades=(), asks=()):
    return {"complexes": [{"id": "helio", "label": "헬리오시티", "watches": [
        {"id": "helio-84", "label": "헬리오시티 84㎡", "trades": list(trades), "asks": list(asks)}]}]}


class PushEvents(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(
            "CREATE TABLE trade (id INTEGER PRIMARY KEY, deal_date, price_manwon, floor, excl_area, first_seen_is_backfill, is_cancelled, removed_at);"
            "CREATE TABLE alert_event (rule_id, watch_id, trade_id, fired_at);")

    def events(self, *a, **kw):
        return push.build_events(self.conn, board(*a, **kw), TODAY)

    def line(self, rule="line_250000", fired="2026-12-25", price=240000, backfill=0, cancelled=0):
        cur = self.conn.execute("INSERT INTO trade VALUES (NULL, '2026-12-10', ?, 12, 84.9, ?, ?, NULL)", (price, backfill, cancelled))
        self.conn.execute("INSERT INTO alert_event VALUES (?, 'helio-84', ?, ?)", (rule, cur.lastrowid, fired))

    def test_won(self):
        self.assertEqual([push.won(x) for x in (243000, 240000, 2000, 0)], ["24억 3,000만원", "24억", "2,000만원", "0만원"])

    def test_new_trades(self):
        got = self.events([trade(), trade(price=1, firstSeen="2026-12-22"), trade(price=2, backfill=True),
                           trade(price=3, cancelled=True), trade(price=4, suspect="중복"), trade(price=5, firstSeen="2026-12-26")])
        self.assertEqual([e["text"] for e in got], ["헬리오시티 84㎡ 새 실거래 24억 (12층)"])
        self.assertEqual((got[0]["kind"], got[0]["complex"], got[0]["date"]), ("trade", "helio", "2026-12-25"))

    def test_id_survives_dong_and_next_day(self):
        a = self.events([trade(firstSeen="2026-12-24")])[0]
        self.assertEqual(a["id"], self.events([trade(firstSeen="2026-12-24", dong="101동")])[0]["id"])
        self.assertNotEqual(a["id"], self.events([trade(price=241000)])[0]["id"])

    def test_ask_drop_uses_only_yesterday_and_full_reads(self):
        old, now = ask("2026-12-24", 250000), ask("2026-12-25", 248000)
        self.assertEqual(self.events((), [old, now])[0]["text"], "헬리오시티 84㎡ 최저 호가가 2,000만원 내려 24억 8,000만원")
        for a, b in ((old, ask("2026-12-25", 250000)), (old, ask("2026-12-25", 251000)), (ask("2026-12-23", 250000), now),
                     (old, dict(now, partial=True)), (dict(old, partial=True), now), (old, dict(now, rawCount=49)),
                     (old, dict(now, min=None)), (ask("2026-12-22", 250000), ask("2026-12-23", 1))):
            self.assertEqual(self.events((), [a, b]), [], (a, b))

    def test_line_joins_same_trade(self):
        self.line(); self.line("line_150000", fired="2026-12-25")
        self.line(price=245000, backfill=1); self.line(price=246000, cancelled=1); self.line(price=247000, fired="2026-12-20")
        got = self.events([trade()])
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["kind"], got[0]["line"]), ("trade", 150000))
        self.assertEqual(self.events()[0]["kind"], "line")

    def test_order(self):
        self.line(price=230000)
        got = self.events([trade()], [ask("2026-12-24", 250000), ask("2026-12-25", 248000)])
        self.assertEqual([e["kind"] for e in got], ["line", "ask", "trade"])
        self.assertNotIn("drop", got[1])


class PushSend(unittest.TestCase):
    def test_follows_pages(self):
        replies, asked = [{"sent": 8, "next": "a"}, {"sent": 1, "failed": 1, "next": ""}], []

        def opener(req, timeout):
            asked.append((req.full_url, req.get_header("Authorization"), json.loads(req.data)["cursor"]))
            return io.BytesIO(json.dumps(replies[len(asked) - 1]).encode())
        r = push.send("https://p.test/", "k", {"day": "2026-12-25", "events": []}, opener)
        self.assertEqual(r, {"sent": 9, "skipped": 0, "removed": 0, "failed": 1})
        self.assertEqual(asked, [("https://p.test/send", "Bearer k", ""), ("https://p.test/send", "Bearer k", "a")])

    def test_refuses_plain_http(self):
        with self.assertRaises(ValueError):
            push.send("http://p.test", "k", {}, None)


class AppFiles(unittest.TestCase):
    def test_written_next_to_page(self):
        with tempfile.TemporaryDirectory() as d:
            web.write_app_files(Path(d), {"generatedAt": "2026-12-25T07:44"})
            m = json.loads((Path(d) / "manifest.webmanifest").read_text(encoding="utf-8"))
            for name in [i["src"] for i in m["icons"]] + ["sw.js", "icon.svg", "apple-touch-icon.png", "badge-96.png"]:
                self.assertTrue((Path(d) / name).stat().st_size, name)
            self.assertEqual((m["id"], m["start_url"], m["scope"]), ("/apt-watcher/", "./", "./"))
            self.assertEqual(json.loads((Path(d) / "version.json").read_text())["generatedAt"], "2026-12-25T07:44")


if __name__ == "__main__":
    unittest.main()
