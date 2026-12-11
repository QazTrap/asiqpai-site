"""Append newly published silver coins, preserving existing records and images."""
import json
import re
import sys
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

BASE = "https://nationalbank.kz"
CATALOG = Path("data/silver-catalog.json")
RECENT_CATEGORY = 22
CURRENCY_SECTION = "/ru/catalog/categories/detail/60"
MAX_ARCHIVE_PAGES = 25
LABELS = {
    "дата выпуска в обращение": "date", "номинал": "face",
    "содержание металла": "metal", "вес": "weight",
    "диаметр": "diam", "размер": "diam",
    "качество изготовления": "quality", "тираж": "mintage",
}

def clean(s):
    return " ".join(str(s).split())

def norm(s):
    return unicodedata.normalize("NFKC", clean(s)).casefold()

def number(s):
    m = re.search(r"\d[\d \u00a0]*(?:[.,]\d+)?", s)
    if not m:
        raise ValueError("number not found")
    return float(re.sub(r"\s+", "", m.group()).replace(",", "."))

def key(coin):
    return (norm(coin["name"]), coin["date"], float(coin["face"]), float(coin["weight"]))

def photos_in(card, url):
    found = {}
    for tag in card.find_all(["img", "a"]):
        for attr in ("data-src", "data-original", "src", "href"):
            val = tag.get(attr)
            if not isinstance(val, str):
                continue
            full = urljoin(url, val)
            p = urlsplit(full)
            if p.scheme != "https" or p.hostname != "nationalbank.kz":
                continue
            if not re.search(r"/coins/[^/]+\.(?:png|jpe?g|webp)$", p.path, re.I):
                continue
            filename = p.path.rsplit("/", 1)[-1]
            if filename not in found or "/resize/250/250/" in p.path:
                found[filename] = full
    return list(found.values())

def parse(html, url):
    soup = BeautifulSoup(html, "html.parser")
    records = []
    for table in soup.find_all("table"):
        fields = {}
        for tr in table.find_all("tr"):
            cells = tr.find_all(["td", "th"], recursive=False)
            if len(cells) >= 2:
                label = norm(cells[0].get_text(" ", strip=True)).rstrip(":")
                if label in LABELS:
                    fields[LABELS[label]] = clean(cells[1].get_text(" ", strip=True))
        if "date" not in fields:
            continue
        if not re.search(r"\bag\b|серебро", fields.get("metal", ""), re.I):
            continue
        try:
            issued = datetime.strptime(fields["date"], "%d.%m.%Y").date()
            if not date(1993, 1, 1) <= issued <= date.today():
                continue
            face, weight = number(fields["face"]), number(fields["weight"])
            mintage = number(fields["mintage"])
            if face <= 0 or not face.is_integer() or weight <= 0 or mintage <= 0 or not mintage.is_integer():
                continue
        except (KeyError, ValueError):
            continue
        card = None
        images = []
        for parent in table.parents:
            if parent.name in ("body", "html"):
                break
            dated = [t for t in parent.find_all("table") if "дата выпуска в обращение" in norm(t.get_text(" ", strip=True))]
            if len(dated) != 1:
                break
            candidate = photos_in(parent, url)
            if len(candidate) == 2:
                card, images = parent, candidate
                break
        if card is None:
            continue
        before = []
        for node in card.find_all(string=True):
            if table in node.parents:
                break
            value = clean(node)
            if value and norm(value) not in ("пресс-релиз", "подробнее", "скачать", "image") and node.parent.name not in ("script", "style"):
                before.append(value)
        if not before:
            continue
        name = before[-1]
        if not 2 <= len(name) <= 250 or ":" in name and norm(name).startswith("дата"):
            continue
        if not fields.get("diam") or not fields.get("quality"):
            continue
        records.append(dict(name=name, date=issued.isoformat(), face=int(face), weight=weight,
                            diam=fields["diam"], mintage=int(mintage), metal=fields["metal"],
                            quality=fields["quality"], photos=images, source=url))
    return records

def currency_archive(session):
    """Walk the official currency section, including older verified silver issues."""
    incoming = []
    page, last_page = 1, 1
    seen_pages = set()
    while page <= last_page:
        url = f"{BASE}{CURRENCY_SECTION}?page={page}"
        response = session.get(url, timeout=30)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        dated = [t for t in soup.find_all("table")
                 if "дата выпуска в обращение" in norm(t.get_text(" ", strip=True))]
        fingerprint = tuple(clean(t.get_text(" ", strip=True)) for t in dated)
        if not fingerprint or fingerprint in seen_pages:
            raise RuntimeError(f"Currency archive page {page} is empty or repeated; catalogue preserved")
        seen_pages.add(fingerprint)
        for link in soup.find_all("a", href=True):
            target = urlsplit(urljoin(url, link["href"]))
            if target.scheme == "https" and target.netloc == "nationalbank.kz" and target.path == CURRENCY_SECTION:
                for p in parse_qs(target.query).get("page", []):
                    if p.isascii() and p.isdecimal():
                        last_page = max(last_page, int(p))
        if last_page > MAX_ARCHIVE_PAGES:
            raise RuntimeError("Unexpected pagination in currency archive; catalogue preserved")
        incoming.extend(parse(response.text, url))
        page += 1
    if not incoming:
        raise RuntimeError("No verified silver coins parsed from currency archive")
    return incoming


def merge(data, incoming, *, allow_historical=False):
    existing = data["coins"]
    by_key = {key(x): x for x in existing}
    photo_urls = {u for x in existing for u in x.get("photos", [])}
    newest = max(date.fromisoformat(x["date"]) for x in existing)
    cutoff = newest - timedelta(days=90)
    added, repaired = 0, 0
    for coin in incoming:
        k = key(coin)
        if k in by_key:
            old = by_key[k]
            if not old.get("photos") and len(coin["photos"]) == 2:
                old["photos"] = coin["photos"]
                photo_urls.update(coin["photos"])
                repaired += 1
            continue
        if (not allow_historical and date.fromisoformat(coin["date"]) < cutoff) or set(coin["photos"]) & photo_urls:
            continue
        existing.append(coin)
        by_key[k] = coin
        photo_urls.update(coin["photos"])
        added += 1
    if added or repaired:
        existing.sort(key=lambda x: x["date"], reverse=True)
    return added, repaired

def selftest():
    year = date.today().year
    issued = f"01.01.{year}"
    template = """<article><img src="/image/resize/250/250/coins/a.png"><img src="/image/resize/250/250/coins/b.png"><h3>TEST COIN</h3><table>
    <tr><td>Дата выпуска в обращение:</td><td>DATE</td></tr>
    <tr><td>Номинал:</td><td>1000</td></tr>
    <tr><td>Содержание металла:</td><td>Ag 925</td></tr>
    <tr><td>Вес:</td><td>31.10 г</td></tr>
    <tr><td>Диаметр:</td><td>38.61 мм</td></tr>
    <tr><td>Качество изготовления:</td><td>proof</td></tr>
    <tr><td>Тираж:</td><td>1000</td></tr></table></article>""".replace("DATE", issued)
    rows = parse(template, BASE + "/ru/catalog/categories/detail/22?page=1")
    assert len(rows) == 1 and rows[0]["name"] == "TEST COIN"
    assert rows[0]["face"] == 1000 and len(rows[0]["photos"]) == 2
    assert not parse(template.replace("Ag 925", "Au 999"), BASE)
    data = {"coins": [dict(rows[0], photos=[])]}
    assert merge(data, rows) == (0, 1)
    assert merge(data, rows) == (0, 0)
    old = dict(rows[0], name="Historical test coin", date="2003-10-01",
               photos=[BASE + "/image/coins/old-a.png", BASE + "/image/coins/old-b.png"])
    assert merge(data, [old]) == (0, 0)
    assert merge(data, [old], allow_historical=True) == (1, 0)
    assert merge(data, [old], allow_historical=True) == (0, 0)
    print("Parser, age cutoff, archive backfill and duplicate checks passed.")

def main():
    selftest()
    if "--self-test" in sys.argv:
        return
    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    if not isinstance(data.get("coins"), list) or not data["coins"]:
        raise RuntimeError("Refusing to modify an empty or invalid catalog")
    incoming = []
    session = requests.Session()
    session.headers.update({"User-Agent": "ASIQ-SILVER-Catalog-Sync/1.0"})
    for page in (1, 2):
        url = f"{BASE}/ru/catalog/categories/detail/{RECENT_CATEGORY}?page={page}"
        response = session.get(url, timeout=30)
        response.raise_for_status()
        rows = parse(response.text, url)
        if not rows:
            raise RuntimeError(f"No verified silver records parsed from {url}; no changes saved")
        incoming.extend(rows)
    archive = currency_archive(session)
    added, repaired = merge(data, incoming)
    archive_added, archive_repaired = merge(data, archive, allow_historical=True)
    added += archive_added
    repaired += archive_repaired
    print(f"Verified records: {len(incoming)} recent, {len(archive)} in currency archive; "
          f"added: {added}; photos filled: {repaired}")
    if added or repaired:
        data["updatedAt"] = datetime.now(timezone.utc).isoformat()
        CATALOG.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

if __name__ == "__main__":
    main()
