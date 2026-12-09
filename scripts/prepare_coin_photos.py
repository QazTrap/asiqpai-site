"""Conservative coin-photo preparation; original pixels are never retouched."""
import hashlib,json,time,sys
from pathlib import Path
from io import BytesIO
from collections import Counter
import numpy as np
from PIL import Image,ImageDraw
from scipy import ndimage as ndi
from scipy.spatial import ConvexHull

def prepare(original):
    im=original.convert("RGBA")
    a=np.asarray(im).copy()
    h,w=a.shape[:2]
    if min(h,w)<32:return im,False,"small-source"
    if np.any(a[:,:,3]<250):return im,True,"original-alpha"
    rgb=a[:,:,:3].astype(np.int16)
    corner=np.concatenate([rgb[:4,:4].reshape(-1,3),rgb[:4,-4:].reshape(-1,3),rgb[-4:,:4].reshape(-1,3),rgb[-4:,-4:].reshape(-1,3)])
    if np.mean((corner.min(axis=1)>=242)&(np.ptp(corner,axis=1)<=10))<.94:return im,False,"non-white-background"
    bg=np.median(corner,axis=0)
    d=np.max(np.abs(rgb-bg),axis=2)
    evidence=d>=18
    labels,n=ndi.label(evidence)
    if not n:return im,False,"no-outline"
    counts=np.bincount(labels.ravel());counts[0]=0
    solid=ndi.binary_fill_holes(labels==counts.argmax())
    if not .20<solid.mean()<.93 or not solid[h//2,w//2]:return im,False,"uncertain-area"
    yy,xx=np.nonzero(solid);l,r,t,b=xx.min(),xx.max(),yy.min(),yy.max()
    if min(l,t,w-1-r,h-1-b)<1:return im,False,"touches-source-border"
    pts=np.column_stack((xx,yy));hull=ConvexHull(pts)
    mask=Image.new("L",(w,h),0);ImageDraw.Draw(mask).polygon([tuple(p) for p in pts[hull.vertices]],fill=255)
    convex=np.asarray(mask)>0
    if solid.sum()/convex.sum()<.965:return im,False,"incomplete-outline"
    cx,cy=(l+r)/2,(t+b)/2;rx,ry=(r-l+1)/2,(b-t+1)/2
    if min(rx,ry)<20:return im,False,"small-outline"
    edge=solid&~ndi.binary_erosion(solid);ey,ex=np.nonzero(edge)
    angles=np.arctan2((ey-cy)/ry,(ex-cx)/rx)
    rad=np.sqrt(((ex-cx)/rx)**2+((ey-cy)/ry)**2)
    bins=np.floor((angles+np.pi)/(2*np.pi)*72).astype(int)%72
    if len(set(bins))<72:return im,False,"incomplete-edge-support"
    if np.min([rad[bins==k].max() for k in range(72)])<.86:return im,False,"uncertain-rim"
    keep=ndi.binary_dilation(convex,iterations=2)
    if np.any(evidence&~keep):return im,False,"foreground-outside-mask"
    a[:,:,3]=np.where(keep,255,0).astype(np.uint8)
    if np.any((a[:,:,3]==0)&(d>17)):return im,False,"nonbackground-loss"
    if not np.array_equal(a[:,:,:3],np.asarray(im)[:,:,:3]):raise AssertionError("RGB modified")
    return Image.fromarray(a,"RGBA"),True,"verified-mask"

def selftest():
    a=Image.new("RGB",(250,250),"white");draw=ImageDraw.Draw(a)
    draw.ellipse((12,12,237,237),fill=(90,90,90),outline=(110,110,110),width=3)
    draw.ellipse((90,90,160,160),fill=(252,252,252))
    out,ok,_=prepare(a);x=np.asarray(out)
    assert ok and x[0,0,3]==0 and x[125,125,3]==255 and x[125,12,3]==255
    assert np.array_equal(x[:,:,:3],np.asarray(a))
    broken=a.copy();ImageDraw.Draw(broken).rectangle((170,30,249,219),fill="white")
    out,ok,_=prepare(broken);assert not ok and np.all(np.asarray(out)[:,:,3]==255)
    irregular=Image.new("RGB",(250,250),"white");ImageDraw.Draw(irregular).polygon([(25,25),(220,25),(220,80),(130,80),(130,220),(25,220)],fill="gray")
    out,ok,_=prepare(irregular);assert not ok
    transparent=a.convert("RGBA");transparent.putalpha(128);out,ok,status=prepare(transparent);assert ok and status=="original-alpha" and np.array_equal(np.asarray(out),np.asarray(transparent))
    print("PASS: intact rim, white relief, incomplete rim, nonconvex shape, original alpha")

def main():
    import requests
    from urllib.parse import urlparse
    root=Path("data/coin-photos");root.mkdir(parents=True,exist_ok=True)
    mf=root/"manifest-v5.json";rf=root/"review-v5.json"
    manifest=json.loads(mf.read_text()) if mf.exists() else {}
    report=json.loads(rf.read_text()) if rf.exists() else {}
    old=json.loads((root/"review-v4.json").read_text()) if (root/"review-v4.json").exists() else {}
    cat=json.loads(Path("data/silver-catalog.json").read_text())
    urls=list(dict.fromkeys(u for c in cat["coins"]+cat.get("investmentCoins",[]) for u in c["photos"]))
    session=requests.Session();session.headers.update({"User-Agent":"Mozilla/5.0 (compatible; ASIQ SILVER catalogue; https://asiqpai.site)","Accept":"image/*","Referer":"https://nationalbank.kz/"})
    def safe(u):
        p=urlparse(u);return p.scheme=="https" and (p.hostname=="nationalbank.kz" or (p.hostname or "").endswith(".nationalbank.kz"))
    def download(u):
        if not safe(u):raise ValueError("untrusted URL")
        for delay in (0,2,6):
            if delay:time.sleep(delay)
            try:
                with session.get(u,timeout=(5,10),stream=True) as r:
                    if not safe(r.url):raise ValueError("untrusted redirect")
                    r.raise_for_status();data=bytearray()
                    for chunk in r.iter_content(65536):
                        data.extend(chunk)
                        if len(data)>8_000_000:raise ValueError("oversized image")
                with Image.open(BytesIO(data)) as image:
                    if image.width*image.height>4_000_000:raise ValueError("oversized dimensions")
                    return image.convert("RGBA")
            except Exception as exc:last=exc
        raise last
    started=time.monotonic()
    # First reuse only cached, unaltered official originals.
    urls.sort(key=lambda u:old.get(u,{}).get("status") not in ("original-alpha","review-background"))
    for u in urls:
        if u in manifest and (root/manifest[u]["file"]).exists():continue
        try:
            prior=old.get(u,{})
            if prior.get("status") in ("original-alpha","review-background") and prior.get("file") and (root/prior["file"]).exists():
                with Image.open(root/prior["file"]) as src:original=src.convert("RGBA")
            else:
                if time.monotonic()-started>720:break
                original=download(u);time.sleep(.3)
            out,transparent,status=prepare(original)
            name=hashlib.sha256(("v5:"+u).encode()).hexdigest()[:24]+".png"
            out.save(root/name,optimize=True)
            manifest[u]={"file":name,"transparent":transparent};report[u]=status
        except Exception as exc:
            report[u]="download-or-validation-failed";print("Skipped",u,str(exc),flush=True)
            time.sleep(1)
        mf.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n")
        rf.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print("Cached",len(manifest),"of",len(urls),dict(Counter(report.values())),flush=True)

if __name__=="__main__":
    if "--selftest" in sys.argv:selftest()
    else:main()
