import contextlib
import csv
import datetime as dt
import io
import re
import sqlite3
import unittest
from unittest import mock

import requests

import monthly_revenue as mr

PAGE = ("<table><tr><th class=tt>公司<br>代號</th><th>公司名稱</th></tr>"
        "<tr align=right><td align=center>1101</td><td align=left>台泥</td><td nowrap>  16,357,176</td>"
        "<td nowrap> 14,321,556</td><td nowrap> 13,882,248</td><td nowrap>14.21</td><Td nowrap>17.82</td></tr>"
        "<tr align=right><td align=center>2330</td><td>台積電</td><td>不適用</td><td>1</td><td>不適用</td></tr>"
        "<tr><td>合計</td><td>合計</td><td>1</td><td>1</td><td>1</td></tr></table>")


def memory():
    con = sqlite3.connect(":memory:")
    con.execute(mr.SCHEMA)
    con.execute(mr.SEEN)
    return con


class MonthlyRevenueTest(unittest.TestCase):
    def test_parse_skips_headers_and_totals(self):
        self.assertEqual(mr.parse(PAGE), [("1101", "台泥", 16357176, 13882248), ("2330", "台積電", None, None)])

    def test_backfill_uses_deadline_and_live_keeps_first_seen(self):
        con = memory()
        mr.store(con, "sii", 2025, 12, {"1101": ("台泥", 10, 9)}, "backfill", dt.date(2026, 11, 23))
        self.assertEqual(con.execute("SELECT available FROM revenue").fetchone()[0], "2026-01-11")
        mr.store(con, "sii", 2026, 10, {"1101": ("台泥", 10, 9)}, "live", dt.date(2026, 11, 5))
        added, changed = mr.store(con, "sii", 2026, 10, {"1101": ("台泥", 11, 9)}, "live", dt.date(2026, 11, 20))
        self.assertEqual((added, changed), (0, 1))
        row = con.execute("SELECT revenue, available, updated FROM revenue WHERE ym='2026-10'").fetchone()
        self.assertEqual(row, (11, "2026-11-05", "2026-11-20"))

    def test_check_waits_for_deadline_then_requires_full_month(self):
        con = memory()
        for n, market in enumerate(mr.MARKETS):
            full = {f"{n + 1}{i:03d}": ("x", 1, 1) for i in range(900)}
            mr.store(con, market, 2026, 9, full, "backfill", dt.date(2026, 11, 1))
        mr.check(con, dt.date(2026, 11, 11))          # 期限隔天前只檢查 9 月
        with self.assertRaises(SystemExit):
            mr.check(con, dt.date(2026, 11, 12))      # 10 月仍空 → 告警


def open_row(code, revenue, last=9, ym="11610", made="1161112"):
    return {"出表日期": made, "資料年月": ym, "公司代號": code, "公司名稱": "x", "營業收入-當月營收": str(revenue), "營業收入-去年當月營收": str(last)}


class Site:
    """假的官方網站。old(market, month, kind) 回傳例外、狀態碼或頁面；data 是開放資料內容或例外。"""

    def __init__(self, old, data, first=None):
        self.first = first          # 第一個備援網址的回應（預設和第二個相同）
        self.old, self.data, self.calls = old if callable(old) else lambda *a: old, data, []

    def get(self, url, timeout):
        self.calls.append(url)
        r = requests.Response()
        r.status_code = 200
        if "mopsov" in url:
            market, month, kind = re.search(r"t21/(\w+)/t21sc03_\d+_(\d+)_(\d)", url).groups()
            got = self.old(market, int(month), int(kind))
            if isinstance(got, Exception):
                raise got
            if isinstance(got, int):
                r.status_code = got
            else:
                r._content = got.encode("cp950")
        else:
            data = self.data.get("sii" if url.endswith(("_L", "_L.csv")) else "otc") if isinstance(self.data, dict) and "sii" in self.data else self.data
            if self.first is not None and not url.endswith(".csv"):
                data = self.first
            if isinstance(data, Exception):
                raise data
            r.json = lambda: data
            if url.endswith(".csv"):
                text = io.StringIO()
                if isinstance(data, list) and data:
                    w = csv.DictWriter(text, data[0].keys())
                    w.writeheader()
                    w.writerows(data)
                r._content = text.getvalue().encode("utf-8-sig")
        return r


DEAD = requests.ConnectionError("x")
SMALL = {"sii": 1, "otc": 0}


def page(*rows):
    return "".join(f"<tr><td>{c}</td><td>x</td><td>{v}</td><td>1</td><td>9</td></tr>" for c, v in rows)


class FallbackTest(unittest.TestCase):
    """舊站停站時改用官方開放資料。每一項都是獨立測試者找到過的漏洞或明訂的行為。"""

    def run_update(self, con, site, day=dt.date(2027, 11, 12), least=None):
        out = io.StringIO()
        with mock.patch.object(mr, "session", lambda: site), mock.patch.object(mr.time, "sleep"), \
                mock.patch.object(mr, "MIN_ROWS", least or mr.MIN_ROWS), contextlib.redirect_stdout(out):
            self.unread = mr.update(con, day)
        return out.getvalue()

    def rows(self, con):
        return con.execute("SELECT ym, code, revenue, available, updated FROM revenue ORDER BY ym, code").fetchall()

    def test_dead_site_uses_open_data_with_few_requests(self):
        for old in (DEAD, 503, 403, 404, "<html>本網站已停止服務</html>"):
            con, site = memory(), Site(old, [open_row("1101", 10)])
            self.run_update(con, site)
            self.assertEqual(self.rows(con), [("2027-10", "1101", 10, "2027-11-12", "2027-11-12")], old)
            self.assertEqual(sum("mopsov" not in u for u in site.calls), 2)       # 每個網址只下載一次
            if isinstance(old, Exception):
                self.assertEqual(sum("mopsov" in u for u in site.calls), 8)       # 每個市場只在第一頁重試

    def test_second_official_address_is_used_when_the_first_fails(self):
        for first in (DEAD, [], [{"改版": 1}], {"error": "x"}):
            con, site = memory(), Site(DEAD, [open_row("1101", 10)], first)
            self.run_update(con, site)
            self.assertEqual(self.rows(con), [("2027-10", "1101", 10, "2027-11-12", "2027-11-12")], first)
            self.assertEqual(sum("mopsov" not in u for u in site.calls), 4)       # 兩個市場各兩個網址，各一次

    def test_rows_found_after_the_evening_plan_are_usable_from_the_next_day(self):
        for hour, want in ((17, "2027-11-05"), (20, "2027-11-06")):
            con = memory()
            clock = mock.Mock(wraps=dt.datetime)
            clock.now.return_value = dt.datetime(2027, 11, 5, hour, 20, tzinfo=mr.TPE)
            with mock.patch.object(mr.dt, "datetime", clock):
                self.run_update(con, Site(PAGE, []), None, SMALL)
            self.assertEqual({r[3:] for r in self.rows(con)}, {(want, "2027-11-05")})

    def test_healthy_site_never_asks_the_fallback(self):
        con, site = memory(), Site(PAGE, DEAD)
        out = self.run_update(con, site, dt.date(2027, 11, 5), SMALL)
        self.assertTrue(all("mopsov" in u for u in site.calls))
        self.assertNotIn("備援", out)
        self.assertEqual(self.unread, [])

    def test_unpublished_month_is_not_a_failure_even_without_fallback(self):
        con = memory()
        out = self.run_update(con, Site(lambda k, m, i: 404 if m == 10 else PAGE, [open_row("1101", 5, ym="11609")]), dt.date(2027, 11, 1), SMALL)
        self.assertIn("sii 2027-10 尚未公布", out)
        self.run_update(con, Site(lambda k, m, i: 404 if m == 10 else PAGE, DEAD), dt.date(2027, 11, 1), SMALL)
        self.assertEqual(self.unread, [])

    def test_both_sources_down_is_reported_and_ends_in_failure(self):
        for old in (DEAD, 503, 403, 404, "<html>停止服務</html>"):
            con = memory()
            out = self.run_update(con, Site(old, DEAD), dt.date(2027, 11, 5))
            self.assertEqual(self.unread, ["sii 2027-09", "otc 2027-09", "sii 2027-10", "otc 2027-10"], old)
            self.assertNotIn("尚未公布", out)
            self.run_update(con, Site(old, [open_row("1101", 5, ym="11609")]), dt.date(2027, 11, 5), SMALL)
            self.assertIn("sii 2027-10", self.unread)                             # 備援還沒有新月份，也不能說尚未公布
        with mock.patch.object(mr, "connect", memory), mock.patch.object(mr, "check"), mock.patch.object(mr, "update", lambda con: ["sii 2027-10"]):
            with self.assertRaises(SystemExit):
                mr.main(["update"])

    def test_one_refused_page_does_not_switch_off_the_rest(self):
        con = memory()
        self.run_update(con, Site(lambda k, m, i: 403 if (k, m, i) == ("sii", 9, 1) else PAGE, []), dt.date(2027, 11, 5), SMALL)
        self.assertEqual({r[0] for r in self.rows(con)}, {"2027-09", "2027-10"})
        con = memory()                                                            # 上櫃連不上，上市照讀
        self.run_update(con, Site(lambda k, m, i: DEAD if k == "otc" else page(("1101", 7)), [open_row("1101", 5, ym="11608")]), dt.date(2027, 11, 5), SMALL)
        self.assertEqual([r[:3] for r in self.rows(con)], [("2027-09", "1101", 7), ("2027-10", "1101", 7)])
        self.assertEqual(self.unread, [])

    def test_missing_domestic_page_is_filled_by_the_fallback(self):
        con = memory()
        self.run_update(con, Site(lambda k, m, i: page(("4137", 7)) if i else "<html>登入</html>", [open_row("1101", 5), open_row("4137", 6)]), dt.date(2027, 11, 5), SMALL)
        self.assertEqual({r[1]: r[2] for r in self.rows(con) if r[0] == "2027-10"}, {"1101": 5, "4137": 7})

    def test_failed_foreign_page_keeps_the_domestic_page(self):
        for bad in (503, 403, DEAD):
            con = memory()
            site = Site(lambda k, m, i: bad if i else page(("1101", 7)), [open_row("1101", 5), open_row("4137", 6)])
            self.run_update(con, site, dt.date(2027, 11, 5), SMALL)
            self.assertEqual({r[1]: r[2] for r in self.rows(con) if r[0] == "2027-10"}, {"1101": 7, "4137": 6}, bad)
            self.assertEqual(self.unread, [])

    def test_lost_foreign_page_after_the_deadline_asks_the_fallback(self):
        con = memory()
        self.run_update(con, Site(lambda k, m, i: 404 if i else page(("1101", 7)), [open_row("4137", 6)]), least=SMALL)
        self.assertIn(("2027-10", "4137", 6), [r[:3] for r in self.rows(con)])

    def test_only_foreign_page_left_is_reported_when_the_fallback_cannot_help(self):
        for gone in (404, "<html>公告</html>"):
            con = memory()
            self.run_update(con, Site(lambda k, m, i: page(("4137", 7)) if i else gone, DEAD), dt.date(2027, 11, 5))
            self.assertEqual(len(self.unread), 4)
            self.assertEqual(self.rows(con)[-1][:3], ("2027-10", "4137", 7))

    def test_old_site_wins_when_both_answer(self):
        con = memory()
        for day in (18, 19, 20, 21):                                              # 期限後筆數不足，每天都會問備援
            self.run_update(con, Site(page(("1101", 100)), [open_row("1101", 50, made=f"11611{day - 1}"), open_row("2454", 7)]), dt.date(2027, 11, day))
            self.assertEqual([r[1:3] for r in self.rows(con) if r[0] == "2027-10"], [("1101", 100), ("2454", 7)])

    def test_newer_report_replaces_older_report_but_nothing_goes_back(self):
        con = memory()
        for day, value, made, want in ((15, 100, "1161110", 100), (16, 200, "1161114", 200), (17, 100, "1161110", 200), (18, 200, "1161114", 200)):
            self.run_update(con, Site(DEAD, [open_row("1101", value, made=made)]), dt.date(2027, 11, day))
            self.assertEqual(self.rows(con)[0][2], want)
        self.assertEqual(self.rows(con)[0][3:], ("2027-11-15", "2027-11-16"))
        self.run_update(con, Site(page(("1101", 300)), []), dt.date(2027, 11, 20))
        self.run_update(con, Site(DEAD, [open_row("1101", 200, made="1161119")]), dt.date(2027, 11, 21))
        self.assertEqual(self.rows(con)[0][2], 300)

    def test_rows_from_before_this_version_are_dated_by_their_last_change(self):
        con = memory()
        mr.store(con, "sii", 2027, 10, {"1101": ("x", 1, 9), "1102": ("x", 1, 9)}, "live", dt.date(2027, 11, 5))
        mr.store(con, "sii", 2027, 10, {"1101": ("x", 2, 9)}, "live", dt.date(2027, 11, 15))
        self.run_update(con, Site(DEAD, [open_row("1101", 1), open_row("1102", 3)]), dt.date(2027, 11, 20))
        self.assertEqual([r[1:] for r in self.rows(con)], [("1101", 2, "2027-11-05", "2027-11-15"), ("1102", 3, "2027-11-05", "2027-11-20")])

    def test_unreadable_numbers_never_enter_or_erase(self):
        con = memory()
        for bad in ("", "-", "100.0", None):
            self.run_update(con, Site(DEAD, [open_row("1101", bad)]))
            self.assertEqual(self.rows(con), [])
            self.assertEqual(self.unread[-1], "otc 2027-10")
        self.run_update(con, Site(DEAD, [open_row("1101", 100, last=90)]), dt.date(2027, 11, 13))
        self.run_update(con, Site(DEAD, [open_row("1101", 100, last="", made="1161114")]), dt.date(2027, 11, 15))
        self.assertEqual(con.execute("SELECT revenue, last_year, available, updated FROM revenue").fetchall(), [(100, 90, "2027-11-13", "2027-11-13")])

    def test_other_month_or_broken_fallback_changes_nothing(self):
        for data in ([open_row("1101", 10, ym="11609x")], [open_row("1101", 10, ym="11608")], [], DEAD, [{"改版": 1}], {"error": "x"}, None,
                     [open_row("1101", 10, made="x")]):
            con = memory()
            self.run_update(con, Site(DEAD, data))
            self.assertEqual(self.rows(con), [], data)
            self.assertEqual(len(self.unread), 4)

    def test_slow_old_site_is_abandoned_in_time(self):
        con, clock = memory(), [0]
        def slow(*a):
            clock[0] += 60
            return 503
        with mock.patch.object(mr.time, "monotonic", lambda: clock[0]):
            self.run_update(con, Site(slow, [open_row("1101", 10)]))
        self.assertLessEqual(clock[0], 900)
        self.assertEqual(len(self.rows(con)), 1)

    def test_compare_warns_about_a_useless_fallback(self):
        con = memory()
        for market, base in (("sii", 1000), ("otc", 3000)):
            mr.store(con, market, 2027, 10, {f"{base + i}": ("x", 5, 9) for i in range(100)}, "live", dt.date(2027, 11, 5))
        good = {"sii": [open_row(f"{1000 + i}", 5) for i in range(100)], "otc": [open_row(f"{3000 + i}", 5) for i in range(100)]}
        def run(data, day=dt.date(2027, 11, 20)):
            out = io.StringIO()
            with mock.patch.object(mr, "session", lambda: Site(DEAD, data)), mock.patch.object(mr.time, "sleep"), contextlib.redirect_stdout(out):
                mr.compare(con, day)
            return out.getvalue()
        self.assertIn("相同 100", run(good))
        run({**good, "sii": good["sii"][:50]}, dt.date(2027, 11, 9))              # 期限前家數少是正常的
        for market, base in (("sii", 1000), ("otc", 3000)):
            mr.store(con, market, 2027, 11, {f"{base + i}": ("x", 5, 9) for i in range(100)}, "live", dt.date(2027, 12, 5))
        run(good, dt.date(2027, 12, 20))                                          # 新月份晚幾天是正常的
        with self.assertRaises(SystemExit):
            run(good, dt.date(2027, 12, 21))
        for bad in ({**good, "sii": good["sii"][:50]}, {**good, "sii": DEAD}, {**good, "otc": []},
                    {**good, "otc": [open_row(f"{3000 + i}", 6) for i in range(100)]}):
            with self.assertRaises(SystemExit):
                run(bad)


class ReleaseDownloadTest(unittest.TestCase):
    def test_recovers_staged_copy_left_by_interrupted_upload(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "monthly_revenue.sqlite3"
            calls = []

            def fake(cmd, **kw):
                calls.append(cmd[cmd.index("-p") + 1])
                if cmd[cmd.index("-p") + 1] == db.name + ".new":
                    (db.parent / (db.name + ".new")).write_text("x")
                    return mock.Mock(returncode=0, stderr="")
                return mock.Mock(returncode=1, stderr="no assets match")
            with mock.patch.object(mr, "DB", db), mock.patch.object(mr.subprocess, "run", fake), \
                    contextlib.redirect_stdout(io.StringIO()):
                mr.release("download")
            self.assertEqual(calls, [db.name, db.name + ".new"])
            self.assertEqual(db.read_text(), "x")
            self.assertFalse((db.parent / (db.name + ".new")).exists())

    def test_missing_everywhere_still_stops(self):
        with mock.patch.object(mr.subprocess, "run", return_value=mock.Mock(returncode=1, stderr="none")):
            with self.assertRaises(SystemExit):
                mr.release("download")


if __name__ == "__main__":
    unittest.main()
