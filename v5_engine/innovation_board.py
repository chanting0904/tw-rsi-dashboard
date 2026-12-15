"""創新板資格：依當時狀態排除，不用現在的名稱回推過去。"""
import json
import re
from pathlib import Path
import pandas as pd

NAME = re.compile(r'-(?:KY)?創$')   # 「-創」與第一上市的「-KY創」


def transfers():
    """已離開創新板的股票：代號 → 開始在一般板（或上櫃）買賣的日期。"""
    path = Path(__file__).with_name('innovation_board_transfers.json')
    rows = json.loads(path.read_text(encoding='utf-8'))['transfers']
    return {row['code']: pd.Timestamp(row['left_on']) for row in rows}


def innovation_codes(info):
    """目前名稱仍是創新板、且沒有轉板紀錄的代號（整段歷史都在創新板）。"""
    key = 'stock_id' if 'stock_id' in info.columns else info.index.name
    names = info['公司簡稱'].astype(str).str.strip()
    return set(info[names.str.contains(NAME)][key].astype(str)) - set(transfers())


def still_innovation(index, columns):
    """轉板股在轉板日之前為 True。"""
    mask = pd.DataFrame(False, index=index, columns=columns)
    for code, left_on in transfers().items():
        if code in mask.columns:
            mask.loc[mask.index < left_on, code] = True
    return mask


def unregistered_transfers(excluded, listed):
    """官方現名已沒有「創」卻仍被排除的代號，提醒補登轉板日。"""
    return sorted(code for code in excluded if code in listed and not NAME.search(str(listed[code].get('name', '')).strip()))
