# -*- coding: utf-8 -*-
"""各公司現金流量表（年初累計數；研究用，只存本機 local_db/cashflow.sqlite3，不進 repo、不影響正式流程）。

來源：FinMind 公開 API TaiwanStockCashFlowsStatement，逐檔抓取、可中斷續跑。免費額度約每小時 300 次，固定間隔 12.5 秒。
  python research_notes/cashflow_download.py <股票代號清單檔> 2008-01-01 2019-06-30
"""
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / 'local_db' / 'cashflow.sqlite3'
API = 'https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockCashFlowsStatement&data_id={}&start_date={}&end_date={}'


def get(*a):
    for k in range(6):
        try:
            req = urllib.request.Request(API.format(*a), headers={'User-Agent': 'Mozilla/5.0'})
            r = json.loads(urllib.request.urlopen(req, timeout=60).read())
            if r.get('msg') == 'success':
                return r['data']
            print('回覆', a[0], r.get('msg'), flush=True)
        except urllib.error.HTTPError as e:
            print('HTTP', e.code, a[0], flush=True)
            if e.code in (402, 429):      # 額度用完：等額度恢復，不繞過
                time.sleep(1200)
                continue
            if e.code == 403:
                raise SystemExit('來源拒絕，停止')
        except (OSError, ValueError) as e:
            print('重試', a[0], repr(e)[:80], flush=True)
        time.sleep(30 * (k + 1))
    raise SystemExit(f'{a[0]} 連續失敗，停止')


if __name__ == '__main__':
    codes = Path(sys.argv[1]).read_text().split()
    c = sqlite3.connect(DB)
    c.executescript('create table if not exists cf(code,date,type,name,value real,primary key(code,date,type));'
                    'create table if not exists done(code primary key,rows int);')
    have = {x[0] for x in c.execute('select code from done')}
    todo = [x for x in codes if x not in have]
    print('待抓', len(todo), flush=True)
    for i, code in enumerate(todo):
        t = time.time()
        d = get(code, sys.argv[2], sys.argv[3])
        c.executemany('insert or replace into cf values(?,?,?,?,?)', [(code, x['date'], x['type'], x['origin_name'], x['value']) for x in d])
        c.execute('insert or replace into done values(?,?)', (code, len(d)))
        c.commit()
        if i % 100 == 0:
            print(i, code, len(d), flush=True)
        time.sleep(max(0, 12.5 - (time.time() - t)))
    print('完成', c.execute('select count(*),sum(rows),sum(rows=0) from done').fetchone())
