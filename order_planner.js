/* Optional, local-only holdings differences and conditional order-price budgets. */
(function (root) {
  'use strict';
  const validCode = c => /^[1-9]\d{3}$/.test(String(c));
  const validQuantity = q => Number.isSafeInteger(q) && q >= 0;
  // names：股票名稱 → 代號，讓使用者可只填「大世科 71」。
  function parseHoldings(text, names={}) {
    text=String(text).trim();
    if (text==='空手') return [];
    if (!text) throw new Error('請輸入每檔「代號 股數」或「名稱 股數」；目前空手請輸入「空手」。');
    const seen=new Set();
    return text.split(/\r?\n/).filter(s=>s.trim()).map((line,i)=>{
      line=line.trim();
      const byName=line.match(/^(\S*[^\d\s,，]\S*)[\s,，]+([\d,]+)$/);
      if (byName && !/^[1-9]\d{3}$/.test(byName[1])) {
        const code=Object.prototype.hasOwnProperty.call(names,byName[1])?String(names[byName[1]]):'';
        if (!validCode(code)) throw new Error('第'+(i+1)+'行找不到「'+byName[1]+'」，請改填股票代號。');
        line=code+' '+byName[1]+' '+byName[2];
      }
      const match=line.match(/^([1-9]\d{3})[\s,，]+(?:(\S+)\s+)?([\d,]+)$/);
      const code=match?.[1], raw=match?.[3]||'', normalized=raw.replace(/,/g,'');
      if (!match || (match[2] && /^\d+$/.test(match[2])) || !/^(?:\d+|\d{1,3}(?:,\d{3})+)$/.test(raw) || !validQuantity(Number(normalized)))
        throw new Error('第'+(i+1)+'行請填「股票代號 股數」或「名稱 股數」，股數須為非負整數，單位是股。');
      if (seen.has(code)) throw new Error(code+' 重複輸入，請合併成一行。');
      seen.add(code);return {code,shares:Number(normalized),name:match[2]||''};
    });
  }
  // 證交所新制：2027-07-05 起 1000 元以上股票升降單位由 5 元降為 1 元。
  const THOUSAND_TICK_ONE_FROM='2027-07-05';
  const taipeiDate=(now=new Date())=>new Date(now.getTime()+8*3600e3).toISOString().slice(0,10);
  function tickSize(price, date=taipeiDate()) {
    return price<10?.01:price<50?.05:price<100?.1:price<500?.5:price<1000?1:(date>=THOUSAND_TICK_ONE_FROM?1:5);
  }
  function bandPrice(reference, side, date=taipeiDate(), pct=.1) {
    if (!Number.isFinite(reference) || reference<=0) return null;
    const raw=reference*(side==='BUY'?1+pct:1-pct);
    const tick=tickSize(raw,date);
    const units=raw/tick;
    return Math.max(.01,Number(((side==='BUY'?Math.floor(units+1e-8):Math.ceil(units-1e-8))*tick).toFixed(2)));
  }
  // 建議掛單限價：前一個交易日收盤價買進＋1%／賣出－1%，僅供想限制價格的人參考。
  // 前一天預約盤後零股時用 ±10%：單一價格集合競價，掛漲停只是上限；用 ±1% 預約約三分之一掛不到（隔天漲跌超過 1%）。
  const SUGGESTED_LIMIT_PCT=.01;
  const suggestedPrice=(reference, side, date=taipeiDate())=>bandPrice(reference, side, date, SUGGESTED_LIMIT_PCT);
  function planOrders({targets,holdings,quotes={},cash=null,capital=null,prices={},stress=true,tradeDate=taipeiDate(),commissionRate=.000399,minimum=1,saleTax=.003}) {
    if (capital!==null && (!Number.isFinite(capital)||capital<=0)) throw new Error('總資金須為正數。');
    if (cash!==null && (!Number.isFinite(cash)||cash<0)) throw new Error('可用現金須為非負金額。');
    if (![commissionRate,minimum,saleTax].every(n=>Number.isFinite(n)&&n>=0) || commissionRate>=1 || saleTax>=1) throw new Error('費率無效。');
    const target=new Map(),held=new Map();
    for (const row of targets) {
      const code=String(row.code);
      if (!validCode(code)||!validQuantity(row.quantity)||target.has(code)) throw new Error('目標股數或代號無效。');
      target.set(code,row);
    }
    for (const row of holdings) {
      const code=String(row.code);
      if (!validCode(code)||!validQuantity(row.shares)||held.has(code)) throw new Error('持股股數或代號無效。');
      held.set(code,row);
    }
    let buyCost=0,sellNet=0,fees=0,prepayCost=0;
    const rows=[...new Set([...target.keys(),...held.keys()])].sort().map(code=>{
      const t=target.get(code),h=held.get(code),q=quotes[code]||{};
      const current=h?.shares||0,goal=t?.quantity||0,change=goal-current;
      const side=change>0?'BUY':change<0?'SELL':'HOLD';
      const custom=Object.prototype.hasOwnProperty.call(prices,code);
      const base=Number(q.price);
      const price=custom?prices[code]:(side==='HOLD'?base:(stress?bandPrice(base,side,tradeDate):base));
      const issues=[];
      if (side!=='HOLD') {
        if (q.tradable!==true) issues.push('交易狀態待確認或不可交易');
        if (!Number.isFinite(price)||price<=0) issues.push('請補有效委託價');
      }
      const amount=side==='HOLD'||issues.length?0:Math.abs(change)*price;
      if (!Number.isFinite(amount)) throw new Error('交易金額過大。');
      const commission=amount?Math.max(minimum,Math.floor(amount*commissionRate+1e-9)):0;
      const tax=side==='SELL'?Math.floor(amount*saleTax+1e-9):0,fee=commission+tax;
      // 第二次處置（全額預收）：下單時就要有現金，當天賣股款項不能抵。
      const prepay=side==='BUY'&&q.prepay&&String(q.prepay.end||'')>=tradeDate?q.prepay:null;
      if (side==='BUY') buyCost+=amount+fee;
      if (prepay) prepayCost+=amount+fee;
      if (side==='SELL') sellNet+=amount-fee;
      fees+=fee;
      const suggested=side==='HOLD'?null:suggestedPrice(base,side,tradeDate);
      return {code,name:t?.name||q.name||h?.name||code,current,target:goal,change,side,price,suggested,
        price_date:q.date||null,status_date:q.status_date||null,custom_price:custom,amount,commission,tax,fee,issues,prepay};
    });
    const complete=!rows.some(r=>r.issues.length);
    const valuationMissing=rows.filter(r=>r.current>0 && (!Number.isFinite(Number(quotes[r.code]?.price))||Number(quotes[r.code]?.price)<=0)).map(r=>r.code);
    const currentValue=valuationMissing.length?null:rows.reduce((sum,r)=>sum+r.current*Number(quotes[r.code]?.price||0),0);
    const netCash=capital!==null&&currentValue!==null?capital-currentValue:null;
    const budgetComplete=capital!==null&&complete&&currentValue!==null;
    const requiredCapital=budgetComplete?currentValue-sellNet+buyCost:null;
    const budgetBalance=budgetComplete?capital-requiredCapital:null;
    if ([currentValue,netCash,requiredCapital,budgetBalance].some(n=>n!==null&&!Number.isFinite(n))) throw new Error('資產總金額過大。');
    if (![buyCost,sellNet,fees].every(Number.isFinite)) throw new Error('交易總金額過大。');
    return {rows,buyCost,sellNet,fees,prepayCost,complete,cash,capital,currentValue,netCash,valuationMissing,budgetComplete,requiredCapital,budgetBalance,
      withinCapital:budgetComplete&&netCash>=0&&budgetBalance>=-1e-7,
      canAffordNow:complete&&cash!==null&&cash>=buyCost,
      shortageNow:complete&&cash!==null?Math.max(0,buyCost-cash):null,
      afterSalesBalance:complete&&cash!==null?cash+sellNet-buyCost:null};
  }
  const api={parseHoldings,bandPrice,suggestedPrice,tickSize,planOrders};
  if (typeof module!=='undefined'&&module.exports) module.exports=api;
  root.OrderPlanner=api;
})(typeof globalThis!=='undefined'?globalThis:this);
