"""V6.0.23：官方資料格式改變時必須停下來報錯，不可默默略過。"""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from v5_engine.official_sources import is_placeholder, quote_rows
import daily_update


def twse(close_values):
    rows = [[f'{1101 + i}', '10', '11', '9', close, '1000'] for i, close in enumerate(close_values)]
    return {'stat': 'OK', 'date': '20261211', 'tables': [
        {'fields': ['證券代號', '開盤價', '最高價', '最低價', '收盤價', '成交金額'], 'data': rows}]}


class QuoteGuards(unittest.TestCase):
    def test_placeholders(self):
        for value in ('--', '----', '', None, ' -- '):
            self.assertTrue(is_placeholder(value))
        for value in ('10.5', '1,234', 'abc', '10元'):
            self.assertFalse(is_placeholder(value))

    def test_no_trade_rows_are_skipped(self):
        rows = quote_rows(twse(['10'] * 700 + ['--', '----']), 'TWSE', '2026-12-11')
        self.assertEqual(len(rows), 700)

    def test_unreadable_close_stops(self):
        with self.assertRaisesRegex(ValueError, '收盤價格式無法辨識'):
            quote_rows(twse(['10'] * 700 + ['10元']), 'TWSE', '2026-12-11')


class DailyPriceGuards(unittest.TestCase):
    def test_twse_unreadable_close_stops(self):
        body = {'stat': 'OK', 'date': '20261211', 'tables': [
            {'fields': ['證券代號', '收盤價'], 'data': [['2330', '1,000'], ['2317', '--'], ['2454', '1O5']]}]}
        with mock.patch.object(daily_update, '_get', return_value=json.dumps(body)):
            with self.assertRaisesRegex(RuntimeError, 'TWSE 收盤價格式無法辨識'):
                daily_update.twse_prices()

    def test_tpex_placeholder_skipped_and_bad_value_stops(self):
        ok = [{'SecuritiesCompanyCode': '6488', 'Close': '500', 'Date': '1151211'},
              {'SecuritiesCompanyCode': '6489', 'Close': '----', 'Date': '1151211'}]
        with mock.patch.object(daily_update, '_get', return_value=json.dumps(ok)):
            prices, _ = daily_update.tpex_prices()
        self.assertEqual(prices, {'6488': 500.0})
        bad = ok + [{'SecuritiesCompanyCode': '6490', 'Close': 'N/A', 'Date': '1151211'}]
        with mock.patch.object(daily_update, '_get', return_value=json.dumps(bad)):
            with self.assertRaisesRegex(RuntimeError, 'TPEx 收盤價格式無法辨識'):
                daily_update.tpex_prices()


if __name__ == '__main__':
    unittest.main()
