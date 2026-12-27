"""V6 與只用營收加速，用網頁實際的逐週計畫器各跑五個換股日（N180；2/2 複審報告的參考表，不是換不換的規則）。

    python research_notes/web_plan_compare.py 2026-10-02 2027-02-01     # 約 3 分鐘
"""
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PERIODS = {'V6 原版': (), '只用營收加速': (('2009-01-01', None),)}


def nav(job):
    """一個版本、幾個換股日的每日淨值。"""
    name, weekdays, end = job
    os.chdir(ROOT)
    sys.path[:0] = [str(ROOT)]
    import v5_engine.security_status as SS
    SS.refresh_security_status = lambda *a, **k: json.loads((ROOT / 'output' / 'security_status.json').read_text(encoding='utf-8'))
    import v5_engine.market as M
    import v5_engine.simulation as SIM
    from v5_engine.config import StrategyConfig
    with redirect_stdout(StringIO()):
        ctx = M.load_market(StrategyConfig(revenue_weight_periods=PERIODS[name]), '.')
        result = {(name, w): SIM.run(ctx, w, 'close', end=end, record=False)['nav'] for w in weekdays}
    return {k: (f.set_index('date') if 'date' in f.columns else f)['nav'] for k, f in result.items()}


def summary(navs, start, end):
    """{版本: (五日平均 %, 只看週五 %, 期間最大回撤的五日平均)}；以 start 收盤為基準，和影子紀錄相同。"""
    out = {}
    for name in PERIODS:
        rows = []
        for w in range(1, 6):
            s = navs[name, w]
            if str(s.index[-1].date()) != end:
                raise SystemExit(f'{name} 的淨值只到 {s.index[-1].date()}，不是 {end}')
            s = s[s.index >= start]
            rows.append(((s.iloc[-1] / s.iloc[0] - 1) * 100, (s / s.cummax() - 1).min() * 100))
        out[name] = (sum(r[0] for r in rows) / 5, rows[4][0], sum(r[1] for r in rows) / 5)
    return out


def table(out):
    base = out['V6 原版']
    lines = ['| 版本 | 五日平均 | 減 V6 | 只看週五 | 減 V6 | 期間最大回撤 |', '|---|---|---|---|---|---|']
    for name, v in out.items():
        gap = [f'{v[i] - base[i]:+.2f} 點' if name != 'V6 原版' else '—' for i in (0, 1)]
        lines.append(f'| {name} | {v[0]:+.2f}% | {gap[0]} | {v[1]:+.2f}% | {gap[1]} | {v[2]:.1f}% |')
    return '\n'.join(lines)


def main(start, end):
    jobs = [(name, days, end) for name in PERIODS for days in ((1, 2, 3), (4, 5))]
    navs = {}
    with ProcessPoolExecutor(4) as pool:
        for part in pool.map(nav, jobs):
            navs.update(part)
    print(table(summary(navs, start, end)))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    main(*sys.argv[1:3])
