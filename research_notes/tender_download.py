# -*- coding: utf-8 -*-
"""上市櫃公司的政府決標公告（研究用，只存本機 local_db/tender.sqlite3，不進 repo、不影響正式流程）。

來源：政府電子採購網公告，經 pcc-api.openfun.app 公開 API，以統一編號與公司全名各查一次後合併。單線、可中斷續跑。
來源會限流：每次間隔 12 秒，遇 429 依 Retry-After（沒給就 30 分鐘）等待。結果由新到舊排列，從最後一頁往回抓，
整頁都晚於 END 就停，只取研究期間需要的部分。
  python research_notes/tender_download.py <股票代號清單檔>
"""
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
END = 20181231
API = 'https://pcc-api.openfun.app/api/{}?query={}&page={}'


def get(kind, query, page):
    for k in range(12):
        try:
            req = urllib.request.Request(API.format(kind, urllib.parse.quote(query), page), headers={'User-Agent': 'Mozilla/5.0'})
            r = json.loads(urllib.request.urlopen(req, timeout=90).read())
            time.sleep(12)
            return r
        except urllib.error.HTTPError as e:
            print('HTTP', e.code, query, page, flush=True)
            if e.code in (401, 403):
                raise SystemExit('來源拒絕，停止')
            if e.code == 429:
                wait = e.headers.get('Retry-After') or ''
                time.sleep(max(int(wait) if wait.isdigit() else 1800, 60))
                continue
        except (OSError, ValueError) as e:
            print('重試', query, page, repr(e)[:80], flush=True)
        time.sleep(60 * min(k + 1, 10))
    raise SystemExit(f'{query} 連續失敗，停止')


if __name__ == '__main__':
    info = pd.read_feather(ROOT / 'local_db' / 'basic_info.feather').drop_duplicates('stock_id')
    info.index = info.stock_id.astype(str)
    c = sqlite3.connect(ROOT / 'local_db' / 'tender.sqlite3')
    c.executescript('create table if not exists t(code,date int,type,filename,unit,job,title,amount real,win int,winners int,primary key(code,filename));'
                    'create table if not exists done(code primary key,n_id int,n_name int,note);')
    have = {x[0] for x in c.execute('select code from done')}
    todo = [x for x in Path(sys.argv[1]).read_text().split() if x not in have]
    print('待抓', len(todo), flush=True)
    for i, code in enumerate(todo):
        tax = str(info.at[code, '營利事業統一編號']).strip() if code in info.index else ''
        if not tax.isdigit():
            c.execute('insert into done values(?,?,?,?)', (code, 0, 0, '無統編')); c.commit(); continue
        name = str(info.at[code, '公司名稱']).strip()
        n, note = {}, ''
        for kind, query in (('searchbycompanyid', tax), ('searchbycompanyname', name)):
            j = first = get(kind, query, 1)
            n[kind] = j.get('total_records') or 0
            if n[kind] >= 10000:
                note = '超過上限'; continue
            for p in range(j.get('total_pages') or 0, 0, -1):
                if p > 1:
                    j = get(kind, query, p)
                elif (j.get('total_pages') or 0) > 1:
                    j = first
                if j['records'] and min(r['date'] for r in j['records']) > END:
                    break
                for r in j['records']:
                    b = r['brief']; co = b.get('companies') or {}
                    keys = co.get('name_key') or {}
                    # 本公司：名稱相同，或統編對應的投標廠商編號與名稱對應者相同
                    slot = {k.split(':')[1] for k in (co.get('id_key') or {}).get(tax, []) if ':' in k}
                    mine = [x for x, v in keys.items() if x == name or slot & {k.split(':')[1] for k in v if k.startswith('投標廠商:')}]
                    if not mine:
                        continue
                    won = lambda v: any(k.split(':')[-1] == '得標廠商' for k in v)
                    c.execute('insert or replace into t values(?,?,?,?,?,?,?,?,?,?)',
                              (code, r['date'], b['type'], r['filename'], r['unit_id'], r['job_number'], b['title'],
                               r.get('award_amount'), int(any(won(keys[x]) for x in mine)), sum(won(v) for v in keys.values())))
        c.execute('insert into done values(?,?,?,?)', (code, n['searchbycompanyid'], n['searchbycompanyname'], note))
        c.commit()
        if i % 50 == 0:
            print(i, code, n, note, flush=True)
    print('完成', c.execute('select count(*),sum(note!="") from done').fetchone(), c.execute('select count(*),sum(win) from t').fetchone())
