"""Prepare transparent display copies of official coin photos, preserving the coin relief."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
import hashlib,json
import numpy as np
import requests
from PIL import Image
from scipy import ndimage as ndi

ROOT=Path("data/coin-photos")
MANIFEST=ROOT/"manifest-v3.json"
VERSION=ROOT/"processed-v3.json"
ROOT.mkdir(parents=True,exist_ok=True)
manifest=json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}
done=set(json.loads(VERSION.read_text())) if VERSION.exists() else set()
catalog=json.loads(Path("data/silver-catalog.json").read_text())
urls=list(dict.fromkeys(u for c in catalog["coins"]+catalog.get("investmentCoins",[]) for u in c["photos"]))

def remove_background(original):
    im=original.convert("RGBA")
    arr=np.array(im)
    h,w=arr.shape[:2]
    if min(w,h)<32:return None
    rgb=arr[:,:,:3].astype(np.float32)
    alpha=arr[:,:,3]
    # Genuine transparent PNGs remain unchanged.
    if np.mean(alpha<245)>.005:return None
    corners=np.concatenate([rgb[:3,:3].reshape(-1,3),rgb[:3,-3:].reshape(-1,3),
                            rgb[-3:,:3].reshape(-1,3),rgb[-3:,-3:].reshape(-1,3)])
    neutral=(corners.min(axis=1)>=239)&(np.ptp(corners,axis=1)<=15)
    if neutral.mean()<.68:return None
    bg=np.median(corners[neutral],axis=0)
    delta=np.max(np.abs(rgb-bg),axis=2)
    # Edge-connected background only; bright relief inside the coin is protected.
    seed=np.zeros((h,w),bool)
    seed[[0,-1],:]=True
    seed[:,[0,-1]]=True
    near=delta<=25
    exterior=ndi.binary_propagation(seed&near,mask=near)
    if not .012<=exterior.mean()<=.78:return None
    candidate=ndi.binary_fill_holes(~exterior)
    labels,n=ndi.label(candidate)
    if n==0:return None
    counts=np.bincount(labels.ravel());counts[0]=0
    solid=labels==counts.argmax()
    if solid.mean()<.18 or solid.mean()>.985:return None
    if not solid[h//2,w//2]:return None
    # Accept only a well-defined, nearly circular/elliptical silhouette.
    # If white metal merges into the background, or the coin is irregular,
    # keep the issuer's unaltered original rather than inventing an edge.
    yy0,xx0=np.nonzero(solid)
    left,right=xx0.min(),xx0.max()
    top,bottom=yy0.min(),yy0.max()
    if min(left,top,w-1-right,h-1-bottom)<2:return None
    cx,cy=(left+right)/2,(top+bottom)/2
    rx,ry=(right-left+1)/2,(bottom-top+1)/2
    if min(rx,ry)<16 or not .90<=rx/ry<=1.11:return None
    gy,gx=np.ogrid[:h,:w]
    ellipse=((gx-cx)/rx)**2+((gy-cy)/ry)**2<=1
    union=np.count_nonzero(ellipse|solid)
    if not union or np.count_nonzero(ellipse&solid)/union<.985:return None
    boundary=solid&~ndi.binary_erosion(solid)
    by,bx=np.nonzero(boundary)
    radial=np.sqrt(((bx-cx)/rx)**2+((by-cy)/ry)**2)
    if np.quantile(np.abs(radial-1),.99)>.025:return None
    # Do not reconstruct clipped rims; only close tiny pixel-level breaks.
    padded=np.pad(solid,3,mode="edge")
    solid=ndi.binary_closing(padded,iterations=1)[3:-3,3:-3]
    solid=ndi.binary_fill_holes(solid)
    if np.count_nonzero(ellipse ^ solid)/union>.015:return None
    # Smooth the silhouette at subpixel scale, and remove white matte from
    # semi-transparent boundary pixels only. All opaque interior RGB is unchanged.
    signed=ndi.distance_transform_edt(solid)-ndi.distance_transform_edt(~solid)
    coverage=np.clip(.5+ndi.gaussian_filter(signed,sigma=.65)/1.9,0,1)
    coverage[solid & (signed>=2)]=1
    coverage[(~solid)&(signed<=-2)]=0
    if np.mean(coverage<.01)<.012 or np.mean(coverage>.99)<.15:return None
    edge=(coverage>.01)&(coverage<.99)
    if edge.any():
        a=coverage[edge,None]
        rgb[edge]=np.clip((rgb[edge]-(1-a)*bg)/np.maximum(a,.08),0,255)
    out=np.empty_like(arr);out[:,:,:3]=np.rint(rgb).astype(np.uint8)
    out[:,:,3]=np.rint(coverage*255).astype(np.uint8)
    return Image.fromarray(out,"RGBA")

def process(u):
    try:
        response=requests.get(u,headers={"User-Agent":"ASIQ-SILVER catalogue sync (asiqpai.site)"},timeout=(6,12))
        response.raise_for_status()
        if len(response.content)>8_000_000:return u,False,None
        with Image.open(BytesIO(response.content)) as original:
            if original.width*original.height>4_000_000:return u,False,None
            im=remove_background(original)
            if im is None:return u,True,None
            name=hashlib.sha256(("strict-v3:"+u).encode()).hexdigest()[:24]+".png"
            im.save(ROOT/name,optimize=True)
            return u,True,name
    except Exception as e:
        print("Skipped",u,str(e),flush=True)
        return u,False,None

# Existing edited JPEGs first. New filenames prevent stale browser/CDN caches.
pending=[u for u in urls if u not in done or (manifest.get(u) and not (ROOT/manifest[u]).exists())]
pending.sort(key=lambda u:(not bool(manifest.get(u)),not u.lower().endswith((".jpg",".jpeg"))))
with ThreadPoolExecutor(max_workers=5) as pool:
    for u,ok,name in pool.map(process,pending):
        if not ok:continue
        manifest[u]=name
        done.add(u)
MANIFEST.write_text(json.dumps(manifest,ensure_ascii=False,sort_keys=True,indent=2)+"\n")
VERSION.write_text(json.dumps(sorted(done),ensure_ascii=False,indent=2)+"\n")
print("Version 3 checked:",len(done),"transparent copies:",sum(v is not None for v in manifest.values()),flush=True)
