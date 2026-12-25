"""新因子第一關測試工具（規則見 research_notes/三關研究規則.md）。

  python research_notes/factor_lab.py prepare <資料夾>     匯出資料，2026-01-01 起全部切掉（約 1 分鐘）
  python research_notes/factor_lab.py prepare-full <資料夾> 全時期版：自 2009-01-01 起（需本機 local_db/pre_ifrs_financials.csv、
                                                          pre2013_revenue.csv，見 pre_ifrs_financials.py／pre2013_revenue.py）
  加 --refresh：連網重查配股入帳日並更新 share_delivery_snapshot.json（只在本機；平常一律讀存檔、不連網）
之後在暫存腳本使用：
  import sys; sys.path.insert(0, 'research_notes'); import factor_lab as L
  lab = L.Lab(r'<資料夾>')                       # 需要 cargo；RB_EXE 可指定已編譯的執行檔
  P = lab.panel                                  # close/open/high/low/adjusted/amount/target/rank/industry
  Y = lab.monthly(月頻寬表)                       # 依營收可用日對齊成日頻（index=PeriodIndex 月）
  r = lab.test('名稱', 主因子, {'鄰近A': 因子A, '鄰近B': 因子B})   # 因子越大越加碼
  r = lab.test_stack('名稱', 主因子, {'鄰近A': 因子A, '鄰近B': 因子B})   # 疊在「V6＋只用營收加速」上，對它比（雲端排程用這個）
  lab.correlations(因子)                         # 與 RMA3_6、COMP5 成分的候選內等級相關（test() 也會印）
因子只要用「當天收盤以前」的資料算，test() 會自己 shift(1)，不要再自行 shift。
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
END = pd.Timestamp('2025-12-31')          # 第一關最後一天；夜間研究不可改
YEARS = range(2015, 2026)
COST = 0.003
PLACEBO = 300
DELIVERY = ROOT / 'research_notes' / 'share_delivery_snapshot.json'
HEADER = ('name,max_hold,retention,tier1,tier2,c1,c2,c3,buffer,exp_min,exp_max,exp_aim,slip,shuffle_seed,'
          'v7,sr_top,sr_bot,sr_hi,sr_lo,age_s,age_m,sr_shuffle_seed')


def _row(name, v7=1, top=.7, bot=.3, hi=1.5, lo=.5, slip=0, seed=0):
    return f'{name},15,20,5,10,2.5,1.0,0.5,0.05,0.90,0.95,0.925,{slip},0,{v7},{top},{bot},{hi},{lo},45,1.0,{seed}'


def _full_period(out):
    """全時期：回測起點 2009-01-01；注入 IFRS 前股本／ROE 與 2007～2012 月營收（只在本次程序內，正式資料不動）。"""
    import v5_engine.config as C
    import v5_engine.market_store as MS
    import shadow_revenue as SH
    d = C.StrategyConfig.__init__.__defaults__
    C.StrategyConfig.__init__.__defaults__ = tuple('2009-01-01' if x == '2015-01-01' else x for x in d)
    db = out / 'revenue_full.sqlite3'
    shutil.copy(ROOT / 'local_db' / 'monthly_revenue.sqlite3', db)
    con = sqlite3.connect(db)
    old = pd.read_csv(ROOT / 'local_db' / 'pre2013_revenue.csv', dtype={'code': str})
    con.executemany('INSERT OR IGNORE INTO revenue VALUES (?,?,?,?,?,?,?,?,?)',
                    [(r.ym, r.code, r.market, r.name, None if pd.isna(r.revenue) else int(r.revenue),
                      None if pd.isna(r.last_year) else int(r.last_year), r.available, 'backfill', 'pre2013')
                     for r in old.itertuples()])
    con.commit(); con.close()
    SH.DB = db
    pre = pd.read_csv(ROOT / 'local_db' / 'pre_ifrs_financials.csv', dtype={'code': str}, parse_dates=['available'])
    orig = MS.MarketStore.financial

    def fin(self, name):
        f = orig(self, name)
        if name not in ('financial_statement:股本', 'fundamental_features:ROE稅後'):
            return f
        col = 'capital' if '股本' in name else 'roe'
        p = pre.dropna(subset=[col]).pivot_table(index='available', columns='code', values=col, aggfunc='last')
        s = self.base('price:收盤價').index
        p.index = pd.DatetimeIndex([s[min(s.searchsorted(x), len(s) - 1)] for x in p.index], name='date')
        p = p.groupby(level=0).last()
        p = p[p.index < f.index[0]]
        return pd.concat([p, f]).groupby(level=0).last().ffill()
    MS.MarketStore.financial = fin
    return db


def _delivery(refresh=False):
    """配股入帳日改讀存檔，不連網（雲端連證交所／櫃買會被擋，重試要等十幾分鐘）。refresh=True：連網重建存檔。"""
    import v5_engine.share_delivery as SD
    live = SD.resolve_deliveries

    def resolve(events, registered, cutoff, **k):
        if refresh:
            rec, st = live(events, registered, cutoff, **k)
            if st['status'] != 'PASS' and not all(s['ok'] for s in st['sources']):
                raise SystemExit('配股公告有來源抓不到，存檔不更新')
            DELIVERY.write_text(json.dumps(dict(as_of=st['as_of'], events=rec), ensure_ascii=False, indent=0, default=str) + '\n', encoding='utf-8')
            return rec, st
        d = json.loads(DELIVERY.read_text(encoding='utf-8'))
        return d['events'], dict(as_of=d['as_of'], status='SNAPSHOT', registered=len(d['events']))
    if refresh or DELIVERY.exists():
        SD.resolve_deliveries = resolve


def prepare(out, full=False, refresh=False):
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    os.chdir(ROOT)
    sys.path[:0] = [str(ROOT / 'research_notes' / 'rust_backtest'), str(ROOT / 'research_notes'), str(ROOT)]
    rev_db = _full_period(out) if full else 'local_db/monthly_revenue.sqlite3'
    import export_data as X
    import v5_engine.market as M
    import v5_engine.simulation as S
    _delivery(refresh)
    box = {}
    load = M.load_market

    def keep(*a, **k):
        box['ctx'] = load(*a, **k)
        if full:
            import pay_dates
            print('推定入帳日：現金 %d 筆、配股 %d 筆' % pay_dates.fill(box['ctx']))
        return box['ctx']
    M.load_market = keep
    stub = pd.DataFrame({k: [0.] for k in ('nav', 'cash', 'stocks', 'receivables')}, index=[END])
    S.run_reference = lambda *a, **k: dict(nav=stub, final=0., cagr=0., mdd=0.)   # 只要匯出，不跑全期回測
    X.main(out)
    ctx = box['ctx']

    days = [l.split()[0] for l in (out / 'dates.txt').read_text().splitlines()]
    codes = (out / 'codes.txt').read_text().split()
    full, n, nc = len(days), sum(d <= END.strftime('%Y%m%d') for d in days), len(codes)
    for f in list(out.glob('*.f64')) + list(out.glob('*.u8')):
        size = f.stat().st_size // (full * nc)
        with open(f, 'r+b') as fh:
            fh.truncate(n * nc * size)
    last = days[n - 1]

    def cut(name, col=0):
        p = out / name
        lines = [l for l in p.read_text(encoding='utf-8').splitlines() if l.strip()]
        p.write_text('\n'.join(l for l in lines if l.split()[col] <= last) + '\n', encoding='utf-8')
    cut('dates.txt')
    cut('corp.txt')
    for f in out.glob('rebalance*.txt'):
        cut(f.name)
    cut('status.txt', 1)
    cut('delisted.txt', 1)
    p = out / 'meta.txt'
    p.write_text(p.read_text().replace(f'days {full}\n', f'days {n}\n'))
    for f in out.glob('python_*'):
        f.unlink()

    idx = ctx.close.index[:n]
    amount = pd.read_feather('local_db/amount.feather').set_index('date')
    amount.index = pd.to_datetime(amount.index)
    amount.columns = amount.columns.astype(str)
    fr = lambda x: x.reindex(index=idx, columns=codes)
    panel = {'close': fr(ctx.close), 'open': fr(ctx.open_), 'high': fr(ctx.high), 'low': fr(ctx.low),
             'adjusted': fr(ctx.adjusted_close), 'rank': fr(ctx.a_rank_scores),
             'target': fr(ctx.targetA).fillna(False).astype(bool), 'cap_ok': fr(ctx.cap_ok).fillna(True).astype(bool),
             'amount': fr(amount).apply(pd.to_numeric, errors='coerce').astype(float)}
    info = pd.read_feather('local_db/basic_info.feather').drop_duplicates('stock_id')
    panel['industry'] = info.set_index(info.stock_id.astype(str))['產業類別'].reindex(codes)
    pd.to_pickle(panel, out / 'panel.pkl')
    con = sqlite3.connect(rev_db)
    rev = pd.read_sql('SELECT ym, code, revenue, available FROM revenue WHERE available <= ?', con, params=[END.strftime('%Y-%m-%d')])
    con.close()
    rev.to_pickle(out / 'revenue.pkl')
    print(f'完成：{idx[0].date()}～{idx[-1].date()}，{n} 天 x {nc} 檔')


class Lab:
    def __init__(self, folder, workers=4):
        self.dir, self.workers = Path(folder).resolve(), workers
        self.panel = pd.read_pickle(self.dir / 'panel.pkl')
        self.index, self.codes = self.panel['close'].index, list(self.panel['close'].columns)
        self.full = (self.dir / 'revenue_full.sqlite3').exists()   # prepare-full 才有
        global YEARS
        YEARS = range(2009 if self.full else 2015, 2026)
        assert self.index[-1] <= END, '資料含 2026 年以後，違反第一關規則'
        r = pd.read_pickle(self.dir / 'revenue.pkl')
        r['ym'] = pd.PeriodIndex(r.ym, freq='M')
        months = pd.period_range(r.ym.min(), r.ym.max(), freq='M')
        self.revenue = r.pivot(index='ym', columns='code', values='revenue').astype(float).reindex(months)
        self._available = r.pivot(index='ym', columns='code', values='available').reindex(months).apply(pd.to_datetime)
        self.exe = os.environ.get('RB_EXE') or self._build()
        nan = np.full((len(self.index), len(self.codes)), np.nan)
        base = self._sweep(nan, [_row('V6', 0), _row('V7空', 1), _row('V6成本', 0, slip=COST)])
        self.base = {w: base[w] for w in base}
        for w in base:
            assert np.allclose(base[w]['V6'], base[w]['V7空'], rtol=0, atol=1e-6), '空因子必須等於 V6'
        m = pd.DataFrame({w: self._metric(base[w]['V6']) for w in base}).T
        print('V6 基準 2015～2025 五日平均：年化 %.2f MDD %.2f' % (m.cagr.mean(), m.mdd.mean()) + ('；2009～2014 %.2f' % m.s0.mean() if self.full else ''))

    def _build(self):
        target = Path(tempfile.gettempdir()) / 'rb_target'
        env = {**os.environ, 'CARGO_TARGET_DIR': str(target)}
        subprocess.run(['cargo', 'build', '--release', '--manifest-path', str(ROOT / 'research_notes/rust_backtest/Cargo.toml')],
                       check=True, env=env, capture_output=True)
        return str(target / 'release' / ('rust_backtest.exe' if os.name == 'nt' else 'rust_backtest'))

    def monthly(self, table):
        """月頻 → 日頻：可用日當天（或之後首個交易日）生效，最多沿用 70 個交易日；test() 會再 shift(1)。"""
        s = table.replace([np.inf, -np.inf], np.nan).stack().rename('v')
        a = self._available.stack().rename('a')
        a.index.names = s.index.names = ['ym', 'code']
        d = pd.concat([s, a], axis=1, join='inner').dropna().reset_index()
        p = self.index.searchsorted(d.a.values)
        d = d[p < len(self.index)].assign(day=self.index[p[p < len(self.index)]])
        d = d.sort_values(['day', 'ym']).drop_duplicates(['day', 'code'], keep='last')
        return d.pivot(index='day', columns='code', values='v').reindex(self.index).ffill(limit=70).reindex(columns=self.codes)

    def _sweep(self, values, rows, within=True, rma=False, target=None):
        """rma=True：同時帶入營收加速 RMA3_6（兩係數相乘截 0.5～1.5）；打亂代號時只打亂 values。
        target：換掉候選名單（賣出規則測試用）；不給就用原名單。"""
        work = Path(tempfile.mkdtemp(dir=self.dir.parent, prefix='lab_'))
        try:
            for f in self.dir.iterdir():
                if f.suffix in ('.f64', '.u8', '.txt') and f.name not in ('v7_streak.f64', 'v7_rma.f64') and not (target is not None and f.name == 'target_a.u8'):
                    os.link(f, work / f.name)
            if target is not None:
                np.ascontiguousarray(target, dtype='u1').tofile(work / 'target_a.u8')
            np.ascontiguousarray(values, dtype='<f8').tofile(work / 'v7_streak.f64')
            if rma:
                os.link(self.dir / 'v7_rma.f64', work / 'v7_rma.f64')
            else:
                np.full(values.shape, np.nan, dtype='<f8').tofile(work / 'v7_rma.f64')
            (work / 'p.csv').write_text('\n'.join([HEADER] + rows) + '\n', encoding='utf-8')
            names = [r.split(',')[0] for r in rows]

            def go(w):
                out = work / f'o{w}.csv'
                r = subprocess.run([self.exe, str(work), 'sweep', str(work / 'p.csv'), '1', str(out)], capture_output=True,
                                   env={**os.environ, 'RB_WEEKDAY': str(w), 'RB_PERM_WITHIN': '1' if within else '0', 'RB_KEEP_RMA': '1' if rma else '0',
                                        **({'RB_LOG_UNRESOLVED': str(self.dir / 'unresolved.txt')} if self.full else {})})
                if r.returncode:
                    raise RuntimeError(r.stderr.decode('utf-8', 'replace')[-800:])
                days = pd.to_datetime((work / f'o{w}.dates.txt').read_text().split())
                nav = np.fromfile(work / f'o{w}.nav.f64').reshape(len(rows), -1)
                bad = [n for n, x in zip(names, np.isnan(nav).any(axis=1)) if x]
                # 全時期模式：安慰劑組偶有模擬失敗（2015 前資料缺口），略過並計數；主要組別失敗仍中止
                if bad and (not self.full or any(not (n[0] == 'p' and n[1:].isdigit()) for n in bad)):
                    raise RuntimeError('有模擬失敗的組別：' + out.read_text(encoding='utf-8')[-400:])
                keep = [i for i, n in enumerate(names) if n not in bad]
                return w, pd.DataFrame(nav[keep].T, index=days, columns=[names[i] for i in keep])
            with ThreadPoolExecutor(self.workers) as ex:
                return dict(ex.map(go, range(1, 6)))
        finally:
            shutil.rmtree(work, ignore_errors=True)

    @staticmethod
    def _metric(nav):
        full = np.concatenate([[100000.], nav.to_numpy()])
        days = nav.index

        def cagr(lo, hi):
            m = np.where((days.year >= lo) & (days.year <= hi))[0]
            start = days[m[0] - 1] if m[0] else days[0]
            return ((full[m[-1] + 1] / full[m[0]]) ** (365.25 / (days[m[-1]] - start).days) - 1) * 100
        out = dict(cagr=cagr(2015, 2025), mdd=(full / np.maximum.accumulate(full) - 1).min() * 100,
                   s1=cagr(2015, 2020), s2=cagr(2021, 2025))
        if days[0].year < 2015:   # 全時期模式（回測自 2009 起）
            out['s0'] = cagr(2009, 2014)
        logs = {y: np.log(full[np.where(days.year == y)[0][-1] + 1] / full[np.where(days.year == y)[0][0]]) for y in YEARS}
        core = {y: v for y, v in logs.items() if y >= 2015}
        out['ex2020'] = (np.exp(sum(v for y, v in core.items() if y != 2020) / (len(core) - 1)) - 1) * 100
        out.update({f'y{y}': (np.exp(v) - 1) * 100 for y, v in logs.items()})
        return out

    def _delta(self, res, name, base='V6'):
        a = pd.DataFrame({w: self._metric(res[w][name]) for w in res}).T
        b = pd.DataFrame({w: self._metric(self.base[w][base]) for w in res}).T
        return a - b, a

    def references(self):
        """現有候選因子（皆已 shift(1)，越大越加碼）：RMA3_6 與 COMP5 五成分（定義同 12-21 研究）。"""
        if getattr(self, '_refs', None) is not None:
            return self._refs
        P, idx, codes = self.panel, self.index, self.codes
        sh = lambda x: x.reindex(index=idx, columns=codes).astype(float).replace([np.inf, -np.inf], np.nan).shift(1)
        refs = {}
        p = self.dir / 'v7_rma.f64'
        if p.exists():
            refs['RMA3_6'] = pd.DataFrame(np.fromfile(p).reshape(len(idx), len(codes)), index=idx, columns=codes)
        adj = P['adjusted']; f = adj / P['close']; ah, al = P['high'] * f, P['low'] * f
        up = (al > ah.shift(1)).astype(float).where(ah.shift(1).notna() & al.notna())
        dn = (ah < al.shift(1)).astype(float).where(al.shift(1).notna() & ah.notna())
        refs['C90'] = sh((up - dn).rolling(90, min_periods=72).sum())
        try:
            info = pd.read_feather(ROOT / 'local_db' / 'basic_info.feather').drop_duplicates('stock_id')
            info.index = info.stock_id.astype(str)
            td = lambda k: pd.to_datetime(info[k], errors='coerce')
            pre = ((td('上市日期').fillna(td('上櫃日期')) - td('成立日期')).dt.days / 365.25).reindex(codes)
            refs['PREIPO'] = pd.DataFrame(np.tile(pre.to_numpy(), (len(idx), 1)), index=idx, columns=codes)
        except Exception:
            pass
        r = np.log(adj).diff()
        beat = r.gt(r.mean(axis=1), axis=0).astype(float).where(r.notna())
        refs['L375−'] = sh(-beat.rolling(375, min_periods=300).mean())
        refs['F500−'] = sh(-P['target'].astype(float).shift(20).rolling(500, min_periods=400).mean())
        refs['SKEW60−'] = sh(-r.rolling(60, min_periods=48).skew())
        self._refs = refs
        return refs

    def correlations(self, factor, step=5):
        """新因子（test 同樣 shift(1)）與現有候選因子在 targetA 候選內的平均截面等級相關（每 step 個交易日取一天）。
        只供排序與標註「預期重疊」，不作過關依據。"""
        x = factor.reindex(index=self.index, columns=self.codes).astype(float).replace([np.inf, -np.inf], np.nan).shift(1).to_numpy()
        tgt = self.panel['target'].to_numpy()
        out = {}
        for k, ref in self.references().items():
            y = ref.to_numpy(); cs = []
            for i in range(0, len(self.index), step):
                m = tgt[i] & np.isfinite(x[i]) & np.isfinite(y[i])
                if m.sum() >= 20:
                    a = pd.Series(x[i][m]).rank().to_numpy(); b = pd.Series(y[i][m]).rank().to_numpy()
                    if a.std() > 0 and b.std() > 0:
                        cs.append(np.corrcoef(a, b)[0, 1])
            out[k] = float(np.mean(cs)) if cs else float('nan')
        return out

    def test(self, name, factor, neighbors, verbose=True):
        """主因子跑全部檢查，鄰近值只看方向。回傳 dict，並印出八項判定。"""
        corr = self.correlations(factor)
        prep = lambda f: f.reindex(index=self.index, columns=self.codes).astype(float).replace([np.inf, -np.inf], np.nan).shift(1).to_numpy()
        rows = [_row('主'), _row('反向', hi=.5, lo=1.5), _row('80/20', top=.8, bot=.2), _row('×1.3', hi=1.3, lo=.7), _row('成本', slip=COST)]
        fake = [_row(f'p{i}', seed=i) for i in range(1, PLACEBO + 1)]
        values = prep(factor)
        res = self._sweep(values, rows + fake)
        res2 = self._sweep(values, fake, within=False)
        d, a = self._delta(res, '主')
        mean = lambda n, base='V6': self._delta(res, n, base)[0].cagr.mean()
        near = {k: self._delta(self._sweep(prep(f), [_row('主')]), '主')[0].cagr.mean() for k, f in neighbors.items()}
        near.update({'80/20': mean('80/20'), '×1.3/×0.7': mean('×1.3')})
        ok1 = [i for i in range(1, PLACEBO + 1) if all(f'p{i}' in res[w] for w in res)]
        ok2 = [i for i in range(1, PLACEBO + 1) if all(f'p{i}' in res2[w] for w in res2)]
        if len(ok1) < PLACEBO or len(ok2) < PLACEBO:
            print(f'  安慰劑有效組數：每週打亂 {len(ok1)}／打亂代號 {len(ok2)}（共 {PLACEBO}）')
        pl = np.array([mean(f'p{i}') for i in ok1])
        pl2 = np.array([self._delta(res2, f'p{i}')[0].cagr.mean() for i in ok2])
        m = d.mean()
        years = {y: m[f'y{y}'] for y in YEARS}
        tgt = self.panel['target'].to_numpy()
        out = dict(name=name, cagr=a.cagr.mean(), mdd=a.mdd.mean(), d_cagr=m.cagr, d_mdd=m.mdd, days_won=int((d.cagr > 0).sum()),
                   s1=m.s1, s2=m.s2, ex2020=m.ex2020, years_won=sum(v > 0 for y, v in years.items() if y >= 2015), reverse=mean('反向'),
                   near=near, cost=mean('成本', 'V6成本'), p=(np.sum(pl >= m.cagr) + 1) / (len(pl) + 1),
                   p_code=(np.sum(pl2 >= m.cagr) + 1) / (len(pl2) + 1), placebo95=float(np.quantile(pl, .95)),
                   placebo95_code=float(np.quantile(pl2, .95)), coverage=float(np.isfinite(values[tgt]).mean()), years=years)
        out['checks'] = {
            '1 年化 ≥+1.5 且至少 4 個調倉日贏': out['d_cagr'] >= 1.5 and out['days_won'] >= 4,
            '2 兩段都正': out['s1'] > 0 and out['s2'] > 0,
            '3 鄰近值全正': min(near.values()) > 0,
            '4 反向為負': out['reverse'] < 0,
            '5 安慰劑：每週打亂 p ≤0.01、打亂代號 p ≤0.05': out['p'] <= .01 and out['p_code'] <= .05,
            '6 扣 2020 仍正且 ≥7 年贏': out['ex2020'] > 0 and out['years_won'] >= 7,
            '7 回撤不深超過 1 點': out['d_mdd'] >= -1.,
            '8 每邊多 0.3% 成本仍正': out['cost'] > 0}
        if self.full:
            out['s0'] = m.s0
            out['years_won_full'] = sum(v > 0 for v in years.values())
            out['checks']['9 全時期：2009～2014 段為正'] = out['s0'] > 0
            out['checks']['10 全時期：17 年中至少 11 年贏'] = out['years_won_full'] >= 11
        out['passed'] = all(out['checks'].values())
        out['corr'] = corr
        out['overlap'] = [k for k, v in corr.items() if abs(v) >= .5]
        if verbose:
            f = lambda x: f'{x:+.2f}'
            print(f"\n[{name}] 年化 {out['cagr']:.1f}（{f(out['d_cagr'])}，{out['days_won']}/5 日贏）MDD {out['mdd']:.1f}（{f(out['d_mdd'])}）"
                  f" 兩段 {f(out['s1'])}／{f(out['s2'])} 扣2020 {f(out['ex2020'])} 贏 {out['years_won']}/11 年 反向 {f(out['reverse'])}"
                  f" 成本 {f(out['cost'])} 每週打亂 p={out['p']:.3f}（95% {f(out['placebo95'])}）打亂代號 p={out['p_code']:.3f}（95% {f(out['placebo95_code'])}）有值 {out['coverage']:.0%}")
            print('  鄰近 ' + '、'.join(f'{k} {f(v)}' for k, v in near.items()))
            print('  分年 ' + ' '.join(f'{y}:{v:+.0f}' for y, v in years.items()))
            if self.full:
                print(f"  全時期 2009～2014 {f(out['s0'])}，贏 {out['years_won_full']}/17 年")
            print('  候選內相關 ' + '、'.join(f'{k} {v:+.2f}' for k, v in corr.items())
                  + ('（預期重疊：' + '、'.join(out['overlap']) + '）' if out['overlap'] else ''))
            bad = [k for k, v in out['checks'].items() if not v]
            print('  → 第一關' + ('通過' if out['passed'] else '未過：' + '；'.join(bad)), flush=True)
        return out


    def test_stack(self, name, factor, neighbors, verbose=True):
        """新因子疊在「V6＋只用營收加速」上，全部對「V6＋只用營收加速」比。鄰近值只看方向。印出九項判定（全時期資料為十一項）。"""
        corr = self.correlations(factor)
        prep = lambda f: f.reindex(index=self.index, columns=self.codes).astype(float).replace([np.inf, -np.inf], np.nan).shift(1).to_numpy()
        values = prep(factor)
        base = self._sweep(np.full(values.shape, np.nan), [_row('底'), _row('底成本', slip=COST)], rma=True)
        tab = lambda res, n: pd.DataFrame({w: self._metric(res[w][n]) for w in res}).T
        b, bc = tab(base, '底'), tab(base, '底成本')
        res = self._sweep(values, [_row('主'), _row('成本', slip=COST)] + [_row(f'p{i}', seed=i) for i in range(1, PLACEBO + 1)], within=False, rma=True)
        a = tab(res, '主'); d = a - b; m = d.mean()
        one = lambda f: (tab(self._sweep(prep(f), [_row('主')], rma=True), '主') - b).cagr.mean()
        near = {k: one(f) for k, f in neighbors.items()}
        pl = np.array([(tab(res, f'p{i}') - b).cagr.mean() for i in range(1, PLACEBO + 1) if all(f'p{i}' in res[w] for w in res)])
        years = {y: m[f'y{y}'] for y in YEARS}
        out = dict(name=name, base=b.cagr.mean(), base_mdd=b.mdd.mean(), cagr=a.cagr.mean(), mdd=a.mdd.mean(), d_cagr=m.cagr, d_mdd=m.mdd,
                   days_won=int((d.cagr > 0).sum()), s1=m.s1, s2=m.s2, ex2020=m.ex2020, years=years, near=near, reverse=one(-factor),
                   years_won=sum(v > 0 for y, v in years.items() if y >= 2015), cost=(tab(res, '成本') - bc).cagr.mean(),
                   p_code=(np.sum(pl >= m.cagr) + 1) / (len(pl) + 1), placebo95_code=float(np.quantile(pl, .95)), corr=corr)
        out['checks'] = {
            '1 年化 ≥+1.5 且至少 4 個調倉日贏': out['d_cagr'] >= 1.5 and out['days_won'] >= 4,
            '2 兩段都正': out['s1'] > 0 and out['s2'] > 0,
            '3 鄰近值全正（至少 2 個）': len(near) >= 2 and min(near.values()) > 0,
            '4 反向為負': out['reverse'] < 0,
            '5 只打亂新因子代號 p ≤0.05': out['p_code'] <= .05,
            '6 扣 2020 仍正': out['ex2020'] > 0,
            '7 11 年中至少 7 年贏': out['years_won'] >= 7,
            '8 回撤不深超過 1 點': out['d_mdd'] >= -1.,
            '9 每邊多 0.3% 成本仍正': out['cost'] > 0}
        if self.full:
            out['s0'], out['years_won_full'] = m.s0, sum(v > 0 for v in years.values())
            out['checks']['10 全時期：2009～2014 段為正'] = out['s0'] > 0
            out['checks']['11 全時期：17 年中至少 11 年贏'] = out['years_won_full'] >= 11
        out['passed'] = all(out['checks'].values())
        if verbose:
            f = lambda x: f'{x:+.2f}'
            print(f"\n[{name}｜疊在 V6＋營收加速] 底 {out['base']:.2f}／{out['base_mdd']:.2f} → {out['cagr']:.2f}／{out['mdd']:.2f}（年化 {f(out['d_cagr'])}，{out['days_won']}/5 日贏；回撤 {f(out['d_mdd'])}）"
                  f" 兩段 {f(out['s1'])}／{f(out['s2'])} 扣2020 {f(out['ex2020'])} 贏 {out['years_won']}/11 年 反向 {f(out['reverse'])} 成本 {f(out['cost'])}"
                  f" 打亂代號 p={out['p_code']:.3f}（95% {f(out['placebo95_code'])}，{len(pl)} 組）")
            print('  鄰近 ' + '、'.join(f'{k} {f(v)}' for k, v in near.items()))
            print('  分年 ' + ' '.join(f'{y}:{v:+.0f}' for y, v in years.items()))
            if self.full:
                print(f"  全時期 2009～2014 {f(out['s0'])}，贏 {out['years_won_full']}/17 年")
            print('  候選內相關 ' + '、'.join(f'{k} {v:+.2f}' for k, v in corr.items()))
            print('  → 疊加關' + ('通過' if out['passed'] else '未過：' + '；'.join(k for k, v in out['checks'].items() if not v)), flush=True)
        return out


    def _trigger(self):
        """V6 買進訊號的價格部分（RSI120>55、RSI60<75、RSI20 三日漲逾 2%、連三日 >75，皆前一日）。ROE 與流動性由原候選名單代表。"""
        if getattr(self, '_trig', None) is None:
            c = self.panel['adjusted'].astype(float)
            d = c.diff()

            def rsi(n):
                w = lambda x: x.ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
                return 100 - 100 / (1 + w(d.clip(lower=0)) / w((-d).clip(lower=0)))
            r = rsi(20)
            ok = (rsi(120) > 55) & (rsi(60) < 75) & (r.pct_change(3, fill_method=None) > .02) & ((r > 75).rolling(3).sum() == 3)
            self._trig = ok.shift(1).fillna(False).to_numpy(bool)
        return self._trig

    def _apply_exit(self, signal):
        """signal（已對齊到生效日）為真就離開候選名單，等下一次新的買進訊號才回來（與 V6 原本賣出後的買回方式相同）。"""
        tgt, buy = self.panel['target'].to_numpy(bool), self._trigger()
        out, on = np.zeros_like(tgt), np.zeros(tgt.shape[1], bool)
        prev = on
        for t in range(len(tgt)):
            on = (on | buy[t] | ~prev) & tgt[t] & ~signal[t]
            out[t], prev = on, tgt[t]
        return out

    def test_exit(self, name, signal, neighbors, runs=60, verbose=True):
        """賣出規則疊在「V6＋只用營收加速」上。signal：布林表，T 日收盤後可知的「該賣」；工具自動 shift(1)，不要重複 shift。
        賣出後要等新的買進訊號才買回。neighbors：{名稱: 布林表}，至少 2 個。
        安慰劑：每次賣出改成同一天隨機賣另一檔候選股，共 runs 組。印出九項判定（全時期資料為十一項）。"""
        nan = np.full((len(self.index), len(self.codes)), np.nan)
        tgt = self.panel['target'].to_numpy(bool)
        prep = lambda s: s.reindex(index=self.index, columns=self.codes).astype(float).shift(1).fillna(0).to_numpy() > 0
        tab = lambda res, n: pd.DataFrame({w: self._metric(res[w][n]) for w in res}).T
        rows = [_row('底'), _row('底成本', slip=COST)]
        run = lambda s: self._sweep(nan, rows, rma=True, target=self._apply_exit(s))
        base = self._sweep(nan, rows, rma=True)
        b, bc = tab(base, '底'), tab(base, '底成本')
        sig = prep(signal)
        eff = sig & tgt
        first = eff & ~np.vstack([np.zeros((1, eff.shape[1]), bool), eff[:-1]])
        res = run(sig)
        a = tab(res, '底')
        d = a - b
        m = d.mean()
        near = {k: (tab(run(prep(s)), '底') - b).cagr.mean() for k, s in neighbors.items()}
        rng, pl, failed = np.random.default_rng(1225), [], 0
        for _ in range(runs):
            z = np.zeros_like(first)
            for t in np.flatnonzero(first.any(axis=1)):
                pool = np.flatnonzero(tgt[t])
                z[t, rng.choice(pool, int(first[t].sum()), replace=False)] = True
            try:
                pl.append((tab(self._sweep(nan, rows[:1], rma=True, target=self._apply_exit(z)), '底') - b).cagr.mean())
            except RuntimeError:
                failed += 1
        pl = np.array(pl)
        years = {y: m[f'y{y}'] for y in YEARS}
        since = np.asarray(self.index.year >= YEARS[0])
        out = dict(name=name, base=b.cagr.mean(), base_mdd=b.mdd.mean(), cagr=a.cagr.mean(), mdd=a.mdd.mean(), d_cagr=m.cagr, d_mdd=m.mdd,
                   days_won=int((d.cagr > 0).sum()), s1=m.s1, s2=m.s2, ex2020=m.ex2020, years=years, near=near, sells=int(first[since].sum()),
                   years_won=sum(v > 0 for y, v in years.items() if y >= 2015), cost=(tab(res, '底成本') - bc).cagr.mean(),
                   p_random=(np.sum(pl >= m.cagr) + 1) / (len(pl) + 1), random95=float(np.quantile(pl, .95)), failed=failed)
        out['checks'] = {
            '1 年化 ≥+1.5 且至少 4 個調倉日贏': out['d_cagr'] >= 1.5 and out['days_won'] >= 4,
            '2 兩段都正': out['s1'] > 0 and out['s2'] > 0,
            '3 鄰近值全正（至少 2 個）': len(near) >= 2 and min(near.values()) > 0,
            '4 賣出至少 100 次': out['sells'] >= 100,
            '5 贏過隨機賣出 p ≤0.05': out['p_random'] <= .05 and failed <= runs // 10,
            '6 扣 2020 仍正': out['ex2020'] > 0,
            '7 11 年中至少 7 年贏': out['years_won'] >= 7,
            '8 回撤不深超過 1 點': out['d_mdd'] >= -1.,
            '9 每邊多 0.3% 成本仍正': out['cost'] > 0}
        if self.full:
            out['s0'], out['years_won_full'] = m.s0, sum(v > 0 for v in years.values())
            out['checks']['10 全時期：2009～2014 段為正'] = out['s0'] > 0
            out['checks']['11 全時期：17 年中至少 11 年贏'] = out['years_won_full'] >= 11
        out['passed'] = all(out['checks'].values())
        if verbose:
            f = lambda x: f'{x:+.2f}'
            print(f"\n[{name}｜賣出規則，疊在 V6＋營收加速] 底 {out['base']:.2f}／{out['base_mdd']:.2f} → {out['cagr']:.2f}／{out['mdd']:.2f}（年化 {f(out['d_cagr'])}，{out['days_won']}/5 日贏；回撤 {f(out['d_mdd'])}）"
                  f" 兩段 {f(out['s1'])}／{f(out['s2'])} 扣2020 {f(out['ex2020'])} 贏 {out['years_won']}/11 年 成本 {f(out['cost'])} 候選內賣出 {out['sells']} 次"
                  f" 隨機賣出 p={out['p_random']:.3f}（95% {f(out['random95'])}，{len(pl)} 組，中止 {failed}）")
            print('  鄰近 ' + '、'.join(f'{k} {f(v)}' for k, v in near.items()))
            print('  分年 ' + ' '.join(f'{y}:{v:+.0f}' for y, v in years.items()))
            if self.full:
                print(f"  全時期 2009～2014 {f(out['s0'])}，贏 {out['years_won_full']}/17 年")
            print('  → 賣出關' + ('通過' if out['passed'] else '未過：' + '；'.join(k for k, v in out['checks'].items() if not v)), flush=True)
        return out


if __name__ == '__main__':
    if len(sys.argv) in (3, 4) and sys.argv[1] in ('prepare', 'prepare-full') and sys.argv[3:] in ([], ['--refresh']):
        prepare(sys.argv[2], full=sys.argv[1] == 'prepare-full', refresh=bool(sys.argv[3:]))
    else:
        raise SystemExit(__doc__)
