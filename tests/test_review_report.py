import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'research_notes'))
import review_report as R

SHADOW = '''# 影子紀錄
| V6 原版 | -8.47% | +8.10% | +1.62% | — | — | — | 45.26% | -31.67% |
## 2027-02-02 複審對照（自 2026-10-02 起，資料至 2027-02-01；月營收最新 2026-12 月份 1997 筆、最近一次可用日 2027-01-12）

⚠ 表中「2015 起年化」都含事後挑選，不是預期。

| 版本 | 五日平均 | 減 V6 | 只看週五 | 減 V6 |
|---|---|---|---|---|
| V6 原版 | -1.31% | — | -8.47% | — |
| V7 64（SRc＋衰減 S45，複審主案） | -9.76% | -8.44 點 | -15.78% | -7.32 點 |
| 只用營收加速（RMA，觀察） | -0.76% | +0.55 點 | -9.84% | -1.37 點 |
'''
MONITOR = '''【營收加速】2026-10-02～2027-02-01，82 個交易日，累計 -3.42 百分點 → 警報：現象可能失效
  波動調整（只供參考，不取代上面的界線）：每日起伏是平常的 3.5 倍，調整後 t -0.45，歷史上算少見
【強勢】2026-10-02～2027-02-01，82 個交易日，累計 +5.00 百分點 → 沒有警報（不代表有效）
  波動調整（只供參考，不取代上面的界線）：每日起伏是平常的 1.9 倍，調整後 t +0.45，歷史上算常見
【弱勢出場】2026-10-02～2027-02-01，82 個交易日，累計 +2.00 百分點 → 沒有警報（不代表有效）
  波動調整（只供參考，不取代上面的界線）：每日起伏是平常的 1.1 倍，調整後 t +0.45，歷史上算常見
【名單內排名】可計算的交易日只有 12 天，太少，不判讀
'''
ADJUSTED = '''d      歷史起伏 0.23(0.18～0.28) 本次 0.78 倍數 3.35｜累計 -3.20 百分位 0.0% 逐月 {10: 0.83, 11: 1.76, 12: -5.79, 1: -0.4, 2: 0.9}｜t -0.54
d貝他    歷史起伏 0.22 逐月 {1: 9.9}｜t 0.16
e      歷史起伏 0.22(0.16～0.25) 本次 0.39 倍數 1.79｜累計 +1.16 百分位 27.4% 逐月 {10: 1.36, 11: 3.26, 12: -3.46, 1: 0.7, 2: -0.1}｜t 0.40
e60    歷史起伏 0.22 逐月 {1: 8.8}｜t 0.33
'''


class ReviewReportTest(unittest.TestCase):
    def test_table_is_read_from_the_review_section_only(self):
        rows = R.read_shadow(SHADOW, '2026-10-02', '2027-02-01')
        self.assertEqual(rows[R.V6], [-1.31, -8.47, 0, 0])
        self.assertEqual(rows[R.RMA], [-0.76, -9.84, .55, -1.37])
        self.assertEqual(rows[R.V7][2:], [-8.44, -7.32])   # 用原表的差距，不是 −9.76−(−1.31)＝−8.45

    def test_wrong_dates_months_or_failed_lookups_stop_the_report(self):
        for text, start, end in ((SHADOW, '2026-10-02', '2027-02-02'), (SHADOW, '2026-10-01', '2027-02-01'),
                                 (SHADOW.replace('最新 2026-12', '最新 2026-11'), '2026-10-02', '2027-02-01'),
                                 (SHADOW.replace('1997 筆', '300 筆'), '2026-10-02', '2027-02-01'),
                                 (SHADOW + '⚠ 配股查詢失敗：1101', '2026-10-02', '2027-02-01'),
                                 (SHADOW.replace('只用營收加速（RMA，觀察）', '改名'), '2026-10-02', '2027-02-01'), ('', 'a', 'b')):
            with self.assertRaises(SystemExit):
                R.read_shadow(text, start, end)
        self.assertEqual([R.expected_month(x) for x in ('2027-02-01', '2027-01-05', '2026-12-24', '2027-01-20')],
                         ['2026-12', '2026-11', '2026-11', '2026-12'])

    def test_the_users_rule_is_applied_and_never_decides_a_switch(self):
        rows = R.read_shadow(SHADOW, '2026-10-02', '2027-02-01')
        text = '\n'.join(R.verdict(rows))
        self.assertIn('只用營收加速（RMA，觀察）**：五日平均 +0.55 點，贏 V6', text)
        self.assertIn('不算確定的輸贏', text)
        self.assertRegex(text, r'V7 64[^\n]*-8\.44 點，沒有贏 V6 → 照你的規則\*\*不換')
        self.assertNotIn('兩個都領先', text)
        self.assertIn('兩個都領先', '\n'.join(R.verdict({R.V6: [0, 0, 0, 0], R.V7: [5, 1, 5, 1], R.RMA: [3, 1, 3, 1]})))
        self.assertIn('打平', '\n'.join(R.verdict({R.V6: [0, 0, 0, 0], R.V7: [0, 1, 0, 1], R.RMA: [0, 1, 0, 1]})))

    def test_monitor_reading_follows_the_rules_fixed_in_advance(self):
        m = R.read_monitor(MONITOR)
        self.assertEqual(m['營收加速'], (82, -3.42, '警報', 3.5))
        self.assertNotIn('名單內排名', m)
        self.assertIn('不能判斷', R.reading(m))
        calm = {k: (82, 0, '沒有', 1.0) for k in m}
        self.assertIn('不代表有效', R.reading(calm))
        self.assertIn('較明確的壞消息', R.reading({**m, '弱勢出場': (82, -2, '警報', 1.1)}))
        self.assertIn('中等壞消息', R.reading({**m, '強勢': (82, 0, '注意', 1.9)}))
        self.assertIn('明確的壞消息', R.reading({**calm, '營收加速': (82, -3, '警報', 1.0)}))
        self.assertIn('**明確的壞消息**：營收加速注意、弱勢出場警報', R.reading({**calm, '營收加速': (82, -1, '注意', 1.0), '弱勢出場': (82, -3, '警報', 1.0)}))
        self.assertIn('四成五', R.reading(calm))
        self.assertIn('先記下', R.reading({**calm, '強勢': (82, 0, '注意', 1.0)}))
        with self.assertRaises(SystemExit):
            R.read_monitor(MONITOR.replace('【強勢】', '【其他】'))

    def test_adjusted_rows_use_the_last_full_month_of_the_right_rows(self):
        self.assertEqual(R.read_adjusted(ADJUSTED, '2027-02-01'), (1, {'d': -0.4, 'e': 0.7}))
        self.assertEqual(R.read_adjusted(ADJUSTED, '2026-12-24')[1], {'d': -5.79, 'e': -3.46})
        with self.assertRaises(SystemExit):
            R.read_adjusted(ADJUSTED, '2027-03-31')

    def test_report_stops_when_a_monitor_line_covers_fewer_days(self):
        import pandas as pd
        rows, m = R.read_shadow(SHADOW, '2026-10-02', '2027-02-01'), R.read_monitor(MONITOR)
        make = lambda days: R.build('2026-10-02', '2027-02-01', rows, m, (1, {'d': -.4, 'e': .7}), pd.Series([5] * days), 'w', 'm', 'a', '| 網頁表 |', 3.456)
        self.assertIn('共 82 天', make(82))
        self.assertIn('| 網頁表 |', make(82))
        self.assertIn('| 0050 含息（對照，不列入換版規則） | +3.46% | +4.77 點 | +3.46% | +11.93 點 |', make(82))
        with self.assertRaises(SystemExit):
            make(83)

    def test_0050_is_total_return_from_the_start_close_and_stops_on_gaps(self):
        import pandas as pd
        import warning_line as WL
        self.assertEqual(R.read_etf('0050 含息 -1.2345%｜2026-10-22 之後的除息日：無\n'), -1.2345)
        with self.assertRaises(SystemExit):
            R.read_etf('0050 缺交易日')
        days = pd.DatetimeIndex(['2026-10-01', '2026-10-02', '2026-10-05', '2026-10-06'])
        base = pd.Series([90., 100.], index=days[:2])
        raw = pd.Series([200., 198., 202.], index=days[1:])        # 10/5 除息 4 元：前收 200、參考價 196
        old = WL.closes, WL.ex_days
        try:
            WL.closes, WL.ex_days = (lambda a, b: raw), (lambda a, b: {days[2]: 200 / 196})
            series, _ = WL.extend(base, days[3], days)
            self.assertAlmostEqual(WL.period_gain(series, days[1], days[3]), (202 / 196 - 1) * 100)
            WL.closes = lambda a, b: raw.drop(days[2])
            with self.assertRaises(SystemExit):
                WL.extend(base, days[3], days)
        finally:
            WL.closes, WL.ex_days = old
        with self.assertRaises(SystemExit):
            WL.period_gain(series, pd.Timestamp('2026-10-04'), days[3])

    def test_report_can_be_printed_when_output_is_redirected(self):
        source = Path(R.__file__).read_text(encoding='utf-8')
        self.assertIn("sys.stdout.reconfigure(encoding='utf-8'", source.split("if __name__ == '__main__':")[1])


class WebPlanCompareTest(unittest.TestCase):
    def test_summary_uses_the_start_close_and_refuses_short_data(self):
        import pandas as pd
        import web_plan_compare as W
        days = pd.DatetimeIndex(['2026-10-01', '2026-10-02', '2026-10-05', '2026-10-06'])
        navs = {(n, w): pd.Series([50., 100., 90., 100. + (w if n != 'V6 原版' else 0)], index=days) for n in W.PERIODS for w in range(1, 6)}
        out = W.summary(navs, '2026-10-02', '2026-10-06')
        self.assertEqual(tuple(round(x, 9) for x in out['V6 原版']), (0, 0, -10))
        self.assertEqual(tuple(round(x, 9) for x in out['只用營收加速']), (3, 5, -10))
        self.assertIn('+3.00 點', W.table(out))
        with self.assertRaises(SystemExit):
            W.summary(navs, '2026-10-02', '2026-10-07')


if __name__ == '__main__':
    unittest.main()
