# -*- coding: utf-8 -*-
"""V6 離停用警戒線多遠（研究用，2027-02-02 複審更新用，不影響正式計畫）。

警戒線（2026-12-19 訂，不改）：黃線＝回撤 35%，檢查資料與規則；
紅線＝回撤 45%，或自實盤起點（2026-10-01 收盤）滿 2 年累計仍輸 0050 含息，暫停加碼並複審。
V6 用影子紀錄同一支引擎，五個調倉日各跑一次。
0050 含息：本機資料庫的還原價（到 2026-10-22），之後用證交所每日收盤接上，
除息日用證交所「除權除息計算結果表」的 前收盤÷參考價 還原；資料不完整就停止，不出表。
約需 2～3 分鐘，會連線證交所。
  python research_notes/warning_line.py 2027-02-01      出表
  python research_notes/warning_line.py etf 2026-10-02 2027-02-01   只印 0050 含息累計報酬（複審主表用）
  python research_notes/warning_line.py check           用 2025-07 起的已知除息驗證還原方法
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'research_notes')]

os.chdir(ROOT)

import numpy as np
import pandas as pd

START = pd.Timestamp('2026-10-01')
YELLOW, RED = 35, 45


def fetch(path, **params):
    url = 'https://www.twse.com.tw/exchangeReport/' + path + '?' + urllib.parse.urlencode({'response': 'json', **params})
    for attempt in range(3):
        time.sleep(3)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=30) as r:
                body = json.loads(r.read().decode('utf-8'))
            if body.get('stat') == 'OK':
                return body
        except (OSError, ValueError):
            pass
    raise SystemExit('證交所資料抓不到，不出表：' + url)


def roc(text):
    y, m, d = (int(x) for x in text.replace('年', '/').replace('月', '/').replace('日', '').split('/'))
    return pd.Timestamp(y + 1911, m, d)


def closes(first, last):
    out = {}
    for month in pd.period_range(first, last, freq='M'):
        body = fetch('STOCK_DAY', date=month.strftime('%Y%m') + '01', stockNo='0050')
        k = body['fields'].index('收盤價')
        for row in body['data']:
            out[roc(row[0])] = float(row[k].replace(',', ''))
    s = pd.Series(out).sort_index()
    return s[(s.index >= first) & (s.index <= last)]


def ex_days(first, last):
    """{除息日: 前收盤 ÷ 參考價}"""
    body = fetch('TWT49U', startDate=first.strftime('%Y%m%d'), endDate=last.strftime('%Y%m%d'))
    f = body['fields']
    day, code = f.index('資料日期'), f.index('股票代號')
    before, reference = f.index('除權息前收盤價'), f.index('除權息參考價')
    num = lambda x: float(x.replace(',', ''))
    return {roc(r[day]): num(r[before]) / num(r[reference]) for r in body['data'] if r[code].strip() == '0050'}


def extend(base, last, days):
    """把含息序列從 base 最後一天接到 last；days 是這段應有的交易日。"""
    begin = base.index[-1]
    raw = closes(begin, last)
    factor = ex_days(begin + pd.Timedelta(days=1), last)
    missing = [str(d.date()) for d in days if begin <= d <= last and d not in raw.index]
    if missing or raw.index[0] != begin or raw.index[-1] != last:
        raise SystemExit(f'0050 缺交易日，不出表：{missing or [str(raw.index[0].date()), str(raw.index[-1].date())]}')
    if any(d not in raw.index for d in factor):
        raise SystemExit('0050 除息日不在行情裡，不出表')
    ratio = raw / raw.shift() * pd.Series({d: factor.get(d, 1.0) for d in raw.index})
    if (ratio.dropna() - 1).abs().max() > .11:
        raise SystemExit('0050 單日漲跌超過 11%，可能有拆分或漏掉除息，不出表')
    return pd.concat([base, base.iloc[-1] * ratio.iloc[1:].cumprod()]), factor


def load_base():
    from v5_engine.market_store import MarketStore
    a = pd.DataFrame(MarketStore('.').get('etl:adj_close'))
    a.index, a.columns = pd.to_datetime(a.index), a.columns.astype(str)
    return a['0050'].dropna().astype(float)


def run_day(weekday, target):
    import shadow_revenue as SH
    import v5_engine.market as M
    from v5_engine.config import StrategyConfig
    _, SIM = SH.patch_engine()
    nav = SIM.run_reference(M.load_market(StrategyConfig(), '.'), weekday, 'close', record=False)['nav']
    nav = nav.set_index('date')['nav'] if 'date' in nav.columns else nav['nav']
    nav.index = pd.to_datetime(nav.index)
    nav.astype(float).to_csv(target)


def v6(end):
    from v5_engine.market_store import MarketStore
    last = pd.to_datetime(MarketStore('.').get('price:收盤價').index[-1])
    if last < end:
        raise SystemExit(f'本機行情只到 {last.date()}，不到 {end.date()}；先更新 local_db')
    out = {}
    with tempfile.TemporaryDirectory() as folder:
        for group in ((1, 2), (3, 4), (5,)):   # 一次兩個，避免記憶體不足
            jobs = [(w, subprocess.Popen([sys.executable, '-X', 'utf8', '-W', 'ignore', __file__, 'day', str(w), f'{folder}/{w}.csv'],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)) for w in group]
            errors = [(w, p.communicate()[1].decode('utf-8', 'replace')[-500:], p.returncode) for w, p in jobs]
            if any(e[2] for e in errors):
                raise SystemExit(f'V6 回測失敗：{errors}')
        for w in range(1, 6):
            out[w] = pd.read_csv(f'{folder}/{w}.csv', index_col=0, parse_dates=True).iloc[:, 0]
    if any(end not in s.index for s in out.values()):
        raise SystemExit(f'{end.date()} 不是交易日或回測沒有跑到，不出表')
    return pd.DataFrame(out)[:end]


def main(end):
    nav = v6(end)
    etf, factor = extend(load_base(), end, nav.index)
    etf = etf.reindex(nav.index).ffill()
    print(f'資料至 {end.date()}；0050 這段除息日：{[str(d.date()) for d in factor] or "無"}\n')
    print('| 累計報酬 | V6 五日平均 | V6 週五 | 0050 含息 | 五日差 | 週五差 |\n|---|---|---|---|---|---|')
    spans = [('實盤起點 10/1 收盤起', START)] + [(f'{y} 年底起', pd.Timestamp(f'{y}-12-31')) for y in range(2025, end.year)]
    spans += [(f'往回 {n} 年', end - pd.DateOffset(years=n)) for n in (1, 2, 3, 5)]
    for name, day in spans:
        gain = lambda s: (s.iloc[-1] / s[:day].iloc[-1] - 1) * 100
        five, friday, market = np.mean([gain(nav[w]) for w in nav]), gain(nav[5]), gain(etf)
        print(f'| {name} | {five:+.1f}% | {friday:+.1f}% | {market:+.1f}% | {five - market:+.1f} | {friday - market:+.1f} |')
    print('\n| 回撤 | 目前 | 2026 年起最深（日期） | 離黃線 35% | 離紅線 45% |\n|---|---|---|---|---|')
    worst = 0
    for name, s in [(f'V6 週{"一二三四五"[w - 1]}', nav[w]) for w in nav] + [('0050', etf)]:
        d = (s / s.cummax() - 1) * 100
        low = d['2026':].min()
        if name != '0050':
            worst = min(worst, d['2026-10-01':].min())
        print(f'| {name} | {d.iloc[-1]:.1f}% | {low:.1f}%（{d["2026":].idxmin().date()}） | {YELLOW + d.iloc[-1]:.1f} 點 | {RED + d.iloc[-1]:.1f} 點 |')
    two_years = end >= START + pd.DateOffset(years=2)
    behind = [w for w in nav if nav[w].iloc[-1] / nav[w][:START].iloc[-1] < etf.iloc[-1] / etf[:START].iloc[-1]]
    red = worst <= -RED or (two_years and bool(behind))
    print(f'\n實盤起點以來最深回撤 {worst:.1f}%。' + ('⚠ 碰到紅線' if red else '⚠ 碰到黃線' if worst <= -YELLOW else '沒有碰到黃線或紅線') + '。')
    if not two_years:
        print('「滿 2 年仍輸 0050」最早 2028-10-01 才能判定。')


def period_gain(series, start, end):
    """start 收盤到 end 收盤的報酬（%）；任一天沒有收盤就停止，不拿前一天代替。"""
    if start not in series.index or end not in series.index or start >= end:
        raise SystemExit(f'0050 沒有 {start.date()} 或 {end.date()} 的收盤，不出表')
    return (series[end] / series[start] - 1) * 100


def etf(start, end):
    from v5_engine.market_store import MarketStore
    days = pd.DatetimeIndex(pd.to_datetime(MarketStore('.').get('price:收盤價').index))
    if days[-1] < end:
        raise SystemExit(f'本機行情只到 {days[-1].date()}，不到 {end.date()}；先更新 local_db')
    base = load_base()[:end]
    series, factor = extend(base, end, days) if base.index[-1] < end else (base, {})
    print(f'0050 含息 {period_gain(series, start, end):+.4f}%｜{base.index[-1].date()} 之後的除息日：{"、".join(str(d.date()) for d in factor if d > start) or "無"}')


def check():
    base = load_base()
    past = base[:'2025-07-01']
    got, factor = extend(past, base.index[-1], base.index)
    gap = (got / base.reindex(got.index) - 1).abs()[past.index[-1]:].max() * 100
    print('除息日', {str(d.date()): round(v, 5) for d, v in factor.items()}, f'\n與原還原序列最大差 {gap:.3f}%', '通過' if gap <= .1 else '不通過')


if __name__ == '__main__':
    if sys.argv[1] == 'day':
        run_day(int(sys.argv[2]), sys.argv[3])
    elif sys.argv[1] == 'etf':
        etf(pd.Timestamp(sys.argv[2]), pd.Timestamp(sys.argv[3]))
    elif sys.argv[1] == 'check':
        check()
    else:
        main(pd.Timestamp(sys.argv[1]))
