import unittest
import pandas as pd
from v5_engine.corporate_actions import CorporateLedger, build_events
from v5_engine.performance import trade_cycles


class CorporateActionTests(unittest.TestCase):
    def test_dividend_not_spendable_before_payment_and_survives_sale(self):
        ex,payment=pd.Timestamp('2026-01-05'),pd.Timestamp('2026-01-20')
        ledger=CorporateLedger({ex:{'2330':{'cash':5.,'payment':payment}}})
        pos={'2330':{'shares':100,'avg':100.,'pool':'A'}}
        cash,records=ledger.advance(ex,pos,1000,{'2330':95})
        self.assertEqual(cash,1000)
        self.assertEqual(ledger.value,500)
        self.assertEqual(cash+ledger.value+100*95,11000)
        cash,_=ledger.advance(ex+pd.Timedelta(days=1),{},cash,{})
        self.assertEqual(cash,1000)
        cash,_=ledger.advance(payment,{},cash,{})
        self.assertEqual(cash,1500)
        self.assertEqual(ledger.value,0)

    def test_split_preserves_value_and_does_not_create_cash(self):
        day=pd.Timestamp('2026-01-05')
        ledger=CorporateLedger({day:{'2330':{'ratio':4.,'kind':'SPLIT'}}})
        pos={'2330':{'shares':11,'avg':100.,'pool':'A'}}
        cash,records=ledger.advance(day,pos,1000,{'2330':25})
        self.assertEqual(pos['2330']['shares'],44)
        self.assertEqual(pos['2330']['avg'],25)
        self.assertEqual(cash,1000)
        self.assertEqual(records[0]['shares'],33)

    def test_par_value_exchange_rates_are_recognized(self):
        # 官方變更面額出現過的換股率（含 2.5、20），持有時不可因「尚未對帳」中止。
        days=pd.DatetimeIndex(['2026-12-16','2026-12-28'])
        for ratio in (2.,2.5,4.,5.,10.,20.):
            close=pd.DataFrame({'6870':[500.,500./ratio]},index=days)
            adjusted=pd.DataFrame({'6870':[500.,500.]},index=days)
            events=build_events(pd.DataFrame(columns=['symbol','公告日期']),close,adjusted)
            event=events[days[1]]['6870']
            self.assertEqual((event.get('kind'),event.get('ratio')),('SPLIT_FACTOR',ratio))

    def test_rounded_reference_prices_still_give_the_exact_exchange_rate(self):
        from v5_engine.corporate_actions import par_value_ratio
        for before,reference,ratio in ((145.5,36.38,4),(109.5,27.38,4),(1490,74.5,20),(720,72,10),(56.5,28.25,2),(500,200,2.5),(5,50,.1)):
            self.assertAlmostEqual(par_value_ratio(before,reference),ratio,9)

    def test_upcoming_split_is_known_before_it_resumes_and_reconciles_afterwards(self):
        days=pd.DatetimeIndex(['2027-01-19','2027-01-29'])
        resume=pd.Timestamp('2027-02-01')
        ann=pd.DataFrame(columns=['symbol','公告日期'])
        frame=lambda value:pd.DataFrame({'6870':[value]},index=[resume])
        table=[(frame('面額變更'),frame(145.5),frame(36.38))]
        close=pd.DataFrame({'6870':[145.5,None],'2330':[10.,10.]},index=days)
        item=build_events(ann,close,close.copy(),reductions=table,as_of=days[1])[resume]['6870']
        self.assertEqual((item['ratio'],item['kind'],item['ratio_known_on']),(4.,'PAR_VALUE_CHANGE',days[1]))
        self.assertNotIn('unresolved_factor',item)
        close=pd.concat([close,pd.DataFrame({'6870':[37.],'2330':[10.]},index=[resume])])
        adjusted=close.copy();adjusted.loc[resume,'6870']=37*145.5/36.38
        item=build_events(ann,close,adjusted,reductions=table,as_of=resume)[resume]['6870']
        self.assertEqual(item['ratio'],4.);self.assertNotIn('unresolved_factor',item)

    def test_split_with_a_dividend_on_the_same_day_keeps_the_exact_ratio(self):
        day=pd.Timestamp('2027-02-01');frame=lambda value:pd.DataFrame({'2636':[value]},index=[day])
        close=pd.DataFrame({'2636':[400.]},index=pd.DatetimeIndex(['2027-01-29']))
        ann=self.announce(('2636','2027-01-10','115年','2027-02-01',2.))
        item=build_events(ann,close,close.copy(),reductions=[(frame('面額變更'),frame(400.),frame(99.5))],as_of='2027-01-29')[day]['2636']
        self.assertEqual((item['ratio'],item['cash']),(4.,2.))

    def announce(self,*rows):
        names=['symbol','公告日期','股利所屬期間','除息交易日','盈餘分配之股東現金股利(元/股)']
        return pd.DataFrame([dict(zip(names,r)) for r in rows])

    def test_rescheduled_ex_date_pays_once_but_separate_payments_stay(self):
        days=pd.bdate_range('2023-04-03','2023-07-31')
        close=pd.DataFrame({'2636':50.},index=days)
        paid=lambda *rows:[str(d.date()) for d,x in sorted(build_events(self.announce(*rows),close,close.copy()).items()) if x.get('2636',{}).get('cash')]
        moved=(('2636','2023-03-20','111年','2023-04-20',5.),('2636','2023-04-14','111年','2023-05-29',5.))
        self.assertEqual(paid(*moved),['2023-05-29'])
        self.assertEqual(paid(('2636','2023-04-10','111年','2023-07-20',5.),('2636','2023-05-10','111年','2023-06-20',5.)),['2023-06-20'])   # 改早
        self.assertEqual(paid(('2636','2023-03-20','111年','2023-04-20',5.),('2636','2023-06-01','111年','2023-06-29',3.)),['2023-04-20','2023-06-29'])   # 舊除息日後才公告＝另一次配發
        self.assertEqual(paid(('2636','2023-03-20','111年第4季','2023-04-20',5.),('2636','2023-04-14','112年第1季','2023-05-29',5.)),['2023-04-20','2023-05-29'])

    def test_no_entitlement_to_stock_bought_on_ex_date(self):
        day=pd.Timestamp('2026-01-05')
        ledger=CorporateLedger({day:{'2330':{'cash':5.,'payment':day}}})
        cash,records=ledger.advance(day,{},1000,{'2330':95})
        self.assertEqual(cash,1000)
        self.assertEqual(records,[])

    def test_unknown_payment_is_asset_not_cash(self):
        day=pd.Timestamp('2026-01-05')
        ledger=CorporateLedger({day:{'2330':{'cash':5.,'payment':None}}})
        cash,_=ledger.advance(day,{'2330':{'shares':10,'pool':'A'}},1000,{'2330':95})
        self.assertEqual((cash,ledger.value),(1000,50))

    def test_unknown_payment_settles_after_fallback_days(self):
        from v5_engine.corporate_actions import UNKNOWN_PAYMENT_DAYS
        day=pd.Timestamp('2026-11-02');due=day+pd.Timedelta(days=UNKNOWN_PAYMENT_DAYS)
        ledger=CorporateLedger({day:{'2330':{'cash':5.,'payment':None}}})
        cash,_=ledger.advance(day,{'2330':{'shares':10,'pool':'A'}},1000,{'2330':95},known_through=day)
        cash,_=ledger.advance(due-pd.Timedelta(days=1),{},cash,{},known_through=due)
        self.assertEqual((cash,ledger.value),(1000,50))
        cash,_=ledger.advance(due,{},cash,{},known_through=due)
        self.assertEqual((cash,ledger.value),(1050,0))

    def test_unknown_payment_before_live_start_keeps_historical_accounting(self):
        day=pd.Timestamp('2026-01-05')
        ledger=CorporateLedger({day:{'2330':{'cash':5.,'payment':None}}})
        cash,_=ledger.advance(day,{'2330':{'shares':10,'pool':'A'}},1000,{'2330':95})
        cash,_=ledger.advance(day+pd.Timedelta(days=400),{},cash,{})
        self.assertEqual((cash,ledger.value),(1000,50))

    def test_unresolved_company_event_stops_instead_of_inventing_profit(self):
        day=pd.Timestamp('2026-01-05')
        ledger=CorporateLedger({day:{'2330':{'unresolved_factor':.8}}})
        with self.assertRaises(ValueError):
            ledger.advance(day,{'2330':{'shares':100}},0,{'2330':100})

    def test_cycle_includes_dividend_and_split_without_extra_trading_fee(self):
        dates=pd.date_range('2026-01-01',periods=4)
        fills=pd.DataFrame([{'date':d,'code':'2330','pool':'A','rank':1,'side':side,'shares':q,'price':p,'amount':a}
            for d,side,q,p,a in zip(dates,['BUY','DIVIDEND','SHARE_ADJUST','SELL'],[10,0,10,20],[100,0,0,50],[1000,100,0,1000])])
        result=trade_cycles(fills,pd.DataFrame({'2330':[100,90,45,50]},index=dates),0,0)
        self.assertEqual(result.iloc[0]['pnl'],100)

    def test_exchange_closure_moves_entitlement_to_next_actual_session(self):
        days=pd.to_datetime(['2026-01-08','2026-01-12'])
        raw=pd.DataFrame({'2330':[100.,90.]},index=days)
        adjusted=pd.DataFrame({'2330':[100.,100.]},index=days)
        ann=pd.DataFrame([{'symbol':'2330','公告日期':pd.Timestamp('2025-12-01'),
            '除息交易日':pd.Timestamp('2026-01-09'),'現金股利發放日':pd.Timestamp('2026-02-01'),
            '盈餘分配之股東現金股利(元/股)':10.}])
        events=build_events(ann,raw,adjusted)
        self.assertEqual(events[days[1]]['2330']['cash'],10)
        self.assertNotIn('unresolved_factor',events[days[1]]['2330'])

    def test_official_rights_record_resolves_missing_announcement(self):
        # 4733 2015-07-09：公告缺漏；還原股價只含現金 7 元，股票部分由官方參考價補足。
        days=pd.to_datetime(['2015-07-08','2015-07-09'])
        raw=pd.DataFrame({'4733':[279.,268.5],'2025':[14.,13.]},index=days)
        adjusted=pd.DataFrame({'4733':[279.,268.5*279/272],'2025':[14.,13.*14/13.24]},index=days)
        ann=pd.DataFrame(columns=['symbol','公告日期'])
        kinds=pd.DataFrame({'4733':[None,'權息'],'2025':[None,'權']},index=days)
        before=pd.DataFrame({'4733':[None,279.],'2025':[None,14.]},index=days)
        reference=pd.DataFrame({'4733':[None,271.09],'2025':[None,13.24]},index=days)
        events=build_events(ann,raw,adjusted,official_rights=(kinds,before,reference))[days[1]]
        self.assertAlmostEqual(events['4733']['cash'],7.,6)
        self.assertAlmostEqual(events['4733']['ratio'],272/271.09,6)
        self.assertAlmostEqual(events['2025']['ratio'],14/13.24,6)
        self.assertNotIn('cash',events['2025'])
        for item in events.values():
            self.assertEqual(item['kind'],'STOCK_DIVIDEND')
            self.assertNotIn('unresolved_factor',item)
        # 官方參考價與還原股價對不上時仍須停下，不可猜測。
        bad=build_events(ann,raw,adjusted,official_rights=(kinds,before,reference*1.2))[days[1]]
        self.assertIn('unresolved_factor',bad['4733'])
        self.assertIn('unresolved_factor',bad['2025'])

    def test_reduction_reason_backfill_resolves_cash_reduction_without_overwriting(self):
        # 4107 2015-09-02：快照缺減資原因；櫃買官方紀錄為現金減資（退還約 1.99 元）。
        import json,tempfile
        from pathlib import Path
        from v5_engine.market import backfill_reduction_reasons
        days=pd.to_datetime(['2015-08-19','2015-09-02'])
        reasons=pd.DataFrame({'4107':[None,None],'3105':[None,'彌補虧損']},index=days,dtype=object)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'r.json'
            path.write_text(json.dumps({'rows':[{'day':'2015-09-02','code':'4107','reason':'現金減資'},
                {'day':'2015-09-02','code':'3105','reason':'現金減資'}]},ensure_ascii=False),encoding='utf-8')
            filled=backfill_reduction_reasons(reasons,path)
        self.assertEqual(filled.at[days[1],'4107'],'現金減資')
        self.assertEqual(filled.at[days[1],'3105'],'彌補虧損')
        raw=pd.DataFrame({'4107':[82.1,96.]},index=days)
        adjusted=pd.DataFrame({'4107':[82.1*1.412138,96*1.412138*.82059]},index=days)
        ann=pd.DataFrame(columns=['symbol','公告日期'])
        before=pd.DataFrame({'4107':[None,82.1]},index=days);reference=pd.DataFrame({'4107':[None,100.05]},index=days)
        item=build_events(ann,raw,adjusted,reductions=[(filled[['4107']],before,reference)])[days[1]]['4107']
        self.assertEqual(item['kind'],'CASH_CAPITAL_REDUCTION')
        self.assertAlmostEqual(item['ratio'],.801,6)
        self.assertNotIn('unresolved_factor',item)
        missing=build_events(ann,raw,adjusted,reductions=[(reasons[['4107']],before,reference)])[days[1]]['4107']
        self.assertIn('unresolved_factor',missing)

    def test_pre_2015_announcement_without_par_uses_ten_dollar_par(self):
        # 2014 年以前的公告面額欄位寫「無面額」；當時面額依法為 10 元，配股 1.5 元＝每股配 0.15 股。
        days=pd.to_datetime(['2014-08-05','2014-08-06'])
        raw=pd.DataFrame({'5007':[91.1,80.]},index=days)
        adjusted=pd.DataFrame({'5007':[91.1,80.*91.1/77.47]},index=days)
        def ann(announced):
            return pd.DataFrame([{'symbol':'5007','公告日期':pd.Timestamp(announced),'普通股每股面額':'無面額',
                '除權交易日':days[1],'除息交易日':days[1],'盈餘轉增資配股(元/股)':1.5,'盈餘分配之股東現金股利(元/股)':2.}])
        item=build_events(ann('2014-07-15'),raw,adjusted)[days[1]]['5007']
        self.assertAlmostEqual(item['ratio'],1.15,9)
        self.assertEqual(item['kind'],'STOCK_DIVIDEND')
        self.assertNotIn('unresolved_factor',item)
        # 2015 年起的公告缺面額不推定，仍須停下。
        later=build_events(ann('2015-07-15'),raw,adjusted)[days[1]]['5007']
        self.assertNotIn('ratio',later)
        self.assertIn('unresolved_factor',later)

if __name__=='__main__':
    unittest.main()
