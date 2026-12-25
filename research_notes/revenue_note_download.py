# -*- coding: utf-8 -*-
"""月營收彙總表的公司備註（增減原因；研究用，只存本機 local_db/revenue_note.sqlite3，不進 repo、不影響正式流程）。

來源：公開資訊觀測站 t21sc03 靜態報表（上市／上櫃，_0 本國、_1 外國公司），2013 年起才有備註。間隔 3 秒、可中斷續跑。
  python research_notes/revenue_note_download.py 2013-01 2018-12
"""
import re
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

import pandas as pd

DB = Path(__file__).resolve().parents[1] / 'local_db' / 'revenue_note.sqlite3'
URL = 'https://mopsov.twse.com.tw/nas/t21/{}/t21sc03_{}_{}_{}.html'


def rows(html):
    for r in re.findall(r'<tr[^>]*>(.*?)</tr>', html, flags=re.S | re.I):
        t = [re.sub(r'<[^>]+>|&nbsp;', '', z).strip() for z in re.findall(r'<td[^>]*>(.*?)(?=<td|</td>|$)', r, flags=re.S | re.I)]
        if len(t) == 11 and re.fullmatch(r'\d{4}', t[0]):
            yield t


if __name__ == '__main__':
    c = sqlite3.connect(DB)
    c.executescript('create table if not exists n(code,month,market,rev real,yoy real,note,primary key(code,month));'
                    'create table if not exists done(month,market,kind,rows int,primary key(month,market,kind));')
    num = lambda x: float(x.replace(',', '')) if re.fullmatch(r'-?[\d,]*\.?\d+', x) else None
    for m in pd.period_range(sys.argv[1], sys.argv[2], freq='M'):
        for market in ('sii', 'otc'):
            for kind in (0, 1):
                if c.execute('select 1 from done where month=? and market=? and kind=?', (str(m), market, kind)).fetchone():
                    continue
                for k in range(4):
                    try:
                        req = urllib.request.Request(URL.format(market, m.year - 1911, m.month, kind), headers={'User-Agent': 'Mozilla/5.0'})
                        html = urllib.request.urlopen(req, timeout=60).read().decode('cp950', 'replace')
                        break
                    except OSError as e:
                        print('重試', m, market, kind, repr(e)[:80], flush=True)
                        time.sleep(60 * (k + 1))
                else:
                    raise SystemExit('連續失敗，停止')
                R = list(rows(html))
                c.executemany('insert or replace into n values(?,?,?,?,?,?)', [(t[0], str(m), market, num(t[2]), num(t[6]), t[10]) for t in R])
                c.execute('insert into done values(?,?,?,?)', (str(m), market, kind, len(R)))
                c.commit()
                if not R:
                    print('空表', m, market, kind, flush=True)
                time.sleep(3)
    print('完成', c.execute("select count(*),sum(note not in ('','-')) from n").fetchone())
