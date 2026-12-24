"""研究用：2004～2007 每週最後交易日的上市發行股數與本益比 → local_db/pre2007_weekly.csv（可中斷續抓）。
先跑完 pre2007_download.py price；補其他期間時把交易日（YYYYMMDD）逐一列在後面。"""
import csv, sys, time
from pathlib import Path
import pandas as pd
import requests

DB = Path(__file__).resolve().parents[1] / 'local_db'
OUT = DB / 'pre2007_weekly.csv'
S = requests.Session()
S.headers['User-Agent'] = 'Mozilla/5.0'


def get(url):
    for k in range(6):
        time.sleep(2.5 + 30 * k)
        try:
            j = S.get(url, timeout=40).json()
            if j.get('stat') == 'OK':
                return j
            print('重試', url[-60:], j.get('stat'), flush=True)
        except Exception as e:  # noqa: BLE001
            print('重試', url[-60:], type(e).__name__, flush=True)
    raise SystemExit('連續失敗 ' + url)


def num(x):
    try:
        return float(str(x).replace(',', ''))
    except ValueError:
        return ''


def main():
    d = (pd.Series(sys.argv[1:]) if sys.argv[1:] else
         pd.read_csv(DB / 'pre2007_price.csv', header=None, usecols=[0], dtype=str)[0].drop_duplicates())
    t = pd.to_datetime(d)
    days = d.groupby([t.dt.isocalendar().year.values, t.dt.isocalendar().week.values]).max().sort_values()
    done = set(pd.read_csv(OUT, header=None, usecols=[0], dtype=str)[0]) if OUT.exists() else set()
    for x in days:
        if x in done:
            continue
        q = get(f'https://www.twse.com.tw/fund/MI_QFIIS?response=json&date={x}&selectType=ALLBUT0999')
        i, k = q['fields'].index('證券代號'), q['fields'].index('發行股數')
        sh = {r[i].strip(): num(r[k]) for r in q['data']}
        m = get(f'https://www.twse.com.tw/exchangeReport/MI_INDEX?response=json&date={x}&type=ALLBUT0999')
        tb = next(b for b in m['tables'] if b and '每日收盤行情' in b.get('title', ''))
        i, k = tb['fields'].index('證券代號'), tb['fields'].index('本益比')
        pe = {r[i].strip(): num(r[k]) for r in tb['data']}
        rows = [[x, c, sh.get(c, ''), pe.get(c, '')] for c in sorted(set(sh) | set(pe)) if len(c) == 4 and c.isdigit() and c >= '1101']
        with OUT.open('a', newline='', encoding='utf-8') as f:
            csv.writer(f).writerows(rows)
        print(x, len(rows), flush=True)
    print('完成', len(days), flush=True)


if __name__ == '__main__':
    main()
