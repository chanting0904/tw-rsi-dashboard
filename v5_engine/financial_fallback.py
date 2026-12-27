"""季財報第二來源：舊版公開資訊觀測站讀不到時，改用證交所／櫃買開放資料（損益表、資產負債表彙總）。

開放資料只有「最新一季」、每天重新出表（櫃買常晚一天），欄位名稱與觀測站相同（金額同為仟元、損益同為累計）。
每個產業別是一個獨立檔案。季別不符、太久沒更新、少一類公司、欄位改名或家數不足時一律視為讀不到，不可拿來補。
"""
import csv
import datetime as dt
import io
import json
import re
from urllib.parse import urlsplit

import pandas as pd
import requests

from .official_sources import date_string, financial_tables, financial_value

CATEGORIES = ('ci', 'basi', 'bd', 'fh', 'ins', 'mim')     # 一般、銀行、證券、金控、保險、異業
EXPECTED = {'sii': CATEGORIES, 'otc': ('ci', 'bd')}       # 平常就有公司的類別
TABLES = {'income': 't187ap06', 'balance': 't187ap07'}
NEEDED = {'income': ('profit',), 'balance': ('equity', 'capital')}
MAX_AGE_DAYS = 7          # 出表日期超過 7 天視為已停止更新
MIN_COVERAGE = .95        # 期限已過的公司至少要有 95% 在表內
UNREADABLE = (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, csv.Error, OverflowError, RecursionError)
PREFIX = 'opendata:'
KEPT = ':已存'
DAY = '資料日'            # 逐家記錄出表日，合併時才不會用舊的蓋掉新的


class OtherQuarter(Exception):
    def __init__(self, market, period):
        super().__init__(f'{market} 開放資料目前是 {period[0]}Q{period[1]}')
        self.period = period


class NotYet(OtherQuarter):
    """開放資料還停在更早的一季：這一季尚未公布。"""


class MovedOn(OtherQuarter):
    """開放資料已換到更新的一季。"""


def urls(market, kind, category):
    table, letter = TABLES[kind], {'sii': 'L', 'otc': 'O'}[market]
    first = (f'https://openapi.twse.com.tw/v1/opendata/{table}_L_{category}' if market == 'sii'
             else f'https://www.tpex.org.tw/openapi/v1/mopsfin_{table}_O_{category}')
    return first, f'https://mopsfin.twse.com.tw/opendata/{table}_{letter}_{category}.csv'


def parse(body):
    """JSON 或 CSV → [((年, 季), 出表日, 資料列)]。沒有公司的產業別，官方會給一列空白，略過。"""
    text = body.decode('utf-8-sig').strip()
    items = json.loads(text) if text[:1] == '[' else list(csv.DictReader(io.StringIO(text), strict=True))
    if not items or not all(isinstance(item, dict) for item in items):
        raise ValueError('開放資料格式錯誤')
    if not any(name in items[0] for name in ('公司代號', 'SecuritiesCompanyCode')):
        raise ValueError('開放資料沒有公司代號欄位')

    def pick(item, *names):
        return next((str(item[n]).strip() for n in names if item.get(n) not in (None, '')), '')
    rows = []
    for item in items:
        code = pick(item, '公司代號', 'SecuritiesCompanyCode')
        if not re.fullmatch(r'[1-9]\d{3}', code):
            continue
        period = int(pick(item, '年度', 'Year')) + 1911, int(pick(item, '季別', 'Season'))
        made = dt.date.fromisoformat(date_string(pick(item, '出表日期', 'Date')))
        if not (made.year - 2 <= period[0] <= made.year and 1 <= period[1] <= 4):
            raise ValueError(f'開放資料的年季不合理：{period}')
        row = {re.sub(r'\s+', '', k): v for k, v in item.items() if k}
        rows.append((period, made, dict(row, 公司代號=code)))
    return rows


def checked(rows, kind, category, year, quarter, today, blank_ok=False):
    """單一產業別的檢查；不合格就換下一個網址。"""
    if not rows:
        if category == 'ci' and not blank_ok:
            raise ValueError('一般業沒有任何公司')
        return
    made = max(day for _, day, _ in rows)
    if not 0 <= (today - made).days <= MAX_AGE_DAYS:
        raise ValueError(f'出表日期 {made} 不是最近 {MAX_AGE_DAYS} 天')
    wanted = [row for period, _, row in rows if period == (year, quarter)]
    readable = sum(all(financial_value(row, name) is not None for name in NEEDED[kind]) for row in wanted)
    if readable < .95 * len(wanted):
        raise ValueError('多數讀不到數字，官方欄位可能改名')


def last_deadline(year, quarter, holidays, category=None):
    """這一季所有公司最晚的公告期限（金融、KY 半年報到 8/31），遇休市順延。一般業與異業的檔案，半年報 8/14 就要有。"""
    from publish_gate import is_trading
    month, day = {1: (5, 15), 2: (8, 14) if category in ('ci', 'mim') else (8, 31), 3: (11, 14), 4: (3, 31)}[quarter]
    date = dt.date(year + (quarter == 4), month, day)
    while not is_trading(date, holidays):
        date += dt.timedelta(days=1)
    return date


def remember_dead_hosts(getter):
    """同一次執行裡，連續兩次連不上的主機不再重複等待；偶爾一次逾時不算。"""
    failed, dead = {}, {}

    def get(url, params=None, *, post=False):
        host = urlsplit(url).netloc
        if host in dead:
            raise requests.ConnectionError(f'{host} 先前已連不上（{dead[host]}）')
        try:
            body = getter(url, params, post=post)
        except (requests.ConnectionError, requests.Timeout) as error:
            if re.search('_O_(basi|fh|ins|mim)', url):      # 上櫃沒有這幾類公司，讀不到不影響，不算主機連不上
                raise
            failed[host] = failed.get(host, 0) + 1
            if failed[host] >= 2:
                dead[host] = type(error).__name__
            raise
        failed[host] = 0
        return body
    return get


def quarter_after(year, quarter):
    return (year + 1, 1) if quarter == 4 else (year, quarter + 1)


def read(market, kind, year, quarter, getter, today, holidays, complete=False):
    """回傳（指定季別 {代號: 列}, 資料日, 一般業網址, 已換到更新一季的類別）。
    每一類都問兩個網址：同一家公司以出表日較新的為準；兩個都不合格就失敗，避免少一整類公司。
    complete：本機已有期限後的完整資料；這時沒有公司的類別視為已換季。"""
    found, days, used, missing, moved = {}, [], None, [], []
    for category in CATEGORIES:
        final = last_deadline(year, quarter, holidays, category)
        good, errors = [], []
        for url in urls(market, kind, category):
            try:
                rows = parse(getter(url, None, post=False))
                checked(rows, kind, category, year, quarter, today, complete)
                good.append((max((day for _, day, _ in rows), default=dt.date.min), url, rows))
            except UNREADABLE as error:
                errors.append(f'{type(error).__name__} {error}'[:60])
        if not good:
            if category not in EXPECTED[market]:      # 平常就沒有公司的類別，讀不到不影響；真的少公司由家數檢查擋下
                continue
            raise ValueError(f'{market} {kind} {category} 開放資料不能用（{"；".join(errors)}）')
        mine = {}
        for made, url, rows in sorted(good, key=lambda x: x[0]):         # 較新的後寫入，蓋掉較舊的
            wanted = {row['公司代號']: dict(row, **{DAY: str(made)}) for period, _, row in rows if period == (year, quarter)}
            if wanted:
                mine.update(wanted)
                day, used = made, url if category == 'ci' else used
        newest = max((period for _, _, rows in good for period, _, _ in rows), default=None)
        if category == 'ci' and not mine:
            if newest is None:
                raise MovedOn(market, quarter_after(year, quarter))
            raise (MovedOn if newest > (year, quarter) else NotYet)(market, newest)
        if mine:
            # 期限當天起還拿著期限前出的表，那一類一定不齊；只容許晚一兩天出表。
            # 一般業的檔案裡還有半年報 8/31 才到期的 KY 公司，所以兩個期限都要看。
            if (category in EXPECTED[market] and not complete and (today - day).days > 2
                    and any(day <= date <= today for date in (final, last_deadline(year, quarter, holidays)))):
                raise ValueError(f'{market} {kind} {category} 開放資料是期限前（{day}）出的表')
            days.append(day)
        elif newest and newest > (year, quarter) or newest is None and complete:
            moved.append(category)
        elif category in EXPECTED[market] and (today > final or today == final and newest and all((today - made).days > 2 for made, _, _ in good)):
            missing.append(category)
        found.update(mine)
    if missing:
        raise ValueError(f'{market} {kind} 開放資料的 {"、".join(missing)} 類沒有 {year}Q{quarter}')
    return found, min(days), used, moved


def merge(saved, saved_day, rows):
    """同一季逐家比較，資料日較新的為準；同一天以已存的優先。"""
    result = dict(rows)
    for row in saved:
        code, day = row['公司代號'], str(row.get(DAY) or saved_day)
        if code not in rows or rows[code][DAY] <= day:
            result[code] = {**row, DAY: day}
    return result


def to_html(rows):
    """存成與觀測站相同形式的表格，之後由同一支 financial_tables 讀取。數字先轉文字，避免大數被四捨五入。"""
    frame = pd.DataFrame(list(rows.values())).astype(object)
    frame = frame.map(lambda v: '--' if v is None or v != v else str(v))
    with pd.option_context('display.max_colwidth', None):
        return frame.to_html(index=False).encode('utf-8')


def saved_rows(body):
    return [{**{k: v for k, v in r.items() if k != 'code'}, '公司代號': r['code']} for r in financial_tables(body)]


def data_day(source, checked_at):
    """已存資料反映到哪一天：開放資料看出表日，舊站看讀取日。"""
    return dt.date.fromisoformat(source[len(PREFIX):][:10] if source.startswith(PREFIX) else checked_at[:10])


def document(market, kind, year, quarter, *, getter, today, holidays, saved=None, saved_day=None, due=(), general=None):
    """回傳 (表格, 存檔用來源, 說明)。
    due：這一季期限已在今天以前、理應有資料的公司，每一組（全部、金融業）都幾乎要在表內；general：一般公司的期限，
    在它之前只有幾家保險公司到期，不核對家數。"""
    # 期限後讀過的已存資料是完整的；官方換到下一季之後，這一季不會再有新資料，可以沿用。
    complete = saved is not None and saved_day > last_deadline(year, quarter, holidays) + dt.timedelta(days=4)
    lacking = f'本機也沒有 {year}Q{quarter} 期限後的完整資料'
    try:
        rows, day, used, moved = read(market, kind, year, quarter, getter, today, holidays, complete)
    except MovedOn as error:
        if complete:
            return saved, f'{PREFIX}{saved_day}{KEPT}', f'已存的完整資料（{saved_day}）'      # 標成備用，舊站恢復後會重讀一次
        raise ValueError(f'{error}，{lacking}') from error
    if moved and not complete:
        raise ValueError(f'{market} 開放資料的 {"、".join(moved)} 類已換到下一季，{lacking}')
    old = saved_rows(saved) if saved is not None else []
    listed = set(rows) | ({r['公司代號'] for r in old} if moved else set())
    for group in due if general is None or today > general else ():
        absent = set(group) - listed
        if len(absent) > max(1, (1 - MIN_COVERAGE) * len(set(group))):
            raise ValueError(f'{market} {year}Q{quarter} 開放資料不齊：期限已過的 {len(set(group))} 家只有 {len(set(group)) - len(absent)} 家')
    combined = merge(old, saved_day, rows)
    body = to_html(combined)
    if len(financial_tables(body)) != len(combined):
        raise ValueError('開放資料轉存後家數不符')
    day = max(day, saved_day) if saved_day else day
    return body, f'{PREFIX}{day}:{used}', f'開放資料（{day} 出表 {len(rows)} 家，合併已存後 {len(combined)} 家）'


def compare(getter, today, holidays):
    """每週檢查：兩個來源都讀得到，而且同一季的淨利、權益、股本一致。只比對，不寫入。"""
    from sync_market import MOPS, financial_effective_date, latest_quarter
    problems, getter = [], remember_dead_hosts(getter)

    def old_site(market, kind, year, quarter):
        page = 't163sb04' if kind == 'income' else 't163sb05'
        body = getter(MOPS + page, {'step': '1', 'firstin': '1', 'off': '1', 'isQuery': 'Y', 'TYPEK': market,
                                    'year': str(year - 1911), 'season': f'{quarter:02d}'}, post=True)
        return {r['code']: r for r in financial_tables(body)}
    for market in ('sii', 'otc'):
        for kind in TABLES:
            year, quarter = latest_quarter(today)
            label, old, rows = f'{market} {year}Q{quarter} {kind}', None, None
            pending = today <= financial_effective_date({}, year, quarter, holidays)
            try:
                old = old_site(market, kind, year, quarter)
            except (requests.RequestException, ValueError) as error:
                if not pending or isinstance(error, requests.RequestException):      # 期限前沒有資料正常，連不上不正常
                    problems.append(f'{label} 舊站讀不到（{type(error).__name__}）')
            try:
                try:
                    rows, made, *_ = read(market, kind, year, quarter, getter, today, holidays)
                except MovedOn as error:          # 開放資料已換季：改比對那一季，不可空過
                    year, quarter = error.period
                    label = f'{market} {year}Q{quarter} {kind}'
                    try:
                        old = old_site(market, kind, year, quarter)
                    except (requests.RequestException, ValueError) as failed:
                        old = None
                        print(label, f'舊站讀不到（{type(failed).__name__}）')
                        if not problems or '舊站讀不到' not in problems[-1]:
                            problems.append(f'{label} 舊站讀不到（{type(failed).__name__}）')
                    rows, made, *_ = read(market, kind, year, quarter, getter, today, holidays)
            except NotYet as error:
                print(label, error)
                if not pending:
                    problems.append(f'{label} 期限已過，{error}')
            except (requests.RequestException, ValueError) as error:
                problems.append(f'{label} 第二來源不能用：{error}')
            if old is None or rows is None:
                continue
            both = [c for c in rows if c in old]
            wrong = [c for c in both if any(financial_value(rows[c], n) != financial_value(old[c], n) for n in NEEDED[kind])]
            print(f'{label}：開放資料 {len(rows)} 家（{made} 出表）、舊站 {len(old)} 家，數字不同 {len(wrong)} 家 {wrong[:5]}')
            apart = len(set(rows) ^ set(old))
            complete = today > last_deadline(year, quarter, holidays) + dt.timedelta(days=1)
            if len(wrong) > max(10, .01 * len(old)) or apart > 10 and (complete or len(both) < .5 * max(len(rows), len(old))):
                problems.append(f'{label} 兩邊差太多（數字不同 {len(wrong)} 家、只在一邊 {apart} 家）')
    return problems


if __name__ == '__main__':
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from publish_gate import load_holidays
    from v5_engine.official_sources import fetch
    found = compare(fetch, dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date(), load_holidays())
    if found:
        raise SystemExit('::error::' + '；'.join(found))
