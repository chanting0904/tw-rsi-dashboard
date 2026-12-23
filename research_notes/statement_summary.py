# -*- coding: utf-8 -*-
"""季報彙總表（研究用，只存本機 local_db/statement_summary.csv，不進 repo、不影響正式流程）。

2013Q1 起：公開資訊觀測站 t163sb04（綜合損益，年初累計）、t163sb05（資產負債）；
2007Q4～2012Q4：沿用 pre_ifrs_financials.py 已快取的 t51sb08、t51sb07（個別財報）。
欄位：code, year, quarter, ifrs, available（法定申報期限）, assets, liab, equity，以及單季 revenue, gross, op, net
  python research_notes/statement_summary.py
"""
import re

import pandas as pd

import pre_ifrs_financials as P

OUT = P.ROOT / 'local_db' / 'statement_summary.csv'
PERIODS = P.PERIODS + [(y, q) for y in range(2013, 2026) for q in (1, 2, 3, 4) if (y, q) < (2025, 4)]


def deadline(y, q):
    if y < 2013:
        return P.deadline(y, q)
    return pd.Timestamp(*{1: (y, 5, 15), 2: (y, 8, 14), 3: (y, 11, 14), 4: (y + 1, 3, 31)}[q])


def find(cols, pattern):
    return next((c for c in cols if re.match(pattern, c)), None)


def pick(patterns):
    def f(cols):
        got = {k: find(cols, p) for k, p in patterns.items()}
        return {k: c for k, c in got.items() if c} or None
    return f


BAL = pick({'assets': r'^資產(總計|總額|合計)', 'liab': r'^負債(總計|總額|合計)', 'equity': r'^(股東)?權益(總計|總額|合計)'})
INC = pick({'revenue': r'^營業收入$', 'gross': r'^營業毛利(（毛損）|\(毛損\))$', 'op': r'^營業(利益|淨利)',
            'net': r'^本期(稅後)?淨(利|損)'})


def main():
    recs = []
    for y, q in PERIODS:
        b, i = ('t51sb07', 't51sb08') if y < 2013 else ('t163sb05', 't163sb04')
        for m in ('sii', 'otc'):
            bal, inc = P.rows(P.page(b, m, y, q), BAL), P.rows(P.page(i, m, y, q), INC)
            print(y, q, m, len(bal), len(inc), flush=True)
            recs += [dict(code=c, year=y, quarter=q, ifrs=int(y >= 2013), available=deadline(y, q).date(),
                          **bal.get(c, {}), **inc.get(c, {})) for c in set(bal) | set(inc)]
    d = pd.DataFrame(recs).drop_duplicates(['code', 'year', 'quarter']).sort_values(['code', 'year', 'quarter'])
    flow = ['revenue', 'gross', 'op', 'net']
    prev = d[['code', 'year', 'quarter'] + flow].assign(quarter=d.quarter + 1)
    x = d.merge(prev, on=['code', 'year', 'quarter'], how='left', suffixes=('', '_p'))
    for k in flow:                                   # 年初累計 → 單季；上一季缺就留空
        x[k] = x[k].where(x.quarter == 1, x[k] - x[k + '_p'])
    x.drop(columns=[k + '_p' for k in flow]).to_csv(OUT, index=False, encoding='utf-8')
    print('寫入', OUT, len(x))


if __name__ == '__main__':
    main()
