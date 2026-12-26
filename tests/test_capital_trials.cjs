// 整頁行為：同一週用不同金額試算、週一補單，都不可把試算當成真實持股。
const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
const files=['order_planner.js','order_planner_ui.js','weekly_capital.js','weekly_capital_ui.js'].map(f=>fs.readFileSync(path.join(__dirname,'..',f),'utf8'));
const codes=['1101','1102','1103','1104','1105','1106','1107','1108','1109','1110'];
const signal=(date,basis,shift=0)=>({rebalance_date:date,price_basis_date:basis,capital_basis:1e6,portfolio_value:1e6,buy_fee:.000399,minimum_commission:1,fee_model:{stock_sale_tax:.003},
 actions:codes.map((c,i)=>({stock_code:c,stock_name:'測試'+c,channel:'A',rank:i+1,price:20+i*7+shift,target_weight:.093,post_weight:.093,strategy_target_weight:.093,planner_target_weight:.093,
  current_shares:1000,post_shares:1000,action:'HOLD',allocation_eligible:true,trading_status:'TRADABLE',buy_allowed:true,sell_allowed:true}))});
const W1=signal('2026-12-18','2026-12-17'),W2=signal('2026-12-24','2026-12-23',1),W3=signal('2026-12-31','2026-12-30',2);
function open(store,previous,current,day,addback=[],hour='12:00'){
 const make=()=>{const n={value:'',textContent:'',hidden:false,checked:false,className:'',style:{},children:[],L:{},addEventListener(k,v){(this.L[k]??=[]).push(v);},setAttribute(){},replaceChildren(){this.children=[];},append(...x){this.children.push(...x);},appendChild(x){this.children.push(x);},createTHead:()=>make(),createTBody:()=>make(),insertRow:()=>make(),insertCell:()=>make()};return n;};
 const el={},$=id=>el[id]??=make();
 const s={document:{getElementById:$,createElement:make},localStorage:{getItem:k=>store[k]??null,setItem:(k,v)=>{if(store.full)throw Error('full');store[k]=String(v);},removeItem:k=>{delete store[k];}},navigator:{clipboard:{writeText:async t=>{store.copied=t;}}},btoa,atob};
 vm.createContext(s);for(const f of files)vm.runInContext(f,s);
 let OP,WC,shown=null;const original=s.weeklyCapitalPlan;s.weeklyCapitalPlan=a=>shown=original(a);
 const data={sig_validated:true,capital_signal:current,previous_capital_signal:previous,previous_model_signal:previous,rebal_date:current.rebalance_date,capital_addback:addback,
  order_quotes:Object.fromEntries(current.actions.map(a=>[a.stock_code,{name:a.stock_name,price:a.price,tradable:true}])),buy_fee:.000399,minimum_commission:1,fee_model:{stock_sale_tax:.003}};
 OP=s.initOrderPlanner({data,money:String,getCapital:()=>WC?.getCapital(),onHoldings:()=>WC?.recalculate(),getTargets:()=>WC?.getTargets()});
 WC=s.initWeeklyCapital({data,money:n=>'$'+Math.round(n),onChange:()=>OP?.render(),getActual:u=>OP?.getActual(u)||null,today:()=>day,clock:()=>hour});
 const fire=(id,e)=>{for(const f of $(id).L[e]||[])f({target:$(id)});};
 return {$,type(id,v){$(id).value=String(v);fire(id,'input');},press(id){fire(id,'click');},click(id){shown=null;fire(id,'click');return this;},error:()=>$('weekly-capital-error').textContent,note:()=>$('weekly-capital-summary').textContent,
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
test('a held stock that cannot trade and has no conversion data is called out',()=>{
 const halted=JSON.parse(JSON.stringify(W2));Object.assign(halted.actions[0],{trading_status:'SUSPENDED'});
 const p=open({},W1,halted,'2026-12-23');p.type('cap',100000);p.type('order-holdings','1101 100');p.click('order-calc');assert.equal(p.error(),'');assert.match(p.$('weekly-capital-basis').textContent,/測試1101 目前不能交易/);
 const free=open({},W1,W2,'2026-12-23');free.type('cap',100000);free.type('order-holdings','1101 100');free.click('order-calc');assert.doesNotMatch(free.$('weekly-capital-basis').textContent,/不能交易/);
});
