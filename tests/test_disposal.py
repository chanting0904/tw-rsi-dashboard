import unittest
from v5_engine.disposal import full_prepay, parse_rows, active_prepay, fetch_prepay

FIRST = '投資人每日委託買賣該有價證券數量單筆達十交易單位或多筆累積達三十交易單位以上時，應就其當日已委託之買賣，向該投資人收取全部之買進價金'
SECOND = '證券商應就投資人每日已委託買賣該有價證券，向該投資人收取全部之買進價金或賣出證券'


class DisposalTests(unittest.TestCase):
    def test_first_disposal_does_not_need_odd_lot_prepay(self):
        self.assertFalse(full_prepay(FIRST))
        self.assertTrue(full_prepay(SECOND))
        self.assertTrue(full_prepay('約每二十分鐘撮合一次'))

    def test_full_cash_delivery_stock_needs_prepay_only_on_repeat_disposal(self):
        text = '該有價證券係變更交易方法為全額交割者（約每{}分鐘撮合一次）證券經紀商向投資人預收款券須同時合下列規定：處置作業要點第六條第{}項。'
        self.assertFalse(full_prepay(text.format('十', '二')))
        self.assertTrue(full_prepay(text.format('二十五', '三')))

    def test_parse_and_active_window(self):
        twse = {'stat': 'OK', 'data': [[1, '115/12/03', '2330', 'x', 2, 'c', '115/12/04～115/12/17', '第二次處置', SECOND, ''],
                                       [2, '115/12/03', '2317', 'y', 1, 'c', '115/12/04～115/12/10', '第一次處置', FIRST, ''],
                                       [3, '115/11/20', '1101', 'z', 2, 'c', '115/11/21～115/12/03', '第二次處置', SECOND, ''],
                                       [4, '115/12/03', '030852', 'w', 2, 'c', '115/12/04～115/12/17', '第二次處置', SECOND, '']]}
        tpex = {'stat': 'ok', 'tables': [{'data': [[1, '115/12/03', '7717(../x)', 'v', 3, '115/12/04~115/12/10', 'r', '再次處置', SECOND]]}]}
        got = fetch_prepay('2026-12-03', getter=lambda url, params: twse if 'twse' in url else tpex)
        self.assertEqual(sorted(got), ['2330', '7717'])
        self.assertEqual(got['2330']['end'], '2026-12-17')
        self.assertEqual(active_prepay(parse_rows(twse['data'], 2, 6, 8), '2026-12-17'), {})

    def test_unparsed_full_prepay_period_raises(self):
        rows = [[1, '115/12/03', '2330', 'x', 2, 'c', '115/12/04-115/12/17', '第二次處置', SECOND, '']]
        with self.assertRaises(ValueError):
            parse_rows(rows, 2, 6, 8)
        # 第一次處置不影響零股，期間格式不同也不必中止。
        self.assertEqual(parse_rows([[1, '115/12/03', '2317', 'y', 1, 'c', '115/12/04-115/12/10', '第一次處置', FIRST, '']], 2, 6, 8), [])

    def test_bad_response_raises(self):
        with self.assertRaises(ValueError):
            fetch_prepay('2026-12-03', getter=lambda url, params: {'stat': 'fail'})


if __name__ == '__main__':
    unittest.main()
