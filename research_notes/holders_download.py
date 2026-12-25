# -*- coding: utf-8 -*-
"""每週保存一份集保戶股權分散表（大戶持股；研究用，只存本機 local_db/holders/，不進 repo、不影響正式流程）。

來源：臺灣集中保管結算所開放資料，官方只提供最新一週，所以要定期存。同一週已存過就略過。
  python research_notes/holders_download.py
"""
import gzip
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / 'local_db' / 'holders'
URL = 'https://opendata.tdcc.com.tw/getOD.ashx?id=1-5'


def log(text):
    with open(OUT / 'log.txt', 'a', encoding='utf-8') as f:
        f.write(f'{datetime.now():%Y-%m-%d %H:%M} {text}\n')


def fetch():
    for k in range(5):
        try:
            req = urllib.request.Request(URL, headers={'User-Agent': 'Mozilla/5.0'})
            return urllib.request.urlopen(req, timeout=120).read()
        except OSError as e:
            log(f'重試 {k + 1}：{e!r}'[:120])
            time.sleep(60 * (k + 1))
    return b''


if __name__ == '__main__':
    OUT.mkdir(parents=True, exist_ok=True)
    raw = fetch()
    rows = [x.split(',') for x in raw.decode('utf-8-sig', 'replace').splitlines()[1:] if x.strip()]
    days, codes = {x[0].strip() for x in rows}, {x[1].strip() for x in rows if len(x) == 6}
    # 日期唯一、檔數與台積電都在，才算完整
    if len(days) != 1 or len(codes) < 3000 or '2330' not in codes or not next(iter(days)).isdigit():
        log(f'資料不完整，未存：{len(raw)} bytes、日期 {sorted(days)[:3]}、{len(codes)} 檔')
        sys.exit(1)
    path = OUT / f'{next(iter(days))}.csv.gz'
    if path.exists():
        log(f'{path.name} 已存過')
        sys.exit(0)
    tmp = path.with_suffix('.tmp')
    tmp.write_bytes(gzip.compress(raw))
    tmp.replace(path)
    log(f'已存 {path.name}，{len(codes)} 檔、{len(rows)} 列')
