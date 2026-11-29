"""Scanner de restock Pokémon.

Lit docs/data/watch.json (ce que tu surveilles), interroge les sites lisibles,
écrit docs/data/status.json + docs/data/history.json et envoie une alerte
Discord quand un produit surveillé repasse en stock (ou en précommande).

Règles de politesse : on respecte les « Disallow » des robots.txt (pas de pages
de recherche), on attend entre deux requêtes et on ne contourne aucune
protection anti-robot. Un site qui bloque est simplement marqué « bloqué ».
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "docs" / "data"
WATCH_FILE = DATA / "watch.json"
STATUS_FILE = DATA / "status.json"
HISTORY_FILE = DATA / "history.json"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
DELAY = 1.5          # secondes entre deux requêtes sur un même site
TIMEOUT = 25
MAX_HISTORY = 4000   # événements gardés au total

IN_STOCK, PREORDER, STORE_ONLY, OUT, UNKNOWN = (
    "in_stock", "preorder", "store_only", "out_of_stock", "unknown")
AVAILABLE = {IN_STOCK, PREORDER}

session = requests.Session()
session.headers.update({"User-Agent": UA, "Accept-Language": "fr-FR,fr;q=0.9"})
_last_hit: dict[str, float] = {}


class Blocked(Exception):
    """Le site refuse les robots (403, page de défi, etc.)."""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def norm(text: str) -> str:
    """minuscules, sans accents, ponctuation -> espaces."""
    text = unicodedata.normalize("NFKD", html.unescape(text or ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace("ᵉ", "e")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def parse_price(raw) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    m = re.search(r"(\d+(?:[.,]\d{1,2})?)", str(raw).replace(" ", " ").replace(" ", ""))
    return float(m.group(1).replace(",", ".")) if m else None


def fetch(url: str) -> str:
    host = urlparse(url).netloc
    wait = DELAY - (time.time() - _last_hit.get(host, 0))
    if wait > 0:
        time.sleep(wait)
    _last_hit[host] = time.time()
    r = session.get(url, timeout=TIMEOUT, allow_redirects=True)
    body = r.text
    if r.status_code in (403, 429, 503) or "_Incapsula_Resource" in body or len(body) < 3000:
        raise Blocked(f"HTTP {r.status_code}, {len(body)} octets")
    r.raise_for_status()
    return body


def product(site: str, title: str, url: str, status: str, price=None, image=None, note=None) -> dict:
    return {
        "site": site,
        "title": html.unescape(title or "").strip(),
        "url": url,
        "status": status,
        "price": parse_price(price),
        "image": image,
        "note": note,
    }


# ---------------------------------------------------------------- JouéClub
# Liste Pokémon (avec stock Web / magasin) + fiches 30 ans citées dans l'article
# JouéClub. Quand un produit n'est plus vendu, JouéClub redirige sa fiche vers la
# page Pokémon : on surveille donc aussi le retour en ligne de ces fiches.
JC_PAGES = "https://www.joueclub.fr/nos-heros/pokemon.html?pageNumber-3={n}"
JC_ARTICLE = "https://www.joueclub.fr/contenu/pokemon-30-ans.html"


def fetch_no_redirect(url: str) -> tuple[int, str, str]:
    host = urlparse(url).netloc
    wait = DELAY - (time.time() - _last_hit.get(host, 0))
    if wait > 0:
        time.sleep(wait)
    _last_hit[host] = time.time()
    r = session.get(url, timeout=TIMEOUT, allow_redirects=False)
    if r.status_code in (403, 429, 503) or "_Incapsula_Resource" in r.text:
        raise Blocked(f"HTTP {r.status_code}")
    return r.status_code, r.headers.get("Location", ""), r.text


def _title_from_slug(url: str) -> str:
    slug = url.rsplit("/", 1)[-1].removesuffix(".html")
    slug = re.sub(r"-\d{8,}$", "", slug)
    return slug.replace("-", " ").upper().replace("30EME", "30ÈME")


def scan_joueclub_fiches(seen: set) -> list[dict]:
    article = fetch(JC_ARTICLE)
    urls = sorted({u.replace("\\/", "/") for u in
                   re.findall(r"https:(?:\\/\\/|//)www\.joueclub\.fr(?:\\/|/)pokemon(?:\\/|/)[^\"'\\ <]+?\.html", article)})
    out = []
    for url in urls:
        if url in seen:
            continue
        code, loc, body = fetch_no_redirect(url)
        if code in (301, 302, 303, 307, 308):
            out.append(product("joueclub", _title_from_slug(url), url, OUT,
                               note="Fiche retirée (redirige vers la page Pokémon)"))
            continue
        status, price, title = parse_generic(body)
        if status == UNKNOWN:
            status = IN_STOCK
        out.append(product("joueclub", title or _title_from_slug(url), url, status, price,
                           note="Fiche de nouveau en ligne : vérifie vite"))
    return out


def scan_joueclub(_watch) -> list[dict]:
    out, seen = [], set()
    for n in range(1, 7):
        page = fetch(JC_PAGES.format(n=n) if n > 1 else JC_PAGES.split("?")[0])
        found = 0
        for card in re.split(r'<div class="product"><div class="product__content">', page)[1:]:
            m = re.search(r'class="product__title-card[^"]*"[^>]*title="([^"]+)"[^>]*href="([^"]+)"', card)
            if not m:
                continue
            title, url = m.group(1), m.group(2)
            if url in seen:
                continue
            seen.add(url)
            found += 1
            price = re.search(r'class="price-value">\s*([^<]+)<', card)
            img = re.search(r'<img src="([^"]+)"', card)
            web = re.search(r'u-color-(success|danger)">[^<]*</span><span class="text">Web', card)
            store = re.search(r'u-color-(success|danger)">[^<]*</span><span class="text">En magasin', card)
            web_ok = bool(web and web.group(1) == "success")
            store_ok = bool(store and store.group(1) == "success")
            status = IN_STOCK if web_ok else (STORE_ONLY if store_ok else OUT)
            if not web and not store:
                status = UNKNOWN
            out.append(product("joueclub", title, url, status,
                               price.group(1) if price else None,
                               img.group(1) if img else None,
                               "Dispo en magasin" if store_ok else None))
        if found == 0:
            break
    return out + scan_joueclub_fiches(seen)


# ---------------------------------------------------------- La Grande Récré
LGR_PAGES = "https://www.lagranderecre.fr/jouet-pokemon.html?pageNumber-1={n}"


def _json_blobs(page: str):
    dec = json.JSONDecoder()
    for m in re.finditer(r"window\.__change\['[^']+'\]\s*=\s*", page):
        try:
            obj, _ = dec.raw_decode(page[m.end():])
            yield obj
        except ValueError:
            continue


def _walk_products(obj, acc):
    if isinstance(obj, dict):
        if isinstance(obj.get("stock"), dict) and "common" in obj:
            acc.append(obj)
        for v in obj.values():
            _walk_products(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            _walk_products(v, acc)


def parse_proximis(site: str, page: str) -> list[dict]:
    raw: list[dict] = []
    for blob in _json_blobs(page):
        _walk_products(blob, raw)
    out = []
    for p in raw:
        common = p.get("common") or {}
        url = ((common.get("URL") or {}).get("canonical")) or ""
        if not url:
            continue
        stock = p.get("stock") or {}
        web = stock.get("webStore") or {}
        label = (web.get("thresholdTitle") or stock.get("thresholdTitle") or "")
        button = ((p.get("cartBox") or {}).get("allCategories") or {}).get("button") or ""
        lab = norm(label + " " + button)
        if "precommand" in lab:
            status = PREORDER
        elif web.get("available") or (web.get("availableInSelectedVariant")):
            status = IN_STOCK
        elif web:
            status = OUT
        else:
            status = UNKNOWN
        price = ((p.get("mergedPrice") or p.get("price") or {}).get("valueWithTax"))
        visuals = common.get("visuals") or [{}]
        out.append(product(site, common.get("title", ""), url, status, price,
                           visuals[0].get("listItem"), label or None))
    return out


def scan_lgr(_watch) -> list[dict]:
    out, seen = [], set()
    for n in range(1, 5):
        page = fetch(LGR_PAGES.format(n=n) if n > 1 else LGR_PAGES.split("?")[0])
        new = [p for p in parse_proximis("lgr", page) if p["url"] not in seen]
        for p in new:
            seen.add(p["url"])
        out += new
        if not new:
            break
    return out


# ------------------------------------------------------------------ Philibert
PHIL_LIST = "https://www.philibertnet.com/fr/212-pokemon?page={n}"
PHIL_MAX_DETAIL = 25   # fiches produit vérifiées par passage (seulement celles qui t'intéressent)


def phil_detail_status(page: str) -> tuple[str, str | None]:
    i = page.find('id="add-to-cart-or-refresh"')
    seg = page[i:i + 20000] if i >= 0 else page
    m = re.search(r'<button([^>]*)>(?:(?!</button>).)*?btn-label[^>]*>\s*([^<]+?)\s*<', seg, re.S)
    if not m:
        return UNKNOWN, None
    attrs, label = m.group(1), html.unescape(m.group(2))
    lab = norm(label)
    if "disabled" in attrs or any(w in lab for w in ("indisponible", "rupture", "alerte", "avert", "prevenir")):
        return OUT, label
    if "precommand" in lab:
        return PREORDER, label
    if "ajouter" in lab:
        return IN_STOCK, label
    return UNKNOWN, label


def scan_philibert(watch) -> list[dict]:
    listing, seen = [], set()
    for n in range(1, 5):
        page = fetch(PHIL_LIST.format(n=n) if n > 1 else PHIL_LIST.split("?")[0])
        found = 0
        for card in page.split('class="product-card shadow')[1:]:
            m = re.search(r'href="(/fr/pokemon/[^"]+\.html)">([^<]+)</a>', card)
            if not m:
                continue
            url = urljoin("https://www.philibertnet.com", m.group(1))
            if url in seen:
                continue
            seen.add(url)
            found += 1
            price = re.search(r'class="product-card__price [^"]*">\s*([^<]+)<', card)
            img = re.search(r'<img class="product-card__thumb[^"]*"[^>]*src="([^"]+)"', card)
            listing.append(product("philibert", m.group(2), url, UNKNOWN,
                                   price.group(1) if price else None, img.group(1) if img else None))
        if found == 0:
            break
    # Le stock n'est pas dans la liste : on ouvre seulement les fiches qui t'intéressent.
    wanted = [p for p in listing if match_watch(p, watch)][:PHIL_MAX_DETAIL]
    for p in wanted:
        try:
            p["status"], p["note"] = phil_detail_status(fetch(p["url"]))
        except Exception as exc:  # une fiche en erreur ne bloque pas le reste
            p["note"] = f"erreur : {exc}"[:120]
    return listing


# ------------------------------------------- Fiches ajoutées à la main (Auchan…)
def parse_generic(page: str) -> tuple[str, float | None, str | None]:
    """Lit schema.org (JSON-LD ou microdonnées) d'une fiche produit."""
    avail, price, title = None, None, None
    for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(m.group(1).strip())
        except ValueError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data])
        for it in items:
            if isinstance(it, dict) and "Product" in str(it.get("@type")):
                title = title or it.get("name")
                offers = it.get("offers")
                offers = offers[0] if isinstance(offers, list) and offers else offers
                if isinstance(offers, dict):
                    avail = avail or offers.get("availability")
                    price = price or offers.get("price") or offers.get("lowPrice")
    if not avail:
        m = re.search(r'itemprop="availability"[^>]*(?:content|href)="([^"]+)"', page) or \
            re.search(r'(?:content|href)="(https?://schema\.org/\w+)"[^>]*itemprop="availability"', page)
        avail = m.group(1) if m else None
    if price is None:
        m = re.search(r'itemprop="price"[^>]*content="([^"]+)"', page) or \
            re.search(r'property="product:price:amount"[^>]*content="([^"]+)"', page)
        price = m.group(1) if m else None
    if not title:
        m = re.search(r'<meta property="og:title" content="([^"]+)"', page) or re.search(r"<title>([^<]+)", page)
        title = m.group(1) if m else None
    a = (avail or "").lower()
    if "preorder" in a or "presale" in a:
        status = PREORDER
    elif "instock" in a or "limitedavailability" in a or "onlineonly" in a:
        status = IN_STOCK
    elif "instoreonly" in a:
        status = STORE_ONLY
    elif a:
        status = OUT
    else:
        status = UNKNOWN
    return status, parse_price(price), title


def scan_custom(watch) -> list[dict]:
    out = []
    for item in watch.get("customUrls", []):
        url = item.get("url", "")
        if not url.startswith("https://"):
            continue
        site = urlparse(url).netloc.replace("www.", "")
        try:
            status, price, title = parse_generic(fetch(url))
            out.append(product(site, item.get("label") or title or url, url, status, price,
                               note=None if status != UNKNOWN else "Stock illisible sur cette page"))
        except Blocked as exc:
            out.append(product(site, item.get("label") or url, url, UNKNOWN, note=f"Site bloqué ({exc})"))
        except Exception as exc:
            out.append(product(site, item.get("label") or url, url, UNKNOWN, note=f"Erreur : {exc}"[:120]))
    return out


SOURCES = {
    "joueclub": ("JouéClub", scan_joueclub),
    "lgr": ("La Grande Récré", scan_lgr),
    "philibert": ("Philibert", scan_philibert),
}


# ------------------------------------------------------------------- Filtres
def _terms(expr: str) -> list[str]:
    return [norm(t) for t in expr.split("|") if norm(t)]


def _contains(text: str, term: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text) is not None


def match_one(p: dict, w: dict) -> bool:
    if not w.get("enabled", True):
        return False
    t = norm(p["title"])
    sites = w.get("sites") or []
    if sites and p["site"] not in sites:
        return False
    for group in w.get("keywords", []):           # chaque groupe doit matcher
        if not any(_contains(t, term) for term in _terms(group)):
            return False
    for bad in w.get("exclude", []):
        if any(_contains(t, term) for term in _terms(bad)):
            return False
    return bool(w.get("keywords"))


def matching_watches(p: dict, watch: dict) -> list[dict]:
    return [w for w in watch.get("watches", []) if match_one(p, w)]


def match_watch(p: dict, watch: dict) -> bool:
    return bool(matching_watches(p, watch))


def price_ok(p: dict, w: dict) -> bool:
    mx = w.get("maxPrice")
    return not mx or p["price"] is None or p["price"] <= float(mx)


# ------------------------------------------------------------------- Discord
def send_discord(alerts: list[dict]) -> None:
    hook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not alerts or not hook:
        if alerts:
            print(f"[discord] {len(alerts)} alerte(s) mais DISCORD_WEBHOOK_URL absent")
        return
    if not re.match(r"^https://(discord|discordapp)\.com/api/webhooks/\d+/[\w-]+$", hook):
        print("[discord] URL de webhook invalide, envoi annulé")
        return
    labels = {IN_STOCK: "🟢 EN STOCK", PREORDER: "🟡 PRÉCOMMANDE", STORE_ONLY: "🔵 EN MAGASIN"}
    for i in range(0, len(alerts), 10):  # 10 embeds max par message
        embeds = []
        for a in alerts[i:i + 10]:
            price = f"{a['price']:.2f} €".replace(".", ",") if a["price"] is not None else "prix ?"
            embeds.append({
                "title": a["title"][:250],
                "url": a["url"],
                "description": f"**{labels.get(a['status'], a['status'])}** · {price}\n"
                               f"{a['siteName']} · suivi : {a['watch']}",
                "color": 0x3BD671 if a["status"] == IN_STOCK else 0xF5B83D,
                **({"thumbnail": {"url": a["image"]}} if a.get("image", "") and a["image"].startswith("https://") else {}),
            })
        body = {"username": "Restock Pokémon", "content": "Restock détecté !", "embeds": embeds,
                "allowed_mentions": {"parse": []}}
        try:
            r = requests.post(hook, json=body, timeout=15)
            print(f"[discord] envoi {r.status_code}")
        except requests.RequestException as exc:
            print(f"[discord] échec : {exc}")


# ---------------------------------------------------------------------- Main
def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def main() -> int:
    watch = load_json(WATCH_FILE, {"watches": [], "customUrls": []})
    old = load_json(STATUS_FILE, {"products": {}})
    history = load_json(HISTORY_FILE, {"events": []})
    old_products = old.get("products", {})
    first_run = not old_products

    products, sites = [], {}
    enabled_sites = watch.get("settings", {}).get("sites") or list(SOURCES)
    for key, (name, fn) in SOURCES.items():
        if key not in enabled_sites:
            continue
        t0 = time.time()
        try:
            found = fn(watch)
            products += found
            sites[key] = {"name": name, "ok": True, "count": len(found), "seconds": round(time.time() - t0, 1)}
        except Blocked as exc:
            sites[key] = {"name": name, "ok": False, "error": f"Bloqué : {exc}"}
        except Exception as exc:
            sites[key] = {"name": name, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
        print(f"[{key}] {sites[key]}")
    custom = scan_custom(watch)
    products += custom
    if custom:
        sites["custom"] = {"name": "Fiches ajoutées", "ok": True, "count": len(custom)}

    stamp = now_iso()
    store_alerts = watch.get("settings", {}).get("alertStoreOnly", False)
    new_products, alerts = {}, []
    for p in products:
        key = p["url"]
        prev = old_products.get(key, {})
        matched = matching_watches(p, watch) or (
            [{"name": "Fiche ajoutée", "maxPrice": next((c.get("maxPrice") for c in watch.get("customUrls", [])
                                                         if c.get("url") == key), None)}]
            if p["site"] not in SOURCES else [])
        p["watches"] = [w.get("name", "?") for w in matched]
        p["firstSeen"] = prev.get("firstSeen", stamp)
        p["lastChange"] = prev.get("lastChange", stamp)
        p["lastAvailable"] = prev.get("lastAvailable")
        if p["status"] in AVAILABLE or p["status"] == STORE_ONLY:
            p["lastAvailable"] = stamp
        if prev and prev.get("status") != p["status"] and p["status"] != UNKNOWN:
            p["lastChange"] = stamp
            history["events"].append({"t": stamp, "url": key, "site": p["site"], "title": p["title"],
                                      "from": prev.get("status"), "to": p["status"], "price": p["price"],
                                      "watched": bool(matched)})
        was_available = prev.get("status") in AVAILABLE or (store_alerts and prev.get("status") == STORE_ONLY)
        now_available = p["status"] in AVAILABLE or (store_alerts and p["status"] == STORE_ONLY)
        if now_available and not was_available and not first_run and matched:
            w_ok = [w for w in matched if price_ok(p, w)]
            if w_ok:
                alerts.append({**p, "watch": w_ok[0].get("name", "?"),
                               "siteName": SOURCES.get(p["site"], (p["site"],))[0]})
        new_products[key] = p

    # garde les produits disparus de la liste (ils redeviennent « inconnus »)
    for key, prev in old_products.items():
        if key not in new_products and sites.get(prev.get("site"), {}).get("ok"):
            gone = {**prev, "status": OUT, "note": "Retiré de la liste du site"}
            if prev.get("status") != OUT:
                gone["lastChange"] = stamp
            new_products[key] = gone
        elif key not in new_products:
            new_products[key] = prev   # site en erreur : on garde l'ancien état

    history["events"] = history["events"][-MAX_HISTORY:]
    status = {"updatedAt": stamp, "sites": sites, "alertsSent": len(alerts),
              "products": dict(sorted(new_products.items(), key=lambda kv: kv[1]["title"]))}
    DATA.mkdir(parents=True, exist_ok=True)
    STATUS_FILE.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    HISTORY_FILE.write_text(json.dumps(history, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(products)} produits, {len(alerts)} alerte(s){' (premier passage : pas d alerte)' if first_run else ''}")
    send_discord(alerts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
