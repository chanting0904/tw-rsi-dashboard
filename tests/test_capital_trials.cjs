// 整頁行為：同一週用不同金額試算、週一補單，都不可把試算當成真實持股。
const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
const files=['order_planner.js','order_planner_ui.js','weekly_capital.js','weekly_capital_ui.js'].map(f=>fs.readFileSync(path.join(__dirname,'..',f),'utf8'));
const codes=['1101','1102','1103','1104','1105','1106','1107','1108','1109','1110'];
const signal=(date,basis,shift=0)=>({rebalance_date:date,price_basis_date:basis,capital_basis:1e6,portfolio_value:1e6,buy_fee:.000399,minimum_commission:1,fee_model:{stock_sale_tax:.003},
 actions:codes.map((c,i)=>({stock_code:c,stock_name:'測試'+c,channel:'A',rank:i+1,price:20+i*7+shift,target_weight:.093,post_weight:.093,strategy_target_weight:.093,planner_target_weight:.093,
  current_shares:1000,post_shares:1000,action:'HOLD',allocation_eligible:true,trading_status:'TRADABLE',buy_allowed:true,sell_allowed:true}))});
const W1=signal('2026-12-18','2026-12-17'),W2=signal('2026-12-24','2026-12-23',1),W3=signal('2026-12-31','2026-12-30',2);
function open(store,previous,current,day,addback=[],hour='12:00',closures=[]){
 const make=()=>{const n={value:'',textContent:'',hidden:false,checked:false,className:'',style:{},children:[],L:{},addEventListener(k,v){(this.L[k]??=[]).push(v);},setAttribute(){},replaceChildren(){this.children=[];},append(...x){this.children.push(...x);},appendChild(x){this.children.push(x);},createTHead:()=>make(),createTBody:()=>make(),insertRow:()=>make(),insertCell:()=>make()};return n;};
 const el={},$=id=>el[id]??=make();
 const s={document:{getElementById:$,createElement:make},localStorage:{getItem:k=>store[k]??null,setItem:(k,v)=>{if(store.full)throw Error('full');store[k]=String(v);},removeItem:k=>{delete store[k];}},navigator:{clipboard:{writeText:async t=>{store.copied=t;}}},btoa,atob};
 vm.createContext(s);for(const f of files)vm.runInContext(f,s);
 let OP,WC,shown=null;const original=s.weeklyCapitalPlan;s.weeklyCapitalPlan=a=>shown=original(a);
 const data={sig_validated:true,capital_signal:current,previous_capital_signal:previous,previous_model_signal:previous,rebal_date:current.rebalance_date,capital_addback:addback,closures,
  order_quotes:Object.fromEntries(current.actions.map(a=>[a.stock_code,{name:a.stock_name,price:a.price,tradable:true}])),buy_fee:.000399,minimum_commission:1,fee_model:{stock_sale_tax:.003}};
 OP=s.initOrderPlanner({data,now:()=>day+'T'+hour,money:String,getCapital:()=>WC?.getCapital(),onHoldings:()=>WC?.recalculate(),getTargets:()=>WC?.getTargets()});
 WC=s.initWeeklyCapital({data,money:n=>'$'+Math.round(n),onChange:()=>OP?.render(),getActual:u=>OP?.getActual(u)||null,today:()=>day,now:()=>day+'T'+hour});
 const fire=(id,e)=>{for(const f of $(id).L[e]||[])f({target:$(id)});};
 return {$,data,tick(d,t){day=d;hour=t;WC.validateFreshness();return $('weekly-capital-basis').textContent;},type(id,v){$(id).value=String(v);fire(id,'input');},press(id){fire(id,'click');},click(id){shown=null;fire(id,'click');return this;},error:()=>$('weekly-capital-error').textContent,note:()=>$('weekly-capital-summary').textContent,
  targets:()=>Object.fromEntries(shown.rows.filter(r=>r.target).map(r=>[r.code,r.target])),current:()=>Object.fromEntries(shown.rows.filter(r=>r.current).map(r=>[r.code,r.current])),changed:()=>Array.from(shown.rows.filter(r=>r.change),r=>r.code)};
}
const lines=h=>Object.entries(h).map(x=>x.join(' ')).join('\n');
function firstWeek(store,amounts,{mark=null,day='2026-12-23',addback=[],holdings='空手'}={}){
 const result={};
 amounts.forEach((amount,i)=>{const p=open(store,W1,W2,day,addback);if(!i)p.type('order-holdings',holdings);p.type('cap',amount);if(addback.length)p.$('addback-on').checked=true;p.click(i?'cap-apply':'order-calc');assert.equal(p.error(),'');result[amount]=p.targets();if(mark===amount)p.press('weekly-capital-ordered');});
 return result;
}
const legacy=store=>{const k='v4_weekly_capital_snapshots_v1',s=JSON.parse(store[k]);for(const w of Object.values(s))for(const x of w.byCapital){delete x.calculated_on;delete x.ordered;}store[k]=JSON.stringify(s);};
const next=(store,typed)=>{const p=open(store,W2,W3,'2026-12-30');if(typed!==undefined)p.type('cap-previous',typed);p.type('cap',101000);p.click('cap-apply');return p;};
const asks=p=>{assert.match(p.error(),/實際下單的那個金額/);assert.equal(p.$('weekly-capital-results').hidden,true);};
const carries=(p,real)=>{assert.equal(p.error(),'');assert.deepEqual(p.current(),real);};

test('one amount still carries over without asking anything',()=>{
 const store={},real=firstWeek(store,[100000])[100000],p=open(store,W2,W3,'2026-12-30');
 assert.equal(p.$('cap-previous').value,'100000');carries(next(store,''),real);
});
test('trying another amount never silently replaces the holdings that were really ordered',()=>{
 const store={},real=firstWeek(store,[100000,150000])[100000],p=open(store,W2,W3,'2026-12-30');
 assert.equal(p.$('cap-previous').value,'');assert.match(p.error(),/\$100000、\$150000 各試算過一次/);assert.equal(p.$('order-holdings').value,'');
 asks(next(store,''));asks(next(store,120000));carries(next(store,100000),real);
 const again=open(store,W2,W3,'2026-12-30');assert.equal(again.$('cap-previous').value,'100000');   // 選過一次，同週重開不必再選
});
test('marking the ordered plan carries it whatever is tried before or after',()=>{
 for(const amounts of [[100000,150000,200000],[150000,100000,200000],[150000,200000,100000]]){
  const store={},real=firstWeek(store,amounts,{mark:100000})[100000];
  carries(next(store),real);assert.equal(open(store,W1,W2,'2026-12-28').$('cap').value,'100000');
 }
});
test('the mark moves to the plan marked last, and survives many trials',()=>{
 const store={};firstWeek(store,[100000,150000],{mark:100000});
 const p=open(store,W1,W2,'2026-12-23');p.type('cap',150000);p.click('cap-apply');p.press('weekly-capital-ordered');const real=p.targets();
 for(let i=0;i<14;i++){p.type('cap',200000+i*10000);p.click('cap-apply');}
 carries(next(store),real);
});
test('an untouched first plan is still selectable after many trials',()=>{
 const store={},real=firstWeek(store,[100000,...Array.from({length:14},(_,i)=>150000+i*10000)])[100000];
 asks(next(store));carries(next(store,100000),real);
});
test('records saved before this release are asked about, not guessed',()=>{
 const store={},real=firstWeek(store,[100000])[100000];legacy(store);
 const p=open(store,W1,W2,'2026-12-28');p.type('cap',150000);p.click('cap-apply');
 asks(next(store));carries(next(store,100000),real);
});
test('amounts that lead to identical shares are not treated as a conflict',()=>{
 const store={},real=firstWeek(store,[100000,100001])[100000];carries(next(store),real);
});
test('Monday remainder keeps the marked amount and lists only the unfilled stock',()=>{
 const store={},real=firstWeek(store,[100000,150000],{mark:100000})[100000],filled={...real};delete filled['1110'];
 const monday=open(store,W1,W2,'2026-12-28');assert.equal(monday.$('cap').value,'100000');
 monday.type('order-holdings',lines(filled));monday.click('order-calc');assert.equal(monday.error(),'');assert.equal(monday.note(),'');assert.deepEqual(monday.changed(),['1110']);
 const after=monday.targets();carries(next(store),after);
});
test('Monday never fills in a trial amount when nothing was marked',()=>{
 const store={};firstWeek(store,[100000,150000]);
 const p=open(store,W1,W2,'2026-12-28');assert.equal(p.$('cap').value,'');assert.match(p.error(),/\$100000、\$150000/);
 p.type('cap',150000);p.click('cap-apply');assert.match(p.note(),/實際下單的那個金額/);
});
test('changing the total after the rebalance day is called out every time, the original never',()=>{
 const store={},real=firstWeek(store,[100000])[100000];
 let p=open(store,W1,W2,'2026-12-28');p.type('order-holdings',lines(real));
 for(let i=0;i<3;i++){p.click(i?'cap-apply':'order-calc');assert.equal(p.note(),'');assert.deepEqual(p.changed(),[]);}
 p=open(store,W1,W2,'2026-12-28');
 for(let i=0;i<2;i++){p.type('cap',106000);p.click('cap-apply');assert.match(p.note(),/之前是用 \$100000 算的/);}
 asks(next(store));carries(next(store,100000),real);
 const fresh=open({},W1,W2,'2026-12-28');fresh.type('order-holdings',lines(real));fresh.type('cap',100000);fresh.click('order-calc');assert.match(fresh.note(),/2026-12-23 收盤時的總資產/);
 const eve=open({},W1,W2,'2026-12-23');eve.type('order-holdings',lines(real));eve.type('cap',106000);eve.click('order-calc');assert.equal(eve.note(),'');
});
test('a revised signal for last week never fills in the latest trial',()=>{
 const store={};let p=open(store,W1,W2,'2026-12-23');for(const amount of [100000,150000]){p.type('cap-previous',100000);p.type('cap',amount);p.click('cap-apply');assert.equal(p.error(),'');}
 const revised=signal('2026-12-24','2026-12-23',1.5);p=open(store,revised,W3,'2026-12-30');
 assert.equal(p.$('cap-previous').value,'');assert.match(p.error(),/\$100000、\$150000/);
 p.type('cap',101000);p.click('cap-apply');assert.equal(p.$('weekly-capital-results').hidden,true);
});
test('with a suspended holding added back, the amount the user typed is accepted',()=>{
 const addback=[{code:'1101',name:'測試',ratio:.8,reference:150,refund:2,resume_date:'2026-12-28'}],holdings='1101 100',store={};
 const real=firstWeek(store,[100000,150000],{addback,holdings})[100000],p=open(store,W2,W3,'2026-12-30');
 assert.match(p.error(),/\$100000、\$150000/);carries(next(store,100000),real);
 const one={};firstWeek(one,[100000],{addback,holdings});const monday=open(one,W1,W2,'2026-12-28',addback);
 monday.type('cap',100000);assert.equal(monday.$('addback-on').checked,false);monday.click('cap-apply');assert.match(monday.note(),/之前是用 \$1\d{5} 算的/);
});
test('freshly typed holdings work even when last week is ambiguous, and are not asked about again',()=>{
 const store={},real=firstWeek(store,[100000,150000])[100000];
 let p=open(store,W2,W3,'2026-12-30');p.type('order-holdings',lines(real));p.type('cap',101000);p.click('order-calc');carries(p,real);
 p=open(store,W2,W3,'2026-12-30');assert.doesNotMatch(p.error(),/各試算過/);p.click('cap-apply');carries(p,real);
});
test('an old pre-trade list left in the browser is never taken as this week holdings',()=>{
 const store={};firstWeek(store,[100000,150000],{holdings:'1101 100'});
 const p=open(store,W1,W2,'2026-12-23');p.type('order-holdings','1101 100\nabc');p.click('order-calc');
 asks(next(store,''));
});
test('clearing the typed holdings cannot turn a trial into the carried plan',()=>{
 const store={};let p=open(store,W1,W2,'2026-12-23');p.type('order-holdings','1101 100');p.type('cap-previous',98000);p.type('cap',100000);p.click('order-calc');
 for(const amount of [150000,100000]){p.type('cap',amount);p.click('cap-apply');}p.click('order-clear');asks(next(store,''));
});
test('an imported backup becomes the ordered plan, for last week or this week',async()=>{
 const one={},real=firstWeek(one,[100000])[100000],source=open(one,W1,W2,'2026-12-23');source.click('cap-apply');await source.$('weekly-capital-backup').L.click[0]();
 let store={};firstWeek(store,[150000,200000]);let p=open(store,W2,W3,'2026-12-30');
 p.$('weekly-capital-import-text').value=one.copied;p.press('weekly-capital-import');p.type('cap',101000);p.click('cap-apply');carries(p,real);
 store={};firstWeek(store,[150000]);p=open(store,W1,W2,'2026-12-23');p.$('weekly-capital-import-text').value=one.copied;p.press('weekly-capital-import');
 assert.equal(p.$('cap').value,'100000');p.click('cap-apply');assert.deepEqual(p.targets(),real);
 p.type('cap',150000);p.click('cap-apply');carries(next(store),real);
 // 另一台沒有持股資料的裝置：匯入後用推算重算，也不可蓋掉匯入的那份。
 store={};p=open(store,W1,W2,'2026-12-23');p.$('weekly-capital-import-text').value=one.copied;p.press('weekly-capital-import');
 p.type('cap-previous',90000);p.click('cap-apply');assert.notDeepEqual(p.targets(),real);carries(next(store),real);
});
test('a marked plan is only changed by typed holdings or by marking again',()=>{
 // 上週填過實際持股、這週沒填：推算結果不可蓋掉匯入的那份。
 const seed=()=>{const s={};firstWeek(s,[100000],{holdings:'1101 100'});return s;},store=seed(),other={};
 const phone=open(other,W2,W3,'2026-12-30');phone.type('order-holdings','1101 77\n1103 30');phone.type('cap',101000);phone.click('order-calc');const real=phone.targets();phone.$('weekly-capital-backup').L.click[0]();
 let p=open(store,W2,W3,'2026-12-30');p.$('weekly-capital-import-text').value=other.copied;p.press('weekly-capital-import');p.click('cap-apply');
 assert.notDeepEqual(p.targets(),real);assert.match(p.note(),/記住的那份股數不同/);assert.equal(p.$('weekly-capital-ordered').disabled,false);
 const W4=signal('2027-01-08','2027-01-07',3),after=()=>{const n=open(store,W3,W4,'2027-01-07');n.type('cap',102000);n.click('cap-apply');return n;};
 carries(after(),real);
 // 清除當次持股、或持股欄打錯字造成的重算也一樣。
 const mine={};p=open(mine,W1,W2,'2026-12-23');p.type('order-holdings','1101 100');p.type('cap-previous',98000);p.type('cap',100000);p.click('order-calc');p.press('weekly-capital-ordered');const kept=p.targets();
 p.click('order-clear');carries(next({...mine}),kept);
 p=open(mine,W1,W2,'2026-12-28');p.type('order-holdings','1101 100\n台G電 5');p.click('order-calc');carries(next({...mine}),kept);
});
test('an unmarked plan based on typed holdings is not downgraded to an estimate either',()=>{
 const store={},p=open(store,W1,W2,'2026-12-23');p.type('order-holdings','1101 100');p.type('cap-previous',98000);p.type('cap',100000);p.click('order-calc');const real=p.targets();
 p.click('order-clear');assert.match(p.note(),/記住的那份股數不同/);carries(next(store,''),real);
});
test('both amounts on reopening come from the same plan',()=>{
 const store={};firstWeek(store,[100000,150000]);
 let p=open(store,W2,W3,'2026-12-30');p.type('cap-previous',100000);p.type('cap',101000);p.click('cap-apply');p.press('weekly-capital-ordered');const real=p.targets();
 p.type('cap-previous',150000);p.type('cap',151000);p.click('cap-apply');assert.equal(p.error(),'');
 p=open(store,W2,W3,'2027-01-04');assert.equal(p.$('cap').value,'101000');p.click('cap-apply');
 const n=open(store,W3,signal('2027-01-08','2027-01-07',3),'2027-01-07');n.type('cap',102000);n.click('cap-apply');carries(n,real);
});
test('a revised signal keeps the marked plan instead of switching to another trial',()=>{
 const store={};let p=open(store,W1,W2,'2026-12-23');p.type('cap-previous',100000);p.type('cap',100000);p.click('cap-apply');p.press('weekly-capital-ordered');const real=p.targets();
 p.type('order-holdings','1101 50');p.type('cap',150000);p.click('order-calc');assert.equal(p.error(),'');
 const revised=signal('2026-12-24','2026-12-23',1.5);p=open(store,revised,W3,'2026-12-30');assert.equal(p.$('cap-previous').value,'100000');p.type('cap',101000);p.click('cap-apply');carries(p,real);
});
test('a backup of last week imported after calculating this week stays the starting point',()=>{
 const one={},real=firstWeek(one,[100000])[100000],source=open(one,W1,W2,'2026-12-23');source.click('cap-apply');source.$('weekly-capital-backup').L.click[0]();
 const store={};firstWeek(store,[150000]);let p=next(store);p.$('weekly-capital-import-text').value=one.copied;p.press('weekly-capital-import');
 p=open(store,W2,W3,'2026-12-30');assert.equal(p.$('cap-previous').value,'100000');p.click('cap-apply');carries(p,real);
});
test('a second tab does not wipe the plan marked in the first',()=>{
 const store={},old=open(store,W1,W2,'2026-12-23'),real=firstWeek(store,[100000],{mark:100000})[100000];
 old.type('order-holdings','空手');old.type('cap',150000);old.click('order-calc');assert.equal(old.error(),'');carries(next(store),real);
});
test('identical results need no confirmation on Monday, and a full browser never shows a false mark',()=>{
 let store={};firstWeek(store,[100000,100001]);let p=open(store,W1,W2,'2026-12-28');p.type('cap',100000);p.click('cap-apply');assert.equal(p.note(),'');
 store={};p=open(store,W1,W2,'2026-12-23');p.type('order-holdings','空手');store.full=true;p.type('cap',100000);p.click('order-calc');p.press('weekly-capital-ordered');
 assert.match(p.$('weekly-capital-copy-note').textContent,/無法儲存標記/);p.click('cap-apply');assert.match(p.$('weekly-capital-ordered').textContent,/^我照這份/);
});
test('estimated pending rights are scaled to the user capital like the holdings are',()=>{
 const pending=[{code:'1103',shares:100,ex_date:'2026-12-10',tradable_date:'2026-12-22'}],a={...W1,pending_assets:pending},b={...W2,stock_deliveries:[{code:'1103',ex_date:'2026-12-10',shares:100}],actions:W2.actions.map(x=>x.stock_code==='1103'?{...x,current_shares:1100,post_shares:1100}:x)};
 const p=open({},a,b,'2026-12-23');p.type('cap-previous',100000);p.type('cap',100000);p.click('cap-apply');assert.equal(p.error(),'');assert.equal(p.current()['1103'],110);assert.equal(p.current()['1101'],100);
});
const cut=(real,code,part)=>({...real,[code]:Math.floor(real[code]*part)});
test('a half-filled new buy lists only what is left and touches nothing else',()=>{
 for(const mark of [100000,null]){
  const store={},real=firstWeek(store,[100000],{mark})[100000];
  for(const code of Object.keys(real)){
   const half=cut(real,code,.5),copy={...store},monday=open(copy,W1,W2,'2026-12-28');monday.type('order-holdings',lines(half));monday.click('order-calc');
   assert.equal(monday.error(),'');assert.deepEqual(monday.changed(),[code]);assert.deepEqual(monday.targets(),real);assert.match(monday.$('weekly-capital-basis').textContent,/補單/);
   const again=open(copy,W1,W2,'2026-12-29');again.type('order-holdings',lines(real));again.click('order-calc');assert.deepEqual(again.changed(),[]);   // 補完再填一次就沒有動作
   carries(next(copy),real);
  }
 }
});
test('a half-filled sale or trim keeps the original target and never reverses',()=>{
 const start='1101 2000\n1102 3',store={},real=firstWeek(store,[100000],{holdings:start})[100000];assert.ok(real['1101']<2000);
 const monday=open(store,W1,W2,'2026-12-28');monday.type('order-holdings',lines({...real,1101:1000}));monday.click('order-calc');
 assert.deepEqual(monday.changed(),['1101']);assert.deepEqual(monday.targets(),real);
 const over=open(store,W1,W2,'2026-12-29');over.type('order-holdings',lines({...real,1101:real['1101']-1}));over.click('order-calc');assert.deepEqual(over.changed(),[]);
});
test('fills typed after 14:30 on the rebalance day count as fills, corrections before it recompute',()=>{
 const store={},real=firstWeek(store,[100000])[100000],half=lines(cut(real,'1105',.5));
 const early=open({...store},W1,W2,'2026-12-24',[],'09:00');early.type('order-holdings',half);early.click('order-calc');assert.doesNotMatch(early.$('weekly-capital-basis').textContent,/補單/);
 const late=open({...store},W1,W2,'2026-12-24',[],'14:30');late.type('order-holdings',half);late.click('order-calc');assert.deepEqual(late.changed(),['1105']);assert.deepEqual(late.targets(),real);
});
test('a different total or an ambiguous week still recomputes instead of guessing',()=>{
 const store={},real=firstWeek(store,[100000])[100000],p=open(store,W1,W2,'2026-12-28');p.type('order-holdings',lines(cut(real,'1105',.5)));p.type('cap',106000);p.click('order-calc');
 assert.doesNotMatch(p.$('weekly-capital-basis').textContent,/補單/);assert.match(p.note(),/之前是用 \$100000 算的/);
});
test('shares typed in the wrong unit around a share conversion are stopped',()=>{
 const holdings='1101 100',before=[{code:'1101',name:'測試',ratio:.7,reference:150,refund:0,resume_date:'2026-12-31'}],store={};
 firstWeek(store,[100000],{holdings});const shares=open(store,W2,W3,'2026-12-30').$('order-holdings').value.match(/1101 (\d+)/)?.[1]??'100';
 const p=open(store,W2,W3,'2026-12-30',before);p.type('cap',100000);p.type('order-holdings','1101 '+shares);p.click('order-calc');assert.match(p.error(),/換股後的股數/);
 p.type('order-holdings','1101 '+Math.floor(shares*.7));p.click('order-calc');assert.equal(p.error(),'');
 const later=open(store,W2,W3,'2026-12-30',[{...before[0],ratio:10,resume_date:'2027-01-04'}]);later.type('cap',100000);later.type('order-holdings','1101 '+shares*10);later.click('order-calc');assert.match(later.error(),/換股前的股數/);
});
const week='v4_weekly_capital_snapshots_v1',strip=(store,keys)=>{const v=JSON.parse(store[week]);for(const w of Object.values(v))for(const x of w.byCapital)for(const k of keys)delete x[k];store[week]=JSON.stringify(v);};
test('pressing calculate again with the holdings typed before ordering never claims nothing was filled',()=>{
 const store={};firstWeek(store,[100000],{mark:100000});
 for(const [day,hour] of [['2026-12-28','09:30'],['2026-12-24','20:00']]){const p=open({...store},W1,W2,day,[],hour);p.click('cap-apply');assert.doesNotMatch(p.$('weekly-capital-basis').textContent,/✅ 補單/);assert.match(p.$('weekly-capital-basis').textContent,/下單前填的持股/);}
 const eve=open({...store},W1,W2,'2026-12-23');eve.click('cap-apply');assert.doesNotMatch(eve.$('weekly-capital-basis').textContent,/下單前填的持股/);
 const old=JSON.parse(store.v6_order_holdings_confirmed);delete old.at;const legacyStore={...store,v6_order_holdings_confirmed:JSON.stringify(old)},p=open(legacyStore,W1,W2,'2026-12-28');p.click('cap-apply');assert.doesNotMatch(p.$('weekly-capital-basis').textContent,/✅ 補單/);
});
const withExit=(base,code)=>{const s=JSON.parse(JSON.stringify(base));Object.assign(s.actions.find(a=>a.stock_code===code),{action:'SELL',post_shares:0,post_weight:0,target_weight:0,strategy_target_weight:0,planner_target_weight:0,allocation_eligible:false});return s;};
test('a stock forgotten before ordering is still sold when the model no longer holds it',()=>{
 const current=withExit(W2,'1101'),store={};let p=open(store,W1,current,'2026-12-23');p.type('cap',100000);p.type('order-holdings','空手');p.click('order-calc');p.press('weekly-capital-ordered');const real=p.targets();
 p=open(store,W1,current,'2026-12-28');p.type('order-holdings',lines({...real,1101:400}));p.click('order-calc');assert.equal(p.error(),'');assert.deepEqual(p.changed(),['1101']);assert.deepEqual(p.targets(),real);
 const w3=JSON.parse(JSON.stringify(W3));w3.actions=w3.actions.filter(a=>a.stock_code!=='1101');const n=open(store,current,w3,'2026-12-30');n.type('cap',101000);n.click('cap-apply');carries(n,real);
});
test('a record without its starting shares fills new buys and exits only',()=>{
 const holdings='1101 60\n1102 60',store={},real=firstWeek(store,[100000],{holdings,mark:100000})[100000];strip(store,['before','source']);
 const p=open(store,W1,W2,'2026-12-28');p.type('order-holdings',lines({...real,1101:real['1101']+3,1102:real['1102']-3,1105:0}));p.click('order-calc');
 assert.equal(p.error(),'');assert.deepEqual(p.changed(),['1105']);assert.match(p.$('weekly-capital-basis').textContent,/舊紀錄/);
});
test('a backup code carries the starting shares to another device, and old codes still open',()=>{
 const store={},real=firstWeek(store,[100000],{holdings:'1101 60\n1102 60',mark:100000})[100000];const p=open(store,W1,W2,'2026-12-23');p.click('cap-apply');p.press('weekly-capital-backup');
 const phone={},q=open(phone,W1,W2,'2026-12-28');q.$('weekly-capital-import-text').value=store.copied;q.press('weekly-capital-import');assert.match(q.$('weekly-capital-import-note').textContent,/已匯入/);
 const kept=JSON.parse(phone[week])['2026-12-24'].byCapital[0];assert.deepEqual(kept.before.map(x=>x.code).sort(),['1101','1102']);
 q.type('order-holdings',lines(cut({...real,1101:real['1101']+2},'1105',.5)));q.click('order-calc');assert.deepEqual(q.changed(),['1105']);
 const body=JSON.parse(atob(store.copied.split(':')[1].replace(/-/g,'+').replace(/_/g,'/')));delete body.b;const old={},o=open(old,W1,W2,'2026-12-28');o.$('weekly-capital-import-text').value='V5備份1:'+btoa(JSON.stringify(body));o.press('weekly-capital-import');assert.match(o.$('weekly-capital-import-note').textContent,/已匯入/);
});
test('a stock dividend that arrived with the fills is neither sold nor counted twice',()=>{
 const current=JSON.parse(JSON.stringify(W2));current.pending_assets=[{code:'1103',shares:100,ex_date:'2026-12-22',tradable_date:'2026-12-28',grant_ratio:1.1}];
 const store={};let p=open(store,W1,current,'2026-12-23');p.type('cap',100000);p.type('order-holdings','1103 260');p.click('order-calc');p.press('weekly-capital-ordered');const real=p.targets(),due=JSON.parse(store[week])['2026-12-24'].byCapital[0].pendingHoldings[0].shares;assert.ok(due>0);
 p=open({...store},W1,current,'2026-12-28');p.type('order-holdings',lines({...real,1103:real['1103']+due}));p.click('order-calc');assert.deepEqual(p.changed(),[]);assert.equal(p.targets()['1103'],real['1103']+due);
 const later=open(store,W1,current,'2026-12-28');later.type('order-holdings',lines(real));later.click('order-calc');assert.deepEqual(later.changed(),[]);assert.equal(JSON.parse(store[week])['2026-12-24'].byCapital[0].pendingHoldings[0].shares,due);
});
test('remainder keeps the total used when ordering even with an add-back',()=>{
 const addback=[{code:'1101',name:'測試',ratio:.7,reference:30,refund:0,resume_date:'2026-12-28'}],store={},halted=JSON.parse(JSON.stringify(W2));Object.assign(halted.actions[0],{trading_status:'SUSPENDED'});
 let p=open(store,W1,halted,'2026-12-23',addback);p.type('cap',100000);p.$('addback-on').checked=true;p.type('order-holdings','1101 100');p.click('order-calc');p.press('weekly-capital-ordered');const real=p.targets(),before=JSON.parse(store[week])['2026-12-24'].byCapital[0].capital;
 p=open(store,W1,halted,'2026-12-28',addback);p.type('order-holdings',lines({...cut(real,'1105',.5),1101:70}));p.click('order-calc');assert.equal(p.error(),'');assert.deepEqual(p.changed(),['1105']);
 const list=JSON.parse(store[week])['2026-12-24'].byCapital;assert.equal(list.length,1);assert.equal(list[0].capital,before);assert.equal(list[0].input_capital,100000);assert.equal(list[0].holdings.find(h=>h.code==='1101').shares,real['1101']);
});
test('holding far more than planned recomputes instead of stopping the whole list',()=>{
 const store={},real=firstWeek(store,[100000],{mark:100000})[100000],p=open(store,W1,W2,'2026-12-28');p.type('order-holdings',lines({...real,1110:real['1110']+400}));p.click('order-calc');
 assert.equal(p.error(),'');assert.match(p.$('weekly-capital-basis').textContent,/手上股票比原計畫多/);
});
test('correcting mistyped holdings compares with the plan as ordered, not with the mistake',()=>{
 const store={},real=firstWeek(store,[100000],{holdings:'1101 60\n1102 60',mark:100000})[100000],press=text=>{const p=open(store,W1,W2,'2026-12-28');p.type('order-holdings',text);p.click('order-calc');assert.equal(p.error(),'');return p;};
 let p=press(lines({...real,1102:0}));if(p.changed().length)assert.equal(p.targets()['1102'],real['1102']-60);assert.match(p.$('weekly-capital-basis').textContent,/你這次沒有填 .*請補填/);
 for(const wrong of [{1102:0},{1101:Math.floor(real['1101']/10)},{1101:real['1101']+5},{1101:real['1101']*20}]){press(lines({...real,...wrong}));p=press(lines(real));assert.deepEqual(p.changed(),[],JSON.stringify(wrong));assert.doesNotMatch(p.$('weekly-capital-basis').textContent,/沒有填/);}
 press(lines(cut(real,'1105',.5)));p=press(lines(real));assert.deepEqual(p.changed(),[]);
});
test('a price rise after ordering does not cancel the remainder list',()=>{
 const store={},real=firstWeek(store,[100000],{mark:100000})[100000],p=open(store,W1,W2,'2026-12-28');for(const q of Object.values(p.data.order_quotes))q.price*=1.08;
 p.type('order-holdings',lines(cut(real,'1105',.5)));p.click('order-calc');assert.equal(p.error(),'');assert.deepEqual(p.changed(),['1105']);assert.match(p.$('weekly-capital-basis').textContent,/✅ 補單/);
});
test('holdings corrected on the evening the list is first made are not treated as fills',()=>{
 const store={};let p=open(store,W1,W2,'2026-12-24',[],'18:00');p.type('cap',100000);p.type('order-holdings','1101 60');p.click('order-calc');
 p=open(store,W1,W2,'2026-12-24',[],'18:05');p.type('order-holdings','1101 60\n1102 60');p.click('order-calc');const fresh=open({},W1,W2,'2026-12-24',[],'18:05');fresh.type('cap',100000);fresh.type('order-holdings','1101 60\n1102 60');fresh.click('order-calc');
 assert.deepEqual(p.targets(),fresh.targets());assert.doesNotMatch(p.$('weekly-capital-basis').textContent,/✅ 補單/);
 const next=open(store,W1,W2,'2026-12-28');next.type('order-holdings',lines(cut(fresh.targets(),'1105',.5)));next.click('order-calc');assert.deepEqual(next.changed(),['1105']);
});
test('a partly sold stock with an arrived dividend sells only what the plan still owes',()=>{
 const store={},real=firstWeek(store,[100000],{holdings:'1103 900',mark:100000})[100000];assert.ok(real['1103']<900);
 const all=JSON.parse(store[week]);for(const x of all['2026-12-24'].byCapital)x.pendingHoldings=[{code:'1103',shares:50,ex_date:'2026-12-22',tradable_date:'2026-12-28'}];store[week]=JSON.stringify(all);
 const p=open(store,W1,W2,'2026-12-28');p.type('order-holdings',lines({...real,1103:real['1103']+50+70}));p.click('order-calc');assert.equal(p.error(),'');assert.equal(p.targets()['1103'],real['1103']+50);
});
test('records from earlier versions keep the plan when calculate is pressed before typing the fills',()=>{
 for(const old of ['V6.0.48','V6.0.51']){
  const store={},holdings='1101 60\n1102 60',real=firstWeek(store,[100000],{holdings,mark:100000})[100000];strip(store,['planned_at',...(old==='V6.0.48'?['before','source']:[])]);
  const c=JSON.parse(store.v6_order_holdings_confirmed);delete c.at;store.v6_order_holdings_confirmed=JSON.stringify(c);
  let p=open(store,W1,W2,'2026-12-28',[],'14:50');p.click('cap-apply');assert.doesNotMatch(p.$('weekly-capital-basis').textContent,/✅ 補單/);
  p=open(store,W1,W2,'2026-12-28',[],'15:05');p.type('order-holdings',lines(cut(real,'1105',.5)));p.click('order-calc');assert.deepEqual(p.changed(),['1105'],old);
 }
});
test('fills already typed with V6.0.51 are still fills in the new version',()=>{
 const store={},real=firstWeek(store,[100000],{mark:100000})[100000],half=cut(real,'1105',.5);let p=open(store,W1,W2,'2026-12-24',[],'15:00');p.type('order-holdings',lines(half));p.click('order-calc');
 const all=JSON.parse(store[week]);for(const x of all['2026-12-24'].byCapital){delete x.goal;delete x.planned_at;x.holdings=Object.entries(real).map(([code,shares])=>({code,shares}));}store[week]=JSON.stringify(all);
 const c=JSON.parse(store.v6_order_holdings_confirmed);delete c.at;delete c.first;store.v6_order_holdings_confirmed=JSON.stringify(c);
 p=open(store,W1,W2,'2026-12-28',[],'10:00');p.click('cap-apply');assert.match(p.$('weekly-capital-basis').textContent,/✅ 補單/);assert.deepEqual(p.changed(),['1105']);assert.deepEqual(p.targets(),real);
});
test('an over-held list replaces the plan only after it is marked as ordered',()=>{
 const base={},real=firstWeek(base,[100000],{mark:100000})[100000],held={...cut(real,'1105',.5),1110:real['1110']+400};
 for(const mark of [true,false]){const store={...base};let p=open(store,W1,W2,'2026-12-28',[],'10:00');p.type('order-holdings',lines(held));p.click('order-calc');assert.equal(p.$('weekly-capital-ordered').disabled,false);const again=p.targets();assert.notDeepEqual(again,real);
  if(mark){p.press('weekly-capital-ordered');assert.equal(p.$('weekly-capital-ordered').disabled,true);}
  const half={...again,1110:again['1110']+90};p=open(store,W1,W2,'2026-12-28',[],'15:05');p.type('order-holdings',lines(half));p.click('order-calc');assert.equal(p.error(),'');
  if(mark){assert.deepEqual(p.changed(),['1110']);assert.deepEqual(p.targets(),again);}else assert.match(p.$('weekly-capital-basis').textContent,/⚠/);}
});
test('a remainder list says so when another matching has passed since the holdings were typed',()=>{
 const store={},real=firstWeek(store,[100000],{mark:100000})[100000],half=lines(cut(real,'1105',.5)),basis=p=>p.$('weekly-capital-basis').textContent;let p=open(store,W1,W2,'2026-12-24',[],'18:00');p.type('order-holdings',half);p.click('order-calc');assert.deepEqual(p.changed(),['1105']);assert.doesNotMatch(basis(p),/⚠/);
 const again=(day,time)=>{p=open(store,W1,W2,day,[],time);p.click('cap-apply');assert.deepEqual(p.changed(),['1105']);return basis(p);};
 assert.doesNotMatch(again('2026-12-24','22:00'),/⚠/);assert.doesNotMatch(again('2026-12-25','14:00'),/⚠/);assert.match(again('2026-12-25','15:00'),/✅ 補單.*⚠ 填完之後，12-25 14:30 又撮合過一次/);
 p.type('order-holdings',lines(real));p.click('order-calc');assert.deepEqual(p.changed(),[]);assert.doesNotMatch(basis(p),/⚠/);p=open(store,W1,W2,'2026-12-29',[],'15:00');p.click('cap-apply');assert.deepEqual(p.changed(),[]);assert.doesNotMatch(basis(p),/⚠/);
});
test('pressing calculate again with the same shares keeps the reminder until the shares are changed',()=>{
 const store={},real=firstWeek(store,[100000],{mark:100000})[100000],half=lines(cut(real,'1105',.5)),basis=p=>p.$('weekly-capital-basis').textContent;let p=open(store,W1,W2,'2026-12-24',[],'18:00');p.type('order-holdings',half);p.click('order-calc');p.click('order-calc');assert.doesNotMatch(basis(p),/⚠/);
 for(const [day,time] of [['2026-12-25','15:00'],['2026-12-25','15:05'],['2026-12-26','09:00']]){p=open(store,W1,W2,day,[],time);p.type('order-holdings',half);p.click('order-calc');assert.deepEqual(p.changed(),['1105']);assert.match(basis(p),/⚠ 股數和 12-24 18:00 填的一樣，但 12-25 14:30 撮合過/);}
 p=open(store,W1,W2,'2026-12-28',[],'15:00');p.click('order-calc');assert.match(basis(p),/填的一樣，但 12-28 14:30 撮合過/);
 p.type('order-holdings',lines(cut(real,'1105',.8)));p.click('order-calc');assert.deepEqual(p.changed(),['1105']);assert.doesNotMatch(basis(p),/⚠/);
 p.type('order-holdings',lines(real));p.click('order-calc');p.click('order-calc');assert.deepEqual(p.changed(),[]);assert.doesNotMatch(basis(p),/⚠/);
});
test('holdings typed before ordering and pressed again after the matching are questioned',()=>{
 const store={},holdings='1101 60\n1102 60';firstWeek(store,[100000],{holdings,mark:100000});const p=open(store,W1,W2,'2026-12-24',[],'14:40');p.click('order-calc');assert.equal(p.error(),'');assert.match(p.$('weekly-capital-basis').textContent,/✅ 補單.*⚠ 股數和 12-23 \d\d:\d\d 填的一樣，但 12-24 14:30 撮合過/);
});
test('a page left open shows the reminder once the matching has passed, without changing the list',()=>{
 const store={},holdings='1101 60\n1102 60',real=firstWeek(store,[100000],{holdings,mark:100000})[100000];
 let p=open(store,W1,W2,'2026-12-24',[],'10:00');p.click('cap-apply');const list=JSON.stringify(p.targets()),saved=JSON.stringify(store);assert.doesNotMatch(p.tick('2026-12-24','14:29'),/下單前填的/);
 for(const t of ['14:30','14:31','15:00'])assert.equal(p.tick('2026-12-24',t).match(/⚠ 這是下單前填的持股/g).length,1);assert.equal(JSON.stringify(p.targets()),list);assert.equal(JSON.stringify(store),saved);
 p.type('order-holdings',lines(cut(real,'1105',.5)));p.click('order-calc');assert.doesNotMatch(p.tick('2026-12-25','14:29'),/⚠/);assert.equal(p.tick('2026-12-25','14:30').match(/⚠/g).length,1);for(const [t,last] of [['14:29','12-25'],['14:31','12-28']]){const text=p.tick('2026-12-28',t);assert.equal(text.match(/⚠/g).length,1);assert.match(text,new RegExp('填完之後，'+last+' 14:30'));}
 p.click('order-calc');assert.match(p.$('weekly-capital-basis').textContent,/⚠ 股數和 /);const again=p.tick('2026-12-29','14:30');assert.equal(again.match(/⚠/g).length,1);assert.match(again,/填完之後，12-29 14:30/);assert.deepEqual(p.changed(),['1105']);
});
test('the once-a-minute reminder covers a marked over-held list and never stops the page on a damaged record',()=>{
 for(const mark of [true,false]){const store={},real=firstWeek(store,[100000],{mark:100000})[100000],p=open(store,W1,W2,'2026-12-28',[],'10:00');p.type('order-holdings',lines({...cut(real,'1105',.5),1110:real['1110']+400}));p.click('order-calc');if(mark)p.press('weekly-capital-ordered');
  assert.doesNotMatch(p.tick('2026-12-28','14:29'),/下單前填的/);assert.equal(/下單前填的/.test(p.tick('2026-12-28','14:31')),mark);}
 for(const planned_at of ['garbage','2026-99-99T10:00']){const store={};firstWeek(store,[100000],{mark:100000});const all=JSON.parse(store[week]);for(const x of all['2026-12-24'].byCapital)x.planned_at=planned_at;store[week]=JSON.stringify(all);const p=open(store,W1,W2,'2026-12-24',[],'10:00');p.click('cap-apply');assert.equal(p.error(),'');const before=p.tick('2026-12-24','14:00');assert.equal(p.tick('2026-12-24','14:31'),before);}
});
test('a damaged typing time does not hide the remainder list',()=>{
 for(const at of ['garbage','2026-12-99T18:00','2026/12/25 18:00']){const store={},real=firstWeek(store,[100000],{mark:100000})[100000];let p=open(store,W1,W2,'2026-12-24',[],'18:00');p.type('order-holdings',lines(cut(real,'1105',.5)));p.click('order-calc');
  const key='v6_order_holdings_confirmed',saved=JSON.parse(store[key]);store[key]=JSON.stringify({...saved,at,since:at});p=open(store,W1,W2,'2026-12-25',[],'15:00');p.click('cap-apply');assert.equal(p.error(),'',at);assert.ok(Object.keys(p.targets()).length);}
});
test('fills outside the range of the plan are questioned',()=>{
 const store={},real=firstWeek(store,[100000],{holdings:'1101 60\n1102 60',mark:100000})[100000],p=open(store,W1,W2,'2026-12-28');p.type('order-holdings',lines({...real,1103:real['1103']+40}));p.click('order-calc');
 assert.match(p.$('weekly-capital-basis').textContent,/測試1103 填 .*請確認有沒有打錯/);p.type('order-holdings',lines(cut(real,'1105',.5)));p.click('order-calc');assert.doesNotMatch(p.$('weekly-capital-basis').textContent,/⚠/);
});
test('replacing a marked plan before the matching is pointed out',()=>{
 const store={};firstWeek(store,[100000],{holdings:'1101 60\n1102 60',mark:100000});const p=open(store,W1,W2,'2026-12-23',[],'21:30');p.type('order-holdings','1101 60\n1102 500');p.click('order-calc');assert.match(p.note(),/已取代你之前標記/);
});
test('an unmarked list from estimated holdings says it cannot be used as a remainder',()=>{
 const store={};let p=open(store,W1,W2,'2026-12-23');p.type('cap-previous',90000);p.type('cap',100000);p.click('cap-apply');const real=p.targets();
 p=open(store,W1,W2,'2026-12-24',[],'18:00');p.type('order-holdings',lines(real));p.click('order-calc');assert.match(p.$('weekly-capital-basis').textContent,/不是補單/);
});
test('a tab that never had holdings also uses the fills confirmed in another tab',()=>{
 const store={},real=firstWeek(store,[100000],{mark:100000})[100000],a=open(store,W2,W3,'2026-12-30');a.type('cap',101000);a.click('cap-apply');const plan=a.targets();
 const late=open(store,W2,W3,'2026-12-31',[],'18:00'),b=open(store,W2,W3,'2026-12-31',[],'18:00');b.type('order-holdings',lines(plan));b.click('order-calc');late.click('cap-apply');assert.deepEqual(late.changed(),[]);assert.match(late.$('weekly-capital-basis').textContent,/✅ 補單/);assert.ok(real);
});
test('a plan first made at the weekend without marking it still gets its remainder list',()=>{
 const store={};let p=open(store,W1,W2,'2026-12-27',[],'20:00');p.type('cap',100000);p.type('order-holdings','空手');p.click('order-calc');const real=p.targets();
 p=open(store,W1,W2,'2026-12-28',[],'15:00');p.click('cap-apply');assert.match(p.$('weekly-capital-basis').textContent,/下單前填的持股/);
 p.type('order-holdings',lines(cut(real,'1105',.95)));p.click('order-calc');assert.deepEqual(p.changed(),['1105']);assert.deepEqual(p.targets(),real);
});
test('old text brought back after a typing error is not taken as fresh fills',()=>{
 const store={};firstWeek(store,[100000],{holdings:'1101 60',mark:100000});let p=open(store,W1,W2,'2026-12-28',[],'10:00');p.type('order-holdings','1101 六十');p.click('order-calc');
 p=open(store,W1,W2,'2026-12-28',[],'10:05');assert.equal(p.$('order-holdings').value,'1101 60');p.click('cap-apply');assert.doesNotMatch(p.$('weekly-capital-basis').textContent,/✅ 補單/);assert.match(p.$('weekly-capital-basis').textContent,/下單前填的持股/);
});
test('an older tab uses the fills confirmed later in another tab',()=>{
 const store={},real=firstWeek(store,[100000],{mark:100000})[100000];let a=open(store,W1,W2,'2026-12-24',[],'15:00');a.type('order-holdings',lines(cut(real,'1105',.5)));a.click('order-calc');
 const b=open(store,W1,W2,'2026-12-28',[],'15:05');b.type('order-holdings',lines(real));b.click('order-calc');a.click('cap-apply');assert.deepEqual(a.changed(),[]);
});
test('damaged saved records are skipped instead of breaking the page',()=>{
 for(const bad of [[null],[{capital:1,holdings:[null]}],'x',null]){const store={[week]:JSON.stringify({'2026-12-24':{byCapital:bad}})},p=open(store,W1,W2,'2026-12-23');p.type('cap',100000);p.type('order-holdings','空手');p.click('order-calc');assert.equal(p.error(),'');}
 const store={},real=firstWeek(store,[100000],{mark:100000})[100000],all=JSON.parse(store[week]);Object.assign(all['2026-12-24'].byCapital[0],{goal:{},retry:{},planned_at:5});store[week]=JSON.stringify(all);
 const p=open(store,W1,W2,'2026-12-28');p.type('order-holdings',lines(cut(real,'1105',.5)));p.click('order-calc');assert.deepEqual(p.changed(),['1105']);
});
test('a held stock that cannot trade and has no conversion data is called out',()=>{
 const halted=JSON.parse(JSON.stringify(W2));Object.assign(halted.actions[0],{trading_status:'SUSPENDED'});
 const p=open({},W1,halted,'2026-12-23');p.type('cap',100000);p.type('order-holdings','1101 100');p.click('order-calc');assert.equal(p.error(),'');assert.match(p.$('weekly-capital-basis').textContent,/測試1101 目前不能交易/);
 const free=open({},W1,W2,'2026-12-23');free.type('cap',100000);free.type('order-holdings','1101 100');free.click('order-calc');assert.doesNotMatch(free.$('weekly-capital-basis').textContent,/不能交易/);
});
