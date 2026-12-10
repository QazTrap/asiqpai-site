"""Recover complete rectangular coin photographs from the official image service.
Only publish a same-image, proportion-matched replacement; preserve cached originals."""
import hashlib
import io
import json
import re
from pathlib import Path
from urllib.parse import urlsplit
import requests
from PIL import Image, ImageOps, ImageStat, ImageChops

root = Path("data/coin-photos")
manifest_path = root / "manifest-v5.json"
catalog = json.loads(Path("data/silver-catalog.json").read_text())
manifest = json.loads(manifest_path.read_text())
session = requests.Session()
session.headers["User-Agent"] = "ASIQ-SILVER-Catalog/1.0"

def load(url):
    p = urlsplit(url)
    if p.scheme != "https" or p.hostname != "nationalbank.kz":
        raise ValueError("untrusted source")
    r = session.get(url, timeout=20)
    r.raise_for_status()
    if len(r.content) > 12_000_000:
        raise ValueError("image too large")
    im = Image.open(io.BytesIO(r.content))
    im.load()
    return im.convert("RGBA")

def white_rgb(im):
    bg = Image.new("RGBA", im.size, "white")
    return Image.alpha_composite(bg, im).convert("RGB")

def score(a, b):
    a = ImageOps.fit(white_rgb(a), (96,96), Image.Resampling.LANCZOS)
    b = ImageOps.fit(white_rgb(b), (96,96), Image.Resampling.LANCZOS)
    return sum(ImageStat.Stat(ImageChops.difference(a,b)).mean)/3

count=0
for coin in catalog["coins"]:
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*[xх×]\s*(\d+(?:[.,]\d+)?)", coin.get("diam") or "", re.I)
    if not m:
        continue
    w,h = (float(x.replace(",",".")) for x in m.groups())
    if abs(w/h-1)<.05:
        continue
    # Preserve the orientation recorded in the official coin dimensions.
    tw,th = round(w/max(w,h)*600),round(h/max(w,h)*600)
    for url in coin.get("photos",[]):
        old = manifest.get(url)
        if not old or not (root/old["file"]).exists():
            print("Missing baseline",coin["name"],url)
            continue
        baseline = Image.open(root/old["file"]).convert("RGBA")
        if abs(baseline.width/baseline.height-w/h)<.05:
            continue
        candidate = re.sub(r"/image/resize/\d+/\d+/coins/",f"/image/resize/{tw}/{th}/coins/",url)
        if candidate==url:
            continue
        try:
            im=load(candidate)
            ratio=im.width/im.height
            diff=score(im,baseline)
            print(coin["name"],baseline.size,"->",im.size,"difference",round(diff,2),candidate,flush=True)
            if abs(ratio/(w/h)-1)>.045 or min(im.size)<240 or diff>25:
                print("Rejected: incorrect proportions or image mismatch",flush=True)
                continue
            # A resized square must not simply have been stretched to a rectangle.
            squeezed=white_rgb(im).resize((96,96),Image.Resampling.LANCZOS)
            base=white_rgb(baseline).resize((96,96),Image.Resampling.LANCZOS)
            stretch=sum(ImageStat.Stat(ImageChops.difference(squeezed,base)).mean)/3
            if stretch < diff+2:
                print("Rejected: possible stretched square",flush=True)
                continue
            alpha=im.getchannel("A")
            transparent=alpha.getextrema()[0]<255
            out=io.BytesIO()
            im.save(out,format="PNG",optimize=True)
            data=out.getvalue()
            filename=hashlib.sha256(data).hexdigest()[:24]+".png"
            (root/filename).write_bytes(data)
            manifest[url]={"file":filename,"transparent":transparent,"fullFrame":True,"source":candidate}
            count+=1
        except Exception as e:
            print("Unavailable:",coin["name"],str(e),flush=True)
if count:
    manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
print("Verified full-frame replacements:",count,flush=True)
