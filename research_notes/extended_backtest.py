"""2009 年起延伸回測（研究版，只產生網站參考資料，不影響正式回測與持股）。

用法：python research_notes/extended_backtest.py [結束日]
- 起點 2009-01-01，其餘規則與正式 V6 完全相同（run_reference，週五調倉）。
- 只在本程序內注入 IFRS 前股本／ROE（local_db/pre_ifrs_financials.csv）。
- 2015 前官方資料缺的少數除權事件（無法對帳）跳過、不中止，清單寫進輸出。
- 輸出 extended_backtest_2009.json（網站「2009 年起延伸回測」區塊讀取）。
"""
import json
import sys
import tempfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'research_notes'), str(ROOT)]


def main(end=None):
    import os
    os.chdir(ROOT)
    import factor_lab as L
    L._full_period(Path(tempfile.mkdtemp(prefix='ext2009_')))
    import v5_engine.corporate_actions as CA
    import v5_engine.market as M
    from v5_engine.config import StrategyConfig
    from v5_engine.simulation import run_reference
    from version import STRATEGY_VERSION

    skipped = []
    orig = CA.CorporateLedger.advance

    def advance(self, day, positions, cash, prices, *, day_events=None, known_through=None):
        ev = self.events.get(day, {}) if day_events is None else day_events
        bad = {c for c, e in ev.items() if 'unresolved_factor' in e and c in positions}
        if bad:
            skipped.extend(f'{day.date()} {c}' for c in sorted(bad))
            ev = {c: e for c, e in ev.items() if c not in bad}
        return orig(self, day, positions, cash, prices, day_events=ev, known_through=known_through)
    CA.CorporateLedger.advance = advance

    cfg = StrategyConfig()
    assert cfg.start_date == '2009-01-01'
    ctx = M.load_market(cfg, '.')
    import pay_dates
    print('推定入帳日', pay_dates.fill(ctx))
    if end is None:
        end = json.loads((ROOT / 'output' / 'perf.json').read_text(encoding='utf-8'))['completed_through']
    res = run_reference(ctx, end=end)
    nav = res['nav']['nav'] if isinstance(res['nav'], pd.DataFrame) else pd.Series(dict(res['nav']))
    nav.index = pd.to_datetime(nav.index)
    peak = nav.cummax()
    yearly, prev = [], float(cfg.start_capital)
    for y, s in nav.groupby(nav.index.year):
        yearly.append(dict(year=int(y), ret=round((s.iloc[-1] / prev - 1) * 100, 2),
                           mdd=round(float((s / s.cummax().clip(lower=prev) - 1).min()) * 100, 2)))
        prev = float(s.iloc[-1])
    days = (nav.index[-1] - nav.index[0]).days
    monthly = nav.resample('ME').last()
    monthly.iloc[-1] = nav.iloc[-1]
    span = lambda a, b: ((nav[nav.index.year <= b].iloc[-1] / (nav[nav.index.year < a].iloc[-1] if a > 2009 else cfg.start_capital))
                         ** (365.25 / ((nav[nav.index.year <= b].index[-1] - (nav[nav.index.year < a].index[-1] if a > 2009 else nav.index[0])).days)) - 1) * 100
    doc = dict(
        title='2009 年起延伸回測（研究版）', strategy_version=STRATEGY_VERSION,
        start=str(nav.index[0].date()), end=str(nav.index[-1].date()), start_capital=float(cfg.start_capital),
        final_nav=round(float(nav.iloc[-1])), cagr=round(((nav.iloc[-1] / cfg.start_capital) ** (365.25 / days) - 1) * 100, 2),
        mdd=round(float((nav / peak - 1).min()) * 100, 2), cagr_2009_2014=round(span(2009, 2014), 2),
        yearly=yearly, nav=[[str(min(d, nav.index[-1]).date()), round(float(v))] for d, v in monthly.items()],
        skipped_events=skipped,
        caveats=['規則與正式 V6 相同，只把起點提前到 2009；正式回測、績效與持股仍以 2015 年起為準。',
                 '2009～2014 部分官方資料（配股入帳日、上櫃公司下櫃名單、少數除權明細）網路上查不到，這段結果準確度較 2015 年後低。',
                 '2013 年前季報股本、ROE 取自 IFRS 前公開資料。',
                 '查不到發放日的股利以除息後 27 天、配股以除權後 36 天入帳（2015～2018 年已知事件的中位數）。'])
    (ROOT / 'extended_backtest_2009.json').write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding='utf-8')
    print(doc['cagr'], doc['mdd'], doc['cagr_2009_2014'], doc['final_nav'], len(skipped), skipped[:5])
    print([(y['year'], y['ret']) for y in yearly])


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else None)
