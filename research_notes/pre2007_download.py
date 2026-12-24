"""研究用：下載 2004～2007 上半年上市行情與月營收（全新驗證樣本）。只寫 local_db，不進正式資料庫。

python research_notes/pre2007_download.py price   → local_db/pre2007_price.csv
python research_notes/pre2007_download.py revenue → local_db/pre2007_revenue.csv
可中斷續抓。
"""
import csv, sys, time
from pathlib import Path
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'research_notes')]
SATURDAYS = ('20061014', '20070303', '20070414', '20070623')  # 補班日也開盤，由前後參考價接不上找出
URL = 'https://www.twse.com.tw/exchangeReport/MI_INDEX?response=json&date={}&type=ALLBUT0999'


def num(x):
    x = x.replace(',', '').strip()
    try:
        return float(x)
    except ValueError:
        return ''


def price():
    out = ROOT / 'local_db/pre2007_price.csv'
    log = ROOT / 'local_db/pre2007_price_done.txt'
    done = set(log.read_text().split()) if log.exists() else set()
    s = requests.Session()
    s.headers['User-Agent'] = 'Mozilla/5.0'
    for d in [*pd.bdate_range('2004-02-11', '2007-07-06').strftime('%Y%m%d'), *SATURDAYS]:
        if d in done:
            continue
        for k in range(6):
            time.sleep(2.5 + 30 * k)
            try:
                j = s.get(URL.format(d), timeout=30).json()
                if j.get('stat') == 'OK' or '沒有符合' in j.get('stat', ''):
                    break
                print('重試', d, j.get('stat'), flush=True)
            except Exception as e:  # noqa: BLE001
                print('重試', d, type(e).__name__, flush=True)
        else:
            raise SystemExit(f'{d} 連續失敗')
        rows = []
        for t in j.get('tables') or []:
            if t and '每日收盤行情' in t.get('title', ''):
                assert t['fields'][0] == '證券代號' and t['fields'][8] == '收盤價' and t['fields'][10] == '漲跌價差'
                for r in t['data']:
                    c = r[0].strip()
                    if len(c) == 4 and c.isdigit() and c >= '1101':
                        g = 'X' if 'X' in r[9] else '-' if '>-<' in r[9] else '+' if '>+<' in r[9] else ''
                        rows.append([d, c] + [num(r[i]) for i in (2, 4, 5, 6, 7, 8)] + [g, num(r[10])])
        with out.open('a', newline='', encoding='utf-8') as f:
            csv.writer(f).writerows(rows)
        with log.open('a') as f:
            f.write(d + '\n')
        if d.endswith('01') or len(done) == 0 and d < '20040220':
            print(d, len(rows), flush=True)
    print('完成', flush=True)


def revenue():
    import monthly_revenue as MR
    from pre2013_revenue import old_fetch
    out = ROOT / 'local_db/pre2007_revenue.csv'
    s = MR.session()
    recs = []
    for p in pd.period_range('2003-07', '2007-05', freq='M'):
        time.sleep(3)
        rows = old_fetch('sii', p.year, p.month, s)
        print(p, len(rows), flush=True)
        if len(rows) < 500:
            raise SystemExit(f'{p} 只有 {len(rows)} 筆')
        recs += [dict(ym=str(p), code=c, revenue=v[1], available=MR.deadline(p.year, p.month).isoformat())
                 for c, v in rows.items()]
    pd.DataFrame(recs).to_csv(out, index=False, encoding='utf-8')
    print('完成', len(recs), flush=True)


if __name__ == '__main__':
    {'price': price, 'revenue': revenue}[sys.argv[1]]()
