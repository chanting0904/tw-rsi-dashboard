(function(root){
  'use strict';
  const pricePolicy='signal_close_v2';
  function snapshotBasis(signal){
    return JSON.stringify({date:signal.rebalance_date,basis:signal.price_basis_date,capital:[signal.capital_basis,signal.portfolio_value],
      fees:[signal.buy_fee,signal.minimum_commission,signal.fee_model?.stock_sale_tax],receivables:signal.receivables,
      actions:(signal.actions||[]).map(a=>[a.stock_code,a.action,a.price,a.price_date,a.price_kind,a.post_shares,a.current_shares,
        a.post_weight,a.target_weight,a.planner_target_weight,a.strategy_target_weight,a.allocation_eligible,a.trading_status,a.buy_allowed,a.sell_allowed])
        .sort((a,b)=>String(a[0]).localeCompare(String(b[0]))),
      pending:signal.pending_assets||[],deliveries:signal.stock_deliveries||[],restricted:signal.restricted_assets||[]});
  }
  function signalQuotes(signal){
    return Object.fromEntries((signal.actions||[]).map(a=>[a.stock_code,{price:a.price,date:a.price_date||signal.price_basis_date,
      tradable:a.trading_status===undefined||['TRADABLE','OUTSIDE_TARGET'].includes(a.trading_status),buyable:a.buy_allowed!==false,sellable:a.sell_allowed!==false}]));
  }
  const backupPrefix='V5備份1:',siteUrl='https://chanting0904.github.io/tw-rsi-dashboard/';
  function hashText(text){let h=0x811c9dc5;for(let i=0;i<text.length;i++){h^=text.charCodeAt(i);h=Math.imul(h,0x01000193)>>>0;}return h.toString(16).padStart(8,'0');}
  // A short code carries one saved record to another device; the signal hash ties it to the exact week it was made for.
  function backupCode(record){
    const json=JSON.stringify({d:record.rebalance_date,c:record.capital,h:record.holdings.map(x=>[x.code,x.shares]),p:record.pendingHoldings??null,k:hashText(record.signal_basis)})
      .replace(/[\u0080-￿]/g,c=>'\\u'+c.charCodeAt(0).toString(16).padStart(4,'0'));
    return backupPrefix+root.btoa(json).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
  }
  function readBackup(text,signals){
    const match=new RegExp(backupPrefix+'([A-Za-z0-9_-]+)').exec(text||'');
    if(!match)throw Error('找不到備份碼，請貼上含有「'+backupPrefix+'」的整段文字。');
    let body;
    try{const s=match[1].replace(/-/g,'+').replace(/_/g,'/');body=JSON.parse(root.atob(s+'==='.slice((s.length+3)%4)));}catch(_){throw Error('備份碼不完整，請重新複製整段。');}
    if(typeof body?.d!=='string'||!Number.isFinite(body.c)||!Array.isArray(body.h)||!(Array.isArray(body.p)||body.p===null)||typeof body.k!=='string'
      ||!body.h.every(x=>Array.isArray(x)&&typeof x[0]==='string'&&Number.isSafeInteger(x[1])&&x[1]>=0))throw Error('備份碼格式不正確。');
    const signal=signals.find(s=>s?.rebalance_date===body.d&&hashText(snapshotBasis(s))===body.k);
    if(!signal)throw Error('這組備份碼是 '+body.d+' 的紀錄，和網頁目前的上週或本週資料對不上，無法使用。');
    const record={schema:1,rebalance_date:body.d,capital:body.c,holdings:body.h.map(([code,shares])=>({code,shares})),price_policy:pricePolicy,signal_basis:snapshotBasis(signal)};
    if(body.p!==null)record.pendingHoldings=body.p;
    return record;
  }
  root.initWeeklyCapital=function({data,money,isReady=()=>true,onChange=()=>{},getActual=()=>null,today=()=>new Date(Date.now()+8*3600e3).toISOString().slice(0,10)}){
    const $=id=>document.getElementById(id),key='v4_weekly_capital_snapshots_v1';
    let plan=null,record=null,saved={};
    const addback=data.capital_addback||[],resumed=()=>addback.some(x=>x.resume_date<=today());
    try{saved=JSON.parse(localStorage.getItem(key)||'{}');if(!saved||Array.isArray(saved)||typeof saved!=='object')saved={};}catch(_){saved={};}
    // One week may be tried with several amounts; keep each so the amount actually used can be carried.
    const savedEntries=date=>{const e=saved[date];return !e?[]:Array.isArray(e.byCapital)?e.byCapital:[e];};
    // 同一台瀏覽器預設直接接續上週最後的持股，不要求上週金額相同。填過實際持股的紀錄優先，其次才是金額相同的試算。
    function carriedEntry(previous,amount){
      const basis=snapshotBasis(previous),codes=new Set((previous?.actions||[]).map(a=>String(a.stock_code)));
      const usable=savedEntries(previous?.rebalance_date).filter(x=>x.price_policy===pricePolicy&&Array.isArray(x.holdings)
        &&(x.signal_basis===basis||(x.actual&&x.holdings.every(h=>codes.has(String(h.code))))));
      const real=usable.filter(x=>x.actual),pool=real.length?real:usable;
      return pool.find(x=>x.capital===amount)||pool[pool.length-1]||null;
    }
    function store(entry){
      saved[entry.rebalance_date]={byCapital:[...savedEntries(entry.rebalance_date).filter(x=>x.capital!==entry.capital),entry].slice(-5)};
      saved=Object.fromEntries(Object.entries(saved).sort(([a],[b])=>a.localeCompare(b)).slice(-6));
      try{localStorage.setItem(key,JSON.stringify(saved));return true;}catch(_){return false;}
    }

    function resetSummary(){
      for(const id of ['preview-buy-count','preview-sell-count','preview-exposure','preview-cash'])$(id).textContent='—';
      $('preview-result-note').textContent='輸入兩週總資金後，查看這次需要買賣的股數。';
    }
    function renderOverview(value,rows){
      $('preview-buy-count').textContent=rows.filter(r=>r.side==='BUY').length+' 檔';
      $('preview-sell-count').textContent=rows.filter(r=>r.side==='SELL').length+' 檔';
      $('preview-exposure').textContent=(value.exposure*100).toFixed(2)+'%';
      $('preview-cash').textContent=money(value.cash);
      $('preview-result-note').textContent='依本週 '+money(value.capital)+' 試算 · 不用動 '+rows.filter(r=>r.side==='HOLD').length+' 檔 · 預估費稅 '+money(value.fees)+(value.reservedAssets>0?' · 待領權益 '+money(value.reservedAssets):'')+(!value.bandReached?' · 配置未達90%，差額保留現金':'');
    }
    // 本週強弱排名：前5／6-10／11-15 為買進區，16-20 為續抱保留區，其餘未入榜。
    function rankBadge(rank){
      const badge=document.createElement('span'),n=Number(rank);
      const ranked=Number.isInteger(n)&&n>0;
      badge.className='stock-rank '+(!ranked?'rank-none':n<=5?'rank-top':n<=10?'rank-high':n<=15?'rank-mid':'rank-keep');
      badge.textContent=ranked?'第 '+n+' 名':'未入榜';
      return badge;
    }
    const byRank=(a,b)=>{const x=Number.isInteger(a.rank)?a.rank:1e9,y=Number.isInteger(b.rank)?b.rank:1e9;return x-y||a.code.localeCompare(b.code);};
    function renderGroupedRows(rows){
      const rootTable=$('weekly-capital-table');rootTable.replaceChildren();
      for(const group of [{side:'SELL',label:'賣出／減碼',cls:'sell'},{side:'BUY',label:'買進／加碼',cls:'buy'},{side:'HOLD',label:'續抱不用動',cls:'hold'}]){
        const list=rows.filter(r=>r.side===group.side),box=document.createElement('details');box.className='order-group '+group.cls;box.open=group.side!=='HOLD';
        const heading=document.createElement('summary'),name=document.createElement('span'),count=document.createElement('span');name.className='group-name';name.textContent=group.label;count.className='group-count';count.textContent=list.length+' 檔';heading.append(name,count);box.appendChild(heading);
        if(!list.length){const empty=document.createElement('p');empty.className='group-empty';empty.textContent='本週沒有這類操作';box.appendChild(empty);rootTable.appendChild(box);continue;}
        const table=document.createElement('table'),head=table.createTHead().insertRow();for(const text of ['股票','本次下單','原有 → 調整後','原因']){const th=document.createElement('th');th.textContent=text;head.appendChild(th);}
        const body=table.createTBody();
        for(const r of list){const tr=body.insertRow(),stock=tr.insertCell(),code=document.createElement('span'),name=document.createElement('strong');if(r.side==='SELL'&&r.target>0)tr.className='is-reduction';code.className='stock-code';code.textContent=r.code;name.className='stock-name';name.textContent=r.name;stock.append(rankBadge(r.rank),code,name);
          const quantity=tr.insertCell(),number=document.createElement('strong'),label=document.createElement('small');quantity.className='order-quantity';number.textContent=r.side==='HOLD'?'—':Math.abs(r.change)+' 股';label.textContent=r.side==='BUY'?(r.current?'加碼':'新買'):r.side==='SELL'?(r.target?'減碼':'賣出'):'不用動';quantity.append(number,label);
          const bridge=tr.insertCell();bridge.className='share-bridge';bridge.textContent=r.current+' → '+r.target+' 股';
          const reason=tr.insertCell(),details=document.createElement('details'),summary=document.createElement('summary'),text=document.createElement('p');details.className='row-reason';summary.textContent='查看';text.textContent=r.reason;details.append(summary,text);reason.appendChild(details);
        }
        box.appendChild(table);rootTable.appendChild(box);
      }
    }
    function invalidate(){$('addback-note').textContent='';plan=null;record=null;resetSummary();$('weekly-capital-copy-note').textContent='';$('weekly-capital-results').hidden=true;$('weekly-capital-error').textContent='請確認兩週總資金後，按「計算本週買賣」。';onChange();}
    function calculate(){
      plan=null;record=null;resetSummary();$('weekly-capital-results').hidden=true;$('weekly-capital-copy-note').textContent='';
      try{
        if(!data.sig_validated||!isReady())throw Error('本週訊號尚未確認完成，暫不產生買賣清單；請先確認頁首狀態。');
        const previous=data.previous_capital_signal,current=data.capital_signal;
        const adjustmentReference=data.previous_model_signal||previous;
        const broker=Number($('cap').value),previousBlank=!$('cap-previous').value,previousInput=Number($('cap-previous').value);
        const savedWeek=savedEntries(previous?.rebalance_date),snapshot=carriedEntry(previous,previousInput);
        const actual=getActual(previousBlank&&!snapshot?.actual);
        if(previousBlank&&!actual?.holdings&&!snapshot){$('order-planner').open=true;throw Error('上週總資金留空時，需要知道你的持股：請在下方「輸入實際持股」填入每檔股數，再按一次「計算本週買賣」。只要輸入一次，下週就會自動接續。');}
        // 有本週確認過的實際持股時，原有股數以它為準，上週總資金可留空。
        const previousCapital=!actual?.holdings&&snapshot?snapshot.capital:previousInput||(actual?.holdings?broker:0);
        const known=new Set((current?.actions||[]).map(a=>String(a.stock_code)));
        const actualHoldings=actual?.holdings?actual.holdings.filter(h=>known.has(h.code)):null;
        const outside=actual?.holdings?actual.holdings.filter(h=>h.shares&&!known.has(h.code)).map(h=>h.code):[];
        // 目前持股不受本週總資金影響，先試算一次取得停牌股的股數，再加回總資金。
        let capital=broker,added=null;
        if(addback.length&&$('addback-on').checked){
          const held=root.weeklyCapitalPlan({previous,current,previousCapital,capital:broker,quotes:signalQuotes(current),snapshot,adjustmentReference,actualHoldings});
          added=root.capitalAddback({broker,items:addback,rows:held.rows,rebalanceDate:current.rebalance_date});capital=added.total;
        }
        const result=root.weeklyCapitalPlan({previous,current,previousCapital,capital,quotes:data.order_quotes||{},snapshot,adjustmentReference,actualHoldings});
        if(!result.withinBudget)throw Error('受限持股或費用使配置超出本週資金／95%上限，已停止產生可執行清單。');
        const anchor=root.weeklyCapitalPlan({previous,current,previousCapital,capital,quotes:signalQuotes(current),snapshot,adjustmentReference,actualHoldings});
        if(!anchor.withinBudget)throw Error('訊號基準配置超出資金／95%上限，暫不產生可承接的清單。');
        // Show the signal-basis plan: the list on screen is exactly what next week carries.
        plan=anchor;
        const rows=[...plan.rows].filter(r=>r.current||r.target).sort(byRank);
        renderGroupedRows(rows);
        renderOverview(plan,rows);$('weekly-capital-summary').textContent='';
        if(plan.source==='actual')$('weekly-capital-basis').textContent='本週 '+plan.date+'；✅ 原有股數使用你在下方輸入的實際持股，不是用上週總資金推算。'+(outside.length?'⚠ '+outside.join('、')+' 不在本週策略資料，上方清單沒有列入，請看下方核對表。':'')+' 調整後的股數已記在這台瀏覽器：若全部照清單成交，下週會自動接續，不用再輸入持股；有未成交或股數不同時，請再更新下方持股。';
        else $('weekly-capital-basis').textContent=(actual?.stale&&!(plan.source==='saved'&&snapshot?.actual)?'⚠ 下方留有之前輸入的持股，但本週還沒確認，所以沒有採用；請核對後按「用實際持股計算」。':'')+'上週基準 '+plan.previousDate+' → 本週 '+plan.date+'；'+(plan.source==='saved'?'✅ 原有股數直接接續這台瀏覽器上週調整後的持股，與上週總資金填多少無關。上週有未成交的，請在下方更新實際持股。':'⚠ 注意：這台瀏覽器找不到上週用 '+money(plan.previousCapital)+' 算出的清單'+(savedWeek.length?'（上週資料已更新）':'')+'，原有股數改依上週模型推算，可能與上週畫面差幾股。有上週的備份碼，請先在下方「貼上備份碼」匯入再重算；沒有的話請對照券商庫存，不同時在下方輸入實際持股核對。')+' 本週清單一律用訊號基準價計算，之後股價漲跌不會改變清單或原有股數，下週會原樣承接。這是理論持股，未連接券商庫存；有未成交或實際股數不同，請在下方輸入完整實際持股，清單會改用真實股數計算。';
        $('weekly-capital-error').textContent='';$('weekly-capital-results').hidden=false;
        if(addback.length)$('addback-note').textContent=added?.rows.length?'本週總資金 ＝ 你填的 '+money(broker)+added.rows.map(r=>' ＋ '+r.name+' '+r.after+' 股 × '+r.reference+' 元（'+money(r.stock)+'）'+(r.refund?' ＋ 待退股款 '+money(r.refund):'')).join('')+' ＝ '+money(capital):added?'你的持股沒有這檔，沒有加任何金額。':'沒有加回，直接使用你填的 '+money(broker)+'。';
        record={...anchor.snapshot,...(addback.length?{input_capital:broker,addback:!!added}:{}),...(plan.source==='actual'||(plan.source==='saved'&&snapshot?.actual)?{actual:true}:{}),previous_capital:previousInput||null,price_policy:pricePolicy,signal_basis:snapshotBasis(current)};
        if(!store(record))$('weekly-capital-error').textContent='本次計算有效，但瀏覽器無法儲存股數；請按「存到 Telegram」或「複製備份碼」保存，下週貼回。';
        onChange();
      }catch(error){plan=null;resetSummary();$('weekly-capital-error').textContent=error.message;onChange();}
    }
    // 帶入這台瀏覽器記住的金額：本週算過→兩格都帶；新的一週→上週帶上次的本週金額、本週留白。
    function prefill(){
      const last=date=>{const e=savedEntries(date);return e.length?e[e.length-1]:null;};
      const now=last(data.capital_signal?.rebalance_date),before=last(data.previous_capital_signal?.rebalance_date);
      const previousValue=now?.previous_capital||before?.capital,currentValue=now?(now.input_capital??now.capital):null;
      let filled=false;
      if(Number.isFinite(previousValue)&&!$('cap-previous').value){$('cap-previous').value=String(previousValue);filled=true;}
      if(Number.isFinite(currentValue)&&!$('cap').value){$('cap').value=String(currentValue);filled=true;if(typeof Event==='function')$('cap').dispatchEvent?.(new Event('input'));}
      // 舊版紀錄存的是已加回後的總額，不可再加一次；已有本週紀錄時照當時的選擇。
      if(addback.length)$('addback-on').checked=now?now.addback===true:!resumed();
      if(filled)$('weekly-capital-error').textContent='已帶入這台瀏覽器記住的金額，請確認後按「計算本週買賣」。';
      return filled;
    }
    $('cap-previous').addEventListener('input',invalidate);$('cap').addEventListener('input',()=>{if(addback.length&&resumed())$('addback-on').checked=false;invalidate();});
    $('addback-on').addEventListener('change',invalidate);
    $('cap-apply').addEventListener('click',calculate);
    $('cap-reset').addEventListener('click',()=>{$('cap-previous').value='';invalidate();});
    $('weekly-capital-clear').addEventListener('click',()=>{saved={};try{localStorage.removeItem(key);}catch(_){}invalidate();$('weekly-capital-error').textContent='已清除理論股數紀錄；下次依上週模型重新推算。';});
    $('weekly-capital-copy').addEventListener('click',async()=>{
      if(!plan)return;
      const lines=plan.rows.filter(r=>r.change).sort((a,b)=>(a.side==='SELL'?0:1)-(b.side==='SELL'?0:1)||a.code.localeCompare(b.code)).map(r=>r.code+' '+r.name+' '+(r.side==='BUY'?'買進':r.target>0?'減碼':'賣出')+' '+Math.abs(r.change)+' 股');
      try{await navigator.clipboard.writeText('理論調倉 '+plan.date+'｜上週 '+plan.previousCapital+' 元｜本週 '+plan.capital+' 元\n'+(lines.join('\n')||'本週不用買賣'));$('weekly-capital-copy-note').textContent='已複製';}catch(_){$('weekly-capital-copy-note').textContent='無法複製，請參考下表。';}
    });
    $('weekly-capital-backup').addEventListener('click',async()=>{
      if(!record)return;
      try{await navigator.clipboard.writeText(backupCode(record));$('weekly-capital-copy-note').textContent='已複製備份碼，請存在記事本或 Telegram。';}catch(_){$('weekly-capital-copy-note').textContent='無法複製，請改用「存到 Telegram」。';}
    });
    $('weekly-capital-tg').addEventListener('click',()=>{
      if(!record||!plan)return;
      const names=Object.fromEntries(plan.rows.map(r=>[r.code,r.name]));
      const lines=record.holdings.map(h=>h.code+' '+(names[h.code]||'')+' '+h.shares+' 股');
      const text='V6 理論持股 '+record.rebalance_date+'｜本週總資金 '+record.capital+' 元\n'+(lines.join('\n')||'本週無持股')+
        '\n\n下週換電腦或手機時，把整段訊息貼回網頁「貼上備份碼」：\n'+backupCode(record);
      root.open('https://t.me/share/url?url='+encodeURIComponent(siteUrl)+'&text='+encodeURIComponent(text),'_blank','noopener');
      $('weekly-capital-copy-note').textContent='已開啟 Telegram，請選「儲存的訊息」或自己的聊天室送出。';
    });
    $('weekly-capital-import').addEventListener('click',()=>{
      try{
        const entry=readBackup($('weekly-capital-import-text').value,[data.previous_capital_signal,data.capital_signal]);
        if(!store(entry))throw Error('瀏覽器無法儲存，請改用一般（非無痕）視窗。');
        $('weekly-capital-import-note').textContent='已匯入 '+entry.rebalance_date+' 用 '+money(entry.capital)+' 算出的紀錄，請按「計算本週買賣」。';
        invalidate();prefill();
      }catch(error){$('weekly-capital-import-note').textContent=error.message;}
    });
    $('addback').hidden=!addback.length;
    if(addback.length)$('addback-label').textContent='自動加回停牌中的 '+addback.map(x=>x.name).join('、')+'（上面直接填 App 顯示的總資產）';
    if(addback.length)$('addback-help').textContent=addback.map(x=>x.name+' '+x.resume_date+' 恢復買賣').join('、')+'。App 的總資產已經包含這檔時請取消勾選，以免重複計算；恢復買賣當天起重新填總資產，會自動取消勾選。';
    prefill();
    return {validateFreshness:()=>{if(plan&&!isReady()){invalidate();$('weekly-capital-error').textContent='本週訊號狀態已改變，舊清單已隱藏；請等待確認後重新計算。';}},recalculate:()=>{if($('cap').value)calculate();},getCapital:()=>plan?plan.capital:null,getTargets:()=>plan?plan.rows.map(r=>({code:r.code,name:r.name,quantity:r.target})):null};
  };
})(typeof globalThis!=='undefined'?globalThis:this);
