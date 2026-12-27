"""除權息公告的備用來源（交易所除權除息預告表）：只補缺的事件，日期或金額對不起來就停止。"""
import json
import tempfile
import unittest

import pandas as pd

from v5_engine import ex_rights_fallback as X
from v5_engine.corporate_actions import build_events
from v5_engine.market_store import MarketStore

THROUGH, CUTOFF = '2026-12-24', '2026-10-22'
FIELDS = ['除權除息日期', '股票代號', '名稱', '除權息', '無償配股率', '現金增資配股率', '現金增資認購價', '現金股利']
ETF = ['116年02月25日', '00940', '高息', '息', '0.00000000', '0.00000000', '0.0', '<p>待公告實際收益分配金額</p>']


def twse(*rows):
    data = [ETF, *([f'{int(d[:4]) - 1911}年{d[5:7]}月{d[8:]}日', code, '某', kind, stock, paid, '0', cash] for d, code, kind, stock, paid, cash in rows)]
    return json.dumps({'stat': 'OK', 'fields': FIELDS, 'data': data}, ensure_ascii=False).encode()


def announcement(code, known, ex, cash=None, stock=None, period='115年前半年度', paid=None):
    return {'symbol': code, '公告日期': known, '股利所屬期間': period, '普通股每股面額': '新台幣10.0000元',
            '除息交易日': ex if cash else None, '盈餘分配之股東現金股利(元/股)': cash, '現金股利發放日': paid,
            '除權交易日': ex if stock else None, '盈餘轉增資配股(元/股)': stock}


class ExRightsFallbackTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = MarketStore(self.folder.name)
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(self.store.close)
        columns = list(announcement('1', None, None)) + ['stock_id']
        self.store._frames['dividend_announcement'] = pd.DataFrame([dict.fromkeys(columns)]).assign(stock_id='9999')
        self.store.db.executemany('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)',
                                  [(THROUGH, c, 1, 1, 1, 1, 1, 'TWSE') for c in ('2330', '2454', '2317', '1101')])

    def ex_result(self, day, code):
        self.store.db.execute('INSERT INTO references_by_date VALUES(?,?,2,1,?)', (day, code, 'https://www.twse.com.tw/exchangeReport/TWT49U'))

    def official(self, *rows):
        for i, row in enumerate(rows):
            self.store.db.execute('INSERT INTO announcements VALUES(?,?,?)', (f'{row["symbol"]}{i}', json.dumps(row, ensure_ascii=False), 'mops'))

    def apply(self, *rows, through=THROUGH, seen='2026-12-20'):
        forecast, _ = X.read('sii', lambda url, params, post=False: twse(*rows), through)
        return X.apply(self.store, 'sii', forecast, through, CUTOFF, seen, frozenset())

    def events(self, as_of=THROUGH):
        rows = pd.DataFrame([json.loads(b) for b, in self.store.db.execute('SELECT body FROM announcements ORDER BY rowid')])
        days = pd.bdate_range('2026-12-01', as_of)
        close = pd.DataFrame(100., index=days, columns=['2330', '2454', '2317', '1101'])
        found = build_events(rows, close, close, as_of=as_of)
        return {(str(d.date()), c): (e.get('cash'), e.get('payment') and str(e['payment'].date()), round(e.get('ratio', 1.), 4))
                for d, codes in found.items() for c, e in codes.items()}

    def test_new_dividends_and_stock_grants_are_added_once(self):
        rows = [('2026-12-30', '2330', '息', '0.0', '0.0', '5.00000000'), ('2026-12-31', '2454', '權息', '0.05000000', '0.0', '2.50000000'),
                ('2026-12-29', '2317', '權', '0.00000000', '0.10779602', '0.0')]              # 現金增資不是配股
        self.assertEqual(self.apply(*rows), ['2330 2026-12-30 息', '2454 2026-12-31 息', '2454 2026-12-31 權'])
        want = {('2026-12-30', '2330'): (5., None, 1.), ('2026-12-31', '2454'): (2.5, None, 1.05)}
        self.assertEqual(self.events(), want)
        self.apply(*rows, through='2026-12-25')
        self.assertEqual(self.events('2026-12-25'), want)
        known = {json.loads(b)['公告日期'] for b, in self.store.db.execute('SELECT body FROM announcements')}
        self.assertEqual(known, {THROUGH})                                                   # 保留第一次知道的日期

    def test_matching_announcement_keeps_its_payment_date(self):
        self.official(announcement('2330', '2026-12-01', '2026-12-30', cash='5', paid='2027-01-20'))
        self.assertEqual(self.apply(('2026-12-30', '2330', '息', '0', '0', '5.00100000')), [])
        self.assertEqual(self.events(), {('2026-12-30', '2330'): (5., '2027-01-20', 1.)})

    def test_revised_amount_follows_the_exchange(self):
        self.official(announcement('2330', '2026-12-01', '2026-12-30', cash='5', paid='2027-01-20'))
        self.apply(('2026-12-30', '2330', '息', '0', '0', '4.90000000'))
        self.assertEqual(self.events(), {('2026-12-30', '2330'): (4.9, '2027-01-20', 1.)})

    def test_rescheduled_date_replaces_the_old_one(self):
        self.official(announcement('2330', '2026-12-01', '2026-12-30', cash='5', stock='1'))
        self.apply(('2027-01-06', '2330', '權息', '0.10000000', '0', '5.0'))
        self.assertEqual(self.events(), {('2027-01-06', '2330'): (5., None, 1.1)})
        self.apply(('2027-01-08', '2330', '權息', '0.10000000', '0', '5.0'))                   # 再改一次
        self.assertEqual(self.events(), {('2027-01-08', '2330'): (5., None, 1.1)})

    def test_postponed_dividend_stays_single_after_the_old_date(self):
        self.official(announcement('2330', '2026-12-01', '2026-12-28', cash='5', stock='1', paid='2027-01-20', period=None))
        want = {('2027-01-05', '2330'): (5., None, 1.1)}
        for day in ('2026-12-24', '2026-12-25', '2026-12-28', '2026-12-29', '2027-01-04', '2027-01-05', '2027-01-06', '2027-01-15'):
            if day == '2027-01-05':
                self.ex_result(day, '2330')
            self.apply(('2027-01-05', '2330', '權息', '0.10000000', '0', '5.0'), through=day)
            self.assertEqual(self.events(day), want, day)
        known = {json.loads(b)['公告日期'] for b, in self.store.db.execute("SELECT body FROM announcements WHERE source LIKE 'forecast:%'")}
        self.assertEqual(known, {THROUGH})

    def test_dividend_brought_forward_stays_single(self):
        self.official(announcement('2330', '2026-12-01', '2027-01-08', cash='5'))
        for day in ('2026-12-24', '2026-12-28', '2026-12-29', '2027-01-04', '2027-01-08', '2027-01-11'):
            if day == '2026-12-28':
                self.ex_result(day, '2330')
            self.apply(*[('2026-12-28', '2330', '息', '0', '0', '5.0')] * (day < '2027-01-06'), through=day)     # 過幾天就不再列出
            self.assertEqual(self.events(day), {('2026-12-28', '2330'): (5., None, 1.)}, day)

    def test_postponed_after_missed_runs(self):
        self.apply(('2026-12-28', '2330', '息', '0', '0', '5.0'))
        self.official(announcement('2454', '2026-12-01', '2026-12-28', cash='3'))
        rows = ('2027-01-06', '2330', '息', '0', '0', '5.0'), ('2027-01-07', '2454', '息', '0', '0', '3.0')
        self.apply(*rows, through='2026-12-29')
        self.assertEqual(self.events('2026-12-29'), {('2027-01-06', '2330'): (5., None, 1.), ('2027-01-07', '2454'): (3., None, 1.)})

    def test_old_date_passing_without_a_result_stops(self):
        self.official(announcement('2330', '2026-12-01', '2026-12-28', cash='5'))          # 延到很後面，預告表還沒列新日期
        for day in ('2026-12-24', '2026-12-28', '2026-12-29'):
            with self.assertRaisesRegex(ValueError, '取消或延期.*2330 2026-12-28'):
                self.apply(through=day)
        self.ex_result('2026-12-29', '2330')                                               # 颱風順延一天，照常
        self.assertEqual(self.apply(through='2026-12-29'), [])

    def test_short_postponement_after_a_missed_run_is_counted_once(self):
        self.official(announcement('2330', '2026-12-01', '2026-12-29', cash='5'))
        self.store.db.execute("INSERT INTO bars VALUES('2026-12-29','2330',1,1,1,1,1,'TWSE')")       # 原訂日有開市，不是颱風順延
        self.ex_result('2026-12-31', '2330')
        self.apply(('2026-12-31', '2330', '息', '0', '0', '5.0'), through='2026-12-31')
        self.assertEqual(self.events('2026-12-31'), {('2026-12-31', '2330'): (5., None, 1.)})

    def test_moved_again_after_an_official_reschedule(self):
        self.official(announcement('2330', '2026-12-01', '2026-12-29', cash='5', stock='1'), announcement('2330', '2026-12-18', '2027-01-04', cash='5', stock='1'))
        self.apply(('2027-01-08', '2330', '權息', '0.10000000', '0', '5.0'))
        self.assertEqual(self.events(), {('2027-01-08', '2330'): (5., None, 1.1)})

    def test_result_of_the_other_leg_does_not_revive_the_old_date(self):
        self.official(announcement('2330', '2026-12-01', '2026-12-28', cash='5'), announcement('2330', '2026-12-02', '2026-12-30', stock='1'))
        want = {('2027-01-06', '2330'): (5., None, 1.), ('2026-12-30', '2330'): (None, None, 1.1)}
        for day in ('2026-12-24', '2026-12-28', '2026-12-29', '2026-12-30', '2026-12-31', '2027-01-06'):
            if day in ('2026-12-30', '2027-01-06'):
                self.ex_result(day, '2330')                                                  # 沒有 12-28、12-29 的行情，看起來像臨時休市
            self.apply(('2027-01-06', '2330', '息', '0', '0', '5.0'), *[('2026-12-30', '2330', '權', '0.1', '0', '0')] * (day <= '2026-12-30'), through=day)
            self.assertEqual(self.events(day), want, day)

    def test_moved_back_to_the_original_date(self):
        self.official(announcement('2330', '2026-12-01', '2027-01-05', cash='5', paid='2027-01-25'))
        self.apply(('2027-01-04', '2330', '息', '0', '0', '5.0'), through='2026-12-29')
        self.assertEqual(self.events('2026-12-29'), {('2027-01-04', '2330'): (5., None, 1.)})
        for day in ('2027-01-04', '2027-01-05', '2027-01-06'):
            if day == '2027-01-05':
                self.ex_result(day, '2330')
            self.apply(('2027-01-05', '2330', '息', '0', '0', '5.0'), through=day)
            self.assertEqual(self.events(day), {('2027-01-05', '2330'): (5., '2027-01-25', 1.)}, day)

    def test_truncated_share_ratio_is_restored(self):
        row = lambda ratio: X.parse(twse(('2026-12-30', '2330', '權', ratio, '0', '0')))[-1][2]['stock']
        self.assertEqual([row('0.07999999'), row('0.05000001'), row('0.04567891')], [.08, .05, .04567891])

    def test_ex_date_during_a_trading_halt_is_kept(self):
        self.official(announcement('2330', '2026-12-01', '2026-12-28', cash='5'))
        self.store.db.executemany("INSERT INTO bars VALUES(?,'2454',1,1,1,1,1,'TWSE')", [('2026-12-28',), ('2026-12-29',)])
        self.assertEqual(self.apply(through='2026-12-29'), [])                                # 2330 停牌，交易所沒有除息紀錄
        self.assertEqual(self.events('2026-12-29'), {('2026-12-28', '2330'): (5., None, 1.)})
        self.apply(('2027-01-06', '2330', '息', '0', '0', '5.0'), through='2026-12-29')        # 停牌但改列別天，仍算改期
        self.assertEqual(self.events('2026-12-29'), {('2027-01-06', '2330'): (5., None, 1.)})
        self.store.db.execute("INSERT INTO bars VALUES('2026-12-29','2330',1,1,1,1,1,'TWSE')")
        with self.assertRaisesRegex(ValueError, '取消或延期.*2330 2026-12-28'):                  # 只是一天沒成交，不算停牌
            self.apply(through='2026-12-29')

    def test_forecast_date_that_never_happened_stops(self):
        self.apply(('2026-12-28', '2330', '息', '0', '0', '5.0'))                             # 中間漏跑，當天才發現已不在表上
        self.apply(('2026-12-28', '2330', '息', '0', '0', '5.0'), through='2026-12-28')
        with self.assertRaisesRegex(ValueError, '取消或延期.*2330 2026-12-28'):
            self.apply(through='2026-12-29')

    def test_another_dividend_soon_after_a_real_one_is_added(self):
        self.official(announcement('2330', '2026-12-01', '2026-12-22', cash='5'), announcement('2330', '2026-12-02', '2027-03-18', cash='5', period='115年後半年度'))
        self.ex_result('2026-12-22', '2330')
        self.apply(('2027-01-05', '2330', '息', '0', '0', '4.0'))
        self.assertEqual({d for d, _ in self.events()}, {'2026-12-22', '2027-01-05', '2027-03-18'})

    def test_moved_to_the_other_market_and_par_value(self):
        self.store.db.execute("INSERT INTO bars VALUES('2026-11-02','2330',1,1,1,1,1,'TPEx')")
        self.official(announcement('2330', '2026-12-01', '2026-12-29', cash='5'))
        X.apply(self.store, 'otc', [], THROUGH, CUTOFF, '2026-12-20', frozenset())
        with self.assertRaisesRegex(ValueError, '取消或延期'):
            X.apply(self.store, 'sii', [], THROUGH, CUTOFF, '2026-12-20', frozenset())

    def test_certain_until_covers_a_long_closure(self):
        closed = {str(d.date()) for d in pd.date_range('2027-02-02', '2027-02-10')}
        self.assertEqual(str(X.certain_until('2027-02-01', closed).date()), '2027-02-11')
        self.assertEqual(str(X.certain_until('2026-12-24', frozenset()).date()), '2026-12-31')

    def test_disagreements_in_the_next_days_stop_the_update(self):
        self.official(announcement('2330', '2026-12-01', '2026-12-30', cash='5'))
        with self.assertRaisesRegex(ValueError, '取消或延期.*2330 2026-12-30'):
            self.apply()
        with self.assertRaisesRegex(ValueError, '金額尚未公布'):
            self.apply(('2026-12-30', '2330', '息', '0', '0', '待公告'))
        self.store.db.execute('DELETE FROM announcements')
        self.official(announcement('2330', '2026-12-01', '2027-01-20', cash='5'))             # 還很遠的不急
        self.assertEqual(self.apply(('2027-01-15', '2454', '息', '0', '0', '待公告')), [])

    def test_outage_limit(self):
        for seen in (None, '2026-11-25'):
            with self.assertRaisesRegex(ValueError, '超過 28 天'):
                self.apply(seen=seen)
        self.apply(seen='2026-11-26')
        save = lambda page, day: self.store.save_document(page, day + 'T20:00:00', 'x', b'')
        save('ann:sii', '2027-02-10')
        save('ann:sii:115', '2027-01-05')                                                    # 只有去年度那頁壞掉
        self.assertEqual(X.last_read(self.store, 'sii', ['ann:sii:115']), '2027-01-05')
        self.assertIsNone(X.last_read(self.store, 'otc', ['ann:otc']))
        save('ann:otc', '2027-02-10')                                                        # 去年度那頁今年從沒讀到過
        self.assertEqual(X.last_read(self.store, 'otc', ['ann:otc:115']), '2026-12-31')

    def test_unusable_tables_use_the_second_address_or_stop(self):
        good = json.dumps([{'Date': '1151230', 'Code': '2330', 'Exdividend': '息', 'StockDividendRatio': '', 'SubscriptionRatio': '', 'CashDividend': '5.0'}]).encode()
        renamed = twse().replace('無償配股率'.encode(), '改名'.encode())
        for bad in (b'', b'<html></html>', b'[]', b'{"stat":"OK","tables":[]}', b'{"stat":"NO"}', renamed, twse()[:-30],
                    twse(('2026-12-30', '2330', '權', '50.0', '0', '0')), twse(('2026-12-30', '2330', '其他', '0', '0', '0'))):
            with self.subTest(bad[:30]):
                rows, url = X.read('sii', lambda u, p, post=False: good if 'openapi' in u else bad, THROUGH)
                self.assertEqual((rows, url), ([('2330', '2026-12-30', {'cash': 5., 'stock': 0.})], X.URLS['sii'][1]))
                with self.assertRaisesRegex(ValueError, '不能用'):
                    X.read('sii', lambda u, p, post=False: bad, THROUGH)
        with self.assertRaisesRegex(ValueError, '停止更新'):
            X.read('sii', lambda u, p, post=False: good, '2026-12-30')

    def test_weekly_check_names_the_broken_side(self):
        import datetime as dt
        import requests
        import sync_market
        from unittest.mock import patch
        rows = [announcement('2330', '2026-12-01', '2026-12-30', cash='5')]

        def check(mops=rows, table=twse(('2026-12-30', '2330', '息', '0', '0', '5.0'))):
            def getter(url, params=None, *, post=False):
                if 't108sb27' not in url:
                    return table
                if mops is None:
                    raise requests.ConnectionError('停站')
                return b''
            with patch.object(sync_market, 'announcement_rows', lambda *_, **__: mops), patch('builtins.print'):
                return X.weekly_check(getter, dt.date(2026, 12, 24))
        self.assertEqual(check(), [])
        down = check(mops=None)
        self.assertEqual((len(down), all('舊站' in p for p in down)), (2, True))
        bad = check(table=b'<html>')
        self.assertEqual((len(bad), all('預告表不能用' in p for p in bad)), (2, True))

    def test_refresh_uses_it_only_while_the_old_site_is_down(self):
        import requests
        from tests.test_local_market import AnnouncementYearRolloverTests, announcement_page
        saved, stored = AnnouncementYearRolloverTests().refresh('2026-12-28', {'115': announcement_page(200)})
        self.assertFalse([r for r in stored if r.get('備用來源')])

        class Down(dict):
            def __getitem__(self, year):
                raise requests.ConnectionError('停站')
        with self.assertRaisesRegex(ValueError, '停站.*預告表不能用'):                          # 兩個來源都壞
            AnnouncementYearRolloverTests().refresh('2026-12-28', Down())


if __name__ == '__main__':
    unittest.main()
