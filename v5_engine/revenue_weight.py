"""營收加速加減碼（2027-02-02 複審後才可能啟用；期間設定在 config.REVENUE_WEIGHT_PERIODS，預設空白＝純 V6）。

只改「新買進時的資金比重」：近 3 月平均營收 ÷ 近 6 月平均營收，在當週目標名單內前 30% ×1.5、後 30% ×0.5、
其餘與沒有資料者 ×1。倍數在進場時鎖定到賣出；選股、名次、出場都不變，啟用前買進的持股也不變。
定義與 research_notes/shadow_revenue.py「只用營收加速（RMA）」相同，tests 會逐筆比對。
"""
import sqlite3
from pathlib import Path
import numpy as np
import pandas as pd

TOP, BOTTOM, HIGH, LOW = .7, .3, 1.5, .5
KEEP_SESSIONS = 70    # 一筆營收最多沿用幾個交易日
MAX_READ_AGE = 7      # 產生實際計畫時，營收資料庫最後一次讀取官方資料不得早於幾天前


def due_months(day, holidays, n=6):
    """到 day 為止應該已公布完的最近 n 個月（由新到舊）。期限是次月 10 日，遇休市順延到下一個交易日，隔天起才算到期。"""
    day = pd.Timestamp(day)
    month, out = day.to_period('M'), []
    while len(out) < n:
        month -= 1
        limit = (month + 1).to_timestamp() + pd.Timedelta(days=9)
        while limit.weekday() >= 5 or str(limit.date()) in holidays:
            limit += pd.Timedelta(days=1)
        if day > limit:
            out.append(month)
    return out


def check_ready(con, day, holidays):
    """產生實際計畫前：兩個市場最近 6 個到期月份都要齊、都在最近讀過官方資料。
    少任何一個月，加速值就算不出來而變成 ×1，等於默默退回 V6，所以不符就停止。"""
    import monthly_revenue as source
    day = pd.Timestamp(day)
    names = {'sii': '上市', 'otc': '上櫃'}
    months = due_months(day, holidays)
    gaps = [f'{names[m]} {month}' for month in months for m in source.MARKETS if not source.complete(con, m, month.year, month.month)]
    if gaps:
        raise ValueError('月營收不完整，停止產生計畫：' + '、'.join(gaps) + f'（較舊的月份要執行 monthly_revenue.py backfill {months[-1]} --release 才會補）')
    newest = {m: source.count(con, m, (months[0] + 1).year, (months[0] + 1).month) for m in source.MARKETS}
    if max(newest.values()) >= 100 and min(newest.values()) == 0:
        raise ValueError(f'{months[0] + 1} 月營收只有一個市場有資料，停止產生計畫')
    tables = {name for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    last = dict(con.execute('SELECT r.market, MAX(s.day) FROM seen s JOIN revenue r ON r.ym=s.ym AND r.code=s.code GROUP BY r.market')) if 'seen' in tables else {}
    for m in source.MARKETS:
        if not last.get(m) or (day - pd.Timestamp(last[m])).days > MAX_READ_AGE:
            raise ValueError(f'{names[m]}月營收最後一次更新是 {last.get(m) or "未知"}，太舊，停止產生計畫（先執行「月營收資料更新」）')
    print('[營收加速] 已到期月份齊全，最新', months[0] + 1, '已公布', {names[m]: n for m, n in newest.items()})


def acceleration(rows, sessions, codes):
    """rows：ym、code、revenue、available。回傳每個交易日「前一交易日收盤前已公布」的營收加速值。"""
    rows = rows.assign(ym=pd.PeriodIndex(rows['ym'], freq='M'))
    revenue = rows.pivot(index='ym', columns='code', values='revenue').astype(float)
    months = pd.period_range(revenue.index.min(), revenue.index.max(), freq='M')
    revenue = revenue.reindex(months)
    available = rows.pivot(index='ym', columns='code', values='available').reindex(months)
    with np.errstate(divide='ignore', invalid='ignore'):
        value = np.log(revenue.rolling(3).mean() / revenue.rolling(6).mean())
    value = value.where(revenue.rolling(6).count() == 6).replace([np.inf, -np.inf], np.nan)
    table = pd.DataFrame({'v': value.stack().dropna()}).join(pd.DataFrame({'a': available.stack().dropna()}), how='inner').reset_index()
    table.columns = ['ym', 'code', 'v', 'a']
    place = sessions.searchsorted(pd.to_datetime(table['a']).to_numpy())
    table = table[place < len(sessions)].assign(a=sessions[place[place < len(sessions)]])
    table = table.sort_values(['a', 'ym']).drop_duplicates(['a', 'code'], keep='last')
    return (table.pivot(index='a', columns='code', values='v').reindex(sessions).ffill(limit=KEEP_SESSIONS)
            .reindex(columns=codes).shift(1))


def load(path, sessions, codes, periods, live_signal_day=None, moves=None, holidays=()):
    """啟用期間以外整列留空，倍數一律為 1，與純 V6 相同。
    moves：臨時休市而順延成交的 {實際日: 原定調倉日}，是否啟用以原定日判斷，和當時發布的計畫一致。"""
    moves = moves or {}
    path = Path(path)
    if not path.exists():
        raise ValueError('已啟用營收加速，但找不到 ' + path.name)
    con = sqlite3.connect(path)
    try:
        if live_signal_day is not None and active(periods, sessions[-1]):
            check_ready(con, live_signal_day, set(holidays))
        rows = pd.read_sql('SELECT ym, code, revenue, available FROM revenue', con)
    finally:
        con.close()
    frame = acceleration(rows, sessions, codes)
    return frame.where(pd.Series([active(periods, moves.get(day, day)) for day in sessions], index=sessions), np.nan)


def active(periods, day):
    """periods：((開始日, 結束日或 None), …)，含頭尾；比對的是調倉日。"""
    day = pd.Timestamp(day)
    return any(pd.Timestamp(start) <= day and (end is None or day <= pd.Timestamp(end)) for start, end in periods)


def multipliers(frame, day, ranks):
    """{名次: 倍數}。名次在同一週內不重複，引擎用名次決定比重，所以倍數也用名次對應。"""
    if frame is None or not ranks:
        return {}
    row = frame.loc[day]
    share = pd.Series({code: row.get(code, np.nan) for code in ranks}, dtype=float).rank(pct=True)
    return {ranks[code]: HIGH if p >= TOP else (LOW if p <= BOTTOM else 1.) for code, p in share.items() if pd.notna(p)}
