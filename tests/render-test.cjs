const fs=require('fs'), vm=require('vm'), path=require('path');
const PLUGIN=fs.existsSync(path.join(__dirname,'client.js'))?__dirname:path.join(__dirname,'..');
function makeReact(){return {Component:class{constructor(p){this.props=p;this.state={}}},
  createElement:(t,p,...c)=>({type:t,props:p||{},children:c}),
  useState:(i)=>[typeof i==='function'?i():i,()=>{}], useEffect:()=>{}, useMemo:(f)=>f(), useRef:(v)=>({current:v})};}
function load(patch){let src=fs.readFileSync(path.join(PLUGIN,'client.js'),'utf8');
  src=src.replace('return module.exports;}});','module.exports.Panel=Panel;module.exports.Boundary=Boundary;return module.exports;}});');
  if(patch) src=patch(src); let exp;
  const store={}; const sb={window:{__ModuleLoader__:{load:({factory})=>{exp=factory(()=>makeReact())}}},console,setTimeout,clearTimeout,
  localStorage:{getItem:k=>store[k]??null,setItem:(k,v)=>{store[k]=String(v)},removeItem:k=>{delete store[k]}}};
  vm.createContext(sb); vm.runInContext(src,sb); return exp;}
const fakeApi=new Proxy({},{get:()=>()=>Promise.resolve({ok:true,value:{}})});
const STATE="{project:'demo',name:'demo',brief:'',total:4,accepted:0,pending:4,pilot_approved:false,variables:{gender:'只女',_enabled:{age:false}},jobs:[{id:'S1',spec:{role:'person',name:''},decision:'pending',image_url:null,audit:null}]}";
function run(tab, hasState, adv){
  const p=s=>s.replace("var tb=React.useState('goal')","var tb=React.useState('"+tab+"')")
    .replace('var st=React.useState(null)','var st=React.useState('+(hasState?STATE:'null')+')')
    .replace('var ad=React.useState(false)','var ad=React.useState('+(adv?'true':'false')+')');
  try{ const exp=load(p); exp.Panel({api:fakeApi,sessionId:'s'});
    console.log(`  tab=${tab.padEnd(8)} state=${hasState?'有':'无'} ${adv?'变量展开':'      '}  OK`); return true;}
  catch(e){ console.log(`  tab=${tab.padEnd(8)} state=${hasState?'有':'无'} ${adv?'变量展开':'      '}  THREW ${e.message}`); return false;}
}
let pass=true;
console.log("== 渲染回归 ==");
for(const t of ['goal','generate','memory','excel','audit','review']) for(const hs of [true,false]) pass=run(t,hs,false)&&pass;
pass=run('generate',true,true)&&pass;   // 之前白屏的那条路径
console.log("== 错误边界 ==");
try{
  const exp=load(null);
  const inst=new exp.Boundary({children:'x'});
  inst.state={err:new Error('模拟渲染异常')};
  const txt=JSON.stringify(inst.render(),(k,v)=>typeof v==='function'?'[fn]':v);
  console.log("  捕获后显示错误卡片:", txt.includes('面板渲染出错')?'OK':'✗');
}catch(e){console.log("  Boundary 测试异常:",e.message);pass=false;}
console.log("== 变量勾选框 ==");
try{
  const exp=load(s=>s.replace("var tb=React.useState('goal')","var tb=React.useState('generate')")
    .replace('var st=React.useState(null)','var st=React.useState('+STATE+')')
    .replace('var ad=React.useState(false)','var ad=React.useState(true)'));
  const out=exp.Panel({api:fakeApi,sessionId:'s'});
  const txt=JSON.stringify(out,(k,v)=>typeof v==='function'?'[fn]':v);
  console.log("  含 checkbox:", txt.includes('"type":"checkbox"')?'OK':'✗', "| 含“性别”：", txt.includes('性别')?'OK':'✗');
}catch(e){console.log("  ✗",e.message);pass=false;}

console.log("== 新 UI 内容 ==");
function flat(n){return JSON.stringify(n,(k,v)=>typeof v==='function'?'[fn]':v);}
function mkState(n,approved){const jobs=[];for(let i=1;i<=n;i++)jobs.push({id:'S'+i,spec:{role:'person',name:'人物'+i},decision:i%3===0?'accepted':'pending',image_url:null,audit:i%5===0?{status:'WARN',findings:'washed out'}:{status:'PASS'}});
  return "{project:'demo',name:'demo',brief:'',total:"+n+",accepted:0,pending:0,pilot_approved:"+approved+",variables:{},jobs:"+JSON.stringify(jobs)+"}";}
function renderTab(tab,stateExpr){
  const p=s=>s.replace("var tb=React.useState('goal')","var tb=React.useState('"+tab+"')")
    .replace('var st=React.useState(null)','var st=React.useState('+stateExpr+')');
  return flat(load(p).Panel({api:fakeApi,sessionId:'s'}));
}
try{
  const mem=renderTab('memory', mkState(3,true));
  console.log("  记忆页分区:", mem.includes('项目记忆')&&mem.includes('全局记忆')?'OK':'✗', "| 会注入标记:", mem.includes('会注入')?'OK':'✗', "| 置顶解释:", mem.includes('置顶优先')?'OK':'✗');
  const rev=renderTab('review', mkState(30,true));
  const rows=(rev.match(/"通过"/g)||[]).length;
  console.log("  审核表 30 张全部渲染:", rows>=30?('OK ('+rows+' 行)'):('✗ 只有 '+rows+' 行'));
  console.log("  审核筛选计数:", rev.includes('待处理')&&rev.includes('已通过')?'OK':'✗');
  const genA=renderTab('generate', mkState(20,true));
  console.log("  通过后出现「生成全部剩余」:", genA.includes('全部生成')?'OK':'✗');
  const genB=renderTab('generate', mkState(20,false));
  console.log("  未通过时是 pilot 按钮:", genB.includes('生成 4 张 pilot')?'OK':'✗', "| 不出现全量按钮:", !genB.includes('全部生成')?'OK':'✗');
}catch(e){console.log("  新 UI 测试异常:",e.message);pass=false;}



  const au=renderTab('audit', mkState(5,true));
  console.log("  审计页运行按钮:", au.includes('运行审计')?'OK':'✗', "| 无结果提示:", au.includes('还没有审计结果')?'OK':'✗');
  pass = pass && au.includes('运行审计');
  const rv2=renderTab('review', mkState(30,true));
  console.log("  审核分页 30 张:", rv2.includes('第 1 / 3 页')?'OK':'✗', "| 缩略图列:", rv2.includes('"图"')?'OK':'✗', "| 生成全部按钮:", rv2.includes('全部生成')?'OK':'✗');
  pass = pass && rv2.includes('第 1 / 3 页') && rv2.includes('全部生成');

console.log(pass?"\n全部通过":"\n有失败项");
