import csv
import json
import os
import time
import threading
from urllib.error import HTTPError
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlencode, parse_qsl, urlunsplit
from urllib.request import Request, urlopen, HTTPRedirectHandler, build_opener
from public_signals import PREORDER_BLOCKED, WAITLIST

DATABASE = Path("lorcana_winkeldatabase.csv")
TRIAL = Path("runs/2026-11-27-eenmalige-preorderproef.csv")
LATEST = Path("runs/latest-direct.json")
FEENTURM_COLLECTOR_ROUTE = "https://feenturm.de/products/disney-lorcana-tcg-into-the-inkdark-booster-display-24-booster-en-1"
CARDCOSMOS_COLLECTOR_ROUTES = (
    "https://cardcosmos.de/en-eu/products/disney-lorcana-into-the-inklands-collector-booster-box-english",
    "https://cardcosmos.de/en/products/disney-lorcana-into-the-inklands-collector-booster-box-english",
)
TOYSPLANETS_COLLECTOR_ROUTE = (
    "https://www.toysplanets.be/disney-lorcana-tcg-chapitre-15-entrez-en-encresombre-booster-display-25.html"
)
STRICT_COLLECTOR_ROUTES = (FEENTURM_COLLECTOR_ROUTE, *CARDCOSMOS_COLLECTOR_ROUTES, TOYSPLANETS_COLLECTOR_ROUTE)
EXACT = re.compile(r"inkdark|donkere[\s_-]+inkt|dunkeltinte|encre[\s_-]*sombre", re.I)
COLLECTOR = re.compile(r"collector[\s_-]+(?:boosters?[\s_-]+)?(?:box|display)|(?:display|présentoir|bo[iî]te)[\s_-]+(?:de[\s_-]+)?(?:boosters?[\s_-]+)?collector", re.I)
PACKS = re.compile(r"\b12\s*(?:x\s*)?(?:collector[\s-]+boosters?|boosters?[\s-]+collector|sammler[\s-]*boosters?)\b", re.I)
ENGLISH = re.compile(r"\b(?:(?i:engels(?:talig)?|english|englisch(?:e[nsrm]?)?|anglaise?)|EN|ENG)\b")
TOYSPLANETS_ENGLISH = re.compile(r"\b(?:english|anglaise?|(?-i:EN))\b", re.I)
OPEN = {"instock", "preorder", "limitedavailability", "onlineonly"}
CLOSED = {"outofstock", "soldout", "discontinued"}


OTHER_LANGUAGE = re.compile(
    r"\b(?:(?i:german|deutsch|duits|allemand|french|fran[çc]aise?|frans|"
    r"japanese|japanisch|japonais|chinees|chinese|chinesisch|italian|italienisch|"
    r"spanish|spanisch|espagnol)|DE|FR|JP|CN|ZH|IT|ES)\b"
)
LANGUAGE_FIELD = re.compile(r"\b(?:language|sprache|taal|langue)\s*:?\s*([\w-]+)", re.I)
EXPLICIT_LANGUAGE_FIELD = re.compile(r"\b(?:language|sprache|taal|langue)\s*:\s*([\w-]+)", re.I)
OTHER_PACKAGING = re.compile(
    r"\b(?:single|loose)[\s-]+(?:collector[\s-]+)?boosters?\b|"
    r"\b(?:sealed|master|shipping)[\s-]+case\b|"
    r"\bcase\s+of\s+\d+\s+(?:collector[\s-]+(?:booster[\s-]+)?)?(?:displays?|box(?:es)?)\b|"
    r"\b(?:[2-9]|[1-9]\d+)\s*(?:[x×]\s*)?(?:collector[\s-]+(?:booster[\s-]+)?)?(?:displays?|box(?:es)?)\b",
    re.I,
)
BOOSTER_QUANTITY = re.compile(r"\b(\d+)\s*(?:[x×]\s*)?(?:collector[\s-]+)?(?:boosters?|packs?)\b", re.I)
RELATED_PRODUCTS = re.compile(
    r"\b(?:gerelateerde (?:producten|artikelen)|related (?:products|items)|ähnliche produkte|"
    r"kunden kauften auch|produits associés|sofort lieferbare alternativen|ook interessant)\b", re.I,
)

def collector_title(title):
    return (
        EXACT.search(title) and COLLECTOR.search(title)
        and not OTHER_LANGUAGE.search(title) and not OTHER_PACKAGING.search(title)
        and all(int(qty) == 12 for qty in BOOSTER_QUANTITY.findall(title))
    )


def target_identity(title, description, *, url=""):
    if not collector_title(title):
        return False
    english = TOYSPLANETS_ENGLISH if url == TOYSPLANETS_COLLECTOR_ROUTE else ENGLISH
    primary = RELATED_PRODUCTS.split(description, maxsplit=1)[0]
    packs = list(PACKS.finditer(primary))
    if not packs and re.search(r"\b(?:display|box)\s*\(12\)", title, re.I):
        packs = list(re.finditer(r"\b12\s+boosters?\b", primary, re.I))
    snippets = [primary[max(0, pack.start() - 125):pack.end() + 125] for pack in packs]
    language_labels = EXPLICIT_LANGUAGE_FIELD.findall(primary)
    language_labels.extend(language for snippet in snippets for language in LANGUAGE_FIELD.findall(snippet))
    if any(OTHER_LANGUAGE.fullmatch(label) for label in language_labels):
        return False
    if any(OTHER_PACKAGING.search(snippet) for snippet in snippets):
        return False
    if english.search(title):
        # Some storefronts put the pack count in a short badge immediately after the product title.
        badge = re.search(re.escape(title.strip()) + r"\s+12\s+boosters?\s*·\s*(?:English|Englisch|Engels|EN)\b",
                          primary, re.I)
        return bool(packs or BOOSTER_QUANTITY.search(title) or badge)
    if any(english.fullmatch(label) or label.casefold() in {"en", "eng"} for label in language_labels):
        return bool(packs or BOOSTER_QUANTITY.search(title))
    return any(
        english.search(primary[max(0, pack.start() - 30):pack.end() + 50])
        and not OTHER_LANGUAGE.search(primary[max(0, pack.start() - 30):pack.end() + 50])
        for pack in packs
    )


def preferred_product_title(title, heading):
    return heading if EXACT.search(heading) or COLLECTOR.search(heading) else title


def ordering_blocked(row):
    return bool(row.get("wachtlijst") or row.get("preorder_geblokkeerd"))


class ShopPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.structured = []
        self.visible = []
        self.title = ''
        self.in_title = False
        self.heading = ''
        self.in_heading = False
        self.script = False
        self.json_script = False
        self.style = False

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == 'title': self.in_title = True
        if tag == 'h1': self.in_heading = True
        if tag == "a" and fields.get("href"):
            self.links.append(fields["href"])
        if tag == "script":
            self.script = True
            self.json_script = fields.get("type", "").lower() == "application/ld+json"
        if tag == "style":
            self.style = True

    def handle_endtag(self, tag):
        if tag == 'title': self.in_title = False
        if tag == 'h1': self.in_heading = False
        if tag == "script":
            self.script = self.json_script = False
        if tag == "style":
            self.style = False

    def handle_data(self, data):
        if self.in_title: self.title += data
        if self.in_heading: self.heading += data
        if self.json_script:
            try:
                self.structured.append(json.loads(data))
            except ValueError:
                pass
        elif not self.script and not self.style and data.strip():
            self.visible.append(data.strip())


def host(url):
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def same_site(first, second):
    return bool(first and second) and (first == second or first.endswith("." + second) or second.endswith("." + first))


def excluded_nl_merchant(url):
    return any(same_site(host(url), h) for h in ("lantredepo.fr", "lantredepo.com", "lantredepo.be"))


def records(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from records(child)
    if isinstance(value, list):
        for child in value:
            yield from records(child)


def offers_for(page):
    for value in records(page.structured):
        name = value.get("name", "")
        kind = value.get("@type", [])
        if isinstance(kind, str):
            kind = [kind]
        if "Product" in kind and isinstance(name, str) and EXACT.search(name) and COLLECTOR.search(name):
            for offer in records(value.get("offers", [])):
                if "availability" in offer:
                    yield offer


def safe_read_url(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("Unsafe URL")
    if re.search(r"/(?:cart|checkout|basket|warenkorb|winkelwagen|panier)(?:/|$)", parts.path, re.I):
        raise ValueError("Cart route blocked")
    if any(re.search(r"add.to.cart|add.to.basket|remove.item|wc.ajax|checkout", key, re.I) for key, _ in parse_qsl(parts.query)):
        raise ValueError("Mutating query blocked")
    return url

def product_url_allowed(url):
    try:
        safe_read_url(url)
        return url == FEENTURM_COLLECTOR_ROUTE or not bool(re.search(r"24[-_ ](?:boosters?|packs)",urlsplit(url).path,re.I))
    except (ValueError, TypeError):
        return False

class SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not product_url_allowed(newurl) or not same_site(host(req.full_url),host(newurl)):
            raise ValueError("Unsafe redirect blocked before request")
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def read_page(url):
    if not product_url_allowed(url):
        raise ValueError("Conflicting or unsafe product URL")
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; LorcanaAvailabilityCheck/1.0)"})
    with build_opener(SafeRedirect()).open(request, timeout=8) as response:
        encoding = response.headers.get_content_charset() or "utf-8"
        body = response.read(1_500_000).decode(encoding, errors="replace")
        final_url = response.geturl()
    if not product_url_allowed(final_url) or not same_site(host(url), host(final_url)):
        raise ValueError("Omleiding naar ander domein")
    page = ShopPage()
    page.feed(body)
    return final_url, page


def shopify_variant_evidence(product, url):
    title=str(product.get("title",""))
    description=" ".join(str(product.get(k,"")) for k in ("title","description","body_html"))
    if not (EXACT.search(title) and COLLECTOR.search(title) and PACKS.search(description)):
        return []
    variants=product.get("variants",[])
    result=[]
    for v in variants:
        label=" ".join(str(v.get(k,"")) for k in ("title","option1","option2","option3"))
        if v.get("available") is not True: continue
        if re.search(r"\b(?:german|deutsch|french|français|japanese|japanisch)\b",label,re.I): continue
        if not (ENGLISH.search(label) or (len(variants)==1 and ENGLISH.search(description))): continue
        result.append({"url":url,"status":"kans_onvolledig","prijs":v.get("price"),"bron":"shopify_variant","sku":v.get("sku"),"barcode":v.get("barcode"),"variant_id":v.get("id")})
    return result

def sitemap_routes(domain):
    from xml.etree import ElementTree as ET
    base="https://"+domain
    pending=[base+"/sitemap.xml",base+"/sitemap_index.xml"]
    seen=set()
    found=[]
    while pending and len(seen)<5:
        url=pending.pop(0)
        if url in seen or not product_url_allowed(url) or not same_site(domain,host(url)): continue
        seen.add(url)
        try:
            with build_opener(SafeRedirect()).open(Request(url,headers={"User-Agent":"LorcanaAvailabilityCheck/1.0"}),timeout=4) as response:
                raw=response.read(1500000)
            if b"<!DOCTYPE" in raw.upper(): continue
            root=ET.fromstring(raw)
            for loc in root.iter():
                if loc.tag.split("}")[-1]!="loc" or not loc.text: continue
                target=loc.text.strip()
                if not product_url_allowed(target) or not same_site(domain,host(target)): continue
                if EXACT.search(target) and COLLECTOR.search(target): found.append(target)
                elif "sitemap" in target.lower() and "product" in target.lower(): pending.append(target)
        except Exception:
            continue
    return list(dict.fromkeys(found))[:8]

COMICASA_CATALOG = "https://www.comicasa.nl/rest/page/ProductPageJson.php"


def comicasa_routes():
    queries = ("Into the Inkdark", "donkere inkt", "4005555051169")

    def search(query):
        body = urlencode({
            "pageContext[filter][searchText]": query,
            "pageContext[limit][pageNumber]": 1,
            "pageContext[limit][numberOfRowsInView]": 20,
        }).encode()
        request = Request(COMICASA_CATALOG, data=body, headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": "https://www.comicasa.nl/products",
        })
        try:
            with build_opener(SafeRedirect()).open(request, timeout=5) as response:
                if response.geturl() != COMICASA_CATALOG:
                    return []
                items = json.loads(response.read(500_000))["page"]["items"]
        except (OSError, ValueError, KeyError, TypeError):
            return []
        if not isinstance(items, list):
            return []
        routes = []
        for item in items[:20]:
            if not isinstance(item, dict):
                continue
            title, code, product_id = item.get("product"), item.get("code"), item.get("id")
            if (isinstance(title, str) and collector_title(title)
                    and isinstance(code, str) and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", code)
                    and type(product_id) is int and product_id > 0):
                routes.append(f"https://www.comicasa.nl/{code}/p/{product_id}")
        return routes

    with ThreadPoolExecutor(max_workers=len(queries)) as executor:
        return list(dict.fromkeys(url for routes in executor.map(search, queries) for url in routes))[:4]


def platform_routes(store):
    """Read-only product discovery; API failures never imply no stock."""
    domain = store["domein"]
    if not domain:
        return [], []
    if domain.removeprefix("www.") == "comicasa.nl":
        return comicasa_routes(), []
    base = "https://" + domain
    routes = []
    evidence = []
    endpoints = [
        ("/search/suggest.json?" + urlencode({"q":"Into the Inkdark","resources[type]":"product","resources[limit]":10}), "shopify"),
        ("/wp-json/wc/store/v1/products?" + urlencode({"search":"Into the Inkdark","per_page":20}), "woo"),
    ]
    for path, kind in endpoints:
        try:
            with build_opener(SafeRedirect()).open(Request(base+path,headers={"Accept":"application/json","User-Agent":"LorcanaAvailabilityCheck/1.0"}),timeout=5) as response:
                if not same_site(domain,host(response.geturl())):
                    continue
                data=json.loads(response.read(500000))
            items=data.get("resources",{}).get("results",{}).get("products",[]) if kind=="shopify" else data
            for item in items:
                title=item.get("title") or item.get("name","")
                url=urljoin(base,item.get("url") or item.get("permalink",""))
                if EXACT.search(title) and COLLECTOR.search(title) and same_site(domain,host(url)):
                    if product_url_allowed(url):
                        routes.append(url)
                        if kind=="shopify" and "/products/" in urlsplit(url).path:
                            try:
                                detail=urlunsplit(("https",urlsplit(url).netloc,urlsplit(url).path.rstrip("/")+".js","",""))
                                with build_opener(SafeRedirect()).open(Request(detail,headers={"Accept":"application/json"}),timeout=5) as response:
                                    evidence.extend(shopify_variant_evidence(json.loads(response.read(500000)),url))
                            except Exception:
                                pass
                        description = " ".join(str(item.get(k,"")) for k in ("name","title","description","short_description","body"))
                        if PACKS.search(description) and ENGLISH.search(description):
                            available = False if kind=="shopify" else (item.get("is_purchasable") is True and (item.get("is_in_stock") is True or item.get("backorders_allowed") is True))
                            if available is True:
                                evidence.append({"url":url,"status":"kans_onvolledig","prijs":None,"bron":kind+"_api"})
        except Exception:
            continue
    return list(dict.fromkeys(routes)), evidence

def inspect_store(store):
    result = {key: store[key] for key in ("id", "winkel", "url", "land")}
    result |= {"poging": False, "eigen_site": False, "status": "geen_route", "prijs": None}
    if not store["url"]:
        return search_fallback(store, result)

    result["poging"] = True
    # Prioritize known exact product routes with one independent read when configured.
    if not store.get("platform_checked") and candidate_route(store["url"]) and os.environ.get("ENABLE_PRIORITY_TINYFISH") == "1" and os.environ.get("TINYFISH_API_KEY","").strip():
        try:
            hits = tinyfish_fetch([store["url"]])
            independent = apply_fetch(store, result.copy(), hits)
            if independent.get("status") in {"binnenkort","uitverkocht","kans_onvolledig"}:
                independent["status_bron"]="tinyfish_fetch"
                if independent["status"] == "kans_onvolledig":
                    return independent
                result["priority_evidence"] = independent
        except Exception as error:
            result.setdefault("fouten", []).append("TinyFetch priority: "+str(error))
    queue = list(dict.fromkeys([store["url"], *store["fallback"]]))
    seen = set()
    errors = []
    for _ in range(7):
        if not queue:
            break
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            final_url, page = read_page(url)
        except (OSError, ValueError, LookupError) as error:
            errors.append("Webshop "+host(url)+": "+str(error))
            if isinstance(error, HTTPError) and error.code == 429:
                result.update(http_rate_limited=True, fouten=errors)
                if not result["eigen_site"]:
                    result["status"] = "technische_fout"
                retry_after = error.headers.get("Retry-After") if error.headers is not None else None
                if retry_after:
                    result["retry_after"] = retry_after
                return result
            continue

        visible = " ".join(page.visible)
        if re.search(r"just a moment|quick security check|verify you are human", visible[:500], re.I):
            errors.append("Browsercontrole")
            continue
        result |= {"eigen_site": True, "status": "onbekend", "url": final_url}
        exact_route = final_url in STRICT_COLLECTOR_ROUTES
        title = preferred_product_title(page.title, page.heading)
        primary = RELATED_PRODUCTS.split(visible, maxsplit=1)[0]
        identity = target_identity(title, primary, url=final_url)
        explicit_sold_out = identity and exact_route and re.search(r"\b(?:sold out|ausverkauft|uitverkocht|épuisé)\b", primary, re.I)
        if identity:
            result.update(product_title=title, product_identity_text="12 Collector Boosters English")
            if WAITLIST.search(primary):
                return result | {"status":"binnenkort","wachtlijst":True,"actieve_bestelknop":False}
            if PREORDER_BLOCKED.search(primary):
                return result | {"status":"binnenkort","preorder_geblokkeerd":True,"actieve_bestelknop":False}
            if not exact_route and re.search(r"prijs en voorraad volgen|prijs en voorraad worden toegevoegd|preis und verfügbarkeit stehen noch nicht fest|bald verfügbar", primary, re.I):
                return result | {"status":"binnenkort","actieve_bestelknop":False}
        else:
            result.pop("product_title", None)
            result.pop("product_identity_text", None)
        offers = list(offers_for(page)) if identity else []
        for offer in offers:
            availability = str(offer["availability"]).split("/")[-1].lower()
            price = offer.get("price")
            currency = offer.get("priceCurrency")
            if availability in OPEN:
                if explicit_sold_out:
                    result["bewijs_conflict"] = True
                status = "kans_onvolledig"
                return result | {"status": status, "prijs": price, "valuta": currency}
        if explicit_sold_out:
            return result | {"status": "uitverkocht", "actieve_bestelknop": False}
        if offers and all(str(item["availability"]).split("/")[-1].lower() in CLOSED for item in offers):
            return result | {"status": "uitverkocht"}
        if identity and re.search(r"coming soon|bald verfügbar|binnenkort beschikbaar|pas encore en stock", primary, re.I):
            return result | {"status": "binnenkort"}
        candidates = [
            urljoin(final_url, href)
            for href in page.links
            if EXACT.search(href) and COLLECTOR.search(href)
        ]
        queue = [
            candidate for candidate in dict.fromkeys(candidates + queue)
            if product_url_allowed(candidate)
            and same_site(host(final_url), host(candidate))
            and candidate not in seen
        ]
    if errors:
        result["fouten"] = errors
        if not result["eigen_site"]:
            result["status"] = "technische_fout"
    if result["status"] in {"onbekend","technische_fout"} and not store.get("platform_checked"):
        routes, evidence = platform_routes(store)
        if not routes and store["domein"]:
            routes=sitemap_routes(store["domein"])
        if routes:
            checked = inspect_store(store | {"url":routes[0],"fallback":routes[1:],"platform_checked":True})
            if evidence and not checked.get("wachtlijst") and checked["status"] in {"onbekend","technische_fout","geen_route","uitverkocht"}:
                return checked | evidence[0] | {"poging":True,"eigen_site":True,"bewijs_conflict":checked["status"]=="uitverkocht"}
            return checked
    if result["status"] in {"onbekend","technische_fout"} and result.get("priority_evidence"):
        return result["priority_evidence"]
    return search_fallback(store, result) if result["status"] in {"onbekend", "technische_fout"} else result


tiny_lock = threading.Lock()
tiny_next = 0
tiny_stopped = False

def tinyfish_search(query, land):
    global tiny_next, tiny_stopped
    key = os.environ.get("TINYFISH_API_KEY", "").strip()
    if not key:
        return None
    with tiny_lock:
        if tiny_stopped:
            return None
        time.sleep(max(0, tiny_next - time.monotonic()))
        tiny_next = time.monotonic() + 2.2
        req = Request("https://api.search.tinyfish.ai?" + urlencode({"query":query,"location":land}), headers={"X-API-Key":key})
        try:
            with urlopen(req, timeout=15) as response:
                return json.load(response).get("results", [])
        except HTTPError as error:
            if error.code in {401,403,429}:
                tiny_stopped = True
            raise

fetch_lock = threading.Lock()
fetch_stopped = False

def tinyfish_fetch(urls):
    global fetch_stopped
    key = os.environ.get("TINYFISH_API_KEY", "").strip()
    if not key or fetch_stopped:
        return []
    with fetch_lock:
        if fetch_stopped:
            return []
        req = Request("https://api.fetch.tinyfish.ai", data=json.dumps({"urls":urls[:10],"format":"markdown","links":True,"ttl":0}).encode(), headers={"X-API-Key":key,"Content-Type":"application/json"})
        try:
            with urlopen(req, timeout=40) as response:
                return json.load(response).get("results", [])
        except HTTPError as error:
            if error.code in {401,403,429}:
                fetch_stopped = True
            raise

def apply_fetch(store, result, hits):
    for hit in hits:
        url = hit.get("final_url") or hit.get("url","")
        if not store["domein"] or not same_site(store["domein"], host(url)):
            continue
        title = hit.get("title","")
        visible = hit.get("text","")
        if not visible:
            continue
        result.update(eigen_site=True, poging=True, tinyfish_fetch=True)
        primary = re.split(r"(?im)^#{1,3} .*?(?:gerelateerde|related|ähnliche|kunden kauften auch|produits associés)",visible)[0]
        primary = RELATED_PRODUCTS.split(primary, maxsplit=1)[0]
        if not product_url_allowed(url):
            continue
        if target_identity(title, primary, url=url):
            result["url"] = url
            result["product_title"] = title
            result["product_identity_text"] = "12 Collector Boosters English"
            positive = re.search(r"add to cart|in winkelwagen|in den warenkorb|ajouter au panier|précommander|pre[- ]?order now|jetzt vorbestellen|nu (?:voor)?bestellen",primary,re.I)
            negative = re.search(r"uitverkocht|sold out|ausverkauft|épuisé|out of stock|nicht verfügbar",primary,re.I)
            soon = re.search(r"prijs en voorraad volgen|coming soon|binnenkort beschikbaar|notify me|benachrichtigen|join (?:the )?waiting list|join waitlist|warteliste|wachtlijst",primary,re.I)
            result["status"] = "kans_onvolledig" if positive else "onbekend"
            if negative and not positive:
                result["status"] = "uitverkocht"
            if soon and not positive:
                result["status"] = "binnenkort"
            if WAITLIST.search(primary) or re.search(r"preis und verfügbarkeit stehen noch nicht fest|bald verfügbar\s*[–-]\s*preis folgt",primary,re.I):
                result.update(status="binnenkort", wachtlijst=True, actieve_bestelknop=False)
                return result
            if PREORDER_BLOCKED.search(primary):
                result.update(status="binnenkort", preorder_geblokkeerd=True, actieve_bestelknop=False)
                return result
            if positive and (negative or soon):
                result["bewijs_conflict"] = True
            return result
    return result

fire_stopped = False
fire_lock = threading.Lock()
fire_budget = int(os.environ.get('FIRECRAWL_MAX_CALLS','0'))
budget_lock = threading.Lock()

def take_fire_budget():
    global fire_budget
    with budget_lock:
        if fire_stopped or fire_budget <= 0:
            return False
        fire_budget -= 1
        return True

def firecrawl_scrape(url):
    global fire_stopped
    key = os.environ.get("FIRECRAWL_API_KEY", "").strip()
    if not key or not take_fire_budget():
        return []
    with fire_lock:
        if fire_stopped:
            return []
        req = Request("https://api.firecrawl.dev/v2/scrape", data=json.dumps({"url":url,"formats":["markdown"],"maxAge":0}).encode(), headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"})
        try:
            with urlopen(req, timeout=40) as response:
                data = json.load(response).get("data",{})
                meta = data.get("metadata",{})
                return [{"url":url,"final_url":meta.get("sourceURL") or url,"title":meta.get("title",""),"text":data.get("markdown","")}]
        except HTTPError as error:
            if error.code in {401,402,403,429}:
                fire_stopped = True
            raise

def firecrawl_search(query):
    global fire_stopped
    key = os.environ.get("FIRECRAWL_API_KEY", "").strip()
    if not key or not take_fire_budget():
        return []
    req = Request("https://api.firecrawl.dev/v2/search", data=json.dumps({"query":query,"limit":3}).encode(), headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"})
    try:
        with urlopen(req, timeout=15) as response:
            return json.load(response).get("data", {}).get("web", [])
    except HTTPError as error:
        if error.code in {401,402,403,429}:
            fire_stopped = True
        raise


google_lock = threading.Lock()
google_blocked_until = 0.0

def product_search_query(store):
    scope = ("site:" + store["domein"]) if store["domein"] else ('"' + store["winkel"] + '" ' + {"NL":"Nederland","DE":"Deutschland","BE":"België"}[store["land"]])
    sku = ' OR "281026-1"' if store["domein"] == "tbhstore.eu" else ""
    return scope + ' Lorcana (("Into the Inkdark" OR "In die Dunkeltinte" OR "donkere inkt" OR "encre sombre") (collector OR sammler) OR "4005555051169" OR "RAV12005116" OR "RAVS1505116"' + sku + ')'


def search_fallback(store, result):
    global google_blocked_until
    query = product_search_query(store)
    try:
        hits = tinyfish_search(query, store["land"])
        if hits is not None:
            result["tinyfish_poging"] = True
            result["poging"] = True
            result["tinyfish_hits"] = len(hits)
            for hit in hits:
                candidate = hit.get("url", "")
                if not store["domein"] or not product_url_allowed(candidate) or not same_site(store["domein"], host(candidate)):
                    continue
                if not EXACT.search(candidate + " " + hit.get("title", "")) or not COLLECTOR.search(candidate + " " + hit.get("title", "")):
                    continue
                result["kandidaat_url"] = candidate
                try:
                    final, page = read_page(candidate)
                    result.update(url=final, eigen_site=True)
                    visible = " ".join(page.visible)
                    for offer in offers_for(page):
                        availability = str(offer["availability"]).split("/")[-1].lower()
                        if availability in OPEN:
                            return result | {"status":"kans_onvolledig","prijs":offer.get("price")}
                        if availability in CLOSED and PACKS.search(visible) and ENGLISH.search(visible):
                            return result | {"status":"uitverkocht"}
                except Exception as error:
                    result.setdefault("fouten", []).append(type(error).__name__)
    except Exception as error:
        result.setdefault("fouten", []).append("TinyFish: " + type(error).__name__)
    try:
        urls = list(dict.fromkeys(u for u in [result.get("kandidaat_url"),store["url"],*store["fallback"]] if u and product_url_allowed(u)))
        if urls:
            hits = tinyfish_fetch(urls)
            result = apply_fetch(store,result,hits)
            if result["status"] not in {"onbekend","technische_fout","geen_route"}:
                return result
    except Exception as error:
        result.setdefault("fouten", []).append("TinyFetch: " + type(error).__name__)
    # Search index is discovery only; never infer stock from snippets.
    if store["domein"] and os.environ.get("FIRECRAWL_API_KEY", "").strip() and os.environ.get("ENABLE_PAID_FALLBACK") == "1":
        try:
            hits = firecrawl_search(query)
            result["firecrawl_poging"] = True
            for hit in hits:
                candidate = hit.get("url", "")
                if not product_url_allowed(candidate) or not same_site(store["domein"], host(candidate)):
                    continue
                if not EXACT.search(candidate + " " + hit.get("title", "")) or not COLLECTOR.search(candidate + " " + hit.get("title", "")):
                    continue
                try:
                    final, page = read_page(candidate)
                    result.update(url=final, eigen_site=True)
                    visible = " ".join(page.visible)
                    for offer in offers_for(page):
                        availability = str(offer["availability"]).split("/")[-1].lower()
                        if availability in OPEN:
                            return result | {"status":"kans_onvolledig","prijs":offer.get("price"),"poging":True}
                        if availability in CLOSED and PACKS.search(visible) and ENGLISH.search(visible):
                            return result | {"status":"uitverkocht","poging":True}
                except Exception as error:
                    result.setdefault("fouten", []).append(type(error).__name__)
        except Exception as error:
            result.setdefault("fouten", []).append("Firecrawl: " + type(error).__name__)
    if os.environ.get("ENABLE_PAID_FALLBACK") == "1" and not fire_stopped:
        candidate = next((u for u in (result.get("kandidaat_url"),result.get("url"),store["url"]) if u and candidate_route(u)), "")
        if candidate and product_url_allowed(candidate) and store["domein"] and same_site(store["domein"],host(candidate)) and EXACT.search(candidate):
            try:
                hits = firecrawl_scrape(candidate)
                if hits:
                    result = apply_fetch(store,result,hits)
                    result.pop("tinyfish_fetch",None)
                    result["firecrawl_scrape"] = True
                    if result["status"] not in {"onbekend","technische_fout","geen_route"}:
                        return result
            except Exception as error:
                result.setdefault("fouten", []).append("Firecrawl Scrape: "+type(error).__name__)
    url = "https://www.google.com/search?" + urlencode({"q": query})
    result["zoekroute"] = url
    result["poging"] = True
    try:
        with google_lock:
            if time.monotonic() < google_blocked_until:
                result.setdefault("fouten", []).append("Google: backoff active")
                return result
            try:
                _, page = read_page(url)
            except HTTPError as error:
                if error.code in {403,429}:
                    google_blocked_until = time.monotonic() + 3600
                raise
        result["zoekresultaat_bereikt"] = True
        result["status"] = "onbekend"
        result["zoeksignaal"] = bool(EXACT.search(" ".join(page.visible)) and COLLECTOR.search(" ".join(page.visible)))
        from urllib.parse import parse_qs
        for href in page.links:
            candidate = parse_qs(urlsplit(href).query).get("q",[href])[0] if href.startswith("/url?") else href
            if not candidate_route(candidate):
                continue
            if not store["domein"]:
                result.setdefault("onbevestigde_domeinkandidaten",[]).append(candidate)
                continue
            if not same_site(store["domein"],host(candidate)):
                continue
            result["kandidaat_url"] = candidate
            try:
                final, product = read_page(candidate)
                result.update(url=final,eigen_site=True)
                result = apply_fetch(store,result,[{"url":final,"title":product.title,"text":" ".join(product.visible)}])
                result.pop("tinyfish_fetch",None)
                if result["status"].startswith("kans_") or result["status"] in {"binnenkort","uitverkocht"}:
                    return result
            except Exception as error:
                result.setdefault("fouten",[]).append(type(error).__name__)
    except Exception as error:
        result.setdefault("fouten", []).append("Google: " + str(error))
        result["status"] = "technische_fout" if not result["eigen_site"] else "onbekend"
    return result


def candidate_route(url):
    if url in STRICT_COLLECTOR_ROUTES:
        return product_url_allowed(url)
    return bool(url and product_url_allowed(url) and COLLECTOR.search(url) and EXACT.search(url) and "inklands" not in url.lower())

def browser_candidate(store, result):
    if result.get("http_rate_limited") or os.environ.get("ENABLE_BROWSER") != "1":
        return result
    candidate = next((u for u in (result.get("kandidaat_url"),result.get("url"),store["url"]) if u and candidate_route(u)), "")
    if not candidate or not candidate_route(candidate):
        return result
    try:
        safe_read_url(candidate)
        if not same_site(store["domein"],host(candidate)):
            return result
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            page=browser.new_page(service_workers="block")
            def guard(route):
                try:
                    safe_read_url(route.request.url)
                    if route.request.is_navigation_request() and not same_site(store["domein"],host(route.request.url)):
                        raise ValueError("Cross-site navigation")
                    if route.request.method not in {"GET","HEAD"}:
                        raise ValueError("Non-read request")
                    route.continue_()
                except Exception:
                    route.abort()
            page.route("**/*",guard)
            page.goto(candidate,wait_until="domcontentloaded",timeout=12000)
            if not product_url_allowed(page.url) or not same_site(store["domein"],host(page.url)):
                return result
            title=page.title()
            if page.url == TOYSPLANETS_COLLECTOR_ROUTE:
                title = (page.locator("h1").first.text_content(timeout=3000) or title).strip()
            body=page.locator("body").inner_text(timeout=5000)
            result=apply_fetch(store,result,[{"url":page.url,"title":title,"text":body}])
            result.pop("tinyfish_fetch",None)
            result["browser_poging"]=True
            forms=page.locator("form[action*='/cart/add'], form.cart, form[action*='add-to-cart']")
            buttons=forms.get_by_role("button",name=re.compile(r"add to cart|in winkelwagen|in den warenkorb|ajouter au panier|précommander|pre.?order|vorbestellen|bestellen",re.I))
            identity = target_identity(title, body, url=page.url)
            result["actieve_bestelknop"] = bool(identity) and any(
                buttons.nth(i).is_visible() and buttons.nth(i).is_enabled() for i in range(min(buttons.count(), 30))
            )
            if ordering_blocked(result):
                result["actieve_bestelknop"]=False
            if result["actieve_bestelknop"] and result["status"]=="kans_onvolledig":
                result["browser_positief"]=True
            browser.close()
    except Exception as e:
        result.setdefault("fouten",[]).append("Browser: "+type(e).__name__)
    return result

def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


ROUTE_CACHE = Path("runs/product-route-cache.json")


def load_route_cache():
    try:
        data = json.loads(ROUTE_CACHE.read_text(encoding="utf-8"))
        return {int(k): v for k, v in data.items() if isinstance(v, dict)}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def update_route_cache(results):
    cache = load_route_cache()
    for row in results:
        if not row.get("eigen_site") or row.get("status") not in {"uitverkocht", "binnenkort", "kans_open", "kans_onvolledig"}:
            continue
        if not candidate_route(row.get("url", "")):
            continue
        cache[int(row["id"])] = {k: row[k] for k in ("id", "winkel", "land", "url")} | {"status": row["status"], "verified_utc": datetime.now(timezone.utc).isoformat()}
    tmp = ROUTE_CACHE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(ROUTE_CACHE)


def make_stores():
    trial = {int(row["winkel_id"]): row for row in read_csv(TRIAL)}
    # Reuse observed product routes without modifying curated database.
    try:
        cached = {int(r["id"]): r for r in json.loads(Path("runs/latest-direct.json").read_text(encoding="utf-8"))["winkels"] if r.get("eigen_site") and r.get("status") in {"uitverkocht","binnenkort","kans_open","kans_onvolledig"} and candidate_route(r.get("url", ""))}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        cached = {}
    cached = {**cached, **load_route_cache()}
    for position, row in enumerate(read_csv(DATABASE)):
        if row["land"] not in {"NL", "DE", "BE"}:
            continue
        if row.get("fysieke_lgs_status") == "nee" or row["winkel"].casefold() == "cardjinx":
            continue
        index = int(row["winkel_id"])
        previous = trial.get(index, {})
        if previous.get("winkel") != row["winkel"]:
            previous = {}
        known = row["domein"].lower().removeprefix("www.")
        evidence = previous.get("bron_url", "")
        if not known and previous.get("controle") == "Eigen site geraadpleegd":
            known = host(evidence)
        observed = cached.get(index, {})
        observed_url = observed.get("url", "") if observed.get("winkel") == row["winkel"] and observed.get("land") == row["land"] else ""
        aliases = ["https://cardcosmos.de/en-eu/products/disney-lorcana-into-the-inklands-collector-booster-box-english"] if known == "cardcosmos.de" else []
        if known == "web.outpost.be":
            aliases.append("https://outpostbrussels.be/products/lorcana-into-the-inkdark-collector-booster-display-12-packs-en")
        # Hiveworld's bare-domain homepage redirects to HTTP.
        homepage_host = "www.hiveworld.de" if known == "hiveworld.de" else known
        options = [
            row["zoekroute_product"],
            *aliases,
            observed_url,
            row["productcontrole_url"],
            row["zoekroute_webshop"],
            row["zoekroute_sitemap"],
            evidence,
            "https://" + homepage_host + "/" if homepage_host else "",
        ]
        routes = [
            route for route in dict.fromkeys(options)
            if known and route.startswith("https://") and (same_site(known, host(route)) or route in aliases) and product_url_allowed(route)
        ]
        routes.sort(key=lambda u: (u not in aliases, not bool(candidate_route(u))))
        yield {"id": index, "land": row["land"], "domein": known, "winkel": row["winkel"], "url": routes[0] if routes else "", "fallback": routes[1:], "prioriteit": "P0" if row.get("fysieke_lgs_status") == "ja" else "verificatie", "fysieke_lgs_status": row.get("fysieke_lgs_status", "ongeverifieerd"), "webshop_id": row.get("webshop_id", ""), "verzendclassificatie": row.get("verzendclassificatie", ""), "championship_gehouden_datum": row.get("championship_gehouden_datum", ""), "play_hub_niveau": row.get("play_hub_niveau", "")}


def apply_shipping(result, classification):
    classification = classification if classification in {"NL_bevestigd", "NL_geen_verzending"} else "NL_te_verifieren"
    result["verzendclassificatie"] = classification
    if classification == "NL_geen_verzending":
        result["verzending_nederland_bevestigd"] = False
        if result.get("status", "").startswith("kans_"):
            result.update(status="kans_onvolledig", verzendbeperking=True)
    return result


def confidence_level(result):
    status=result.get("status")
    if status in {"kans_open","kans_onvolledig"}:
        return 5 if all(result.get(k) for k in ("actieve_bestelknop","verzending_nederland_bevestigd","onafhankelijk_bevestigd","prijs")) and not result.get("bewijs_conflict") else (4 if result.get("actieve_bestelknop") and not result.get("bewijs_conflict") else 3)
    if status in {"uitverkocht","binnenkort"}:
        return 2
    return 1 if status=="niet_gevonden" else 0


def group_webshops(stores):
    # Deduplicate only identical nonempty webshop routes; preserve every branch ID.
    groups = {}
    for store in stores:
        key = (store["land"], store["domein"], store["url"], tuple(store["fallback"])) if store["domein"] and store["url"] else ("id", store["id"])
        groups.setdefault(key, []).append(store)
    return groups


def announcement_product_route(url):
    path = urlsplit(url).path.lower().split("/")
    return candidate_route(url) and not {"blog", "blogs", "news", "nieuws"}.intersection(path)


def announcement_signals(final, entries, result):
    from public_signals import announced_opening_times, classify

    announcements = []
    routes = []
    for entry in entries:
        title = entry.get("title", "")
        text = " ".join(entry.get(field, "") for field in ("title", "description", "summary", "content", "encoded"))
        signal = classify(text)
        if signal == "irrelevant" or not target_identity(title, text):
            continue
        target = urljoin(final, entry.get("link", "").strip())
        if not product_url_allowed(target) or not same_site(host(final), host(target)):
            continue
        announcement = {"title": title, "url": target, "signal": signal}
        if signal == "verify_announcement":
            times = announced_opening_times(text)
            if times:
                announcement["opening_times_utc"] = times
        announcements.append(announcement)
        if announcement_product_route(target):
            routes.append(target)
    return result | {"url": final, "status": "bereikt", "aankondigingen": announcements,
                     "kandidaat_urls": list(dict.fromkeys(routes))}


def scan_discovery_sources():
    """Read-only supplementary leads; never treat comparator text as confirmed stock."""
    source = Path("runs/2026-11-28-product-discovery-sources.json")
    try:
        entries = json.loads(source.read_text(encoding="utf-8"))["sources"]
        if not isinstance(entries, list):
            return []
    except (OSError, ValueError, KeyError, TypeError):
        return []
    def check(entry):
        url = entry["url"]
        result = {"url": url, "source_url": url, "checked_at": datetime.now(timezone.utc).isoformat(), "status": "onbekend"}
        try:
            source_type = entry.get("type")
            if source_type == "announcement_feed":
                from public_signals import feed_entries

                with build_opener(SafeRedirect()).open(Request(safe_read_url(url)), timeout=5) as response:
                    final = response.geturl()
                    if not product_url_allowed(final) or not same_site(host(url), host(final)):
                        raise ValueError("Feed redirected off site")
                    entries = feed_entries(response.read(500_000))
                return announcement_signals(final, entries, result)
            final, page = read_page(url)
            if source_type == "shop_news":
                announcement = announcement_signals(final, [{
                    "title": page.heading or page.title, "description": " ".join(page.visible),
                }], result)
                links = (urljoin(final, link) for link in page.links)
                announcement["kandidaat_urls"] = list(dict.fromkeys([
                    *announcement["kandidaat_urls"],
                    *(link for link in links if same_site(host(final), host(link)) and announcement_product_route(link)),
                ]))[:30]
                return announcement
            result.update(url=final, title=page.title, status="bereikt")
            result["kandidaat_urls"] = list(dict.fromkeys(
                u for link in page.links
                if candidate_route(u := urljoin(final, link)) and host(u) not in {"wa.me","t.me","facebook.com","twitter.com","x.com","linkedin.com"} and not urlsplit(u).fragment and EXACT.search(urlsplit(u).path) and COLLECTOR.search(urlsplit(u).path)
            ))[:30]
            result["productidentiteit"] = bool(EXACT.search(page.title) and COLLECTOR.search(page.title))
            result["voorraadsignalen"] = [str(o.get("availability")) for o in offers_for(page)]
            result["nader_verifieren"] = any(s.rsplit("/",1)[-1].lower() in OPEN for s in result["voorraadsignalen"])
            if same_site(host(url), "tcgsniper.nl"):
                result["reference_only"] = True
                result["evidence_class"] = "discovery_only"
                result["merchant_confirmation"] = False
                result["kandidaat_urls"] = [u for u in result["kandidaat_urls"] if not excluded_nl_merchant(u)]
        except Exception as error:
            result.update(status="technische_fout", error=type(error).__name__)
        return result
    with ThreadPoolExecutor(max_workers=6) as executor:
        unique = {e["url"]: e for e in entries if isinstance(e, dict) and isinstance(e.get("url"), str)}
        return list(executor.map(check, unique.values()))


SIGNAL_JOURNAL = Path("runs/positive-signals.jsonl")


def record_signal(row, started):
    if row.get("status") not in {"kans_open", "kans_onvolledig"}:
        return
    event = {**row, "scan_start_utc": started.isoformat(),
             "detected_utc": datetime.now(timezone.utc).isoformat()}
    with SIGNAL_JOURNAL.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        handle.flush()
        import os
        os.fsync(handle.fileno())
    from supabase_storage import persist
    import hashlib
    event_key = hashlib.sha256(json.dumps([row.get("id"), row.get("url"), started.isoformat()], ensure_ascii=False).encode()).hexdigest()
    persist("positive_signal", [{"event_key":event_key,"shop_id":row["id"],"detected_at":event["detected_utc"],"evidence":event}])


def allocation_score(store):
    """Heuristic scheduling score, not a probability or confirmed allocation."""
    tier = (store.get("play_hub_niveau") or "").strip().casefold()
    routes = [store.get("url", ""), *store.get("fallback", [])]
    return ({"legendary": 40, "standard": 30, "welcome": 0}.get(tier, 0)
            + 25 * any(candidate_route(u) for u in routes)
            + 15 * bool(store.get("championship_gehouden_datum"))
            + 10 * (store.get("verzendclassificatie") == "NL_bevestigd"))


def store_priority(store):
    return (store.get("prioriteit") != "P0", -allocation_score(store))


def attach_discovered_routes(stores, discovery):
    """Only attach same-domain product leads; never treat discovery as stock proof."""
    urls = {}
    for result in discovery:
        leads = result.get("kandidaat_urls", [])
        if "aankondigingen" not in result and not result.get("reference_only"):
            leads = [result.get("url", ""), *leads]
        for url in leads:
            if candidate_route(url):
                urls[url] = None
    count = 0
    for store in stores:
        known = store.get("domein")
        if not known:
            continue
        existing = [store["url"], *store["fallback"]]
        added = [u for u in urls if same_site(known, host(u)) and u not in existing]
        if added:
            routes = list(dict.fromkeys(added[:3] + existing))
            store["url"], store["fallback"] = routes[0], routes[1:]
            count += 1
    return count


def report_event_evidence(store):
    from organized_play import championship_score, official_id

    verified = []
    for event in store.get("organized_play_evidence", []):
        event_id = official_id(event)
        if not event_id or event.get("official_event_verified") is not True:
            continue
        record = {
            "event_id": event_id,
            "evidence_url": event["evidence_url"],
            "event_date": event["event_date"],
            "official_event_title": event.get("official_event_title", ""),
            "official_event_verified": True,
            "held_result_verified": False,
        }
        if "event_type" in event:
            record["event_type"] = event["event_type"]
        if championship_score({"organized_play_evidence": [event]}) == 15:
            record.update(held_result_verified=True, held_evidence_url=event["held_evidence_url"])
        verified.append(record)
    return verified


def organized_play_snapshot(stores, today):
    from organized_play import link_evidence
    from organized_play_discovery import discover_events

    try:
        archived = json.loads(Path("organized_play_evidence.json").read_text(encoding="utf-8"))["stores"]
        if not isinstance(archived, list):
            archived = []
    except (OSError, ValueError, KeyError, TypeError):
        archived = []
    linked, unresolved = link_evidence([dict(store, winkel_id=str(store["id"])) for store in stores], archived)
    discovery = discover_events(linked, today)
    return {
        "discovery": discovery,
        "unresolved_archive_records": len(unresolved),
        "stores": [{"id": store["id"], "events": events} for store in linked
                   if (events := report_event_evidence(store))],
    }


def load_vercel_discovery(snapshot, now):
    """Import local discovery evidence as unverified, same-host route leads."""
    try:
        payload = json.loads(snapshot.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return parse_vercel_discovery({}, now, missing_snapshot=True)
    return parse_vercel_discovery(payload, now)


def parse_vercel_discovery(payload, now, *, missing_snapshot=False):
    try:
        expected = json.loads(Path(__file__).with_name("vercel-discovery").joinpath("sources.json").read_text())
    except (OSError, ValueError):
        return {"status": "source_manifest_unavailable", "sources": []}
    if missing_snapshot:
        return {"status": "snapshot_unavailable", "expected": len(expected), "sources": []}

    def fresh(timestamp):
        try:
            checked = datetime.fromisoformat(timestamp)
            return timedelta(0) <= now - checked <= timedelta(minutes=75)
        except (ValueError, TypeError):
            return False

    if (not isinstance(payload, dict) or payload.get("source") != "vercel-discovery"
            or not isinstance(payload.get("results"), list)):
        return {"status": "invalid_snapshot", "expected": len(expected), "sources": []}
    if not fresh(payload.get("checked_at")):
        return {"status": "stale_or_undated", "expected": len(expected), "sources": []}
    by_url = {url: [] for url in expected}
    unexpected = 0
    for row in payload["results"]:
        url = row.get("url") if isinstance(row, dict) else None
        if not isinstance(url, str) or url not in by_url:
            unexpected += 1
            continue
        by_url[url].append(row)

    sources = []
    for url, rows in by_url.items():
        result = {"url": url, "reference_only": True, "evidence_class": "discovery_only",
                  "onafhankelijk_bevestigd": False, "kandidaat_urls": []}
        if len(rows) != 1:
            result["status"] = "source_missing" if not rows else "duplicate_source"
        else:
            row = rows[0]
            status = row.get("status")
            result["checked_at"] = row.get("checked_at") if isinstance(row.get("checked_at"), str) else None
            if not fresh(result["checked_at"]):
                result["status"] = "stale_or_undated"
            elif status == "reached" and isinstance(row.get("candidates"), list):
                result["status"] = "reached"
                result["kandidaat_urls"] = list(dict.fromkeys(
                    lead for lead in row["candidates"][:20]
                    if isinstance(lead, str) and candidate_route(lead) and host(lead) == host(url)
                    and not (urlsplit(lead).query or urlsplit(lead).fragment)
                    and not set(urlsplit(lead).path.lower().split("/")) & {
                        "collections", "product-category", "feed",
                    }
                ))
            elif type(status) is int and 100 <= status <= 599:
                result.update(status="http_error", http=status)
            elif status == "error":
                result["status"] = "source_error"
                if isinstance(row.get("error"), str):
                    result["error"] = row["error"][:80]
            else:
                result["status"] = "invalid_source_result"
        sources.append(result)
    # The allowlisted host identifies a discovery source across locale URLs.
    # This counter measures source coverage, never stock corroboration.
    reached_source_hosts = {host(row["url"]) for row in sources if row["status"] == "reached"}
    return {"status": "processed", "expected": len(expected),
            "reported": sum(bool(rows) for rows in by_url.values()), "unexpected": unexpected,
            "reached": sum(row["status"] == "reached" for row in sources),
            "reached_source_hosts": len(reached_source_hosts), "sources": sources}


def configured_vercel_discovery(started):
    snapshot = os.getenv("VERCEL_DISCOVERY_SNAPSHOT")
    if snapshot:
        return load_vercel_discovery(Path(snapshot), started)
    if os.getenv("ENABLE_VERCEL_DISCOVERY") != "1":
        return None

    from vercel_fallback import check_discovery
    result = check_discovery()
    if result["status"] != "ok":
        return result | {"sources": []}
    # The remote function timestamps its response after the scan has started.
    return parse_vercel_discovery(result["data"], datetime.now(timezone.utc))


def main():
    started = datetime.now(timezone.utc)
    stores = list(make_stores())
    organized_play = organized_play_snapshot(stores, started.date())
    discovery = scan_discovery_sources()
    vercel_discovery = configured_vercel_discovery(started)
    if vercel_discovery is not None:
        discovery.extend(vercel_discovery["sources"])
    linked = attach_discovered_routes(stores, discovery)
    stores.sort(key=store_priority)
    def safe_inspect(store):
        try:
            result=inspect_store(store)
            if result["status"] in {"onbekend","technische_fout","kans_onvolledig","kans_open"}:
                original=result.copy()
                result=browser_candidate(store,result)
                if original["status"].startswith("kans_") and not result["status"].startswith("kans_") and not ordering_blocked(result):
                    result.update(status="kans_onvolledig",bewijs_conflict=True,api_status=original["status"])
            result["fysieke_lgs_status"] = store.get("fysieke_lgs_status", "ongeverifieerd")
            if result["fysieke_lgs_status"] != "ja" and result["status"] == "kans_open":
                result["status"] = "kans_onvolledig"
            result["betrouwbaarheid"]=confidence_level(result)
            return result
        except Exception as error:
            return {k:store[k] for k in ("id","winkel","land","url")} | {"poging":False,"eigen_site":False,"status":"technische_fout","fouten":[type(error).__name__]}
    groups = group_webshops(stores)
    from concurrent.futures import as_completed
    results = []
    with ThreadPoolExecutor(max_workers=12) as executor:
        pending = {executor.submit(safe_inspect, g[0]): g for g in groups.values()}
        for future in as_completed(pending):
            group, evidence = pending[future], future.result()
            for store in group:
                row = evidence.copy()
                row.update(id=store["id"], winkel=store["winkel"], land=store["land"], fysieke_lgs_status=store["fysieke_lgs_status"], gedeeld_webshop_bewijs_van=group[0]["id"])
                if row["fysieke_lgs_status"] != "ja" and row["status"] == "kans_open":
                    row["status"] = "kans_onvolledig"
                apply_shipping(row, store.get("verzendclassificatie"))
                row["betrouwbaarheid"] = confidence_level(row)
                row["checked_at"] = datetime.now(timezone.utc).isoformat()
                results.append(row)
                try:
                    record_signal(row, started)
                except OSError:
                    print("WARNING: Signal journal unavailable; continuing scan")
    results.sort(key=lambda row: row["id"])
    from supabase_storage import persist
    storage_status = persist("shop_state", [{"shop_id":r["id"],"status":r["status"],"product_url":r.get("url"),"checked_at":r.get("checked_at",started.isoformat()),"evidence":r} for r in results])
    try:
        update_route_cache(results)
    except OSError:
        print("WARNING: Route cache unavailable; continuing report")
    summary = {
        "onafhankelijke_productbronnen": discovery,
        "organized_play": organized_play,
        "winkels_met_nieuwe_zoekroute": linked,
        "supabase_storage": storage_status,
        "productstatus_bekend": sum(row["status"] in {"uitverkocht","binnenkort","kans_open"} for row in results),
        "onbeslist": sum(row["status"] in {"onbekend","technische_fout","geen_route","kans_onvolledig"} for row in results),
        "start_utc": started.isoformat(),
        "einde_utc": datetime.now(timezone.utc).isoformat(),
        "totaal": len(results),
        "direct_geprobeerd": sum(row["poging"] for row in results),
        "eigen_sites": sum(row["eigen_site"] for row in results),
        "kansen_nader_verifieren": [row for row in results if row["status"].startswith("kans_")],
        "winkels": results,
    }
    if vercel_discovery is not None:
        summary["vercel_discovery_dekking"] = {
            key: value for key, value in vercel_discovery.items() if key != "sources"
        }
    summary["kansen_nader_verifieren"].extend({"url": r["url"], "winkel": host(r["url"]), "status": "kans_onvolledig", "bron": "onafhankelijke_productbron", "voorraadsignalen": r["voorraadsignalen"]} for r in summary["onafhankelijke_productbronnen"] if r.get("nader_verifieren") and not excluded_nl_merchant(r["url"]))
    assert len({row["id"] for row in results}) == len(stores), "Dubbele winkel-ID"
    stamp = started.strftime("%Y-%m-%dT%H%M%SZ")
    with (LATEST.parent / (stamp + "-uurlijkse-preordercheck.csv")).open("w", encoding="utf-8", newline="") as handle:
        fields = sorted(set().union(*(row.keys() for row in results)))
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(results)
    rows = read_csv(DATABASE)
    by_id = {str(row["id"]): row for row in results}
    for row in rows:
        result = by_id.get(row["winkel_id"])
        if not result or result["winkel"] != row["winkel"] or not result["poging"]:
            continue
        row["laatste_poging_productcontrole"] = started.isoformat()
        if result["status"] in {"uitverkocht", "binnenkort", "kans_open"} or not row["laatste_succesvolle_productcontrole"]:
            row["productcontrole_resultaat"] = result["status"]
            if result.get("url"):
                row["productcontrole_url"] = result["url"]
        if result["status"] in {"uitverkocht","binnenkort"}:
            row["laatste_succesvolle_productcontrole"] = started.isoformat()
    with DATABASE.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    tmp = LATEST.with_suffix(".tmp")
    tmp.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(LATEST)
    if not all(row["poging"] for row in results):
        print("WARNING: Onvolledige pogingdekking; behoud beschikbare signalen")
    print(f"Directe pogingen: {summary['direct_geprobeerd']}/{summary['totaal']}; eigen sites: {summary['eigen_sites']}; signalen: {len(summary['kansen_nader_verifieren'])}")


if __name__ == "__main__":
    main()

