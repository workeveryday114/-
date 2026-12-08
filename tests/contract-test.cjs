/* 契约测试：client 声明的方法与 Host 注册的方法必须一一对得上（历史上 6 vs 7 参数就出过 404/白屏） */
const fs=require('fs'), path=require('path');
const PLUGIN=fs.existsSync(path.join(__dirname,'client.js'))?__dirname:path.join(__dirname,'..');
const client=fs.readFileSync(path.join(PLUGIN,'client.js'),'utf8');
const remote=fs.readFileSync(path.join(PLUGIN,'src/remote.js'),'utf8');
function params(str){ const out=[]; const re=/'([^']+)'\s*,\s*'([^']+)'/g; let m; while((m=re.exec(str))) out.push(m[1]); return out; }
// client methods 表
const cBlock=client.slice(client.indexOf('var methods={'), client.indexOf('var codec='));
const c={}; { const re=/([A-Za-z_]\w*)\s*:\s*\[((?:\[[^\]]*\]\s*,?\s*)*)\]/g; let m;
  while((m=re.exec(cBlock))) c[m[1]]=params(m[2]); }
// host REMOTE_METHODS
const hBlock=remote.slice(remote.indexOf('export const REMOTE_METHODS = {'), remote.indexOf('export function remoteDescriptors'));
const h={}; { const re=/([A-Za-z_]\w*)\s*:\s*\[((?:\[[^\]]*\]\s*,?\s*)*)\]/g; let m;
  while((m=re.exec(hBlock))) h[m[1]]=params(m[2]); }
let pass=true;
const cNames=Object.keys(c), hNames=Object.keys(h);
console.log('client 方法:', cNames.length, '| host 方法:', hNames.length);
for(const n of cNames){
  if(!(n in h)){ console.log('  ✗ client 有、host 没有:', n); pass=false; continue; }
  const a=c[n].join(','), b=h[n].join(',');
  if(a!==b){ console.log('  ✗ 参数不一致:', n, '| client:', a, '| host:', b); pass=false; }
}
const extra=hNames.filter(n=>!cNames.includes(n));
console.log('host 独有（client 未用，允许）:', extra.join(', ')||'（无）');
if(!pass) console.log('契约不一致');
else console.log('契约一致：'+cNames.length+' 个方法的参数完全对齐');
process.exit(pass?0:1);
