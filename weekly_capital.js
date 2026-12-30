/* Personal theoretical plan. Model selection/backtest remain canonical. */
(function(root){
  'use strict';
  // 這個調倉日起，錢不夠買齊新股票時照名次買；之前的計畫已經發布，維持舊順序。
  const RANKED_BUYS_FROM='2027-01-08';
  const validCapital=n=>Number.isFinite(n)&&n>=10000&&n<=1e12;
  function weeklyCapitalPlan({previous,current,previousCapital,capital,quotes={},snapshot=null,reservedAssets=null,simulation=false,adjustmentsApplied=false,adjustmentReference=null,actualHoldings=null,remainder=null}){
    if(!(simulation?Number.isFinite(previousCapital)&&previousCapital>0&&previousCapital<=1e12:validCapital(previousCapital))||!(simulation?Number.isFinite(capital)&&capital>0&&capital<=1e12:validCapital(capital)))throw Error('上週及本週總資金都須為10,000元至1兆元。');
    if(!previous||!current||previous.rebalance_date>=current.rebalance_date)throw Error('缺少有效的上週模型資料，暫不產生下單清單。');
    if(reservedAssets===null)reservedAssets=Number(current.receivables||0)*capital/Number(current.capital_basis||current.portfolio_value||capital);
    if(!Number.isFinite(reservedAssets)||reservedAssets<0||reservedAssets>capital)throw Error('不可動用權益資料無效。');
    const rate=current.buy_fee??.000399,min=current.minimum_commission??1,tax=current.fee_model?.stock_sale_tax??.003;
    if(![rate,min,tax].every(x=>Number.isFinite(x)&&x>=0)||rate>=1||tax>=1)throw Error('費用資料無效。');
    const fee=(amount,sell=false)=>amount>0?Math.max(min,Math.floor(amount*rate+1e-9))+(sell?Math.floor(amount*tax+1e-9):0):0;
    // 上週停牌或跌停賣不掉的持股仍在手上，推算股數時要保留；只有已歸零的下市股不算。
    const previousWrittenOff=new Set((previous.restricted_assets||[]).filter(a=>a.policy==='zero'&&a.book_value===0).map(a=>String(a.code)));
    const before=(previous.actions||[]).filter(a=>a.action!=='SELL'&&a.post_shares>0&&(a.allocation_eligible!==false||!previousWrittenOff.has(String(a.stock_code))));
    let source='reconstructed',held={};
    if(actualHoldings){
      // 使用者填的是現在券商庫存（已含減資、配股入帳），不再套用上週到本週的股數換算。
      for(const h of actualHoldings){if(Object.hasOwn(held,h.code)||!Number.isSafeInteger(h.shares)||h.shares<0)throw Error('實際持股股數無效，請重新輸入。');held[h.code]=h.shares;}
      source='actual';adjustmentsApplied=true;
    }else if(snapshot){
      if(snapshot.schema!==1||snapshot.rebalance_date!==previous.rebalance_date||snapshot.capital!==previousCapital||!Array.isArray(snapshot.holdings))throw Error('上週儲存試算與輸入不符。');
      const known=new Set((previous.actions||[]).map(a=>a.stock_code));held={};
      for(const h of snapshot.holdings){if(!known.has(h.code)||Object.hasOwn(held,h.code)||!Number.isSafeInteger(h.shares)||h.shares<0)throw Error('上週儲存股數無效，請清除試算紀錄後重算。');held[h.code]=h.shares;}
      source='saved';
    }else{
      // Restore existing shares; do not allocate their historical cash again.
      const publishedCapital=previous.capital_basis;
      if(publishedCapital!==undefined&&(!Number.isFinite(publishedCapital)||publishedCapital<=0))throw Error('上週公布本金基準無效。');
      let totalWeight=0;
      for(const a of before){
        const code=a.stock_code,weight=Number(a.post_weight??a.target_weight),price=Number(a.price);
        if(Object.hasOwn(held,code)||!Number.isFinite(weight)||weight<0||weight>1)throw Error('上週模型配置權重無效。');
        if(weight>0&&(!(price>0)||!Number.isFinite(price)))throw Error('上週模型缺少股價，無法推算上週股數。');
        const shares=Math.floor((publishedCapital!==undefined?previousCapital*a.post_shares/publishedCapital:(weight>0?previousCapital*weight/price:0))+1e-8);
        if(!Number.isSafeInteger(shares))throw Error('上週股數超過安全整數範圍。');
        held[code]=shares;totalWeight+=weight;
      }
      if(totalWeight>1+1e-9)throw Error('上週模型配置權重超過100%。');
    }
    const corporatePrevious=adjustmentReference||previous;
    if(corporatePrevious.rebalance_date!==previous.rebalance_date){
      const weekStart=date=>{const time=Date.parse(date+'T00:00:00Z');if(!Number.isFinite(time)||new Date(time).toISOString().slice(0,10)!==date)return NaN;return time-((new Date(time).getUTCDay()+6)%7)*86400000;};
      const mapped=corporatePrevious.published_reference_date===previous.rebalance_date&&corporatePrevious.reference_reason==='NO_OFFICIAL_QUOTES_ON_PUBLISHED_DATE'&&corporatePrevious.rebalance_date<previous.rebalance_date&&weekStart(corporatePrevious.rebalance_date)===weekStart(previous.rebalance_date);
      if(!mapped)throw Error('配股及拆併股銜接日期不一致。');
    }
    const prior=new Map((corporatePrevious.actions||[]).filter(a=>a.post_shares>0).map(a=>[a.stock_code,a]));
    const actions=new Map();
    for(const a of current.actions||[]){if(actions.has(a.stock_code))throw Error('本週模型股票代號重複。');actions.set(a.stock_code,a);}
    const writtenOff=new Set((current.restricted_assets||[]).filter(a=>a.policy==='zero'&&a.book_value===0).map(a=>String(a.code)));
    // 沒有自己的紀錄時，待領配股和持股一樣按本金比例推算，不可直接用模型的股數。
    const pendingScale=previousCapital/Number(previous.capital_basis||previous.portfolio_value||previousCapital);
    const priorPending=snapshot?.pendingHoldings?snapshot.pendingHoldings.map(x=>({...x,shares:Number(x.shares)})):(previous.pending_assets||[]).map(x=>({...x,shares:Math.floor(Number(x.shares)*pendingScale+1e-8)}));
    const pendingKey=x=>String(x.code)+'|'+x.ex_date;
    const currentPending=new Set((current.pending_assets||[]).map(pendingKey));
    const releaseKeys=new Set((current.stock_deliveries||[]).map(pendingKey));
    const released={},modelReleased={};
    if(!adjustmentsApplied){
      for(const x of priorPending){
        if(!Number.isSafeInteger(x.shares)||x.shares<0)throw Error('待領配股股數無效。');
        if(!currentPending.has(pendingKey(x))&&(releaseKeys.has(pendingKey(x))||(x.tradable_date&&x.tradable_date<=current.rebalance_date))){
          released[x.code]=(released[x.code]||0)+x.shares;
          const m=(corporatePrevious.pending_assets||[]).find(y=>pendingKey(y)===pendingKey(x));
          modelReleased[x.code]=(modelReleased[x.code]||0)+Number(m?.shares||0);
        }
      }
    }
    const originalHeld={...held};
    for(const code of Object.keys(released))if(!Object.hasOwn(held,code))held[code]=0;
    const rows=[];
    for(const code of new Set([...Object.keys(held),...actions.keys()])){
      const a=actions.get(code),p=prior.get(code);let shares=held[code]||0;
      // A confirmed zero valuation is a write-off, never a sale or cash receipt.
      if(writtenOff.has(String(code))&&a?.allocation_eligible!==true&&!(a?.action==='SELL'&&a.estimated_sell_amount>0))continue;
      if(shares&&!a)throw Error(code+' 缺少本週處置資料，暫不產生下單清單。');
      // Canonical pre-shares are available shares, including verified deliveries/splits.
      if(!adjustmentsApplied&&shares&&p&&a&&p.post_shares>0){const ratio=(a.current_shares-(modelReleased[code]||0))/p.post_shares;if(!Number.isFinite(ratio)||ratio<=0)throw Error(code+' 股數銜接待確認。');shares=Math.floor(shares*ratio+1e-8);}
      shares+=released[code]||0;
      const eligible=a&&a.action!=='SELL'&&a.allocation_eligible!==false;
      if(!shares&&!eligible)continue;
      const q=quotes[code]||{},price=Number(q.price),tradable=q.tradable===true;
      if(!Number.isFinite(price)||price<=0)throw Error(code+' 缺少有效本週股價，暫不產生下單清單。');
      const weight=eligible?Number(a.planner_target_weight??a.target_weight):0;
      if(!Number.isFinite(weight)||weight<0||weight>1)throw Error('本週模型權重無效。');
      const normalIdeal=capital*Number(a?.strategy_target_weight??weight);
      if(!Number.isFinite(normalIdeal)||normalIdeal<0)throw Error('本週策略目標無效。');
      const thresholdTolerance=Math.max(1e-7,Math.abs(normalIdeal)*Number.EPSILON*8);
      let ideal=capital*weight;
      // Do not buy/top up into a position that would immediately require a 100% trim.
      if(normalIdeal>0&&ideal>2*normalIdeal+thresholdTolerance)ideal=normalIdeal;
      const buyable=tradable&&q.buyable!==false,sellable=tradable&&q.sellable!==false;
      const desired=Math.floor(ideal/price);
      if(!Number.isSafeInteger(desired))throw Error('股數超過安全整數範圍，請確認價格與資金。');
      let target=shares,reason='續抱不動';
      if(!eligible&&sellable){target=0;reason='退出本週名單';}
      else if(eligible&&!shares&&buyable){target=desired;reason='本週新買';}
      else if(eligible&&sellable){
        if(normalIdeal>0&&shares*price>2*normalIdeal+thresholdTolerance){target=Math.floor(normalIdeal/price);reason='超過100%差距門檻';}
      }
      if(!tradable)reason='交易狀態受限，保留股數';
      if(!Number.isSafeInteger(target)||!Number.isSafeInteger(shares))throw Error('股數過大。');
      rows.push({code,name:a.stock_name,channel:a.channel,rank:a.rank,current:shares,target,price,tradable,buyable,sellable,eligible,ideal,reason});
    }
    rows.sort((a,b)=>a.code.localeCompare(b.code));
    const totals=()=>{
      const invested=rows.reduce((s,r)=>s+r.target*r.price,0),fees=rows.reduce((s,r)=>s+fee(Math.abs(r.target-r.current)*r.price,r.target<r.current),0);
      const nav=capital-fees;return {invested,fees,nav,cash:nav-invested-reservedAssets,reservedAssets,exposure:nav>0?invested/nav:Infinity};
    };
    const fits=()=>{const t=totals();return t.nav>0&&t.cash>=-1e-7&&t.exposure<=.95+1e-12;};
    // 補單：目標固定用原計畫，只列還沒成交的差額；原計畫沒有動作的股票一律不動，也不會反向買賣。
    const credited=new Set();
    if(remainder){
      const goal=Object.fromEntries(remainder.holdings.map(h=>[h.code,h.shares])),first=remainder.before?Object.fromEntries(remainder.before.map(h=>[h.code,h.shares])):null;
      for(const r of rows){
        const planned=goal[r.code]||0,start=first?first[r.code]||0:null,action=actions.get(r.code);
        const due=(remainder.pending||[]).find(x=>String(x.code)===r.code&&x.tradable_date&&x.tradable_date<=remainder.today);
        // 待領配股已入帳：多出來的不是沒賣完；減碼只成交一部分時，也不可把配股一起賣掉。
        const extra=due?Number(due.shares):0,arrived=due&&r.current>planned&&(planned===start||r.current-planned===extra)?due:null;
        let side=start===null?(!planned?-1:!r.current||action?.action==='BUY'?1:0):Math.sign(planned-start);
        if(arrived){credited.add(pendingKey(arrived));side=0;}
        const keep=side<0&&planned>0&&due&&r.current>planned+extra?extra:0;if(keep)credited.add(pendingKey(due));
        if(due&&!planned&&start!==0)credited.add(pendingKey(due));      // 出清：配股可賣後填的持股已包含配股，會一起賣完
        r.target=side>0?Math.max(r.current,planned):side<0?Math.min(r.current,planned+keep):r.current;
        // 原本就有的股票這次沒填：最多只補原計畫要加碼的量，不把原有股數也列成買單。
        if(side>0&&!r.current&&start>0)r.target=planned-start;
        r.reason=r.target===r.current?'續抱不動':'補足未成交';
        // 下單時漏填、這次才補上，而本週模型已不持有的股票：仍要賣出。
        if(!side&&!planned&&!arrived&&!r.eligible&&r.sellable){r.target=0;r.reason='退出本週名單';}
        // 沒有動作的股票存手上股數；調倉後才換股的仍存換股前股數，下週才不會重複換算。
        r.carry=!side&&planned&&(remainder.keep||[]).includes(r.code)?planned:r.target;
      }
    }
    // 新買單之間：名次最後的先砍、名次最前的先補；沒有名次的排最後。
    const rankOf=r=>Number.isInteger(r.rank)&&r.rank>0?r.rank:1e9;
    const ranked=current.rebalance_date>=RANKED_BUYS_FROM,rankGap=(a,b)=>ranked&&a.current===0&&b.current===0?rankOf(a)-rankOf(b):0;
    // Cancel excess new buys before selling retained holdings to meet the ceiling.
    const trim=remainder?[]:rows.filter(r=>r.target>0&&(r.sellable||r.target>r.current)).sort((a,b)=>(a.current===0?0:1)-(b.current===0?0:1)||rankGap(b,a)||(b.target*b.price-b.ideal)-(a.target*a.price-a.ideal)||a.code.localeCompare(b.code));
    for(const r of trim){
      if(fits())break;
      const old=r.target,floor=r.sellable?0:r.current;r.target=floor;
      if(!fits()){r.reason='總資金／95%上限調整';continue;}
      let low=floor,high=old;
      while(low<high){const mid=low+Math.ceil((high-low)/2);r.target=mid;if(fits())low=mid;else high=mid-1;}
      r.target=low;r.reason='總資金／95%上限調整';
    }
    if(!remainder&&totals().exposure<.90-1e-12){
      // Fill new names first; touch held names only when the whole portfolio is below 90%.
      const add=rows.filter(r=>r.eligible&&r.buyable&&r.ideal>r.target*r.price).sort((a,b)=>(a.current===0?0:1)-(b.current===0?0:1)||rankGap(a,b)||(b.ideal-b.target*b.price)-(a.ideal-a.target*a.price)||a.code.localeCompare(b.code));
      for(const r of add){
        const t=totals();if(t.exposure>=.925-1e-12)break;
        const old=r.target,goal=Math.max(old,Math.min(Math.floor(r.ideal/r.price),old+Math.ceil((.925*t.nav-t.invested)/r.price)));
        let low=old,high=goal;
        while(low<high){const mid=low+Math.ceil((high-low)/2);r.target=mid;if(fits())low=mid;else high=mid-1;}
        r.target=low;if(low!==old)r.reason='整體低於90%，補足配置';
      }
    }
    // 可以買、也在名單內，卻一股都沒分到的新股票：只供顯示，不影響股數。
    for(const r of rows)r.unfunded=!!r.eligible&&r.buyable&&!r.current&&!r.target&&r.ideal>0;
    const result=totals();
    if(![result.invested,result.fees,result.nav,result.cash].every(Number.isFinite))throw Error('試算金額無效。');
    for(const r of rows){r.change=r.target-r.current;r.side=r.change>0?'BUY':r.change<0?'SELL':'HOLD';r.fee=fee(Math.abs(r.change)*r.price,r.change<0);if(!r.change)r.reason=r.tradable?'續抱不動':r.reason;}
    const pendingHoldings=remainder?.pending?remainder.pending.filter(x=>!credited.has(pendingKey(x))):(current.pending_assets||[]).map(x=>{
      const previousPending=priorPending.find(y=>pendingKey(y)===pendingKey(x));
      let shares=previousPending?.shares;
      if(shares===undefined){
        if(x.ex_date>previous.rebalance_date&&Number.isFinite(x.grant_ratio))shares=Math.floor((originalHeld[x.code]||0)*(x.grant_ratio-1)+1e-8);
        else shares=Math.floor(Number(x.shares)*previousCapital/Number(previous.capital_basis||previous.portfolio_value||previousCapital)+1e-8);
      }
      return {code:String(x.code),shares,ex_date:x.ex_date,tradable_date:x.tradable_date||null};
    }).filter(x=>x.shares>0);
    // 補單的股票是已經決定要買的，實際持股比推算多幾股時容許超出 1%，不因此整份重算。
    const slack=remainder?.01:0,withinBudget=result.nav>0&&result.cash>=-1e-7-slack*capital&&result.exposure<=.95+slack+1e-10;
    return {...result,rows,capital,previousCapital,source,previousDate:previous.rebalance_date,date:current.rebalance_date,withinBudget,bandReached:withinBudget&&result.exposure>=.90-1e-10,
      snapshot:{schema:1,rebalance_date:current.rebalance_date,capital,pendingHoldings,holdings:rows.map(r=>({code:r.code,shares:r.carry??r.target})).filter(h=>h.shares>0),
        before:remainder?remainder.before:rows.filter(r=>r.current>0).map(r=>({code:r.code,shares:r.current}))}};
  }
  // 減資停牌：券商總資產不含該檔，補回「減資後股數×恢復買賣參考價＋待退還股款」。
  // rows 是試算出的目前持股；恢復買賣日在本次調倉日之後者，rows 仍是減資前股數。
  function capitalAddback({broker,items,rows,rebalanceDate}){
    const added=items.map(item=>{
      const shares=rows.find(r=>r.code===item.code)?.current||0,converted=item.resume_date<=rebalanceDate;
      const after=converted?shares:Math.floor(shares*item.ratio+1e-8);
      const old=converted?Math.ceil(shares/item.ratio-1e-8):shares;
      const stock=after*item.reference,refund=old*item.refund;
      return {code:item.code,name:item.name,old,after,reference:item.reference,stock,refund,total:stock+refund};
    }).filter(r=>r.old>0);
    return {rows:added,total:Math.round(broker+added.reduce((sum,r)=>sum+r.total,0))};
  }
  root.weeklyCapitalPlan=weeklyCapitalPlan;root.capitalAddback=capitalAddback;
  if(typeof module!=='undefined'&&module.exports)module.exports={weeklyCapitalPlan,capitalAddback};
})(typeof globalThis!=='undefined'?globalThis:this);
