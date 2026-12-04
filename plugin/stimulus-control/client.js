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
 generate:[['sessionId','string'],['project','string'],['ids','json']]
};
var codec=t=>({mode:'strict',typeSymbol:t==='string'?'string':'unknown',create:()=>({parse:v=>v})});
var invocations=Object.keys(methods).map(function(m){return {id:ID+'#stimulus/'+m,service:'stimulus',namespace:'stimulus',method:m,invocation:{kind:'direct'},parameters:methods[m].map(function(p){return {name:p[0],wire:p[0],source:'json',codec:codec(p[1])}}),result:codec('json')}});
var manifest={package:ID,descriptors:invocations};
var css={padding:14,fontFamily:'var(--dsh-font, system-ui)',fontSize:13,height:'100%',overflow:'auto'};
var card={border:'1px solid var(--dsh-border,#ddd)',borderRadius:10,padding:12,marginBottom:10,background:'var(--dsh-surface,#fff)'};
var btn={padding:'6px 9px',borderRadius:6,border:'1px solid #bbb',background:'#fff',cursor:'pointer',marginRight:6};
function Title(){return h('span',null,'刺激控制台')}
function friendly(e){var s=String((e&&e.message)||e);if(/404|transport failure/i.test(s))return 'Host 端没有挂上 /api/stimulus（HTTP 404）。请重启 DSH web，确认终端没有 [stimulus] typert register failed；当前消息：'+s;return s}
function getVal(x,setMsg){if(x&&x.ok===true)return x.value;setMsg(String((x&&x.error&&(x.error.message||x.error))||x||'调用失败'));return null}
function Img(props){var api=props.api,sessionId=props.sessionId,project=props.project,id=props.id,style=props.style;var s=React.useState(null),img=s[0],setImg=s[1];React.useEffect(function(){var dead=false;api.getImage(sessionId,project,id).then(function(x){var v=getVal(x,function(){});if(!dead&&v)setImg(v)}).catch(function(){});return function(){dead=true}},[sessionId,project,id]);return img?h('img',{src:img,style:style}):h('div',{style:{height:64,display:'flex',alignItems:'center',justifyContent:'center',color:'#999',fontSize:11}},'…')}
function sel(key,label,options,obj,setObj){return h('label',{key:key,style:{fontSize:11}},label+'：',h('select',{value:obj[key],onChange:function(e){var n=Object.assign({},obj);n[key]=e.target.value;setObj(n)},style:{width:'100%',padding:4,marginTop:2}},options.map(function(x){return h('option',{key:x,value:x},x)})))}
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
 var rf=React.useState(''),refMsg=rf[0],setRefMsg=rf[1];
 var mm=React.useState(null),mem=mm[0],setMem=mm[1];
 var mtx=React.useState(''),memText=mtx[0],setMemText=mtx[1];
 var mk=React.useState('constraint'),memKind=mk[0],setMemKind=mk[1];
 var ms=React.useState('project'),memScope=ms[0],setMemScope=ms[1];
 var rr=React.useState('person'),refRole=rr[0],setRefRole=rr[1];
 var rp=React.useState('黑白铅笔线稿，清新治愈，纯白背景，平静表情，无文字无水印'),refPrompt=rp[0],setRefPrompt=rp[1];
 function loadProjects(){api.listProjects(sessionId).then(function(x){var v=getVal(x,setMsg);if(v){setProjects(v);}})}
 function load(){if(!project)return;api.getState(sessionId,project).then(function(x){var v=getVal(x,setMsg);if(v)setState(v)});api.getMemory(sessionId,project).then(function(x){var v=getVal(x,function(){});if(v)setMem(v)}).catch(function(){})}
 function remember(){if(!memText.trim()){setMsg('记忆内容不能为空');return}api.remember(sessionId,project,memScope,memText,memKind).then(function(x){var v=getVal(x,setMsg);if(v){setMem(v.memory);setMemText('');setMsg('已写入记忆')}}).catch(function(e){setMsg(friendly(e))})}
 function forget(scope,id){api.forget(sessionId,project,scope,id).then(function(x){var v=getVal(x,setMsg);if(v)setMem(v)}).catch(function(e){setMsg(friendly(e))})}
 function exportManifest(){api.exportManifest(sessionId,project).then(function(x){var v=getVal(x,setMsg);if(!v)return;var a=document.createElement('a');a.href='data:application/json;charset=utf-8,'+encodeURIComponent(JSON.stringify(v,null,2));a.download=(project||'stimulus')+'-manifest.json';a.click()}).catch(function(e){setMsg(friendly(e))})}
 function exportMem(){api.exportMemory(sessionId,project).then(function(x){var v=getVal(x,setMsg);if(!v)return;var a=document.createElement('a');a.href='data:application/json;charset=utf-8,'+encodeURIComponent(JSON.stringify(v,null,2));a.download='stimulus-memory.json';a.click()}).catch(function(e){setMsg(friendly(e))})}
 function importMem(f){if(!f)return;var r=new FileReader();r.onload=function(){try{var d=JSON.parse(String(r.result));api.importMemory(sessionId,project,d).then(function(x){var v=getVal(x,setMsg);if(v)setMem(v);setMsg('记忆已导入')}).catch(function(e){setMsg(friendly(e))})}catch(e){setMsg('JSON 解析失败：'+e.message)}};r.readAsText(f)}
 function pin(scope,id,p){api.pinMemory(sessionId,project,scope,id,p).then(function(x){var v=getVal(x,setMsg);if(v)setMem(v)}).catch(function(e){setMsg(friendly(e))})}
 React.useEffect(loadProjects,[sessionId]); React.useEffect(load,[project]);
 function useProject(p){setProject(p);setTab('generate');setMsg('')}
 function create(){if(!brief.trim()){setMsg('“目标说明”是必填：用一段话说明图片要做什么、给谁看、多少张。');return}api.createProject(sessionId,name,brief,count,roles,style,shots).then(function(x){var v=getVal(x,setMsg);if(!v)return;setProjects(projects.concat([{slug:v.project,name:v.name}]));setProject(v.project);setState(v);setTab('generate');setMsg('项目已创建：'+v.name)}).catch(function(e){setMsg(friendly(e))})}
 function guessMapping(cols){var g={};var lower=cols.map(function(c){return String(c).toLowerCase()});function find(re){var i=lower.findIndex(function(x){return re.test(x)});return i>=0?cols[i]:''}g.id=find(/(^id$|item.?id|编号)/i);g.item=find(/(^item$|trial|题)/i);g.role=find(/(role|类型|角色)/i);g.name=find(/(name|姓名|名字|np1)/i);g.desc=find(/(desc|description|说明|文本|sentence|句子)/i);g.image=find(/(image|图片|file)/i);return g}
 function chooseSheet(name){setSheet(name);var t=excel&&excel.tables&&excel.tables[name];if(t)setMapping(guessMapping(t.columns||[]))}
 function createFromExcel(){if(!brief.trim()){setMsg('“目标说明”是必填：先写清楚要做什么。');return}if(!excel||!excel.uploadId){setMsg('请先上传 Excel');return}api.createProjectFromExcel(sessionId,name,brief,excel.uploadId,mapping,sheet).then(function(x){var v=getVal(x,setMsg);if(!v)return;setProjects(projects.concat([{slug:v.project,name:v.name}]));setProject(v.project);setState(v);setTab('generate');setMsg('已从 Excel 创建项目：'+v.name+'（'+v.total+' 行）')}).catch(function(e){setMsg(friendly(e))})}
 function upload(f){if(!f)return;var r=new FileReader();r.onload=function(){api.importExcel(sessionId,f.name,String(r.result)).then(function(x){var v=getVal(x,setMsg);if(v){var first=v.sheet||(v.sheets||[])[0]||'';setExcel(v);setSheet(first);setMapping(guessMapping((v.tables&&v.tables[first]&&v.tables[first].columns)||v.columns||[]));setMsg('Excel 已读取：'+(v.sheets||[]).length+' 个工作表（可选）')}}).catch(function(e){setMsg(friendly(e))})};r.readAsDataURL(f)}
 function saveVars(){api.saveVariables(sessionId,project,Object.assign({},vars,{_enabled:enabled})).then(function(x){var v=getVal(x,setMsg);if(v)setState(v);setMsg('变量已保存')}).catch(function(e){setMsg(friendly(e))})}
 function testUrl(){api.testProvider(sessionId,base,model,key).then(function(x){var v=getVal(x,setMsg);if(v)setMsg((v.reachable?'可达：':'格式有效：')+v.endpoint+' · '+v.note)}).catch(function(e){setMsg(friendly(e))})}
 function saveProvider(){api.setProvider(sessionId,base,model,key).then(function(x){if(getVal(x,setMsg)!==null)setMsg('API 已接入；key 只在 Host 内存')}).catch(function(e){setMsg(friendly(e))})}
 function genRef(){api.generateReference(sessionId,project,refRole,refPrompt,1).then(function(x){var v=getVal(x,setMsg);if(v)setRefMsg('已生成模范图：'+(v.results||[]).map(function(r){return r.file+(r.ok?'':'('+r.error+')')}).join(', '))}).catch(function(e){setMsg(friendly(e))})}
 function useBuiltin(){api.useBuiltinReference(sessionId,project).then(function(x){var v=getVal(x,setMsg);if(v)setRefMsg('内置模范图：'+(v.files||[]).join(', '))}).catch(function(e){setMsg(friendly(e))})}
 function audit(){api.audit(sessionId,project).then(function(x){var v=getVal(x,setMsg);if(v){setMsg('审计：PASS '+v.counts.pass+' / WARN '+v.counts.warn);setTab('audit');load()}}).catch(function(e){setMsg(friendly(e))})}
 function approve(){api.approvePilot(sessionId,project).then(function(x){var v=getVal(x,setMsg);if(v)setState(v);setMsg('pilot 已通过')}).catch(function(e){setMsg(friendly(e))})}
 function decide(id,d){api.decide(sessionId,project,id,d,'').then(function(x){var v=getVal(x,setMsg);if(v)setState(v)}).catch(function(e){setMsg(friendly(e))})}
 function generate(){var ids=state.jobs.filter(function(j){return !j.image_url}).slice(0,4).map(function(j){return j.id});api.generate(sessionId,project,ids).then(function(x){var v=getVal(x,setMsg);if(!v)return;setMsg(v.results.map(function(r){return r.id+':'+(r.ok?'OK':r.error)}).join(' · '));load()}).catch(function(e){setMsg(friendly(e))})}
 var etable=excel?((excel.tables&&excel.tables[sheet])||excel):null;
 var sections=[];
 sections.push(h('h3',{key:'h',style:{margin:'0 0 3px'}},'刺激控制台'));
 sections.push(h('div',{key:'sub',style:{color:'#777',fontSize:11,marginBottom:8}},'目标确认 → 图片生成；Excel 可选，说明文字必填'));
 sections.push(h('div',{key:'tabs',style:{marginBottom:8}}, ['goal','generate','memory','excel','audit','review'].map(function(t){return h('button',{key:t,style:Object.assign({},btn,tab===t?{background:'#25584c',color:'#fff'}:{}),onClick:function(){setTab(t)}},t==='goal'?'目标':t==='generate'?'生成 / Pilot':t==='memory'?'全局记忆':t==='excel'?'Excel（可选）':t==='audit'?'灰度审计':'审核表')})));
 if(msg)sections.push(h('div',{key:'msg',style:{padding:6,background:'#f6f3e9',borderRadius:6,marginBottom:8,fontSize:11}},msg));
 if(tab==='goal'){
  sections.push(h('div',{key:'goal',style:card},h('b',null,'第 1 步：目标确认'),
   h('div',{style:{color:'#777',fontSize:11,margin:'4px 0'}},'如果已有项目，直接选择；没有就写一段说明，Excel 不是必需的。'),
   projects.length?h('div',{style:{margin:'6px 0'}},h('b',{style:{fontSize:11}},'已有项目：'),projects.map(function(p){return h('button',{key:p.slug,style:btn,onClick:function(){useProject(p.slug)}},p.name+(p.total?' ('+p.total+')':''))})):null,
   h('label',{style:{display:'block',fontSize:11,marginTop:6}},'项目名'),h('input',{value:name,onChange:function(e){setName(e.target.value)},placeholder:'例如：语言认知实验 A',style:{width:'100%',padding:5}}),
   h('label',{style:{display:'block',fontSize:11,marginTop:6}},'目标说明（必填）'),h('textarea',{value:brief,onChange:function(e){setBrief(e.target.value)},placeholder:'用一段话说明：研究问题、图片给谁看、每张图要表达什么、大概多少张、风格/版式要求。',style:{width:'100%',minHeight:90,padding:5}}),
   h('div',{style:{display:'flex',gap:6,marginTop:6}},h('label',{style:{fontSize:11}},'张数 ',h('input',{type:'number',value:count,min:1,max:500,onChange:function(e){setCount(+e.target.value)},style:{width:60}})),h('label',{style:{fontSize:11}},'角色 ',['person','scene','object'].map(function(r){return h('label',{key:r,style:{marginRight:6}},h('input',{type:'checkbox',checked:roles.indexOf(r)>=0,onChange:function(e){setRoles(e.target.checked?roles.concat([r]):roles.filter(function(x){return x!==r}))}}),r)}))),
   h('label',{style:{display:'block',fontSize:11,marginTop:6}},'分镜 / 每张内容（可选，一行一张；不填则用目标说明）'),h('textarea',{value:shots,onChange:function(e){setShots(e.target.value)},placeholder:'S1：一个人坐在窗边看书\nS2：一个人在书桌前看书\nS3：一个人在沙发上读书\nS4：一个人在餐桌旁看书',style:{width:'100%',minHeight:70,padding:5}}),h('label',{style:{display:'block',fontSize:11,marginTop:6}},'风格（可选）'),h('input',{value:style,onChange:function(e){setStyle(e.target.value)},style:{width:'100%',padding:5}}),h('button',{style:Object.assign({},btn,{background:'#25584c',color:'#fff',marginTop:8}),onClick:create},'确认目标，进入图片生成')));
  sections.push(h('div',{key:'goalexcel',style:card},h('b',null,'Excel（可选）'),h('div',{style:{color:'#777',fontSize:11,margin:'4px 0'}},'有表格就上传预览；没有也不影响目标确认。'),h('input',{type:'file',accept:'.xlsx',onChange:function(e){upload(e.target.files[0])}}),excel?h('div',{style:{fontSize:11,marginTop:6}},'sheets：'+(excel.sheets||[]).join(' / ')+' · '+excel.rows+' 行 / '+excel.columns.length+' 列'):null));
 }
 if(tab==='generate'){
  if(!state) sections.push(h('div',{key:'nostate',style:card},'请先在“目标”里选择或创建项目。'));
  else {
   sections.push(h('div',{key:'api',style:card},h('b',null,'第 2 步：API 通道（使用者自备）'),
    h('div',{style:{color:'#777',fontSize:11,margin:'4px 0'}},'Base URL 是“调用地址”，不是 key。实际请求地址 = Base URL + /images/generations。'),
    h('div',{style:{display:'flex',gap:5,flexWrap:'wrap',margin:'4px 0'}},h('button',{style:btn,onClick:function(){setBase('https://open.bohrium.com/openapi/model-gateway/v1')}},'Bohrium'),h('button',{style:btn,onClick:function(){setBase('https://api.openai.com/v1')}},'OpenAI'),h('button',{style:btn,onClick:function(){setBase('http://127.0.0.1:8000/v1')}},'本地')),
    h('div',{style:{display:'grid',gap:5,marginTop:6}},h('label',{style:{fontSize:10}},'API Base URL（必填）'),h('input',{placeholder:'https://host/v1',value:base,onChange:function(e){setBase(e.target.value)},style:{padding:6}}),h('div',{style:{fontSize:10,color:'#777'}},'实际 endpoint：'+(base.replace(/\/+$/,'').replace(/\/images\/generations$/,'')||'…')+'/images/generations'),h('label',{style:{fontSize:10}},'模型'),h('input',{placeholder:'model',value:model,onChange:function(e){setModel(e.target.value)},style:{padding:6}}),h('label',{style:{fontSize:10}},'API key（只存 Host 内存）'),h('input',{placeholder:'你的 API key（不写入包）',type:'password',value:key,onChange:function(e){setKey(e.target.value)},style:{padding:6}}),h('div',{style:{display:'flex',gap:6}},h('button',{style:btn,onClick:testUrl},'测试 URL / Key'),h('button',{style:Object.assign({},btn,{background:'#25584c',color:'#fff'}),onClick:saveProvider},'接入 API')))));
   sections.push(h('div',{key:'vars',style:card},h('b',null,'变量（全部可选）'),h('div',{style:{color:'#777',fontSize:11}},'每项都可以取消勾选/删除；只保存启用的项。'),
    h('button',{style:btn,onClick:function(){setAdvanced(!advanced)}},advanced?'收起变量':'展开变量'),
    advanced?h('div',{style:{marginTop:6}},
     h('div',{style:{fontSize:10,color:'#777',marginBottom:4}},'核心：性别/年龄/族裔/角色/同名同脸/风格/背景；其余按需。'),
     h('div',{style:{display:'grid',gridTemplateColumns:'1fr 1fr',gap:6}},
      [['gender','性别',['混合','只男','只女']],['age','年龄',['青年','中年','混合']],['ethnicity','族裔',['规则','全部东亚','全部西方']],['face','脸型',['混合','圆脸','方脸','长脸']],['glasses','眼镜',['一半','都不戴','都戴']],['hair','发型',['混合','短发','长发','卷发']],['clothing','服装',['混合','正式','休闲']],['expression','表情',['平静','微笑']],['scene','场景提示',['强','中','弱']],['object','物品占比',['≥18%','≥25%','≥35%']],['style','风格',['黑白铅笔','黑白钢笔','彩色水彩']],['background','背景',['纯白','浅灰']],['contrast','对比度',['gamma2.0','标准']],['aspect','画幅',['1:1','4:3','16:9']],['badge','名牌位置',['观众右侧','观众左侧']],['pilot','pilot',['4','6','8']]
     ].map(function(row){return selectRow(row[0],row[1],row[2],vars,setVars,enabled,setEnabled)}))):null,
    h('button',{style:Object.assign({},btn,{marginTop:6}),onClick:saveVars},'保存变量')));
   sections.push(h('div',{key:'pilot',style:card},h('b',null,'Pilot：'+state.total+' 张，先看 4 张'),h('div',{style:{display:'grid',gridTemplateColumns:'repeat(2,1fr)',gap:6,marginTop:6}},state.jobs.slice(0,4).map(function(j){return h('div',{key:j.id,style:{border:'1px solid #ddd',padding:5,borderRadius:6}},j.image_url?h(Img,{api:api,sessionId:sessionId,project:project,id:j.id,style:{width:'100%'}}):h('div',{style:{height:64,display:'flex',alignItems:'center',justifyContent:'center',fontSize:11,color:'#999'}},'无图'),h('div',{style:{fontSize:10}},j.id+' '+(j.spec.name||'')))})),h('button',{style:btn,onClick:generate},'生成 4 张 pilot'),state.pilot_approved?h('span',{style:{fontSize:11,color:'#2b6a4d'}},'pilot 已通过'):h('button',{style:btn,onClick:approve},'通过 pilot')));
   sections.push(h('div',{key:'all',style:card},h('b',null,'全部：'+state.total+'（通过 '+state.accepted+' / 待处理 '+state.pending+'）'),h('div',{style:{display:'grid',gridTemplateColumns:'repeat(4,1fr)',gap:6,marginTop:6}},state.jobs.slice(0,24).map(function(j){return h('div',{key:j.id},j.image_url?h(Img,{api:api,sessionId:sessionId,project:project,id:j.id,style:{width:'100%'}}):null,h('div',{style:{fontSize:9}},j.id))}))));
  }
 }
 if(tab==='memory'){
  var rows=[];
  if(mem){
   (mem.projectEntries||[]).forEach(function(e){rows.push(h('div',{key:'p'+e.id,style:{padding:4,borderBottom:'1px solid #eee',fontSize:11}},h('b',null,'[项目/'+e.kind+'] '),e.text,h('button',{style:btn,onClick:function(){pin('project',e.id,!e.pinned)}},e.pinned?'取消置顶':'置顶'),h('button',{style:btn,onClick:function(){forget('project',e.id)}},'删除')))});
   (mem.global||[]).forEach(function(e){rows.push(h('div',{key:'g'+e.id,style:{padding:4,borderBottom:'1px solid #eee',fontSize:11}},h('b',null,'[全局/'+e.kind+'] '),e.text,h('button',{style:btn,onClick:function(){pin('global',e.id,!e.pinned)}},e.pinned?'取消置顶':'置顶'),h('button',{style:btn,onClick:function(){forget('global',e.id)}},'删除')))});
  }
  sections.push(h('div',{key:'memory',style:card},h('b',null,'全局记忆 / 项目记忆'),
   h('div',{style:{color:'#777',fontSize:11,margin:'4px 0'}},'跨项目保存约束/风格/偏好/决策；生成和审核前会读入。不保存 API key。'),
   h('div',{style:{display:'flex',gap:6,margin:'6px 0'}},h('select',{value:memScope,onChange:function(e){setMemScope(e.target.value)}},h('option',{value:'project'},'项目'),h('option',{value:'global'},'全局')),h('select',{value:memKind,onChange:function(e){setMemKind(e.target.value)}},['constraint','style','preference','decision','reference','note'].map(function(x){return h('option',{key:x,value:x},x)})),h('input',{value:memText,onChange:function(e){setMemText(e.target.value)},placeholder:'例如：所有图必须纯白背景',style:{flex:1,padding:5}}),h('button',{style:btn,onClick:remember},'记住'),h('button',{style:btn,onClick:exportMem},'导出'),h('label',{style:{fontSize:11,cursor:'pointer'}},'导入',h('input',{type:'file',accept:'.json',style:{display:'none'},onChange:function(e){importMem(e.target.files[0])}}))),
   rows.length?h('div',{style:{maxHeight:260,overflow:'auto'}},rows):h('div',{style:{fontSize:11,color:'#999'}},'还没有记忆'),mem&&mem.context?h('div',{style:{marginTop:6,fontSize:10,color:'#666'}},'生成时会注入：'+mem.context.slice(0,4).map(function(e){return e.text.slice(0,40)}).join(' / ')):null));
 }
 if(tab==='excel'){
  sections.push(h('div',{key:'excel',style:card},h('b',null,'Excel（可选）'),h('div',{style:{color:'#777',fontSize:11,margin:'4px 0'}},'上传后可选工作表；目标说明仍是必填。列映射只影响新项目。'),h('input',{type:'file',accept:'.xlsx',onChange:function(e){upload(e.target.files[0])}}),
   excel?h('div',null,
    h('div',{style:{marginTop:6,fontSize:11}},'工作表：'),
    h('select',{value:sheet,onChange:function(e){chooseSheet(e.target.value)},style:{width:'100%',padding:4}},(excel.sheets||[]).map(function(x){return h('option',{key:x,value:x},x)})),
    h('div',{style:{marginTop:6,fontSize:11}},(etable?etable.rows:0)+' 行 / '+(etable?(etable.columns||[]).length:0)+' 列'),
    h('div',{style:{display:'grid',gridTemplateColumns:'1fr 1fr',gap:5,marginTop:6}},(etable?etable.columns||[]:[]).length?['id','item','role','name','desc','image'].map(function(k){return h('label',{key:k,style:{fontSize:10}},k+' 列',h('select',{value:mapping[k]||'',onChange:function(e){var n=Object.assign({},mapping);n[k]=e.target.value;setMapping(n)},style:{width:'100%'}},[h('option',{key:'',value:''},'（无）')].concat((etable.columns||[]).map(function(c){return h('option',{key:c,value:c},c)}))))}):null),
    h('button',{style:Object.assign({},btn,{background:'#25584c',color:'#fff',marginTop:6}),onClick:createFromExcel},'从 Excel 创建项目'),
    h('div',{style:{overflow:'auto',maxHeight:220,marginTop:6}},h('table',{style:{borderCollapse:'collapse',fontSize:10}},h('thead',null,h('tr',null,(etable?etable.columns||[]:[]).map(function(c){return h('th',{key:c,style:{border:'1px solid #ddd',padding:3}},c)}))),h('tbody',null,(etable?etable.preview||[]:[]).map(function(r,i){return h('tr',{key:i},r.map(function(c,j){return h('td',{key:j,style:{border:'1px solid #eee',padding:3}},c)}))}))))):null));
 }
 if(tab==='audit'){
  sections.push(h('div',{key:'audit',style:card},h('b',null,'灰度审计'),h('button',{style:btn,onClick:audit},'运行审计'),h('div',{style:{marginTop:6,fontSize:11}},'角色内 robust z、对比度、白底、底部、bbox、同名去重；可选模范图。'),h('div',{style:{display:'flex',gap:5,marginTop:5,flexWrap:'wrap'}},h('select',{value:refRole,onChange:function(e){setRefRole(e.target.value)}},['person','scene','object','global'].map(function(x){return h('option',{key:x,value:x},x)})),h('input',{value:refPrompt,onChange:function(e){setRefPrompt(e.target.value)},style:{flex:1,minWidth:140,padding:4}}),h('button',{style:btn,onClick:genRef},'用我的 API 生成模范图')),h('button',{style:btn,onClick:useBuiltin},'使用内置模范图（无需 API）'),h('input',{type:'file',accept:'image/png,image/jpeg',onChange:function(e){var f=e.target.files[0];if(!f)return;var r=new FileReader();r.onload=function(){api.setReference(sessionId,project,f.name,String(r.result)).then(function(x){var v=getVal(x,setMsg);if(v)setRefMsg('模范图：'+(v.files||[]).join(', '))}).catch(function(e){setMsg(friendly(e))})};r.readAsDataURL(f)}}),refMsg?h('div',{style:{fontSize:11,color:'#2b6a4d'}},refMsg):null,state?h('div',{style:{maxHeight:300,overflow:'auto',marginTop:6}},state.jobs.filter(function(j){return j.audit&&j.audit.status!=='PASS'}).map(function(j){return h('div',{key:j.id,style:{fontSize:11,padding:2}},j.id+' · '+j.audit.status+' · '+j.audit.findings)})):null));
 }
 if(tab==='review'){
  sections.push(h('div',{key:'review',style:card},h('b',null,'审核表'),state?h('table',{style:{borderCollapse:'collapse',fontSize:10}},h('tbody',null,state.jobs.slice(0,24).map(function(j){return h('tr',{key:j.id},h('td',{style:{border:'1px solid #eee',padding:4}},j.id),h('td',{style:{border:'1px solid #eee',padding:4}},j.spec.role+' / '+(j.spec.name||'')),h('td',{style:{border:'1px solid #eee',padding:4}},j.decision),h('td',{style:{border:'1px solid #eee',padding:4}},h('button',{style:btn,onClick:function(){decide(j.id,'accepted')}},'通过'),h('button',{style:btn,onClick:function(){decide(j.id,'rejected')}},'退回')))}))):null));
 }
 return h('div',{style:css},sections);
}
async function apply(ctx){await ctx.remote.$mount(manifest);var api=ctx.get('remote.stimulus');if(!api)throw new Error('stimulus remote did not mount');ctx.effect(function(){return ctx.sidebarRightTabs.register({id:ID,kind:'stimulus',priority:'builtin',title:function(){return '刺激控制台'},guide:[{id:'stimulus',order:100,title:function(){return '刺激控制台'},description:function(){return '目标优先、Excel 可选、可核对的图像刺激工作流'}}]})},'stimulus: tab');ctx.effect(function(){return ctx.slots.inject('sidebar.right.pane.tab',function(){return ctx.slots.register({name:'sidebar.right.pane.tab',key:ID,inject:function(sessionId){return {sessionId:sessionId,api:api}}},Panel)})},'stimulus: body');ctx.effect(function(){return ctx.slots.inject('sidebar.right.pane.tab.title',function(){return ctx.slots.register({name:'sidebar.right.pane.tab.title',key:ID},Title)})},'stimulus: title')}
var module={exports:{}};module.exports={apply:apply,inject:['remote','slots','sidebarRightTabs']};return module.exports;}});
