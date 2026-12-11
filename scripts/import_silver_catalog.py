"""Import the public silver coin catalogue; never replace good data with partial data."""
import datetime as dt
import json
import re
import time
from pathlib import Path
from urllib.parse import urljoin,urlparse
import requests
from bs4 import BeautifulSoup

from sync_silver_catalog import currency_archive, merge as merge_verified

BASE="https://nationalbank.kz/ru/catalog/categories/detail/22"
OUT=Path("data/silver-catalog.json")
session=requests.Session()
session.headers["User-Agent"]="ASIQ-SILVER catalogue sync (asiqpai.site)"
def norm(s): return " ".join(s.split())
def number(s):
    m=re.search(r"\d+(?:[.,]\d+)?",s.replace(" ","").replace("\u00a0",""))
    return float(m.group().replace(",",".")) if m else None
def getpage(url):
    r=session.get(url,timeout=35);r.raise_for_status()
    return BeautifulSoup(r.content,"html.parser")
def safeurl(src,base):
    if not src:return None
    u=urljoin(base,src)
    p=urlparse(u)
    return u if p.scheme=="https" and (p.hostname=="nationalbank.kz" or (p.hostname or "").endswith(".nationalbank.kz")) else None
def parse(soup,url):
    labels={"Дата выпуска в обращение":"date","Номинал":"face","Содержание металла":"metal","Вес":"weight","Диаметр":"diam","Размер":"diam","Качество изготовления":"quality","Тираж":"mintage"}
    result=[]
    for tr in soup.find_all("tr"):
        cells=tr.find_all(["td","th"],recursive=False)
        if len(cells)<2 or not norm(cells[0].get_text(" ",strip=True)).startswith("Дата выпуска в обращение"):continue
        table=tr.find_parent("table")
        if table is None:continue
        fields={}
        for row in table.find_all("tr"):
            c=row.find_all(["td","th"],recursive=False)
            if len(c)<2:continue
            k=norm(c[0].get_text(" ",strip=True)).rstrip(":")
            if k in labels:fields[labels[k]]=norm(c[1].get_text(" ",strip=True))
        try:
            date=dt.datetime.strptime(fields["date"],"%d.%m.%Y").date().isoformat()
            face=number(fields["face"]);weight=number(fields["weight"])
            metal=fields["metal"]
            if not re.search(r"\bAg\b|серебро",metal,re.I) or not face or not weight:continue
        except (KeyError,ValueError):continue
        # Ascend only within one coin card. Never borrow images from adjacent coins.
        card=table
        for parent in table.parents:
            if parent.name in ("body","html") or len(parent.find_all("table"))!=1:break
            card=parent
            if len(parent.find_all("img"))>=2:break
        photos=[]
        for img in card.find_all("img"):
            src=img.get("data-src") or img.get("data-original") or img.get("src")
            u=safeurl(src,url)
            if u and u not in photos and not re.search(r"logo|icon|placeholder|spinner|\.svg(?:\?|$)",u,re.I):photos.append(u)
        if len(photos)!=2:photos=[]
        name=None
        for tag in card.find_all(["h2","h3","h4","h5","h6","p","strong","b","div","span","a"]):
            if tag.find_parent("table") or tag.find(["div","p","h2","h3","h4","table"]):continue
            t=norm(tag.get_text(" ",strip=True))
            if t and len(t)<=180 and re.search(r"[A-Za-zА-Яа-яЁёӘәІіҢңҒғҮүҰұҚқӨө]",t) and t not in labels and t not in fields.values() and not re.search(r"^image$|^фото|^подробнее|^скачать|^пресс[\\s–—-]*релиз|^описание$|^овал:",t,re.I):
                name=t;break
        if not name:continue
        mintage=number(fields.get("mintage",""))
        result.append({"name":name,"date":date,"face":int(face),"weight":weight,"diam":fields.get("diam",""),"mintage":int(mintage) if mintage else None,"metal":metal,"quality":fields.get("quality",""),"photos":photos,"source":url})
    return result
def investment_coins():
    """Match each official investment card by issue date, denomination and quality."""
    result=[]
    expected={}
    for date,qualities in (("2023-11-08",("proof","uncirculated")),("2020-08-17",("",)),("2009-11-27",("",))):
        for quality in qualities:
            for face,weight in ((1,31.1),(2,62.2),(5,155.5),(10,311)):
                expected[(date,face,quality)]=weight
    for category in (78,8):
        url=f"https://nationalbank.kz/ru/catalog/categories/detail/{category}"
        for row in parse(getpage(url),url):
            quality=row["quality"].lower().strip() if category==78 else ""
            key=(row["date"],row["face"],quality)
            if key not in expected:continue
            if abs(row["weight"]-expected[key])>.001 or not re.search(r"999[.,]9",row["metal"]):
                raise RuntimeError(f"Unexpected investment specifications: {key}")
            if len(row["photos"])!=2 or len(set(row["photos"]))!=2:
                raise RuntimeError(f"Missing official photo pair: {key}")
            if any((r["date"],r["face"],r["quality"])==key for r in result):
                raise RuntimeError(f"Duplicate investment coin: {key}")
            row["quality"]=quality
            result.append(row)
    if len(result)!=16 or {(r["date"],r["face"],r["quality"]) for r in result}!=set(expected):
        raise RuntimeError(f"Investment catalogue incomplete: {len(result)} of 16")
    return sorted(result,key=lambda r:(r["date"],r["quality"],r["face"]),reverse=True)

def main():
    rows=[];seen=set()
    for page in range(1,51):
        url=BASE if page==1 else BASE+"?page="+str(page)
        items=parse(getpage(url),url)
        if not items:
            if page<=25:raise RuntimeError(f"Page {page}: no parseable coins; existing catalogue preserved")
            break
        fresh=[]
        for row in items:
            key=tuple(row["photos"]) if row["photos"] else (row["name"],row["date"],row["face"],row["weight"],row["metal"])
            if key not in seen:seen.add(key);fresh.append(row)
        if not fresh:
            if page<=25:raise RuntimeError(f"Pagination repeated at {page}")
            break
        rows.extend(fresh);print("Page",page,"new",len(fresh),"photos",sum(bool(r["photos"]) for r in fresh),flush=True)
        time.sleep(1)
    # Include verified historical currency coins before the no-loss checks.
    archive = currency_archive(session)
    added, repaired = merge_verified({"coins": rows}, archive, allow_historical=True)
    print(f"Currency archive: {len(archive)} verified, {added} added, {repaired} photos filled")
    if any(re.search(r"^пресс[\s–—-]*релиз",row["name"],re.I) for row in rows):raise RuntimeError("Invalid coin name")
    if len(rows)<200:raise RuntimeError(f"Only {len(rows)} rows; refusing partial catalogue")
    if sum(len(r["photos"])==2 for r in rows)<len(rows)*.7:raise RuntimeError("Photo extraction incomplete; refusing to publish")
    if OUT.exists():
        prev=json.loads(OUT.read_text())
        if len(rows)<len(prev.get("coins",[])):raise RuntimeError("Unexpected catalogue shrink")
        old_photos={tuple(x["photos"]) for x in prev.get("coins",[]) if x.get("photos")}
        new_photos={tuple(x["photos"]) for x in rows if x.get("photos")}
        if not old_photos.issubset(new_photos):raise RuntimeError("Some existing coin image pairs disappeared; preserving previous catalogue")
    OUT.parent.mkdir(exist_ok=True)
    previous=json.loads(OUT.read_text()) if OUT.exists() else {}
    try:
        investments=investment_coins()
        print("Investment coin photo pairs:",len(investments),flush=True)
    except Exception as exc:
        print("Investment sync failed; preserving previous photo pairs:",exc,flush=True)
        investments=previous.get("investmentCoins",[])
    payload={"source":BASE,"coins":rows,"investmentCoins":investments}
    if previous.get("coins")==rows and previous.get("investmentCoins",[])==investments:return
    payload["updatedAt"]=dt.datetime.now(dt.timezone.utc).isoformat()
    OUT.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
if __name__=="__main__":main()
