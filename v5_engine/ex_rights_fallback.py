"""除權息公告的備用來源：舊版公開資訊觀測站讀不到時，改用證交所／櫃買的「除權除息預告表」。

預告表只有未來約 2～4 週、沒有現金股利發放日（照既有規則以除息日後 45 天入帳）。只補本機還沒有的事件：
- 已存公告日期、金額都相同：不動，保留真正的發放日。
- 同一天但金額不同：以交易所為準，沿用已存的發放日。
- 已存的日期不在預告表（也沒有真的除權息）、同一檔改列別天：視為改期，記下取代哪一天，由 build_events 移除舊日期。
- 7 天內該出現卻沒有、原訂日期到了交易所卻沒有除權息紀錄、或金額尚未公布：停止更新。
舊站恢復後，備用資料全部刪除，回到正式公告。
"""
import csv
import datetime as dt
import io
import json
import re

import pandas as pd
import requests

from .corporate_actions import REPLACES, drop_rescheduled, number as amount_of, period_text
from .official_sources import date_string, number

URLS = {
    'sii': ('https://www.twse.com.tw/rwd/zh/exRight/TWT48U?response=json',
            'https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL'),
    'otc': ('https://www.tpex.org.tw/www/zh-tw/bulletin/prePost?response=json',
            'https://www.tpex.org.tw/openapi/v1/tpex_exright_prepost')}
UNREADABLE = (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, IndexError, csv.Error, OverflowError, RecursionError)
NAMES = {
    'day': ('除權除息日期', '除權息日期', 'Date', 'ExRrightsExDividendDate'),
    'code': ('股票代號', '代號', 'Code', 'SecuritiesCompanyCode'),
    'kind': ('除權息', 'Exdividend', 'ExRrightsExDividend'),
    'stock': ('無償配股率', '每股無償配股率', 'StockDividendRatio'),
    'paid': ('現金增資配股率', 'SubscriptionRatio', 'SubscriptionRatioToNewSharesIssued'),
    'cash': ('現金股利', 'CashDividend')}
SOON_DAYS = 7             # 這幾天內的除權息必須完全確定
MAX_OUTAGE_DAYS = 28      # 正式公告太久沒讀到就停止，不能一直靠預告表
MOVED_DAYS = 45           # 改期前後最多相差幾天；更遠的視為另一次配發
TOLERANCE = {'cash': .01, 'stock': .001}
CASH = '盈餘分配之股東現金股利(元/股)', '法定盈餘公積、資本公積發放之現金(元/股)'
STOCK = '盈餘轉增資配股(元/股)', '法定盈餘公積、資本公積轉增資配股(元/股)'
EX = {'cash': '除息交易日', 'stock': '除權交易日'}


def parse(body):
    """→ [(代號, 除權息日, {'cash': 每股現金, 'stock': 每股配股數})]；金額 None 表示尚未公布。含 ETF 等全部證券。"""
    text = body.decode('utf-8-sig').strip()
    if text[:1] not in '[{':
        raise ValueError('預告表格式錯誤')
    document = json.loads(text)
    if isinstance(document, dict):
        table = document['tables'][0] if 'tables' in document else document
        if str(document.get('stat', '')).lower() != 'ok' or table.get('totalCount', len(table['data'])) != len(table['data']):
            raise ValueError('預告表不完整')
        document = [dict(zip(table['fields'], row, strict=True)) for row in table['data']]
    if not document:
        raise ValueError('預告表是空的')
    column = {k: next((n for n in names if n in document[0]), None) for k, names in NAMES.items()}
    if None in column.values():
        raise ValueError('預告表欄位可能改名：' + '、'.join(k for k, v in column.items() if v is None))
    result = []
    for item in document:
        kind, code = str(item[column['kind']]), str(item[column['code']]).strip()
        if not re.search('[權息]', kind):
            raise ValueError(f'預告表的類別無法辨識：{kind}')
        cash, stock, paid = (number(item[column[k]]) for k in ('cash', 'stock', 'paid'))
        if stock and abs(stock - round(stock, 6)) <= 1.5e-8:      # 官方表會把 0.08 寫成 0.07999999，照算會少一股
            stock = round(stock, 6)
        values = {'cash': cash or 0. if '息' not in kind else cash or None,
                  'stock': stock or 0. if '權' not in kind or paid else stock or None}
        if (values['cash'] or 0) < 0 or not 0 <= (values['stock'] or 0) <= 10:
            raise ValueError(f'預告表數字不合理：{code} {values}')
        result.append((code, date_string(item[column['day']]), values))
    return result


def read(market, getter, through, why=''):
    errors = []
    for url in URLS[market]:
        try:
            rows = parse(getter(url, None, post=False))
            # 連同 ETF 一定有未來的除權息；全部都已過去，代表這張表停止更新了。
            if max(day for _, day, _ in rows) <= through:
                raise ValueError('沒有任何未來的除權息，可能已停止更新')
            return [r for r in rows if re.fullmatch(r'[1-9]\d{3}', r[0])], url
        except UNREADABLE as error:
            errors.append(f'{type(error).__name__} {error}'[:80])
    raise ValueError(f'{market} {why}除權息預告表不能用（{"；".join(errors)}）')


def known_events(rows, kind):
    """正式公告 → {(除權息日, 代號): (數值, 公告列)}，已改期的舊日期不列入。"""
    events, periods = {}, {}
    for row in sorted(rows, key=lambda r: str(r['公告日期'])):
        value = sum(amount_of(row.get(name)) for name in (CASH if kind == 'cash' else STOCK))
        day = row.get(EX[kind])
        if value <= 0 or not isinstance(day, str) and pd.isna(day):
            continue
        if kind == 'stock':
            par = re.search(r'(\d+(?:\.\d+)?)', str(row.get('普通股每股面額', '')))
            value /= float(par[1]) if par and float(par[1]) > 0 else 10.
        key = pd.Timestamp(day), str(row.get('symbol', row.get('stock_id')))
        periods[key] = period_text(row.get('股利所屬期間'))
        events[key] = value, row, pd.Timestamp(row['公告日期'])
    return drop_rescheduled(events, periods)


def last_read(store, market, pages):
    """讀不到的頁面上次成功的日期，取最早的一個；要在寫入這次的頁面之前呼叫。
    去年度的頁面沒有自己的紀錄時，用主頁的日期，但主頁跨年後讀的是新年度，最晚只能算到去年底。"""
    find = dict(store.db.execute("SELECT identity,checked_at FROM documents WHERE identity LIKE 'ann:%'"))
    days = []
    for page in pages:
        day, year = find.get(page) or find.get('ann:' + market), page.split(':')[2:]
        if day and year and not find.get(page):
            day = min(day, f'{int(year[0]) + 1911}-12-31')
        days.append(day)
    return None if None in days else min(days)[:10]


def certain_until(through, holidays):
    """這一天以前的除權息必須完全確定：至少 7 天，而且涵蓋下一個交易日（農曆年休市較長）。"""
    from publish_gate import is_trading
    day = dt.date.fromisoformat(through) + dt.timedelta(days=1)
    while not is_trading(day, holidays):
        day += dt.timedelta(days=1)
    return max(pd.Timestamp(day), pd.Timestamp(through) + pd.Timedelta(days=SOON_DAYS))


def replaced(rows, kind):
    return {(pd.Timestamp(day), row['symbol']) for row in rows if row.get(EX[kind]) for day in row.get(REPLACES) or ()}


def apply(store, market, forecast, through, cutoff, seen, holidays):
    """在同一筆交易裡補上缺的事件，回傳新增的代號說明。seen：正式公告上次成功讀到的日期。
    要在寫入交易所的除權除息結果（references_by_date）之後呼叫，才能判斷已過去的日期是否真的除權息了。"""
    if seen is None or (dt.date.fromisoformat(through) - dt.date.fromisoformat(seen)).days > MAX_OUTAGE_DAYS:
        raise ValueError(f'{market} 正式除權息公告上次讀到是 {seen or "未知"}，超過 {MAX_OUTAGE_DAYS} 天，停止更新')
    source, now, start = 'forecast:' + market, pd.Timestamp(through), pd.Timestamp(cutoff)
    soon = certain_until(through, holidays)
    stored = {identity: json.loads(body) for identity, body in
              store.db.execute('SELECT identity,body FROM announcements WHERE source=?', (source,))}
    past = {}
    for identity, row in stored.items():
        if (row.get(EX['cash']) or row.get(EX['stock'])) > through:       # 未來的每次重建，改期或取消才不會留下舊的
            store.db.execute('DELETE FROM announcements WHERE identity=?', (identity,))
        else:
            past[identity] = row
    official = [json.loads(body) for body, in store.db.execute("SELECT body FROM announcements WHERE source NOT LIKE 'forecast:%'")]
    base = pd.DataFrame(store.base('dividend_announcement'))
    recent = pd.concat([pd.to_datetime(base[c], errors='coerce') for c in EX.values()], axis=1).max(axis=1) > start
    official = base[recent].assign(symbol=lambda f: f['stock_id'].astype(str)).to_dict('records') + official
    # 以最近一筆行情判斷現在屬於哪個市場（上櫃轉上市的公司只算上市）。
    here = {code for code, place, _ in store.db.execute('SELECT code,source,max(day) FROM bars WHERE day>? GROUP BY code', (cutoff,))
            if place == {'sii': 'TWSE', 'otc': 'TPEx'}[market]}
    happened = {}
    for day, code in store.db.execute("SELECT day,code FROM references_by_date WHERE source LIKE '%TWT49U%' OR source LIKE '%exDailyQ%'"):
        happened.setdefault(code, []).append(pd.Timestamp(day))
    traded = {pd.Timestamp(day) for day, in store.db.execute('SELECT DISTINCT day FROM bars WHERE day>?', (cutoff,))}

    def confirmed(day, code):
        """交易所在原訂日，或臨時休市（颱風）順延後的第一個交易日，有除權息紀錄。中間有開市的，是改期或另一次除權息。"""
        return any(day <= d <= day + pd.Timedelta(days=10) and not any(day <= t < d for t in traded) for d in happened.get(code, ()))

    def halted(day, code):
        """原訂日起兩個交易日都沒有成交：現金減資等停牌期間的除息，交易所不會列出，照正式公告計算。"""
        first = sorted(t for t in traded if t >= day)[:2]
        return len(first) == 2 and not store.db.execute('SELECT 1 FROM bars WHERE code=? AND day IN (?,?)', (code, *(str(t.date()) for t in first))).fetchone()

    def open_date(day, code):
        """還沒真的除權息的日期：在未來，或停站後才到、但交易所沒有除權息紀錄。
        停站前就過去的，當時的正式公告已經確認過。"""
        return day > now or day > start and day >= pd.Timestamp(seen) and not confirmed(day, code)
    added = []
    for kind in EX:
        gone, announced = replaced(past.values(), kind), known_events(official, kind)
        known = {key: value for key, value in announced.items() if key not in gone}
        kept = {(pd.Timestamp(row[EX[kind]]), row['symbol']): identity for identity, row in past.items() if row.get(EX[kind])}
        listed = {(pd.Timestamp(day), code): values[kind] for code, day, values in forecast if values[kind] != 0}
        waiting = {}
        for day, code in known.keys() | kept.keys():
            if (day, code) not in listed and open_date(day, code):
                waiting.setdefault(code, set()).add(day)
        moved = set()
        for (day, code), value in sorted(listed.items()):
            if day <= start or (day, code) in kept:
                continue
            if value is None and now < day <= soon:
                raise ValueError(f'{code} {day.date()} 除權息，但金額尚未公布')
            same, old = known.get((day, code)), None
            identity = json.dumps(['forecast', market, kind, code, str(day.date())])
            before, changing = stored.get(identity), ('公告日期', REPLACES)
            # 之前已判斷取代的日期要一直記著，除非它又出現在預告表，或那一天真的除權息了。
            instead = {d for d in (before or {}).get(REPLACES) or () if (pd.Timestamp(d), code) not in listed and pd.Timestamp(d) not in happened.get(code, ())}
            if instead:
                old = min(map(pd.Timestamp, instead), key=lambda d: abs(d - day))
            elif same is None:
                # 同一檔原訂的日期不在預告表、改列附近的別天：視為改期，明確記下取代哪一天。
                near = [d for d in waiting.get(code, ()) if abs((d - day).days) <= MOVED_DAYS and (d, code) not in moved]
                old = min(near, key=lambda d: abs(d - day), default=None)
            if value is None and (old, code) in known:
                value = known[old, code][0]
            if value is None or same and abs(same[0] - value) <= TOLERANCE[kind]:
                continue
            moved |= {(pd.Timestamp(d), code) for d in instead}
            if old is not None:
                moved.add((old, code))
                instead.add(str(old.date()))
                if (old, code) in kept:
                    earlier = kept[old, code]
                    instead |= set(past[earlier].get(REPLACES) or ())
                    store.db.execute('DELETE FROM announcements WHERE identity=?', (earlier,))
            instead = sorted(instead - {str(day.date())})        # 改回原訂日時，不可把自己也取代掉
            row = {'公司代號': code, 'symbol': code, '公告日期': through, '普通股每股面額': '10', EX[kind]: str(day.date()),
                   (CASH if kind == 'cash' else STOCK)[0]: value if kind == 'cash' else round(value * 10, 8),
                   '備用來源': True, REPLACES: instead}
            if kind == 'cash' and (day, code) in announced:
                paid = pd.to_datetime(announced[day, code][1].get('現金股利發放日'), errors='coerce')
                row['現金股利發放日'] = str(paid.date()) if pd.notna(paid) else None
            if before and {k: v for k, v in before.items() if k not in changing} == {k: v for k, v in row.items() if k not in changing}:
                row['公告日期'] = before['公告日期']                          # 保留第一次知道的日期
            store.db.execute('INSERT OR REPLACE INTO announcements VALUES(?,?,?)', (identity, json.dumps(row, ensure_ascii=False), source))
            added.append(f'{code} {day.date()} {"息" if kind == "cash" else "權"}')
        lost = [f'{code} {day.date()}' for day, code in sorted(known.keys() | kept.keys()) if day <= soon and open_date(day, code) and code in here
                and (day, code) not in listed and (day, code) not in moved and not halted(day, code)]
        if lost:
            raise ValueError(f'{market} 已公告的除權息不在交易所預告表（可能取消或延期）：{"、".join(lost[:5])}')
    return added


def compare(getter, today, market, announced):
    """每週檢查：預告表讀得到，且未來 7 天和正式公告一致。announced：正式公告列。"""
    rows, _ = read(market, getter, today)
    now, soon, problems = pd.Timestamp(today), pd.Timestamp(today) + pd.Timedelta(days=SOON_DAYS), []
    for kind in EX:
        known = {k: v[0] for k, v in known_events(announced, kind).items() if now < k[0] <= soon}
        listed = {(pd.Timestamp(d), c): v[kind] for c, d, v in rows if v[kind] != 0 and now < pd.Timestamp(d) <= soon}
        wrong = [f'{c} {d.date()}' for d, c in known.keys() | listed.keys()
                 if (d, c) not in known or listed.get((d, c)) is None or abs(known[d, c] - listed[d, c]) > TOLERANCE[kind]]
        print(f'{market} {kind} 未來 {SOON_DAYS} 天：正式公告 {len(known)} 筆、預告表 {len(listed)} 筆，不一致 {len(wrong)} 筆 {wrong[:5]}')
        if len(wrong) > 2:
            problems.append(f'{market} 除權息兩邊不一致：{"、".join(wrong[:5])}')
    return problems


def weekly_check(getter, today):
    """兩個來源各自檢查；舊站讀不到也要說出來，但不可怪到預告表。"""
    from sync_market import MOPS, announcement_rows
    from .financial_fallback import remember_dead_hosts
    getter, problems, day = remember_dead_hosts(getter), [], today.isoformat()
    for market in URLS:
        rows, year = [], today.year - 1911
        try:
            for y in ([year - 1, year] if today.month < 7 else [year]):
                body = getter(MOPS + 't108sb27', {'step': '1', 'firstin': 'true', 'off': '1', 'TYPEK': market, 'year': str(y),
                                                  'month': '', 'b_date': '', 'e_date': '', 'type': '1'}, post=True)
                rows += announcement_rows(body, day, minimum=0 if today.month < 7 and y == year else 200)
        except (requests.RequestException, ValueError, ImportError, SyntaxError) as error:
            problems.append(f'{market} 除權息公告（舊站）讀不到（{type(error).__name__}）')
            rows = None
        try:
            problems += compare(getter, day, market, rows) if rows is not None else read(market, getter, day) and []
        except ValueError as error:
            problems.append(str(error))
    return problems


if __name__ == '__main__':
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from v5_engine.official_sources import fetch
    found = weekly_check(fetch, dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date())
    if found:
        raise SystemExit('::error::' + '；'.join(found))
