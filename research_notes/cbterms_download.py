# -*- coding: utf-8 -*-
"""可轉債每日轉換條件（研究用，只存本機 local_db/cbterms.sqlite3，不影響正式流程）。
來源：櫃買中心「轉換公司債資訊看板」逐日 CSV（約 2016 年底起）。日期取自 cbtrade.sqlite3，可中斷續跑。
  python research_notes/cbterms_download.py 2016-09-01 2018-12-31"""
import csv, datetime as dt, re, sqlite3, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
DB = Path(__file__).resolve().parents[1] / 'local_db'
U = 'https://www.tpex.org.tw/storage/bond_zone/tradeinfo/cb/{0:%Y}/{0:%Y%m}/RSdrs001.{0:%Y%m%d}-C.csv'
def get(day):
    d = dt.date.fromisoformat(day)
    for k in range(4):
        try:
            t = urllib.request.urlopen(urllib.request.Request(U.format(d), headers={'User-Agent': 'Mozilla/5.0'}), timeout=40).read().decode('cp950', 'replace'); break
        except urllib.error.HTTPError as e:
            if e.code in (403, 429): raise
            if e.code == 404: t = ''; break
        except OSError: pass
        time.sleep(5 * (k + 1))
    else: raise RuntimeError(day + ' 抓取失敗')
    time.sleep(1); out = []
    if t.startswith('TITLE'):
        y, m, q = map(int, re.search(r'日期:\s*(\d+)年(\d+)月(\d+)日', t).groups()); assert (y + 1911, m, q) == (d.year, d.month, d.day), day
        for r in csv.reader(t.splitlines()):
            if r and r[0] == 'BODY': v = [x.strip() for x in r[1:]]; out.append((day, v[0], v[2], v[3], v[4], v[5], float(v[6].replace(',', '') or 0), v[7], v[14], v[19], v[20], float(v[18].replace(',', '') or 0)))
    return day, out
if __name__ == '__main__':
    c = sqlite3.connect(DB / 'cbterms.sqlite3'); c.executescript('create table if not exists t(date,bond,cs,ce,ss,se,k,keff,off,hs,he,und,primary key(date,bond)); create table if not exists done(date primary key,rows);')
    have = {x[0] for x in c.execute('select date from done')}; days = [x[0] for x in sqlite3.connect(DB / 'cbtrade.sqlite3').execute('select date from done where date between ? and ? order by date', sys.argv[1:3]) if x[0] not in have]
    with ThreadPoolExecutor(4) as ex:
        for day, o in ex.map(get, days): c.executemany('insert or replace into t values(?,?,?,?,?,?,?,?,?,?,?,?)', o); c.execute('insert or replace into done values(?,?)', (day, len(o))); c.commit()
    print('完成', c.execute('select count(*),sum(rows>0),min(case when rows>0 then date end),max(date) from done').fetchone())
