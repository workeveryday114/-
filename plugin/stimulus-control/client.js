window.__ModuleLoader__.load({id:'dsh-stimulus-control',factory(require){
var React=require('react'); var h=React.createElement; var ID='dsh-stimulus-control';
var methods={
 listProjects:[['sessionId','string']],
 getMemory:[['sessionId','string'],['project','string']],
 remember:[['sessionId','string'],['project','string'],['scope','string'],['text','string'],['kind','string']],
 forget:[['sessionId','string'],['project','string'],['scope','string'],['id','string']],
 pinMemory:[['sessionId','string'],['project','string'],['scope','string'],['id','string'],['pinned','boolean']],
 exportManifest:[['sessionId','string'],['project','string']],
 exportMemory:[['sessionId','string'],['project','string']],
 importMemory:[['sessionId','string'],['project','string'],['data','json']],
 createProject:[['sessionId','string'],['name','string'],['brief','string'],['count','number'],['roles','json'],['style','string'],['shotList','string']],
 getState:[['sessionId','string'],['project','string']],
 saveVariables:[['sessionId','string'],['project','string'],['variables','json']],
 approvePilot:[['sessionId','string'],['project','string']],
 decide:[['sessionId','string'],['project','string'],['id','string'],['decision','string'],['reason','string']],
 importExcel:[['sessionId','string'],['filename','string'],['base64','string']],
 createProjectFromExcel:[['sessionId','string'],['name','string'],['brief','string'],['uploadId','string'],['mapping','json'],['sheet','string']],
 audit:[['sessionId','string'],['project','string']],
 setReference:[['sessionId','string'],['project','string'],['filename','string'],['base64','string']],
 generateReference:[['sessionId','string'],['project','string'],['role','string'],['prompt','string'],['count','number']],
 useBuiltinReference:[['sessionId','string'],['project','string']],
 getImage:[['sessionId','string'],['project','string'],['id','string']],
 setProvider:[['sessionId','string'],['baseUrl','string'],['model','string'],['apiKey','string']],
 testProvider:[['sessionId','string'],['baseUrl','string'],['model','string'],['apiKey','string']],
 generate:[['sessionId','string'],['project','string'],['ids','json']],
 deleteProject:[['sessionId','string'],['project','string']],
 checkEnv:[['sessionId','string']]
};
var codec=t=>({mode:'strict',typeSymbol:t==='string'?'string':'unknown',create:()=>({parse:v=>v})});
var invocations=Object.keys(methods).map(function(m){return {id:ID+'#stimulus/'+m,service:'stimulus',namespace:'stimulus',method:m,invocation:{kind:'direct'},parameters:methods[m].map(function(p){return {name:p[0],wire:p[0],source:'json',codec:codec(p[1])}}),result:codec('json')}});
var manifest={package:ID,descriptors:invocations};
var css={padding:14,fontFamily:'var(--dsh-font, system-ui)',fontSize:13,height:'100%',overflow:'auto'};
var card={border:'1px solid var(--dsh-border,#ddd)',borderRadius:10,padding:12,marginBottom:10,background:'var(--dsh-surface,#fff)'};
var btn={padding:'6px 9px',borderRadius:6,border:'1px solid #bbb',background:'#fff',cursor:'pointer',marginRight:6};
function Title(){return h('span',null,'刺激控制台')}
class Boundary extends React.Component{
 constructor(p){super(p);this.state={err:null}}
 static getDerivedStateFromError(e){return {err:e}}
 render(){if(this.state.err)return h('div',{style:{padding:14,fontSize:12,color:'#b03a2c',lineHeight:1.6}},
  h('b',null,'面板渲染出错（已拦截，没有白屏）'),
  h('div',{style:{marginTop:6,color:'#444',fontFamily:'monospace',fontSize:11}},String((this.state.err&&this.state.err.message)||this.state.err)),
  h('div',{style:{marginTop:8,color:'#777',fontSize:11}},'刷新页面可重试；把这段消息发我即可定位。'));
  return this.props.children}}
function Guarded(props){return h(Boundary,null,h(Panel,props))}
function friendly(e){var s=String((e&&e.message)||e);if(/404|transport failure/i.test(s))return 'Host 端没有挂上 /api/stimulus（HTTP 404）。请重启 DSH web，确认终端没有 [stimulus] typert register failed；当前消息：'+s;return s}
function getVal(x,setMsg){if(x&&x.ok===true)return x.value;setMsg(String((x&&x.error&&(x.error.message||x.error))||x||'调用失败'));return null}
function Img(props){var api=props.api,sessionId=props.sessionId,project=props.project,id=props.id,style=props.style;var s=React.useState(null),img=s[0],setImg=s[1];React.useEffect(function(){var dead=false;api.getImage(sessionId,project,id).then(function(x){var v=getVal(x,function(){});if(!dead&&v)setImg(v)}).catch(function(){});return function(){dead=true}},[sessionId,project,id]);return img?h('img',{src:img,style:style}):h('div',{style:{height:64,display:'flex',alignItems:'center',justifyContent:'center',color:'#999',fontSize:11}},'…')}
function selectRow(key,label,options,obj,setObj,enabled,setEnabled){
 var on=(!enabled)||enabled[key]!==false;
 return h('label',{key:key,style:{fontSize:11,display:'block',opacity:on?1:0.55,marginBottom:4}},
  h('input',{type:'checkbox',checked:on,onChange:function(e){var n=Object.assign({},enabled||{});n[key]=e.target.checked;if(setEnabled)setEnabled(n)}}),
  ' '+label+'：',
  h('select',{value:obj[key],disabled:!on,onChange:function(e){var n=Object.assign({},obj);n[key]=e.target.value;setObj(n)},style:{width:'100%',padding:4,marginTop:2}},
   options.map(function(x){return h('option',{key:x,value:x},x)})));
}
var sel=selectRow;
function Panel(props){
 var api=props.api,sessionId=props.sessionId;
 var ps=React.useState([]),projects=ps[0],setProjects=ps[1];
 var pr=React.useState(''),project=pr[0],setProject=pr[1];
 var st=React.useState(null),state=st[0],setState=st[1];
 var tb=React.useState('goal'),tab=tb[0],setTab=tb[1];
 var mt=React.useState(''),msg=mt[0],setMsg=mt[1];
 var nm=React.useState(''),name=nm[0],setName=nm[1];
 var bf=React.useState(''),brief=bf[0],setBrief=bf[1];
 var ct=React.useState(4),count=ct[0],setCount=ct[1];
 var sl=React.useState(''),shots=sl[0],setShots=sl[1];
 var rl=React.useState(['person','scene','object']),roles=rl[0],setRoles=rl[1];
 var sty=React.useState('黑白铅笔线稿，纯白背景，平静表情'),style=sty[0],setStyle=sty[1];
 var ex=React.useState(null),excel=ex[0],setExcel=ex[1];
 var mp=React.useState({}),mapping=mp[0],setMapping=mp[1];
 var sh=React.useState(''),sheet=sh[0],setSheet=sh[1];
 var ky=React.useState(''),key=ky[0],setKey=ky[1];
 var bs=React.useState('https://open.bohrium.com/openapi/model-gateway/v1'),base=bs[0],setBase=bs[1];
 var md=React.useState('Doubao-Seedream-5.0-Pro'),model=md[0],setModel=md[1];
 var ad=React.useState(false),advanced=ad[0],setAdvanced=ad[1];
 var en=React.useState({gender:true,age:true,ethnicity:true,face:true,glasses:true,hair:true,clothing:true,expression:true,scene:true,object:true,style:true,background:true,contrast:true,aspect:true,badge:true,pilot:true}),enabled=en[0],setEnabled=en[1];
 var vv=React.useState({gender:'混合',age:'青年',ethnicity:'规则',face:'混合',glasses:'一半',hair:'混合',clothing:'混合',expression:'平静',scene:'强',object:'≥18%',style:'黑白铅笔',background:'纯白',contrast:'gamma2.0',aspect:'1:1',badge:'观众右侧',pilot:4}),vars=vv[0],setVars=vv[1];
 var asm=React.useState(''),autoStatus=asm[0],setAutoStatus=asm[1];
 var baseline=React.useRef('');
 var edited=React.useRef(false);
 function setVarsDirty(n){edited.current=true;setVars(n)}
 function setEnabledDirty(n){edited.current=true;setEnabled(n)}
 var DRAFT_KEY='stimulus:draft:v1', PROV_KEY='stimulus:provider:v1';
 var rf=React.useState(''),refMsg=rf[0],setRefMsg=rf[1];
 var mm=React.useState(null),mem=mm[0],setMem=mm[1];
 var mtx=React.useState(''),memText=mtx[0],setMemText=mtx[1];
 var mk=React.useState('constraint'),memKind=mk[0],setMemKind=mk[1];
 var pd=React.useState(''),pendingDel=pd[0],setPendingDel=pd[1];
 var rf2=React.useState('all'),revFilter=rf2[0],setRevFilter=rf2[1];
 var rr2=React.useState(''),revReason=rr2[0],setRevReason=rr2[1];
 var gg=React.useState({running:false,total:0,done:0,fail:0,label:''}),gen=gg[0],setGen=gg[1];
 var stopRef=React.useRef(false);
 var resume=React.useRef('');
 var lr=React.useState(null),lastRun=lr[0],setLastRun=lr[1];
 var ap=React.useState(''),appendix=ap[0],setAppendix=ap[1];
 var ev=React.useState(null),envInfo=ev[0],setEnvInfo=ev[1];
 var au=React.useState(false),auditing=au[0],setAuditing=au[1];
 var ar=React.useState(null),auditRes=ar[0],setAuditRes=ar[1];
 var pg=React.useState(0),page=pg[0],setPage=pg[1];
 var bs2=React.useState(8),batch=bs2[0],setBatch=bs2[1];
 var ms=React.useState('project'),memScope=ms[0],setMemScope=ms[1];
 var rr=React.useState('person'),refRole=rr[0],setRefRole=rr[1];
 var rp=React.useState('黑白铅笔线稿，清新治愈，纯白背景，平静表情，无文字无水印'),refPrompt=rp[0],setRefPrompt=rp[1];
 function copyText(t){try{if(navigator&&navigator.clipboard)navigator.clipboard.writeText(String(t||''));setMsg('已复制：'+t)}catch(e){setMsg('复制失败，请手动选中路径')}}
 function appendixBox(){
  return h('div',{key:'apx',style:{marginTop:8,paddingTop:6,borderTop:'1px dashed #e6e2d8'}},
   h('label',{style:{display:'block',fontSize:11,color:'#555',marginBottom:2}},'附录 / 备注（可选，随项目保存）'),
   h('textarea',{value:appendix,onChange:function(e){setAppendix(e.target.value)},placeholder:'例如：本表是 implicit consequentiality，96 行，desc 列是完整句子；第 3 行需人工改。',style:{width:'100%',minHeight:54,padding:5,fontSize:11}}));
 }
 function loadProjects(){api.listProjects(sessionId).then(function(x){var v=getVal(x,setMsg);if(v){setProjects(v);}})}
 function load(){if(!project)return;api.getState(sessionId,project).then(function(x){var v=getVal(x,setMsg);if(v){setState(v);
  var sv=v.variables||{}; if(sv._appendix!=null)setAppendix(String(sv._appendix)); if(sv._enabled)setEnabled(Object.assign({},enabled,sv._enabled));
  var nv={}; Object.keys(vars).forEach(function(k){if(sv[k]!=null)nv[k]=sv[k]}); if(Object.keys(nv).length)setVars(Object.assign({},vars,nv)); baseline.current=JSON.stringify({v:Object.assign({},vars,nv),e:Object.assign({},enabled,sv._enabled||{})});edited.current=false;}});api.getMemory(sessionId,project).then(function(x){var v=getVal(x,function(){});if(v)setMem(v)}).catch(function(){})}
 function remember(){if(!memText.trim()){setMsg('记忆内容不能为空');return}api.remember(sessionId,project,memScope,memText,memKind).then(function(x){var v=getVal(x,setMsg);if(v){setMem(v.memory);setMemText('');setMsg('已写入记忆')}}).catch(function(e){setMsg(friendly(e))})}
 function forget(scope,id){api.forget(sessionId,project,scope,id).then(function(x){var v=getVal(x,setMsg);if(v)setMem(v)}).catch(function(e){setMsg(friendly(e))})}
 function exportManifest(){api.exportManifest(sessionId,project).then(function(x){var v=getVal(x,setMsg);if(!v)return;var a=document.createElement('a');a.href='data:application/json;charset=utf-8,'+encodeURIComponent(JSON.stringify(v,null,2));a.download=(project||'stimulus')+'-manifest.json';a.click()}).catch(function(e){setMsg(friendly(e))})}
 function exportMem(){api.exportMemory(sessionId,project).then(function(x){var v=getVal(x,setMsg);if(!v)return;var a=document.createElement('a');a.href='data:application/json;charset=utf-8,'+encodeURIComponent(JSON.stringify(v,null,2));a.download='stimulus-memory.json';a.click()}).catch(function(e){setMsg(friendly(e))})}
 function importMem(f){if(!f)return;var r=new FileReader();r.onload=function(){try{var d=JSON.parse(String(r.result));api.importMemory(sessionId,project,d).then(function(x){var v=getVal(x,setMsg);if(v)setMem(v);setMsg('记忆已导入')}).catch(function(e){setMsg(friendly(e))})}catch(e){setMsg('JSON 解析失败：'+e.message)}};r.readAsText(f)}
 function pin(scope,id,p){api.pinMemory(sessionId,project,scope,id,p).then(function(x){var v=getVal(x,setMsg);if(v)setMem(v)}).catch(function(e){setMsg(friendly(e))})}
 React.useEffect(loadProjects,[sessionId]); React.useEffect(load,[project]);
 // 启动时恢复本地草稿（目标说明/分镜/风格/张数/角色/API 地址，不含 key）
 React.useEffect(function(){try{var d=JSON.parse(localStorage.getItem(DRAFT_KEY)||'null');if(d){if(d.name)setName(d.name);if(d.brief)setBrief(d.brief);if(d.count)setCount(d.count);if(d.roles&&d.roles.length)setRoles(d.roles);if(d.shots)setShots(d.shots);if(d.style)setStyle(d.style);if(d.appendix)setAppendix(d.appendix);setAutoStatus('已恢复本地草稿')}
  var pv=JSON.parse(localStorage.getItem(PROV_KEY)||'null');if(pv){if(pv.baseUrl)setBase(pv.baseUrl);if(pv.model)setModel(pv.model)}}catch(e){}},[]);
 // 表单改动自动存草稿（不碰 API key）
 React.useEffect(function(){var t=setTimeout(function(){try{localStorage.setItem(DRAFT_KEY,JSON.stringify({name:name,brief:brief,count:count,roles:roles,shots:shots,style:style,appendix:appendix}));localStorage.setItem(PROV_KEY,JSON.stringify({baseUrl:base,model:model}));if(name||brief)setAutoStatus('草稿已自动保存')}catch(e){}},500);return function(){clearTimeout(t)}},[name,brief,count,shots,style,appendix,JSON.stringify(roles)]);
 // 附录备注自动保存（已有项目时，700ms 防抖）
 React.useEffect(function(){if(!project)return;var cur=(state&&state.variables&&state.variables._appendix)||'';if(appendix===cur)return;
  var t=setTimeout(function(){api.saveVariables(sessionId,project,{_appendix:appendix}).then(function(x){var v=getVal(x,function(){});if(v)setState(v)}).catch(function(){})},700);
  return function(){clearTimeout(t)}},[appendix,project]);
 // 变量改动自动保存到 Host（防抖 700ms；与基线一致时不写）
 React.useEffect(function(){if(!project||!edited.current)return;var snap=JSON.stringify({v:vars,e:enabled});if(snap===baseline.current)return;
  var t=setTimeout(function(){api.saveVariables(sessionId,project,Object.assign({},vars,{_enabled:enabled})).then(function(x){var v=getVal(x,function(){});
   if(v){baseline.current=snap;setAutoStatus('变量已自动保存 '+new Date().toLocaleTimeString('zh-CN',{hour12:false}));if(v.project===project)setState(v)}}).catch(function(e){setAutoStatus('自动保存失败：'+String((e&&e.message)||e))})},700);
  return function(){clearTimeout(t)}},[JSON.stringify(vars),JSON.stringify(enabled),project,sessionId]);
 function delProject(slug){
  setPendingDel('');
  api.deleteProject(sessionId,slug).then(function(x){
   var v=getVal(x,setMsg); if(!v) return;
   setMsg('已删除项目 '+v.name+'（'+v.files+' 个文件）');
   if(project===slug){setProject('');setState(null)}
   loadProjects();
  }).catch(function(e){setMsg(friendly(e))});
 }
 function useProject(p){setProject(p);setTab('generate');setMsg('')}
 function create(){if(!brief.trim()){setMsg('“目标说明”是必填：用一段话说明图片要做什么、给谁看、多少张。');return}api.createProject(sessionId,name,brief,count,roles,style,shots).then(function(x){var v=getVal(x,setMsg);if(!v)return;setProjects(projects.concat([{slug:v.project,name:v.name}]));setProject(v.project);setState(v);setTab('generate');setMsg('项目已创建：'+v.name);try{localStorage.removeItem(DRAFT_KEY)}catch(e){}if(appendix)api.saveVariables(sessionId,v.project,{_appendix:appendix}).catch(function(){});baseline.current=JSON.stringify({v:vars,e:enabled})}).catch(function(e){setMsg(friendly(e))})}
 function guessMapping(cols){var g={};var lower=cols.map(function(c){return String(c).toLowerCase()});function find(re){var i=lower.findIndex(function(x){return re.test(x)});return i>=0?cols[i]:''}g.id=find(/(^id$|item.?id|编号)/i);g.item=find(/(^item$|trial|题)/i);g.role=find(/(role|类型|角色)/i);g.name=find(/(name|姓名|名字|np1)/i);g.desc=find(/(desc|description|说明|文本|sentence|句子)/i);g.image=find(/(image|图片|file)/i);return g}
 function chooseSheet(name){setSheet(name);var t=excel&&excel.tables&&excel.tables[name];if(t)setMapping(guessMapping(t.columns||[]))}
 function createFromExcel(){if(!brief.trim()){setMsg('“目标说明”是必填：先写清楚要做什么。');return}if(!excel||!excel.uploadId){setMsg('请先上传 Excel');return}api.createProjectFromExcel(sessionId,name,brief,excel.uploadId,mapping,sheet).then(function(x){var v=getVal(x,setMsg);if(!v)return;setProjects(projects.concat([{slug:v.project,name:v.name}]));setProject(v.project);setState(v);setTab('generate');setMsg('已从 Excel 创建项目：'+v.name+'（'+v.total+' 行）');if(appendix)api.saveVariables(sessionId,v.project,{_appendix:appendix}).catch(function(){});}).catch(function(e){setMsg(friendly(e))})}
 function upload(f){if(!f)return;var r=new FileReader();r.onload=function(){api.importExcel(sessionId,f.name,String(r.result)).then(function(x){var v=getVal(x,setMsg);if(v){var first=v.sheet||(v.sheets||[])[0]||'';setExcel(v);setSheet(first);setMapping(guessMapping((v.tables&&v.tables[first]&&v.tables[first].columns)||v.columns||[]));setMsg('Excel 已读取：'+(v.sheets||[]).length+' 个工作表（可选）')}}).catch(function(e){setMsg(friendly(e))})};r.readAsDataURL(f)}
 function saveVars(){api.saveVariables(sessionId,project,Object.assign({},vars,{_enabled:enabled})).then(function(x){var v=getVal(x,setMsg);if(v)setState(v);setMsg('变量已保存')}).catch(function(e){setMsg(friendly(e))})}
 function testUrl(){api.testProvider(sessionId,base,model,key).then(function(x){var v=getVal(x,setMsg);if(v)setMsg((v.reachable?'可达：':'格式有效：')+v.endpoint+' · '+v.note)}).catch(function(e){setMsg(friendly(e))})}
 function saveProvider(){api.setProvider(sessionId,base,model,key).then(function(x){if(getVal(x,setMsg)!==null)setMsg('API 已接入；key 只在 Host 内存')}).catch(function(e){setMsg(friendly(e))})}
 function genRef(){api.generateReference(sessionId,project,refRole,refPrompt,1).then(function(x){var v=getVal(x,setMsg);if(v)setRefMsg('已生成模范图：'+(v.results||[]).map(function(r){return r.file+(r.ok?'':'('+r.error+')')}).join(', '))}).catch(function(e){setMsg(friendly(e))})}
 function useBuiltin(){api.useBuiltinReference(sessionId,project).then(function(x){var v=getVal(x,setMsg);if(v)setRefMsg('内置模范图：'+(v.files||[]).join(', '))}).catch(function(e){setMsg(friendly(e))})}
 function runAudit(){ if(auditing) return; setAuditing(true); setMsg('审计中：本地逐张计算，0 token');
  api.audit(sessionId,project).then(function(x){ var v=getVal(x,setMsg); if(v){ var c=v.counts||{};
    setAuditRes({counts:c,rows:v.rows||[],at:new Date().toLocaleTimeString('zh-CN',{hour12:false})});
    setMsg('审计完成：PASS '+(c.PASS!=null?c.PASS:0)+' / WARN '+(c.WARN!=null?c.WARN:0)); load(); }
  }).catch(function(e){ setMsg(friendly(e)) }).then(function(){ setAuditing(false) });
 }
 function audit(){ runAudit(); setTab('audit'); }
 function approve(){api.approvePilot(sessionId,project).then(function(x){var v=getVal(x,setMsg);if(v)setState(v);setMsg('pilot 已通过')}).catch(function(e){setMsg(friendly(e))})}
 function decide(id,d,reason){api.decide(sessionId,project,id,d,reason||'').then(function(x){var v=getVal(x,setMsg);if(v)setState(v)}).catch(function(e){setMsg(friendly(e))})}
 var jobs=(state&&Array.isArray(state.jobs))?state.jobs:[];
 function missingIds(){return jobs.filter(function(j){return !j.image_url}).map(function(j){return j.id})}
 async function runGen(ids,label,chunk){
  var cs=Math.max(1,Math.min(32,Number(chunk)||8)); stopRef.current=false; var total=ids.length,done=0,fail=0,written=[],failed=[],runDir='';
  setGen({running:true,total:total,done:0,fail:0,label:label}); setMsg(label+'：开始，共 '+total+' 张');
  for(var i=0;i<ids.length;i+=cs){
   if(stopRef.current){setMsg('已停止：'+label+' 生成 '+done+' 张');break}
   var part=ids.slice(i,i+cs), v=null;
   try{ v=getVal(await api.generate(sessionId,project,part),setMsg) }catch(e){ setMsg(friendly(e)); break }
   if(!v) break;
   if(v.dir) runDir=v.dir;
   (v.results||[]).forEach(function(r){ if(r.ok){done++;written.push({id:r.id,file:r.file||''})} else {fail++;failed.push({id:r.id,error:r.error||''})} });
   setGen({running:true,total:total,done:done,fail:fail,label:label});
   if(fail>=20){setMsg('连续失败过多，已停止（成功 '+done+' / 失败 '+fail+'）');break}
  }
  setGen({running:false,total:total,done:done,fail:fail,label:label});
  if(ids.length) resume.current=ids[ids.length-1];
  if(written.length||failed.length) setLastRun({label:label,dir:runDir,files:written,errors:failed,at:new Date().toLocaleTimeString('zh-CN',{hour12:false})});
  if(!stopRef.current) setMsg(label+'完成：成功 '+done+' 张，失败 '+fail+' 张'+(runDir?' · 写入 '+runDir:''));
  load();
 }
 function generate(){ return runGen(missingIds().slice(0,4),'pilot',4) }
 function generateNext(){
  var all=jobs.map(function(j){return j.id}); var start=0;
  if(resume.current){ var i=all.indexOf(resume.current); if(i>=0) start=i+1; }
  var pick=[];
  for(var k=start;k<jobs.length&&pick.length<8;k++){ if(!jobs[k].image_url) pick.push(jobs[k].id) }
  if(!pick.length){ for(var k2=0;k2<jobs.length&&pick.length<8;k2++){ if(!jobs[k2].image_url) pick.push(jobs[k2].id) } }
  if(!pick.length){ setMsg('已经没有待生成的图了'); return }
  return runGen(pick,'下一批',batch);
 }
 function generateAll(){ return runGen(missingIds(),'生成全部',batch) }
 var etable=excel?((excel.tables&&excel.tables[sheet])||excel):null;
 var sections=[];
 sections.push(h('h3',{key:'h',style:{margin:'0 0 3px'}},'刺激控制台'));
 sections.push(h('div',{key:'sub',style:{color:'#777',fontSize:11,marginBottom:8}},'目标确认 → 图片生成；Excel 可选，说明文字必填'+(autoStatus?h('span',{style:{color:'#2b6a4d',marginLeft:6}},'· '+autoStatus):null)));
 sections.push(h('div',{key:'tabs',style:{marginBottom:8}}, ['goal','generate','memory','excel','audit','review'].map(function(t){return h('button',{key:t,style:Object.assign({},btn,tab===t?{background:'#25584c',color:'#fff'}:{}),onClick:function(){setTab(t)}},t==='goal'?'目标':t==='generate'?'生成 / Pilot':t==='memory'?'全局记忆':t==='excel'?'Excel（可选）':t==='audit'?'灰度审计':'审核表')})));
 if(msg)sections.push(h('div',{key:'msg',style:{padding:6,background:'#f6f3e9',borderRadius:6,marginBottom:8,fontSize:11}},msg));
 if(tab==='goal'){
  sections.push(h('div',{key:'goal',style:card},h('b',null,'第 1 步：目标确认'),
   h('div',{style:{color:'#777',fontSize:11,margin:'4px 0'}},'如果已有项目，直接选择；没有就写一段说明，Excel 不是必需的。'),
   projects.length?h('div',{style:{margin:'8px 0'}},
     h('div',{style:{fontSize:11,color:'#777',marginBottom:4}},'已有项目（点名称打开；删除会连同该项目的图片一起删掉）'),
     projects.map(function(p){
      var active=p.slug===project;
      return h('div',{key:p.slug,style:{display:'flex',alignItems:'center',gap:6,padding:'5px 6px',border:'1px solid '+(active?'#bcd6c9':'#e6e2d8'),borderRadius:6,marginBottom:4,background:active?'#f2f8f4':'#fff'}},
       h('button',{style:{border:'none',background:'transparent',padding:'2px 2px',fontSize:12,fontWeight:600,color:'#25584c',cursor:'pointer',flex:1,textAlign:'left',overflow:'hidden',textOverflow:'ellipsis',whiteSpace:'nowrap'},title:p.slug+'·'+(p.brief||''),onClick:function(){useProject(p.slug)}},p.name),
       h('span',{style:{fontSize:10,color:'#8a857c',whiteSpace:'nowrap'}},(p.total||0)+' 张'),
       p.pilot_approved?h('span',{style:{fontSize:9,color:'#2b6a4d',border:'1px solid #cfe0d6',borderRadius:3,padding:'0 3px',whiteSpace:'nowrap'}},'已通过'):null,
       p.sample?h('span',{style:{fontSize:9,color:'#8a857c',border:'1px solid #e6e2d8',borderRadius:3,padding:'0 3px'}},'样例'):null,
       pendingDel==='proj:'+p.slug
        ? h('span',{style:{display:'flex',gap:3}},
           h('button',{style:Object.assign({},btn,{padding:'2px 6px',background:'#b03a2c',color:'#fff',borderColor:'#b03a2c'}),onClick:function(){delProject(p.slug)}},'确认删除'),
           h('button',{style:Object.assign({},btn,{padding:'2px 6px'}),onClick:function(){setPendingDel('')}},'取消'))
        : h('button',{style:Object.assign({},btn,{padding:'2px 6px',color:'#999'}),onClick:function(){setPendingDel('proj:'+p.slug)}},'删除'));
     })):h('div',{style:{fontSize:11,color:'#aaa'}},'还没有项目，填下面的目标说明新建一个'),
    
   h('label',{style:{display:'block',fontSize:11,marginTop:6}},'项目名'),h('input',{value:name,onChange:function(e){setName(e.target.value)},placeholder:'例如：语言认知实验 A',style:{width:'100%',padding:5}}),
   h('label',{style:{display:'block',fontSize:11,marginTop:6}},'目标说明（必填）'),h('textarea',{value:brief,onChange:function(e){setBrief(e.target.value)},placeholder:'用一段话说明：研究问题、图片给谁看、每张图要表达什么、大概多少张、风格/版式要求。',style:{width:'100%',minHeight:90,padding:5}}),
   h('div',{style:{display:'flex',gap:6,marginTop:6}},h('label',{style:{fontSize:11}},'张数 ',h('input',{type:'number',value:count,min:1,max:500,onChange:function(e){setCount(+e.target.value)},style:{width:60}})),h('label',{style:{fontSize:11}},'角色 ',['person','scene','object'].map(function(r){return h('label',{key:r,style:{marginRight:6}},h('input',{type:'checkbox',checked:roles.indexOf(r)>=0,onChange:function(e){setRoles(e.target.checked?roles.concat([r]):roles.filter(function(x){return x!==r}))}}),r)}))),
   h('label',{style:{display:'block',fontSize:11,marginTop:6}},'分镜 / 每张内容（可选，一行一张；不填则用目标说明）'),h('textarea',{value:shots,onChange:function(e){setShots(e.target.value)},placeholder:'S1：一个人坐在窗边看书\nS2：一个人在书桌前看书\nS3：一个人在沙发上读书\nS4：一个人在餐桌旁看书',style:{width:'100%',minHeight:70,padding:5}}),h('label',{style:{display:'block',fontSize:11,marginTop:6}},'风格（可选）'),h('input',{value:style,onChange:function(e){setStyle(e.target.value)},style:{width:'100%',padding:5}}),h('button',{style:Object.assign({},btn,{background:'#25584c',color:'#fff',marginTop:8}),onClick:create},'确认目标，进入图片生成')));
  sections.push(h('div',{key:'goalexcel',style:card},h('b',null,'Excel（可选）'),h('div',{style:{color:'#777',fontSize:11,margin:'4px 0'}},'有表格就上传预览；没有也不影响目标确认。'),h('input',{type:'file',accept:'.xlsx',onChange:function(e){upload(e.target.files[0])}}),excel?h('div',{style:{fontSize:11,marginTop:6}},'sheets：'+(excel.sheets||[]).join(' / ')+' · '+excel.rows+' 行 / '+excel.columns.length+' 列'):null,appendixBox()));
 }
 if(tab==='generate'){
  if(!state) sections.push(h('div',{key:'nostate',style:card},'请先在“目标”里选择或创建项目。'));
  else {
   sections.push(h('div',{key:'api',style:card},h('b',null,'第 2 步：API 通道（使用者自备）'),
    h('div',{style:{color:'#777',fontSize:11,margin:'4px 0'}},'Base URL 是“调用地址”，不是 key。实际请求地址 = Base URL + /images/generations。'),
    h('div',{style:{display:'flex',gap:5,flexWrap:'wrap',margin:'4px 0'}},h('button',{style:btn,onClick:function(){setBase('https://open.bohrium.com/openapi/model-gateway/v1')}},'Bohrium'),h('button',{style:btn,onClick:function(){setBase('https://api.openai.com/v1')}},'OpenAI'),h('button',{style:btn,onClick:function(){setBase('http://127.0.0.1:8000/v1')}},'本地')),
    h('div',{style:{display:'grid',gap:5,marginTop:6}},h('label',{style:{fontSize:10}},'API Base URL（必填）'),h('input',{placeholder:'https://host/v1',value:base,onChange:function(e){setBase(e.target.value)},style:{padding:6}}),h('div',{style:{fontSize:10,color:'#777'}},'实际 endpoint：'+(base.replace(/\/+$/,'').replace(/\/images\/generations$/,'')||'…')+'/images/generations'),h('label',{style:{fontSize:10}},'模型'),h('input',{placeholder:'model',value:model,onChange:function(e){setModel(e.target.value)},style:{padding:6}}),h('label',{style:{fontSize:10}},'API key（只存 Host 内存）'),h('input',{placeholder:'你的 API key（不写入包）',type:'password',value:key,onChange:function(e){setKey(e.target.value)},style:{padding:6}}),h('div',{style:{display:'flex',gap:6}},h('button',{style:btn,onClick:testUrl},'测试 URL / Key'),h('button',{style:Object.assign({},btn,{background:'#25584c',color:'#fff'}),onClick:saveProvider},'接入 API')))));
   sections.push(h('div',{key:'env',style:card},
    h('b',null,'环境自检'),
    h('div',{style:{color:'#777',fontSize:11,margin:'4px 0'}},'审计、Excel 解析、PNG 转码调用本机 python3；先确认依赖，缺了不影响生成。'),
    h('button',{style:btn,onClick:function(){api.checkEnv(sessionId).then(function(x){var v=getVal(x,setMsg);if(v)setEnvInfo(v)}).catch(function(e){setMsg(friendly(e))})}},'检测 python / Pillow / numpy / openpyxl'),
    envInfo?h('div',{style:{marginTop:6,fontSize:11,lineHeight:1.7}},
     (function(){
      var rows=[['python', envInfo.python&&envInfo.python.ok?('✓ '+envInfo.python.version):'✗ '+((envInfo.python&&envInfo.python.note)||'未找到')]];
      ['PIL','numpy','openpyxl'].forEach(function(m){var v=envInfo.mods&&envInfo.mods[m];rows.push([m, v?('✓ '+v):'✗ 缺失'])});
      return rows.map(function(r,i){return h('div',{key:i,style:{color:/✗/.test(r[1])?'#b03a2c':'#333'}},r[0]+'：'+r[1])});
     })(),
     (envInfo.python&&envInfo.python.ok&&envInfo.mods&&envInfo.mods.PIL&&envInfo.mods.numpy&&envInfo.mods.openpyxl)
      ? h('div',{style:{color:'#2b6a4d',marginTop:4}},'依赖齐全：审计与 Excel 可用')
      : h('div',{style:{color:'#b03a2c',marginTop:4}},'缺依赖：pip install -r requirements.txt；或用包内 scripts/ 的 CLI 在外部跑（生成不依赖 Python）')):null));
   sections.push(h('div',{key:'vars',style:card},h('b',null,'变量（全部可选）'),h('div',{style:{color:'#777',fontSize:11}},'每项都可以取消勾选/删除；只保存启用的项。'),
    h('button',{style:btn,onClick:function(){setAdvanced(!advanced)}},advanced?'收起变量':'展开变量'),
    advanced?h('div',{style:{marginTop:6}},
     h('div',{style:{fontSize:10,color:'#777',marginBottom:4}},'核心：性别/年龄/族裔/角色/同名同脸/风格/背景；其余按需。'),
     h('div',{style:{display:'grid',gridTemplateColumns:'1fr 1fr',gap:6}},
      [['gender','性别',['混合','只男','只女']],['age','年龄',['青年','中年','混合']],['ethnicity','族裔',['规则','全部东亚','全部西方']],['face','脸型',['混合','圆脸','方脸','长脸']],['glasses','眼镜',['一半','都不戴','都戴']],['hair','发型',['混合','短发','长发','卷发']],['clothing','服装',['混合','正式','休闲']],['expression','表情',['平静','微笑']],['scene','场景提示',['强','中','弱']],['object','物品占比',['≥18%','≥25%','≥35%']],['style','风格',['黑白铅笔','黑白钢笔','彩色水彩']],['background','背景',['纯白','浅灰']],['contrast','对比度',['gamma2.0','标准']],['aspect','画幅',['1:1','4:3','16:9']],['badge','名牌位置',['观众右侧','观众左侧']],['pilot','pilot',['4','6','8']]
     ].map(function(row){return selectRow(row[0],row[1],row[2],vars,setVarsDirty,enabled,setEnabledDirty)}))):null,
    h('button',{style:Object.assign({},btn,{marginTop:6}),onClick:saveVars},'保存变量')));
   var todo=missingIds().length, doneN=jobs.filter(function(j){return j.image_url}).length;
   var nextPick=(function(){
    var all=jobs.map(function(j){return j.id}), start=0;
    if(resume.current){ var ri=all.indexOf(resume.current); if(ri>=0) start=ri+1 }
    var out=[]; for(var k=start;k<jobs.length&&out.length<batch;k++){ if(!jobs[k].image_url) out.push(jobs[k].id) }
    if(!out.length){ for(var k2=0;k2<jobs.length&&out.length<batch;k2++){ if(!jobs[k2].image_url) out.push(jobs[k2].id) } }
    return out;
   })();
sections.push(h('div',{key:'pilot',style:card},
 h('b',null,'生成：共 '+state.total+' 张，已有 '+doneN+' 张，待生成 '+todo+' 张'),
 h('div',{style:{color:'#777',fontSize:11,margin:'4px 0'}},state.pilot_approved?'pilot 已通过：可以一次生成全部剩余，也可以一批一批来。':'pilot 未通过：最多先出 4 张；通过后才解锁全量。'),
 h('div',{style:{display:'grid',gridTemplateColumns:'repeat(2,1fr)',gap:6,margin:'6px 0'}},
  jobs.slice(0,4).map(function(j){return h('div',{key:j.id,style:{border:'1px solid #e6e2d8',padding:5,borderRadius:6}},
   j.image_url?h(Img,{api:api,sessionId:sessionId,project:project,id:j.id,style:{width:'100%'}}):h('div',{style:{height:64,display:'flex',alignItems:'center',justifyContent:'center',fontSize:11,color:'#999'}},'无图'),
   h('div',{style:{fontSize:10}},j.id+' '+(j.spec.name||'')))})),
 h('div',{style:{display:'flex',gap:6,flexWrap:'wrap',alignItems:'center'}},
  state.pilot_approved
   ? h('span',null,
      h('button',{style:Object.assign({},btn,{background:'#25584c',color:'#fff'}),disabled:gen.running||todo===0,onClick:generateAll},'全部生成（剩余 '+todo+' 张）'),
      h('button',{style:btn,disabled:gen.running||todo===0,onClick:generateNext},nextPick.length?('只跑一批：'+nextPick.length+' 张（从 '+nextPick[0]+' 起）'):'无可生成的图'),
      gen.running?h('button',{style:Object.assign({},btn,{color:'#b03a2c',borderColor:'#e3c4bd'}),onClick:function(){stopRef.current=true}},'停止'):null,h('button',{style:btn,onClick:exportManifest},'导出 manifest'))
   : h('span',null,
      h('button',{style:Object.assign({},btn,{background:'#25584c',color:'#fff'}),disabled:gen.running,onClick:generate},'生成 4 张 pilot'),
      h('button',{style:btn,disabled:gen.running,onClick:approve},'通过 pilot'))),
 h('div',{style:{display:'flex',gap:8,alignItems:'center',marginTop:8,fontSize:11,color:'#666',flexWrap:'wrap'}},
      h('span',null,'每批 ',h('select',{value:String(batch),onChange:function(e){setBatch(Number(e.target.value))},style:{padding:'2px 4px'}},[4,8,16,32].map(function(n){return h('option',{key:n,value:n},String(n))})),' 张'),
      h('span',{style:{color:'#999'}},'「全部生成」一次跑完（内部按每批张数循环）；「只跑一批」跑完就停，方便先验结果')),
    h('div',{style:{fontSize:10,color:'#aaa',marginTop:4}},
     '游标：'+(resume.current?('上次生成到 '+resume.current):'未开始，从第一张缺图起')+(nextPick.length?(' · 下一批最多 '+batch+' 张，首个 '+nextPick[0]):'')),
     gen.running||gen.total?h('div',{style:{marginTop:8,fontSize:11,color:'#25584c'}},
  h('div',{style:{height:6,background:'#eae6dc',borderRadius:3,overflow:'hidden',marginBottom:4}},
   h('div',{style:{height:6,width:Math.round(100*(gen.done+gen.fail)/Math.max(1,gen.total))+'%',background:gen.running?'#25584c':'#7aa38f'}})),
  gen.label+'：'+(gen.done+gen.fail)+' / '+gen.total+'（成功 '+gen.done+'，失败 '+gen.fail+'）'+(gen.running?' · 进行中':'')):null));
   if(lastRun)sections.push(h('div',{key:'paths',style:card},
     h('b',null,'产物位置 · 本次'+lastRun.label),
     h('div',{style:{fontSize:11,color:'#555',margin:'4px 0 2px'}},'输出目录'),
     h('div',{style:{display:'flex',gap:6,alignItems:'center'}},
      h('code',{style:{flex:1,fontSize:10,background:'#f6f3ec',padding:'5px 7px',borderRadius:4,wordBreak:'break-all',color:'#333'}},lastRun.dir||'（未返回目录）'),
      h('button',{style:btn,onClick:function(){copyText(lastRun.dir)}},'复制路径')),
     lastRun.files.length?h('div',{style:{marginTop:6}},
      h('div',{style:{fontSize:10,color:'#777'}},'写入 '+lastRun.files.length+' 个文件（'+lastRun.at+'）'),
      h('div',{style:{fontSize:10,color:'#333',marginTop:2,wordBreak:'break-all'}},
       lastRun.files.slice(0,10).map(function(f){return f.id+'.png'}).join('、')+(lastRun.files.length>10?' … 等 '+lastRun.files.length+' 个':'')),
      h('div',{style:{fontSize:10,color:'#999',marginTop:2,wordBreak:'break-all'}},'示例：'+(lastRun.files[0].file||'')+'')):null,
     lastRun.errors&&lastRun.errors.length?h('div',{style:{marginTop:6,fontSize:10,color:'#b03a2c'}},
      '失败 '+lastRun.errors.length+' 张：'+lastRun.errors.slice(0,5).map(function(e){return e.id+'（'+String(e.error||'').slice(0,36)+'）'}).join('；')):null,
     h('div',{style:{fontSize:10,color:'#999',marginTop:4}},'文件名 = spec 里的 id；manifest 导出后含每张 SHA-256')));
    sections.push(h('div',{key:'all',style:card},h('b',null,'全部：'+state.total+'（通过 '+state.accepted+' / 待处理 '+state.pending+'）'),h('div',{style:{display:'grid',gridTemplateColumns:'repeat(4,1fr)',gap:6,marginTop:6}},jobs.slice(0,24).map(function(j){return h('div',{key:j.id},j.image_url?h(Img,{api:api,sessionId:sessionId,project:project,id:j.id,style:{width:'100%'}}):null,h('div',{style:{fontSize:9}},j.id))}))));
  }
 }
 if(tab==='memory'){
  var KL={goal:'目标',constraint:'约束',style:'风格',preference:'偏好',decision:'决策',reference:'参考',audit:'审计',note:'备注'};
  var INJ={goal:1,constraint:1,style:1,preference:1,reference:1};
  function memRow(e,scope){
   var inj=INJ[e.kind]?1:0;
   return h('div',{key:scope+e.id,style:{display:'flex',alignItems:'flex-start',gap:6,padding:'6px 2px',borderBottom:'1px solid #f0ede6',fontSize:11}},
    h('button',{style:Object.assign({},btn,{padding:'2px 6px',marginRight:0,color:e.pinned?'#b03a2c':'#999',borderColor:e.pinned?'#e3c4bd':'#ddd'}),title:e.pinned?'已置顶：生成时优先注入':'未置顶：按类型与时间排序，可能被挤掉',onClick:function(){pin(scope,e.id,!e.pinned)}},e.pinned?'★':'☆'),
    h('div',{style:{flex:1,minWidth:0}},
     h('div',{style:{display:'flex',gap:5,alignItems:'center',marginBottom:1}},
      h('span',{style:{fontSize:9,color:'#fff',background:inj?'#2b6a4d':'#9a948a',borderRadius:3,padding:'1px 4px'}},KL[e.kind]||e.kind),
      inj?h('span',{style:{fontSize:9,color:'#2b6a4d'}},'会注入'):h('span',{style:{fontSize:9,color:'#aaa'}},'仅存档'),
      h('span',{style:{fontSize:9,color:'#c0bbb2'}},(e.created||'').slice(0,10))),
     h('div',{style:{color:'#333',lineHeight:1.5,wordBreak:'break-word'}},e.text)),
    pendingDel===scope+e.id
     ? h('div',{style:{display:'flex',gap:4}},h('button',{style:Object.assign({},btn,{padding:'2px 6px',color:'#fff',background:'#b03a2c',borderColor:'#b03a2c'}),onClick:function(){setPendingDel('');forget(scope,e.id)}},'确认'),h('button',{style:Object.assign({},btn,{padding:'2px 6px'}),onClick:function(){setPendingDel('')}},'取消'))
     : h('button',{style:Object.assign({},btn,{padding:'2px 6px',color:'#999'}),onClick:function(){setPendingDel(scope+e.id)}},'删除'));
  }
  var pj=(mem&&mem.projectEntries)||[], gl=(mem&&mem.global)||[];
  sections.push(h('div',{key:'memory',style:card},
   h('b',null,'记忆：项目 '+pj.length+'/160 · 全局 '+gl.length+'/80'),
   h('div',{style:{color:'#777',fontSize:11,margin:'4px 0 8px',lineHeight:1.6}},
    '生成时最多注入 6 条，顺序是「置顶优先 → 类型优先级 → 最新」。只有前五类会进 prompt，决策/审计/备注只存档。'.replace('前五类','目标/约束/风格/偏好/参考')),
   h('div',{style:{display:'flex',gap:5,flexWrap:'wrap',margin:'6px 0'}},
    h('select',{value:memScope,onChange:function(e){setMemScope(e.target.value)}},h('option',{value:'project'},'项目'),h('option',{value:'global'},'全局')),
    h('select',{value:memKind,onChange:function(e){setMemKind(e.target.value)}},Object.keys(KL).map(function(x){return h('option',{key:x,value:x},KL[x]+(INJ[x]?'（会注入）':''))})),
    h('input',{value:memText,onChange:function(e){setMemText(e.target.value)},placeholder:'例如：所有图必须纯白背景，无水印',style:{flex:1,minWidth:150,padding:5}}),
    h('button',{style:Object.assign({},btn,{background:'#25584c',color:'#fff'}),onClick:remember},'记住')),
   h('div',{style:{display:'flex',gap:6,margin:'4px 0 8px'}},
    h('button',{style:btn,onClick:exportMem},'导出 JSON'),
    h('label',{style:{fontSize:11,cursor:'pointer',padding:'6px 9px',border:'1px solid #bbb',borderRadius:6,background:'#fff'}},'导入 JSON',h('input',{type:'file',accept:'.json',style:{display:'none'},onChange:function(e){importMem(e.target.files[0])}}))),
   h('div',{style:{fontSize:10,color:'#944',marginBottom:4}},'API key 永远不会写进记忆'),
   h('div',{style:{fontSize:11,fontWeight:'600',margin:'8px 0 2px',color:'#25584c'}},'项目记忆'),
   pj.length?pj.map(function(e){return memRow(e,'project')}):h('div',{style:{fontSize:11,color:'#aaa',padding:'4px 0'}},'还没有项目记忆'),
   h('div',{style:{fontSize:11,fontWeight:'600',margin:'12px 0 2px',color:'#25584c'}},'全局记忆'),
   gl.length?gl.map(function(e){return memRow(e,'global')}):h('div',{style:{fontSize:11,color:'#aaa',padding:'4px 0'}},'还没有全局记忆'),
   mem&&mem.context?h('div',{style:{marginTop:10,paddingTop:8,borderTop:'1px dashed #ddd'}},
    h('div',{style:{fontSize:10,color:'#777'}},'本次生成会注入（前 4 条预览）：'),
    h('div',{style:{fontSize:10,color:'#444',marginTop:3,lineHeight:1.5}},mem.context.slice(0,4).map(function(e){return '· '+e.text.slice(0,46)}).join(' / '))):null));
 }
 if(tab==='excel'){
  sections.push(h('div',{key:'excel',style:card},h('b',null,'Excel（可选）'),h('div',{style:{color:'#777',fontSize:11,margin:'4px 0'}},'上传后可选工作表；目标说明仍是必填。列映射只影响新项目。'),h('input',{type:'file',accept:'.xlsx',onChange:function(e){upload(e.target.files[0])}}),
   excel?h('div',null,
    h('div',{style:{marginTop:6,fontSize:11}},'工作表：'),
    h('select',{value:sheet,onChange:function(e){chooseSheet(e.target.value)},style:{width:'100%',padding:4}},(excel.sheets||[]).map(function(x){return h('option',{key:x,value:x},x)})),
    h('div',{style:{marginTop:6,fontSize:11}},(etable?etable.rows:0)+' 行 / '+(etable?(etable.columns||[]).length:0)+' 列'),
    h('div',{style:{display:'grid',gridTemplateColumns:'1fr 1fr',gap:5,marginTop:6}},(etable?etable.columns||[]:[]).length?['id','item','role','name','desc','image'].map(function(k){return h('label',{key:k,style:{fontSize:10}},k+' 列',h('select',{value:mapping[k]||'',onChange:function(e){var n=Object.assign({},mapping);n[k]=e.target.value;setMapping(n)},style:{width:'100%'}},[h('option',{key:'',value:''},'（无）')].concat((etable.columns||[]).map(function(c){return h('option',{key:c,value:c},c)}))))}):null),
    h('button',{style:Object.assign({},btn,{background:'#25584c',color:'#fff',marginTop:6}),onClick:createFromExcel},'从 Excel 创建项目'),
    h('div',{style:{overflow:'auto',maxHeight:220,marginTop:6}},h('table',{style:{borderCollapse:'collapse',fontSize:10}},h('thead',null,h('tr',null,(etable?etable.columns||[]:[]).map(function(c){return h('th',{key:c,style:{border:'1px solid #ddd',padding:3}},c)}))),h('tbody',null,(etable?etable.preview||[]:[]).map(function(r,i){return h('tr',{key:i},r.map(function(c,j){return h('td',{key:j,style:{border:'1px solid #eee',padding:3}},c)}))}))))):null,appendixBox()));
 }
 if(tab==='audit'){
  var c0=(auditRes&&auditRes.counts)||{}, rows0=(auditRes&&auditRes.rows)||[];
  var bad=rows0.filter(function(r){return r.status!=='PASS'});
  sections.push(h('div',{key:'audit',style:card},
   h('b',null,'灰度审计'),
   h('div',{style:{color:'#777',fontSize:11,margin:'4px 0'}},'本地 PIL + numpy，0 LLM token；逐张算灰度/对比度/白底/底部/bbox/同名，结果写回审核表。'),
   h('div',{style:{display:'flex',gap:6,alignItems:'center',flexWrap:'wrap',margin:'6px 0'}},
    h('button',{style:Object.assign({},btn,{background:'#25584c',color:'#fff'}),disabled:auditing,onClick:runAudit},auditing?'审计中…':'运行审计'),
    auditing?h('span',{style:{fontSize:11,color:'#25584c'}},'逐张计算中，192 张大约 10–60 秒…'):null,
    auditRes?h('span',{style:{fontSize:11,color:'#777'}},'上次运行 '+auditRes.at):null),
   auditing?h('div',{style:{height:6,background:'#eae6dc',borderRadius:3,overflow:'hidden',margin:'4px 0'}},
    h('div',{style:{height:6,width:'100%',background:'linear-gradient(90deg,#dfe9e3,#25584c,#dfe9e3)'}})):null,
   auditRes?h('div',{style:{display:'flex',gap:10,fontSize:11,margin:'6px 0',flexWrap:'wrap'}},
    h('span',{style:{color:'#2b6a4d'}},'PASS '+(c0.PASS!=null?c0.PASS:0)),
    h('span',{style:{color:'#b03a2c'}},'WARN '+(c0.WARN!=null?c0.WARN:0)),
    h('span',{style:{color:'#999'}},'共 '+rows0.length+' 行'),
    bad.length?h('span',{style:{color:'#b03a2c'}},'需看：'+bad.slice(0,8).map(function(r){return r.id}).join('、')+(bad.length>8?' 等 '+bad.length+' 张':'')):null):null,
   auditRes?h('div',{style:{maxHeight:300,overflow:'auto',marginTop:4}},
    h('table',{style:{borderCollapse:'collapse',fontSize:10,width:'100%'}},
     h('thead',null,h('tr',null,['id','尺寸','灰度','对比度','状态','发现'].map(function(x){
       return h('th',{key:x,style:{textAlign:'left',padding:4,borderBottom:'1px solid #ddd'}},x)}))),
     h('tbody',null,rows0.slice().sort(function(a,b){return (a.status==='PASS'?1:0)-(b.status==='PASS'?1:0)}).map(function(r){
      return h('tr',{key:r.id},
       h('td',{style:{padding:3,borderBottom:'1px solid #f4f1ea'}},r.id),
       h('td',{style:{padding:3,borderBottom:'1px solid #f4f1ea'}},(r.width||0)+'×'+(r.height||0)),
       h('td',{style:{padding:3,borderBottom:'1px solid #f4f1ea'}},r.mean!=null?Number(r.mean).toFixed(3):'—'),
       h('td',{style:{padding:3,borderBottom:'1px solid #f4f1ea'}},r.contrast!=null?Number(r.contrast).toFixed(3):'—'),
       h('td',{style:{padding:3,borderBottom:'1px solid #f4f1ea',color:r.status==='PASS'?'#2b6a4d':'#b03a2c'}},r.status),
       h('td',{style:{padding:3,borderBottom:'1px solid #f4f1ea',color:'#777'}},r.findings||''))})))):h('div',{style:{fontSize:11,color:'#aaa',padding:'6px 0'}},'还没有审计结果：点上面的「运行审计」'),
   h('div',{style:{marginTop:10,paddingTop:6,borderTop:'1px dashed #e6e2d8'}},
    h('div',{style:{fontSize:11,color:'#555',marginBottom:4}},'模范图（可选）：审计会按角色学习白底/灰度/edge'),
    h('div',{style:{display:'flex',gap:5,flexWrap:'wrap',alignItems:'center'}},
     h('select',{value:refRole,onChange:function(e){setRefRole(e.target.value)}},['person','scene','object','global'].map(function(x){return h('option',{key:x,value:x},x)})),
     h('input',{value:refPrompt,onChange:function(e){setRefPrompt(e.target.value)},style:{flex:1,minWidth:120,padding:4,fontSize:11}}),
     h('button',{style:btn,onClick:genRef},'用我的 API 生成')),
    h('div',{style:{display:'flex',gap:6,marginTop:5,flexWrap:'wrap',alignItems:'center'}},
     h('button',{style:btn,onClick:useBuiltin},'使用内置模范图（无需 API）'),
     h('label',{style:{fontSize:11,cursor:'pointer',padding:'6px 9px',border:'1px solid #bbb',borderRadius:6,background:'#fff'}},'上传 PNG',h('input',{type:'file',accept:'image/png,image/jpeg',style:{display:'none'},onChange:function(e){var f=e.target.files[0];if(!f)return;var r=new FileReader();r.onload=function(){api.setReference(sessionId,project,f.name,String(r.result)).then(function(x){var v=getVal(x,setMsg);if(v)setRefMsg('模范图：'+(v.files||[]).join(', '))}).catch(function(e){setMsg(friendly(e))})};r.readAsDataURL(f)}})),
     refMsg?h('span',{style:{fontSize:11,color:'#2b6a4d'}},refMsg):null))));
 }
 if(tab==='review'){
  var DEC={pending:'待处理',accepted:'已通过',rejected:'已退回',review:'待复核'};
  var cnt={all:jobs.length,pending:0,accepted:0,rejected:0,review:0};
  jobs.forEach(function(j){if(cnt[j.decision]!=null)cnt[j.decision]++});
  var list=jobs.filter(function(j){return revFilter==='all'||j.decision===revFilter});
  var PS=12, pages=Math.max(1,Math.ceil(list.length/PS)), pno=Math.min(page,pages-1);
  var slice=list.slice(pno*PS,(pno+1)*PS);
  var todoR=jobs.filter(function(j){return !j.image_url}).length;
  sections.push(h('div',{key:'review',style:card},
   h('div',{style:{display:'flex',justifyContent:'space-between',alignItems:'center',gap:8,flexWrap:'wrap'}},
    h('b',null,'审核表 · 共 '+jobs.length+' 张'),
    h('button',{style:Object.assign({},btn,{background:'#25584c',color:'#fff'}),disabled:gen.running||todoR===0,onClick:generateAll},'全部生成（剩余 '+todoR+' 张）')),
   h('div',{style:{color:'#777',fontSize:11,margin:'4px 0'}},'按状态筛选；退回原因会写进项目记忆，下次生成会带上。'),
   h('div',{style:{display:'flex',gap:5,flexWrap:'wrap',margin:'6px 0'}},
    [['all','全部'],['pending','待处理'],['accepted','已通过'],['rejected','已退回']].map(function(f){
     return h('button',{key:f[0],style:Object.assign({},btn,revFilter===f[0]?{background:'#25584c',color:'#fff'}:{}),onClick:function(){setRevFilter(f[0]);setPage(0)}},f[1]+' '+cnt[f[0]])})),
   h('div',{style:{display:'flex',gap:6,flexWrap:'wrap',margin:'2px 0 6px'}},
    h('input',{value:revReason,onChange:function(e){setRevReason(e.target.value)},placeholder:'退回原因（可留空）',style:{flex:1,minWidth:120,padding:5,fontSize:11}}),
    h('button',{style:btn,onClick:exportManifest},'导出 manifest'),
    h('button',{style:btn,onClick:runAudit},auditing?'审计中…':'重跑审计')),
   list.length?h('div',null,
    h('table',{style:{borderCollapse:'collapse',fontSize:10,width:'100%'}},
     h('thead',null,h('tr',null,['图','id','角色 / 姓名','决策','审计','次数','操作'].map(function(x){
       return h('th',{key:x,style:{textAlign:'left',padding:4,borderBottom:'1px solid #ddd'}},x)}))),
     h('tbody',null,slice.map(function(j){
      var dc=j.decision==='accepted'?'#2b6a4d':j.decision==='rejected'?'#b03a2c':'#8a857c';
      return h('tr',{key:j.id},
       h('td',{style:{padding:2,borderBottom:'1px solid #f4f1ea',width:48}},
        j.image_url?h(Img,{api:api,sessionId:sessionId,project:project,id:j.id,style:{width:44,height:44,objectFit:'contain',border:'1px solid #eee',borderRadius:3,background:'#fff',display:'block'}})
         :h('div',{style:{width:44,height:44,border:'1px dashed #ddd',borderRadius:3,display:'flex',alignItems:'center',justifyContent:'center',fontSize:9,color:'#bbb'}},'无图')),
       h('td',{style:{padding:3,borderBottom:'1px solid #f4f1ea'}},j.id),
       h('td',{style:{padding:3,borderBottom:'1px solid #f4f1ea'}},j.spec.role+' / '+(j.spec.name||'—')),
       h('td',{style:{padding:3,borderBottom:'1px solid #f4f1ea',color:dc}},DEC[j.decision]||j.decision),
       h('td',{style:{padding:3,borderBottom:'1px solid #f4f1ea',color:j.audit&&j.audit.status!=='PASS'?'#b03a2c':'#999'}},j.audit?j.audit.status:'—'),
       h('td',{style:{padding:3,borderBottom:'1px solid #f4f1ea',color:'#8a857c'}},j.attempts||0),
       h('td',{style:{padding:3,borderBottom:'1px solid #f4f1ea',whiteSpace:'nowrap'}},
        h('button',{style:Object.assign({},btn,{padding:'2px 6px'}),onClick:function(){decide(j.id,'accepted')}},'通过'),
        h('button',{style:Object.assign({},btn,{padding:'2px 6px'}),onClick:function(){decide(j.id,'rejected',revReason)}},'退回'),
        h('button',{style:Object.assign({},btn,{padding:'2px 6px'}),title:'按 id 重生成这一张，不重述 prompt',onClick:function(){runGen([j.id],'重生成 '+j.id,1)}},'重生成')))})))):
    h('div',{style:{fontSize:11,color:'#aaa',padding:10}},'这个筛选下没有图片'),
   h('div',{style:{display:'flex',gap:8,alignItems:'center',marginTop:8,fontSize:11}},
    h('button',{style:btn,disabled:pno<=0,onClick:function(){setPage(pno-1)}},'上一页'),
    h('span',{style:{color:'#777'}},'第 '+(pno+1)+' / '+pages+' 页 · 显示 '+slice.length+' 条'),
    h('button',{style:btn,disabled:pno>=pages-1,onClick:function(){setPage(pno+1)}},'下一页'))));
 }
 return h('div',{style:css},sections);
}
async function apply(ctx){await ctx.remote.$mount(manifest);var api=ctx.get('remote.stimulus');if(!api)throw new Error('stimulus remote did not mount');ctx.effect(function(){return ctx.sidebarRightTabs.register({id:ID,kind:'stimulus',priority:'builtin',title:function(){return '刺激控制台'},guide:[{id:'stimulus',order:100,title:function(){return '刺激控制台'},description:function(){return '目标优先、Excel 可选、可核对的图像刺激工作流'}}]})},'stimulus: tab');ctx.effect(function(){return ctx.slots.inject('sidebar.right.pane.tab',function(){return ctx.slots.register({name:'sidebar.right.pane.tab',key:ID,inject:function(sessionId){return {sessionId:sessionId,api:api}}},Guarded)})},'stimulus: body');ctx.effect(function(){return ctx.slots.inject('sidebar.right.pane.tab.title',function(){return ctx.slots.register({name:'sidebar.right.pane.tab.title',key:ID},Title)})},'stimulus: title')}
var module={exports:{}};module.exports={apply:apply,inject:['remote','slots','sidebarRightTabs']};return module.exports;}});
