"""黃金輸出回歸檢查：改任何程式後，固定期間的每週選股、目標股數、成交與淨值必須與標準答案完全一致。

用法：
  python golden_check.py            比對（不一致就列出第一個差異並以非零代碼結束）
  python golden_check.py --update   重新產生標準答案（只在確認是資料修正或有意的規則變更時使用，並寫進 VERSION_HISTORY）
需要本機 local_db；只讀資料，不寫 output/。
"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GOLDEN = ROOT / 'tests' / 'golden' / 'v6_golden.json'
END = '2026-11-27'   # 固定期間終點：之後的資料每週都會新增，不納入比對


def snapshot():
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    import pandas as pd
    import v5_engine.security_status as SS
    # 固定期間不需要當週官方交易狀態；用已保存的檔案，避免連網
    SS.refresh_security_status = lambda *a, **k: json.loads((ROOT / 'output' / 'security_status.json').read_text(encoding='utf-8'))
    import v5_engine.market as M
    import v5_engine.simulation as S
    from v5_engine.config import StrategyConfig, REVENUE_WEIGHT_PERIODS
    # 用正式設定：換版的啟用日若誤填成過去日期，這裡會失敗
    ctx = M.load_market(StrategyConfig(revenue_weight_periods=REVENUE_WEIGHT_PERIODS), '.')
    end = pd.Timestamp(END)
    if ctx.close.index[-1] < end:
        raise SystemExit(f'本機資料只到 {ctx.close.index[-1].date()}，不足以比對到 {END}')
    r = S.run(ctx, end=end, record=True)
    weeks = []
    for p in r['weekly_plans']:
        if p['date'] > end:
            continue
        weeks.append({'date': str(p['date'].date()), 'nav': round(float(p['nav']), 2),
                      'cash': round(float(p['cash']), 2),
                      'targets': sorted([rec['code'], int(rec['target_sh'])] for rec in p['recs'])})
    t = r['trades_df']
    t = t[t['date'] <= end]
    trades = [[str(d.date()), str(c), str(s), int(n), round(float(px), 4)]
              for d, c, s, n, px in t[['date', 'code', 'side', 'shares', 'price']].itertuples(index=False)]
    nav = r['nav'].loc[:end, 'nav']
    digest = lambda x: hashlib.sha256(json.dumps(x, ensure_ascii=False).encode()).hexdigest()
    return {'end': END, 'final_nav': round(float(nav.iloc[-1]), 2), 'weeks': weeks,
            'trades_count': len(trades), 'trades_digest': digest(trades), 'trades': trades,
            'nav_digest': digest([round(float(v), 2) for v in nav.values])}


def first_diff(old, new):
    for key in ('end', 'final_nav', 'trades_count', 'nav_digest'):
        if old.get(key) != new.get(key):
            yield f'{key}：標準 {old.get(key)} → 現在 {new.get(key)}'
    ow, nw = {w['date']: w for w in old['weeks']}, {w['date']: w for w in new['weeks']}
    for d in sorted(set(ow) | set(nw)):
        if ow.get(d) != nw.get(d):
            yield f'第一個不同的調倉週 {d}：標準 {ow.get(d)}\n  現在 {nw.get(d)}'
            break
    for a, b in zip(old['trades'], new['trades']):
        if a != b:
            yield f'第一筆不同的成交：標準 {a} → 現在 {b}'
            break


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--update', action='store_true')
    args = ap.parse_args()
    new = snapshot()
    if args.update:
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(new, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        print(f'已更新標準答案：{len(new["weeks"])} 週、{new["trades_count"]} 筆成交、期末淨值 {new["final_nav"]:,.2f}')
        return
    if not GOLDEN.exists():
        raise SystemExit('找不到標準答案，請先執行 python golden_check.py --update')
    old = json.loads(GOLDEN.read_text(encoding='utf-8'))
    diffs = list(first_diff(old, new))
    if diffs:
        print('GOLDEN CHECK FAIL（固定期間結果改變；若是資料修正或有意的規則變更，確認後用 --update 並寫進版本紀錄）')
        print('\n'.join(diffs))
        sys.exit(1)
    print(f'GOLDEN CHECK PASS：{len(new["weeks"])} 週、{new["trades_count"]} 筆成交、期末淨值 {new["final_nav"]:,.2f} 完全一致')


if __name__ == '__main__':
    main()
