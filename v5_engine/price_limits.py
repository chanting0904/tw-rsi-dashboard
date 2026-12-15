"""真實漲跌停價：依當時漲跌幅與升降單位計算，不用固定百分比近似。

漲停價＝參考價×(1＋幅度) 往下捨到升降單位，所以實際漲幅常只有 9.5%～9.9%；
用「漲 9.9% 以上」判斷會漏掉，把買不到的漲停股當成可以成交。
"""
import numpy as np
import pandas as pd

TEN_PERCENT_FROM = pd.Timestamp('2015-06-01')        # 之前漲跌幅為 7%
THOUSAND_TICK_ONE_FROM = pd.Timestamp('2027-07-05')  # 1000 元以上升降單位由 5 元降為 1 元


def limit_rate(day):
    return .10 if pd.Timestamp(day) >= TEN_PERCENT_FROM else .07


def tick_size(price, day):
    top = 1. if pd.Timestamp(day) >= THOUSAND_TICK_ONE_FROM else 5.
    return np.select([price < 10, price < 50, price < 100, price < 500, price < 1000],
                     [.01, .05, .1, .5, 1.], top)


def limit_prices(reference, day):
    """參考價（前收盤或除權息參考價）→（漲停價, 跌停價）。"""
    reference, rate = np.asarray(reference, dtype=float), limit_rate(day)
    upper, lower = reference * (1 + rate), reference * (1 - rate)
    up_tick, down_tick = tick_size(upper, day), tick_size(lower, day)
    return np.floor(upper / up_tick + 1e-6) * up_tick, np.ceil(lower / down_tick - 1e-6) * down_tick


def at_limit(price, change, day):
    """price 為當日實際股價、change 為還原報酬；回傳（是否漲停, 是否跌停）。"""
    price, change = np.asarray(price, dtype=float), np.asarray(change, dtype=float)
    with np.errstate(invalid='ignore', divide='ignore'):
        upper, lower = limit_prices(price / (1 + change), day)
        # 股價沒動就不可能漲跌停（極低價股的捨入會讓漲停價等於參考價）。
        return (change > 0) & (price >= upper - 1e-6), (change < 0) & (price <= lower + 1e-6)


def limit_flags(price, adjusted):
    """每日每檔是否收在漲停／跌停；前一日沒有報價者視為未達。"""
    changes = adjusted.pct_change(fill_method=None)
    raw = price.reindex(index=changes.index, columns=changes.columns).to_numpy(dtype=float)
    values = changes.to_numpy(dtype=float)
    up, down = np.zeros(values.shape, bool), np.zeros(values.shape, bool)
    for i, day in enumerate(changes.index):
        up[i], down[i] = at_limit(raw[i], values[i], day)
    return (pd.DataFrame(up, index=changes.index, columns=changes.columns),
            pd.DataFrame(down, index=changes.index, columns=changes.columns))
