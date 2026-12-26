import unittest

import pandas as pd

from v5_engine.innovation_board import innovation_codes, still_innovation, transfers, unregistered_transfers
from v5_engine.price_limits import at_limit, limit_flags, limit_prices, limit_state


class PriceLimitTests(unittest.TestCase):
    def test_tick_rounding_gives_real_limit_price(self):
        # 133.5 × 1.1 = 146.85 → 升降單位 0.5 → 146.5（只漲 9.74%）
        self.assertAlmostEqual(float(limit_prices(133.5, '2026-11-27')[0]), 146.5)
        self.assertTrue(at_limit(146.5, 146.5 / 133.5 - 1, '2026-11-27')[0])
        self.assertFalse(at_limit(146.0, 146.0 / 133.5 - 1, '2026-11-27')[0])
        self.assertAlmostEqual(float(limit_prices(133.5, '2026-11-27')[1]), 120.5)
        self.assertTrue(at_limit(120.5, 120.5 / 133.5 - 1, '2026-11-27')[1])

    def test_seven_percent_era(self):
        self.assertTrue(at_limit(107., .07, '2015-05-29')[0])
        self.assertFalse(at_limit(107., .07, '2015-06-01')[0])

    def test_thousand_dollar_tick_changes_in_july_2027(self):
        self.assertAlmostEqual(float(limit_prices(1001, '2027-07-02')[0]), 1100)
        self.assertAlmostEqual(float(limit_prices(1001, '2027-07-05')[0]), 1101)

    def test_flat_price_and_missing_previous_are_never_limits(self):
        days = pd.to_datetime(['2026-01-05', '2026-01-06', '2026-01-07'])
        price = pd.DataFrame({'1': [.05, .05, .05], '2': [None, 11., 12.1], '3': [10., 9., 9.]}, index=days)
        up, down = limit_flags(price, price)
        self.assertFalse(up['1'].any() or down['1'].any())
        self.assertEqual(up['2'].tolist(), [False, False, True])
        self.assertEqual(down['3'].tolist(), [False, True, False])

    def test_day_after_a_halt_is_compared_with_the_last_quote(self):
        # 5478 智冠 2023-12-22：前一日沒有報價，當天整日鎖跌停（188.5 → 170），不可當成能賣出
        days = pd.to_datetime(['2023-12-20', '2023-12-21', '2023-12-22', '2023-12-25'])
        price = pd.DataFrame({'dn': [188.5, None, 170., 153.], 'up': [100., None, 110., 110.], 'free': [100., None, 91., 91.],
                              'other': [100., None, 85., 85.], 'new': [None, None, 50., 55.]}, index=days)
        up, down = limit_flags(price, price)
        self.assertEqual(down['dn'].tolist(), [False, False, True, True])
        self.assertEqual(up['up'].tolist(), [False, False, True, False])
        self.assertFalse(up['free'].any() or down['free'].any())
        # 跌超過跌停價，代表參考價另有調整，不是鎖跌停
        self.assertFalse(down['other'].any())
        self.assertEqual(up['new'].tolist(), [False, False, False, True])
        for code in price:
            for day in days:
                self.assertEqual(limit_state(price, price, code, day), (up.at[day, code], down.at[day, code]))
        self.assertEqual(limit_state(price, price, 'none', days[2]), (False, False))


class InnovationBoardTests(unittest.TestCase):
    def test_names_include_foreign_issuers_only_with_suffix(self):
        info = pd.DataFrame({'stock_id': ['2258', '6924', '3231', '5236', '6869'],
                             '公司簡稱': ['鴻華先進-創', '榮惠-KY創', '緯創', '凌陽創新', '雲豹能源']})
        self.assertEqual(innovation_codes(info), {'2258', '6924'})

    def test_transferred_stock_is_excluded_only_before_leaving(self):
        days = pd.to_datetime(['2024-06-18', '2024-06-19'])
        mask = still_innovation(days, pd.Index(['6869', '2330']))
        self.assertEqual(mask['6869'].tolist(), [True, False])
        self.assertFalse(mask['2330'].any())
        self.assertIn('6873', transfers())

    def test_stale_name_is_reported(self):
        listed = {'2258': {'name': '鴻華先進'}, '6924': {'name': '榮惠-KY創'}}
        self.assertEqual(unregistered_transfers({'2258', '6924'}, listed), ['2258'])


if __name__ == '__main__':
    unittest.main()
