# -*- coding: utf-8 -*-
"""歷史借券成交明細（含費率；研究用，只存本機 local_db/sblfee.sqlite3，不影響正式流程）。
來源：證交所 t13sa710，逐月抓取、可中斷續跑。
  python research_notes/sblfee_download.py 2008-11 2018-12"""
import json, re, sqlite3, sys, time, urllib.request
from pathlib import Path
import pandas as pd
DB = Path(__file__).resolve().parents[1] / 'local_db' / 'sblfee.sqlite3'
U = 'https://www.twse.com.tw/rwd/zh/lending/t13sa710?startDate={:%Y%m%d}&endDate={:%Y%m%d}&stockNo=&tradeType=&response=json'

def get(m):
    for k in range(4):
        try:
            j = json.loads(urllib.request.urlopen(urllib.request.Request(U.format(m.start_time, m.end_time), headers={'User-Agent': 'Mozilla/5.0'}), timeout=90).read())
            if j.get('stat') == 'OK': return j
        except (OSError, ValueError): pass
        time.sleep(15 * (k + 1))
    raise RuntimeError(f'{m} 抓取失敗')

if __name__ == '__main__':
    c = sqlite3.connect(DB)
    c.executescript('create table if not exists fee(date,code,way,qty real,rate real,days int); create table if not exists done(ym primary key,rows int,d0,d1);')
    have = {x[0] for x in c.execute('select ym from done')}
    for m in pd.period_range(sys.argv[1], sys.argv[2], freq='M'):
        if str(m) in have: continue
        j = get(m); assert j['fields'][:5] == ['成交日期', '證券代號名稱', '交易方式', '成交數量(交易單位)', '成交費率'], j['fields']
        o = []
        for r in j['data']:
            y, a, b = map(int, re.match(r'(\d+)年(\d+)月(\d+)日', r[0]).groups())
            o.append((f'{y + 1911}-{a:02d}-{b:02d}', r[1].split()[0], r[2], float(r[3].replace(',', '')), float(r[4]), int(r[7])))
        assert all(x[0][:7] == str(m) for x in o), m
        c.executemany('insert into fee values(?,?,?,?,?,?)', o)
        c.execute('insert into done values(?,?,?,?)', (str(m), len(o), min((x[0] for x in o), default=''), max((x[0] for x in o), default=''))); c.commit(); time.sleep(3)
    print('完成', c.execute('select count(*),sum(rows),min(rows),min(d0),max(d1) from done').fetchone())
