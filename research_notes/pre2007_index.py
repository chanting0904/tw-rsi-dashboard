"""研究用：發行量加權股價報酬指數（含息大盤）日資料 2003-01～2008-12 → local_db/taiex_tr_2003_2008.csv（可中斷續抓）。"""
import csv, time
from pathlib import Path
import pandas as pd
import requests

OUT = Path(__file__).resolve().parents[1] / 'local_db' / 'taiex_tr_2003_2008.csv'


def main():
    have = {d[:7] for d in pd.read_csv(OUT, header=None, dtype=str)[0]} if OUT.exists() else set()
    s = requests.Session()
    s.headers['User-Agent'] = 'Mozilla/5.0'
    for m in pd.period_range('2003-01', '2008-12', freq='M'):
        if str(m) in have:
            continue
        for k in range(5):
            time.sleep(2 + 20 * k)
            try:
                j = s.get(f'https://www.twse.com.tw/rwd/zh/TAIEX/MFI94U?date={m.strftime("%Y%m")}01&response=json', timeout=30).json()
                rows = []
                for d, v in j['data']:
                    y, mo, da = d.strip().split('/')
                    rows.append([f'{int(y) + 1911}-{mo}-{da}', float(v.replace(',', ''))])
                assert rows and all(r[0][:7] == str(m) for r in rows)
                break
            except Exception as e:  # noqa: BLE001
                print('重試', m, type(e).__name__, flush=True)
        else:
            raise SystemExit(f'連續失敗 {m}')
        with OUT.open('a', newline='', encoding='utf-8') as f:
            csv.writer(f).writerows(rows)
        print(m, len(rows), flush=True)
    print('完成', flush=True)


if __name__ == '__main__':
    main()
