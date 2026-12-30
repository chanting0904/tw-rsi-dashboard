const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
function fixture({ready=true,blockedStorage=false,data=null,stored:initial=null,actual=null,today='2026-10-16'}={}){
 const elements={},created=[],make=()=>{const node={value:'',textContent:'',hidden:false,className:'',children:[],listeners:{},addEventListener(k,v){this.listeners[k]=v;},replaceChildren(){this.children=[];},createTHead(){const child=make();this.children.push(child);return child;},createTBody(){const child=make();this.children.push(child);return child;},insertRow(){const child=make();this.children.push(child);return child;},insertCell(){const child=make();this.children.push(child);return child;},appendChild(child){this.children.push(child);},append(...children){this.children.push(...children);}};created.push(node);return node;};
 const $=id=>elements[id]??=(make()),calls=[],copied=[],opened=[];let stored=initial;
 const result={withinBudget:true,bandReached:true,rows:[{code:'1101',name:'fixture',current:10,target:10,change:0,side:'HOLD',reason:'續抱不動'}],invested:94000,cash:6000,fees:0,exposure:.94,previousDate:'2026-10-08',date:'2026-10-16',source:'reconstructed',snapshot:{schema:1,rebalance_date:'2026-10-16',capital:100000,holdings:[{code:'1101',shares:10}]}};
 const scope={document:{getElementById:$,createElement:make},localStorage:{getItem(){if(blockedStorage)throw Error('blocked');return stored;},setItem(k,v){if(blockedStorage)throw Error('blocked');stored=v;},removeItem(){stored=null;}},weeklyCapitalPlan(args){calls.push(args);if(!args.capital||!args.previousCapital)throw Error('兩個金額都必填');return result;},navigator:{clipboard:{writeText:async t=>{copied.push(t);}}},btoa,atob,open:url=>opened.push(url)};
 scope.capitalAddback=require('../weekly_capital.js').capitalAddback;vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../weekly_capital_ui.js'),'utf8'),scope);
 const api=scope.initWeeklyCapital({data:data||{sig_validated:true,previous_capital_signal:{rebalance_date:'2026-10-08'},capital_signal:{}},money:String,isReady:()=>ready,getActual:()=>actual,today:()=>today,now:()=>today+'T12:00'});
 return {$,api,calls,result,created,copied,opened,setReady:v=>ready=v,stored:()=>stored,click:()=>$.call(null,'cap-apply').listeners.click()};
}
test('partial sells have a distinct visual marker while exits do not',()=>{const f=fixture();f.result.rows=[
 {code:'6214',name:'精誠',current:26,target:12,change:-14,side:'SELL',reason:'減碼'},
 {code:'6672',name:'騰輝電子',current:7,target:0,change:-7,side:'SELL',reason:'退出'}];
 f.$('cap-previous').value=f.$('cap').value='100000';f.click();
 const marked=f.created.filter(n=>n.className==='is-reduction');assert.equal(marked.length,1);
 assert.equal(marked[0].children[0].children[1].textContent,'6214');
});
test('both manual fields are required without falling back to a hidden default',()=>{const f=fixture();f.$('cap-previous').value='100000';f.click();assert.equal(f.api.getTargets(),null);assert.match(f.$('weekly-capital-error').textContent,/必填/);assert.equal(f.stored(),null);});
test('valid manual fields produce targets and save only the theoretical snapshot',()=>{const f=fixture();f.$('cap-previous').value='100000';f.$('cap').value='150000';f.click();assert.equal(f.calls[0].previousCapital,100000);assert.equal(f.calls[0].capital,150000);assert.equal(f.api.getTargets()[0].quantity,10);assert.ok(f.stored());});
test('editing either amount invalidates the old order list immediately',()=>{const f=fixture();f.$('cap-previous').value=f.$('cap').value='100000';f.click();f.$('cap-previous').listeners.input();assert.equal(f.api.getTargets(),null);assert.equal(f.$('weekly-capital-results').hidden,true);});
test('failed or stale weekly signal blocks calculations and invalidates an existing list',()=>{const f=fixture({ready:false});f.$('cap-previous').value=f.$('cap').value='100000';f.click();assert.equal(f.calls.length,0);f.setReady(true);f.click();assert.ok(f.api.getTargets());f.setReady(false);f.api.validateFreshness();assert.equal(f.api.getTargets(),null);assert.equal(f.$('weekly-capital-results').hidden,true);});
test('blocked browser storage leaves this calculation usable and explains reconstruction',()=>{const f=fixture({blockedStorage:true});f.$('cap-previous').value=f.$('cap').value='100000';f.click();assert.ok(f.api.getTargets());assert.match(f.$('weekly-capital-error').textContent,/無法儲存/);});
test('over-budget blocked portfolio produces no executable targets or saved state',()=>{const f=fixture();f.result.withinBudget=false;f.$('cap-previous').value=f.$('cap').value='100000';f.click();assert.equal(f.api.getTargets(),null);assert.equal(f.stored(),null);});

const {weeklyCapitalReady}=require('../weekly_status.js');
const confirmed={calendar_years:['2026'],holidays:['2026-10-09','2026-10-26'],rebal_date:'2026-10-16',sig_date:'2026-10-15',price_basis_date:'2026-10-16',signal_mode:'CLOSE_SIMULATION',sig_validated:true,canonical_hash:'fixture'};
const readyStatus={state:'ready',rebalance_date:'2026-10-16',canonical_hash:'fixture'};
test('confirmed last-week close remains usable for Monday remainder orders',()=>assert.equal(weeklyCapitalReady(confirmed,'2026-10-19',readyStatus),true));
test('old plan is blocked on the next rebalance day',()=>assert.equal(weeklyCapitalReady(confirmed,'2026-10-23',readyStatus),false));
test('current retry state blocks previous plan reuse',()=>assert.equal(weeklyCapitalReady(confirmed,'2026-10-22',{state:'retrying',rebalance_date:'2026-10-23'}),false));
test('a plan older than one weekly cycle cannot be reused',()=>assert.equal(weeklyCapitalReady(confirmed,'2026-10-27',readyStatus),false));
test('unvalidated close is never usable for a remainder order',()=>assert.equal(weeklyCapitalReady({...confirmed,sig_validated:false},'2026-10-19',readyStatus),false));

test('positive pending rights are shown separately so the capital total reconciles',()=>{const f=fixture();f.result.bandReached=true;f.result.reservedAssets=118;f.$('cap-previous').value=f.$('cap').value='100000';f.click();assert.equal(f.$('preview-result-note').textContent,'另有待領權益 118');});
test('the summary note only speaks up when the 90% allocation band is missed',()=>{for(const reached of [true,false]){const f=fixture();f.result.bandReached=reached;f.$('cap-previous').value=f.$('cap').value='100000';f.click();assert.equal(f.$('preview-result-note').textContent,reached?'':'配置未達 90%，差額保留現金');}});

test('every amount tried for a week is kept so next week finds the one actually used',()=>{
 const week={rebalance_date:'2026-10-16',actions:[]},f=fixture({data:{sig_validated:true,previous_capital_signal:{rebalance_date:'2026-10-08'},capital_signal:week}});
 for(const capital of [100037,90000]){f.result.snapshot={schema:1,rebalance_date:'2026-10-16',capital,holdings:[{code:'1101',shares:capital===100037?23:20}]};f.$('cap-previous').value='100000';f.$('cap').value=String(capital);f.click();}
 const next=fixture({stored:f.stored(),data:{sig_validated:true,previous_capital_signal:week,capital_signal:{rebalance_date:'2026-10-23'}}});
 next.$('cap-previous').value='100037';next.$('cap').value='100810';next.click();
 assert.equal(next.calls[0].snapshot.holdings[0].shares,23);
});
test('a missing record is called out instead of silently estimated',()=>{const f=fixture();f.$('cap-previous').value=f.$('cap').value='100000';f.click();assert.equal(f.calls[0].snapshot,null);assert.match(f.$('weekly-capital-basis').textContent,/⚠ 注意/);});

test('a backup code carries the exact record to a browser that has none',async()=>{
 const week={rebalance_date:'2026-10-16',actions:[]},f=fixture({data:{sig_validated:true,previous_capital_signal:{rebalance_date:'2026-10-08'},capital_signal:week}});
 f.result.snapshot={schema:1,rebalance_date:'2026-10-16',capital:100037,pendingHoldings:[],holdings:[{code:'2466',shares:23}]};
 f.$('cap-previous').value='100000';f.$('cap').value='100037';f.click();
 await f.$('weekly-capital-backup').listeners.click();
 f.$('weekly-capital-tg').listeners.click();
 assert.match(decodeURIComponent(f.opened[0]),/2466 .*23 股/);
 assert.ok(decodeURIComponent(f.opened[0]).includes(f.copied[0]));
 const next=fixture({data:{sig_validated:true,previous_capital_signal:week,capital_signal:{rebalance_date:'2026-10-23'}}});
 next.$('weekly-capital-import-text').value='隨便的前文\n'+f.copied[0];next.$('weekly-capital-import').listeners.click();
 assert.match(next.$('weekly-capital-import-note').textContent,/已匯入 2026-10-16/);
 next.$('cap-previous').value='100037';next.$('cap').value='100810';next.click();
 assert.equal(next.calls[0].snapshot.holdings[0].shares,23);
 assert.equal(JSON.stringify(next.calls[0].snapshot.pendingHoldings),"[]");
});
test('a backup code from a different week or changed data is refused',async()=>{
 const week={rebalance_date:'2026-10-16',actions:[]},f=fixture({data:{sig_validated:true,previous_capital_signal:{rebalance_date:'2026-10-08'},capital_signal:week}});
 f.result.snapshot={schema:1,rebalance_date:'2026-10-16',capital:100037,holdings:[{code:'2466',shares:23}]};
 f.$('cap-previous').value='100000';f.$('cap').value='100037';f.click();await f.$('weekly-capital-backup').listeners.click();
 const changed=fixture({data:{sig_validated:true,previous_capital_signal:{...week,receivables:5},capital_signal:{rebalance_date:'2026-10-23'}}});
 changed.$('weekly-capital-import-text').value=f.copied[0];changed.$('weekly-capital-import').listeners.click();
 assert.match(changed.$('weekly-capital-import-note').textContent,/對不上/);assert.equal(changed.stored(),null);
 changed.$('weekly-capital-import-text').value='沒有備份碼';changed.$('weekly-capital-import').listeners.click();
 assert.match(changed.$('weekly-capital-import-note').textContent,/找不到備份碼/);
});
const weekData=()=>({sig_validated:true,previous_capital_signal:{rebalance_date:'2026-10-08'},capital_signal:{rebalance_date:'2026-10-16'}});
test('same week reopens with both remembered amounts',()=>{
 const f=fixture({data:weekData(),stored:JSON.stringify({'2026-10-16':{byCapital:[{rebalance_date:'2026-10-16',capital:118660,previous_capital:110115,holdings:[]}]}})});
 assert.equal(f.$('cap-previous').value,'110115');assert.equal(f.$('cap').value,'118660');assert.match(f.$('weekly-capital-error').textContent,/已帶入/);
});
test('new week carries last week amount and leaves this week blank',()=>{
 const f=fixture({data:weekData(),stored:JSON.stringify({'2026-10-08':{byCapital:[{rebalance_date:'2026-10-08',capital:118660,holdings:[]}]}})});
 assert.equal(f.$('cap-previous').value,'118660');assert.equal(f.$('cap').value,'');
 // 試算過多個金額、分不出哪個是真單時不代填。
 const two=fixture({data:weekData(),stored:JSON.stringify({'2026-10-08':{byCapital:[{rebalance_date:'2026-10-08',capital:100000,holdings:[{code:'1101',shares:10}]},{rebalance_date:'2026-10-08',capital:118660,holdings:[{code:'1101',shares:12}]}]}})});
 assert.equal(two.$('cap-previous').value,'');assert.match(two.$('weekly-capital-error').textContent,/實際下單的那個金額/);
});
test('nothing remembered leaves both fields blank, and a calculation remembers last week amount',()=>{
 const f=fixture();assert.equal(f.$('cap-previous').value,'');assert.equal(f.$('cap').value,'');
 f.$('cap-previous').value='110115';f.$('cap').value='118660';f.click();
 assert.equal(JSON.parse(f.stored())['2026-10-16'].byCapital[0].previous_capital,110115);
});
test('rows show weekly rank badges and are ordered by rank',()=>{const f=fixture();f.result.rows=[
 {code:'5465',name:'富驊',current:10,target:10,change:0,side:'HOLD',rank:17,reason:'續抱不動'},
 {code:'1416',name:'廣豐',current:10,target:10,change:0,side:'HOLD',rank:1,reason:'續抱不動'},
 {code:'6756',name:'退出',current:5,target:0,change:-5,side:'SELL',rank:null,reason:'退出'}];
 f.$('cap-previous').value=f.$('cap').value='100000';f.click();
 const badges=f.created.filter(n=>/^stock-rank/.test(n.className)).map(n=>[n.textContent,n.className]);
 assert.deepEqual(badges,[['未入榜','stock-rank rank-none'],['第 1 名','stock-rank rank-top'],['第 17 名','stock-rank rank-keep']]);
});

const reduction=[{code:'6108',name:'競國',ratio:.7,refund:3,reference:40,resume_date:'2026-12-18'}];
test('a suspended capital-reduction holding is added back from the known shares',()=>{
 const {capitalAddback}=require('../weekly_capital.js'),go=(current,rebalanceDate)=>capitalAddback({broker:50000,items:reduction,rows:[{code:'6108',current}],rebalanceDate});
 const after=go(700,'2026-12-18');assert.equal(after.rows[0].old,1000);assert.equal(after.total,50000+28000+3000);
 assert.equal(go(1000,'2026-12-11').total,81000); // 仍停牌的前一週：持股是減資前股數
 assert.equal(go(702,'2026-12-18').rows[0].old,1003); // floor(1003×0.7)=702
 assert.equal(go(0,'2026-12-18').total,50000);
});
test('the broker total is topped up once, remembered as typed, and never twice',()=>{
 const mk=(day,extra={})=>{const f=fixture({today:day,data:{sig_validated:true,previous_capital_signal:{rebalance_date:'2026-12-11'},capital_signal:{rebalance_date:'2026-12-18',actions:[]},capital_addback:reduction},...extra});
  f.result.rows=[{code:'6108',name:'競國',current:700,target:0,change:-700,side:'SELL',reason:'退出'}];f.result.snapshot={schema:1,rebalance_date:'2026-12-18',capital:81000,holdings:[]};return f;};
 const f=mk('2026-12-17');assert.equal(f.$('addback').hidden,false);assert.equal(f.$('addback-on').checked,true);
 f.$('cap-previous').value='80000';f.$('cap').value='50000';f.click();
 assert.equal(f.calls.at(-1).capital,81000);assert.match(f.$('addback-note').textContent,/700 股/);
 const again=mk('2026-12-18',{stored:f.stored()});assert.equal(again.$('cap').value,'50000');assert.equal(again.$('addback-on').checked,true);
 again.$('cap').value='81500';again.$('cap').listeners.input();assert.equal(again.$('addback-on').checked,false);again.click();assert.equal(again.calls.at(-1).capital,81500);
 const blank=mk('2026-12-17',{actual:{holdings:[]}});blank.$('cap').value='50000';blank.click();
 assert.equal(mk('2026-12-17',{stored:blank.stored()}).$('cap-previous').value,''); // 上週留空，不可被本週金額蓋掉
 const legacy=JSON.parse(f.stored());for(const x of legacy['2026-12-18'].byCapital){delete x.input_capital;delete x.addback;}
 const old=mk('2026-12-17',{stored:JSON.stringify(legacy)});assert.equal(old.$('cap').value,'81000');assert.equal(old.$('addback-on').checked,false);
 assert.equal(fixture().$('addback').hidden,true);
});
test('confirmed broker holdings replace the estimated shares exactly',()=>{
 const {weeklyCapitalPlan}=require('../weekly_capital.js');
 const act=(code,extra)=>({stock_code:code,stock_name:code,channel:'A',price:10,target_weight:.1,post_weight:.1,post_shares:1000,current_shares:1000,action:'HOLD',...extra});
 const previous={rebalance_date:'2026-10-08',capital_basis:100000,actions:[act('1101'),act('1102')]};
 const current={rebalance_date:'2026-10-16',capital_basis:100000,portfolio_value:100000,actions:[act('1101',{action:'SELL',target_weight:0,post_shares:0}),act('1102',{current_shares:700})]};
 const args={previous,current,previousCapital:90000,capital:100000,quotes:{1101:{price:10,tradable:true},1102:{price:10,tradable:true}}};
 const estimated=weeklyCapitalPlan(args),actual=weeklyCapitalPlan({...args,actualHoldings:[{code:'1101',shares:837},{code:'1102',shares:655}]});
 assert.equal(estimated.rows.find(r=>r.code==='1101').current,900);
 assert.equal(actual.source,'actual');
 assert.equal(actual.rows.find(r=>r.code==='1101').change,-837);
 assert.equal(actual.rows.find(r=>r.code==='1102').current,655); // 已是換股後庫存，不再乘 0.7
 assert.throws(()=>weeklyCapitalPlan({...args,actualHoldings:[{code:'1101',shares:-1}]}),/實際持股/);
});
test('actual holdings are used only when confirmed for this week, and previous capital becomes optional',()=>{
 const load=(stored,text='')=>{
  const elements={},make=()=>({value:'',textContent:'',hidden:false,listeners:{},addEventListener(k,v){this.listeners[k]=v;}}),$=id=>elements[id]??=make();$('order-holdings').value=text;
  const scope={document:{getElementById:$},localStorage:{getItem:k=>stored[k]??null,setItem:(k,v)=>{stored[k]=v;},removeItem:k=>{delete stored[k];}},OrderPlanner:require('../order_planner.js')};let recalculated=0;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../order_planner_ui.js'),'utf8'),scope);
  return week=>({$,count:()=>recalculated,api:scope.initOrderPlanner({data:{rebal_date:week,order_quotes:{}},money:String,getCapital:()=>1,getTargets:()=>{throw Error('尚未計算');},onHoldings:()=>recalculated++})});
 };
 const stored={},first=load(stored,'1101 837')('2026-10-16');
 assert.equal(first.api.getActual().stale,true);
 first.$('order-calc').listeners.click();assert.equal(first.count(),1);
 assert.equal(JSON.stringify(first.api.getActual().holdings),'[{"code":"1101","shares":837}]');
 assert.equal(load(stored)('2026-10-16').api.getActual().holdings[0].shares,837);
 const later=load(stored)('2026-10-23');assert.equal(later.$('order-holdings').value,'');assert.equal(later.api.getActual(true),null);
 first.$('order-clear').listeners.click();assert.equal(first.api.getActual(),null);assert.equal(Object.keys(stored).length,0);
 const f=fixture({data:{sig_validated:true,previous_capital_signal:{rebalance_date:'2026-10-08'},capital_signal:{actions:[{stock_code:'1101'}]}},actual:{holdings:[{code:'1101',shares:837},{code:'9999',shares:5}]}});
 f.result.source='actual';f.$('cap').value='100000';f.click();
 assert.equal(JSON.stringify(f.calls[0].actualHoldings),'[{"code":"1101","shares":837}]');
 assert.match(f.$('weekly-capital-basis').textContent,/實際持股.*9999/);
});

test('blank previous capital explains that holdings are needed and opens the input',()=>{
 const f=fixture();f.$('cap').value='100000';f.click();
 assert.equal(f.calls.length,0);assert.equal(f.$('order-planner').open,true);assert.match(f.$('weekly-capital-error').textContent,/輸入實際持股/);
});
test('holdings entered once carry exactly into next week from the two totals alone',()=>{
 const {weeklyCapitalPlan}=require('../weekly_capital.js');
 const act=(code,extra)=>({stock_code:code,stock_name:code,channel:'A',price:10,target_weight:.31,post_weight:.31,post_shares:3100,current_shares:3100,action:'HOLD',...extra});
 const list=()=>['1101','1102','1103'].map(c=>act(c)),week=(d)=>({rebalance_date:d,capital_basis:100000,portfolio_value:100000,actions:list()});
 const quotes=Object.fromEntries(['1101','1102','1103'].map(c=>[c,{price:10,tradable:true}]));
 const a=week('2026-10-08'),b=week('2026-10-16'),c=week('2026-10-23');
 const now=weeklyCapitalPlan({previous:a,current:b,previousCapital:100037,capital:100037,quotes,actualHoldings:[{code:'1101',shares:3007},{code:'1102',shares:3191},{code:'1103',shares:3055}]});
 const next=weeklyCapitalPlan({previous:b,current:c,previousCapital:100037,capital:101000,quotes,snapshot:now.snapshot});
 assert.equal(next.source,'saved');
 for(const r of next.rows)assert.equal(r.current,now.rows.find(x=>x.code===r.code).target);
 assert.deepEqual(next.rows.map(r=>r.current),[3007,3191,3055]);
});
test('the main button adopts freshly typed holdings, and saved ones when previous capital is blank',()=>{
 const elements={},make=()=>({value:'',textContent:'',hidden:false,listeners:{},addEventListener(k,v){this.listeners[k]=v;}}),$=id=>elements[id]??=make(),stored={v6_order_holdings:'1101 837'};
 const scope={document:{getElementById:$},localStorage:{getItem:k=>stored[k]??null,setItem:(k,v)=>{stored[k]=v;},removeItem:k=>{delete stored[k];}},OrderPlanner:require('../order_planner.js')};
 vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../order_planner_ui.js'),'utf8'),scope);
 const api=scope.initOrderPlanner({data:{rebal_date:'2026-10-16',order_quotes:{}},money:String,getCapital:()=>1,getTargets:()=>null});
 assert.equal(api.getActual().stale,true);
 assert.equal(api.getActual(true).holdings[0].shares,837);
 $('order-holdings').value='1101 840';$('order-holdings').listeners.input();assert.equal(api.getActual().holdings[0].shares,840);
 $('order-holdings').value='亂填';$('order-holdings').listeners.input();assert.throws(()=>api.getActual(),/第1行/);
 $('order-holdings').value='';$('order-holdings').listeners.input();assert.equal(api.getActual(true),null);
});

test('last week real holdings carry over whatever previous capital is typed, or none',()=>{
 const codes=[{stock_code:'1101'},{stock_code:'1102'}],week={rebalance_date:'2026-10-16',actions:codes};
 const f=fixture({data:{sig_validated:true,previous_capital_signal:{rebalance_date:'2026-10-08'},capital_signal:week},actual:{holdings:[{code:'1101',shares:595}]}});
 f.result.source='actual';f.result.snapshot={schema:1,rebalance_date:'2026-10-16',capital:117000,holdings:[{code:'1101',shares:595}]};f.$('cap').value='117000';f.click();
 for(const typed of ['','111600','117000']){
  const next=fixture({stored:f.stored(),data:{sig_validated:true,previous_capital_signal:week,capital_signal:{rebalance_date:'2026-10-23',actions:codes}}});
  next.$('cap-previous').value=typed;next.$('cap').value='118000';next.click();
  assert.equal(next.calls[0].snapshot.holdings[0].shares,595);assert.equal(next.calls[0].previousCapital,117000);assert.equal(next.calls[0].actualHoldings,null);
 }
 // 上週訊號事後重算，實際持股仍照樣接續；純試算紀錄則不沿用。
 const revised=fixture({stored:f.stored(),data:{sig_validated:true,previous_capital_signal:{...week,price_basis_date:'2026-10-15'},capital_signal:{rebalance_date:'2026-10-23',actions:codes}}});
 revised.$('cap').value='118000';revised.click();assert.equal(revised.calls[0].snapshot.holdings[0].shares,595);
});
test('next week the holdings box shows post-trade shares, never the old pre-trade list',()=>{
 const stored={v6_order_holdings:'1101 837',v6_order_holdings_confirmed:JSON.stringify({week:'2026-10-16',holdings:[{code:'1101',shares:837}]}),
  v4_weekly_capital_snapshots_v1:JSON.stringify({'2026-10-16':{byCapital:[{capital:1,actual:true,holdings:[{code:'1102',shares:46}]}]}})};
 const elements={},make=()=>({value:'',textContent:'',hidden:false,listeners:{},addEventListener(k,v){this.listeners[k]=v;}}),$=id=>elements[id]??=make();
 const scope={document:{getElementById:$},localStorage:{getItem:k=>stored[k]??null,setItem(){},removeItem(){}},OrderPlanner:require('../order_planner.js')};
 vm.createContext(scope);for(const file of ['weekly_capital_ui.js','order_planner_ui.js'])vm.runInContext(fs.readFileSync(path.join(__dirname,'..',file),'utf8'),scope);
 const api=scope.initOrderPlanner({data:{rebal_date:'2026-10-23',previous_capital_signal:{rebalance_date:'2026-10-16'},order_quotes:{}},money:String,getCapital:()=>1,getTargets:()=>null});
 assert.equal($('order-holdings').value,'1102 46');assert.equal(api.getActual(true).stale,true);
});
test('the order table states the quote date once and flags only prices older than the newest batch',()=>{
 const node=()=>({value:'',textContent:'',hidden:false,children:[],listeners:{},style:{},addEventListener(k,v){this.listeners[k]=v;},setAttribute(){},appendChild(x){this.children.push(x);return x;},replaceChildren(){this.children=[];},
  createTHead(){return this.appendChild(node());},createTBody(){return this.appendChild(node());},insertRow(){return this.appendChild(node());},insertCell(){return this.appendChild(node());}});
 const text=n=>n.textContent+n.children.map(text).join('｜'),render=dates=>{
  const elements={},$=id=>elements[id]??=node(),scope={document:{getElementById:$,createElement:node},localStorage:{getItem:()=>null,setItem(){},removeItem(){}},OrderPlanner:require('../order_planner.js')};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../order_planner_ui.js'),'utf8'),scope);
  const quotes=Object.fromEntries(Object.entries(dates).map(([code,date])=>[code,{name:code,price:100,date,status_date:'2026-12-24',tradable:true}]));
  const rows=Object.keys(dates).map(code=>({code,name:code,quantity:10}));
  scope.initOrderPlanner({data:{sig_date:'2026-12-23',rebal_date:'2026-12-24',order_quotes:quotes,buy_fee:.000399,sell_fee:.000399,sell_tax:.003,minimum_commission:1},money:String,getCapital:()=>100000,getTargets:()=>rows,onHoldings(){}});
  $('order-holdings').value=Object.keys(dates).map(code=>code+' 1').join('\n');$('order-calc').listeners.click();assert.equal($('order-error').textContent,'');const table=$('order-table');return {head:text(table.children[0]),body:text(table.children[1]),error:$('order-error').textContent};
 };
 const mixed=render({'2033':'2026-12-24','6199':'2026-12-23'});
 assert.equal(mixed.error,'');assert.match(mixed.head,/行情 2026-12-24/);assert.equal((mixed.body.match(/⚠ 行情/g)||[]).length,1);assert.match(mixed.body,/⚠ 行情 2026-12-23/);
 const same=render({'2033':'2026-12-23','6199':'2026-12-23'});assert.match(same.head,/行情 2026-12-23/);assert.doesNotMatch(same.body,/⚠/);
});

test('names left out for lack of cash are listed last and never become orders',()=>{
 const signal={rebalance_date:'2026-10-16',actions:[],unfunded_targets:[{stock_code:'5353',stock_name:'台林',rank:5},{stock_code:'5388',stock_name:'中磊',rank:2},{stock_code:'1101',stock_name:'fixture',rank:1}]};
 const f=fixture({data:{sig_validated:true,previous_capital_signal:{rebalance_date:'2026-10-08'},capital_signal:signal}});
 f.result.rows.push({code:'3596',name:'智易',rank:3,current:0,target:0,change:0,side:'HOLD',unfunded:true});
 f.$('cap-previous').value=f.$('cap').value='100000';f.click();
 const groups=f.$('weekly-capital-table').children,last=groups[groups.length-1];
 assert.match(last.className,/unfunded/);assert.equal(last.children[0].children[0].textContent,'模型資金分完，沒買到（不用下單）');
 const codes=last.children[1].children[1].children.map(tr=>tr.children[0].children[1].textContent);
 assert.equal(JSON.stringify(codes),'["5388","3596","5353"]');   // 已持有的 1101 不列
 assert.equal(JSON.stringify(f.api.getTargets().filter(t=>t.quantity).map(t=>t.code)),'["1101"]');
});
test('nothing extra is shown when every name was funded or the signal predates the field',()=>{
 const f=fixture();f.$('cap-previous').value=f.$('cap').value='100000';f.click();
 assert.ok(f.$('weekly-capital-table').children.every(x=>!/unfunded/.test(x.className)));
});

const leftOut=f=>f.$('weekly-capital-table').children.filter(x=>/unfunded/.test(x.className)).flatMap(x=>x.children[1].children[1].children.map(tr=>tr.children[0].children[1].textContent));
test('a broken display field never blocks the order list',()=>{
 for(const bad of [{},'x',5,[null],[{}],null,undefined]){
  const f=fixture({data:{sig_validated:true,previous_capital_signal:{rebalance_date:'2026-10-08'},capital_signal:{rebalance_date:'2026-10-16',actions:[],unfunded_targets:bad}}});
  f.$('cap-previous').value=f.$('cap').value='100000';f.click();
  assert.ok(f.api.getTargets());assert.equal(leftOut(f).length,0);
 }});
test('a stock the user already holds is not listed as left out',()=>{
 const signal={rebalance_date:'2026-10-16',actions:[],unfunded_targets:[{stock_code:'5388',stock_name:'中磊',rank:2},{stock_code:'5353',stock_name:'台林',rank:5}]};
 const f=fixture({data:{sig_validated:true,previous_capital_signal:{rebalance_date:'2026-10-08'},capital_signal:signal},actual:{holdings:[{code:'5388',shares:50}],count:1,date:'2026-10-16',at:'2026-10-15T20:00'}});
 f.$('cap-previous').value=f.$('cap').value='100000';f.click();
 assert.equal(JSON.stringify(leftOut(f)),'["5353"]');
});
