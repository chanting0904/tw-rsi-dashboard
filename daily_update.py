# -*- coding: utf-8 -*-
"""每日盤後更新網頁收盤價。資料源優先序：
TWSE+TPEx 官方源 -> 已保存本地資料庫 -> yfinance（最後）。
所有源皆失敗 -> exit(1) 讓 workflow 紅叉，絕不假成功。
本版（V5 canonical）：另寫 output/prices.json 供 Web 顯示每日最新價（持股買賣不變）。"""
import os, re, json, ssl, urllib.request, math
from datetime import datetime
from zoneinfo import ZoneInfo
from publish_gate import load_holidays, plan_execution_day, prev_session_str, is_trading, confirmed_closures
from v5_engine.jsonio import write_json
from market_dates import quote_date
from v5_engine.official_sources import is_placeholder

HERE = os.path.dirname(os.path.abspath(__file__))
IDX = os.path.join(HERE, "index.html")
CTX = ssl.create_default_context()  # 保留憑證驗證，避免接收被冒充的行情資料
HDR = {"User-Agent": "Mozilla/5.0"}


def _get(url):
    req = urllib.request.Request(url, headers=HDR)
    return urllib.request.urlopen(req, timeout=20, context=CTX).read().decode("utf-8", "replace")


def twse_prices():
    j = json.loads(_get("https://www.twse.com.tw/exchangeReport/MI_INDEX?response=json&type=ALLBUT0999"))
    if j.get("stat") != "OK":
        raise RuntimeError("TWSE stat=" + str(j.get("stat")))
    px = {}
    for t in j.get("tables", []):
        f = t.get("fields", [])
        if "證券代號" in f and "收盤價" in f:
            ci, pi = f.index("證券代號"), f.index("收盤價")
            for row in t.get("data", []):
                v = str(row[pi]).replace(",", "").strip()
                if is_placeholder(v):
                    continue
                try:
                    px[str(row[ci]).strip()] = float(v)
                except ValueError:   # 不是「--」卻讀不出數字：格式改了，停下來而不是默默漏掉這檔
                    raise RuntimeError(f'TWSE 收盤價格式無法辨識：{row[ci]} {v!r}') from None
    if not px:
        raise RuntimeError("TWSE 無價格")
    return px, quote_date(j.get("date")).replace("-", "")


def tpex_prices():
    rows = json.loads(_get('https://www.tpex.org.tw/openapi/v1/tpex_mainboard_quotes'))
    px, dates = {}, set()
    for row in rows:
        code = str(row.get('SecuritiesCompanyCode', '')).strip()
        raw = row.get('Close', '')
        if is_placeholder(raw):
            continue
        try:
            value = float(str(raw).replace(',', '').strip())
        except (TypeError, ValueError):
            raise RuntimeError(f'TPEx 收盤價格式無法辨識：{code} {raw!r}') from None
        if code and math.isfinite(value) and value > 0:
            dates.add(quote_date(row.get('Date')))
            px[code] = value
    if not px or len(dates) != 1:
        raise RuntimeError('TPEx 無價格、缺日期或混合不同日期')
    return px, next(iter(dates))


def saved_prices():
    from v5_engine.market_store import MarketStore
    store = MarketStore(HERE)
    try:
        raw = store.get("price:收盤價")
        last = raw.dropna(how="all").index[-1]
        row = raw.loc[last]
        return {str(c): float(v) for c, v in row.items() if v == v and float(v) > 0}, last.strftime("%Y%m%d")
    finally:
        store.close()


def yf_prices(codes):
    import yfinance as yf
    out, dates = {}, {}
    for c in codes:
        for suf in (".TW", ".TWO"):
            try:
                h = yf.Ticker(c + suf).history(period="5d")
                h = h[h["Volume"] > 0]   # 休市日 Yahoo 可能給成交量 0 的假行情
                if len(h):
                    out[c] = float(h["Close"].iloc[-1])
                    dates[c] = h.index[-1].strftime("%Y%m%d")
                    break
            except Exception:
                pass
    newest = max(dates.values()) if dates else None
    return {c: value for c, value in out.items() if dates[c] == newest}, newest


def read_data(html):
    m = re.search(r"const DATA = (\{.*?\});", html, re.S)
    return m, json.loads(m.group(1))


def codes_of(d):
    out = []
    for k in ("holdings_a", "holdings_b"):
        out += [str(h.get("code")) for h in d.get(k, [])]
    return out


def update_file(path, px, sig, expected_rebal_date):
    with open(path, encoding="utf-8") as stream:
        html = stream.read()
    m, d = read_data(html)
    for k in ("holdings_a", "holdings_b"):
        for h in d.get(k, []):
            c = str(h.get("code"))
            if c in px and sig >= max(h.get('price_valid_from') or '',h.get('px_date') or ''):
                h["px"] = px[c]
                h["px_date"] = sig
                h['price_kind'] = 'CLOSE'
    d["price_warnings"] = [f"{c} 沒有本次行情，請查看該檔價格日期" for c in codes_of(d) if c not in px]
    from v5_engine.order_quotes import refresh_order_quotes
    d["order_quotes"]=refresh_order_quotes(d.get("order_quotes",{}),px,sig)
    d["px_date"] = sig
    d["expected_rebal_date"] = expected_rebal_date
    d["closures"] = sorted(confirmed_closures())   # 臨時休市時網頁才會改顯示「計畫延後執行」
    d.setdefault("rebal_date", d.get("sig_date"))
    d["generated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    new = json.dumps(d, ensure_ascii=False)
    final_html = html[:m.start(1)] + new + html[m.end(1):]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as stream:
        stream.write(final_html)
    os.replace(tmp, path)   # 原子替換，防寫一半斷電毀檔


def checked_prices(prices, stamp, earliest, latest):
    """Reject stale/future/invalid batches before touching published files."""
    day = quote_date(stamp)
    if not earliest <= day <= latest:
        raise ValueError(f'行情日期 {day} 不在可接受區間 {earliest}～{latest}')
    valid = {}
    for code, value in prices.items():
        try:
            price = float(value)
            if math.isfinite(price) and price > 0:
                valid[str(code)] = price
        except (TypeError, ValueError):
            continue
    if not valid:
        raise ValueError('行情沒有有效正數價格')
    return valid, day


def main():
    now_tw = datetime.now(ZoneInfo('Asia/Taipei'))
    today_tw = now_tw.date()
    holidays = load_holidays()
    last_day = plan_execution_day(today_tw, holidays, now=now_tw)
    expected_rebal_date = last_day.isoformat() if last_day else None
    earliest = prev_session_str(today_tw, holidays)   # 臨時休市（颱風）那天沒有行情，不能要求那天的收盤
    latest = today_tw.isoformat() if is_trading(today_tw,holidays) and now_tw.hour*60+now_tw.minute>=810 else earliest
    # sync_market 在 17:00 前遇到當日只公布單一市場時會改更新到前一交易日；
    # 這裡跟著它的收據走，避免寫出只有上市股、日期卻標成今天的價格檔。
    if latest == today_tw.isoformat() and now_tw.hour < 17:
        try:
            with open(os.path.join(HERE, 'output', 'data_status.json'), encoding='utf-8') as stream:
                synced = json.load(stream).get('through') or ''
        except (OSError, ValueError):
            synced = ''
        if synced and synced < latest:
            latest = earliest
    batches = []
    def collect(name, getter):
        try:
            prices, day = checked_prices(*getter(), earliest, latest)
            batches.append((prices, day))
            print(f'[OK] {name} {len(prices)} 檔，{day}')
            return True
        except Exception as error:
            print(f'[FAIL] {name}: {error}')
            return False
    official = [collect(name, fn) for name, fn in [('TWSE',twse_prices),('TPEx',tpex_prices)]]
    # A surviving official market must not suppress fallback for the missing one.
    if not all(official) or len({day for _,day in batches}) > 1:
        collect('已驗證本地庫', saved_prices)
    if not batches:
        if os.path.exists(IDX):
            with open(IDX, encoding='utf-8') as stream:
                _, data = read_data(stream.read())
            codes = codes_of(data)
            if codes:
                collect('yfinance', lambda: yf_prices(codes))
    if not batches:
        raise RuntimeError('所有來源皆無有效近期行情，保留原價格資料')
    sig = max(day for _, day in batches)
    px = {}
    for prices, day in batches:
        if day == sig:
            for code, price in prices.items():
                px.setdefault(code, price)  # Same-date official quotes take precedence.
        else:
            print(f'[WARN] 不混用 {day} 與 {sig} 的行情')
    price_path = os.path.join(HERE, 'output', 'prices.json')
    if os.path.exists(price_path):
        with open(price_path, encoding='utf-8') as stream:
            previous = json.load(stream)
        if previous.get('px_date', '') > sig:
            raise RuntimeError('拒絕用較舊行情覆蓋既有價格資料')
    # Atomic write and propagate disk errors. No success or HTML update on failure.
    write_json(price_path, {'px_date': sig, 'prices': px})
    print(f'[OK] 已寫 output/prices.json（{len(px)} 檔，{sig}）')
    if os.path.exists(IDX):
        update_file(IDX, px, sig, expected_rebal_date)
        print('[OK] 已更新', os.path.basename(IDX), '->', sig)


if __name__ == '__main__':
    main()
