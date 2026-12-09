"""Prepare each official coin side separately; never paint or regenerate coin details."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
import hashlib,json
import numpy as np
import requests
from PIL import Image
from scipy import ndimage as ndi

ROOT=Path("data/coin-photos")
MANIFEST=ROOT/"manifest-v4.json"
REPORT=ROOT/"review-v4.json"
ROOT.mkdir(parents=True,exist_ok=True)
manifest=json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}
report=json.loads(REPORT.read_text()) if REPORT.exists() else {}
catalog=json.loads(Path("data/silver-catalog.json").read_text())
coins=catalog["coins"]+catalog.get("investmentCoins",[])
urls=list(dict.fromkeys(u for c in coins for u in c["photos"]))

def largest(mask):
    labels,n=ndi.label(mask)
    if not n:return None
    counts=np.bincount(labels.ravel());counts[0]=0
    return labels==counts.argmax()

def prepare(original):
    im=original.convert("RGBA")
    arr=np.array(im)
    h,w=arr.shape[:2]
    if min(w,h)<32:return None,"source-too-small"
    if np.mean(arr[:,:,3]<245)>.005:
        return im,"original-alpha"
    rgb=arr[:,:,:3].astype(np.float32)
    patches=np.concatenate([rgb[:4,:4].reshape(-1,3),rgb[:4,-4:].reshape(-1,3),
                            rgb[-4:,:4].reshape(-1,3),rgb[-4:,-4:].reshape(-1,3)])
    white=(patches.min(axis=1)>=232)&(np.ptp(patches,axis=1)<=20)
    if white.mean()<.72:return None,"review-background"
    bg=np.median(patches[white],axis=0)
    delta=np.max(np.abs(rgb-bg),axis=2)
    seed=np.zeros((h,w),bool);seed[[0,-1],:]=True;seed[:,[0,-1]]=True
    def outline(t):
        near=delta<=t
        ext=ndi.binary_propagation(seed&near,mask=near)
        return largest(ndi.binary_fill_holes(~ext))
    # Two independent thresholds: keep a conservative outline, then examine
    # how much it changes. Bright silver must not be mistaken for background.
    outer=outline(10);inner=outline(25)
    if outer is None or inner is None:return None,"review-no-outline"
    if not .15<outer.mean()<.97 or inner.mean()<.13:return None,"review-area"
    if not outer[h//2,w//2] or not inner[h//2,w//2]:return None,"review-centre"
    overlap=np.count_nonzero(outer&inner)/max(1,np.count_nonzero(outer|inner))
    if overlap<.87:return None,"review-ambiguous-rim"
    # Keep actual outline, including non-round coins. Never use a circular crop.
    # Close single-pixel gaps and smooth only at the silhouette, not the relief.
    padded=np.pad(outer,2,mode="edge")
    solid=ndi.binary_fill_holes(ndi.binary_closing(padded,iterations=1)[2:-2,2:-2])
    if np.count_nonzero(solid^outer)>max(10,outer.sum()*.025):return None,"review-shape"
    signed=ndi.distance_transform_edt(solid)-ndi.distance_transform_edt(~solid)
    signed=ndi.gaussian_filter(signed,.7)
    coverage=np.clip(.5+signed/2.2,0,1)
    coverage[solid&(signed>=1.5)]=1
    coverage[(~solid)&(signed<=-1.5)]=0
    # Preserve every interior RGB pixel. Decontaminate only semi-transparent
    # edge pixels with the measured original background, avoiding white halos.
    edge=(coverage>.04)&(coverage<.96)
    if edge.any():
        a=coverage[edge,None]
        clean=(rgb[edge]-(1-a)*bg)/np.maximum(a,.12)
        rgb[edge]=np.clip(clean,0,255)
    out=arr.copy()
    out[:,:,:3]=np.rint(rgb).astype(np.uint8)
    out[:,:,3]=np.rint(coverage*255).astype(np.uint8)
    return Image.fromarray(out,"RGBA"),"cleaned"

def process(u):
    try:
        r=requests.get(u,headers={"User-Agent":"ASIQ-SILVER catalogue sync (asiqpai.site)"},timeout=(8,18))
        r.raise_for_status()
        if len(r.content)>8_000_000:return u,False,None,"download-too-large"
        with Image.open(BytesIO(r.content)) as original:
            if original.width*original.height>4_000_000:return u,False,None,"source-too-large"
            im,status=prepare(original)
            if im is None:
                # Cache the unmodified source too, so both sides remain available
                # when the issuer's image server is temporarily slow.
                im=original.convert("RGBA")
            name=hashlib.sha256(("coin-v4:"+u).encode()).hexdigest()[:24]+".png"
            im.save(ROOT/name,optimize=True)
            return u,True,name,status
    except Exception as exc:
        print("Skipped",u,str(exc),flush=True)
        return u,False,None,"download-failed"

pending=[u for u in urls if not manifest.get(u) or not (ROOT/manifest[u]).exists()]
with ThreadPoolExecutor(max_workers=8) as pool:
    for u,ok,name,status in pool.map(process,pending):
        report[u]={"file":name,"status":status}
        if ok:manifest[u]=name
        # Save incremental checkpoints in the checkout.
        if len(report)%25==0:
            MANIFEST.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n")
            REPORT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
MANIFEST.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n")
REPORT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
from collections import Counter
print("Per-image quality report:",dict(Counter(x["status"] for x in report.values())),flush=True)
print("Cached:",len(manifest),"of",len(urls),flush=True)
