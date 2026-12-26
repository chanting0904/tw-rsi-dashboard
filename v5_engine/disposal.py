"""Official disposal announcements: flag stocks whose orders need full prepayment (全額預收)."""
import datetime as dt
import json
import re

TWSE_URL = 'https://www.twse.com.tw/rwd/zh/announcement/punish'
TPEX_URL = 'https://www.tpex.org.tw/www/zh-tw/bulletin/disposal'
LABEL = '第二次處置（全額預收）'
TWSE_ALTERED_URL = 'https://openapi.twse.com.tw/v1/exchangeReport/TWT85U'
TPEX_ALTERED_URL = 'https://www.tpex.org.tw/openapi/v1/tpex_cmode'
ALTERED_LABEL = '全額交割股'


def roc_date(text):
    y, m, d = map(int, re.findall(r'\d+', text)[:3])
    return dt.date(y + 1911 if y < 1911 else y, m, d).isoformat()


def full_prepay(content):
    """第一次處置只對單筆 10 張／累計 30 張預收，零股不受影響；其餘「收取全部」即全額預收。"""
    text = re.sub(r'\s+', '', str(content))
    return ('收取全部' in text and '單筆' not in text) or '二十分鐘' in text or '20分鐘' in text


def parse_rows(rows, code_at, period_at, content_at):
    result = []
    for row in rows:
        code = str(row[code_at]).split('(')[0].strip()
        if not re.fullmatch(r'[1-9]\d{3}', code) or not full_prepay(row[content_at]):
            continue
        parts = re.split(r'[~～]', str(row[period_at]))
        if len(parts) != 2:
            # 全額預收卻讀不出期間時不可默默略過，否則網頁會顯示「已核對」卻沒標示；改由呼叫端標示「未核對」。
            raise ValueError('處置期間格式無法解析：' + code + ' ' + str(row[period_at]))
        result.append({'code': code, 'start': roc_date(parts[0]), 'end': roc_date(parts[1])})
    return result


def active_prepay(entries, day):
    """報價日 day 之後（下一個交易日起）仍在全額預收期間的股票：{code: {label,start,end}}。"""
    result = {}
    for e in entries:
        if e['end'] > day:
            old = result.get(e['code'])
            if old is None or e['end'] > old['end']:
                result[e['code']] = {'label': LABEL, 'start': e['start'], 'end': e['end']}
    return result


def fetch_altered(getter=None):
    """變更交易方法（全額交割）與管理股票：不論有沒有處置，下單都要先付全額，直到交易所公告恢復為止。"""
    if getter is None:
        from .official_sources import fetch
        getter = lambda url, params: json.loads(fetch(url, params))
    twse, tpex = getter(TWSE_ALTERED_URL, {}), getter(TPEX_ALTERED_URL, {})
    if not isinstance(twse, list) or not twse or 'Code' not in twse[0]:
        raise ValueError('TWSE altered-trading list unreadable')
    if not isinstance(tpex, list) or not tpex or 'AlteredTrading' not in tpex[0]:
        raise ValueError('TPEx altered-trading list unreadable')
    yes = lambda row, key: str(row.get(key, '')).strip() in ('Y', 'Ｙ')
    codes = [str(r['Code']).strip() for r in twse]
    codes += [str(r['SecuritiesCompanyCode']).strip() for r in tpex if yes(r, 'AlteredTrading') or yes(r, 'ManagedStock')]
    return {c: {'label': ALTERED_LABEL, 'start': '', 'end': '9999-12-31'} for c in codes if re.fullmatch(r'[1-9]\d{3}', c)}


def fetch_prepay(day, getter=None):
    """day 為報價日 YYYY-MM-DD。抓最近 30 天公告。失敗時拋例外，由呼叫端決定是否略過。"""
    if getter is None:
        from .official_sources import fetch
        getter = lambda url, params: json.loads(fetch(url, params))
    end = dt.date.fromisoformat(day)
    start = end - dt.timedelta(days=30)
    twse = getter(TWSE_URL, {'startDate': start.strftime('%Y%m%d'), 'endDate': end.strftime('%Y%m%d'), 'response': 'json'})
    if str(twse.get('stat', '')).lower() != 'ok':
        raise ValueError('TWSE disposal response not ok')
    tpex = getter(TPEX_URL, {'startDate': start.strftime('%Y/%m/%d'), 'endDate': end.strftime('%Y/%m/%d'), 'response': 'json'})
    if str(tpex.get('stat', '')).lower() != 'ok':
        raise ValueError('TPEx disposal response not ok')
    entries = parse_rows(twse.get('data', []), 2, 6, 8) + parse_rows(tpex['tables'][0].get('data', []), 2, 5, 8)
    return active_prepay(entries, day)
