# -*- coding: utf-8 -*-
"""全時期研究用：替查不到日期的股利／配股推定入帳日（只改記憶體內的 ctx，不影響正式回測）。

2009～2013 的現金股利發放日、2009～2015 的配股可交易日官方資料全缺；引擎對日期不明者永不入帳，
會讓 2009 年起點的回測在 2012～2014 年凍結約 25% 淨值。無法對帳的公司行動改用還原價推得的比例。推定天數為 2015～2018 已知事件的中位數。
"""
import pandas as pd

CASH_DAYS, STOCK_DAYS, REDUCTION_DAYS = 27, 36, 45


def fill(ctx):
    """回傳（補上的現金發放日筆數, 補上的配股可交易日筆數）。"""
    known = {(str(r['code']), pd.Timestamp(r['ex_date'])) for r in ctx.share_delivery_events}
    extra, cash = [], 0
    for day, codes in ctx.corporate_events.items():
        day = pd.Timestamp(day)
        for code, ev in codes.items():
            if 'unresolved_factor' in ev:   # 明細不足的減資等：改用還原價推得的比例，讓損益等於還原報酬（原本略過會虛增或虛減）
                ev['ratio'] = ev.pop('unresolved_factor')
                if ev.get('kind') != 'STOCK_DIVIDEND' or ev['ratio'] < 1:
                    ev['kind'] = 'SPLIT_FACTOR'
            if ev.get('cash', 0) > 0 and pd.isna(ev.get('payment')):
                ev['payment'] = day + pd.Timedelta(days=REDUCTION_DAYS if ev.get('kind') == 'CASH_CAPITAL_REDUCTION' else CASH_DAYS)
                ev['cash_known_on'] = day
                cash += 1
            if ev.get('kind') == 'STOCK_DIVIDEND' and (str(code), day) not in known:
                due = str((day + pd.Timedelta(days=STOCK_DAYS)).date())
                extra.append(dict(code=str(code), ex_date=str(day.date()), tradable_date=due, announced_on=due,
                                  source='https://inferred.invalid/pay_dates'))
    ctx.share_delivery_events = list(ctx.share_delivery_events) + extra
    return cash, len(extra)
