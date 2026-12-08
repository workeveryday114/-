/* 纯函数测试：从 index.js 抠出 _sizeFor / _varDirective 求值（不依赖 DSH 运行时） */
const fs=require('fs'), path=require('path');
const PLUGIN=fs.existsSync(path.join(__dirname,'index.js'))?__dirname:path.join(__dirname,'..');
const src=fs.readFileSync(path.join(PLUGIN,'index.js'),'utf8');
function grab(name){
  const i=src.indexOf('  '+name+'(meta) {');
  const j=src.indexOf('\n  }', i);
  const body=src.slice(i+('  '+name+'(meta) {').length, j);
  return eval('(function(meta){'+body+'})');
}
const sizeFor=grab('_sizeFor'), directive=grab('_varDirective');
let pass=true;
const cases=[
  ['未保存变量',       {variables:{}}, '1024x1024', ['黑白铅笔线稿','纯白']],
  ['4:3 画幅',         {variables:{aspect:'4:3'}}, '1152x864', []],
  ['16:9 画幅',        {variables:{aspect:'16:9'}}, '1280x720', []],
  ['画幅被取消勾选',   {variables:{aspect:'16:9',_enabled:{aspect:false}}}, '1024x1024', []],
];
for(const [label,meta,sizeWanted,must] of cases){
  const got=sizeFor(meta); const d=directive(meta);
  const ok = got===sizeWanted && must.every(m=>d.includes(m));
  console.log(`  ${ok?'OK ':'✗  '} ${label.padEnd(12)} size=${got}  directive=${d.slice(0,40)}`);
  pass = pass && ok;
}
console.log(pass?'\nHost 纯函数：全部通过':'\n有失败项');
process.exit(pass?0:1);
