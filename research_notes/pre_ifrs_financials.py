"""研究用：補 2013 年 IFRS 以前（2007Q4～2012Q4）的季報股本、單季 ROE。

來源：公開資訊觀測站舊制（ROC GAAP）個別財報彙總表 t51sb07（資產負債）、t51sb08（損益）。
輸出 local_db/pre_ifrs_financials.csv：code, year, quarter, available, capital, equity, profit_ytd, roe
- available：法定申報期限（個別財報 Q1 4/30、Q2 8/31、Q3 10/31；年報 2010 年度以前次年 4/30、2011 起次年 3/31）
- roe：與正式程式 quarter_roe 同定義（單季淨利 / 期初期末平均權益 × 100）
不改正式程式，只供研究回測注入。
"""
import io, re, sys, time, zlib
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from v5_engine.official_sources import fetch  # noqa: E402

M = 'https://mopsov.twse.com.tw/mops/web/ajax_'
CACHE = ROOT / 'local_db' / 'pre_ifrs_raw'
OUT = ROOT / 'local_db' / 'pre_ifrs_financials.csv'
PERIODS = [(2007, 4)] + [(y, q) for y in range(2008, 2013) for q in (1, 2, 3, 4)]


def deadline(y, q):
    if q == 1: return pd.Timestamp(y, 4, 30)
    if q == 2: return pd.Timestamp(y, 8, 31)
    if q == 3: return pd.Timestamp(y, 10, 31)
    return pd.Timestamp(y + 1, 4, 30) if y <= 2010 else pd.Timestamp(y + 1, 3, 31)


def page(kind, market, y, q):
    CACHE.mkdir(parents=True, exist_ok=True)
    p = CACHE / f'{kind}_{market}_{y}Q{q}.html.z'
    if p.exists():
        return zlib.decompress(p.read_bytes()).decode('utf-8')
    for attempt in range(6):
        try:
            body = fetch(M + kind, {'step': '1', 'firstin': 'true', 'TYPEK': market,
                                    'year': str(y - 1911), 'season': f'{q:02d}'}, post=True)
            text = body.decode('utf-8')
            if '公司' not in text or len(text) < 20000:
                raise ValueError('內容過短，可能被擋')
            p.write_bytes(zlib.compress(body))
            time.sleep(6)
            return text
        except Exception as e:  # noqa: BLE001
            print('retry', kind, market, y, q, str(e)[:80], flush=True)
            time.sleep(30 * (attempt + 1))
    raise RuntimeError(f'抓不到 {kind} {market} {y}Q{q}')


def num(v):
    s = str(v).replace(',', '').strip()
    try:
        return float(s)
    except ValueError:
        return None


def rows(text, pick):
    got = {}
    for f in pd.read_html(io.StringIO(text)):
        f.columns = [re.sub(r'\s+', '', str(c[-1] if isinstance(c, tuple) else c)) for c in f.columns]
        if '公司代號' not in f.columns:
            continue
        cols = pick(list(f.columns))
        if cols is None:
            continue
        for r in f.to_dict('records'):
            code = str(r['公司代號']).removesuffix('.0')
            if re.fullmatch(r'[1-9]\d{3}', code):
                got[code] = {k: num(r[c]) for k, c in cols.items()}
    return got


def pick_balance(cols):
    cap = '股本' if '股本' in cols else None
    eq = next((c for c in cols if c in ('股東權益總計', '權益總計', '權益總額', '股東權益合計')), None)
    return {'capital': cap, 'equity': eq} if cap and eq else ({'equity': eq} if eq else None)


def pick_income(cols):
    c = next((c for c in cols if re.match(r'^本期.*淨(利|損)', c) and '每股' not in c), None)
    return {'profit_ytd': c} if c else None


def main():
    recs = []
    for market in ('sii', 'otc'):
        for y, q in PERIODS:
            bal = rows(page('t51sb07', market, y, q), pick_balance)
            inc = rows(page('t51sb08', market, y, q), pick_income)
            print(market, y, q, len(bal), len(inc), flush=True)
            for code in set(bal) | set(inc):
                recs.append(dict(code=code, year=y, quarter=q, available=deadline(y, q).date(),
                                 capital=bal.get(code, {}).get('capital'), equity=bal.get(code, {}).get('equity'),
                                 profit_ytd=inc.get(code, {}).get('profit_ytd')))
    d = pd.DataFrame(recs).drop_duplicates(['code', 'year', 'quarter'], keep='first')
    d = d.sort_values(['code', 'year', 'quarter']).reset_index(drop=True)
    roe = []
    key = {(r.code, r.year, r.quarter): r for r in d.itertuples()}
    for r in d.itertuples():
        py, pq = (r.year, r.quarter - 1) if r.quarter > 1 else (r.year - 1, 4)
        prev = key.get((r.code, py, pq))
        val = None
        if prev is not None and pd.notna(r.profit_ytd) and pd.notna(r.equity) and pd.notna(prev.equity):
            if r.quarter == 1:
                profit = r.profit_ytd
            else:
                profit = r.profit_ytd - prev.profit_ytd if pd.notna(prev.profit_ytd) else None
            avg = (r.equity + prev.equity) / 2
            if profit is not None and avg:
                val = profit / avg * 100
        roe.append(val)
    d['roe'] = roe
    d.to_csv(OUT, index=False, encoding='utf-8')
    print('寫入', OUT, len(d), flush=True)


if __name__ == '__main__':
    main()
