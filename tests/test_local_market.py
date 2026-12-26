import datetime as dt
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zlib
import hashlib
from unittest.mock import patch
from sync_market import apply_manual_actions, forget_reductions, save_references, unexplained_jumps, update_financials

import pandas as pd

from sync_market import financial_effective_date, latest_quarter
from v5_engine.market_store import MarketStore, overlay
from v5_engine.official_sources import announcement_rows, date_string, quarter_roe, quote_rows


class OfficialInputTests(unittest.TestCase):
    def test_current_quarter_refreshes_and_revisions_do_not_rewrite_old_observations(self):
        def html(kind, profit):
            fields = ['公司代號', '本期淨利（淨損）'] if kind == 'income' else ['公司代號', '權益總計', '股本']
            values = ['2330', str(profit)] if kind == 'income' else ['2330', '1000', '100']
            return ('<table><tr>'+''.join('<th>'+x+'</th>' for x in fields)+'</tr><tr>'+''.join('<td>'+x+'</td>' for x in values)+'</tr></table>').encode()
        with tempfile.TemporaryDirectory() as folder:
            store=MarketStore(folder)
            store._frames['price:收盤價']=pd.DataFrame({'2330':[1.]},index=pd.to_datetime(['2026-10-22']))
            store._frames['company_basic_info']=pd.DataFrame([{'stock_id':'2330','公司名稱':'測試公司'}])
            for market in ['sii','otc']:
                for quarter in [1,2]:
                    for kind in ['income','balance']:
                        store.save_document(f'financial:{market}:2026Q{quarter}:{kind}','2026-10-28T21:00:00+08:00','test',html(kind,100 if quarter==1 else 140))
            requests=[]
            def getter(url,params,post):
                requests.append(url)
                return html('income' if 't163sb04' in url else 'balance',150)
            def financial(name):
                return pd.DataFrame({'2330':[4. if name.startswith('fundamental') else 100.]},index=pd.to_datetime(['2026-08-14']))
            with patch.object(store,'financial',side_effect=financial):
                update_financials(store,folder,'2026-10-29','2026-10-29T21:00:00+08:00',getter,{})
                self.assertEqual(len(requests),4)
                self.assertEqual(store.db.execute("SELECT day,value FROM values_by_date WHERE dataset='fundamental_features:ROE稅後'").fetchone(),('2026-10-29',5.))
                requests.clear()
                update_financials(store,folder,'2026-10-29','2026-10-29T21:05:00+08:00',getter,{})
                self.assertEqual(requests,[])
            store.close()

    def test_companies_without_any_deadline_keep_their_reports(self):
        """期限表整欄空白的已下市公司不可整檔消失；只要有一季期限就維持原樣。"""
        from v5_engine.market_store import fill_blank_deadlines
        day, later = pd.Timestamp('2016-05-15'), pd.Timestamp('2016-08-14')
        table = pd.DataFrame({'1101': [day, later], '1102': [day, later], '1103': [pd.NaT, later], '6554': [pd.NaT, pd.NaT]},
                             index=['2016-Q1', '2016-Q2'])
        filled = fill_blank_deadlines(table)
        self.assertEqual(list(filled['6554']), [day, later])
        self.assertTrue(pd.isna(filled.at['2016-Q1', '1103']))
        self.assertEqual(list(filled.columns), list(table.columns))

    def test_historical_stock_name_labels_normalize_before_matching_actions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'local_db'
            path.mkdir()
            frame = pd.DataFrame({'date': pd.to_datetime(['2015-11-09']), '1527 鑽全': ['退還股款']})
            output = io.BytesIO()
            frame.to_feather(output)
            raw = output.getvalue()
            with sqlite3.connect(path / 'history_reference.sqlite3') as db:
                db.execute('CREATE TABLE frames(name TEXT PRIMARY KEY,sha TEXT,body BLOB)')
                db.execute('INSERT INTO frames VALUES(?,?,?)', ('capital_reduction_tse:減資原因', hashlib.sha256(raw).hexdigest(), zlib.compress(raw)))
            db.close()
            store = MarketStore(folder)
            self.assertEqual(store.base('capital_reduction_tse:減資原因').loc['2015-11-09', '1527'], '退還股款')
            store.close()

    def test_roe_uses_single_quarter_and_average_total_equity(self):
        self.assertEqual(quarter_roe(150, 100, 1100, 900, 2), 5)
        self.assertEqual(quarter_roe(100, None, 1100, 900, 1), 10)
        self.assertIsNone(quarter_roe(100, None, 1100, 900, 2))
        self.assertIsNone(quarter_roe(100, 50, None, 900, 2))
        self.assertIsNone(quarter_roe(100, 50, 0, 0, 2))

    def test_roe_sign_can_change_when_cumulative_profit_is_positive(self):
        self.assertLess(quarter_roe(90, 100, 1000, 1000, 2), 0)

    def test_financial_calendars_preserve_insurance_bank_ky_and_holidays(self):
        ordinary = {'公司名稱': '一般股份有限公司'}
        insurance = {'公司名稱': '測試人壽保險股份有限公司', '產業類別': '金融保險業'}
        bank = {'公司名稱': '測試銀行', '產業類別': '金融保險業'}
        ky = {'公司簡稱': '測試-KY'}
        self.assertEqual(financial_effective_date(ordinary, 2026, 2, set()), dt.date(2026, 8, 14))
        self.assertEqual(financial_effective_date(bank, 2026, 2, set()), dt.date(2026, 8, 31))
        self.assertEqual(financial_effective_date(ky, 2026, 2, set()), dt.date(2026, 8, 31))
        self.assertEqual(financial_effective_date(insurance, 2026, 3, set()), dt.date(2026, 11, 2))
        self.assertEqual(financial_effective_date(ordinary, 2026, 3, set()), dt.date(2026, 11, 16))
        self.assertEqual(latest_quarter(dt.date(2026, 10, 29)), (2026, 2))

    def test_dates_accept_roc_formats_but_not_invalid_days(self):
        for value in ['115/10/29', '1151029', '115年10月29日', '2026-10-29']:
            self.assertEqual(date_string(value), '2026-10-29')
        with self.assertRaises(ValueError):
            date_string('115/02/30')

    def test_overlay_handles_new_text_columns_without_changing_history(self):
        frame = pd.DataFrame({'2330': ['息']}, index=pd.to_datetime(['2026-10-22']))
        result = overlay(frame, [('2026-10-29', '2466', '權')])
        self.assertEqual(result.loc['2026-10-22', '2330'], '息')
        self.assertEqual(result.loc['2026-10-29', '2466'], '權')
        self.assertEqual(frame.shape, (1, 1))

    def test_adjustment_applies_ex_date_on_closed_day_at_next_actual_session(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(folder)
            raw = pd.DataFrame({'2330': [100.]}, index=pd.to_datetime(['2026-10-22']))
            store._frames['price:收盤價'] = raw
            store._frames['etl:adj_close'] = raw * 2
            store.db.execute('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)', ('2026-10-27', '2330', 90, 90, 90, 90, 1000, 'test'))
            store.db.execute('INSERT INTO references_by_date VALUES(?,?,?,?,?)', ('2026-10-23', '2330', 100, 90, 'test'))
            result = store.adjusted()
            self.assertAlmostEqual(result.loc['2026-10-27', '2330'], 200)
            self.assertEqual(result.loc['2026-10-22', '2330'], 200)
            store.close()

    def test_otc_reduction_uses_last_close_before_halt(self):
        fields = ['代號', '名稱', '停止買賣日期', '減資換股率', '每股退還股款(元)', '減資原因', '恢復買賣日期', '恢復買賣參考價']
        row = ['4207', '環泰', '1151029', '0.95', '0.5', '現金減資', '1151109', '19.74']
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(folder)
            store.db.execute('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)', ('2026-10-28', '4207', 19, 19, 19, 19.25, 1000, 'TPEx'))
            save_references(store, {'stat': 'ok', 'tables': [{'fields': fields, 'data': [row]}]}, 'reduction:TPEx', 'test', '2026-11-06', '2026-11-09')
            self.assertEqual(store.db.execute('SELECT before,reference FROM references_by_date').fetchall(), [(19.25, 19.74)])
            store.close()

    def test_upcoming_reduction_is_saved_early_and_rescheduled_cleanly(self):
        fields = ['恢復買賣日期', '股票代號', '名稱', '停止買賣前收盤價格', '恢復買賣參考價', '減資原因']
        def document(day, reference='43.71'):
            return {'stat': 'OK', 'fields': fields, 'data': [['115/12/14', '2431', '聯昌', '7.91', '10.87', '彌補虧損'],
                                                           [day, '6108', '競國', '33.60', reference, '退還股款']]}
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(folder)
            rows = lambda: store.db.execute('SELECT day,code,before,reference FROM references_by_date ORDER BY day').fetchall()
            for day in ('115/12/18', '115/12/21'):
                forget_reductions(store, 'reduction:TWSE', '2026-12-14')
                save_references(store, document(day), 'reduction:TWSE', 'test', '2026-12-09', '2026-12-28', '2026-12-14')
            self.assertEqual(rows(), [('2026-12-14', '2431', 7.91, 10.87), ('2026-12-21', '6108', 33.6, 43.71)])
            self.assertEqual(store.db.execute("SELECT DISTINCT day FROM values_by_date WHERE code='6108'").fetchall(), [('2026-12-21',)])
            forget_reductions(store, 'reduction:TWSE', '2026-12-14')
            save_references(store, document('115/12/21', '--'), 'reduction:TWSE', 'test', '2026-12-09', '2026-12-28', '2026-12-14')
            self.assertEqual(rows(), [('2026-12-14', '2431', 7.91, 10.87)])
            store.close()

    def test_twse_par_value_change_is_an_adjustment_reference(self):
        fields = ['恢復買賣日期', '股票代號', '名稱', '停止買賣前收盤價格', '恢復買賣參考價']
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(folder)
            save_references(store, {'stat': 'OK', 'fields': fields, 'data': [['115/11/09', '1234', 'test', '500', '50']]},
                            'parvalue:TWSE', 'test', '2026-11-06', '2026-11-09')
            self.assertEqual(store.db.execute('SELECT before,reference FROM references_by_date').fetchall(), [(500, 50)])
            # 面額變更預告改期時清掉舊日期，但不可動到減資預告；反之亦然。
            reduction = {'stat': 'OK', 'fields': [*fields, '減資原因'], 'data': [['115/11/16', '2431', 'test', '7.91', '10.87', '彌補虧損']]}
            save_references(store, reduction, 'reduction:TWSE', 'test', '2026-11-06', '2026-11-30', '2026-11-06')
            codes = lambda: [c for (c,) in store.db.execute('SELECT code FROM references_by_date ORDER BY code')]
            forget_reductions(store, 'parvalue:TWSE', '2026-11-06')
            self.assertEqual(codes(), ['2431'])
            forget_reductions(store, 'reduction:TWSE', '2026-11-06')
            self.assertEqual(codes(), [])
            store.close()

    def test_effective_reduction_missing_from_the_official_table_is_kept(self):
        from sync_market import restore_reductions, saved_reductions
        fields = ['恢復買賣日期', '股票代號', '名稱', '停止買賣前收盤價格', '恢復買賣參考價', '減資原因']
        document = lambda *rows: {'stat': 'OK', 'fields': fields, 'data': [[day, code, 'x', '7.91', '10.87', '彌補虧損'] for day, code in rows]}
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(folder)
            def refresh(rows, through):
                kept = saved_reductions(store, 'reduction:TWSE', '2026-10-23', through)
                forget_reductions(store, 'reduction:TWSE', '2026-10-23')
                save_references(store, document(*rows), 'reduction:TWSE', 'test', '2026-10-23', '2027-01-20', through)
                restore_reductions(store, 'reduction:TWSE', '2026-10-23', kept)
                return store.db.execute('SELECT day,code FROM references_by_date ORDER BY code').fetchall()
            first = refresh([('115/12/14', '2431'), ('115/12/28', '6108')], '2026-12-24')
            self.assertEqual(first, [('2026-12-14', '2431'), ('2026-12-28', '6108')])
            # 12/28 臨時休市、順延到 12/29：只留新日期；2431 整檔漏回：已生效的保留。
            self.assertEqual(refresh([('115/12/29', '6108')], '2026-12-28'), [('2026-12-14', '2431'), ('2026-12-29', '6108')])
            self.assertEqual(refresh([], '2026-12-29'), [('2026-12-14', '2431'), ('2026-12-29', '6108')])
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM values_by_date WHERE code='2431'").fetchone()[0], 3)
            store.close()

    def test_unexplained_jump_is_caught_until_a_reference_explains_it(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(folder)
            rows = [(f'2026-10-{d}', code, 1, 1, 1, close, 1, 'test')
                    for d, closes in ((27, (100, 50, 10)), (28, (100, 50, 10)), (29, (10, 54, 20)))
                    for code, close in zip(('1101', '2330', '6999'), closes)]
            store.db.executemany('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)', rows)
            listed = pd.DataFrame(columns=['1101', '2330'])           # 6999 是新上市（前 5 日無漲跌幅）
            with patch.object(MarketStore, 'base', return_value=listed):
                self.assertEqual(unexplained_jumps(store, ['2026-10-29']), [('1101', '2026-10-28', 100, '2026-10-29', 10)])
                path = Path(folder) / 'manual.json'
                path.write_text(json.dumps([{'day': '2026-10-29', 'code': '1101', 'before': 100, 'reference': 10}]), encoding='utf-8')
                apply_manual_actions(store, path, '2026-10-22', '2026-10-29')
                self.assertEqual(unexplained_jumps(store, ['2026-10-29']), [])
            store.close()

    def test_jump_over_untraded_sessions_allows_compounded_limits(self):
        # 3593 力銘：11/16、11/17 無整股收盤，11/13 9.68 → 11/18 8.60（三個交易日累計 −11%）不是公司行動。
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(folder)
            days = ['2026-11-13', '2026-11-16', '2026-11-17', '2026-11-18']
            rows = [(d, '2330', 1, 1, 1, 100, 1, 'test') for d in days]
            rows += [('2026-11-13', '3593', 1, 1, 1, 9.68, 1, 'test'), ('2026-11-18', '3593', 1, 1, 1, 8.6, 1, 'test'),
                     ('2026-11-13', '1101', 1, 1, 1, 100, 1, 'test'), ('2026-11-18', '1101', 1, 1, 1, 50, 1, 'test')]
            store.db.executemany('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)', rows)
            listed = pd.DataFrame(columns=['2330', '3593', '1101'])
            with patch.object(MarketStore, 'base', return_value=listed):
                # 3 個交易日最多約 −28%：−11% 放行；−50% 仍須公司行動資料。
                self.assertEqual(unexplained_jumps(store, ['2026-11-18']), [('1101', '2026-11-13', 100, '2026-11-18', 50)])
            store.close()

    def test_official_quotes_reject_wrong_date_partial_data_and_malformed_ohlc(self):
        row = ['2330', 'test', '100', '105', '95', '102', '10000']
        fields = ['證券代號', '證券名稱', '開盤價', '最高價', '最低價', '收盤價', '成交金額']
        payload = {'stat': 'OK', 'date': '20261029', 'tables': [{'fields': fields, 'data': [row]}]}
        with self.assertRaises(ValueError):
            quote_rows(payload, 'TWSE', '2026-10-28')
        with self.assertRaises(ValueError):
            quote_rows(payload, 'TWSE', '2026-10-29')
        row[3] = '90'
        with self.assertRaisesRegex(ValueError, '開高低收'):
            quote_rows(payload, 'TWSE', '2026-10-29')

    def test_database_transaction_rolls_back_a_partial_source_batch(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(folder)
            with self.assertRaises(RuntimeError):
                with store.db:
                    store.db.execute('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)', ('2026-10-29', '2330', 10, 10, 10, 10, 1000, 'test'))
                    raise RuntimeError('second exchange missing')
            self.assertEqual(store.db.execute('SELECT COUNT(*) FROM bars').fetchone()[0], 0)
            store.close()


class CompanyListingTests(unittest.TestCase):
    def test_new_listings_are_added_without_touching_snapshot_companies(self):
        from sync_market import update_companies, COMPANY_SOURCES
        twse = json.dumps([{'公司代號': '2330', '公司簡稱': '改名', '公司名稱': 'x', '產業別': '24'},
                           {'公司代號': '7777', '公司簡稱': '新創股-創', '公司名稱': '新創股份有限公司', '產業別': '24'}],
                          ensure_ascii=False).encode()
        tpex = json.dumps([{'SecuritiesCompanyCode': '8888', 'CompanyAbbreviation': '新櫃', 'CompanyName': '新櫃公司',
                            'SecuritiesIndustryCode': '17'}, {'SecuritiesCompanyCode': '00999', 'CompanyAbbreviation': 'ETF'}],
                          ensure_ascii=False).encode()
        bodies = {COMPANY_SOURCES['TWSE']: twse, COMPANY_SOURCES['TPEx']: tpex}
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(folder)
            store._frames['company_basic_info'] = pd.DataFrame([{'stock_id': '2330', '公司簡稱': '台積電', '產業類別': '半導體業'}])
            receipt = {}
            update_companies(store, lambda url, params, post: bodies[url], receipt)
            self.assertEqual(receipt['companies'], {'status': 'PASS', 'new_listings': 2})
            info = pd.DataFrame(store.get('company_basic_info')).set_index('stock_id')
            self.assertEqual(info.at['2330', '公司簡稱'], '台積電')
            self.assertEqual(info.at['7777', '公司簡稱'], '新創股-創')
            self.assertEqual(info.at['8888', '產業類別'], '金融保險業')
            self.assertNotIn('00999', info.index)
            store.close()

    def test_source_failure_does_not_stop_market_update(self):
        from sync_market import update_companies
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(folder)
            store._frames['company_basic_info'] = pd.DataFrame([{'stock_id': '2330', '公司簡稱': '台積電'}])
            receipt = {}
            def broken(url, params, post):
                raise ValueError('timeout')
            update_companies(store, broken, receipt)
            self.assertEqual(receipt['companies']['status'], 'SKIPPED')
            self.assertEqual(len(pd.DataFrame(store.get('company_basic_info'))), 1)
            store.close()


class DelayedScheduleTests(unittest.TestCase):
    def test_partial_same_day_quotes_fall_back_to_previous_session(self):
        import sync_market

        class Store:
            baseline_day = '2026-11-20'
            def __init__(self, root):
                self.db = sqlite3.connect(':memory:')
                self.db.execute('CREATE TABLE bars(day,code,o,h,l,c,v,src)')
                self.db.executemany('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)',
                    [('2026-11-23', str(1000 + i), 10, 10, 10, 10, 1, 't') for i in range(1000)])
            def save_document(self, *args):
                pass
            def close(self):
                pass

        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return dt.datetime(2026, 11, 24, 13, 46, tzinfo=tz)

        row = lambda i: [str(1000 + i), 'x', '10', '11', '9', '10', '1000']
        twse = {'stat': 'OK', 'date': '20261124', 'tables': [{'fields': ['證券代號', '證券名稱', '開盤價', '最高價',
                '最低價', '收盤價', '成交金額'], 'data': [row(i) for i in range(800)]}]}
        tpex = {'stat': 'OK', 'tables': [{'date': '20261124', 'fields': ['代號'], 'data': [], 'totalCount': 0}]}

        def getter(url, params, post=False):
            if 'MI_INDEX' in url:
                return json.dumps(twse).encode()
            if 'dailyQuotes' in url:
                return json.dumps(tpex).encode()
            raise RuntimeError('quotes accepted')

        with patch.object(sync_market, 'MarketStore', Store), patch.object(sync_market.dt, 'datetime', Clock), \
                patch.object(sync_market, 'is_trading', lambda d, h=None: d.weekday() < 5), \
                patch.object(sync_market, 'prev_trading_day_str', lambda d, h=None: '2026-11-23'):
            with self.assertRaisesRegex(RuntimeError, 'quotes accepted'):
                sync_market.refresh(getter=getter)
            # An explicit signal day still refuses a single-market batch.
            with self.assertRaisesRegex(ValueError, '僅有單一市場行情'):
                sync_market.refresh(through='2026-11-24', getter=getter)


    def test_fallback_never_rewinds_after_today_is_stored(self):
        import sync_market

        class Store:
            baseline_day = '2026-11-20'
            def __init__(self, root):
                self.db = sqlite3.connect(':memory:')
                self.db.execute('CREATE TABLE bars(day,code,o,h,l,c,v,src)')
                self.db.executemany('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)',
                    [('2026-11-24', str(1000 + i), 10, 10, 10, 10, 1, 't') for i in range(1000)])
            def save_document(self, *args):
                pass
            def close(self):
                pass

        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return dt.datetime(2026, 11, 24, 13, 46, tzinfo=tz)

        row = lambda i: [str(1000 + i), 'x', '10', '11', '9', '10', '1000']
        twse = {'stat': 'OK', 'date': '20261124', 'tables': [{'fields': ['證券代號', '證券名稱', '開盤價', '最高價',
                '最低價', '收盤價', '成交金額'], 'data': [row(i) for i in range(800)]}]}
        tpex = {'stat': 'OK', 'tables': [{'date': '20261124', 'fields': ['代號'], 'data': [], 'totalCount': 0}]}

        def getter(url, params, post=False):
            if 'MI_INDEX' in url:
                return json.dumps(twse).encode()
            if 'dailyQuotes' in url:
                return json.dumps(tpex).encode()
            raise RuntimeError('quotes accepted')

        with patch.object(sync_market, 'MarketStore', Store), patch.object(sync_market.dt, 'datetime', Clock), \
                patch.object(sync_market, 'is_trading', lambda d, h=None: d.weekday() < 5), \
                patch.object(sync_market, 'prev_trading_day_str', lambda d, h=None: '2026-11-23'):
            # 今日完整行情已入庫後，再跑一次遇到半套回覆時不可把紀錄倒退到前一日。
            with self.assertRaisesRegex(ValueError, '僅有單一市場行情'):
                sync_market.refresh(getter=getter)


def announcement_page(count, *, year=2026):
    rows = ''.join(f'<tr><td>{1101 + i}</td><td>{year - 1911}/01/02</td><td>{year - 1911}/01/20</td><td></td><td></td><td></td></tr>'
                   for i in range(count))
    return ('<title>公司股利分派公告資料彙總表</title><table><tr><th>公司代號</th><th>公告日期</th><th>除息交易日</th><th>除權交易日</th>'
            '<th>現金股利發放日</th><th>權利分派基準日</th></tr>' + rows + '</table>').encode()


NO_ANNOUNCEMENTS = '<title>公司股利分派公告資料彙總表</title><center>查無符合條件之資料</center>'.encode()


class CorporateReferenceTests(unittest.TestCase):
    def saved(self, identity, fields, row, *, through='2026-12-31', bars=()):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(folder)
            store.db.executemany('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)', bars)
            try:
                save_references(store, {'stat': 'ok', 'tables': [{'fields': fields, 'data': [row]}]}, identity, 'test', '2026-10-23', through)
                return (store.db.execute('SELECT day,code,before,reference FROM references_by_date').fetchall(),
                        dict(store.db.execute('SELECT dataset,value FROM values_by_date').fetchall()))
            finally:
                store.close()

    PAR_FIELDS = ['恢復買賣日期', '證券代號', '證券名稱', '最後交易日之收盤價格', '恢復買賣開始參考價', '漲停價格', '跌停價格', '開始交易基準價', '詳細資料']

    def test_otc_par_value_change_uses_the_official_table(self):
        # 櫃買 pvChgRslt 真實資料：6870 自 2026-12-28 起 1 拆 4。
        rows, values = self.saved('parvalue:TPEx', self.PAR_FIELDS,
            ['1151228', '6870', '騰雲            ', '531.00', '132.75', '146.00', '119.50', '133.00', '<table></table>'])
        self.assertEqual(rows, [('2026-12-28', '6870', 531.0, 132.75)])
        self.assertEqual(values['capital_reduction_otc:減資原因'], '面額變更')

    def test_otc_split_no_longer_looks_like_an_unexplained_jump(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(folder)
            days = ['2026-12-16', '2026-12-17', '2026-12-18', '2026-12-28']
            store.db.executemany('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)', [(d, '2330', 10, 10, 10, 10, 1, 't') for d in days]
                + [(d, '6870', p, p, p, p, 1, 't') for d, p in (('2026-12-16', 531), ('2026-12-28', 133))])
            with patch.object(store, 'base', return_value=pd.DataFrame(columns=['2330', '6870'])):
                self.assertEqual([x[0] for x in unexplained_jumps(store, ['2026-12-28'])], ['6870'])
                save_references(store, {'stat': 'ok', 'tables': [{'fields': self.PAR_FIELDS, 'data': [
                    ['1151228', '6870', '騰雲', '531.00', '132.75', '146.00', '119.50', '133.00', '']]}]}, 'parvalue:TPEx', 'test', '2026-10-23', '2026-12-28')
                self.assertEqual(unexplained_jumps(store, ['2026-12-28']), [])
            store.close()

    def test_refresh_requests_par_value_changes_for_both_markets(self):
        saved, _ = AnnouncementYearRolloverTests().refresh('2026-12-28', {'115': announcement_page(200)})
        self.assertLessEqual({'parvalue:TWSE', 'parvalue:TPEx'}, set(saved))

    TWSE_EX = ['資料日期', '股票代號', '股票名稱', '除權息前收盤價', '除權息參考價', '權值+息值', '權/息', '減除股利參考價']
    OTC_EX = ['除權息日期', '代號', '名稱', '除權息前收盤價', '除權息參考價', '權/息', '減除股利參考價', '現金股利', '每仟股無償配股', '現金增資股數']

    def test_rights_issue_is_not_treated_as_a_free_distribution(self):
        # 官方真實資料：上市 3706、上櫃 5475 的純現金增資除權。
        rows, values = self.saved('ex:TWSE', self.TWSE_EX, ['115年11月27日', '3706', '神達', '60.10', '59.48', '0.62', '權', '60.10'])
        self.assertEqual(rows, [('2026-11-27', '3706', 60.1, 60.1)])
        self.assertEqual(float(values['dividend_tse:除權息參考價']), 60.1)
        rows, _ = self.saved('ex:TPEx', self.OTC_EX, ['115/11/16', '5475', '德宏', '211.00', '204.88', '除權', '211.00', '0.00000000', '0.00000000', '12000000'])
        self.assertEqual(rows, [('2026-11-16', '5475', 211.0, 211.0)])

    def test_real_dividends_keep_the_same_reference(self):
        rows, _ = self.saved('ex:TWSE', self.TWSE_EX, ['115年10月23日', '2028', '威致', '16.55', '16.35', '0.2', '息', '16.35'])
        self.assertEqual(rows, [])    # 起算日當天不重寫
        rows, _ = self.saved('ex:TWSE', self.TWSE_EX, ['115年10月26日', '2028', '威致', '16.55', '16.35', '0.2', '息', '16.35'])
        self.assertEqual(rows, [('2026-10-26', '2028', 16.55, 16.35)])

    def test_missing_dividend_only_reference_stops_the_update(self):
        with self.assertRaisesRegex(ValueError, '減除股利參考價'):
            self.saved('ex:TWSE', self.TWSE_EX[:-1], ['115年11月27日', '3706', '神達', '60.10', '59.48', '0.62', '權'])
        with self.assertRaisesRegex(ValueError, '有效參考價'):
            self.saved('ex:TWSE', self.TWSE_EX, ['115年11月27日', '3706', '神達', '60.10', '59.48', '0.62', '權', '--'])

    def test_report_corrections_written_on_closed_days_take_effect_next_session(self):
        from v5_engine.market import on_sessions
        sessions = pd.DatetimeIndex(['2026-11-12', '2026-11-13', '2026-11-16', '2026-11-17'])
        frame = pd.DataFrame({'2884': [4.02, 3.53]}, index=pd.DatetimeIndex(['2026-11-12', '2026-11-14']))   # 11-14 是週六
        self.assertEqual(on_sessions(frame, sessions)['2884'].tolist(), [4.02, 4.02, 3.53, 3.53])
        self.assertEqual(on_sessions(frame, sessions).shift(1)['2884'].tolist()[1:], [4.02, 4.02, 3.53])


class AnnouncementYearRolloverTests(unittest.TestCase):
    def test_new_year_may_be_empty_only_with_an_explicit_official_answer(self):
        self.assertEqual(announcement_rows(NO_ANNOUNCEMENTS, '2027-01-04', minimum=0), [])
        self.assertEqual(len(announcement_rows(announcement_page(3, year=2027), '2027-01-04', minimum=0)), 3)
        blocked = '<html>查無符合條件之資料</html>'.encode()
        for body in (blocked, b'<html>THE PAGE CANNOT BE ACCESSED</html>', b'<table><tr><th>x</th></tr><tr><td>1</td></tr></table>'):
            with self.assertRaises((ValueError, ImportError)):
                announcement_rows(body, '2027-01-04', minimum=0)

    def test_regular_year_still_requires_enough_rows(self):
        self.assertEqual(len(announcement_rows(announcement_page(200), '2026-12-31')), 200)
        with self.assertRaisesRegex(ValueError, '筆數不足'):
            announcement_rows(announcement_page(199), '2026-12-31')
        with self.assertRaises((ValueError, ImportError)):
            announcement_rows(NO_ANNOUNCEMENTS, '2026-12-31')

    def refresh(self, day, pages):
        import sync_market
        saved, stored = {}, []

        class Store:
            baseline_day = '2026-10-20'
            def __init__(self, root):
                self.db = sqlite3.connect(':memory:', check_same_thread=False)
                self.db.execute('CREATE TABLE bars(day,code,o,h,l,c,v,src)')
                self.db.execute('CREATE TABLE receipts(day,body)')
                self.db.execute('CREATE TABLE documents(identity,body)')
                self.db.execute('CREATE TABLE announcements(identity PRIMARY KEY,body,source)')
                self.db.executemany('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)',
                    [(day, str(1000 + i), 10, 10, 10, 10, 1, 't') for i in range(1000)])
            def save_document(self, identity, checked_at, source, body):
                saved[identity] = body
            def close(self):
                pass

        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return dt.datetime.fromisoformat(day + 'T21:00:00').replace(tzinfo=tz)

        def getter(url, params, post=False):
            if 't108sb27' in url:
                return pages[params['year']]
            return '{"stat": "OK", "tables": []}'.encode()

        class Done(Exception):
            pass

        def stop(store, *_):
            stored.extend(json.loads(r[0]) for r in store.db.execute('SELECT body FROM announcements'))
            raise Done

        with patch.object(sync_market, 'MarketStore', Store), patch.object(sync_market.dt, 'datetime', Clock), \
                patch.object(sync_market, 'is_trading', lambda d, h=None: d.weekday() < 5), \
                patch.object(sync_market, 'quote_rows', lambda document, market, date: [(date, '2330', 10, 10, 10, 10, 1)]), \
                patch.object(sync_market, 'save_references', lambda *_: None), \
                patch.object(sync_market, 'forget_reductions', lambda *_: None), patch.object(sync_market, 'saved_reductions', lambda *_: {}), \
                patch.object(sync_market, 'apply_manual_actions', stop):
            try:
                sync_market.refresh(through=day, getter=getter)
            except Done:
                return saved, stored
        self.fail('should have reached the end of the announcement step')

    def test_january_queries_both_years_and_does_not_stop(self):
        # 2027-01-04 收盤後當年度尚無公告，舊寫法會讓整個更新中止。
        saved, stored = self.refresh('2027-01-04', {'115': announcement_page(200), '116': NO_ANNOUNCEMENTS})
        self.assertLessEqual({'ann:sii', 'ann:sii:115', 'ann:otc', 'ann:otc:115'}, set(saved))
        self.assertEqual(saved['ann:sii'], NO_ANNOUNCEMENTS)
        saved, stored = self.refresh('2027-02-01', {'115': announcement_page(200), '116': announcement_page(3, year=2027)})
        self.assertEqual({r['除息交易日'] for r in stored}, {'2027-01-20'})
        self.assertEqual(len(stored), 3)

    def test_january_still_stops_when_a_source_is_incomplete(self):
        with self.assertRaisesRegex(ValueError, '筆數不足'):
            self.refresh('2027-01-04', {'115': announcement_page(150), '116': NO_ANNOUNCEMENTS})
        with self.assertRaises((ValueError, ImportError)):
            self.refresh('2027-01-04', {'115': announcement_page(200), '116': b'<html>blocked</html>'})

    def test_second_half_only_needs_the_current_year(self):
        saved, _ = self.refresh('2026-12-30', {'115': announcement_page(200)})
        self.assertEqual({k for k in saved if k.startswith('ann:')}, {'ann:sii', 'ann:otc'})


if __name__ == '__main__':
    unittest.main()
