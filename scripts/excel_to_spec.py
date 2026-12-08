#!/usr/bin/env python3
"""Map a tabular Excel sheet to a Stimulus Control spec. No model."""
import argparse, json, pathlib, re, sys
import openpyxl

def norm_role(v):
    s=str(v or '').strip().lower()
    if any(x in s for x in ('person','人物','人','face','people')): return 'person'
    if any(x in s for x in ('scene','场景','景','place')): return 'scene'
    if any(x in s for x in ('object','物品','物','thing')): return 'object'
    return ''

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--file',required=True); ap.add_argument('--sheet',default='')
    ap.add_argument('--mapping',required=True,help='JSON: id,item,role,name,desc,image')
    ap.add_argument('--brief',default=''); ap.add_argument('--name',default='')
    ap.add_argument('--out',required=True); a=ap.parse_args()
    wb=openpyxl.load_workbook(a.file,data_only=True,read_only=True)
    ws=wb[a.sheet] if a.sheet and a.sheet in wb.sheetnames else wb[wb.sheetnames[0]]
    rows=list(ws.iter_rows(values_only=True))
    if not rows: print(json.dumps({'error':'empty sheet'})); return 1
    headers=[str(x).strip() if x is not None else '' for x in rows[0]]
    lower={h.lower():i for i,h in enumerate(headers)}
    mp={}
    raw=pathlib.Path(a.mapping)
    mpdata=json.loads(raw.read_text()) if raw.exists() else json.loads(a.mapping)
    for k,v in mpdata.items():
        if v in ('',None): continue
        if isinstance(v,int): mp[k]=v
        elif str(v).isdigit(): mp[k]=int(v)
        else: mp[k]=lower.get(str(v).lower())
    def cell(r,k):
        i=mp.get(k)
        return r[i] if i is not None and i < len(r) else None
    imgs=[]; seen=set(); used=0
    for n,r in enumerate(rows[1:],2):
        if not any(x is not None and str(x).strip() for x in r): continue
        iid=str(cell(r,'id') or f'S{used+1}').strip()
        if iid in seen: iid=f'{iid}-{used+1}'
        seen.add(iid); used+=1
        role=norm_role(cell(r,'role')) or 'object'
        name=str(cell(r,'name') or '').strip()
        desc=str(cell(r,'desc') or '').strip()
        item=cell(r,'item')
        if not desc: desc=(a.brief or '') + (f'（{name}）' if name else '')
        if not desc: desc=a.brief or f'stimulus {iid}'
        img=str(cell(r,'image') or '').strip()
        it={'id':iid,'role':role,'name':name,'desc':desc,'tags':[role]+([name] if name else [])}
        if item not in (None,''): it['item']=item
        if img: it['source_image']=img
        imgs.append(it)
    if not imgs: print(json.dumps({'error':'no non-empty data rows'})); return 1
    spec={'project':a.name or 'imported','brief':a.brief,'images':imgs}
    pathlib.Path(a.out).write_text(json.dumps(spec,ensure_ascii=False,indent=1),encoding='utf-8')
    print(json.dumps({'ok':True,'count':len(imgs),'roles':{r:sum(1 for x in imgs if x['role']==r) for r in ('person','scene','object')},'out':a.out},ensure_ascii=False))
    return 0
if __name__=='__main__': sys.exit(main())
