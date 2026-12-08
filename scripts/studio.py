#!/usr/bin/env python3
"""Generic image-stimulus studio core: spec, generation, QC, reviews, stats."""
from __future__ import annotations
import argparse, concurrent.futures, hashlib, io, json, os, pathlib, re, sys, time, urllib.request, urllib.error
from typing import Any
try:
    from PIL import Image
    import numpy as np
except Exception:
    Image = None; np = None

PACKAGE_ROOT = pathlib.Path(__file__).resolve().parents[3]
DATA_ROOT = pathlib.Path(os.environ.get("STUDIO_DATA", PACKAGE_ROOT / "data"))
PROJECTS = DATA_ROOT / "projects"
DEFAULT_BASE = "https://open.bohrium.com/openapi/model-gateway/v1"
DEFAULT_MODEL = "Doubao-Seedream-5.0-Pro"
DEFAULT_KEY = pathlib.Path.home() / ".config" / "bohrium_key.txt"
STYLE_PERSON = (
    "Delicate black-and-white hand-drawn pencil sketch illustration, fresh gentle healing "
    "character-design style: bust portrait of {desc}, front-facing, looking straight at the viewer, "
    "calm peaceful neutral expression with soft gentle eyes, standardized large composition: top of "
    "the head near the top edge, shoulders spanning most of the image width, torso solidly drawn all "
    "the way down to the very bottom edge where it is sharply cut off by the border, clothing fills the "
    "bottom edge, no fading out, no vignette, no white gradient at the bottom, no floating head, fine "
    "graphite linework with light cross-hatching, clean pure white background, no watermark, no signature, no frame."
)
STYLE_OBJECT = (
    "Delicate black-and-white hand-drawn pencil sketch illustration, fresh gentle healing style: {desc}, "
    "fine graphite linework with light cross-hatching, clean pure white background, no watermark, no signature, no frame, no text, no letters."
)

def slug(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_-]+", "-", name.strip()).strip("-").lower()
    return s or "project"

def badge_line(name: str) -> str:
    chars = " and ".join(f'"{c}"' for c in name)
    return (
        "A small white rectangular name tag with a thin black border is pinned on the person's left side "
        "of the chest, on the viewer's right side of the image. A small metal pin at the top attaches it "
        f"naturally. The tag is a standard fixed size, about one quarter of the chest width. Inside the tag "
        f"are exactly {len(name)} Chinese characters {chars}, printed horizontally side by side in this order, "
        "in large bold black printed font, all characters the same size, clearly legible."
    )

def build_prompt(item: dict[str, Any]) -> str:
    role = str(item.get("role", "person"))
    desc = str(item.get("desc", "")).strip()
    if role == "person":
        p = STYLE_PERSON.format(desc=desc)
        if item.get("badge", True) and item.get("name"):
            p += " " + badge_line(str(item["name"]))
        return p
    return STYLE_OBJECT.format(desc=desc)

def init_project(name: str, spec: dict[str, Any], image_dir: str = "", accept_all: bool = False) -> str:
    s = slug(name); d = PROJECTS / s; d.mkdir(parents=True, exist_ok=True)
    (d/"spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
    reviews = {}
    for it in spec.get("images", []):
        reviews[str(it["id"])] = {"decision": "accepted" if accept_all else "pending", "reason": "", "qc": {}, "attempts": []}
    (d/"reviews.json").write_text(json.dumps(reviews, ensure_ascii=False, indent=1), encoding="utf-8")
    project = {"name": name, "slug": s, "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "provider": {"base_url": DEFAULT_BASE, "model": DEFAULT_MODEL, "size": "1024x1024"},
               "image_dir": image_dir, "spec": "spec.json"}
    (d/"project.json").write_text(json.dumps(project, ensure_ascii=False, indent=1), encoding="utf-8")
    return s

def load_project(s: str) -> tuple[dict, dict, dict]:
    d = PROJECTS / s
    project = json.loads((d/"project.json").read_text(encoding="utf-8"))
    spec = json.loads((d/"spec.json").read_text(encoding="utf-8"))
    reviews = json.loads((d/"reviews.json").read_text(encoding="utf-8"))
    return project, spec, reviews

def image_path(project: dict, id: str) -> pathlib.Path | None:
    p = project.get("image_dir") or ""
    if p:
        base = pathlib.Path(p)
        if not base.is_absolute(): base = PACKAGE_ROOT / base
        q = base / f"{id}.png"
        if q.exists(): return q
    q = PROJECTS / project["slug"] / "outputs" / f"{id}.png"
    return q if q.exists() else None

def qc_info(path: pathlib.Path) -> dict[str, Any]:
    if Image is None: return {"valid": False, "error": "PIL missing"}
    try: im = Image.open(path).convert("RGB")
    except Exception as exc: return {"valid": False, "error": str(exc)}
    a = np.asarray(im); h,w,_ = a.shape; gray = np.asarray(im.convert("L"))
    border = np.concatenate([gray[:3].ravel(), gray[-3:].ravel(), gray[:,:3].ravel(), gray[:,-3:].ravel()])
    white = float((border>=245).mean())
    dark = gray < 180; ys,xs = np.where(dark)
    if len(xs)==0: bbox=[0,0,0,0]; fill=width_fill=bottom=0.0
    else:
        x0,x1,y0,y1=int(xs.min()),int(xs.max()),int(ys.min()),int(ys.max())
        bbox=[x0,y0,x1-x0+1,y1-y0+1]; fill=float(dark.mean()); width_fill=float((x1-x0+1)/w); bottom=float(dark[int(h*.92):,:].mean())
    return {"valid":True,"width":w,"height":h,"white_border":round(white,4),"bbox":bbox,
            "fill":round(fill,4),"width_fill":round(width_fill,4),"bottom_fill":round(bottom,4)}

def qc_status(item: dict[str, Any], info: dict[str, Any]) -> tuple[str, list[str]]:
    if not info.get("valid"): return "review", ["missing/invalid image"]
    reasons=[]
    if info["white_border"] < .80: reasons.append("white background < 0.80")
    elif info["white_border"] < .90: reasons.append("white background < 0.90")
    if item.get("role")=="person":
        if info["bottom_fill"] < .005: reasons.append("body fades before bottom (severe)")
        elif info["bottom_fill"] < .015: reasons.append("body fades before bottom")
        if info["width_fill"] < .50: reasons.append("person too narrow")
    elif item.get("role")=="object":
        if info["fill"] < .02: reasons.append("subject too small (severe)")
        elif info["fill"] < .05: reasons.append("subject too small")
    return ("review" if reasons else "accept"), reasons

def state(s: str) -> dict[str, Any]:
    project, spec, reviews = load_project(s)
    jobs=[]
    for it in spec.get("images", []):
        iid=str(it["id"]); r=reviews.get(iid,{})
        p=image_path(project,iid); info=qc_info(p) if p else {"valid":False}
        qc = {**info, **(r.get("qc") or {})}
        jobs.append({"id":iid,"spec":it,"review":r,"image_url":f"/api/image?project={s}&id={iid}" if p else None,
                     "prompt":build_prompt(it),"qc":qc,"has_image":bool(p)})
    def count(dec): return sum(1 for j in jobs if j["review"].get("decision")==dec)
    attempts=sum(len(j["review"].get("attempts") or []) for j in jobs)
    accepted=count("accepted")
    stats={"total":len(jobs),"accepted":accepted,"rejected":count("rejected"),"pending":count("pending"),
           "review":sum(1 for j in jobs if j["review"].get("decision")=="review"),
           "attempts":attempts,"attempts_per_accepted":round(attempts/accepted,2) if accepted else None,
           "generated_per_accepted":round(attempts/accepted,2) if accepted else None}
    return {"project":project,"spec":spec,"jobs":jobs,"stats":stats}

def save_reviews(s: str, reviews: dict) -> None:
    (PROJECTS/s/"reviews.json").write_text(json.dumps(reviews, ensure_ascii=False, indent=1), encoding="utf-8")

def key_value(project: dict) -> str:
    if os.environ.get("BOHRIUM_API_KEY"): return os.environ["BOHRIUM_API_KEY"]
    p=pathlib.Path(project.get("key_file") or DEFAULT_KEY).expanduser()
    if not p.exists(): raise RuntimeError(f"key not found: {p}; set BOHRIUM_API_KEY")
    return p.read_text(encoding="utf-8").strip()

def generate_one(s: str, item: dict[str, Any], project: dict, force: bool = False) -> dict[str, Any]:
    iid=str(item["id"]); out=PROJECTS/s/"outputs"; out.mkdir(parents=True, exist_ok=True)
    p=out/f"{iid}.png"
    if p.exists() and not force:
        return {"id":iid,"ok":True,"skipped":True,"path":f"outputs/{iid}.png"}
    key=key_value(project); prompt=build_prompt(item); t0=time.time()
    payload={"model":project.get("provider",{}).get("model",DEFAULT_MODEL),"prompt":prompt,
             "size":project.get("provider",{}).get("size","1024x1024"),"n":1}
    base=project.get("provider",{}).get("base_url",DEFAULT_BASE)
    try:
        req=urllib.request.Request(f"{base.rstrip('/')}/images/generations",data=json.dumps(payload).encode(),
            headers={"Authorization":f"Bearer {key}","Content-Type":"application/json"})
        with urllib.request.urlopen(req,timeout=300) as r: data=json.loads(r.read().decode())
        with urllib.request.urlopen(data["data"][0]["url"],timeout=300) as r: content=r.read()
        im=Image.open(io.BytesIO(content)).convert("RGB"); buf=io.BytesIO(); im.save(buf,format="PNG"); content=buf.getvalue()
        (out/f"{iid}.raw").write_bytes(content); p.write_bytes(content)
        return {"id":iid,"ok":True,"elapsed":round(time.time()-t0,2),"prompt_sha256":hashlib.sha256(prompt.encode()).hexdigest(),
                "image_sha256":hashlib.sha256(content).hexdigest(),"path":f"outputs/{iid}.png"}
    except Exception as exc:
        return {"id":iid,"ok":False,"elapsed":round(time.time()-t0,2),"error":str(exc)[:300]}

def generate(s: str, ids: list[str], workers: int = 4, force: bool = False) -> list[dict[str, Any]]:
    project, spec, reviews = load_project(s)
    by={str(x["id"]):x for x in spec.get("images",[])}
    results=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs={ex.submit(generate_one,s,by[i],project,force):i for i in ids if i in by}
        for fut in concurrent.futures.as_completed(futs):
            r=fut.result(); results.append(r)
            iid=r["id"]; reviews.setdefault(iid,{}).setdefault("attempts",[]).append(r)
            if r.get("ok"): reviews[iid]["decision"]="review"; reviews[iid]["reason"]="generated; needs review"
            save_reviews(s,reviews)
    return results

def run_qc(s: str) -> dict[str, Any]:
    project, spec, reviews = load_project(s); results=[]
    for it in spec.get("images",[]):
        iid=str(it["id"]); p=image_path(project,iid)
        info=qc_info(p) if p else {"valid":False}
        status, reasons = qc_status(it,info)
        reviews.setdefault(iid,{})["qc"]={"status":status,"reasons":reasons,"info":info}
        if reviews[iid].get("decision") not in ("accepted","rejected"):
            reviews[iid]["decision"]="review" if status=="review" else ("review" if not p else "pending")
        results.append({"id":iid,"status":status,"reasons":reasons,**info})
    save_reviews(s,reviews)
    return {"results":results,"state":state(s)}

def decide(s: str, iid: str, decision: str, reason: str = "") -> dict:
    project, spec, reviews=load_project(s)
    if iid not in reviews: raise KeyError(iid)
    reviews[iid]["decision"]=decision; reviews[iid]["reason"]=reason; save_reviews(s,reviews)
    return state(s)

def export_manifest(s: str) -> dict:
    project, spec, reviews=load_project(s); rows=[]
    for it in spec.get("images",[]):
        iid=str(it["id"]); p=image_path(project,iid)
        rows.append({**it,"decision":reviews.get(iid,{}).get("decision","pending"),
                     "reason":reviews.get(iid,{}).get("reason",""),
                     "attempts":len(reviews.get(iid,{}).get("attempts") or []),
                     "sha256":hashlib.sha256(p.read_bytes()).hexdigest() if p else None})
    return {"project":project,"stats":state(s)["stats"],"images":rows}

def cli(argv=None) -> int:
    ap=argparse.ArgumentParser(description=__doc__); sub=ap.add_subparsers(dest="cmd",required=True)
    i=sub.add_parser("init"); i.add_argument("--name",required=True); i.add_argument("--spec",required=True); i.add_argument("--image-dir",default=""); i.add_argument("--accept-all",action="store_true")
    g=sub.add_parser("generate"); g.add_argument("--project",required=True); g.add_argument("--ids",nargs="*"); g.add_argument("--workers",type=int,default=4); g.add_argument("--force",action="store_true")
    q=sub.add_parser("qc"); q.add_argument("--project",required=True)
    e=sub.add_parser("export"); e.add_argument("--project",required=True)
    args=ap.parse_args(argv)
    if args.cmd=="init":
        spec=json.loads(pathlib.Path(args.spec).read_text()); print(init_project(args.name,spec,args.image_dir,args.accept_all)); return 0
    if args.cmd=="generate":
        print(json.dumps(generate(args.project,args.ids or [],args.workers,args.force),ensure_ascii=False,indent=1)); return 0
    if args.cmd=="qc":
        print(json.dumps(run_qc(args.project),ensure_ascii=False,indent=1)[:2000]); return 0
    if args.cmd=="export":
        print(json.dumps(export_manifest(args.project),ensure_ascii=False,indent=1)); return 0

if __name__ == "__main__": sys.exit(cli())
