(function(root){
  'use strict';
  root.initOrderPlanner=function({data,getTargets,getCapital,money,onHoldings=()=>{},now=()=>new Date(Date.now()+8*3600e3).toISOString().slice(0,16)}){
    const $=id=>document.getElementById(id);
    // first：舊版（沒有記時間）存的本週起始持股，補單時用來分辨哪些股票原本有買賣。
    let holdings=null,confirmedAt=null,since=null,first=null,prices={},lastSides={},edited=false,oldWeek=false;
    // 上次輸入的持股只存在這台裝置的瀏覽器（localStorage），不會上傳。
    const KEY='v6_order_holdings';
    // 記住「哪一週確認過」：隔週只帶回文字供修改，不自動採用舊股數。
    const CONFIRMED='v6_order_holdings_confirmed';
    const nameMap=()=>{const m={};for(const [code,q] of Object.entries(data.order_quotes||{}))if(q&&q.name)m[q.name]=code;
      try{for(const t of getTargets()||[])if(t.name)m[t.name]=String(t.code);}catch(_){}return m;};
    try{const last=localStorage.getItem(KEY);if(last&&!$('order-holdings').value)$('order-holdings').value=last;}catch(_){}
    try{const c=JSON.parse(localStorage.getItem(CONFIRMED)||'null');if(c&&c.week===data.rebal_date&&Array.isArray(c.holdings)&&c.holdings.every(h=>typeof h?.code==='string'&&Number.isSafeInteger(h.shares)&&h.shares>=0)){holdings=c.holdings.map(h=>({code:h.code,shares:h.shares,name:''}));confirmedAt=typeof c.at==='string'?c.at:null;since=typeof c.since==='string'?c.since:null;first=Array.isArray(c.first)?c.first:confirmedAt?null:c.holdings;}
      if(c&&c.week!==data.rebal_date){
        // 留著的是上次調倉「前」的股數，不能當成現在庫存；改帶入上週調整後的持股供核對。
        oldWeek=true;$('order-holdings').value='';
        const week=JSON.parse(localStorage.getItem('v4_weekly_capital_snapshots_v1')||'{}')[c.week],list=(week?.byCapital||[]).filter(x=>Array.isArray(x?.holdings)),{entry:last}=root.weeklyCarriedChoices(list,NaN);
        // 上週試算過多個金額又沒標記下單的是哪份時，不代填，避免把試算當成庫存。
        if(c.week===data.previous_capital_signal?.rebalance_date&&Array.isArray(last?.holdings))$('order-holdings').value=last.holdings.map(h=>h.code+' '+h.shares).join('\n');
      }}catch(_){}
    const sharesKey=list=>list.filter(h=>h.shares).map(h=>h.code+':'+h.shares).sort().join();
    // since：這組股數最早是什麼時候填的；只是再按一次計算、股數沒變時保留。
    // time：使用者這次沒有改內容、只是沿用之前留下的文字時，不可當成剛填的，記為時間不明。
    function confirmTyped(time=now()){
      const typed=OrderPlanner.parseHoldings($('order-holdings').value,nameMap());
      since=holdings&&sharesKey(holdings)===sharesKey(typed)?since||confirmedAt:null;
      holdings=typed;edited=false;confirmedAt=time;prices={};lastSides={};
      try{localStorage.setItem(KEY,$('order-holdings').value.trim());localStorage.setItem(CONFIRMED,JSON.stringify({week:data.rebal_date,at:confirmedAt,...(since?{since}:{}),...(first?{first}:{}),holdings:holdings.map(h=>({code:h.code,shares:h.shares}))}));}catch(_){}
      oldWeek=false;
    }
    // 另一個分頁填了比較新的持股，這一頁又沒有正在修改：改用新的那份。
    function adoptNewer(){
      if(edited)return;
      try{
        const c=JSON.parse(localStorage.getItem(CONFIRMED)||'null');
        if(c?.week!==data.rebal_date||typeof c.at!=='string'||!(c.at>(confirmedAt||''))||!c.holdings.every(h=>typeof h?.code==='string'&&Number.isSafeInteger(h.shares)&&h.shares>=0))return;
        holdings=c.holdings.map(h=>({code:h.code,shares:h.shares,name:''}));confirmedAt=c.at;since=typeof c.since==='string'?c.since:null;prices={};lastSides={};$('order-holdings').value=localStorage.getItem(KEY)||'';
      }catch(_){}
    }
    // 上方「計算本週買賣」也會讀這裡：這次剛改過的內容直接採用；上週總資金留空時（useSaved）連帶回的舊內容一起採用。
    function getActual(useSaved=false){
      adoptNewer();
      const typed=$('order-holdings').value.trim();
      if(edited&&!typed){holdings=null;edited=false;try{localStorage.removeItem(KEY);localStorage.removeItem(CONFIRMED);}catch(_){}}
      if(typed&&(edited||(!holdings&&useSaved&&!oldWeek)))confirmTyped(edited?now():null);
      return holdings?{at:confirmedAt,since,first,holdings:holdings.map(h=>({code:String(h.code),shares:h.shares}))}:typed?{stale:true}:null;
    }
    const sideLabel=row=>row.side==='SELL'&&row.target>0?'減碼':{BUY:'買進',SELL:'賣出',HOLD:'不用動'}[row.side];
    function render(){
      if(holdings===null)return;
      try{
        const capital=getCapital();
        const targets=getTargets();
        const preliminary=OrderPlanner.planOrders({targets,holdings,quotes:data.order_quotes||{},capital,stress:$('order-mode').value==='stress'});
        for(const row of preliminary.rows)if(lastSides[row.code]!==row.side)delete prices[row.code];
        const plan=OrderPlanner.planOrders({targets,holdings,quotes:data.order_quotes||{},capital,prices,stress:$('order-mode').value==='stress',
          commissionRate:data.buy_fee,minimum:data.minimum_commission,saleTax:data.fee_model?.stock_sale_tax??.003});
        lastSides=Object.fromEntries(plan.rows.map(r=>[r.code,r.side]));
        const table=$('order-table');table.replaceChildren();
        // 價格日期只在標題寫一次；個別股票缺漏或比最新一批舊，才在該列提醒。
        const latest=[...Object.values(data.order_quotes||{}).map(q=>q.date),...plan.rows.map(r=>r.price_date)].filter(Boolean).sort().at(-1)||'';
        const head=table.createTHead().insertRow();
        for(const label of ['股票','動作','這次買賣股數','目前 → 目標','建議掛單限價（±1%）','資金試算價（可修改'+(latest?'，行情 '+latest:'')+'）','預估扣款／淨入款']){const th=document.createElement('th');th.textContent=label;head.appendChild(th);}
        const body=table.createTBody();
        const sorted=plan.rows.filter(r=>r.current||r.target).sort((a,b)=>({SELL:0,BUY:1,HOLD:2}[a.side]-{SELL:0,BUY:1,HOLD:2}[b.side])||a.code.localeCompare(b.code));
        for(const row of sorted){
          const tr=body.insertRow();if(row.side==='SELL'&&row.target>0)tr.className='is-reduction';tr.insertCell().textContent=row.code+' '+row.name;
          tr.insertCell().textContent=sideLabel(row);tr.insertCell().textContent=Math.abs(row.change)+' 股';
          tr.insertCell().textContent=row.current+' → '+row.target;
          const limit=tr.insertCell();
          if(row.side!=='HOLD'&&Number.isFinite(row.suggested)){
            limit.textContent=String(row.suggested);
          }else limit.textContent='—';
          const cell=tr.insertCell();
          if(row.side!=='HOLD'){
            const input=document.createElement('input');input.type='number';input.min='.01';input.step='.01';input.className='order-price';
            input.setAttribute('aria-label',row.code+' 委託價');input.value=Number.isFinite(row.price)&&row.price>0?row.price:'';
            input.addEventListener('change',()=>{prices[row.code]=input.value===''?null:Number(input.value);render();});cell.appendChild(input);
          }else cell.textContent='—';
          const stale=date=>!date||(!!data.sig_date&&date<data.sig_date);
          if(stale(row.price_date)||row.price_date<latest||stale(row.status_date)){const note=document.createElement('div');note.className='note';note.textContent='⚠ 行情 '+(row.price_date||'缺漏')+'｜狀態核對 '+(row.status_date||'缺漏');cell.appendChild(note);}
          if(row.prepay){const flag=document.createElement('div');flag.className='note';flag.style.color='#ffca78';flag.textContent='⚠ '+row.prepay.label+'（'+row.prepay.start+'～'+row.prepay.end+'）：下單即扣全額';cell.appendChild(flag);}
          tr.insertCell().textContent=row.issues.length?row.issues.join('；'):row.side==='BUY'?money(row.amount+row.fee):row.side==='SELL'?money(row.amount-row.fee):'—';
        }
        const summary=$('order-summary');summary.className='note';
        const text=['買單預留金額（含費用）：'+money(plan.buyCost),'賣單全成交後預估淨收入：'+money(plan.sellNet)];
        const prepayRows=plan.rows.filter(r=>r.prepay);
        if(prepayRows.length)text.push('⚠ '+prepayRows.map(r=>r.code+' '+r.name).join('、')+' 為第二次處置（全額預收）：下單時交割帳戶就要有約 '+money(plan.prepayCost)+'（依上表委託價），當天賣股的錢不能抵；請先確認券商是否接受這類股票的盤後零股預約單。');
        else if(data.order_quotes&&Object.keys(data.order_quotes).length&&!data.prepay_checked)text.push('本週處置公告未核對成功，請自行確認買進股票是否為全額預收。');
        if(!plan.complete){text.push('有缺價或交易狀態未確認的項目，上述僅為已可估項目的小計；整份資金檢查尚未通過。');summary.className='warnbox';}
        else if(!plan.budgetComplete){text.push('部分現有持股缺少行情，無法核對總資金；請等待報價補齊。');summary.className='warnbox';}
        else{
          text.push(plan.withinCapital?'總資金足夠，全部成交後預估剩餘 '+money(plan.budgetBalance)+'。':plan.netCash<0?'輸入總資金少於目前持股估值，請確認輸入總資金或當次持股。':'委託價壓力估算超出總資金 '+money(-plan.budgetBalance)+'；請調整價格或減少買進股數。');
          if(!plan.withinCapital)summary.className='warnbox';
        }
        if(prepayRows.length)summary.className='warnbox';
        summary.textContent=text.join('　');
        $('order-error').textContent='';$('order-results').hidden=false;
        $('order-copy').onclick=async()=>{
          const text='總資金 '+getCapital()+' 元｜'+data.release_version+'｜目標基準 '+data.rebal_date+'\n'+
            sorted.map(r=>r.code+' '+r.name+' '+sideLabel(r)+' '+Math.abs(r.change)+' 股'+(r.issues.length?'（'+r.issues.join('；')+'）':'')).join('\n');
          try{await navigator.clipboard.writeText(text);$('order-copy-note').textContent='已複製';}catch(_){$('order-copy-note').textContent='無法複製，請直接參考下表。';}
        };
      }catch(error){$('order-error').textContent=error.message;$('order-results').hidden=true;}
    }
    $('order-calc').addEventListener('click',()=>{try{confirmTyped(now());onHoldings();render();}catch(e){$('order-error').textContent=e.message;$('order-results').hidden=true;holdings=null;edited=false;try{localStorage.removeItem(CONFIRMED);}catch(_){}onHoldings();}});
    $('order-clear').addEventListener('click',()=>{try{localStorage.removeItem(KEY);localStorage.removeItem(CONFIRMED);}catch(_){}holdings=null;edited=false;prices={};lastSides={};$('order-holdings').value='';$('order-results').hidden=true;$('order-error').textContent='';$('order-copy-note').textContent='';onHoldings();});
    $('order-holdings').addEventListener('input',()=>{edited=true;});
    $('order-mode').addEventListener('change',()=>{prices={};render();});
    return {render,getActual};
  };
})(typeof globalThis!=='undefined'?globalThis:this);
