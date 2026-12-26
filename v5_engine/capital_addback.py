"""減資或面額變更（拆股）換股停牌期間，券商 App 的總資產通常不含該檔；提供網頁補算所需的官方換股資料。

只供使用者填寫總資金，不影響選股、權重或模型帳務。
"""
from pathlib import Path
import sqlite3

from .corporate_actions import cash_reduction_terms, par_value_ratio

FIELDS = {'tse': ('停止買賣前收盤價格', '恢復買賣參考價'), 'otc': ('最後交易之收盤價格', '減資恢復買賣開始日參考價格')}


def official_reductions(root, since):
    """{代號: {resume_date, reason, before, reference}}，只取 since（含）之後恢復買賣者；資料庫不存在回傳空。"""
    path = Path(root) / 'local_db' / 'official.sqlite3'
    if not path.exists():
        return {}
    result = {}
    database = sqlite3.connect(path)
    try:
        for market, names in FIELDS.items():
            prefix = f'capital_reduction_{market}:'
            rows = {}
            for dataset, day, code, value in database.execute(
                    'SELECT dataset,day,code,value FROM values_by_date WHERE day>=? AND dataset LIKE ?', (since, prefix + '%')):
                rows.setdefault((str(code), day), {})[dataset[len(prefix):]] = value
            for (code, day), values in sorted(rows.items(), reverse=True):   # 同一檔有多筆時留最早恢復的
                if all(name in values for name in ('減資原因', *names)):
                    result[code] = dict(resume_date=day, reason=str(values['減資原因']),
                                        before=float(values[names[0]]), reference=float(values[names[1]]))
    finally:
        database.close()
    return result


def addback_items(signal, previous, reductions):
    """上週持有、到資料基準日仍因減資或面額變更停牌的股票。換股比例與模型對不上時不提供，避免給錯金額。"""
    basis = signal.get('price_basis_date') or signal['rebalance_date']
    held = {str(a['stock_code']): a for a in (previous or {}).get('actions', []) if a.get('post_shares', 0) > 0}
    items = []
    for action in signal.get('actions', []):
        code = str(action['stock_code'])
        event, before = reductions.get(code), held.get(code)
        if not event or not before or event['resume_date'] <= basis or (action.get('price_date') or basis) >= basis:
            continue
        if '退還' in event['reason'] or '現金' in event['reason']:
            terms = cash_reduction_terms(event['before'], event['reference'], 10.)
            if terms is None:
                continue
            ratio, refund = terms
        elif '面額' in event['reason']:
            ratio, refund = par_value_ratio(event['before'], event['reference']), 0.
        elif '虧損' in event['reason']:
            ratio, refund = round(event['before'] / event['reference'], 3), 0.
        else:
            continue
        if event['resume_date'] <= signal['rebalance_date'] and abs(action.get('current_shares', 0) - int(before['post_shares'] * ratio + 1e-8)) > 1:
            continue
        items.append(dict(code=code, name=action['stock_name'], ratio=ratio, refund=round(refund, 4),
                          reference=event['reference'], resume_date=event['resume_date']))
    return items
