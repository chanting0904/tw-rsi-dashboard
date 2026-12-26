const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../update_data.py'),'utf8').replaceAll('\r\n','\n');
function functionSource(name){const start=source.indexOf('function '+name+'('),end=source.indexOf('\n}\n',start);assert.ok(start>=0&&end>start);return source.slice(start,end+2);}
function elements(){const values={};return {values,$:id=>(values[id]??={textContent:''})};}
test('every element id used by the page scripts exists in the template',()=>{
 const ids=new Set([...source.matchAll(/\bid="([^"]+)"/g)].map(m=>m[1]));
 const scripts=['performance_ui.js','weekly_capital_ui.js','order_planner_ui.js','dashboard_ui.js','monthly_details.js'].map(name=>fs.readFileSync(path.join(__dirname,'..',name),'utf8'));
 const used=[source,...scripts].flatMap(text=>[...text.matchAll(/(?:\$|byId|getElementById|text|colored)\(\s*['"]([\w-]+)['"]\s*[,)]/g)].map(m=>m[1]));
 assert.ok(used.length>80);assert.deepEqual([...new Set(used)].filter(id=>!ids.has(id)),[]);
});
test('ex-rights reference prices are labelled on both holdings and sells, and history weights are named',()=>{
 const e=elements(),SORT=x=>x,scope={...e,DATA:{sells:[{code:'6108',name:'甲',reason:'出場',price_kind:'EX_RIGHTS_REFERENCE'},{code:'6109',name:'乙',reason:'出場',price_kind:'CLOSE'}]},cmp:()=>0,
  allHolds:()=>[{code:'2400',name:'丙',action:'HOLD',price_kind:'EX_RIGHTS_REFERENCE'},{code:'2401',name:'丁',action:'HOLD',price_kind:'CLOSE'}],groupByAction:rows=>({HOLD:rows}),SORTER:{REBALANCE_SELL:SORT,BUY:SORT,REBALANCE_BUY:SORT,HOLD:SORT}};
 vm.runInNewContext(functionSource('renderOps')+';renderOps();',scope);const html=e.values.ops.innerHTML;
 assert.match(html,/甲[^<]*除權息／減資參考價/);assert.match(html,/丙[^<]*除權息／減資參考價/);assert.equal(html.match(/除權息／減資參考價/g).length,2);
 assert.match(source,/stock_name \+ '｜權重 ' \+ P\(/);
});
test('blocked storage reads writes and resets keep the current calculation usable',()=>{
 const e=elements(),blocked=()=>{throw Error('storage denied');};const scope={...e,localStorage:{getItem:blocked,setItem:blocked,removeItem:blocked}};
 vm.runInNewContext(functionSource('capitalStorage')+";capitalStorage('getItem');capitalStorage('setItem','150000');capitalStorage('removeItem');",scope);assert.match(e.values['cap-storage-note'].textContent,/本次試算仍有效/);
});
test('available storage still saves and resets capital',()=>{
 let value=null;const scope={...elements(),localStorage:{getItem:()=>value,setItem:(k,v)=>value=v,removeItem:()=>value=null}};
 vm.runInNewContext(functionSource('capitalStorage')+";capitalStorage('setItem','150000');",scope);assert.equal(value,'150000');vm.runInNewContext("capitalStorage('removeItem');",scope);assert.equal(value,null);
});

test('actual holdings budget cannot fall back to a different target when the primary plan is invalid',()=>{
 const line=source.split('\n').find(line=>line.startsWith('ORDER_PLANNER_UI=initOrderPlanner('));assert.ok(line);
 let captured;const scope={initOrderPlanner:options=>(captured=options),DATA:{},M:String,USER_CAPITAL:100000,WEEKLY_CAPITAL_UI:null};vm.runInNewContext(line,scope);
 assert.throws(()=>captured.getTargets(),/兩週總資金/);scope.WEEKLY_CAPITAL_UI={getTargets:()=>null};assert.throws(()=>captured.getTargets(),/兩週總資金/);
 const target=[{code:'1101',name:'fixture',quantity:10}];scope.WEEKLY_CAPITAL_UI={getTargets:()=>target};assert.equal(captured.getTargets(),target);
});
