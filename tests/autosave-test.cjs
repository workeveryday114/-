const fs=require('fs'), vm=require('vm'), path=require('path');
const PLUGIN=fs.existsSync(path.join(__dirname,'client.js'))?__dirname:path.join(__dirname,'..');
const store={};
let timers=[], timerId=0;
function same(a,b){return a&&b&&a.length===b.length&&a.every((x,i)=>x===b[i])}
function load(){let src=fs.readFileSync(path.join(PLUGIN,'client.js'),'utf8');
  src=src.replace('return module.exports;}});','module.exports.Panel=Panel;return module.exports;}});');
  let exp, hooks=[], cursor=0, rerender=false, queue=[];
  const React={Component:class{},
    createElement:(t,p,...c)=>({type:t,props:p||{},children:c}),
    useState(init){const i=cursor++; if(hooks[i]===undefined) hooks[i]={v:typeof init==='function'?init():init};
      return [hooks[i].v,(n)=>{hooks[i].v=typeof n==='function'?n(hooks[i].v):n; rerender=true}]},
    useEffect(fn,deps){const i=cursor++; const h=hooks[i]||{}; if(!h.deps||!same(h.deps,deps)){h.deps=deps;hooks[i]=h;queue.push(fn)}},
    useRef(v){const i=cursor++; if(!hooks[i]) hooks[i]={v}; return {get current(){return hooks[i].v},set current(x){hooks[i].v=x}}}};
  let out=null;
  const sb={window:{__ModuleLoader__:{load:({factory})=>{exp=factory(()=>React)}}},console,
    setTimeout:(fn,ms)=>{timers.push({fn,ms,id:++timerId});return timerId},
    clearTimeout:(id)=>{timers=timers.filter(t=>t.id!==id)},
    localStorage:{getItem:k=>store[k]??null,setItem:(k,v)=>{store[k]=String(v)},removeItem:k=>{delete store[k]}},Date};
  vm.createContext(sb); vm.runInContext(src,sb);
  const api={saveVariables:function(){save.calls.push(Array.from(arguments));return Promise.resolve({ok:true,value:{project:'demo',total:4,jobs:[]}})},
    listProjects:()=>Promise.resolve({ok:true,value:[{slug:'demo',name:'demo',total:4}]}),
    getState:()=>Promise.resolve({ok:true,value:{project:'demo',name:'demo',brief:'',total:4,accepted:0,pending:4,pilot_approved:false,variables:{},jobs:[]}}),
    getMemory:()=>Promise.resolve({ok:true,value:{projectEntries:[],global:[]}})};
  const save={calls:[]};
  function render(){cursor=0;queue=[];out=exp.Panel({api,sessionId:'s'})}
  async function settle(){for(let i=0;i<20;i++){
    if(queue.length){const q=queue.splice(0);q.forEach(f=>f())}
    await new Promise(r=>setImmediate(r));
    if(!rerender)break; rerender=false; render();
  }}
  function fire(pred){const due=timers.filter(pred);timers=timers.filter(t=>!pred(t));due.forEach(t=>t.fn());return due.length}
  return {render,settle,save,timers:()=>timers,tree:()=>out,fire};
}
function findSelect(node,pred){ if(!node||typeof node!=='object')return null;
  if(node.type==='select'&&pred(node))return node;
  for(const c of node.children||[]){const r=findSelect(c,pred);if(r)return r}
  return null;}
(async()=>{
  function walk(n,f){ if(Array.isArray(n)){n.forEach(x=>walk(x,f));return;} if(!n||typeof n!=='object')return; f(n); (n.children||[]).forEach(c=>walk(c,f)); }
  function text(n){ let t=''; (function rec(x){ if(Array.isArray(x))return x.forEach(rec); if(typeof x==='string'){t+=x;return;} if(x&&x.children)rec(x.children); })(n); return t; }
  function findBtn(tree,label){ let r=null; walk(tree,n=>{ if(!r&&n.type==='button'&&text(n.children&&n.children[0]||n).includes(label)) r=n; }); return r; }
  function findSelectBy(tree,val){ let r=null; walk(tree,n=>{ if(!r&&n.type==='select'&&n.props&&n.props.value===val) r=n; }); return r; }

  let pass=true;
  const rt=load(); rt.render(); await rt.settle();
  { const labels=[]; walk(rt.tree(),n=>{ if(n.type==='button'){labels.push((n.children||[]).map(c=>typeof c==='string'?c:(c&&c.children&&c.children[0])||'?').join(''))} }); console.log('   [debug] 按钮:', labels.slice(0,10).join(' | ')||'（无）'); }
  console.log('① 打开项目、未编辑 -> saveVariables 调用:', rt.save.calls.length, rt.save.calls.length===0?'OK（不污染 project.json）':'✗');
  pass = pass && rt.save.calls.length===0;

  // 选中已有项目（等价于点“已有项目 → demo”）
  const projBtn=findBtn(rt.tree(),'demo');
  console.log('② 找到项目按钮 demo:', !!projBtn);
  projBtn.props.onClick(); await rt.settle();

  // 点“展开变量”
  const expand=findBtn(rt.tree(),'展开变量');
  console.log('③ 找到「展开变量」按钮:', !!expand);
  pass = pass && !!expand;
  expand.props.onClick(); await rt.settle();
  const sel=findSelectBy(rt.tree(),'混合');
  console.log('④ 找到性别下拉:', !!sel, '| 变量面板已渲染');
  pass = pass && !!sel;

  // 改一次性别
  sel.props.onChange({target:{value:'只女'}}); await rt.settle();
  const pendingVars=rt.timers().filter(t=>t.ms>=600).length;
  console.log('⑤ 改动后挂起的自动保存定时器:', pendingVars, pendingVars===1?'OK（防抖 700ms）':'✗');
  pass = pass && pendingVars===1;

  // 等防抖到期（只触发一次）
  rt.fire(t=>t.ms>=600); await rt.settle();
  const calls=rt.save.calls;
  console.log('⑥ 到期后 saveVariables 调用次数:', calls.length, calls.length===1?'OK（只写一次）':'✗');
  if(calls.length) console.log('   写入内容 gender =', calls[0][2].gender, '| _enabled 存在:', !!calls[0][2]._enabled);
  pass = pass && calls.length===1 && calls[0][2].gender==='只女' && !!calls[0][2]._enabled;

  // 再等等，确认不会重复写（无循环）
  await rt.settle(); rt.fire(t=>true); await rt.settle();
  console.log('⑦ 反复 settle 后调用次数:', rt.save.calls.length, rt.save.calls.length===1?'OK（无循环）':'✗ 重复写盘');
  pass = pass && rt.save.calls.length===1;

  // 草稿：localStorage 里应有目标表单
  rt.fire(t=>true); await rt.settle();
  console.log('⑧ 本地草稿键:', Object.keys(store).join(',')||'（无）', store['stimulus:draft:v1']?'OK':'✗');
  pass = pass && !!store['stimulus:draft:v1'];

  console.log(pass?'\n自动保存：全部通过':'\n自动保存：有失败');
  process.exit(pass?0:1);
})();
