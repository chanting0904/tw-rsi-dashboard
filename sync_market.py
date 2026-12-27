"""Refresh the local official database before scheduled V5 calculations."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import hashlib
import json
import zlib
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from publish_gate import is_trading, load_holidays, prev_trading_day_str
from v5_engine.jsonio import write_json
from v5_engine.market_store import MarketStore, bootstrap
from v5_engine import ex_rights_fallback, financial_fallback
from v5_engine.official_sources import (announcement_rows, date_string, fetch,
    financial_tables, financial_value, number, quarter_roe, quote_rows, tables)

ROOT = Path(__file__).resolve().parent
MOPS = 'https://mopsov.twse.com.tw/mops/web/ajax_'


def quarter_before(year, quarter):
    return (year - 1, 4) if quarter == 1 else (year, quarter - 1)


def latest_quarter(day):
    year = day.year
    for y, q, month, date in [(year, 3, 10, 31), (year, 2, 8, 14),
                             (year, 1, 4, 30), (year - 1, 4, 3, 31)]:
        if day >= dt.date(year, month, date):
            return y, q
    return year - 1, 3


def financial_effective_date(company, year, quarter, holidays):
    name = str(company.get('公司名稱', ''))
    short = str(company.get('公司簡稱', ''))
    insurance = '保險' in name and '控股' not in name
    financial = '金融' in str(company.get('產業類別', ''))
    month, day = {1: (5, 15), 2: (8, 14), 3: (11, 14), 4: (3, 31)}[quarter]
    if insurance and quarter in (1, 3):
        month, day = (4, 30) if quarter == 1 else (10, 31)
    if quarter == 2 and (financial or insurance or (year >= 2021 and '-KY' in short)):
        month, day = 8, 31
    date = dt.date(year + (quarter == 4), month, day)
    while not is_trading(date, holidays):
        date += dt.timedelta(days=1)
    return date


def refresh(root=ROOT, through=None, *, getter=fetch):
    now = dt.datetime.now(ZoneInfo('Asia/Taipei'))
    today = now.date()
    automatic = through is None
    through = through or (today.isoformat() if now.hour * 60 + now.minute >= 810
        and is_trading(today, load_holidays()) else prev_trading_day_str(today, load_holidays()))
    if through > today.isoformat():
        raise ValueError('不能更新尚未發生的交易日')
    store = MarketStore(root)
    cutoff = store.baseline_day
    checked_at = now.isoformat()
    receipt = dict(through=through, historical_through=cutoff, checked_at=checked_at, sources=[])
    def request(identity, url, params=None, post=False):
        body = getter(url, params, post=post)
        return identity, url, body
    def keep(response):
        identity, source, body = response
        store.save_document(identity, checked_at, source, body)
        receipt['sources'].append(dict(name=identity, source=source, sha256=hashlib.sha256(body).hexdigest()))
        return body
    try:
        latest = store.db.execute('SELECT MAX(day) FROM bars').fetchone()[0] or cutoff
        if latest > through:
            raise ValueError('不得用較早日期覆寫本地資料更新紀錄')
        start = min(latest, through)
        days = [d.date().isoformat() for d in pd.date_range(pd.Timestamp(start) + pd.Timedelta(days=1), through)
                if is_trading(d.date(), load_holidays())]
        if through > cutoff and through not in days:
            days.append(through)
        # Collect everything before the transaction, so a failed source cannot
        # promote a partial market day or a half-updated corporate-action batch.
        jobs = []
        for day in days:
            jobs.extend([(day + ':TWSE', 'https://www.twse.com.tw/exchangeReport/MI_INDEX',
                {'response': 'json', 'type': 'ALLBUT0999', 'date': day.replace('-', '')}, False),
                (day + ':TPEx', 'https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes',
                {'date': day.replace('-', '/'), 'response': 'json', 'paging-table': 0,
                 'paging-size': 10000, 'paging-offset': 0}, False)])
        with ThreadPoolExecutor(max_workers=4) as pool:
            quotes = list(pool.map(lambda x: request(*x), jobs))
        batches = {}
        for response in quotes:
            identity = response[0]
            day, market = identity.split(':')
            batches.setdefault(day, {})[market] = quote_rows(json.loads(response[2]), market, day)
        # 排程延遲到 13:30～17:00 才執行時，官方可能只公布了一個市場（或都還沒公布）。
        # 自動決定的訊號日改回前一交易日，不把未完整的當日行情寫入。
        if (automatic and through == today.isoformat() and now.hour < 17 and through in batches
                and latest < through and not (batches[through]['TWSE'] and batches[through]['TPEx'])):
            print('今日官方收盤行情尚未完整公布，改更新至前一交易日')
            batches.pop(through)
            # 不保存被捨棄的當日半套行情文件，收據來源也不列入。
            quotes = [q for q in quotes if not q[0].startswith(through + ':')]
            through = prev_trading_day_str(today, load_holidays())
            receipt['through'] = through
        for day, markets in batches.items():
            if bool(markets['TWSE']) != bool(markets['TPEx']):
                raise ValueError('僅有單一市場行情，停止更新：' + day)
        if through > cutoff and through not in batches:
            found = store.db.execute('SELECT COUNT(*) FROM bars WHERE day=?', (through,)).fetchone()[0]
            if found < 1000:
                raise ValueError('缺少訊號日完整行情：' + through)
        # 兩個市場都正式回覆「當日無資料」：收盤資料通常 15:00 前公布，17:00 後或隔天仍無資料即為臨時休市（颱風）。
        closed = (through in batches and not batches[through]['TWSE']
                  and (through < today.isoformat() or now.hour >= 17))
        if through in batches and not batches[through]['TWSE'] and not closed:
            raise ValueError('訊號日尚無官方收盤行情：' + through)

        begin = (pd.Timestamp(cutoff) + pd.Timedelta(days=1)).strftime('%Y%m%d')
        end = through.replace('-', '')
        # 恢復買賣日若正好是調倉日，前一晚的計畫就要知道換股與參考價，所以連已公告的未來減資一起抓。
        ahead = (pd.Timestamp(through) + pd.Timedelta(days=REDUCTION_LOOKAHEAD_DAYS)).date().isoformat()
        jobs = [
            ('ex:TWSE', 'https://www.twse.com.tw/exchangeReport/TWT49U',
                {'response': 'json', 'startDate': begin, 'endDate': end}, False),
            ('reduction:TWSE', 'https://www.twse.com.tw/exchangeReport/TWTAUU',
                {'response': 'json', 'startDate': begin, 'endDate': ahead.replace('-', '')}, False),
            ('ex:TPEx', 'https://www.tpex.org.tw/www/zh-tw/bulletin/exDailyQ',
                {'startDate': begin[:4] + '/' + begin[4:6] + '/' + begin[6:],
                 'endDate': through.replace('-', '/'), 'response': 'json'}, False),
            # 櫃買用「減資恢復買賣參考價」歷史表（含最後交易日收盤價）；decap 只是預告表。
            ('reduction:TPEx', 'https://www.tpex.org.tw/www/zh-tw/bulletin/revivt',
                {'startDate': begin[:4] + '/' + begin[4:6] + '/' + begin[6:],
                 'endDate': ahead.replace('-', '/'), 'response': 'json'}, False),
            # 面額變更（拆股）和減資一樣要抓到未來：恢復買賣日若是調倉日，前一晚就要換股。
            ('parvalue:TWSE', 'https://www.twse.com.tw/exchangeReport/TWTB8U',
                {'response': 'json', 'startDate': begin, 'endDate': ahead.replace('-', '')}, False),
            # 上櫃變更面額（拆股）與上市是不同的表；漏抓時 1 拆 4 會被當成異常跳價而停止更新。
            ('parvalue:TPEx', 'https://www.tpex.org.tw/www/zh-tw/bulletin/pvChgRslt',
                {'startDate': begin[:4] + '/' + begin[4:6] + '/' + begin[6:],
                 'endDate': ahead.replace('-', '/'), 'response': 'json'}, False),
        ]
        # 官方按公告年度查詢。年初當年度幾乎沒有公告（近兩年都到 6 月初才滿 200 筆），
        # 所以上半年連去年度一起查：去年度維持筆數檢查，當年度允許很少或明確查無。
        this_year, first_half = int(through[:4]) - 1911, through[5:7] < '07'
        minimums = {}
        for market in ['sii', 'otc']:
            for year in ([this_year - 1, this_year] if first_half else [this_year]):
                identity = 'ann:' + market + ('' if year == this_year else f':{year}')
                minimums[identity] = 0 if first_half and year == this_year else 200
                jobs.append((identity, MOPS + 't108sb27', {'step': '1', 'firstin': 'true',
                    'off': '1', 'TYPEK': market, 'year': str(year),
                    'month': '', 'b_date': '', 'e_date': '', 'type': '1'}, True))
        broken = {}          # 除權息公告頁讀不到的市場 → {頁面: 原因}；改用交易所的除權除息預告表
        def request_action(identity, url, params, post):
            try:
                return request(identity, url, params, post)
            except requests.RequestException as error:
                if not identity.startswith('ann:'):
                    raise
                broken.setdefault(identity.split(':')[1], {})[identity] = f'{type(error).__name__} {error}'[:60]
                return identity, url, None
        with ThreadPoolExecutor(max_workers=4) as pool:
            actions = list(pool.map(lambda x: request_action(*x), jobs))
        announced = {}
        for identity, _, body in actions:
            if identity.startswith('ann:') and body is not None:
                try:
                    announced[identity] = announcement_rows(body, through, minimum=minimums[identity])
                except (ValueError, ImportError, SyntaxError) as error:
                    broken.setdefault(identity.split(':')[1], {})[identity] = f'{type(error).__name__} {error}'[:60]
        actions = [r for r in actions if not r[0].startswith('ann:') or r[0] in announced]
        forecasts = {market: ex_rights_fallback.read(market, getter, through, '除權息公告讀不到（' + '、'.join(sorted(set(pages.values()))) + '），')
                     for market, pages in sorted(broken.items())}
        last_read = {market: ex_rights_fallback.last_read(store, market, pages) for market, pages in broken.items()}

        with store.db:
            prior_receipt = store.db.execute('SELECT body FROM receipts ORDER BY day DESC LIMIT 1').fetchone()
            no_quote_days = set(json.loads(prior_receipt[0]).get('no_quote_days', [])) if prior_receipt else set()
            if prior_receipt and 'no_quote_days' not in json.loads(prior_receipt[0]):
                for identity, body in store.db.execute("SELECT identity,body FROM documents WHERE identity LIKE '%:TWSE'"):
                    if len(identity) != 15:
                        continue
                    other = store.db.execute('SELECT body FROM documents WHERE identity=?', (identity[:10] + ':TPEx',)).fetchone()
                    if other and not tables(json.loads(zlib.decompress(body))) and not any(t.get('data') for t in tables(json.loads(zlib.decompress(other[0])))):
                        no_quote_days.add(identity[:10])
            for response in quotes:
                keep(response)
            for day, markets in batches.items():
                if not markets['TWSE'] and not markets['TPEx']:
                    no_quote_days.add(day)
                else:
                    no_quote_days.discard(day)
                for market, rows in markets.items():
                    store.db.executemany('INSERT OR REPLACE INTO bars VALUES(?,?,?,?,?,?,?,?)',
                        [(*row, market) for row in rows])
            # 官方表每次都從起算日整段重抓，所以先清掉兩類換股舊資料再重寫；恢復買賣日因颱風順延時才不會留下兩筆、換兩次股。
            effective = {}
            for identity, _, body in actions:
                if identity.startswith(('reduction:', 'parvalue:')):
                    tables(json.loads(body))    # 回應有效才清
                    effective[identity] = saved_reductions(store, identity, cutoff, through)
                    forget_reductions(store, identity, cutoff)
            for response in actions:
                identity, source, _ = response
                body = keep(response)
                if identity.startswith('ann:'):
                    for row in announced[identity]:
                        future = max(row.get('除息交易日') or '', row.get('除權交易日') or '')
                        if future <= cutoff:
                            continue
                        key = json.dumps([row['symbol'], row['公告日期'], row.get('股利所屬期間'), row.get('權利分派基準日')], ensure_ascii=False)
                        store.db.execute('INSERT OR REPLACE INTO announcements VALUES(?,?,?)', (key, json.dumps(row, ensure_ascii=False), source))
                else:
                    document = json.loads(body)
                    if identity.startswith(('reduction:', 'parvalue:')):
                        save_references(store, document, identity, source, cutoff, ahead, through)
                    else:
                        save_references(store, document, identity, source, cutoff, through)
            receipt['announcement_fallback'] = []
            for market in ('sii', 'otc'):
                if market not in broken:         # 正式公告讀得到，備用資料全部作廢
                    store.db.execute('DELETE FROM announcements WHERE source=?', ('forecast:' + market,))
                    continue
                rows, source = forecasts[market]
                added = ex_rights_fallback.apply(store, market, rows, through, cutoff, last_read[market], load_holidays())
                why = '、'.join(sorted(set(broken[market].values())))
                receipt['announcement_fallback'].append(f'{market}：{why}，改用預告表，補 {len(added)} 筆')
                receipt['sources'].append(dict(name='forecast:' + market, source=source, sha256=''))
                print(f'::warning::{market} 除權息公告讀不到（{why}），改用交易所預告表，補 {len(added)} 筆：{"、".join(added[:10])}')
            for identity, rows in effective.items():
                restore_reductions(store, identity, cutoff, rows)
            apply_manual_actions(store, Path(root) / MANUAL_ACTIONS, cutoff, through)
            jumps = unexplained_jumps(store, [day for day, markets in batches.items() if markets['TWSE']])
            if jumps:
                raise ValueError('股價跳動超過漲跌停且查無官方公司行動資料，暫停更新以免選股算錯：'
                    + '；'.join(f'{code} {prev_day} {prev:g}→{day} {close:g}（{close / prev - 1:+.0%}）'
                                for code, prev_day, prev, day, close in jumps)
                    + '。可能是面額變更等公司行動，查證後填入 ' + MANUAL_ACTIONS + ' 即可恢復。')
            update_financials(store, root, through, checked_at, getter, receipt)
            update_companies(store, getter, receipt)
            receipt.update(status='PASS', latest_price_date=store.db.execute(
                    'SELECT MAX(day) FROM bars WHERE day<=?', (through,)).fetchone()[0] if closed else through,
                no_quote_days=sorted(no_quote_days),
                market_rows=store.db.execute('SELECT COUNT(*) FROM bars WHERE day=?', (through,)).fetchone()[0])
            store.db.execute('INSERT OR REPLACE INTO receipts VALUES(?,?)', (through, json.dumps(receipt, ensure_ascii=False)))
        write_json(Path(root) / 'output/data_status.json', receipt)
        print('本地官方資料更新完成', through, receipt['market_rows'], '檔')
        return receipt
    finally:
        store.close()


COMPANY_SOURCES = {
    'TWSE': 'https://openapi.twse.com.tw/v1/opendata/t187ap03_L',
    'TPEx': 'https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O'}
INDUSTRIES = {'01': '水泥工業', '02': '食品工業', '03': '塑膠工業', '04': '紡織纖維', '05': '電機機械',
    '06': '電器電纜', '08': '玻璃陶瓷', '09': '造紙工業', '10': '鋼鐵工業', '11': '橡膠工業', '12': '汽車工業',
    '14': '建材營造', '15': '航運業', '16': '觀光餐旅', '17': '金融保險業', '18': '貿易百貨', '19': '綜合',
    '20': '其他', '21': '化學工業', '22': '生技醫療業', '23': '油電燃氣業', '24': '半導體業',
    '25': '電腦及週邊設備業', '26': '光電業', '27': '通信網路業', '28': '電子零組件業', '29': '電子通路業',
    '30': '資訊服務業', '31': '其他電子業', '32': '文化創意業', '33': '農業科技', '34': '電子商務',
    '35': '綠能環保', '36': '數位雲端', '37': '運動休閒', '38': '居家生活', '91': '存託憑證'}


def company_rows(market, body):
    """官方公司基本資料 → 與歷史快照相同欄位（代號、簡稱、名稱、產業類別）。"""
    rows = []
    for item in json.loads(body):
        if market == 'TWSE':
            code, short, name, industry = item.get('公司代號'), item.get('公司簡稱'), item.get('公司名稱'), item.get('產業別')
        else:
            code, short, name, industry = (item.get('SecuritiesCompanyCode'), item.get('CompanyAbbreviation'),
                                           item.get('CompanyName'), item.get('SecuritiesIndustryCode'))
        code, short, industry = str(code or '').strip(), str(short or '').strip(), str(industry or '').strip()
        if len(code) == 4 and code.isdigit() and short:
            rows.append({'stock_id': code, '公司簡稱': short, '公司名稱': str(name or '').strip(),
                         '產業類別': INDUSTRIES.get(industry, industry), '市場': market})
    return rows


def update_companies(store, getter, receipt):
    """補上歷史快照之後才上市櫃的公司（名稱、創新板「-創」、產業別）；既有公司不改，失敗不擋更新。"""
    known = set(store.base('company_basic_info')['stock_id'].astype(str))
    added = 0
    try:
        for market, url in COMPANY_SOURCES.items():
            for row in company_rows(market, getter(url, None, post=False)):
                if row['stock_id'] not in known:
                    store.db.execute('INSERT OR REPLACE INTO companies VALUES(?,?,?)',
                                     (row['stock_id'], json.dumps(row, ensure_ascii=False), url))
                    added += 1
        receipt['companies'] = dict(status='PASS', new_listings=added)
    except Exception as error:  # 基本資料只影響顯示名稱與創新板排除，不應擋下行情更新
        receipt['companies'] = dict(status='SKIPPED', reason=str(error)[:200])


MANUAL_ACTIONS = 'corporate_actions_manual.json'
REDUCTION_LOOKAHEAD_DAYS = 14   # 只要涵蓋到下一個調倉日（含連假）即可
JUMP_LIMIT = 0.105   # 台股漲跌幅上限 10%；超過只可能來自公司行動（新上市前 5 日除外）


def apply_manual_actions(store, path, cutoff, through):
    """官方來源沒有、經人工查證的公司行動：[{"day", "code", "before", "reference", "note"}]。"""
    if not path.exists():
        return
    for item in json.loads(path.read_text(encoding='utf-8')):
        if cutoff < item['day'] <= through:
            store.db.execute('INSERT OR REPLACE INTO references_by_date VALUES(?,?,?,?,?)',
                (item['day'], str(item['code']), float(item['before']), float(item['reference']),
                 'manual:' + str(item.get('note', ''))))


def unexplained_jumps(store, days):
    """回傳超過漲跌停、又沒有任何公司行動參考價可解釋的跳價。"""
    wanted = set(days)
    if not wanted:
        return []
    rows = store.db.execute('''
        SELECT code, day, close, LAG(close) OVER w, LAG(day) OVER w, ROW_NUMBER() OVER w
        FROM bars WINDOW w AS (PARTITION BY code ORDER BY day)''').fetchall()
    listed = set(map(str, store.base('price:收盤價').columns))   # 歷史快照已有的股票
    # 冷門股中間幾天沒有整股收盤價時，前後收盤相隔 n 個交易日，合理範圍是 n 天漲跌停的累積。
    sessions = {d: i for i, (d,) in enumerate(store.db.execute('SELECT DISTINCT day FROM bars ORDER BY day'))}
    found = []
    for code, day, close, prev, prev_day, count in rows:
        if day not in wanted or not prev or not close or (code not in listed and count <= 5):
            continue
        if not (code.isdigit() and len(code) == 4 and not code.startswith('0')):
            continue
        gap = max(1, sessions.get(day, 0) - sessions.get(prev_day, 0))
        if (1 - JUMP_LIMIT) ** gap <= close / prev <= (1 + JUMP_LIMIT) ** gap:
            continue
        if store.db.execute('SELECT 1 FROM references_by_date WHERE code=? AND day>? AND day<=?',
                            (code, prev_day, day)).fetchone():
            continue
        found.append((code, prev_day, prev, day, close))
    return found


PAR_VALUE_REASON = '面額變更'   # 和減資存在同一組欄位，用原因區分


def reduction_scope(identity):
    market = 'tse' if identity.endswith('TWSE') else 'otc'
    return f'capital_reduction_{market}:', '=' if identity.startswith('parvalue:') else '<>'


def saved_reductions(store, identity, after, through):
    """已生效的換股：{代號: (參考價列, 欄位列)}。"""
    prefix, same = reduction_scope(identity)
    result = {}
    for day, code in store.db.execute(f'SELECT day,code FROM values_by_date WHERE day>? AND day<=? AND dataset=? AND value{same}?',
                                      (after, through, prefix + '減資原因', PAR_VALUE_REASON)).fetchall():
        references, values = result.setdefault(code, ([], []))
        references += store.db.execute('SELECT * FROM references_by_date WHERE day=? AND code=?', (day, code)).fetchall()
        values += store.db.execute('SELECT * FROM values_by_date WHERE day=? AND code=? AND dataset LIKE ?', (day, code, prefix + '%')).fetchall()
    return result


def restore_reductions(store, identity, after, rows):
    """官方表這次整檔漏回（空表或缺列）時，已生效的換股照舊保留；同一檔換了日期則以新表為準。"""
    prefix, same = reduction_scope(identity)
    for code, (references, values) in rows.items():
        if store.db.execute(f'SELECT 1 FROM values_by_date WHERE day>? AND code=? AND dataset=? AND value{same}?',
                            (after, code, prefix + '減資原因', PAR_VALUE_REASON)).fetchone():
            continue
        print('[WARN] 官方換股表這次沒有 ' + code + '，保留原有資料：' + identity)
        store.db.executemany('INSERT OR REPLACE INTO references_by_date VALUES(?,?,?,?,?)', references)
        store.db.executemany('INSERT OR REPLACE INTO values_by_date VALUES(?,?,?,?,?)', values)


def forget_reductions(store, identity, after):
    """清掉某日之後的減資或面額變更，由官方表重寫；恢復買賣日改期時不留下舊日期。兩種來源各清各的。"""
    prefix, same = reduction_scope(identity)
    found = store.db.execute(f'SELECT day,code FROM values_by_date WHERE day>? AND dataset=? AND value{same}?',
                             (after, prefix + '減資原因', PAR_VALUE_REASON)).fetchall()
    for key in found:
        store.db.execute('DELETE FROM references_by_date WHERE day=? AND code=?', key)
        store.db.execute('DELETE FROM values_by_date WHERE day=? AND code=? AND dataset LIKE ?', (*key, prefix + '%'))


def save_references(store, document, identity, source, cutoff, through, upcoming_after=None):
    for table in tables(document):
        fields = table.get('fields', [])
        for values in table.get('data', []):
            row = dict(zip(fields, values))
            day = date_string(row.get('恢復買賣日期') or next((v for k, v in row.items() if '日期' in k or k == '資料日期'), None))
            code = str(next((v for k, v in row.items() if k in ('股票代號', '證券代號', '代號')), '')).strip()
            if not code.isdigit() or len(code) != 4 or code.startswith('0') or not day or not cutoff < day <= through:
                continue
            before = next((number(v) for k, v in row.items() if ('前收盤' in k or '最後交易' in k)), None)
            reference = next((number(v) for k, v in row.items() if '參考價' in k and ('恢復' in k or '除權息' in k)), None)
            if identity.startswith('ex:'):
                # 「除權息參考價」含現金增資的理論跌幅，但沒參加認購的持股不會因此多出股票或現金。
                # 歷史快照與官方漲停價都以「減除股利參考價」為準；欄位不見時停止更新，不可退回舊欄位。
                if '減除股利參考價' not in row:
                    raise ValueError('官方除權息表缺少減除股利參考價欄位')
                reference = number(row['減除股利參考價'])
            market = 'tse' if identity.endswith('TWSE') else 'otc'
            if before is None and not identity.startswith('ex:'):
                # 來源沒附前收盤時：停止買賣期間沒有成交，恢復日前最後一筆官方收盤即為停止前收盤。
                last = store.db.execute('SELECT close FROM bars WHERE code=? AND day<? ORDER BY day DESC LIMIT 1',
                    (code, day)).fetchone()
                before = last[0] if last else None
            if upcoming_after and day > upcoming_after and (before is None or reference is None):
                print('換股預告尚無參考價，先略過：' + code + ' ' + day)
                continue
            if before is None or reference is None or min(before, reference) <= 0:
                raise ValueError('公司行動缺少有效參考價：' + code)
            store.db.execute('INSERT OR REPLACE INTO references_by_date VALUES(?,?,?,?,?)', (day, code, before, reference, source))
            if identity.startswith('ex:'):
                if market == 'tse':
                    kind = str(row.get('權/息', row.get('權息', '')))
                    updates = [('dividend_tse:權息', kind), ('dividend_tse:除權息前收盤價', before), ('dividend_tse:除權息參考價', reference)]
                else:
                    cash = next((number(v) for k, v in row.items() if k in ('現金股利', '息值')), None)
                    stock = next((number(v) for k, v in row.items() if '無償配股' in k), None)
                    updates = [('dividend_otc:現金股利', cash), ('dividend_otc:每千股無償配股', stock)]
            else:
                reason = (PAR_VALUE_REASON if identity.startswith('parvalue:')
                          else next((str(v) for k, v in row.items() if '減資原因' in k), ''))
                names = ('停止買賣前收盤價格', '恢復買賣參考價') if market == 'tse' else ('最後交易之收盤價格', '減資恢復買賣開始日參考價格')
                updates = [('capital_reduction_' + market + ':減資原因', reason),
                    ('capital_reduction_' + market + ':' + names[0], before),
                    ('capital_reduction_' + market + ':' + names[1], reference)]
            store.db.executemany('INSERT OR REPLACE INTO values_by_date VALUES(?,?,?,?,?)',
                [(name, day, code, value, source) for name, value in updates if value is not None])


def update_financials(store, root, through, checked_at, getter, receipt):
    year, quarter = latest_quarter(dt.date.fromisoformat(through))
    prior_year, prior_quarter = quarter_before(year, quarter)
    periods = [(year, quarter), (prior_year, prior_quarter)]
    frames = {}
    companies = {str(r['stock_id']): r for r in pd.DataFrame(store.get('company_basic_info')).to_dict('records')}
    latest_values = {(name, code): value for name, code, value in store.db.execute('SELECT dataset,code,value FROM values_by_date ORDER BY day')}
    baseline_values = {name: store.financial(name).ffill().iloc[-1] for name in ('fundamental_features:ROE稅後', 'financial_statement:股本')}
    general = financial_effective_date({}, year, quarter, load_holidays())    # 一般公司的公告期限
    dead, receipt['financial_fallback'] = False, []
    ask = financial_fallback.remember_dead_hosts(getter)
    for market in ['sii', 'otc']:
        unpublished = False
        for y, q in reversed(periods):      # 先讀上一季，備援才能核對家數
            for kind in ['income', 'balance']:
                key = f'financial:{market}:{y}Q{q}:{kind}'
                saved = store.db.execute('SELECT checked_at,body,source FROM documents WHERE identity=?', (key,)).fetchone()
                age = (dt.datetime.fromisoformat(checked_at) - dt.datetime.fromisoformat(saved[0])).total_seconds() if saved else None
                prior, borrowed = (y, q) != (year, quarter), saved and saved[2].startswith(financial_fallback.PREFIX)
                if saved and (prior and (dead or not borrowed) or not prior and 0 <= age < 21600):
                    body = zlib.decompress(saved[1])
                else:
                    source = MOPS + ('t163sb04' if kind == 'income' else 't163sb05')
                    try:
                        if dead:
                            raise ValueError('舊站先前已連不上')
                        body = getter(source, {'step': '1', 'firstin': '1', 'off': '1', 'isQuery': 'Y',
                            'TYPEK': market, 'year': str(y - 1911), 'season': f'{q:02d}'}, post=True)
                        financial_tables(body)
                    except (requests.RequestException, ValueError) as error:
                        dead = dead or isinstance(error, requests.RequestException)
                        if saved and prior:         # 上一季已有備用資料，只是想換回舊站的；還是讀不到就照用
                            frames[market, y, q, kind] = {r['code']: r for r in financial_tables(zlib.decompress(saved[1]))}
                            continue
                        label, today = f'{market} {y}Q{q} {kind}', dt.date.fromisoformat(checked_at[:10])
                        due = [code for code in frames.get((market, prior_year, prior_quarter, kind), {})
                               if financial_effective_date(companies.get(code, {}), y, q, load_holidays()) < today]
                        if prior:       # 上一季存下來後不再重讀，家數改用最近有交易的公司核對
                            due = [code for code, in store.db.execute(
                                'SELECT DISTINCT code FROM bars WHERE source=? AND day=(SELECT max(day) FROM bars)',
                                ({'sii': 'TWSE', 'otc': 'TPEx'}[market],)) if code in companies]
                        try:
                            body, source, note = financial_fallback.document(market, kind, y, q, getter=ask,
                                general=financial_effective_date({}, y, q, load_holidays()),
                                today=today, holidays=load_holidays(),
                                due=(due, [c for c in due if '金融' in str(companies.get(c, {}).get('產業類別', ''))]),
                                saved=zlib.decompress(saved[1]) if saved else None,
                                saved_day=financial_fallback.data_day(saved[2], saved[0]) if saved else None)
                        except financial_fallback.NotYet as pending:
                            # 只有保險業較早到期；一般公司的期限還沒到，兩個來源都沒有就是尚未公布，繼續用上一季。
                            if (y, q) != (year, quarter) or through >= general.isoformat():
                                raise ValueError(f'{label} 舊站讀不到，{pending}') from error
                            print(f'::warning::{label} 舊站讀不到，開放資料也還沒有這一季，期限（{general}）前先沿用已有的資料')
                            receipt['financial_fallback'].append(f'{label}：兩個來源都還沒有，先沿用已有的資料')
                            if not saved:
                                unpublished = True
                                break
                            body, source, note = zlib.decompress(saved[1]), None, '期限前已存的資料'
                        except ValueError as second:
                            raise ValueError(f'{label} 舊站與開放資料都讀不到：{type(error).__name__}；{second}') from error
                        if source or '完整' in note:
                            receipt['financial_fallback'].append(f'{label}：{note}')
                        print(f'::warning::{label} 舊站讀不到（{type(error).__name__}），改用{note}')
                    if source:           # 沿用已存的只改來源註記，讀取日不變
                        store.save_document(key, saved[0] if source.endswith(financial_fallback.KEPT) else checked_at, source, body)
                frames[market, y, q, kind] = {r['code']: r for r in financial_tables(body)}
        if unpublished:
            continue
        # Never replace a frozen historical ROE with a newly fetched/revised report.
        current = frames[market, year, quarter, 'income']
        old = frames[market, prior_year, prior_quarter, 'income']
        equity = frames[market, year, quarter, 'balance']
        prior_equity = frames[market, prior_year, prior_quarter, 'balance']
        parsed, unreadable = 0, 0
        for code, income in current.items():
            effective = financial_effective_date(companies.get(code, {}), year, quarter, load_holidays())
            if effective.isoformat() > through:
                continue
            cap = financial_value(equity.get(code, {}), 'capital')
            roe = quarter_roe(financial_value(income, 'profit'), financial_value(old.get(code, {}), 'profit'),
                financial_value(equity.get(code, {}), 'equity'), financial_value(prior_equity.get(code, {}), 'equity'), quarter)
            if roe is None or cap is None:
                unreadable += 1
                continue
            parsed += 1
            for name, value in [('fundamental_features:ROE稅後', roe), ('financial_statement:股本', cap)]:
                old_value = latest_values.get((name, code), baseline_values[name].get(code))
                if old_value is not None and pd.notna(old_value) and abs(float(old_value) - value) < 1e-10:
                    continue
                observed = max(effective.isoformat(), checked_at[:10])
                if observed <= store.baseline_day:
                    continue
                store.db.execute('INSERT OR REPLACE INTO values_by_date VALUES(?,?,?,?,?)',
                    (name, observed, code, value, MOPS))
        # 個別公司缺資料（新上市、金融業格式不同）屬正常；大多數都讀不到，代表官方欄位改名，不能默默沿用舊 ROE
        if unreadable > max(50, parsed):
            raise ValueError(f'{market} {year}Q{quarter} 財報多數讀不到淨利／權益／股本（{unreadable} 家失敗、{parsed} 家成功），官方欄位可能改名')
    receipt['financial_period'] = f'{year}Q{quarter}'


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--through')
    parser.add_argument('--bootstrap', type=Path)
    args = parser.parse_args()
    if args.bootstrap:
        bootstrap(args.bootstrap, ROOT / 'local_db')
    refresh(through=args.through)
