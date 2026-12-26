import unittest
from v5_engine.disposal import full_prepay, parse_rows, active_prepay, fetch_prepay, fetch_altered

FIRST = '投資人每日委託買賣該有價證券數量單筆達十交易單位或多筆累積達三十交易單位以上時，應就其當日已委託之買賣，向該投資人收取全部之買進價金'
SECOND = '證券商應就投資人每日已委託買賣該有價證券，向該投資人收取全部之買進價金或賣出證券'


class DisposalTests(unittest.TestCase):
    def test_first_disposal_does_not_need_odd_lot_prepay(self):
        self.assertFalse(full_prepay(FIRST))
        self.assertTrue(full_prepay(SECOND))
        self.assertTrue(full_prepay('約每二十分鐘撮合一次'))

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

    def test_full_cash_delivery_stocks_are_flagged_without_a_period(self):
        twse = [{'Code': '3593', 'Name': '力銘', 'PeriodicCallAuctionTrading': '**'}]
        row = lambda code, altered='', managed='', stop='': {'SecuritiesCompanyCode': code, 'AlteredTrading': altered, 'ManagedStock': managed, 'SuspensionOfTrading': stop}
        tpex = [row('3664', 'Ｙ'), row('6870', stop='Ｙ'), row('4804', managed='Ｙ')]    # 6870 只是停牌換發，不是全額交割
        got = fetch_altered(lambda url, params: twse if 'twse' in url else tpex)
        self.assertEqual(sorted(got), ['3593', '3664', '4804'])
        self.assertEqual(got['3664'], {'label': '全額交割股', 'start': '', 'end': '9999-12-31'})
        for bad in ([], {'stat': 'x'}, [{'other': 1}]):
            with self.assertRaises(ValueError):
                fetch_altered(lambda url, params: bad if 'twse' in url else tpex)

    def test_listed_full_cash_delivery_disposal_text_is_left_to_the_altered_list(self):
        # 上市全額交割股的處置公告沒有「收取全部」，由變更交易方法名單標示。
        self.assertFalse(full_prepay('變更交易方法有價證券，證券經紀商向投資人預收款券須同時合下列規定'))

    def test_bad_response_raises(self):
        with self.assertRaises(ValueError):
            fetch_prepay('2026-12-03', getter=lambda url, params: {'stat': 'fail'})


if __name__ == '__main__':
    unittest.main()
