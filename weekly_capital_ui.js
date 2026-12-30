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
  const sharesOf=x=>JSON.stringify([x.holdings.map(h=>String(h.code)+' '+h.shares).sort(),x.pendingHoldings??null]);
  // 同一週可能用幾個金額各試算一次，只有一次是真的照著下單，程式無從判斷是哪一次。
  // 順序：指定的上週總資金 → 按過「我照這份下單」（或匯入）的那份 → 只有一種股數時直接接續；其餘一律先問。
  function carriedChoices(entries,amount){
    const choices=[...new Map(entries.map(x=>[sharesOf(x),x])).values()];
    let named=entries.filter(x=>x.capital===amount);
    // 停牌加回時，使用者記得的是自己輸入的金額；只有一筆對得上才採用。
    if(!named.length){named=entries.filter(x=>x.input_capital===amount);if(named.length>1)named=[];}
    return {choices,named:named[0]||null,entry:named[0]||entries.find(x=>x.ordered)||(choices.length===1?choices[0]:null)};
  }
  root.weeklyCarriedChoices=carriedChoices;
  const backupPrefix='V5備份1:',siteUrl='https://chanting0904.github.io/tw-rsi-dashboard/';
  function hashText(text){let h=0x811c9dc5;for(let i=0;i<text.length;i++){h^=text.charCodeAt(i);h=Math.imul(h,0x01000193)>>>0;}return h.toString(16).padStart(8,'0');}
  // A short code carries one saved record to another device; the signal hash ties it to the exact week it was made for.
  const pairs=list=>list.map(x=>[x.code,x.shares]),unpair=list=>list.map(([code,shares])=>({code,shares}));
  const sameShares=(a,b)=>{const text=l=>JSON.stringify(l.filter(h=>h.shares).map(h=>h.code+' '+h.shares).sort());return text(a)===text(b);};
  // 下單當時的計畫：目標股數、當時的原有股數、待領配股。
  const packPlan=x=>({h:pairs(x.holdings),p:x.pendingHoldings??null,...(x.before?{b:pairs(x.before)}:{})});
  const isPairs=l=>Array.isArray(l)&&l.every(x=>Array.isArray(x)&&typeof x[0]==='string'&&Number.isSafeInteger(x[1])&&x[1]>=0)&&new Set(l.map(x=>x[0])).size===l.length;
  function unpackPlan(x){
    if(!isPairs(x?.h)||(x.b!==undefined&&!isPairs(x.b))||!(Array.isArray(x.p)||x.p===null))throw Error('備份碼格式不正確。');
    return {holdings:unpair(x.h),...(x.b?{before:unpair(x.b)}:{}),...(x.p?{pendingHoldings:x.p}:{})};
  }
  function backupCode(record){
    const json=JSON.stringify({d:record.rebalance_date,c:record.capital,...packPlan(record),...(record.planned_at?{t:record.planned_at}:{}),...(record.goal?{g:packPlan(record.goal)}:{}),k:hashText(record.signal_basis)})
      .replace(/[\u0080-￿]/g,c=>'\\u'+c.charCodeAt(0).toString(16).padStart(4,'0'));
    return backupPrefix+root.btoa(json).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
  }
  function readBackup(text,signals){
    const match=new RegExp(backupPrefix+'([A-Za-z0-9_-]+)').exec(text||'');
    if(!match)throw Error('找不到備份碼，請貼上含有「'+backupPrefix+'」的整段文字。');
    let body;
    try{const s=match[1].replace(/-/g,'+').replace(/_/g,'/');body=JSON.parse(root.atob(s+'==='.slice((s.length+3)%4)));}catch(_){throw Error('備份碼不完整，請重新複製整段。');}
    if(typeof body?.d!=='string'||!Number.isFinite(body.c)||!Array.isArray(body.h)||typeof body.k!=='string'
      ||(body.t!==undefined&&!/^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(body.t)))throw Error('備份碼格式不正確。');
    const plain=unpackPlan(body),signal=signals.find(s=>s?.rebalance_date===body.d&&hashText(snapshotBasis(s))===body.k);
    if(!signal)throw Error('這組備份碼是 '+body.d+' 的紀錄，和網頁目前的上週或本週資料對不上，無法使用。');
    const record={schema:1,rebalance_date:body.d,capital:body.c,...plain,price_policy:pricePolicy,signal_basis:snapshotBasis(signal)};
    if(body.t)record.planned_at=body.t;
    if(body.g!==undefined)record.goal=unpackPlan(body.g);
    return record;
  }
  root.initWeeklyCapital=function({data,money,isReady=()=>true,onChange=()=>{},getActual=()=>null,today=()=>new Date(Date.now()+8*3600e3).toISOString().slice(0,10),
    now=()=>new Date(Date.now()+8*3600e3).toISOString().slice(0,16)}){
    const $=id=>document.getElementById(id),key='v4_weekly_capital_snapshots_v1';
    let plan=null,record=null,remind=null,reminded='',saved={};
    const addback=data.capital_addback||[],resumed=()=>addback.some(x=>x.resume_date<=today());
    // 每次都重讀：另一個分頁可能剛存了紀錄或標記，不可用這一頁的舊內容蓋掉。
    // 瀏覽器裡的紀錄壞掉時只丟掉壞的部分，不可讓整頁停住。
    const isHoldings=l=>Array.isArray(l)&&l.every(h=>h&&typeof h==='object'&&Number.isFinite(Number(h.shares))),isPlan=x=>!!x&&isHoldings(x.holdings)&&(x.before===undefined||isHoldings(x.before))&&(x.pendingHoldings===undefined||Array.isArray(x.pendingHoldings));
    function usable(week){
      if(!week||typeof week!=='object')return null;
      if(!Array.isArray(week.byCapital))return week.holdings===undefined||isHoldings(week.holdings)?week:null;
      return {...week,byCapital:week.byCapital.filter(x=>x&&typeof x==='object'&&(x.holdings===undefined||isHoldings(x.holdings))).map(x=>{
        const y={...x};if(y.before!==undefined&&!isHoldings(y.before))delete y.before;if(y.goal!==undefined&&!isPlan(y.goal))delete y.goal;
        if(y.planned_at!==undefined&&typeof y.planned_at!=='string')delete y.planned_at;return y;})};
    }
    function reload(){try{const value=JSON.parse(localStorage.getItem(key)||'{}');saved=value&&!Array.isArray(value)&&typeof value==='object'?Object.fromEntries(Object.entries(value).map(([week,x])=>[week,usable(x)]).filter(([,x])=>x)):{};}catch(_){}}
    reload();
    // One week may be tried with several amounts; keep each so the amount actually used can be carried.
    const savedEntries=date=>{const e=saved[date];return !e?[]:Array.isArray(e.byCapital)?e.byCapital:[e];};
    const recorded=date=>savedEntries(date).filter(x=>x.price_policy===pricePolicy&&Array.isArray(x.holdings));
    // 先決定是哪一份，再看那份還能不能用；不能用時不可默默改接另一份。
    // 填過實際持股、或使用者確認照著下單的，股數就是事實，上週訊號事後修訂也照用；純推算的則重新推算。
    function carriedEntry(previous,amount){
      const basis=snapshotBasis(previous),codes=new Set((previous?.actions||[]).map(a=>String(a.stock_code)));
      const found=carriedChoices(recorded(previous?.rebalance_date),amount),x=found.entry,chosen=found.choices.length>1&&!!x;
      const usable=x&&(x.signal_basis===basis||((x.actual||x.ordered||chosen)&&x.holdings.every(h=>codes.has(String(h.code)))));
      return {...found,entry:usable?x:null,chosen,stale:!!x&&!usable};
    }
    function write(date,list){
      const before=saved;
      saved=Object.fromEntries(Object.entries({...saved,[date]:{byCapital:list}}).sort(([a],[b])=>a.localeCompare(b)).slice(-6));
      try{localStorage.setItem(key,JSON.stringify(saved));return true;}catch(_){saved=before;return false;}
    }
    // 回傳 'saved'、'kept'（保留原本較可靠的那份，沒有存這次的推算）或 false（瀏覽器無法儲存）。
    // fresh：使用者改照重算後的那份下單，計畫時間從現在算起。
    function store(entry,fresh=false){
      reload();
      const date=entry.rebalance_date,list=[...savedEntries(date)],at=list.findIndex(x=>x.capital===entry.capital),same=list[at];
      if(same&&!entry.ordered){
        // 已標記、匯入或用實際持股算出的那份，只有重新輸入實際持股或親自按標記才可更動。
        if((same.ordered||same.typed)&&!entry.typed&&Array.isArray(same.holdings)&&sharesOf(same)!==sharesOf(entry))return 'kept';
        if(same.typed&&!entry.typed)entry={...entry,typed:true,actual:true};
        if(same.ordered)entry={...entry,ordered:true};
      }
      // 同金額重算（例如週一更新未成交）仍是同一份計畫：保留第一次計算的日期。
      if(same&&entry.calculated_on)entry={...entry,calculated_on:same.calculated_on};
      if(!fresh&&same&&Array.isArray(same.holdings)&&sharesOf(same)===sharesOf(entry))entry={...entry,planned_at:same.planned_at};
      if(same)list[at]=entry;else list.push(entry);
      const next=entry.ordered?list.map(x=>x===entry?x:{...x,ordered:undefined}):list;
      while(next.length>10)next.splice(next.findIndex((x,i)=>i>0&&!x.ordered&&x!==entry),1);
      return write(date,next)?'saved':false;
    }
    // 使用者在多份之中指定了上週是哪一份：等同標記，之後重開不必再選。
    function confirmCarried(date,entry){
      const list=savedEntries(date);
      if(list.some(x=>x===entry)&&!entry.ordered)write(date,list.map(x=>({...x,ordered:x===entry?true:undefined})));
    }

    function resetSummary(){
      for(const id of ['preview-buy-count','preview-sell-count','preview-exposure','preview-cash'])$(id).textContent='—';
      $('preview-result-note').textContent='';
    }
    function renderOverview(value,rows){
      $('preview-buy-count').textContent=rows.filter(r=>r.side==='BUY').length+' 檔';
      $('preview-sell-count').textContent=rows.filter(r=>r.side==='SELL').length+' 檔';
      $('preview-exposure').textContent=(value.exposure*100).toFixed(2)+'%';
      $('preview-cash').textContent=money(value.cash);
      $('preview-result-note').textContent=[value.reservedAssets>0&&'另有待領權益 '+money(value.reservedAssets),!value.bandReached&&'配置未達 90%，差額保留現金'].filter(Boolean).join(' · ');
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
    // 名單內、可以買，但資金分完所以一股都沒買的股票；只列出來，不是下單項目。資料壞掉時略過，不可擋住下單清單。
    function unfundedRows(current,rows,holdings){
      const published=Array.isArray(current.unfunded_targets)?current.unfunded_targets:[];
      const list=new Map(published.filter(t=>t&&t.stock_code&&t.stock_name).map(t=>[String(t.stock_code),{code:String(t.stock_code),name:String(t.stock_name),rank:t.rank}]));
      for(const h of holdings||[])if(h.shares>0)list.delete(String(h.code));
      for(const r of rows)if(r.unfunded)list.set(r.code,r);else if(r.current||r.target)list.delete(r.code);
      return [...list.values()].sort(byRank);
    }
    function renderUnfunded(list){
      if(!list.length)return;
      const box=document.createElement('details'),heading=document.createElement('summary'),name=document.createElement('span'),count=document.createElement('span'),table=document.createElement('table'),head=table.createTHead().insertRow(),body=table.createTBody();
      box.className='order-group hold unfunded';box.open=true;name.className='group-name';name.textContent='模型資金分完，沒買到（不用下單）';count.className='group-count';count.textContent=list.length+' 檔';heading.append(name,count);
      const th=document.createElement('th');th.textContent='股票';head.appendChild(th);
      for(const r of list){const stock=body.insertRow().insertCell(),code=document.createElement('span'),label=document.createElement('strong');code.className='stock-code';code.textContent=r.code;label.className='stock-name';label.textContent=r.name;stock.append(rankBadge(r.rank),code,label);}
      box.append(heading,table);$('weekly-capital-table').appendChild(box);
    }
    function invalidate(){$('addback-note').textContent='';plan=null;record=null;remind=null;resetSummary();$('weekly-capital-copy-note').textContent='';$('weekly-capital-results').hidden=true;$('weekly-capital-error').textContent='請確認兩週總資金後，按「計算本週買賣」。';onChange();}
    function calculate(){
      plan=null;record=null;reload();resetSummary();$('weekly-capital-results').hidden=true;$('weekly-capital-copy-note').textContent='';
      try{
        if(!data.sig_validated||!isReady())throw Error('本週訊號尚未確認完成，暫不產生買賣清單；請先確認頁首狀態。');
        const previous=data.previous_capital_signal,current=data.capital_signal;
        const adjustmentReference=data.previous_model_signal||previous;
        const broker=Number($('cap').value),previousBlank=!$('cap-previous').value,previousInput=Number($('cap-previous').value);
        const savedWeek=savedEntries(previous?.rebalance_date),carried=carriedEntry(previous,previousInput);
        const unclear=!carried.entry&&!carried.stale&&carried.choices.length>1,actual=getActual(previousBlank&&!unclear&&!carried.entry?.actual);
        if(!actual?.holdings&&unclear){$('order-planner').open=true;throw Error(choiceText(previous,carried.choices)+'再按「計算本週買賣」。');}
        // 有實際持股時股數以它為準，紀錄只用來帶待領配股。
        const snapshot=carried.entry||(unclear?carried.choices[carried.choices.length-1]:null);
        if(previousBlank&&!actual?.holdings&&!snapshot){$('order-planner').open=true;throw Error('上週總資金留空時，需要知道你的持股：請在下方「輸入實際持股」填入每檔股數，再按一次「計算本週買賣」。只要輸入一次，下週就會自動接續。');}
        // 有本週確認過的實際持股時，原有股數以它為準，上週總資金可留空。
        const previousCapital=!actual?.holdings&&snapshot?snapshot.capital:previousInput||(actual?.holdings?broker:0);
        const known=new Set((current?.actions||[]).map(a=>String(a.stock_code)));
        const actualHoldings=actual?.holdings?actual.holdings.filter(h=>known.has(h.code)):null;
        const outside=actual?.holdings?actual.holdings.filter(h=>h.shares&&!known.has(h.code)).map(h=>h.code):[];
        // 目前持股不受本週總資金影響，先試算一次取得停牌股的股數，再加回總資金。
        let capital=broker,added=null,original=actualHoldings?originalPlan(current,broker,actual.at,actualHoldings):null,overfull=false;
        const ordered=original;      // 下單當時的那份；超量重算時 original 會清掉，但總資金仍沿用它
        // 下單當時的計畫另外留一份，不隨之後填的持股改變；持股打錯再更正，仍和同一份比。
        const goal=original&&(original.goal||{holdings:original.holdings,before:original.before||(original.typed&&actual.first)||undefined,pendingHoldings:original.pendingHoldings}),plannedAt=original?original.planned_at:now();
        if(original)capital=original.capital;      // 補單沿用下單時的總資金，不再加回一次
        else if(addback.length&&$('addback-on').checked){
          const held=root.weeklyCapitalPlan({previous,current,previousCapital,capital:broker,quotes:signalQuotes(current),snapshot,adjustmentReference,actualHoldings});
          added=root.capitalAddback({broker,items:addback,rows:held.rows,rebalanceDate:current.rebalance_date});capital=added.total;
        }
        const make=(quotes,remainder)=>root.weeklyCapitalPlan({previous,current,previousCapital,capital,quotes,snapshot,adjustmentReference,actualHoldings,remainder});
        let remainder=original&&{holdings:goal.holdings,before:goal.before,pending:goal.pendingHoldings,today:(actual.at||now()).slice(0,10),keep:addback.filter(x=>x.resume_date>current.rebalance_date).map(x=>x.code)};
        // 手上股票比原計畫多太多、補完會超出上限時，改照實際持股重算整份。
        if(remainder&&!make(signalQuotes(current),remainder).withinBudget){remainder=null;original=null;overfull=true;}
        if(!original)checkUnits(current,actualHoldings,snapshot);
        // 補單的上限只用下單當時的股價檢查；之後股價上漲不影響還沒成交的股數。
        if(!remainder&&!make(data.order_quotes||{}).withinBudget)throw Error('受限持股或費用使配置超出本週資金／95%上限，已停止產生可執行清單。');
        const anchor=make(signalQuotes(current),remainder);
        if(!anchor.withinBudget)throw Error('訊號基準配置超出資金／95%上限，暫不產生可承接的清單。');
        // Show the signal-basis plan: the list on screen is exactly what next week carries.
        plan=anchor;
        const rows=[...plan.rows].filter(r=>r.current||r.target).sort(byRank);
        renderGroupedRows(rows);renderUnfunded(unfundedRows(current,plan.rows,actual?.holdings||snapshot?.holdings));
        renderOverview(plan,rows);const note=remainderNote(current,capital,broker,!!added);
        if(plan.source==='actual')$('weekly-capital-basis').textContent='本週 '+plan.date+'；'+(remainder?'✅ 補單：依你 '+(actual.at?actual.at.slice(5).replace('T',' '):'之前')+' 填的持股，只列照 '+money(capital)+' 那份還沒成交的股數。'+matchedSince(plan,actual)+remainderWarnings(plan.rows,goal):'✅ 原有股數用你輸入的實際持股。'+(overfull?'⚠ 手上股票比原計畫多，已重新計算整份：打錯的話請改正再算；沒有打錯、要照這份下單，請按「我照這份下單」。':beforeFill(current,broker,actual.at)?ORDERED_BEFORE:estimated(current,broker,actual.at)?'⚠ 這次是重新計算，不是補單：之前那份的原有股數是推算的，也沒有按「我照這份下單」；請和當時的下單紀錄核對。':'')+(snapshot?.missing?.length?'⚠ 上週補單時沒有填 '+snapshot.missing.join('、')+'，請確認這次的股數有包含原有的部分。':''))+(outside.length?'⚠ '+outside.join('、')+' 不在本週策略資料，清單沒有列入，請看下方核對表。':'');
        remind=plan.source!=='actual'?null:remainder?()=>matchedSince(plan,actual):()=>(!overfull||record?.ordered)&&beforeFill(current,broker,actual.at)?ORDERED_BEFORE:'';
        reminded=remind?remind():'';
        if(plan.source!=='actual')$('weekly-capital-basis').textContent=(actual?.stale&&!(plan.source==='saved'&&snapshot?.actual)?'⚠ 下方留有之前輸入的持股，但本週還沒確認，所以沒有採用；請核對後按「用實際持股計算」。':'')+'上週基準 '+plan.previousDate+' → 本週 '+plan.date+'；'+(plan.source==='saved'?(carried.choices.length>1?'✅ 原有股數接續這台瀏覽器上週用 '+money(snapshot.capital)+' 算出的股數。':'✅ 原有股數接續上週。')+(snapshot?.missing?.length?'⚠ 上週補單時沒有填 '+snapshot.missing.join('、')+'；如果還在手上，請在下方填實際持股再算，否則會列成新買。':'')+'上週有未成交的，請在下方更新實際持股。':'⚠ 注意：這台瀏覽器找不到上週用 '+money(plan.previousCapital)+' 算出的清單'+(savedWeek.length?'（上週資料已更新）':'')+'，原有股數是推算的，可能差幾股。請匯入上週的備份碼，或在下方輸入實際持股。');
        // 減資由上面的勾選框加回；其他停牌（例如拆股）沒有官方換股資料可先算，只提醒。
        const halted=rows.filter(r=>r.current&&!addback.some(x=>x.code===r.code)&&!['TRADABLE','OUTSIDE_TARGET',undefined].includes((current.actions||[]).find(a=>String(a.stock_code)===r.code)?.trading_status));
        if(halted.length)$('weekly-capital-basis').textContent+='⚠ '+halted.map(r=>r.name).join('、')+' 目前不能交易：App 的總資產如果沒有包含，請自己加上再計算。';
        $('weekly-capital-error').textContent='';$('weekly-capital-results').hidden=false;
        if(addback.length)$('addback-note').textContent=ordered?'沿用下單時的總資金 '+money(capital)+'。':added?.rows.length?'本週總資金 ＝ 你填的 '+money(broker)+added.rows.map(r=>' ＋ '+r.name+' '+r.after+' 股 × '+r.reference+' 元（'+money(r.stock)+'）'+(r.refund?' ＋ 待退股款 '+money(r.refund):'')).join('')+' ＝ '+money(capital):added?'你的持股沒有這檔，沒有加任何金額。':'沒有加回，直接使用你填的 '+money(broker)+'。';
        record={...anchor.snapshot,...(goal?{goal}:{}),
          planned_at:plannedAt,...(remainder?{missing:missingRows(plan.rows,goal).map(r=>r.name)}:{}),...(ordered?(ordered.input_capital===undefined?{}:{input_capital:ordered.input_capital,addback:ordered.addback}):addback.length?{input_capital:broker,addback:!!added}:{}),...(plan.source==='actual'||(plan.source==='saved'&&snapshot?.actual)?{actual:true}:{}),...(plan.source==='actual'?{typed:true}:{}),previous_capital:previousInput||null,calculated_on:today(),price_policy:pricePolicy,signal_basis:snapshotBasis(current),source:remainder?original.source:plan.source};
        if(plan.source==='saved'&&carried.chosen&&carried.named)confirmCarried(previous.rebalance_date,carried.named);
        const older=savedEntries(record.rebalance_date).find(x=>x.capital===record.capital&&Array.isArray(x.holdings)),replaced=!remainder&&!overfull&&plan.source==='actual'&&older?.ordered&&sharesOf(older)!==sharesOf(record);
        const stored=store(record);record.ordered=stored==='saved'&&!!savedEntries(record.rebalance_date).find(x=>x.capital===record.capital)?.ordered;
        if(!stored)$('weekly-capital-error').textContent='本次計算有效，但瀏覽器無法儲存股數；請按「存到 Telegram」或「複製備份碼」保存，下週貼回。';
        $('weekly-capital-summary').textContent=stored==='kept'?'⚠ 這份是沒有實際持股的推算，和之前用 '+money(record.capital)+' 記住的那份股數不同。下週仍接續記住的那份；要照這份下單，請按「我照這份下單」。':replaced?'⚠ 這份已取代你之前標記的那份。如果只是持股打錯，請改正再算一次。':note||trialNote(current);if(overfull){record.ordered=false;record.replaces=true;}showOrdered();
        onChange();
      }catch(error){plan=null;remind=null;resetSummary();$('weekly-capital-error').textContent=error.message;onChange();}
    }
    const label=(x,all)=>{const typed=x.input_capital??x.capital;return all.filter(y=>(y.input_capital??y.capital)===typed).length>1?money(x.capital):money(typed);};
    const amounts=list=>list.map(x=>label(x,list)).join('、');
    const choiceText=(previous,choices)=>'這台瀏覽器在 '+previous.rebalance_date+' 那週用 '+amounts(choices)+' 各試算過一次，股數不同。請在「上週總資金」填入實際下單的那個金額（都不是的話，請在下方輸入實際持股），';
    const distinct=date=>carriedChoices(recorded(date),NaN);
    // 清單固定用基準日股價計算；調倉後改填當下的總資產，會多出不該有的買賣。
    function remainderNote(current,capital,broker,added){
      if(!current.rebalance_date||today()<current.rebalance_date)return '';
      const before=savedEntries(current.rebalance_date).filter(x=>Array.isArray(x.holdings)&&(!x.calculated_on||x.calculated_on<=nextFill(current.rebalance_date+'T00:00').slice(0,10))),ordered=savedEntries(current.rebalance_date).filter(x=>x.ordered);
      const planned=ordered.length?ordered:before,same=planned.some(x=>x.capital===capital||(x.input_capital===broker&&!!x.addback===added));
      if(!planned.length)return '⚠ 本週總資金要填 '+current.price_basis_date+' 收盤時的總資產。填成現在的總資產，會多出不需要的買賣。';
      if(!same)return '⚠ 本週清單之前是用 '+planned.map(x=>money(x.capital)).join('、')+' 算的，這次是 '+money(capital)+'。如果只是要補未成交的部分，請填回實際下單的那個金額；改填現在的總資產會多出不需要的買賣。真的要改照這份下單，請按「我照這份下單」。';
      return ordered.length||carriedChoices(planned,NaN).choices.length===1?'':'⚠ 這週用過 '+planned.map(x=>money(x.capital)).join('、')+' 試算，補單請用實際下單的那個金額，並按「我照這份下單」。';
    }
    // 盤後零股 14:30 撮合後才填的持股是成交結果：目標沿用當時下單的那份，不重算整份計畫。
    // 找不到、金額不同，或當時的原有股數是推算的，仍照填入的持股重算。
    const closed=new Set([...(data.holidays||[]),...(data.closures||[])]);
    // 某個時間之後的第一次盤後撮合；調倉日臨時休市時順延到下一個交易日。
    function nextFill(time){
      const day=new Date(time.slice(0,10)+'T00:00:00Z');if(time.slice(11)>='14:30')day.setUTCDate(day.getUTCDate()+1);
      while([0,6].includes(day.getUTCDay())||closed.has(day.toISOString().slice(0,10)))day.setUTCDate(day.getUTCDate()+1);
      return day.toISOString().slice(0,10)+'T14:30';
    }
    const settled=(current,at=now())=>!!current.rebalance_date&&typeof at==='string'&&at>=nextFill(current.rebalance_date+'T00:00');
    // 撮合時間已過，但持股是撮合前填的：清單還沒扣掉已成交的股數。
    function beforeFill(current,broker,at){
      if(!settled(current))return false;
      const mine=recorded(current.rebalance_date).find(x=>x.planned_at&&(x.input_capital===broker||x.capital===broker)),filled=mine?nextFill(mine.planned_at):'';
      return !settled(current,at)||(!!filled&&now()>=filled&&at<filled);
    }
    const ORDERED_BEFORE='⚠ 這是下單前填的持股；要補單，請先在下方填成交後的持股，再按「用實際持股計算」。';
    // 到現在為止最近一次的盤後撮合。
    function lastFill(){
      const day=new Date(now().slice(0,10)+'T00:00:00Z');if(now().slice(11)<'14:30')day.setUTCDate(day.getUTCDate()-1);
      while([0,6].includes(day.getUTCDay())||closed.has(day.toISOString().slice(0,10)))day.setUTCDate(day.getUTCDate()-1);
      return day.toISOString().slice(0,10)+'T14:30';
    }
    // 傳回空白＝之後還沒撮合過；否則是最近一次撮合的時間。date：下單前就填的，從調倉日那次撮合算起。
    const passedFill=(at,date)=>{let next=typeof at==='string'&&/^\d{4}-\d\d-\d\dT\d\d:\d\d/.test(at)&&!Number.isNaN(Date.parse(at))?nextFill(at):'';if(next&&date)next=[next,nextFill(date+'T00:00')].sort()[1];return next&&now()>=next?lastFill().slice(5).replace('T',' '):'';};
    // 填完持股後又撮合過一次，清單還有要下的單：可能已經成交，提醒先更新。
    // since：股數完全沒改、只是再按一次計算時，保留最早填這組股數的時間。
    function matchedSince({rows,date},{at,since}){
      if(!rows.some(r=>r.change))return '';
      const next=passedFill(at),same=next?'':passedFill(since,date);
      return next?'⚠ 填完之後，'+next+' 又撮合過一次；那天有掛補單的話，請先更新持股再算。':same?'⚠ 股數和 '+since.slice(5,16).replace('T',' ')+' 填的一樣，但 '+same+' 撮合過；有成交的話，請先更新持股再算。':'';
    }
    // 已過撮合，但同金額的那份是推算的、又沒標記，所以不能拿來補單。
    function estimated(current,broker,at){
      return settled(current,at)&&recorded(current.rebalance_date).some(x=>(x.input_capital===broker||x.capital===broker)&&!x.ordered&&!x.actual&&x.source==='reconstructed');
    }
    // 原計畫裡原本就有、之後也要留著，這次卻沒填的股票。
    function missingRows(rows,goal){
      const has=(list,code)=>list.some(h=>h.code===code&&h.shares);
      return rows.filter(r=>!r.current&&has(goal.holdings,r.code)&&has(goal.before||goal.holdings,r.code));
    }
    function remainderWarnings(rows,goal){
      const planned=Object.fromEntries(goal.holdings.map(h=>[h.code,h.shares])),notes=[];
      const missing=missingRows(rows,goal).map(r=>r.name);
      if(missing.length)notes.push('⚠ 你這次沒有填 '+missing.join('、')+'，但原計畫有；如果還在手上，請補填再算一次。');
      const unsure=goal.before?[]:rows.filter(r=>r.current&&r.target===r.current&&r.current!==(planned[r.code]||0)).map(r=>r.name+' 手上 '+r.current+'、原計畫 '+(planned[r.code]||0)+' 股');
      if(!goal.before)notes.push('⚠ 這份是舊紀錄，分不出部分成交（包含新買只成交一部分）；'+(unsure.length?'請自行核對：'+unsure.join('；')+'。':'請自行核對股數。'));
      const near=(r,list)=>(list.find(h=>h.code===r.code)?.shares||0),waiting=new Set((goal.pendingHoldings||[]).map(x=>String(x.code)));
      const odd=goal.before?rows.filter(r=>{const a=near(r,goal.before),b=planned[r.code]||0,slack=Math.max(a,b)*.01;return r.current&&(a||b)&&!waiting.has(r.code)&&(r.current<Math.min(a,b)-slack||r.current>Math.max(a,b)+slack);}):[];
      if(odd.length)notes.push('⚠ '+odd.map(r=>{const a=near(r,goal.before),b=planned[r.code]||0;return r.name+' 填 '+r.current+' 股，原計畫是 '+(a===b?a:a+' → '+b)+' 股';}).join('；')+'。請確認有沒有打錯；那份計畫如果沒有下單，請按「清除股數紀錄」後重填持股再算。');
      const rights=rows.filter(r=>r.change>0&&(goal.pendingHoldings||[]).some(x=>String(x.code)===r.code&&x.tradable_date&&x.tradable_date<=today())).map(r=>r.name);
      if(rights.length)notes.push('⚠ '+rights.join('、')+' 有配股入帳，要補買的股數請自行核對，下週請重新填一次實際持股。');
      return notes.join('');
    }
    function originalPlan(current,broker,at,typed){
      // V6.0.50、51 沒有記填寫時間：填的持股和下單前不同，就是成交後填的。
      const undated=at===null&&settled(current);
      if(!undated&&!settled(current,at))return null;
      const added=addback.length>0&&$('addback-on').checked;
      const known=new Set((current.actions||[]).map(a=>String(a.stock_code))),list=recorded(current.rebalance_date),ordered=list.filter(x=>x.ordered);
      const matches=x=>x.input_capital===broker||x.capital===broker,lastDay=nextFill(current.rebalance_date+'T00:00').slice(0,10);
      // 標記改到別的金額時，同金額、已補過單的那份仍可用。
      const continued=ordered.some(matches)?[]:list.filter(x=>x.goal&&matches(x));
      let planned=(continued.length?continued:ordered.length?ordered:list.filter(x=>(x.planned_at||(x.calculated_on&&x.calculated_on<=lastDay))&&(x.actual||x.source==='saved')))
        .filter(x=>x.holdings.every(h=>known.has(String(h.code)))&&matches(x));
      planned=planned.filter(x=>undated?x.before&&!x.planned_at&&!sameShares(x.before,typed):!x.planned_at||at>=nextFill(x.planned_at));
      const exact=planned.length>1?planned.filter(x=>x.input_capital===broker&&!!x.addback===added):planned;
      return exact.length===1?exact[0]:null;
    }
    // 停牌換股前後，同一檔有兩種股數；填成另一種會算出錯的買賣，先停下來問。
    function checkUnits(current,holdings,snapshot){
      for(const item of holdings?addback:[]){
        const old=snapshot?.holdings.find(h=>String(h.code)===item.code)?.shares,typed=holdings.find(h=>h.code===item.code)?.shares;
        if(!old||!typed)continue;
        const converted=Math.floor(old*item.ratio+1e-8),after=item.resume_date<=current.rebalance_date;
        if(converted!==old&&typed===(after?old:converted))throw Error(item.name+' '+item.resume_date+' 恢復買賣，這份清單用換股'+(after?'後':'前')+'的股數計算；請把 '+typed+' 股改成 '+(after?converted:old)+' 股再算一次。');
      }
    }
    function trialNote(current){
      const {choices,entry}=distinct(current.rebalance_date);
      if(entry?.ordered&&record&&!record.ordered&&!record.replaces&&sharesOf(entry)!==sharesOf(record))return '⚠ 你標記的是 '+money(entry.input_capital??entry.capital)+' 那份；要改照這份下單，請按「我照這份下單」。';
      return choices.length>1&&!entry?'這週已用 '+amounts(choices)+' 各試算過。決定照哪一份下單後，請在那份清單按「我照這份下單」，下週才會自動接續正確的股數。':'';
    }
    function showOrdered(){
      const button=$('weekly-capital-ordered'),on=!!record?.ordered;
      button.textContent=on?'✔ 已標記照這份下單':'我照這份下單';button.disabled=on;
    }
    // 帶入這台瀏覽器記住的金額：本週算過→兩格都帶；新的一週→上週帶上次的本週金額、本週留白。
    function prefill(){
      const week=data.capital_signal?.rebalance_date,previous=data.previous_capital_signal,mine=carriedChoices(savedEntries(week).filter(x=>Array.isArray(x.holdings)),NaN);
      const old=savedEntries(previous?.rebalance_date).filter(x=>Array.isArray(x.holdings)),carried=carriedChoices(old,NaN);
      const single=list=>{const values=[...new Set(list.filter(Number.isFinite))];return values.length===1?values[0]:null;};
      // 兩格要來自同一份紀錄；上週以標記的那份為準。試算過多個金額又分不出來時不代填，請使用者指定。
      const now=mine.entry,before=carried.entry?carried.entry.capital:now?.previous_capital||single(old.length?old.map(x=>x.capital):savedEntries(week).map(x=>x.previous_capital));
      const previousValue=before,currentValue=now?(now.input_capital??now.capital):null,unclear=!carried.entry&&carried.choices.length>1&&!Number.isFinite(before)&&!now?.typed;
      let filled=false;
      if(Number.isFinite(previousValue)&&!$('cap-previous').value){$('cap-previous').value=String(previousValue);filled=true;}
      if(Number.isFinite(currentValue)&&!$('cap').value){$('cap').value=String(currentValue);filled=true;if(typeof Event==='function')$('cap').dispatchEvent?.(new Event('input'));}
      // 舊版紀錄存的是已加回後的總額，不可再加一次；已有本週紀錄時照當時的選擇。
      if(addback.length)$('addback-on').checked=now?now.addback===true:!resumed();
      if(filled)$('weekly-capital-error').textContent='已帶入這台瀏覽器記住的金額，請確認後按「計算本週買賣」。';
      if(unclear)$('weekly-capital-error').textContent=choiceText(previous,carried.choices)+'並填好本週總資金，再按「計算本週買賣」。';
      else if(mine.choices.length>1&&!mine.entry)$('weekly-capital-error').textContent='這週用 '+amounts(mine.choices)+' 各試算過一次。請在「本週總資金」填入要下單（或已下單）的那個金額，再按「計算本週買賣」。';
      return filled;
    }
    $('cap-previous').addEventListener('input',invalidate);$('cap').addEventListener('input',()=>{if(addback.length&&resumed())$('addback-on').checked=false;invalidate();});
    $('addback-on').addEventListener('change',invalidate);
    $('cap-apply').addEventListener('click',calculate);
    $('cap-reset').addEventListener('click',()=>{$('cap-previous').value='';invalidate();});
    $('weekly-capital-clear').addEventListener('click',()=>{saved={};try{localStorage.removeItem(key);}catch(_){}invalidate();$('weekly-capital-error').textContent='已清除股數紀錄；下次請重新輸入實際持股。';});
    $('weekly-capital-copy').addEventListener('click',async()=>{
      if(!plan)return;
      const lines=plan.rows.filter(r=>r.change).sort((a,b)=>(a.side==='SELL'?0:1)-(b.side==='SELL'?0:1)||a.code.localeCompare(b.code)).map(r=>r.code+' '+r.name+' '+(r.side==='BUY'?'買進':r.target>0?'減碼':'賣出')+' '+Math.abs(r.change)+' 股');
      try{await navigator.clipboard.writeText('理論調倉 '+plan.date+'｜上週 '+plan.previousCapital+' 元｜本週 '+plan.capital+' 元\n'+(lines.join('\n')||'本週不用買賣'));$('weekly-capital-copy-note').textContent='已複製';}catch(_){$('weekly-capital-copy-note').textContent='無法複製，請參考下表。';}
    });
    $('weekly-capital-ordered').addEventListener('click',()=>{
      if(!record||!plan)return;
      const {goal,replaces,...plain}=record,next=replaces?{...plain,planned_at:now(),ordered:true}:{...record,ordered:true};
      if(store(next,!!replaces)!=='saved'){$('weekly-capital-copy-note').textContent='瀏覽器無法儲存標記，請改用「存到 Telegram」保存。';return;}
      record=next;showOrdered();$('weekly-capital-summary').textContent='';
      $('weekly-capital-copy-note').textContent='已記住這份是實際下單的，下週會自動接續；之後再試算其他金額也不受影響。';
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
        entry.ordered=true;
        if(store(entry)!=='saved')throw Error('瀏覽器無法儲存，請改用一般（非無痕）視窗。');
        $('weekly-capital-import-note').textContent='已匯入 '+entry.rebalance_date+' 用 '+money(entry.capital)+' 算出的紀錄，請按「計算本週買賣」。';
        // 匯入的就是使用者指定的那份，金額跟著它走。
        const box=entry.rebalance_date===data.capital_signal?.rebalance_date?'cap':'cap-previous';
        $(box).value=String(entry.capital);if(typeof Event==='function')$(box).dispatchEvent?.(new Event('input'));invalidate();prefill();
        if(box==='cap'&&addback.length)$('addback-on').checked=false;
      }catch(error){$('weekly-capital-import-note').textContent=error.message;}
    });
    $('addback').hidden=!addback.length;
    if(addback.length)$('addback-label').textContent='自動加回停牌中的 '+addback.map(x=>x.name).join('、')+'（上面直接填 App 顯示的總資產）';
    if(addback.length)$('addback-help').textContent=addback.map(x=>x.name+' '+x.resume_date+' 恢復買賣').join('、')+'。填持股時：'+addback.map(x=>x.name+'填換股'+(x.resume_date<=data.capital_signal?.rebalance_date?'後':'前')+'股數').join('、')+'。App 的總資產已經包含這檔時請取消勾選，以免重複計算；恢復買賣當天起重新填總資產，會自動取消勾選。';
    prefill();
    return {validateFreshness:()=>{if(plan&&!isReady()){invalidate();$('weekly-capital-error').textContent='本週訊號狀態已改變，舊清單已隱藏；請等待確認後重新計算。';}
      // 頁面一直開著、跨過 14:30 撮合時，補上重開頁面才會看到的提醒；清單股數不動。
      let late='';try{late=plan&&remind?remind():'';}catch(_){}   // 紀錄損壞時不提醒，但不可中斷頁面的定時更新
      if(late&&late!==reminded){const basis=$('weekly-capital-basis');basis.textContent=(reminded?basis.textContent.replace(reminded,''):basis.textContent)+late;reminded=late;}},recalculate:()=>{if($('cap').value)calculate();},getCapital:()=>plan?plan.capital:null,getTargets:()=>plan?plan.rows.map(r=>({code:r.code,name:r.name,quantity:r.target})):null};
  };
})(typeof globalThis!=='undefined'?globalThis:this);
