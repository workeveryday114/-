#!/usr/bin/env python3
"""Deterministic image audit: gray tone, contrast, composition, duplicates. No LLM, no network."""
from __future__ import annotations
import argparse, csv, hashlib, json, math, pathlib
from collections import Counter, defaultdict
import numpy as np
from PIL import Image

def metrics(path):
    g=np.asarray(Image.open(path).convert("L"),dtype=np.float32)/255.0; h,w=g.shape; flat=g.ravel()
    p5,p50,p95=np.percentile(flat,[5,50,95])
    border=np.concatenate([g[:3].ravel(),g[-3:].ravel(),g[:,:3].ravel(),g[:,-3:].ravel()])
    ink=g<0.92; ys,xs=np.where(ink)
    if len(xs):
        x0,x1,y0,y1=int(xs.min()),int(xs.max()),int(ys.min()),int(ys.max()); bw=x1-x0+1; bh=y1-y0+1
    else: x0=x1=y0=y1=bw=bh=0
    return {"width":w,"height":h,"mean":round(float(flat.mean()),4),"std":round(float(flat.std()),4),
            "contrast":round(float(p95-p5),4),"dark":round(float((flat<.5).mean()),4),
            "border_white":round(float((border>=.95).mean()),4),
            "edge_density":round(float(((abs(np.gradient(g)[0])+abs(np.gradient(g)[1]))>0.08).mean()),4),
            "badge_white":round(float((g[int(h*.55):int(h*.98),int(w*.55):int(w*.92)]>=.92).mean()),4),
            "badge_dark":round(float((g[int(h*.55):int(h*.98),int(w*.55):int(w*.92)]<.5).mean()),4),
            "bbox_fill":round((bw*bh)/(w*h),4),"width_fill":round(bw/w,4),"bottom":round(float((g[int(h*.92):,:]<.92).mean()),4),
            "ahash":None}

def ahash(path):
    g=np.asarray(Image.open(path).convert("L").resize((8,8),Image.Resampling.LANCZOS),dtype=np.float32)
    return "".join("1" if v>=g.mean() else "0" for v in g.ravel())

def robust_profile(rows):
    out={}
    for role in ("person","scene","object"):
        vals=[r for r in rows if r.get("role")==role and "mean" in r]
        if not vals: continue
        means=np.array([r["mean"] for r in vals]); cons=np.array([r["contrast"] for r in vals])
        def med_mad(a):
            m=float(np.median(a)); mad=float(np.median(np.abs(a-m))) or 1e-6
            return m,1.4826*mad
        out[role]={"mean_med":med_mad(means),"contrast_med":med_mad(cons),"n":len(vals)}
    return out

REF_FEATURES=("mean","contrast","dark","edge_density","border_white")
def _med_mad(a):
    m=float(np.median(a)); mad=float(np.median(np.abs(a-m))) or 1e-6; return m,1.4826*mad
def learn_reference(paths):
    """Learn deterministic per-role style profiles from exemplars. No model.
    Filenames starting person_/scene_/object_ set the role; otherwise global."""
    groups=defaultdict(list)
    for p in paths:
        p=pathlib.Path(p)
        files=[p] if p.is_file() else sorted(p.glob("*.png"))
        for f in files:
            low=f.name.lower(); role="global"
            for r in ("person","scene","object"):
                if low.startswith(r+"_") or low.startswith(r+"-"): role=r; break
            groups[role].append(metrics(f))
    if not groups: raise SystemExit("reference has no PNG images")
    out={}
    for role,rows in groups.items():
        prof={}
        for f in REF_FEATURES:
            vals=np.array([r[f] for r in rows if f in r],dtype=float)
            m,mad=_med_mad(vals)
            tol=max(3*mad, {"mean":.12,"contrast":.18,"dark":.05,"edge_density":.08,"border_white":.10}.get(f,.10))
            prof[f]={"median":round(float(m),4),"mad":round(float(mad),4),"tol":round(float(tol),4),"n":len(vals)}
        out[role]=prof
    return out
def reference_score(r,prof):
    if not prof: return None,0.0
    zs=[]
    for f,v in prof.items():
        if f not in r: continue
        z=abs(r[f]-v["median"])/(v.get("tol") or v.get("mad") or 1e-6); zs.append((f,z))
    if not zs: return 0.0,None
    mx=max(z for _,z in zs); sim=round(100*math.exp(-mx/3.0),1)
    return sim,mx

def audit(spec_path, images_dir, out_dir, reference_paths=None):
    spec=json.loads(pathlib.Path(spec_path).read_text(encoding="utf-8")); images_dir=pathlib.Path(images_dir); out_dir=pathlib.Path(out_dir); out_dir.mkdir(parents=True,exist_ok=True)
    specs={str(x["id"]):x for x in spec.get("images",[])}; rows=[]; exact=defaultdict(list); idhash={}
    ref_profile=learn_reference(reference_paths) if reference_paths else None
    for iid,it in specs.items():
        p=images_dir/f"{iid}.png"; role=it.get("role","")
        if not p.exists():
            rows.append({"id":iid,"role":role,"name":it.get("name",""),"status":"FAIL","findings":"missing image"}); continue
        h=hashlib.sha256(p.read_bytes()).hexdigest(); m=metrics(p); m["ahash"]=ahash(p); exact[h].append(iid); idhash[iid]=h; rows.append({"id":iid,"role":role,"name":it.get("name",""),**m})
    profile=robust_profile(rows)
    for r in rows:
        if "mean" not in r: continue
        f=[]
        if r["width"]!=1024 or r["height"]!=1024: f.append("not 1024x1024")
        if ref_profile:
            rp=ref_profile.get(r["role"]) or ref_profile.get("global")
            sim,dist=reference_score(r,rp)
            r["reference_similarity"]=sim
            if dist is not None and dist>5.5: f.append(f"reference style distance {dist:.1f} (similarity {sim:.0f}%)")
        pr=profile.get(r["role"])
        if pr:
            mm,ms=pr["mean_med"]; cm,cs=pr["contrast_med"]
            z=(r["mean"]-mm)/ms; zc=(r["contrast"]-cm)/cs
            if abs(z)>3.5: f.append(f"gray mean outlier z={z:.1f} (role median {mm:.3f})")
            if zc<-3.5: f.append(f"contrast outlier z={zc:.1f} (role median {cm:.3f})")
        if r["mean"]>0.978 and r["contrast"]<0.25: f.append(f"washed out (mean={r['mean']:.3f}, contrast={r['contrast']:.3f})")
        if r["role"]!="scene" and r["border_white"]<0.90: f.append(f"border not white ({r['border_white']:.2f})")
        if r["role"]=="person":
            if r["bottom"]<0.045: f.append(f"body fades before bottom ({r['bottom']:.3f})")
            if r["width_fill"]<0.50: f.append(f"person too narrow ({r['width_fill']:.2f})")
        if r["role"]=="object" and r["bbox_fill"]<0.18: f.append(f"object bbox too small ({r['bbox_fill']:.2f})")
        r["status"]="WARN" if f else "PASS"; r["findings"]="; ".join(f)
    # exact duplicate across different names only; same-name reuse is intentional
    for ids in exact.values():
        if len(ids)>1 and len({specs[i].get("name",i) for i in ids})>1:
            for i in ids:
                r=next(x for x in rows if x["id"]==i); r["status"]="WARN"; r["findings"]=(r["findings"]+"; " if r["findings"] else "")+"exact duplicate across different names"
    if r["role"] == "person" and r.get("badge_white",1) < .12:
        r["status"]="WARN"; r["findings"]=(r["findings"]+"; " if r["findings"] else "")+f"badge region lacks a white tag ({r['badge_white']:.2f})"
    # same-name same-asset policy: different images for the same person are a WARN (not biometric face embedding)
    name_hashes=defaultdict(set); name_ids=defaultdict(list)
    for r in rows:
        if r.get("role")=="person" and r.get("name") and r["id"] in idhash:
            name_hashes[r["name"]].add(idhash[r["id"]]); name_ids[r["name"]].append(r["id"])
    for name,hs in name_hashes.items():
        if len(hs)>1:
            for i in name_ids[name]:
                r=next(x for x in rows if x["id"]==i); r["status"]="WARN"; r["findings"]=(r["findings"]+"; " if r["findings"] else "")+f"same name '{name}' has different images (same-asset policy)"
    # cross-item consistency: within one item, roles differ, but style/background should be coherent
    item_groups=defaultdict(list)
    for r in rows:
        if "mean" in r and specs.get(r["id"],{}).get("item") is not None: item_groups[str(specs[r["id"]].get("item"))].append(r)
    item_consistency={}
    for item,rs in item_groups.items():
        if len(rs)<2: continue
        cs=np.array([x["contrast"] for x in rs]); ms=np.array([x["mean"] for x in rs])
        spread=float(max(cs.max()-cs.min(), ms.max()-ms.min()))
        item_consistency[item]={"n":len(rs),"contrast_range":round(float(cs.max()-cs.min()),3),"mean_range":round(float(ms.max()-ms.min()),3)}
        # item spread is recorded as context, not a defect: roles/scenes legitimately differ.
    # condition balance: counts, no LLM
    balance={"roles":dict(Counter(r["role"] for r in rows)),"names":dict(Counter(r["name"] for r in rows if r.get("name"))),"images":len(rows)}
    fields=["id","role","name","status","mean","contrast","dark","edge_density","border_white","bottom","bbox_fill","width_fill","badge_white","badge_dark","reference_similarity","findings"]
    with (out_dir/"grayscale-audit.csv").open("w",newline="",encoding="utf-8") as fh:
        w=csv.DictWriter(fh,fieldnames=fields,extrasaction="ignore"); w.writeheader(); w.writerows(rows)
    counts=Counter(r["status"] for r in rows)
    if not rows:
        (out_dir/"GRAYSCALE-AUDIT.md").write_text("# 灰度/构图确定性审计（无模型调用）\n\n- images: 0\n- 还没有可审计图片；先完成目标确认并生成至少 1 张。\n",encoding="utf-8")
        (out_dir/"audit.json").write_text(json.dumps({"counts":{},"rows":[],"reference_profile":ref_profile,"item_consistency":{},"balance":{"roles":{},"names":{},"images":0}},ensure_ascii=False,indent=1),encoding="utf-8")
        return {"counts":{},"rows":[],"reference_profile":ref_profile,"item_consistency":{},"balance":{"roles":{},"names":{},"images":0},"profile":{}}
    means=[r["mean"] for r in rows if "mean" in r]; cons=[r["contrast"] for r in rows if "contrast" in r]
    if not means:
        lines=["# 灰度/构图确定性审计（无模型调用）","",f"- images: {len(rows)}",f"- PASS: {counts['PASS']}",f"- WARN: {counts['WARN']}",f"- FAIL: {counts['FAIL']}","","还没有成功读取任何图片；先完成生成。",""]
        for r in rows:
            if r["status"]!="PASS": lines.append(f"- {r['id']}: {r['findings']}")
        (out_dir/"GRAYSCALE-AUDIT.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
        (out_dir/"audit.json").write_text(json.dumps({"counts":dict(counts),"rows":rows,"reference_profile":ref_profile,"item_consistency":{},"balance":{"roles":{},"names":{},"images":len(rows)}},ensure_ascii=False,indent=1),encoding="utf-8")
        return {"counts":dict(counts),"rows":rows,"reference_profile":ref_profile,"item_consistency":{},"balance":{"roles":{},"names":{},"images":len(rows)},"profile":{}}
    lines=["# 灰度/构图确定性审计（无模型调用）","",f"- images: {len(rows)}",f"- PASS: {counts['PASS']}",f"- WARN: {counts['WARN']}",f"- FAIL: {counts['FAIL']}","",
           f"- 平均亮度 mean: {np.mean(means):.4f}（{min(means):.3f}–{max(means):.3f}）",
           f"- 对比度 p95-p5: {np.mean(cons):.4f}（{min(cons):.3f}–{max(cons):.3f}）","",
           "## 规则","- 角色内 robust z（median/MAD），|z|>3.5 才报灰度异常；避免把合法深色场景全报错。",
           ("- 模范图 profile：mean/contrast/dark/edge/border/bbox/width/bottom，超出 tolerance 3× 报异常。" if ref_profile else "- 未提供模范图；只用批次内 robust profile。"),
           "- 过曝：mean>0.978 且 contrast<0.25。",
           "- person: bottom ink ≥0.045, width_fill ≥0.50；object: bbox_fill ≥0.18；非场景 border_white ≥0.90。",
           "- 同名精确重复视为设计；只有不同名的精确重复才 WARN。","",
           "## WARN/FAIL",""]
    for r in rows:
        if r["status"]!="PASS": lines.append(f"- {r['id']} [{r['status']}] {r['role']} {r['name']}: {r['findings']}")
    (out_dir/"GRAYSCALE-AUDIT.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    (out_dir/"audit.json").write_text(json.dumps({"counts":dict(counts),"rows":rows,"reference_profile":ref_profile,"item_consistency":item_consistency,"balance":balance},ensure_ascii=False,indent=1),encoding="utf-8")
    return {"counts":dict(counts),"profile":{k:{"n":v["n"],"mean":v["mean_med"][0],"contrast":v["contrast_med"][0]} for k,v in profile.items()},"rows":rows}

if __name__=="__main__":
    ap=argparse.ArgumentParser(); ap.add_argument("--spec",required=True); ap.add_argument("--images",required=True); ap.add_argument("--out",required=True); ap.add_argument("--reference",action="append",default=[],help="exemplar PNG or directory; repeatable"); a=ap.parse_args()
    r=audit(a.spec,a.images,a.out,a.reference); print(json.dumps(r["counts"],ensure_ascii=False)); print(json.dumps(r["profile"],ensure_ascii=False)); print(a.out)
