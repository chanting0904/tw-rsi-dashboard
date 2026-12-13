"""匯出 Rust 原型所需的每日矩陣，並跑一次 Python run_reference 當對照。

用法：python rust_backtest/export_data.py <輸出資料夾>
只讀資料，不寫 output/。用 output/security_status.json 取代連網的 refresh_security_status。
輸出：
  meta.txt                 天數、檔數、起始資金等
  dates.txt / codes.txt    交易日（YYYYMMDD）與股票代號（欄順序）
  close.f64 adjusted.f64 rank.f64      列主序 f64（天 x 檔），NaN 保留
  target_a.u8 cap_ok.u8                列主序 0/1
  rebalance.txt            週調倉日（ctx.pick_days(5)，已過起始日）
  status.txt               每檔交易狀態事件（已依 status_at 規則排序）：code date time status
  listed.txt               最新官方上市櫃名單（checked_for 之後不在名單就視為不可交易）
  delisted.txt             下市估值歸零區間：code start end(或 -)
  corp.txt                 公司行動（除權息、減資、分割），依原字典順序
  delivery.txt             配股交付登記：code ex_date tradable_date announced_on
  python_nav.csv           Python run_reference 每日淨值
  python_time.txt          Python 計時
"""
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def ymd(ts):
    return pd.Timestamp(ts).strftime('%Y%m%d')


def main(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    import v5_engine.security_status as SS
    SS.refresh_security_status = lambda *a, **k: json.loads((ROOT / 'output' / 'security_status.json').read_text(encoding='utf-8'))
    import v5_engine.market as M
    import v5_engine.simulation as S
    from v5_engine.config import StrategyConfig
    from v5_engine.corporate_actions import delivery_registry

    t0 = time.perf_counter()
    ctx = M.load_market(StrategyConfig(), '.')
    t_load = time.perf_counter() - t0
    cfg = ctx.config
    assert ctx.live_day is None and ctx.security_types is None

    close = ctx.close
    idx, cols = close.index, list(close.columns)
    adjusted = ctx.adjusted_close.reindex(index=idx, columns=cols)
    rank = ctx.a_rank_scores.reindex(index=idx, columns=cols)
    target = ctx.targetA.reindex(columns=cols).fillna(False).astype(bool)
    in_target_index = idx.isin(target.index)
    target = target.reindex(index=idx).fillna(False).astype(bool)
    cap_ok = ctx.cap_ok.reindex(index=idx, columns=cols).fillna(True).astype(bool)

    def f64(name, frame):
        np.ascontiguousarray(frame.to_numpy(dtype=np.float64)).astype('<f8').tofile(out / name)

    def u8(name, frame):
        np.ascontiguousarray(frame.to_numpy(dtype=bool)).astype(np.uint8).tofile(out / name)

    f64('close.f64', close)
    f64('adjusted.f64', adjusted)
    f64('rank.f64', rank)
    u8('target_a.u8', target)
    u8('cap_ok.u8', cap_ok)
    (out / 'dates.txt').write_text('\n'.join(f'{ymd(d)} {int(k)}' for d, k in zip(idx, in_target_index)) + '\n')
    (out / 'codes.txt').write_text('\n'.join(map(str, cols)) + '\n')

    days = ctx.pick_days(5)
    days = days[days >= pd.Timestamp(cfg.start_date)]
    (out / 'rebalance.txt').write_text('\n'.join(ymd(d) for d in days) + '\n')

    # 交易狀態事件（排序與 events_by_code 相同）
    events = SS.events_by_code(ctx)
    snap = ctx.security_status or {}
    lines = []
    for code, rows in events.items():
        for e in rows:
            t = str(e.get('effective_time', '000000'))
            lines.append(f"{code} {e['effective_date'].replace('-', '')} {t} {e['status']}")
    (out / 'status.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    (out / 'listed.txt').write_text(str(snap.get('checked_for', '9999-12-31')).replace('-', '') + '\n'
                                    + '\n'.join(sorted(snap.get('listed', {}))) + '\n')

    # 下市估值：與 valuation.prepare_valuation 相同的狀態機，只輸出區間
    dl = []
    if cfg.delisted_valuation == 'zero':
        for code, rows in events.items():
            if code not in cols:
                continue
            state = False
            for i, e in enumerate(rows):
                if e['status'] == 'DELISTED':
                    state = True
                elif e['status'] == 'TRADABLE':
                    state = False
                if state:
                    end = rows[i + 1]['effective_date'].replace('-', '') if i + 1 < len(rows) else '-'
                    dl.append(f"{code} {e['effective_date'].replace('-', '')} {end}")
    (out / 'delisted.txt').write_text('\n'.join(dl) + '\n')

    # 公司行動：只留交易日上的事件，保持字典順序
    sessions = set(idx)
    corp = []
    for day, codes in ctx.corporate_events.items():
        if day not in sessions:
            continue
        for code, ev in codes.items():
            if code not in cols:
                continue
            cash = float(ev.get('cash', 0.) or 0.)
            pay = ev.get('payment')
            pay = ymd(pay) if pay is not None and pd.notna(pay) else '-'
            ratio = float(ev.get('ratio', 1.))
            kind = str(ev.get('kind', '-')) or '-'
            unresolved = 1 if 'unresolved_factor' in ev else 0
            corp.append(f'{ymd(day)} {code} {cash!r} {pay} {ratio!r} {kind} {unresolved}')
    (out / 'corp.txt').write_text('\n'.join(corp) + '\n')

    reg = delivery_registry(ctx.share_delivery_events)
    (out / 'delivery.txt').write_text('\n'.join(
        f"{code} {ymd(ex)} {ymd(r['tradable_date'])} {ymd(r['announced_on'])}" for (code, ex), r in reg.items()) + '\n')

    (out / 'meta.txt').write_text(
        f'days {len(idx)}\ncodes {len(cols)}\nstart_capital {cfg.start_capital!r}\nstart_date {pd.Timestamp(cfg.start_date).strftime("%Y%m%d")}\n')

    # Python 對照
    t1 = time.perf_counter()
    r = S.run_reference(ctx, weekday=5, mode='close', record=False)
    t_run = time.perf_counter() - t1
    nav = r['nav']
    with open(out / 'python_nav.csv', 'w') as fh:
        fh.write('date,nav,cash,stocks,receivables\n')
        for d, row in nav.iterrows():
            fh.write(f"{ymd(d)},{float(row['nav'])!r},{float(row['cash'])!r},{float(row['stocks'])!r},{float(row['receivables'])!r}\n")
    (out / 'python_time.txt').write_text(f'load_market {t_load:.3f}\nrun_reference {t_run:.3f}\nfinal {float(r["final"])!r}\ncagr {float(r["cagr"])!r}\nmdd {float(r["mdd"])!r}\n')

    # V7（SRc＋衰減 S45）用的訊號：STREAK、RMA3_6、targetA 連續天數（與 shadow_revenue.py 相同定義）
    sys.path.insert(0, str(ROOT / 'research_notes'))
    import shadow_revenue as SH
    streak, rma = SH.revenue_factors_daily(idx, pd.Index(cols))
    age = SH.signal_age(ctx.targetA).reindex(index=idx, columns=cols).fillna(0)
    f64('v7_streak.f64', streak.reindex(index=idx, columns=cols))
    f64('v7_rma.f64', rma.reindex(index=idx, columns=cols))
    f64('v7_age.f64', age)
    E, SIM = SH.patch_engine()
    dL = SH.lookup((age >= SH.AGE_S).astype(float) * (SH.AGE_M - 1) + 1)
    fS = lambda c, w: float(streak.at[w, c]) if c in streak.columns and w in streak.index else np.nan
    fR = lambda c, w: float(rma.at[w, c]) if c in rma.columns and w in rma.index else np.nan
    E._AM, E._LM = (lambda c, w, dm=1.0: dm * dL(c, w)), SH.sr_locker(fS, fR)
    t2 = time.perf_counter()
    r7 = SIM.run_reference(ctx, 5, 'close', record=False)
    with open(out / 'python_v7_nav.csv', 'w') as fh:
        fh.write('date,nav,cash,stocks,receivables\n')
        for d, row in r7['nav'].iterrows():
            fh.write(f"{ymd(d)},{float(row['nav'])!r},{float(row['cash'])!r},{float(row['stocks'])!r},{float(row['receivables'])!r}\n")
    print(f'V7 Python：{time.perf_counter() - t2:.1f}s，年化 {r7["cagr"]:.4%}，MDD {r7["mdd"]:.4%}')

    # 其他調倉星期（1～5）：調倉日清單與 Python 對照（V6、V7）
    def dump(path, res):
        with open(path, 'w') as fh:
            fh.write('date,nav,cash,stocks,receivables\n')
            for d, row in res['nav'].iterrows():
                fh.write(f"{ymd(d)},{float(row['nav'])!r},{float(row['cash'])!r},{float(row['stocks'])!r},{float(row['receivables'])!r}\n")
    for wd in range(1, 6):
        dd = ctx.pick_days(wd)
        dd = dd[dd >= pd.Timestamp(cfg.start_date)]
        (out / f'rebalance_w{wd}.txt').write_text('\n'.join(ymd(d) for d in dd) + '\n')
        if wd == 5:
            continue
        E._AM, E._LM = (lambda c, w, dm=1.0: 1.0), (lambda c, w, wr=None: 1.0)
        dump(out / f'python_nav_w{wd}.csv', SIM.run_reference(ctx, wd, 'close', record=False))
        E._AM, E._LM = (lambda c, w, dm=1.0: dm * dL(c, w)), SH.sr_locker(fS, fR)
        dump(out / f'python_v7_nav_w{wd}.csv', SIM.run_reference(ctx, wd, 'close', record=False))
        print(f'星期 {wd} Python 對照完成')
    E._AM = lambda c, w, dm=1.0: 1.0
    E._LM = lambda c, w, wr=None: 1.0
    print(f'匯出完成：{len(idx)} 天 x {len(cols)} 檔；load_market {t_load:.1f}s，run_reference {t_run:.2f}s，期末 {nav["nav"].iloc[-1]:,.2f}')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'rust_data')
