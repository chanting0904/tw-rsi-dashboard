"""Official disposal announcements: flag stocks whose orders need full prepayment (全額預收)."""
import datetime as dt
import json
import re

TWSE_URL = 'https://www.twse.com.tw/rwd/zh/announcement/punish'
TPEX_URL = 'https://www.tpex.org.tw/www/zh-tw/bulletin/disposal'
LABEL = '第二次處置（全額預收）'


def roc_date(text):
    y, m, d = map(int, re.findall(r'\d+', text)[:3])
    return dt.date(y + 1911 if y < 1911 else y, m, d).isoformat()


def full_prepay(content):
    """第一次處置只對單筆 10 張／累計 30 張預收，零股不受影響；其餘「收取全部」即全額預收。
    單純的全額交割股不標示：兩家交易所都規定盤後零股不預收款券，只有處置才要。
    上市全額交割股被處置時公告不寫「收取全部」，而是引用處置要點第六條：第三項＝再次處置（全額預收），第二項＝第一次處置。"""
    text = re.sub(r'\s+', '', str(content))
    return ('收取全部' in text and '單筆' not in text) or '二十分鐘' in text or '20分鐘' in text or '第六條第三項' in text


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
