"""Create display copies of official coin photos with only edge-connected white removed."""
from collections import deque
from io import BytesIO
from pathlib import Path
import hashlib,json,requests
from PIL import Image

root=Path("data/coin-photos")
manifest_path=root/"manifest.json"
root.mkdir(parents=True,exist_ok=True)
manifest=json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
catalog=json.loads(Path("data/silver-catalog.json").read_text())
urls=list(dict.fromkeys(u for c in catalog["coins"] for u in c["photos"]))
session=requests.Session()
session.headers["User-Agent"]="ASIQ-SILVER catalogue sync (asiqpai.site)"
def remove_background(im):
    im=im.convert("RGBA")
    w,h=im.size
    pixels=im.load()
    def white(x,y):
        r,g,b,a=pixels[x,y]
        return a<8 or (min(r,g,b)>=241 and max(r,g,b)-min(r,g,b)<=14)
    corners=[pixels[x,y] for x,y in [(0,0),(w-1,0),(0,h-1),(w-1,h-1)]]
    if sum(a>245 and min(r,g,b)>=241 and max(r,g,b)-min(r,g,b)<=14 for r,g,b,a in corners)<3:return None
    visited=bytearray(w*h)
    q=deque()
    def add(x,y):
        i=y*w+x
        if not visited[i] and white(x,y):
            visited[i]=1;q.append((x,y))
    for x in range(w):add(x,0);add(x,h-1)
    for y in range(h):add(0,y);add(w-1,y)
    while q:
        x,y=q.popleft()
        for xx,yy in ((x-1,y),(x+1,y),(x,y-1),(x,y+1)):
            if 0<=xx<w and 0<=yy<h:add(xx,yy)
    count=sum(visited)
    if not .025*w*h<=count<=.7*w*h:return None
    for i,v in enumerate(visited):
        if v:
            x,y=i%w,i//w
            r,g,b,a=pixels[x,y]
            pixels[x,y]=(r,g,b,0)
    return im
# Process JPEGs first, then PNGs. Cache both unchanged and processed results.
urls.sort(key=lambda u:not u.lower().endswith((".jpg",".jpeg")))
for u in urls:
    if u in manifest and (manifest[u] is None or (root/manifest[u]).exists()):continue
    try:
        resp=session.get(u,timeout=10);resp.raise_for_status()
        if len(resp.content)>8_000_000:continue
        with Image.open(BytesIO(resp.content)) as original:
            if original.width*original.height>4_000_000:continue
            im=remove_background(original)
            if im is None:manifest[u]=None
            else:
                name=hashlib.sha256(u.encode()).hexdigest()[:24]+".png"
                im.save(root/name,optimize=True)
                manifest[u]=name
                print("Processed",u,flush=True)
    except Exception as e:print("Skipped",u,str(e),flush=True)
manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,sort_keys=True,indent=2)+"\n")
print("Processed display copies:",sum(v is not None for v in manifest.values()),"of",len(manifest),flush=True)
