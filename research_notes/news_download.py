# -*- coding: utf-8 -*-
"""當日重大訊息主旨（研究用，只存本機 local_db/news.sqlite3，不進 repo、不影響正式流程）。

來源：公開資訊觀測站「當日重大訊息」，依日期一次查全部公司；每 3 個交易日取 1 天，可中斷續跑。
  python research_notes/news_download.py
欄位：股票代號、查詢日、主旨。不保存內文。查詢日的清單含前一日 17:30 以後的訊息。
"""
import html
import re
import sqlite3
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'local_db' / 'news.sqlite3'
URL = 'https://mopsov.twse.com.tw/mops/web/ajax_t05st02'


def con():
    c = sqlite3.connect(DB, timeout=60)
    c.execute('CREATE TABLE IF NOT EXISTS news(code TEXT, day TEXT, title TEXT)')
    c.execute('CREATE TABLE IF NOT EXISTS done(day TEXT PRIMARY KEY, rows INT)')
    return c


def fetch(day):
    y, m, d = day.split('-')
    body = dict(encodeURIComponent=1, step=1, step00=0, firstin=1, off=1, TYPEK='all', year=int(y) - 1911, month=m, day=d)
    for k in range(5):
        try:
            r = requests.post(URL, headers={'User-Agent': 'Mozilla/5.0'}, data=body, timeout=60)
            r.encoding = 'utf-8'
            if r.status_code == 200 and ('重大訊息之詳細內容' in r.text or '無符合' in r.text or '查無' in r.text or '無重大訊息' in r.text):
                return r.text
        except requests.RequestException:
            pass
        time.sleep(30 * (k + 1))
    raise RuntimeError(f'{day} 查詢失敗')


def parse(text):
    out = []
    for row in re.findall(r'<tr[^>]*>.*?</tr>', text, re.S):
        cells = [html.unescape(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', x))).strip() for x in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]
        if len(cells) >= 5 and re.fullmatch(r'\d{2,3}/\d{2}/\d{2}', cells[0]) and re.fullmatch(r'\d{4}', cells[2]):
            out.append((cells[2], cells[4][:200]))
    return out


def days():
    c = sqlite3.connect(f"file:{(ROOT / 'local_db' / 'odd.sqlite3').as_posix()}?mode=ro", uri=True)
    return sorted({x[0] for x in c.execute('SELECT date FROM done')})


def main():
    c = con()
    have = {x[0] for x in c.execute('SELECT day FROM done')}
    for i, day in enumerate(days()):
        if day in have:
            continue
        rows = parse(fetch(day))
        c.executemany('INSERT INTO news VALUES (?,?,?)', [(a, day, b) for a, b in rows])
        c.execute('INSERT INTO done VALUES (?,?)', (day, len(rows)))
        c.commit()
        if i % 50 == 0:
            print(day, len(rows), flush=True)
        time.sleep(3)


if __name__ == '__main__':
    main()
