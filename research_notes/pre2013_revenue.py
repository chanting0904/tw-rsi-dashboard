"""研究用：補 2007-01～2012-12 月營收（觀測站月報表，與 monthly_revenue.py 同來源、同解析）。

輸出 local_db/pre2013_revenue.csv：ym, code, market, name, revenue, last_year, available
available 與正式補歷史相同：法定期限次月 10 日 → 次月 11 日起可用。
民國 98 年以前網頁沒有 _0/_1 後綴（本國外國同頁）。只供研究回測注入，不寫入正式資料庫。
"""
import sys, time
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import monthly_revenue as MR  # noqa: E402

OUT = ROOT / 'local_db' / 'pre2013_revenue.csv'
MIN = {'sii': 600, 'otc': 450}


def old_fetch(market, y, m, s):
    url = f'https://mopsov.twse.com.tw/nas/t21/{market}/t21sc03_{y - 1911}_{m}.html'
    for attempt in range(5):
        try:
            r = s.get(url, timeout=60)
            r.raise_for_status()
            return {c: (n, rev, ly) for c, n, rev, ly in MR.parse(r.content.decode('cp950', 'replace'))}
        except Exception as e:  # noqa: BLE001
            print('retry', url, str(e)[:60], flush=True)
            time.sleep(20 * (attempt + 1))
    raise RuntimeError(url)


def main():
    s = MR.session()
    done = pd.read_csv(OUT, dtype={'code': str}) if OUT.exists() else pd.DataFrame()
    have = set(zip(done.get('ym', []), done.get('market', [])))
    recs = done.to_dict('records')
    for y in range(2007, 2013):
        for m in range(1, 13):
            ym = f'{y}-{m:02d}'
            for market in ('sii', 'otc'):
                if (ym, market) in have:
                    continue
                time.sleep(3)
                rows = old_fetch(market, y, m, s) if y <= 2009 else MR.fetch(market, y, m, s, pause=3)
                if not rows or len(rows) < MIN[market]:
                    raise SystemExit(f'{market} {ym} 只抓到 {len(rows or {})} 筆')
                av = MR.deadline(y, m).isoformat()
                recs += [dict(ym=ym, code=c, market=market, name=n, revenue=rev, last_year=ly, available=av)
                         for c, (n, rev, ly) in rows.items()]
                print(market, ym, len(rows), flush=True)
            pd.DataFrame(recs).to_csv(OUT, index=False, encoding='utf-8')
    print('寫入', OUT, len(recs), flush=True)


if __name__ == '__main__':
    main()
