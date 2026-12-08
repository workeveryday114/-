const fs=require('fs'), vm=require('vm'), path=require('path');
const PLUGIN=fs.existsSync(path.join(__dirname,'client.js'))?__dirname:path.join(__dirname,'..');
const store={}; let timers=[], tid=0;
function same(a,b){return a&&b&&a.length===b.length&&a.every((x,i)=>x===b[i])}
function runtime(){
  let src=fs.readFileSync(path.join(PLUGIN,'client.js'),'utf8');
  src=src.replace('return module.exports;}});','module.exports.Panel=Panel;return module.exports;}});');
  let exp,cursor=0,rerender=false,queue=[],out=null; const hooks=[];
  const React={Component:class{},createElement:(t,p,...c)=>({type:t,props:p||{},children:c}),
    useState(i){const k=cursor++;if(hooks[k]===undefined)hooks[k]={v:typeof i==='function'?i():i};return [hooks[k].v,(n)=>{hooks[k].v=typeof n==='function'?n(hooks[k].v):n;rerender=true}]},
    useEffect(f,d){const k=cursor++;const h=hooks[k]||{};if(!h.deps||!same(h.deps,d)){h.deps=d;hooks[k]=h;queue.push(f)}},
    useRef(v){const k=cursor++;if(!hooks[k])hooks[k]={v};return {get current(){return hooks[k].v},set current(x){hooks[k].v=x}}}};
  const sb={window:{__ModuleLoader__:{load:({factory})=>{exp=factory(()=>React)}}},console,Date,
    setTimeout:(fn,ms)=>{timers.push({fn,ms,id:++tid});return tid},clearTimeout:id=>{timers=timers.filter(t=>t.id!==id)},
    localStorage:{getItem:k=>store[k]??null,setItem:(k,v)=>{store[k]=String(v)},removeItem:k=>{delete store[k]}}};
  vm.createContext(sb); vm.runInContext(src,sb);
  const jobs=[{id:'S1',spec:{role:'person',name:'甲'},decision:'pending',image_url:null,audit:null},
              {id:'S2',spec:{role:'scene',name:''},decision:'pending',image_url:null,audit:null},
              {id:'S3',spec:{role:'object',name:''},decision:'pending',image_url:'/x/S3.png',audit:null}];
  const calls=[];
  const api={listProjects:()=>Promise.resolve({ok:true,value:[{slug:'demo',name:'demo',total:3,pilot_approved:true},{slug:'old-exp',name:'旧实验',total:8,sample:true}]}),
    getState:()=>Promise.resolve({ok:true,value:{project:'demo',name:'demo',brief:'',dir:'/proj/images',total:3,accepted:0,pending:2,pilot_approved:true,variables:{},jobs}}),
    getMemory:()=>Promise.resolve({ok:true,value:{projectEntries:[],global:[],context:[]}}),
    saveVariables:()=>Promise.resolve({ok:true,value:{project:'demo',total:3,jobs}}),
    generate:(sid,p,ids)=>Promise.resolve({ok:true,value:{dir:'/proj/项目/outputs',results:ids.map(id=>({id,ok:true,file:'/proj/项目/outputs/'+id+'.png'})),state:{}}})};
  function render(){cursor=0;queue=[];out=exp.Panel({api,sessionId:'s'})}
  async function settle(){for(let i=0;i<40;i++){if(queue.length){const q=queue.splice(0);q.forEach(f=>f())}await new Promise(r=>setImmediate(r));if(!rerender)break;rerender=false;render()}}
  return {render,settle,api,tree:()=>out,calls};
}
function walk(n,f){if(Array.isArray(n)){n.forEach(x=>walk(x,f));return}if(!n||typeof n!=='object')return;f(n);(n.children||[]).forEach(c=>walk(c,f))}
function text(n){let t='';(function rec(x){if(Array.isArray(x))return x.forEach(rec);if(typeof x==='string'){t+=x;return}if(x&&x.children)rec(x.children)})(n);return t}
function findBtn(tree,label){let r=null;walk(tree,n=>{if(!r&&n.type==='button'&&text(n).includes(label))r=n});return r}
(async()=>{
  let pass=true;
  const rt=runtime(); rt.render(); await rt.settle();
  // 已有项目列表
  const body2=JSON.stringify(rt.tree(),(k,v)=>typeof v==='function'?'[fn]':v);
  console.log('① 项目列表显示张数:', body2.includes('3 张')?'OK':'✗', '| 已通过标记:', body2.includes('已通过')?'OK':'✗', '| 样例标记:', body2.includes('样例')?'OK':'✗', '| 删除按钮:', body2.includes('删除')?'OK':'✗');
  pass = pass && body2.includes('3 张') && body2.includes('删除') && body2.includes('样例');
  // 点删除 → 出现“确认删除/取消”，不应直接删
  const delBtn=findBtn(rt.tree(),'删除');
  if(delBtn){ delBtn.props.onClick(); await rt.settle();
    const b3=JSON.stringify(rt.tree(),(k,v)=>typeof v==='function'?'[fn]':v);
    console.log('② 删除是两步确认:', b3.includes('确认删除')&&b3.includes('取消')?'OK':'✗');
    pass = pass && b3.includes('确认删除');
  }
  // 选中项目
  findBtn(rt.tree(),'demo').props.onClick(); await rt.settle();
  const genAll=findBtn(rt.tree(),'全部生成');
  console.log('③ 通过 pilot 后出现「全部生成」:', !!genAll);
  pass = pass && !!genAll;
  genAll.props.onClick(); await rt.settle();
  const body=JSON.stringify(rt.tree(),(k,v)=>typeof v==='function'?'[fn]':v);
  console.log('④ 显示输出目录:', body.includes('/proj/项目/outputs')?'OK':'✗');
  console.log('⑤ 显示文件名:', body.includes('S1.png')&&body.includes('S2.png')?'OK':'✗');
  console.log('⑥ 显示示例完整路径:', body.includes('/proj/项目/outputs/S1.png')?'OK':'✗');
  pass = pass && body.includes('/proj/项目/outputs') && body.includes('S1.png');
  // 环境自检卡片
  const hasEnv=JSON.stringify(rt.tree(),(k,v)=>typeof v==='function'?'[fn]':v);
  console.log('⑦ 生成页有「环境自检」:', hasEnv.includes('环境自检')?'OK':'✗', '| 有检测按钮:', hasEnv.includes('检测 python')?'OK':'✗', '| 有「只跑一批」:', hasEnv.includes('只跑一批')?'OK':'✗');
  pass = pass && hasEnv.includes('环境自检') && hasEnv.includes('只跑一批');
  // 附录框
  findBtn(rt.tree(),'Excel（可选）').props.onClick(); await rt.settle();
  const hasApx=JSON.stringify(rt.tree(),(k,v)=>typeof v==='function'?'[fn]':v).includes('附录 / 备注');
  console.log('⑧ Excel 页有「附录 / 备注」输入框:', hasApx?'OK':'✗');
  pass = pass && hasApx;
  console.log(pass?'\n产物路径 + 附录：全部通过':'\n有失败项');
  process.exit(pass?0:1);
})();
