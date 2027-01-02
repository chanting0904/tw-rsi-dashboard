# -*- coding: utf-8 -*-
"""上市櫃月營收資料庫（選股不讀取；只有啟用「營收加速加減碼」後，新買進的比重才會用到）。

    python monthly_revenue.py update                 # 排程：抓最近兩個月（新公布與更正）
    python monthly_revenue.py backfill 2013-01       # 一次性補歷史（較慢，每頁間隔數秒）
    python monthly_revenue.py fill-delisted          # 一次性：已下市公司歷史改由 FinLab 補（觀測站不保留）
    python monthly_revenue.py check                  # 只做完整性檢查
    python monthly_revenue.py compare                # 只比對備援來源與資料庫，不寫入
    加上 --release：執行前從 GitHub Release 下載、完成後上傳 monthly_revenue.sqlite3

資料來源：公開資訊觀測站月報表（mopsov.twse.com.tw/nas/t21/{sii,otc}/t21sc03_民國年_月_{0,1}.html），
單位千元。available 欄為回測可用日：排程實際第一次抓到的日期；補歷史時無從得知，保守用次月 11 日
（法定最晚次月 10 日公布）。

備援：舊站連不上、停站或過了期限仍不完整時，改用官方開放資料（證交所 OpenAPI、櫃買 OpenAPI 的每月營業收入彙總表）。
開放資料只有最新一個月、更新可能晚幾天，所以平常仍以舊站為主。2026-11 份 1,990 家與舊站逐家相同。
"""
import argparse
import csv
import datetime as dt
import html
import io
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
DB = ROOT / "local_db" / "monthly_revenue.sqlite3"
TAG = "local-db"
URL = "https://mopsov.twse.com.tw/nas/t21/{market}/t21sc03_{roc}_{month}_{kind}.html"
# 同一份彙總表的兩個官方網址，第一個失敗就換第二個（2026-12-27 兩者 1,990 家逐家相同）
OPEN_URLS = {"sii": ("https://openapi.twse.com.tw/v1/opendata/t187ap05_L", "https://mopsfin.twse.com.tw/opendata/t187ap05_L.csv"),
             "otc": ("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O", "https://mopsfin.twse.com.tw/opendata/t187ap05_O.csv")}
MARKETS = ("sii", "otc")
TPE = dt.timezone(dt.timedelta(hours=8))
# 單一市場整月公司數低於此值視為抓取不完整（2013 年起上市約 800+、上櫃約 600+ 家）
MIN_ROWS = {"sii": 700, "otc": 500}
ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
CELL = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S | re.I)
TAGS = re.compile(r"<[^>]+>")
CODE = re.compile(r"^[0-9A-Z]{4,6}$")

SCHEMA = """CREATE TABLE IF NOT EXISTS revenue(
    ym TEXT NOT NULL,            -- 營收所屬年月 YYYY-MM
    code TEXT NOT NULL,
    market TEXT NOT NULL,        -- sii 上市 / otc 上櫃
    name TEXT,
    revenue INTEGER,             -- 當月營收（千元）
    last_year INTEGER,           -- 去年同月營收（千元）
    available TEXT NOT NULL,     -- 回測可使用日 YYYY-MM-DD
    source TEXT NOT NULL,        -- live 排程抓到 / backfill 補歷史
    updated TEXT NOT NULL,       -- 最後一次數值變動日
    PRIMARY KEY (ym, code))"""
# 每家數字「反映到哪一天」：舊站是讀取日、備援是出表日。備援只能蓋掉比它舊的數字
SEEN = "CREATE TABLE IF NOT EXISTS seen(ym TEXT NOT NULL, code TEXT NOT NULL, day TEXT NOT NULL, PRIMARY KEY (ym, code))"
PLAN_CUTOFF = dt.time(19, 30)    # 台北時間；晚上 20:00 產生隔天的計畫，這之後才抓到的營收當晚用不到，隔天才算可用
OLD_SITE_BUDGET = 600    # 秒；舊站拖太久就改用備援，留時間上傳


def today():
    return dt.datetime.now(TPE).date()


def months(start, end):
    y, m = start
    while (y, m) <= end:
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def prev_month(y, m, n=1):
    for _ in range(n):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return y, m


def deadline(y, m):
    """法定公布期限次月 10 日 → 次月 11 日起可用。"""
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return dt.date(ny, nm, 11)


def number(text):
    text = text.replace(",", "").strip()
    return int(text) if re.fullmatch(r"-?\d+", text) else None


def parse(page):
    """回傳 [(code, name, revenue, last_year)]；跳過表頭、小計與合計列。"""
    rows = []
    for row in ROW.findall(page):
        cells = [html.unescape(TAGS.sub("", c)).strip() for c in CELL.findall(row)]
        if len(cells) < 5 or not CODE.match(cells[0]):
            continue
        rows.append((cells[0], cells[1], number(cells[2]), number(cells[4])))
    return rows


def fetch_pages(market, y, m, session, pause=0.0, pages=None):
    """抓一個市場一個月份，回傳 {0: 本國企業, 1: 外國企業}；網頁尚未建立（404）的那頁不列入。
    傳入 pages 時就地填入，第二頁失敗也留得住已讀到的第一頁。"""
    pages = {} if pages is None else pages
    for kind in (0, 1):
        if pause:
            time.sleep(pause)
        url = URL.format(market=market, roc=y - 1911, month=m, kind=kind)
        for attempt in range(4):
            try:
                r = session.get(url, timeout=(10, 60))
                if r.status_code < 500 or attempt == 3:
                    break
            except requests.RequestException:
                if attempt == 3:
                    raise
            time.sleep(10 * (attempt + 1))   # 連線錯誤或官方 5xx（如 502）都等一下重試
        if r.status_code == 404:
            continue
        r.raise_for_status()
        pages[kind] = {code: (name, rev, ly) for code, name, rev, ly in parse(r.content.decode("cp950", "replace"))}
    return pages


def fetch(market, y, m, session, pause=0.0):
    """兩頁合併。網頁尚未建立時回傳 None。"""
    pages = fetch_pages(market, y, m, session, pause)
    return {**pages.get(0, {}), **pages.get(1, {})} if pages else None


def open_data(market, session, cache):
    """備援：官方開放資料整份下載。同一次執行每個網址只抓一次，全部失敗也記住，不重複等待。"""
    if market not in cache:
        for url in OPEN_URLS[market]:
            try:
                r = session.get(url, timeout=(5, 45))
                r.raise_for_status()
                data = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig")))) if url.endswith(".csv") else r.json()
                if not isinstance(data, list) or not data or "資料年月" not in data[0]:
                    raise ValueError("格式不對")
                cache[market] = data
                break
            except (requests.RequestException, ValueError, TypeError) as e:
                cache[market] = e
                print(f"{market} 備援網址失敗（{type(e).__name__}）：{url.split('/')[2]}")
    if isinstance(cache[market], Exception):
        raise cache[market]
    return cache[market]


def fetch_open(market, y, m, session, cache):
    """回傳 ({code: (name, revenue, last_year)}, 出表日期)；備援沒有這個月時回傳 (None, None)。看不懂的數字不收。"""
    want, out, made, dropped = f"{y - 1911}{m:02d}", {}, [], 0
    for x in open_data(market, session, cache):
        code = str(x["公司代號"]).strip()
        if str(x["資料年月"]).strip() != want or not CODE.match(code):
            continue
        revenue = number(str(x["營業收入-當月營收"]))
        if revenue is None:
            dropped += 1
            continue
        out[code] = (str(x["公司名稱"]).strip(), revenue, number(str(x["營業收入-去年當月營收"])))
        made.append(str(x["出表日期"]).strip())
    if dropped:
        print(f"::warning::{market} {y}-{m:02d} 備援有 {dropped} 筆營收看不懂，不收")
        if not out:
            raise ValueError("備援的營收全部看不懂")
    if not out:
        return None, None
    day = min(made)
    return out, dt.date(int(day[:-4]) + 1911, int(day[-4:-2]), int(day[-2:]))


def mark(con, y, m, codes, day):
    con.executemany("INSERT INTO seen VALUES (?,?,?) ON CONFLICT(ym, code) DO UPDATE SET day=excluded.day",
                    [(f"{y:04d}-{m:02d}", c, day.isoformat()) for c in codes])


def stored(con, y, m):
    """{code: (revenue, last_year, 數字反映到哪一天)}"""
    return {c: (a, b, d) for c, a, b, d in con.execute(
        "SELECT r.code, r.revenue, r.last_year, COALESCE(s.day, r.updated) FROM revenue r "
        "LEFT JOIN seen s ON s.ym=r.ym AND s.code=r.code WHERE r.ym=?", (f"{y:04d}-{m:02d}",))}


def newer_only(con, y, m, rows, made):
    """備援可能比資料庫舊：資料庫的數字反映到出表日當天或更晚的公司不動，免得把已更正的蓋回去。
    備援沒有去年同月數字時沿用原本的。"""
    have, out = stored(con, y, m), {}
    for code, (name, rev, ly) in rows.items():
        if code not in have:
            out[code] = (name, rev, ly)
        elif have[code][2] < made.isoformat():
            out[code] = (name, rev, have[code][1] if ly is None else ly)
    return out


def complete(con, market, y, m):
    """筆數達下限，且不少於前一個月的 95%。"""
    n = count(con, market, y, m)
    return n >= MIN_ROWS[market] and n >= count(con, market, *prev_month(y, m)) * 0.95


def connect():
    DB.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(DB)
    con.execute(SCHEMA)
    con.execute(SEEN)
    return con


def store(con, market, y, m, rows, source, now, usable=None):
    """新增或更新；已有資料只在數值變動時更新，available 與 source 保留第一次的紀錄。usable：這次新增資料的可用日，預設當天。"""
    ym = f"{y:04d}-{m:02d}"
    first = ((usable or now) if source == "live" else deadline(y, m)).isoformat()
    added = changed = 0
    for code, (name, rev, ly) in rows.items():
        old = con.execute("SELECT revenue, last_year FROM revenue WHERE ym=? AND code=?", (ym, code)).fetchone()
        if old is None:
            con.execute("INSERT INTO revenue VALUES (?,?,?,?,?,?,?,?,?)",
                        (ym, code, market, name, rev, ly, first, source, now.isoformat()))
            added += 1
        elif old != (rev, ly):
            con.execute("UPDATE revenue SET name=?, revenue=?, last_year=?, updated=? WHERE ym=? AND code=?",
                        (name, rev, ly, now.isoformat(), ym, code))
            changed += 1
    con.commit()
    return added, changed


def count(con, market, y, m):
    return con.execute("SELECT COUNT(*) FROM revenue WHERE market=? AND ym=?",
                       (market, f"{y:04d}-{m:02d}")).fetchone()[0]


def check(con, now=None):
    """法定期限過後 2 天，上個月每個市場的筆數須達下限且不少於前一個月的 95%。"""
    now = now or today()
    y, m = prev_month(now.year, now.month)
    if now < deadline(y, m) + dt.timedelta(days=1):
        y, m = prev_month(y, m)
    problems = []
    for market in MARKETS:
        n, before = count(con, market, y, m), count(con, market, *prev_month(y, m))
        if not complete(con, market, y, m):
            problems.append(f"{market} {y}-{m:02d} 只有 {n} 筆（前月 {before} 筆）")
    if problems:
        raise SystemExit("月營收不完整：" + "；".join(problems))
    print(f"月營收完整性通過：{y}-{m:02d}", {k: count(con, k, y, m) for k in MARKETS})


def session():
    from v5_engine.official_tls import official_session
    s = official_session()
    s.headers["User-Agent"] = "Mozilla/5.0 (research data sync)"
    return s


def update(con, now=None):
    """抓最近兩個月。回傳兩個來源都讀不到的市場月份（呼叫端先上傳已抓到的，再以失敗結束，才會發通知）。"""
    late_run = now is None and dt.datetime.now(TPE).time() >= PLAN_CUTOFF
    now = now or today()
    usable = now + dt.timedelta(days=1) if late_run else now
    s, cache, unread = session(), {}, []
    dead, gone, began = set(), set(), time.monotonic()   # dead 連不上的市場；gone 連舊月份都沒有的市場
    for y, m in (prev_month(now.year, now.month, 2), prev_month(now.year, now.month)):
        for market in MARKETS:
            label, late = f"{market} {y}-{m:02d}", now > deadline(y, m)
            pages, error = {}, None
            if market in dead or time.monotonic() - began > OLD_SITE_BUDGET:
                error = "先前已連不上"
            else:
                try:
                    fetch_pages(market, y, m, s, pause=2, pages=pages)
                except requests.HTTPError as e:      # 只有這一頁被拒，其他月份照常讀
                    error = f"HTTP {e.response.status_code}"
                except requests.RequestException as e:
                    error = type(e).__name__
                    if 0 not in pages:
                        dead.add(market)
            rows = {**pages.get(0, {}), **pages.get(1, {})}
            if rows:
                added, changed = store(con, market, y, m, rows, "live", now, usable)
                mark(con, y, m, rows, now)
                con.commit()
                print(f"{label}：共 {len(rows)} 筆，新增 {added}、更正 {changed}")
            if not error and not pages.get(0) and (late or market in gone):
                error = "沒有應該要有的資料"           # 停站後可能回 404 或公告頁，不能當成尚未公布
                gone.add(market)
            if error:
                print(f"::warning::{label} 舊站讀不到（{error}），改用備援")
            if not error and pages.get(0) and (not late or pages.get(1) and complete(con, market, y, m)):
                continue                              # 期限後兩頁都要有、筆數也要齊
            try:
                extra, made = fetch_open(market, y, m, s, cache)
            except (requests.RequestException, ValueError, KeyError, TypeError) as e:
                print(f"::warning::{label} 備援也讀不到：{type(e).__name__}")
                if error:
                    unread.append(label)
                continue
            if extra is None:
                if error and not complete(con, market, y, m):
                    unread.append(label)
                print(f"{label} " + ("備援沒有這個月" if error or rows else "尚未公布"))
                continue
            made = min(made, now)
            use = newer_only(con, y, m, extra, made)
            added, changed = store(con, market, y, m, use, "live", now, usable)
            mark(con, y, m, use, made)
            con.commit()
            print(f"::warning::{label} 使用備援（{made} 出表）：共 {len(extra)} 筆，新增 {added}、更正 {changed}")
    if unread:
        print("::error::舊站和備援都讀不到：" + "、".join(unread))
    return unread


def compare(con, now=None):
    """備援平常就要能用：抓下來和資料庫逐家比對，不寫入。有問題時以失敗結束。"""
    s, cache, problems = session(), {}, []
    now = now or today()
    last = prev_month(now.year, now.month)
    for market in MARKETS:
        try:
            for ym in (last, prev_month(*last)):
                rows, made = fetch_open(market, *ym, s, cache)
                if rows:
                    break
        except (requests.RequestException, ValueError, KeyError, TypeError) as e:
            problems.append(f"{market} 讀不到（{type(e).__name__}）")
            continue
        if not rows:
            problems.append(f"{market} 沒有最近兩個月的資料")
            continue
        if ym != last and now >= deadline(*last) + dt.timedelta(days=10):
            problems.append(f"{market} 還沒有 {last[0]}-{last[1]:02d}")
        have = stored(con, *ym)
        both = [c for c in rows if c in have]
        diff = [c for c in both if have[c][:2] != rows[c][1:]]
        print(f"{market} {ym[0]}-{ym[1]:02d} 備援（{made} 出表）{len(rows)} 筆，與資料庫相同 {len(both) - len(diff)}"
              + (f"，不同：{'、'.join(diff[:20])}" if diff else ""))
        if len(diff) > len(both) * 0.05 or not both:
            problems.append(f"{market} 與資料庫不同 {len(diff)} 家")
        # 備援比舊站晚幾天更新，期限後 5 天起才要求家數齊全
        if now >= deadline(*ym) + dt.timedelta(days=5) and len(rows) < count(con, market, *ym) * 0.95:
            problems.append(f"{market} 只有 {len(rows)} 家")
    if problems:
        raise SystemExit("::warning::營收備援有問題：" + "；".join(problems))


def backfill(con, start):
    now = today()
    s = session()
    end = prev_month(now.year, now.month)
    for y, m in months(start, end):
        for market in MARKETS:
            if complete(con, market, y, m):
                continue
            rows = fetch(market, y, m, s, pause=3)
            if not rows or len(rows) < MIN_ROWS[market]:
                raise SystemExit(f"{market} {y}-{m:02d} 只抓到 {len(rows or {})} 筆，停止補資料")
            added, _ = store(con, market, y, m, rows, "backfill", now)
            print(f"{market} {y}-{m:02d}：{len(rows)} 筆（新增 {added}）", flush=True)


def fill_delisted(con):
    """觀測站歷史月報表只列目前仍上市櫃的公司；已下市公司的歷史營收改由 FinLab 補（一次性、需 finlab）。
    只補最新月份已不在名單上的公司，available 用 FinLab 的實際公布日。"""
    import pandas as pd
    from finlab import data
    now = today().isoformat()
    latest = con.execute("SELECT MAX(ym) FROM revenue WHERE source != 'finlab'").fetchone()[0]
    alive = {c for (c,) in con.execute("SELECT code FROM revenue WHERE ym=?", (latest,))}
    rev, ly = (pd.DataFrame(data.get(k)) for k in ("monthly_revenue:當月營收", "monthly_revenue:去年當月營收"))
    added = 0
    for date, row in rev.iterrows():
        when = pd.Timestamp(date)
        ym = (when.to_period("M") - 1).strftime("%Y-%m")
        if ym < "2013-01":
            continue
        for code, value in row.dropna().items():
            if code in alive or not CODE.match(code):
                continue
            last = ly.at[date, code] if date in ly.index and code in ly.columns else None
            cur = con.execute("INSERT OR IGNORE INTO revenue VALUES (?,?,?,?,?,?,?,?,?)",
                              (ym, code, "delisted", None, int(value),
                               None if pd.isna(last) else int(last), when.date().isoformat(), "finlab", now))
            added += cur.rowcount
    con.commit()
    print("已下市公司補入", added, "筆")


def release(action):
    if action == "download":
        r = subprocess.run(["gh", "release", "download", TAG, "-p", DB.name, "-D", str(DB.parent), "--clobber"],
                           cwd=ROOT, capture_output=True, text=True)
        if r.returncode != 0:
            # 上次上傳剛好停在「舊檔已刪、還沒改名」時，Release 只剩備份名稱那份，拿它補上，之後上傳會改回正式名稱
            from db_release import STAGED
            staged = DB.with_name(DB.name + STAGED)
            s = subprocess.run(["gh", "release", "download", TAG, "-p", staged.name, "-D", str(DB.parent), "--clobber"],
                               cwd=ROOT, capture_output=True, text=True)
            if s.returncode == 0 and staged.exists():
                staged.replace(DB)
                print("Release 只有備份名稱的月營收檔，已用它補上")
                return
        if r.returncode != 0:
            raise SystemExit("Release 找不到 " + DB.name + "（請先在本機 backfill 後上傳）：" + r.stderr.strip())
    else:
        from db_release import replace_asset
        replace_asset(DB)    # 先傳完再換掉舊檔，中途失敗不會缺檔
        print("已上傳", DB.name)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["update", "backfill", "fill-delisted", "check", "compare"])
    p.add_argument("start", nargs="?", default="2013-01")
    p.add_argument("--release", action="store_true")
    a = p.parse_args(argv)
    if a.release:
        release("download")
    con = connect()
    if a.action == "compare":
        return compare(con)
    unread = []
    if a.action == "update":
        unread = update(con)
    elif a.action == "backfill":
        y, m = map(int, a.start.split("-"))
        backfill(con, (y, m))
    elif a.action == "fill-delisted":
        fill_delisted(con)
    con.commit()
    if a.release and a.action != "check":
        release("upload")   # 先上傳已抓到的部分，再檢查完整性（不完整只告警，下次排程補齊）
    check(con)
    con.close()
    if unread:
        raise SystemExit("舊站和備援都讀不到：" + "、".join(unread))


if __name__ == "__main__":
    sys.exit(main())
