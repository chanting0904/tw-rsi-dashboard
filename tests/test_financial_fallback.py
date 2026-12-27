"""季財報第二來源（證交所／櫃買開放資料）：舊站讀不到時才用，資料不齊、過期、季別不符就停止。"""
import csv
import datetime as dt
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import pandas as pd
import requests

from sync_market import update_financials
from v5_engine import financial_fallback as F
from v5_engine.market_store import MarketStore
from v5_engine.official_sources import financial_tables, financial_value

CODES = {'sii': [str(c) for c in range(2301, 2341)], 'otc': [str(c) for c in range(5301, 5341)]}
FIELDS = {'income': ['本期淨利（淨損）'], 'balance': ['權益總計', '股本']}
# 每個產業別各一個檔案：上市六類都有公司，上櫃只有一般業與證券業
CLASS = {**{c: 'ci' for c in CODES['sii'] + CODES['otc']}, '2336': 'basi', '2337': 'bd', '2338': 'fh', '2339': 'ins', '2340': 'mim', '5340': 'bd'}
NO_HOLIDAYS = frozenset()


def html(kind, values):
    head = ''.join(f'<th>{x}</th>' for x in ['公司代號'] + FIELDS[kind])
    rows = ''.join('<tr>' + ''.join(f'<td>{x}</td>' for x in [code, *v]) + '</tr>' for code, v in values.items())
    return f'<table><tr>{head}</tr>{rows}</table>'.encode()


class Site:
    """假官網。mops：舊站的回應（None＝連不上）；其餘為開放資料的狀態。"""

    def __init__(self, mops=None, period=(2026, 3), made='2026-11-20', profit=150, drop=(), broken=(), json_down=False,
                 late=(), old_json=None, rename=None, first=None, ahead=(), class_day=None):
        self.mops, self.period, self.made, self.profit = mops, period, made, profit
        self.drop, self.broken, self.json_down, self.calls = set(drop), set(broken), json_down, []
        self.first, self.ahead, self.class_day = first, set(ahead), class_day or {}      # first：第一個網址改由另一個假站回答
        self.late, self.old_json, self.rename = set(late), old_json, rename      # late：還停在上一季的類別

    def __call__(self, url, params=None, *, post=False):
        self.calls.append(url)
        kind = 'income' if 't163sb04' in url or 'ap06' in url else 'balance'
        if 'mopsov' in url:
            if self.mops is None:
                raise requests.ConnectionError('停站')
            return self.mops(kind, params)
        if self.first and not url.endswith('.csv'):
            return self.first(url, params, post=post)
        if self.json_down and not url.endswith('.csv'):
            raise requests.ReadTimeout('逾時')
        category = url.removesuffix('.csv').rsplit('_', 1)[1]
        if category in self.broken:
            raise requests.HTTPError('404')
        otc = '_O_' in url
        code, year, season, made = ('SecuritiesCompanyCode', 'Year', 'Season', 'Date') if otc else ('公司代號', '年度', '季別', '出表日期')
        day = (self.old_json if self.old_json and not url.endswith('.csv') else self.made).replace('-', '')
        day = self.class_day.get(category, day).replace('-', '')
        period = (2026, 2) if category in self.late else (2026, 4) if category in self.ahead else self.period
        base = {made: str(int(day[:4]) - 1911) + day[4:], year: str(period[0] - 1911), season: str(period[1])}
        fields = ['改名'] * len(FIELDS[kind]) if category == self.rename else FIELDS[kind]
        rows = [dict(base, **{code: c}, **dict(zip(fields, (f'{self.profit}.00',) if kind == 'income' else ('1000.00', '100.00'))))
                for c in CODES['otc' if otc else 'sii'] if c not in self.drop and CLASS[c] == category]
        rows = rows or [dict(base, **{code: '', year: '', season: ''}, **{f: '' for f in fields})]
        if url.endswith('.csv'):
            out = io.StringIO()
            writer = csv.DictWriter(out, list(rows[0]), quoting=csv.QUOTE_ALL)
            writer.writeheader()
            writer.writerows(rows)
            return out.getvalue().encode('utf-8-sig')
        return json.dumps(rows, ensure_ascii=False).encode()


class FallbackTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = MarketStore(self.folder.name)
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(self.store.close)
        codes = CODES['sii'] + CODES['otc']
        self.store._frames['price:收盤價'] = pd.DataFrame({c: [1.] for c in codes}, index=pd.to_datetime(['2026-10-22']))
        self.store._frames['company_basic_info'] = pd.DataFrame([{'stock_id': c, '公司名稱': '測試公司'} for c in codes])
        for market, listed in CODES.items():
            self.save(market, 2, listed, 100, '2026-10-28')

    def save(self, market, quarter, codes, profit, day, source='舊站'):
        for kind in FIELDS:
            values = {c: (profit,) if kind == 'income' else (1000, 100) for c in codes}
            self.store.save_document(f'financial:{market}:2026Q{quarter}:{kind}', f'{day}T10:00:00+08:00', source, html(kind, values))

    def reset(self):
        self.store.db.execute('DELETE FROM values_by_date')
        self.store.db.execute("DELETE FROM documents WHERE identity LIKE '%2026Q3%'")

    def run_update(self, site, day='2026-11-20'):
        receipt, base = {}, pd.DataFrame({c: [4.] for c in CODES['sii'] + CODES['otc']}, index=pd.to_datetime(['2026-08-14']))
        with patch.object(self.store, 'financial', return_value=base), redirect_stdout(io.StringIO()) as out:
            update_financials(self.store, self.folder.name, day, day + 'T21:00:00+08:00', site, receipt)
        return receipt['financial_fallback'], out.getvalue()

    def roe(self):
        return dict(self.store.db.execute("SELECT code,value FROM values_by_date WHERE dataset='fundamental_features:ROE稅後'"))

    def old_site(self, profit):
        return lambda kind, params: html(kind, {c: (profit,) if kind == 'income' else (1000, 100) for c in CODES[params['TYPEK']]})

    def test_healthy_old_site_never_touches_open_data(self):
        site = Site(self.old_site(150))
        notes, _ = self.run_update(site)
        self.assertEqual(notes, [])
        self.assertTrue(all('mopsov' in url for url in site.calls))
        self.assertEqual(set(self.roe().values()), {5.})

    def test_dead_old_site_gives_the_same_numbers(self):
        for options in ({}, {'json_down': True}, {'old_json': '2026-11-01'}):       # 第一個網址停更也要換第二個
            site = Site(**options)
            self.reset()
            notes, out = self.run_update(site)
            self.assertEqual(len(notes), 4)
            self.assertIn('::warning::', out)
            self.assertEqual(sum('mopsov' in url for url in site.calls), 1)          # 連不上一次就不再浪費時間
            self.assertEqual(self.roe(), {c: 5. for c in CODES['sii'] + CODES['otc']})

    def test_blocked_page_also_falls_back(self):
        for body in ('頁面無法執行'.encode(), b'', b'  ', b'<!doctype html>', b'<html><table></table></html>'):
            with self.subTest(body):
                self.reset()
                notes, _ = self.run_update(Site(lambda kind, params: body))
                self.assertEqual(len(notes), 4)
                self.assertEqual(set(self.roe().values()), {5.})

    def test_both_sources_bad_stops_and_writes_nothing(self):
        for bad in (dict(broken=['ci']), dict(broken=['fh']), dict(made='2026-11-10'), dict(made='2026-11-25'), dict(period=(2026, 2)),
                    dict(period=(2026, 4)), dict(drop=CODES['otc'][:5]), dict(drop=['2338']), dict(late=['fh']), dict(rename='fh'), dict(rename='ci')):
            with self.subTest(bad):
                self.reset()
                with self.assertRaises(ValueError):
                    self.run_update(Site(**bad))
                self.assertFalse(set(self.roe()) & set(CODES['otc']))

    def test_count_uses_only_companies_whose_deadline_has_passed(self):
        half = CODES['sii'][:20] + CODES['otc'][:20]
        site = Site(drop=half, made='2026-11-16')
        self.run_update(site, day='2026-11-16')                                        # 期限當天本來就還沒到齊
        self.reset()
        with self.assertRaisesRegex(ValueError, '期限已過的 40 家只有 20 家'):          # 隔天起，就算出表日還是 11/16 也不行
            self.run_update(site, day='2026-11-17')
        self.reset()
        late = CODES['sii'][:20]
        frame = self.store._frames['company_basic_info']
        frame.loc[frame.stock_id.isin(late), '公司簡稱'] = '某-KY'
        frame['公司簡稱'] = frame['公司簡稱'].fillna('某')
        for market in CODES:                                                           # 半年報：KY 公司 8/31 才到期
            for kind in FIELDS:
                values = {c: (50,) if kind == 'income' else (1000, 100) for c in CODES[market]}
                self.store.save_document(f'financial:{market}:2027Q1:{kind}', '2027-06-01T10:00:00+08:00', '舊站', html(kind, values))
        notes, _ = self.run_update(Site(period=(2027, 2), made='2027-08-20', drop=late), day='2027-08-20')
        self.assertEqual(len(notes), 4)

    def test_nearly_empty_table_is_not_hidden_by_the_saved_copy(self):
        for market in CODES:
            self.save(market, 3, CODES[market], 150, '2026-11-18')
        with self.assertRaisesRegex(ValueError, '不齊'):
            self.run_update(Site(drop=CODES['sii'][:30]))

    def test_not_published_before_the_general_deadline_keeps_last_quarter(self):
        notes, out = self.run_update(Site(period=(2026, 2), made='2026-11-04'), day='2026-11-04')
        self.assertEqual(self.roe(), {})
        self.assertTrue(notes and all('先沿用' in note for note in notes))
        self.assertIn('期限（2026-11-16）前先沿用', out)                              # 11/14 是週六
        self.save('sii', 3, CODES['sii'][:3], 150, '2026-11-03')
        self.run_update(Site(period=(2026, 2), made='2026-11-04'), day='2026-11-04')

    def test_next_quarter_already_showing_needs_a_complete_saved_copy(self):
        for market in CODES:
            self.save(market, 3, CODES[market], 150, '2026-11-17')
        with self.assertRaisesRegex(ValueError, '沒有 2026Q3 期限後的完整資料'):
            self.run_update(Site(period=(2026, 4), made='2027-01-05'), day='2027-01-05')
        for market in CODES:
            self.save(market, 3, CODES[market], 150, '2026-11-21')
        notes, _ = self.run_update(Site(period=(2026, 4), made='2027-01-05'), day='2027-01-05')
        self.assertTrue(all('已存的完整資料' in note for note in notes))
        self.assertEqual({r[0][:10] for r in self.store.db.execute("SELECT checked_at FROM documents WHERE identity LIKE '%Q3%'")}, {'2026-11-21'})
        self.assertEqual(set(self.roe().values()), {5.})

    def test_newer_report_wins_and_missing_companies_are_kept(self):
        self.save('sii', 3, CODES['sii'], 130, '2026-11-20')
        self.save('otc', 3, CODES['otc'], 130, '2026-11-21', source='opendata:2026-11-19:x')
        self.run_update(Site(made='2026-11-20', profit=150, drop=CODES['otc'][:1]), day='2026-11-22')
        self.assertEqual({self.roe()[c] for c in CODES['sii']}, {3.})                  # 出表日不晚於上次讀取，已存的優先
        self.assertEqual({self.roe()[c] for c in CODES['otc'][1:]}, {5.})              # 上次存的是 11/19 出表，11/20 的較新
        self.assertEqual(self.roe()[CODES['otc'][0]], 3.)                              # 開放資料沒有的公司保留

    def test_saved_table_reads_back_like_the_old_site(self):
        rows = {'2880': {'公司代號': '2880', '公司名稱': '甲' * 80, '本期稅後淨利（淨損）': '-1,234.00', '本期淨利（淨損）': None}}
        back = financial_tables(F.to_html(rows))
        self.assertEqual((back[0]['code'], back[0]['公司名稱'], financial_value(back[0], 'profit')), ('2880', '甲' * 80, -1234.))

    def test_each_company_keeps_its_own_date(self):
        # 金控檔還停在 11/20，已存的是 11/25 更正後的數字：一般業更新，金控不可倒退。
        self.save('sii', 3, CODES['sii'], 150, '2026-11-25')
        self.save('otc', 3, CODES['otc'], 150, '2026-11-25')
        self.run_update(Site(made='2026-11-26', profit=130, class_day={'fh': '2026-11-20'}), day='2026-11-26')
        first = self.roe()
        self.assertEqual((first['2338'], first['2301']), (5., 3.))
        self.run_update(Site(made='2026-11-27', profit=130, class_day={'fh': '2026-11-24'}), day='2026-11-27')
        self.assertEqual(self.roe()['2338'], 5.)
        self.run_update(Site(made='2026-11-28', profit=130, class_day={'fh': '2026-11-27'}), day='2026-11-28')
        self.assertEqual(self.roe()['2338'], 3.)

    def test_older_file_never_moves_the_saved_date_back(self):
        for market in CODES:
            self.save(market, 3, CODES[market], 150, '2026-11-25')
        self.run_update(Site(made='2026-11-22', profit=130), day='2026-11-26')
        self.assertEqual({r[0][:19] for r in self.store.db.execute("SELECT source FROM documents WHERE identity LIKE '%2026Q3%'")}, {'opendata:2026-11-25'})
        self.run_update(Site(made='2026-11-23', profit=130), day='2026-11-27')
        self.assertEqual(set(self.roe().values()), {5.})
        self.run_update(Site(made='2026-11-27', period=(2026, 4)), day='2026-11-28')      # 換季後仍可沿用
        self.assertEqual(set(self.roe().values()), {5.})

    def test_second_address_fills_what_the_first_lacks(self):
        half = CODES['sii'][:20] + CODES['otc'][:20]
        for first in (Site(drop=half, made='2026-11-19'), Site(period=(2026, 2), made='2026-11-19'), Site(profit=130, made='2026-11-19')):
            self.reset()
            self.run_update(Site(first=first))
            self.assertEqual(self.roe(), {c: 5. for c in CODES['sii'] + CODES['otc']})

    def test_insurers_early_deadline_does_not_stop_everything(self):
        frame = self.store._frames['company_basic_info']
        frame['公司名稱'] = ['某產物保險' if c == '2339' else '某' for c in frame.stock_id]
        notes, _ = self.run_update(Site(made='2026-11-05', late=['ins']), day='2026-11-05')
        self.assertEqual(len(notes), 4)
        with self.assertRaisesRegex(ValueError, 'ins 類沒有'):
            self.run_update(Site(made='2026-11-19', late=['ins']))

    def test_a_class_file_made_before_the_deadline_is_not_enough(self):
        self.run_update(Site(made='2026-11-17', class_day={'fh': '2026-11-16'}), day='2026-11-17')      # 晚一天出表正常
        self.reset()
        with self.assertRaisesRegex(ValueError, 'fh 開放資料是期限前'):
            self.run_update(Site(class_day={'fh': '2026-11-14'}))

    def test_financial_companies_are_counted_separately(self):
        frame = self.store._frames['company_basic_info']
        group = ['2301', '2302', '2303', '2304', '2336', '2337', '2338']
        frame['產業類別'] = ['金融保險業' if c in group else '其他' for c in frame.stock_id]
        self.run_update(Site(drop=group[:1]))                                           # 個別公司遲交
        self.reset()
        with self.assertRaisesRegex(ValueError, '期限已過的 7 家只有 5 家'):
            self.run_update(Site(drop=group[:2]))

    def test_unreadable_class_without_companies_is_ignored(self):
        class Otc(Site):
            def __call__(self, url, params=None, *, post=False):
                if '_O_' in url and any(f'_{c}' in url for c in ('ins', 'mim', 'fh', 'basi')):
                    raise requests.HTTPError('503')
                return super().__call__(url, params, post=post)
        self.run_update(Otc())
        self.assertEqual(len(self.roe()), 80)

    def test_blank_files_after_the_quarter_use_the_complete_saved_copy(self):
        empty = Site(made='2027-02-02', drop=CODES['sii'] + CODES['otc'])
        with self.assertRaises(ValueError):
            self.run_update(empty, day='2027-02-02')
        for market in CODES:
            self.save(market, 3, CODES[market], 150, '2026-12-01')
        self.run_update(empty, day='2027-02-02')
        self.assertEqual(set(self.roe().values()), {5.})
        self.run_update(Site(made='2027-02-02', drop=['2338']), day='2027-02-02')
        self.assertEqual(set(self.roe().values()), {5.})

    def test_prior_quarter_from_the_second_source_is_read_again_once(self):
        key = 'financial:sii:2026Q2:income'
        self.store.db.execute('UPDATE documents SET source=? WHERE identity=?', ('opendata:2026-08-20:x', key))
        self.run_update(Site())                                                          # 舊站還是壞的：照用
        self.assertEqual(self.store.db.execute('SELECT source FROM documents WHERE identity=?', (key,)).fetchone()[0], 'opendata:2026-08-20:x')
        asked = []

        def mops(kind, params):
            asked.append((params['TYPEK'], params['season'], kind))
            return self.old_site(150)(kind, params)
        for _ in range(2):
            self.run_update(Site(mops), day='2026-11-23')
        self.assertEqual(asked.count(('sii', '02', 'income')), 1)
        self.assertNotIn('opendata', self.store.db.execute('SELECT source FROM documents WHERE identity=?', (key,)).fetchone()[0])

    def test_kept_copy_from_the_old_site_is_read_again_once(self):
        for market in CODES:
            self.save(market, 3, CODES[market], 150, '2026-12-01')
        self.run_update(Site(period=(2026, 4), made='2027-01-05'), day='2027-01-05')
        found = self.store.db.execute("SELECT source,substr(checked_at,1,10) FROM documents WHERE identity='financial:sii:2026Q3:income'").fetchone()
        self.assertEqual(found, ('opendata:2026-12-01:已存', '2026-12-01'))

    def test_deadline_is_per_class(self):
        frozen = {'mim': '2027-08-12'}
        for day, made in (('2027-08-19', '2027-08-18'), ('2027-08-17', '2027-08-17')):
            with self.subTest(day), self.assertRaisesRegex(ValueError, 'mim 開放資料是期限前'):
                F.read('sii', 'income', 2027, 2, Site(period=(2027, 2), made=made, class_day=frozen), dt.date.fromisoformat(day), NO_HOLIDAYS)
        with self.assertRaisesRegex(ValueError, 'mim 類沒有'):
            F.read('sii', 'income', 2027, 2, Site(period=(2027, 2), made='2027-08-18', late=['mim']), dt.date(2027, 8, 19), NO_HOLIDAYS)
        F.read('sii', 'income', 2027, 2, Site(period=(2027, 2), made='2027-08-18', class_day={'fh': '2027-08-13'}), dt.date(2027, 8, 19), NO_HOLIDAYS)
        for frozen_day in ('2027-08-29', '2027-08-31'):                                          # 一般業檔案停在 KY 公司的期限前
            with self.subTest(frozen_day), self.assertRaisesRegex(ValueError, 'ci 開放資料是期限前'):
                F.read('sii', 'income', 2027, 2, Site(period=(2027, 2), made='2027-09-03', class_day={'ci': frozen_day}), dt.date(2027, 9, 3), NO_HOLIDAYS)
        with self.assertRaisesRegex(ValueError, 'fh 類沒有'):                                    # 期限當天，檔案太舊又還是上一季
            F.read('sii', 'income', 2026, 3, Site(made='2026-11-16', late=['fh'], class_day={'fh': '2026-11-09'}), dt.date(2026, 11, 16), NO_HOLIDAYS)
        F.read('sii', 'income', 2026, 3, Site(made='2026-11-16', late=['fh']), dt.date(2026, 11, 16), NO_HOLIDAYS)
        with self.assertRaisesRegex(ValueError, '期限前'):                                       # 期限當天晚上也不收太舊的
            F.read('sii', 'income', 2026, 3, Site(made='2026-11-09'), dt.date(2026, 11, 16), NO_HOLIDAYS)

    def test_classes_without_companies_never_mark_a_host_dead(self):
        good = Site()

        def getter(url, params=None, *, post=False):
            if any(x in url for x in ('_O_ins', '_O_mim', '_O_fh')):
                raise requests.ReadTimeout('逾時')
            return good(url, params, post=post)
        ask = F.remember_dead_hosts(getter)
        for kind in F.TABLES:
            self.assertEqual(len(F.read('otc', kind, 2026, 3, ask, dt.date(2026, 11, 20), NO_HOLIDAYS)[0]), 40)

    def test_one_class_moving_on_first_uses_the_complete_saved_copy(self):
        with self.assertRaisesRegex(ValueError, 'fh 類已換到下一季'):
            self.run_update(Site(made='2027-02-02', ahead=['fh']), day='2027-02-02')
        for market in CODES:
            self.save(market, 3, CODES[market], 150, '2026-12-01')
        self.run_update(Site(made='2027-02-02', ahead=['fh', 'bd']), day='2027-02-02')
        self.assertEqual(set(self.roe().values()), {5.})

    def test_prior_quarter_is_counted_before_it_is_kept(self):
        self.store.db.execute("DELETE FROM documents WHERE identity LIKE '%2026Q2%'")
        self.store.db.executemany('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)',
                                  [('2026-11-19', c, 1, 1, 1, 1, 1, {'sii': 'TWSE', 'otc': 'TPEx'}[m]) for m in CODES for c in CODES[m]])
        with self.assertRaisesRegex(ValueError, '2026Q2 開放資料不齊'):
            self.run_update(Site(period=(2026, 2), drop=CODES['sii'][:30]))

    def test_hanging_hosts_are_asked_once_and_big_numbers_survive(self):
        site = Site(json_down=True)
        self.run_update(site)
        self.assertEqual(len([u for u in site.calls if 'mopsfin.' not in u and 'mopsov' not in u]), 5)     # 兩台主機各兩次就不再等；上櫃銀行類不算
        rows = {c: {'公司代號': c, '權益總計': v, F.DAY: '2026-11-20'} for c, v in (('1101', 304206691.0), ('2330', 1.2e13), ('2317', '5'))}
        saved = {r['code']: financial_value(r, 'equity') for r in financial_tables(F.to_html(rows))}
        self.assertEqual(saved, {'1101': 304206691.0, '2330': 1.2e13, '2317': 5.})

    def test_odd_bodies_are_refused(self):
        good = Site()('https://mopsfin.twse.com.tw/opendata/t187ap06_L_ci.csv')
        for body in (b'', b'[]', b'[1]', b'{"a":1}', '頁面無法執行'.encode(), good[:-4], b'a\rb,"\r' * 9, b'x' * 140000, b'[' * 100000):
            with self.subTest(body[:20]), self.assertRaises(F.UNREADABLE):
                rows = F.parse(body)
                F.checked(rows, 'income', 'ci', 2026, 3, dt.date(2026, 11, 20))
        year = good.decode('utf-8-sig').replace('"115"', '"2026"').encode()
        with self.assertRaisesRegex(ValueError, '不合理'):
            F.parse(year)

    def test_weekly_comparison_reports_each_side(self):
        def check(site, today='2026-11-23'):
            with redirect_stdout(io.StringIO()):
                return F.compare(site, dt.date.fromisoformat(today), NO_HOLIDAYS)
        good = self.old_site(150)
        self.assertEqual(check(Site(good, made='2026-11-22')), [])
        self.assertEqual(sum('舊站讀不到' in p for p in check(Site(made='2026-11-22'))), 4)
        both = check(Site(made='2026-11-01'))
        self.assertEqual((sum('舊站讀不到' in p for p in both), sum('第二來源不能用' in p for p in both)), (4, 4))
        self.assertEqual(len(check(Site(good, made='2026-11-22', profit=151))), 2)      # 兩個市場的淨利都不同
        self.assertEqual(len(check(Site(good, made='2026-11-22', period=(2026, 2)))), 4)
        self.assertEqual(check(Site(good, made='2026-11-02', period=(2026, 2)), '2026-11-03'), [])
        self.assertEqual(len(check(Site(made='2026-11-02', period=(2026, 2)), '2026-11-03')), 4)       # 期限前連不上也要說
        moved = check(Site(made='2027-02-07', period=(2026, 4)), '2027-02-08')
        self.assertEqual((len(moved), sum('第二來源' in p for p in moved)), (4, 0))                      # 只有舊站壞，不可怪第二來源
        few = lambda kind, params: html(kind, {c: (150,) if kind == 'income' else (1000, 100) for c in CODES[params['TYPEK']][:5]})
        self.assertEqual(len(check(Site(few, made='2026-11-22'))), 4)
        self.assertEqual(check(Site(good, made='2027-02-07', period=(2026, 4)), '2027-02-08'), [])       # 換季後改比新的一季
        self.assertEqual(len(check(Site(good, made='2027-02-07', period=(2026, 4), profit=151), '2027-02-08')), 2)


if __name__ == '__main__':
    unittest.main()
