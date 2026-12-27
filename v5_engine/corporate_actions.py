"""Raw-price positions, explicit cash entitlements and quantity-changing events.

Dividends are assets from ex date, but cannot fund trades before payment.
Stock grants remain locked rights until a verified trading/delivery date.
Unidentified adjusted-price jumps fail closed when held, never become profit.
"""
import re
import math
import pandas as pd
import numpy as np

# 官方資料沒有發放日（減資退款、畸零股現金、無公告的除息）時，
# 保守假設在除權息／恢復交易日後 45 個日曆天入帳，避免永遠卡在應收。
# 只適用實盤起點（V5 持股快照 2026-10-16）之後的權益：歷史回測與固定基準維持原算法。
UNKNOWN_PAYMENT_DAYS = 45
UNKNOWN_PAYMENT_FROM = pd.Timestamp('2026-10-16')

# 舊公告資料（2014 年以前）的面額欄位一律寫「無面額」。2014-01-01 前台股面額依法一律 10 元；2014 年為過渡期，
# 仍有約 40 筆空白，一併以 10 元計。比例若與還原價格因子不符，下方核對仍會標未對帳（持有時停止）。
PAR_FLEX_FROM = pd.Timestamp('2015-01-01')


REPLACES = '取代除權息日'      # 只有備用來源（除權除息預告表）的列才有：這一列取代的原訂日期


def replaced_days(row):
    days = row.get(REPLACES)
    return days if isinstance(days, list) else []      # 合併成表格後，沒有這欄的列是 NaN


def receivable_due(row):
    if row.get('payment') is not None:
        return row['payment']
    accrued = row.get('accrued')
    if accrued is None or pd.Timestamp(accrued) < UNKNOWN_PAYMENT_FROM:
        return None
    return pd.Timestamp(accrued)+pd.Timedelta(days=UNKNOWN_PAYMENT_DAYS)


def number(value):
    value = pd.to_numeric(value, errors='coerce')
    return float(value) if pd.notna(value) else 0.


def official_rights_event(kind, before, reference, prev, change):
    """Resolve a TWSE 權/權息 record that has no issuer announcement.

    Returns (cash, ratio) only when the official reference price and the
    adjusted-price factor agree; ambiguous splits stay unresolved (fail closed).
    """
    if prev <= 0 or before <= 0 or reference <= 0 or change <= 0:
        return None
    if kind == '權':
        ratio = before / reference
        return (0., ratio) if 1 < ratio < 3 and abs(change - ratio) < .005 else None
    if kind == '權息':
        # The adjusted series carried only the cash leg; the official reference
        # supplies the remaining share leg: reference = (before - cash) / ratio.
        cash = prev * (1 - 1 / change)
        ratio = (before - cash) / reference
        if cash > 0 and 1.001 < ratio < 3 and abs(change * (1 - cash / prev) - ratio) < .005:
            return cash, ratio
    return None


def cash_reduction_terms(before, reference, par=10.):
    """退還股款減資的（換股比例, 每股退還現金）；參考價 =（停牌前收盤 − 面額×銷除比例）÷ 保留比例，對不上回傳 None。"""
    if abs(reference-par) < 1e-6:
        return None
    ratio = round((before-par)/(reference-par), 3)
    if not 0 < ratio < 1 or abs((before-par*(1-ratio))/ratio-reference) > .10:
        return None
    return ratio, par*(1-ratio)


def period_text(value):
    return '' if value is None or value != value else str(value).strip()


def par_value_ratio(before, reference):
    """面額變更的換股比例；參考價有四捨五入，對到最接近的常見比例（2、2.5、4、10…或其倒數）。"""
    raw = before / reference
    whole = raw if raw >= 1 else 1 / raw
    near = round(whole * 2) / 2
    if abs(whole / near - 1) < .003:
        whole = near
    return whole if raw >= 1 else 1 / whole


def drop_rescheduled(rows, period_of):
    """除權息日改期後重新公告：同一檔、同一股利期間，舊日期到來前就公告的新日期取代舊日期。

    rows：{(除權息日, 代號): (..., 公告日)}；新公告日晚於舊除權息日者是另一次配發，不取代。
    """
    latest = {}
    for key in sorted(rows, key=lambda k: rows[k][-1]):
        period = period_of.get(key)
        if not period:
            continue
        old = latest.get((key[1], period))
        if old in rows and old != key and rows[key][-1] > rows[old][-1] and rows[key][-1] <= old[0]:
            del rows[old]
        latest[(key[1], period)] = key
    return rows


def build_events(announcements, close, adjusted, official_cash=None, stock_grants=None, splits=None, reductions=None, as_of=None,
                 official_rights=None):
    events = {}
    def event(day, code):
        return events.setdefault(pd.Timestamp(day).normalize(), {}).setdefault(str(code), {})
    ann = announcements.copy()
    ann['公告日期']=pd.to_datetime(ann['公告日期'],errors='coerce').dt.normalize()
    if as_of is not None:ann=ann[ann['公告日期']<=pd.Timestamp(as_of)]
    # One final record per ex date, not one payment per duplicate disclosure.
    ann = ann.sort_values('公告日期', kind='stable')
    cash_rows, share_rows, cash_period, share_period = {}, {}, {}, {}
    replaced = []
    for row in ann.to_dict('records'):
        code = str(row.get('symbol', row.get('stock_id')))
        if code not in close.columns:
            continue
        cash = number(row.get('盈餘分配之股東現金股利(元/股)')) + number(row.get('法定盈餘公積、資本公積發放之現金(元/股)'))
        ex = pd.to_datetime(row.get('除息交易日'), errors='coerce')
        if cash > 0 and pd.notna(ex):
            payment = pd.to_datetime(row.get('現金股利發放日'), errors='coerce')
            cash_period[(ex.normalize(),code)] = period_text(row.get('股利所屬期間'))
            replaced += [(cash_rows, pd.Timestamp(day), code) for day in replaced_days(row) if pd.Timestamp(day) != ex.normalize()]
            cash_rows[(ex.normalize(),code)] = (cash, payment.normalize() if pd.notna(payment) else None, pd.Timestamp(row['公告日期']).normalize())
        stock = number(row.get('盈餘轉增資配股(元/股)')) + number(row.get('法定盈餘公積、資本公積轉增資配股(元/股)'))
        ex = pd.to_datetime(row.get('除權交易日'), errors='coerce')
        if stock > 0 and pd.notna(ex):
            par = re.search(r'(\d+(?:\.\d+)?)', str(row.get('普通股每股面額','')))
            face = float(par[1]) if par else 10. if pd.Timestamp(row['公告日期']) < PAR_FLEX_FROM else 0.
            if face > 0:
                share_period[(ex.normalize(),code)] = period_text(row.get('股利所屬期間'))
                replaced += [(share_rows, pd.Timestamp(day), code) for day in replaced_days(row) if pd.Timestamp(day) != ex.normalize()]
                share_rows[(ex.normalize(),code)] = (1 + stock / face, pd.Timestamp(row['公告日期']).normalize())
    drop_rescheduled(cash_rows, cash_period)          # 要先做：正式公告改期過一次、備用來源又改期時，兩個舊日期都要移除
    drop_rescheduled(share_rows, share_period)
    for rows, day, code in replaced:
        rows.pop((day, code), None)
    for (day,code),(cash,payment,known_on) in cash_rows.items():
        event(day,code).update(cash=cash,payment=payment,cash_known_on=known_on)
    for (day,code),(ratio,known_on) in share_rows.items():
        event(day,code).update(ratio=ratio,kind='STOCK_DIVIDEND',ratio_known_on=known_on)
    for frame,kind in [(official_cash,'cash'),(stock_grants,'stock'),(splits,'split')]:
        if frame is None:
            continue
        frame = frame.reindex(columns=close.columns)
        values = frame.apply(pd.to_numeric, errors='coerce').to_numpy(dtype=float, na_value=np.nan)
        for row_index, column_index in zip(*np.nonzero(values > 0)):
            day, code = frame.index[row_index], frame.columns[column_index]
            value = float(values[row_index, column_index])
            item=event(day,code)
            if kind=='cash' and 'cash' not in item:
                item.update(cash=value,payment=None)
            elif kind=='stock':
                ratio=1+value/1000
                if 'ratio' in item and abs(item['ratio']-ratio)>.005:item.pop('ratio_known_on',None)
                item.update(ratio=ratio,kind='STOCK_DIVIDEND')
            elif kind=='split':
                item.update(ratio=value,kind='SPLIT')
    for reduction in reductions or []:
        reasons,before,reference=reduction
        for date,row in reasons.reindex(columns=close.columns).iterrows():
            for code,reason in row.items():
                if pd.isna(reason) or str(reason) in ('nan','NaN',''):
                    continue
                prior=number(before.get(code,pd.Series(dtype=float)).get(date))
                ref=number(reference.get(code,pd.Series(dtype=float)).get(date))
                if prior<=0 or ref<=0:continue
                item=event(date,code)
                upcoming=as_of is not None and date>pd.Timestamp(as_of)
                if upcoming:
                    # 交易所恢復買賣前就公布參考價；資料庫在訊號日已有這筆，代表當時已知。
                    # 先標未對帳，下方換股比例核對成功才解除（持有時寧可停止，也不漏算）。
                    item['unresolved_factor']=prior/ref
                if '退還' in str(reason) or '現金' in str(reason):
                    matching=ann[(ann['symbol'].astype(str)==code)&(ann['公告日期']<=date)]
                    if '備用來源' in matching:matching=matching[matching['備用來源'].isna()]    # 預告表沒有面額
                    partext=str(matching.iloc[-1].get('普通股每股面額','10')) if len(matching) else '10'
                    parsed=re.search(r'(\d+(?:\.\d+)?)',partext)
                    par=float(parsed[1]) if parsed else 10.
                    terms=cash_reduction_terms(prior,ref,par)
                    if terms is None:continue
                    ratio,refund=terms
                    item.update(ratio=ratio,cash=refund,payment=None,kind='CASH_CAPITAL_REDUCTION')
                elif '虧損' in str(reason):
                    item.update(ratio=round(prior/ref,3),kind='LOSS_CAPITAL_REDUCTION')
                elif '面額' in str(reason):
                    # 同一天又除息時，參考價已先扣掉現金股利。
                    item.update(ratio=par_value_ratio(prior-number(item.get('cash')),ref),kind='PAR_VALUE_CHANGE')
                else:continue
                item.update(before=prior,reference=ref)
                if upcoming:
                    item.pop('unresolved_factor')
                    item.update(cash_known_on=pd.Timestamp(as_of),ratio_known_on=pd.Timestamp(as_of))
    # Typhoon/unscheduled exchange closures can postpone an announced ex date.
    # Move to the first actual market session; never silently drop an entitlement.
    sessions=close.dropna(how='all').index
    aligned={}
    for date,codes in events.items():
        i=sessions.searchsorted(date)
        effective=sessions[i] if i<len(sessions) else date
        for code,item in codes.items():
            aligned.setdefault(effective,{}).setdefault(code,{}).update(item)
    events=aligned
    # Price-factor change identifies split/face-value events absent announcements.
    # Cash-only adjustments are removed first; unexplained changes are recorded.
    raw_previous=close.ffill().shift(1)
    factors=(adjusted/close).ffill()
    changes=factors/factors.shift(1)
    changed=(changes.sub(1).abs()>1e-7)&changes.notna()
    for day,code in zip(*changed.to_numpy().nonzero()):
        date,code=changes.index[day],changes.columns[code]
        item=event(date,code)
        prev=number(raw_previous.at[date,code])
        cash=number(item.get('cash'))
        implied=number(changes.at[date,code])*(1-cash/prev) if prev else 1.
        known=number(item.get('ratio',1))
        if abs(implied-known) < .005 or (item.get('kind')=='PAR_VALUE_CHANGE' and abs(implied/known-1) < .005):
            continue
        # Recognize common stock splits/consolidations, not arbitrary price moves.
        candidates=[.05,.1,.2,.25,.4,.5,2.,2.5,4.,5.,10.,20.]
        match=min(candidates,key=lambda x:abs(x-implied))
        if abs(implied-match) < .003 and 'ratio' not in item:
            item.update(ratio=match,kind='SPLIT_FACTOR')
            continue
        resolved=None
        if official_rights is not None and 'ratio' not in item and 'cash' not in item:
            kinds,befores,references=official_rights
            if code in kinds.columns and date in kinds.index:
                resolved=official_rights_event(str(kinds.at[date,code]),number(befores.at[date,code]) if code in befores.columns and date in befores.index else 0.,
                    number(references.at[date,code]) if code in references.columns and date in references.index else 0.,prev,number(changes.at[date,code]))
        if resolved:
            cash,ratio=resolved
            if cash:item.update(cash=cash,payment=None)
            item.update(ratio=ratio,kind='STOCK_DIVIDEND')
        else:
            item['unresolved_factor']=implied
    return events


def delivery_registry(records):
    """Only explicitly sourced stock-dividend delivery dates may unlock rights."""
    result = {}
    for row in records or []:
        # A retrospective issuer report can prove actual delivery without proving
        # an advance announcement. Observe those shares only on delivery day;
        # a prior-close live plan must still wait for its knowledge cutoff.
        observed = row.get('evidence_kind') == 'ISSUER_DELIVERY_CONFIRMATION'
        known_key = 'confirmed_on' if observed else 'announced_on'
        required = ['code','ex_date','tradable_date',known_key,'source']
        if any(not row.get(key) for key in required):
            raise ValueError('Incomplete stock-delivery record')
        ex,release,known = (pd.Timestamp(row[key]).normalize() for key in ['ex_date','tradable_date',known_key])
        if any(pd.isna(value) for value in (ex,release,known)) or release < ex or not str(row['source']).startswith('https://'):
            raise ValueError('Invalid stock-delivery date or source')
        if observed and (known != release or row.get('announced_on')):
            raise ValueError('Observed delivery must not invent an advance announcement')
        normalized = dict(row,ex_date=ex,tradable_date=release,announced_on=known)
        key = (str(row['code']),ex)
        if key in result and result[key] != normalized:
            raise ValueError('Conflicting stock-delivery records')
        result[key] = normalized
    return result


class CorporateLedger:
    def __init__(self, events, deliveries=None):
        self.events=events or {}
        self.deliveries=delivery_registry(deliveries)
        self.receivables=[]
        self.pending=[]
        self.audit=[]

    @property
    def value(self):
        return sum(row['amount'] for row in self.receivables)

    def unlock(self, day, positions, known_through=None):
        day=pd.Timestamp(day)
        records=[];remaining=[]
        known_through=pd.Timestamp(known_through or day)
        for row in self.pending:
            if not row['shares']:continue
            delivery=self.deliveries.get((row['code'],row['ex_date']))
            if delivery and delivery['announced_on']<=known_through and delivery['tradable_date']<=day:
                pos=positions.get(row['code'])
                if pos is None or pos.get('locked_shares',0)<row['shares']:
                    raise ValueError('Pending stock rights lost before delivery')
                pos['locked_shares']-=row['shares']
                records.append({'date':day,'code':row['code'],'pool':pos['pool'],'side':'SHARE_UNLOCK',
                    'shares':0,'price':0.,'amount':0.,'reason':'VERIFIED_STOCK_DELIVERY','full':False,'is_new':False})
                self.audit.append({'date':str(day.date()),'code':row['code'],'kind':'STOCK_DELIVERY',
                    'shares':row['shares'],'ex_date':str(row['ex_date'].date()),'source':delivery['source']})
            else:remaining.append(row)
        self.pending=remaining
        return records

    def pending_assets(self, day, positions, prices, known_through=None):
        known_through=pd.Timestamp(known_through or day)
        rows=[]
        for item in self.pending:
            if not item['shares']:continue
            code=item['code'];delivery=self.deliveries.get((code,item['ex_date']))
            known=delivery is not None and delivery['announced_on']<=known_through
            price=number(prices.get(code))
            rows.append({'code':code,'shares':item['shares'],'ex_date':str(item['ex_date'].date()),
                'tradable_date':str(delivery['tradable_date'].date()) if known else None,
                'source':delivery['source'] if known else None,'book_value':item['shares']*price,
                'pool':positions[code]['pool'],'status':'PENDING_STOCK_DELIVERY'})
        return rows

    def advance(self, day, positions, cash, prices, *, day_events=None, known_through=None):
        records=self.unlock(day,positions,known_through=known_through)
        for code,event in (self.events.get(day,{}) if day_events is None else day_events).items():
            if code not in positions:
                continue
            if 'unresolved_factor' in event:
                raise ValueError(f'公司行動尚未對帳：{day.date()} {code} factor={event["unresolved_factor"]:.6f}')
            pos=positions[code]
            shares=pos['shares'];locked=pos.get('locked_shares',0)
            issued=shares-locked
            if issued<0:raise ValueError('Locked shares exceed total economic shares')
            if event.get('cash',0)>0 and issued:
                amount=issued*event['cash']
                payment=event.get('payment')
                self.receivables.append({'code':code,'amount':amount,'payment':payment,'known_on':event.get('cash_known_on'),'accrued':day})
                records.append({'date':day,'code':code,'pool':pos['pool'],'side':'DIVIDEND',
                    'shares':0,'price':0.,'amount':amount,'reason':'CASH_ENTITLEMENT','full':False,'is_new':False})
                self.audit.append({'date':str(day.date()),'code':code,'kind':'CASH_ENTITLEMENT',
                    'amount':amount,'payment':str(payment.date()) if payment is not None else None})
            ratio=event.get('ratio',1.)
            if abs(ratio-1)>1e-8:
                grant=event.get('kind')=='STOCK_DIVIDEND'
                if grant:
                    if ratio<1:raise ValueError('Stock dividend cannot cancel shares')
                    exact=issued*(ratio-1)
                    extra=int(math.floor(exact+1e-8));new=shares+extra;remainder=exact-extra
                    pos['locked_shares']=locked+extra
                    if extra:self.pending.append({'code':code,'shares':extra,'ex_date':day})
                else:
                    exact=shares*ratio;new=int(math.floor(exact+1e-8));remainder=exact-new
                    if locked:
                        parts=[r for r in self.pending if r['code']==code]
                        for item in parts:item['shares']=int(math.floor(item['shares']*ratio+1e-8))
                        pos['locked_shares']=sum(r['shares'] for r in parts)
                        # Do not combine separate fractional entitlements into a
                        # tradable share while stock-delivery rights remain locked.
                        new=int(math.floor(issued*ratio+1e-8))+pos['locked_shares']
                        remainder=exact-new
                        self.pending=[item for item in self.pending if item['shares']>0]
                if abs(remainder)<1e-8:remainder=0.
                price=number(prices.get(code))
                if remainder and price<=0:raise ValueError(f'無法估值畸零股權益 {day} {code}')
                if remainder:self.receivables.append({'code':code,'amount':remainder*price,'payment':None,'accrued':day})
                pos['shares']=new
                if new:pos['avg']=pos['avg']*shares/new
                records.append({'date':day,'code':code,'pool':pos['pool'],'side':'SHARE_ADJUST',
                    'shares':new-shares,'price':0.,'amount':0.,'reason':event.get('kind','SHARE_ADJUST'),
                    'full':False,'is_new':False})
                self.audit.append({'date':str(day.date()),'code':code,'kind':event.get('kind'),
                    'old_shares':shares,'new_shares':new,'locked_shares':pos.get('locked_shares',0),
                    'fractional_receivable':remainder*price})
        records.extend(self.unlock(day,positions,known_through=known_through))
        unsettled=[]
        for row in self.receivables:
            due=receivable_due(row)
            if row.get('payment') is None:
                # 推定入帳日只依日期，不需等公告；資料在入帳前公布發放日時仍以公告為準。
                payment_known=True
            else:
                payment_known=known_through is None or (row.get('known_on') is not None and row['known_on']<=pd.Timestamp(known_through))
            if payment_known and due is not None and due<=day:cash+=row['amount']
            else:unsettled.append(row)
        self.receivables=unsettled
        return cash,records
