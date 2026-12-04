import hashlib,json,pathlib,re,sys
R=pathlib.Path(__file__).resolve().parent
ok=[];bad=[]
def chk(n,c,d=''):
 (ok if c else bad).append((n,d)); print(('[PASS] ' if c else '[FAIL] ')+n+((' — '+d) if d else ''))
imgs=sorted((R/'actual/images').glob('*.png')); exp={f'G{i}-{j}' for i in range(1,49) for j in range(1,5)}
chk('192 images',len(imgs)==192,str(len(imgs))); chk('ids exact',{p.stem for p in imgs}==exp)
man=json.load(open(R/'actual/manifest.json')); chk('manifest 192',len(man.get('images',[]))==192)
chk('author accepted',man.get('accepted_by_author') is True)
chk('native index',(R/'plugin/stimulus-control/index.js').exists()); chk('native client',(R/'plugin/stimulus-control/client.js').exists()); chk('typert',(R/'plugin/stimulus-control/src/remote.js').exists())
chk('savings',(R/'SAVINGS.md').exists() and '611' in (R/'SAVINGS.md').read_text())
chk('audit json',(R/'actual/audit/audit.json').exists())
chk('samples 8',len(list((R/'samples/images').glob('*.png')))==8)
chk('project data',(R/'data/projects/vwp-final-192/reviews.json').exists())
text=''
for p in list(R.rglob('*.md'))+list(R.rglob('*.json'))+list(R.rglob('*.py'))+list(R.rglob('*.js')):
 try:text+=p.read_text(errors='replace')
 except:pass
chk('no key',not re.search(r'cpk_[A-Za-z0-9_-]{20,}',text)); chk('no transcript',not any(p.suffix=='.jsonl' for p in R.rglob('*'))); chk('no private path',('/home/'+'undergraduate-xing') not in text)
print(f'\n{len(ok)}/{len(ok)+len(bad)} checks passed'); sys.exit(0 if not bad else 1)
