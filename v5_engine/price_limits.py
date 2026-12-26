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


def at_limit(price, change, day, resumed=False):
    """price 為當日實際股價、change 為還原報酬；回傳（是否漲停, 是否跌停）。

    resumed：前一日沒有報價、改以最後報價當參考價。若股價超出算出的漲跌停價一檔以上，
    代表真正的參考價不同（例如停牌期間另有調整），不判為漲跌停。
    """
    price, change = np.asarray(price, dtype=float), np.asarray(change, dtype=float)
    with np.errstate(invalid='ignore', divide='ignore'):
        upper, lower = limit_prices(price / (1 + change), day)
        # 股價沒動就不可能漲跌停（極低價股的捨入會讓漲停價等於參考價）。
        up, down = (change > 0) & (price >= upper - 1e-6), (change < 0) & (price <= lower + 1e-6)
        return (up & ~(resumed & (price > upper + tick_size(upper, day) + 1e-6)),
                down & ~(resumed & (price < lower - tick_size(lower, day) - 1e-6)))


def limit_flags(price, adjusted):
    """每日每檔是否收在漲停／跌停；前一日沒有報價時改用最後一次報價，從未有報價者視為未達。"""
    prior = adjusted.ffill().shift(1)
    changes = adjusted / prior - 1
    resumed = adjusted.shift(1).isna().to_numpy()
    raw = price.reindex(index=changes.index, columns=changes.columns).to_numpy(dtype=float)
    values = changes.to_numpy(dtype=float)
    up, down = np.zeros(values.shape, bool), np.zeros(values.shape, bool)
    for i, day in enumerate(changes.index):
        up[i], down[i] = at_limit(raw[i], values[i], day, resumed[i])
    return (pd.DataFrame(up, index=changes.index, columns=changes.columns),
            pd.DataFrame(down, index=changes.index, columns=changes.columns))


def limit_state(price, adjusted, code, day):
    """單一股票單日的（是否漲停, 是否跌停）；與 limit_flags 同一規則。"""
    if code not in adjusted.columns or code not in price.columns or day not in adjusted.index:
        return False, False
    row = adjusted.index.get_loc(day)
    series = adjusted[code]
    last = series.iloc[:row].last_valid_index()
    now, raw = series.iloc[row], price[code].get(day)
    if last is None or not now > 0 or raw is None or not raw > 0 or not series[last] > 0:
        return False, False
    up, down = at_limit(raw, now / series[last] - 1, day, last != adjusted.index[row - 1])
    return bool(up), bool(down)
