"""下載興櫃資料到 local_db/esb.sqlite3：申請上櫃名單、新上櫃名單、送件前 1 月到掛牌月（最多 16 個月）的興櫃個股日行情。
只抓 2009～2017 送件者；可重跑續抓。用法：python research_notes/esb_download.py"""
import csv, datetime as dt, io, json, re, sqlite3, sys, time, urllib.request
B = 'https://www.tpex.org.tw/www/zh-tw/'
def get(u):
    for k in range(4):
        try: return urllib.request.urlopen(urllib.request.Request(B + u, headers={'User-Agent': 'Mozilla/5.0'}), timeout=60).read()
        except OSError as e:
            if getattr(e, 'code', 0) in (401, 403, 429): raise
            err = e; time.sleep(10 * (k + 1))
    raise err
def rows(kind, y):
    t = get(f'company/applicantStatDl?type={kind}&date={y}').decode('ms950', 'replace'); time.sleep(1.2)
    if '一覽表' not in t[:60]: raise SystemExit(f'名單格式不符 {kind} {y}')
    return list(csv.reader(io.StringIO(t)))[2:]
con = sqlite3.connect('local_db/esb.sqlite3')
con.executescript('''create table if not exists app(code,name,date,primary key(code,date)); create table if not exists listed(code primary key,name,date);
create table if not exists px(code,date,vol,amt,hi,lo,avg,n,primary key(code,date)); create table if not exists done(code,ym,stat,rows,primary key(code,ym));''')
iso = lambda s: s.strip().replace('/', '-')
for y in range(2009, 2020):
    if y <= 2017: con.executemany('insert or ignore into app values(?,?,?)', [(r[0].strip(), r[1], iso(r[-1])) for r in rows('app', y) if len(r) >= 6 and re.fullmatch(r'\d{4}', r[0].strip())])
    con.executemany('insert or ignore into listed values(?,?,?)', [(r[1].strip(), r[2], iso(r[3])) for r in rows('list', y) if len(r) >= 4])
    con.commit()
con.execute("update listed set date='2017-04-19' where code='6472'"); con.commit()  # 櫃買名單把送件日誤植為掛牌日
ls = dict(con.execute('select code,date from listed')); job = []
for c, d in con.execute('select code,date from app order by date').fetchall():
    a = dt.date.fromisoformat(d); e = dt.date.fromisoformat(ls[c]) if c in ls and ls[c] > d else a + dt.timedelta(days=480)
    y, m = a.year, a.month
    for _ in range(16):
        if (y, m) > (e.year, e.month): break
        job.append((c, f'{y}/{m:02d}')); y, m = (y + (m == 12), m % 12 + 1)
have = {tuple(x) for x in con.execute('select code,ym from done')}; job = [j for j in dict.fromkeys(job) if j not in have]
print('申請', con.execute('select count(*) from app').fetchone()[0], '待抓', len(job), flush=True); num = lambda s: float(s.replace(',', '') or 0)
for i, (c, ym) in enumerate(job):
    j = json.loads(get(f'emerging/historical?date={ym}/01&code={c}&type=Daily&response=json')); s = j.get('stat', ''); T = (j.get('tables') or [{}])[0]
    if s != 'ok' and '查無' not in s: raise SystemExit(f'未抓齊：{c} {ym} {s[:80]}')
    D = []
    for r in T.get('data') or []:
        p = r[0].split('/')
        if len(p) != 3: continue
        # 前 6 欄＝一般議價；後 6 欄＝另一交易方式，金額併計、均價以總額÷總量
        v = num(r[1]) + num(r[7]); a_ = num(r[2]) + num(r[8]); hl = [num(x) for x in (r[3], r[9]) if num(x) > 0], [num(x) for x in (r[4], r[10]) if num(x) > 0]
        D.append((c, f'{int(p[0]) + 1911}-{p[1]}-{p[2]}', v, a_, max(hl[0], default=None), min(hl[1], default=None), a_ / v if v else None, num(r[6]) + num(r[12])))
    con.executemany('insert or replace into px values(?,?,?,?,?,?,?,?)', D); con.execute('insert or replace into done values(?,?,?,?)', (c, ym, s[:20], len(D))); con.commit()
    if i % 200 == 0: print(i, c, ym, len(D), flush=True)
    time.sleep(1.0)
print('完成', con.execute('select count(*),count(distinct code) from px').fetchone())
