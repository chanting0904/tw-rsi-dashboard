"""營收加速加減碼（預設關閉）。啟用前要能證明：關閉＝純 V6、啟用只影響啟用後新買進的股票、不偷看、資料舊了就停。"""
import datetime as dt
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

import monthly_revenue as mr
from v5_engine import config, revenue_weight as rw
from v5_engine.config import StrategyConfig

SESSIONS = pd.bdate_range("2025-06-02", "2026-03-31")


def rows(values, code="1101", day=10):
    """values：從 2025-01 起的月營收；次月 day 日可用。"""
    months = pd.period_range("2025-01", periods=len(values), freq="M")
    return pd.DataFrame({"ym": [str(m) for m in months], "code": code, "revenue": values,
                         "available": [str((m + 1).to_timestamp().date() + dt.timedelta(days=day - 1)) for m in months]})


class SwitchTest(unittest.TestCase):
    def test_default_is_off_everywhere(self):
        self.assertEqual(StrategyConfig().revenue_weight_periods, ())
        self.assertEqual(config.REVENUE_WEIGHT_PERIODS, ())      # 使用者 2/2 決定要換時才改，改的那次要一併更新這項測試

    def test_periods_must_be_ordered_and_not_overlap(self):
        StrategyConfig(revenue_weight_periods=(("2027-02-12", "2027-08-02"), ("2028-02-01", None)))
        for bad in ((("2027-02-12", None), ("2028-02-01", None)), (("2027-02-12", "2027-02-01"),),
                    (("2027-02-12", "2027-08-02"), ("2027-08-02", None)), (("2027/02/12", None),)):
            with self.assertRaises(ValueError):
                StrategyConfig(revenue_weight_periods=bad)

    def test_active_includes_both_ends(self):
        periods = (("2027-02-12", "2027-08-06"),)
        self.assertEqual([rw.active(periods, d) for d in ("2027-02-11", "2027-02-12", "2027-08-06", "2027-08-07")], [False, True, True, False])
        self.assertFalse(rw.active((), "2027-02-12"))


class FactorTest(unittest.TestCase):
    def test_value_is_usable_only_after_the_session_it_was_published(self):
        frame = rw.acceleration(rows([10, 10, 10, 20, 20, 20]), SESSIONS, ["1101", "9999"])
        want = np.log(20 / 15)
        self.assertTrue(frame.loc[:"2025-07-10", "1101"].isna().all())      # 7/10 公布，7/10 當天還不能用
        self.assertAlmostEqual(frame.at[pd.Timestamp("2025-07-11"), "1101"], want)
        self.assertTrue(frame["9999"].isna().all())
        used = frame["1101"].dropna()
        self.assertEqual(len(used), rw.KEEP_SESSIONS + 1)                   # 沒有新營收時最多沿用 70 個交易日
        saturday = rw.acceleration(rows([10, 10, 10, 20, 20, 20], day=12), SESSIONS, ["1101"])["1101"].dropna()
        self.assertEqual(saturday.index[0], pd.Timestamp("2025-07-15"))     # 週六公布 → 週一算公布日 → 週二可用

    def test_missing_or_impossible_revenue_gives_no_value(self):
        for bad in ([10, None, 10, 20, 20, 20], [0, 0, 0, 0, 0, 0], [-90, 10, 10, 1, 1, 1]):
            self.assertTrue(rw.acceleration(rows(bad), SESSIONS, ["1101"]).isna().all().all(), bad)

    def test_future_rows_do_not_change_the_past(self):
        long, short = rows([10, 11, 12, 13, 14, 15, 99]), rows([10, 11, 12, 13, 14, 15])
        a, b = (rw.acceleration(x, SESSIONS, ["1101"]).loc[:"2025-08-11"] for x in (long, short))
        pd.testing.assert_frame_equal(a, b)

    def test_multipliers_follow_the_top_and_bottom_30_percent(self):
        codes = [str(i) for i in range(10)]
        frame = pd.DataFrame([list(range(10))], index=[pd.Timestamp("2026-01-02")], columns=codes, dtype=float)
        ranks = {c: 10 - i for i, c in enumerate(codes)}
        got = rw.multipliers(frame, frame.index[0], ranks)
        self.assertEqual({c: got[ranks[c]] for c in codes}, {**{c: .5 for c in "012"}, **{c: 1. for c in "345"}, **{c: 1.5 for c in "6789"}})
        frame.iloc[0, 5:] = np.nan
        self.assertEqual(len(rw.multipliers(frame, frame.index[0], ranks)), 5)   # 沒資料的不在表內 → 引擎用 ×1
        self.assertEqual(rw.multipliers(None, frame.index[0], ranks), {})
        self.assertEqual(rw.multipliers(frame, frame.index[0], {}), {})


class LoadTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "monthly_revenue.sqlite3"

    def database(self, last_read="2026-03-30", months=14, otc_read=None, drop=()):
        """上市、上櫃各一檔，營收 2025-01 起連續 months 個月；drop：[(市場, 月份)] 缺漏。"""
        self.path.unlink(missing_ok=True)
        con = sqlite3.connect(self.path)
        con.execute(mr.SCHEMA)
        con.execute(mr.SEEN)
        for market, code, read in (("sii", "1101", last_read), ("otc", "5347", otc_read or last_read)):
            for r in rows([10 + i for i in range(months)], code).itertuples():
                if (market, r.ym) not in drop:
                    con.execute("INSERT INTO revenue VALUES (?,?,?,?,?,?,?,?,?)", (r.ym, r.code, market, "x", r.revenue, 1, r.available, "live", r.available))
            if read:
                con.execute("INSERT INTO seen SELECT ym, code, ? FROM revenue WHERE code=? ORDER BY ym DESC LIMIT 1", (read, code))
        con.commit()
        con.close()

    def load(self, periods, live="2026-03-30", **more):
        with mock.patch.object(mr, "MIN_ROWS", {"sii": 1, "otc": 1}), redirect_stdout(StringIO()):
            return rw.load(self.path, SESSIONS, ["1101"], periods, live_signal_day=live and pd.Timestamp(live), **more)

    ON = (("2026-02-12", None),)

    def test_only_active_days_have_values(self):
        self.database()
        frame = self.load((("2026-02-12", "2026-03-06"),))["1101"].dropna()
        self.assertEqual((str(frame.index[0].date()), str(frame.index[-1].date())), ("2026-02-12", "2026-03-06"))

    def test_postponed_rebalance_follows_its_planned_day(self):
        self.database()
        moved = {pd.Timestamp("2026-03-09"): pd.Timestamp("2026-03-06")}
        frame = self.load((("2026-02-12", "2026-03-06"),), moves=moved)["1101"].dropna()
        self.assertEqual(str(frame.index[-1].date()), "2026-03-09")

    def test_live_plan_stops_when_a_market_was_not_read_recently(self):
        with self.assertRaises(ValueError):
            self.load(self.ON)                                              # 沒有檔案
        for read, otc in (("2026-03-20", None), ("2026-03-30", "2026-03-20")):
            self.database(last_read=read, otc_read=otc)
            with self.assertRaisesRegex(ValueError, "太舊"):
                self.load(self.ON)
        self.load(self.ON, live=None)                                       # 只跑歷史回測不要求最近讀過
        self.load((("2026-02-12", "2026-03-06"),))                          # 本週已停用時也不要求
        self.database(last_read=None)
        with self.assertRaisesRegex(ValueError, "未知"):
            self.load(self.ON)

    def test_live_plan_stops_when_any_of_the_last_six_due_months_is_missing(self):
        self.database()
        self.load(self.ON)
        for month in ("2025-09", "2025-11", "2026-01", "2026-02"):
            for market in ("sii", "otc"):
                self.database(drop=[(market, month)])
                with self.assertRaisesRegex(ValueError, "不完整.*" + month):
                    self.load(self.ON)
        self.database(drop=[("sii", "2025-08"), ("otc", "2025-08")])        # 6 個月以前的不影響
        self.load(self.ON)

    def test_due_month_waits_for_the_holiday_postponed_deadline(self):
        first = lambda day, off=(): str(rw.due_months(day, set(off))[0])
        self.assertEqual([first("2026-03-10"), first("2026-03-11")], ["2026-01", "2026-02"])
        self.assertEqual([first("2026-10-12"), first("2026-10-13")], ["2026-08", "2026-09"])      # 10/10 是週六 → 10/12
        closed = [f"2027-02-{d:02d}" for d in range(2, 11)]
        self.assertEqual([first("2027-02-11", closed), first("2027-02-12", closed)], ["2026-12", "2027-01"])


class EngineTest(unittest.TestCase):
    """用小型市場跑真正的引擎：啟用前買進的比重不變，啟用後新買進的才乘倍數。"""

    def test_weight_is_locked_at_entry(self):
        from types import SimpleNamespace
        from v5_engine.execution import execute_week
        days = pd.DatetimeIndex(["2026-01-02", "2026-01-09"])
        codes = [str(1000 + i) for i in range(10)]
        frame = lambda v: pd.DataFrame(v, index=days, columns=codes)
        close = frame(10.)
        target = frame(True)
        target.loc[days[0], codes[5:]] = False
        scores = frame([list(range(100, 90, -1))] * 2)
        factor = frame(np.nan)
        factor.loc[days[1]] = list(range(10))
        def run(f):
            ctx = SimpleNamespace(config=StrategyConfig(), close=close, open_=close, ma60=close, cap_ok=frame(True), targetA=target, r20s=scores,
                                  a_rank_scores=scores, adjusted_close=None, valuation_close=close, receivable_total=0., revenue_acceleration=f,
                                  security_status=None, live_day=None, signal_day=None, share_entitlements=[])
            pos, cash, no = {}, 1e6, frame(False)
            for day in days:
                cash, _, _ = execute_week(ctx, pos, cash, day, "close", (2.5, 1., .5), no, no, record=False)
            return {c: p["wc"] for c, p in pos.items()}
        off, on = run(None), run(factor)
        self.assertEqual({c: off[c] for c in codes[:5]}, {c: 2.5 for c in codes[:5]})
        self.assertEqual({c: on[c] for c in codes[:5]}, {c: off[c] for c in codes[:5]})     # 舊持股不變
        for i, c in enumerate(codes[5:], 5):
            if c in on:
                self.assertAlmostEqual(on[c], off[c] * (1.5 if i >= 6 else 1.))
        self.assertTrue(any(on[c] != off[c] for c in on if c in off))
        self.assertEqual(run(frame(np.nan)), off)


if __name__ == "__main__":
    unittest.main()
