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
# The merchant's slug says 24, but the public product title identifies this exact 12-pack display.
FEENTURM_COLLECTOR_ROUTE = "https://feenturm.de/products/disney-lorcana-tcg-into-the-inkdark-booster-display-24-booster-en-1"
TOYSPLANETS_COLLECTOR_ROUTE = "https://www.toysplanets.be/disney-lorcana-tcg-chapitre-15-entrez-en-encresombre-booster-display-25.html"
CARDCOSMOS_COLLECTOR_ROUTES = (
    "https://cardcosmos.de/en-eu/products/disney-lorcana-into-the-inklands-collector-booster-box-english",
    "https://cardcosmos.de/en/products/disney-lorcana-into-the-inklands-collector-booster-box-english",
)
OUTPOST_BRUSSELS_COLLECTOR_ROUTE = "https://outpostbrussels.be/products/lorcana-into-the-inkdark-collector-booster-display-12-packs-en"
COMPARATOR_DOMAINS = {"restockhero.eu", "tcgping.com", "lorcanacompare.com", "tcgsniper.nl"}
LANTRE_SHIPPING_POLICY = "https://lantredepo.com/conditions-generales-de-vente/"
EXACT = re.compile(r"inkdark|donkere[\s_-]+inkt|dunkeltinte|encre[\s_-]*sombre", re.I)
OPEN = {"instock", "preorder", "limitedavailability", "onlineonly"}
CLOSED = {"outofstock", "soldout", "discontinued"}
COLLECTOR = re.compile(r"collector[\s_-]+(?:boosters?[\s_-]+)?(?:box|display)|(?:display|présentoir|bo[iî]te)[\s_-]+(?:de[\s_-]+)?(?:12[\s_-]+)?(?:boosters?[\s_-]+)?collector", re.I)
PACKS = re.compile(r"\b12\s*(?:x\s*)?(?:collector[\s-]+boosters?|boosters?[\s-]+collector|sammler[\s-]*boosters?)\b", re.I)
ENGLISH = re.compile(r"\b(?:(?i:engels(?:talig)?|english|englisch(?:e[nsrm]?)?|anglaise?)|EN|ENG)\b")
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


def target_identity(title, description):
    if not collector_title(title):
        return False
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
    if ENGLISH.search(title):
        # Some storefronts put the pack count in a short badge immediately after the product title.
        badge = re.search(re.escape(title.strip()) + r"\s+12\s+boosters?\s*·\s*(?:English|Englisch|Engels|EN)\b",
                          primary, re.I)
        return bool(packs or BOOSTER_QUANTITY.search(title) or badge)
    if any(ENGLISH.fullmatch(label) for label in language_labels):
        return bool(packs or BOOSTER_QUANTITY.search(title))
    return any(
        ENGLISH.search(primary[max(0, pack.start() - 30):pack.end() + 50])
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
        self.heading = ''
        self.in_heading = False
        self.in_title = False
        self.script = False
        self.json_script = False
        self.style = False

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == 'title' and not self.title: self.in_title = True
        if tag == 'h1' and not self.heading: self.in_heading = True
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
    domain = host(url)
    return any(same_site(domain, h) for h in ("lantredepo.fr", "lantredepo.com", "lantredepo.be"))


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
        sku = str(value.get("sku", "")).strip().upper()
        if "Product" in kind and isinstance(name, str) and collector_title(name) and sku != "RAVS1505074":
            for offer in records(value.get("offers", [])):
                if "availability" in offer:
                    if value.get("inLanguage") and not offer.get("inLanguage"):
                        yield offer | {"inLanguage": value["inLanguage"]}
                    else:
                        yield offer


def target_stock_offers(page, result):
    offers = list(offers_for(page))
    labelled = []
    for offer in offers:
        language = str(offer.get("inLanguage", ""))
        language_code = language.strip().lower().replace("_", "-").split("-", 1)[0]
        label = " ".join((str(offer.get("name", "")), language))
        sku = str(offer.get("sku", "")).strip().upper()
        incompatible = (
            bool(OTHER_LANGUAGE.search(label) or OTHER_PACKAGING.search(label))
            or language_code in {"de", "fr", "ja", "jp", "zh", "cn", "it", "es"}
            or any(int(quantity) != 12 for quantity in BOOSTER_QUANTITY.findall(label))
            or sku == "RAVS1505074"
        )
        labelled.append((offer, incompatible, language_code == "en" or bool(ENGLISH.search(label))))
    if not any(incompatible for _, incompatible, _ in labelled):
        return offers
    result["variantvoorraad_gemengd"] = True
    # Once the offers disagree on edition, generic availability cannot identify the target.
    return [offer for offer, incompatible, english in labelled if english and not incompatible]



def safe_read_url(url):
    from urllib.parse import unquote_plus
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("Unsafe URL")
    def decoded(value):
        for _ in range(8):
            next_value = unquote_plus(value)
            if next_value == value:
                return value.lower()
            value = next_value
        raise ValueError("Excessive URL encoding")
    path = decoded(parts.path).replace("\\", "/")
    if re.search(r"/(?:cart|checkout|basket|warenkorb|winkelwagen|panier|add[-_]to[-_]cart|remove[-_]item)(?:[/;.]|$)", path):
        raise ValueError("Cart route blocked")
    query = decoded(parts.query)
    if re.search(r"(?:add[\W_]*to[\W_]*(?:cart|basket)|remove[\W_]*item|wc[\W_]*ajax|checkout|update[\W_]*cart|clear[\W_]*cart|empty[\W_]*cart)", query):
        raise ValueError("Mutating query blocked")
    return url


def product_url_allowed(url):
    try:
        safe_read_url(url)
        parts = urlsplit(url)
        return parts._replace(fragment="").geturl() == FEENTURM_COLLECTOR_ROUTE or not re.search(
            r"24[-_ ](?:boosters?|packs)", parts.path, re.I
        )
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
    description = " ".join(str(product.get(k, "")) for k in ("title", "description", "body_html"))
    description = RELATED_PRODUCTS.split(description, maxsplit=1)[0]
    if not collector_title(title) or not PACKS.search(description) or OTHER_PACKAGING.search(description) or WAITLIST.search(description):
        return []
    variants=product.get("variants",[])
    result=[]
    for v in variants:
        label=" ".join(str(v.get(k,"")) for k in ("title","option1","option2","option3"))
        if v.get("available") is not True: continue
        if OTHER_LANGUAGE.search(label) or OTHER_PACKAGING.search(label):
            continue
        if str(v.get("sku", "")).strip().upper() == "RAVS1505074":
            continue
        if any(int(quantity) != 12 for quantity in BOOSTER_QUANTITY.findall(label)):
            continue
        if not (ENGLISH.search(label) or (len(variants) == 1 and target_identity(title, description))): continue
        result.append({"url":url,"status":"kans_onvolledig","prijs":v.get("price"),"bron":"shopify_variant","sku":v.get("sku"),"barcode":v.get("barcode"),"variant_id":v.get("id")})
    return result

def sitemap_routes(domain):
    from xml.etree import ElementTree as ET
    if not domain:
        return []
    base="https://"+domain
    pending=[base+"/sitemap.xml",base+"/sitemap_index.xml"]
    seen=set()
    found=[]
    def fetch(url):
        products, children = [], []
        try:
            with build_opener(SafeRedirect()).open(Request(url,headers={"User-Agent":"LorcanaAvailabilityCheck/1.0"}),timeout=4) as response:
                if not same_site(domain,host(response.geturl())):
                    return products, children
                raw=response.read(1500000)
            if b"<!DOCTYPE" in raw.upper():
                return products, children
            root=ET.fromstring(raw)
            for loc in root.iter():
                if loc.tag.split("}")[-1]!="loc" or not loc.text: continue
                target=loc.text.strip()
                if not product_url_allowed(target) or not same_site(domain,host(target)): continue
                if EXACT.search(target) and COLLECTOR.search(target): products.append(target)
                elif "sitemap" in target.lower() and "product" in target.lower(): children.append(target)
        except Exception:
            pass
        return products, children
    with ThreadPoolExecutor(max_workers=2) as executor:
        while pending and len(seen)<5:
            batch=[]
            while pending and len(batch)<2 and len(seen)<5:
                url=pending.pop(0)
                if url in seen or not product_url_allowed(url) or not same_site(domain,host(url)): continue
                seen.add(url)
                batch.append(url)
            for products, children in executor.map(fetch,batch):
                found.extend(products)
                pending.extend(children)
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


def platform_routes(store, quality_evidence=None):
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
    def check(endpoint):
        path, kind = endpoint
        routes, evidence = [], []
        observation = None
        try:
            with build_opener(SafeRedirect()).open(Request(base+path,headers={"Accept":"application/json","User-Agent":"LorcanaAvailabilityCheck/1.0"}),timeout=5) as response:
                if not same_site(domain,host(response.geturl())):
                    return routes, evidence
                data=json.loads(response.read(500000))
                observed_url = response.geturl()
            items=data["resources"]["results"]["products"] if kind=="shopify" else data
            if not isinstance(items, list) or not all(isinstance(item, dict) and isinstance(item.get("title") or item.get("name"), str) for item in items):
                return routes, evidence
            if quality_evidence is not None:
                observation = {"kind": "catalogue_query", "provider": kind, "url": observed_url, "query": "Into the Inkdark", "checked_at": datetime.now(timezone.utc).isoformat(), "items": len(items), "limit": 10 if kind=="shopify" else 20, "match": any(collector_title(item.get("title") or item.get("name","")) for item in items)}
                quality_evidence.append(observation)
            for item in items:
                title=item.get("title") or item.get("name","")
                url=urljoin(base,item.get("url") or item.get("permalink",""))
                if collector_title(title) and same_site(domain,host(url)):
                    if product_url_allowed(url):
                        routes.append(url)
                        if kind=="shopify" and "/products/" in urlsplit(url).path:
                            try:
                                detail=urlunsplit(("https",urlsplit(url).netloc,urlsplit(url).path.rstrip("/")+".js","",""))
                                with build_opener(SafeRedirect()).open(Request(detail,headers={"Accept":"application/json"}),timeout=5) as response:
                                    evidence.extend(shopify_variant_evidence(json.loads(response.read(500000)),url))
                            except Exception:
                                pass
                        description = " ".join(str(item.get(k, "")) for k in ("name", "title", "description", "short_description", "body"))
                        description = RELATED_PRODUCTS.split(description, maxsplit=1)[0]
                        if target_identity(title, description) and not OTHER_LANGUAGE.search(description) and not WAITLIST.search(description):
                            available = (
                                kind == "woo" and item.get("type") != "variable" and not item.get("variations")
                                and item.get("is_purchasable") is True and item.get("is_in_stock") is True
                                and item.get("is_on_backorder") is not True
                                and str(item.get("sku", "")).strip().upper() != "RAVS1505074"
                            )
                            if available is True:
                                evidence.append({"url":url,"status":"kans_onvolledig","prijs":None,"bron":kind+"_api"})
        except Exception:
            pass
        return routes, evidence
    with ThreadPoolExecutor(max_workers=2) as executor:
        for found, signals in executor.map(check, endpoints):
            routes.extend(found)
            evidence.extend(signals)
    return list(dict.fromkeys(routes)), evidence

def offer_pickup_only(offer):
    availability = str(offer.get("availability", "")).rstrip("/").rsplit("/", 1)[-1].lower()
    if availability == "instoreonly":
        return True
    methods = offer.get("availableDeliveryMethod") or []
    methods = methods if isinstance(methods, list) else [methods]
    names = {
        str(method.get("@id", "") if isinstance(method, dict) else method)
        .rstrip("/").rsplit("/", 1)[-1].lower()
        for method in methods
    }
    return names == {"onsitepickup"}


def offer_shipping_evidence(offer, url):
    """Only explicit NL destination and finite EUR rate on this offer count."""
    from decimal import Decimal, InvalidOperation
    details = [] if offer_pickup_only(offer) else offer.get("shippingDetails", [])
    if isinstance(details, dict):
        details = [details]
    positive = negative = False
    rates = set()
    for detail in details if isinstance(details, list) else []:
        if not isinstance(detail, dict):
            continue
        dest = detail.get("shippingDestination", {})
        if not isinstance(dest, dict) or dest.get("addressCountry") != "NL":
            continue
        if detail.get("doesNotShip") is True:
            negative = True
            continue
        rate = detail.get("shippingRate", {})
        if not isinstance(rate, dict) or rate.get("currency") != "EUR":
            continue
        try:
            amount = Decimal(str(rate.get("value")))
            if amount.is_finite() and amount >= 0:
                positive = True
                rates.add(amount)
        except (InvalidOperation, ValueError):
            pass
    conflict = (positive and negative) or len(rates) > 1
    return {"verzending_nederland_bevestigd": positive and not conflict,
            "shipping_evidence_url": url, "shipping_evidence_scope": "product_offer",
            "shipping_conflict": conflict}



def dondersteen_public_routes():
    base = "https://de-dondersteen.nl"
    queries = ("Into the Inkdark", "donkere inkt", "4005555051169", "RAV12005116", "collector")
    pending = [base+"/products.json?limit=250&page=1", base+"/collections/disney-lorcana/products.json?limit=250&page=1", base+"/collections/disney-lorcana?sort_by=created-descending", base+"/sitemap.xml", base]
    pending += [base+"/search/suggest.json?"+urlencode({"q":q,"resources[type]":"product","resources[limit]":10}) for q in queries]
    pending += [base+"/search?"+urlencode({"q":q,"type":"product"}) for q in queries]
    seen, routes, evidence = set(), [], []
    from xml.etree import ElementTree as ET
    while pending and len(seen)<40:
        url=pending.pop(0)
        if url in seen or not same_site(host(base),host(url)):
            continue
        seen.add(url)
        try:
            with build_opener(SafeRedirect()).open(Request(url,headers={"User-Agent":"LorcanaAvailabilityCheck/1.0","Cache-Control":"no-cache"}),timeout=5) as response:
                raw=response.read(2000001)
                age=response.headers.get("Age")
            if len(raw)>2000000:
                evidence.append({"url":url,"status":"truncated"})
                continue
            evidence.append({"url":url,"status":"reached","cache_age":age})
            candidates=[]
            if ".json" in url:
                data=json.loads(raw)
                products=data.get("products",data.get("resources",{}).get("results",{}).get("products",[]))
                for p in products:
                    label=" ".join(str(p.get(k,"")) for k in ("title","handle","body_html"))
                    if EXACT.search(label) and COLLECTOR.search(label):
                        target = urljoin(base, p.get("url") or "/products/"+p.get("handle",""))
                        candidates.append(target)
                        if p.get("id") is not None and same_site(host(base), host(target)) and product_url_allowed(target):
                            evidence.append({"status":"product_discovered","product_id":str(p["id"]),"url":target})
                if len(products)==250 and "page=" in url:
                    pending.append(url.rsplit("page=",1)[0]+"page="+str(int(url.rsplit("page=",1)[1])+1))
            elif "sitemap" in url:
                if b"<!DOCTYPE" in raw.upper():
                    continue
                for loc in ET.fromstring(raw).iter():
                    if loc.tag.split("}")[-1]=="loc" and loc.text:
                        target=loc.text.strip()
                        if "sitemap" in target and "product" in target and same_site(host(base),host(target)):
                            pending.append(target)
                        else:
                            candidates.append(target)
            else:
                page=ShopPage()
                page.feed(raw.decode("utf-8",errors="replace"))
                candidates.extend(page.links)
            for href in candidates:
                target=urljoin(base,href)
                if same_site(host(base),host(target)) and product_url_allowed(target) and EXACT.search(target) and COLLECTOR.search(target):
                    routes.append(target)
        except HTTPError as error:
            evidence.append({"url":url,"status":"http_error","code":error.code})
            if error.code in (403,429):
                return list(dict.fromkeys(routes)),evidence,True
        except (OSError,ValueError,LookupError,ET.ParseError) as error:
            evidence.append({"url":url,"status":type(error).__name__})
    if pending:
        evidence.append({"status":"route_budget_exhausted","remaining":len(pending)})
    return list(dict.fromkeys(routes)),evidence,False

def inspect_store(store):
    result = {key: store[key] for key in ("id", "winkel", "url", "land")}
    result |= {"poging": False, "eigen_site": False, "status": "geen_route", "prijs": None}
    if excluded_nl_merchant(store["url"]):
        return result | {"verzendbeperking": True, "shipping_evidence_url": LANTRE_SHIPPING_POLICY}
    if not store["url"]:
        return search_fallback(store, result)

    result["poging"] = True
    if "dondersteen_observations" in store:
        result["dondersteen_observations"] = store["dondersteen_observations"]
        if store.get("dondersteen_blocked"):
            return result | {"status":"technische_fout","dondersteen_blocked":True}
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
    queue = list(dict.fromkeys([*store["fallback"], store["url"]] if "dondersteen_observations" in store else [store["url"], *store["fallback"]]))
    seen = set()
    forbidden_hosts = set()
    errors = []
    for _ in range(7):
        if not queue:
            break
        url = queue.pop(0)
        if url in seen or host(url) in forbidden_hosts:
            continue
        seen.add(url)
        try:
            final_url, page = read_page(url)
        except (OSError, ValueError, LookupError) as error:
            errors.append("Webshop "+host(url)+": "+str(error))
            if isinstance(error, HTTPError) and error.code == 403:
                forbidden_hosts.add(host(url))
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
        title = preferred_product_title(page.title, page.heading)
        primary = RELATED_PRODUCTS.split(visible, maxsplit=1)[0]
        identity = target_identity(title, primary)
        explicit_sold_out = (
            identity
            and final_url.rstrip("/") in (FEENTURM_COLLECTOR_ROUTE, TOYSPLANETS_COLLECTOR_ROUTE, OUTPOST_BRUSSELS_COLLECTOR_ROUTE, *CARDCOSMOS_COLLECTOR_ROUTES)
            and re.search(r"\b(?:sold out|ausverkauft|uitverkocht|épuisé)\b", primary, re.I)
        )
        if identity:
            result.update(product_title=title, product_identity_text="12 Collector Boosters English")
            if WAITLIST.search(primary):
                return result | {"status":"binnenkort","wachtlijst":True,"actieve_bestelknop":False}
            if PREORDER_BLOCKED.search(primary):
                return result | {"status":"binnenkort","preorder_geblokkeerd":True,"actieve_bestelknop":False}
            if not explicit_sold_out and re.search(r"prijs en voorraad volgen|prijs en voorraad worden toegevoegd|preis und verfügbarkeit stehen noch nicht fest|bald verfügbar",primary,re.I):
                return result | {"status":"binnenkort","actieve_bestelknop":False}
        else:
            result.pop("product_title", None)
            result.pop("product_identity_text", None)
        offers = target_stock_offers(page, result) if identity else []
        pickup_only = [offer for offer in offers if offer_pickup_only(offer)]
        offers = [offer for offer in offers if not offer_pickup_only(offer)]
        if pickup_only and not any(str(offer["availability"]).rsplit("/", 1)[-1].lower() in OPEN for offer in offers):
            result.update(afhaalvoorraad_only=True, actieve_bestelknop=False)
            if not offers:
                return result
        for offer in offers:
            availability = str(offer["availability"]).split("/")[-1].lower()
            price = offer.get("price")
            currency = offer.get("priceCurrency")
            if availability in OPEN:
                status = "kans_onvolledig"
                if explicit_sold_out or any(str(other["availability"]).split("/")[-1].lower() not in OPEN for other in offers):
                    result["bewijs_conflict"] = True
                return result | {"status": status, "prijs": price, "valuta": currency, "http_offer_url": final_url, "http_offer_availability": availability} | offer_shipping_evidence(offer, final_url)
        if explicit_sold_out:
            return result | {"status": "uitverkocht", "actieve_bestelknop": False}
        if offers and all(str(item["availability"]).split("/")[-1].lower() in CLOSED for item in offers):
            return result | {"status": "uitverkocht"}
        if identity and re.search(r"coming soon|binnenkort beschikbaar|preis und verfügbarkeit stehen noch nicht fest|bald verfügbar|pas encore en stock", primary, re.I):
            return result | {"status": "binnenkort"}
        candidates = [
            urljoin(final_url, href)
            for href in page.links
            if EXACT.search(href) and COLLECTOR.search(href)
        ]
        queue = [
            candidate for candidate in dict.fromkeys(candidates + queue)
            if product_url_allowed(candidate)
            and (same_site(host(final_url), host(candidate)) or candidate in store["fallback"])
            and candidate not in seen
        ]
    if errors:
        result["fouten"] = errors
        if not result["eigen_site"]:
            result["status"] = "technische_fout"
    if store["domein"] in forbidden_hosts or host(store["url"]) in forbidden_hosts:
        return result | {"http_forbidden": True}
    if result["status"] in {"onbekend","technische_fout"} and not store.get("platform_checked"):
        quality_evidence = []
        routes, evidence = platform_routes(store, quality_evidence)
        result["quality_catalogue_observations"] = quality_evidence
        if not routes and store["domein"]:
            routes=sitemap_routes(store["domein"])
        if routes:
            signals_by_route = {}
            for signal in evidence:
                signals_by_route.setdefault(signal["url"].rstrip("/"), signal)
            routes.sort(key=lambda url: url.rstrip("/") not in signals_by_route)
            checked = inspect_store(store | {"url": routes[0], "fallback": routes[1:], "platform_checked": True})
            checked["quality_catalogue_observations"] = quality_evidence
            signal = signals_by_route.get(checked["url"].rstrip("/"))
            if signal and not checked.get("wachtlijst") and checked["status"] in {"onbekend", "technische_fout", "geen_route", "uitverkocht"}:
                return checked | signal | {"poging": True, "eigen_site": True, "bewijs_conflict": checked["status"] == "uitverkocht"}
            return checked
    if result["status"] in {"onbekend","technische_fout"} and result.get("priority_evidence"):
        return result["priority_evidence"]
    return search_fallback(store, result) if result["status"] in {"onbekend", "technische_fout"} else result


def optional_call_budget(name):
    try:
        return max(0, int(os.environ.get(name, "0")))
    except ValueError:
        return 0


STOP_OPTIONAL_HTTP = {401, 402, 403, 429}


tiny_lock = threading.Lock()
tiny_next = 0
tiny_budget = optional_call_budget("TINYFISH_MAX_CALLS")


def tinyfish_request(endpoint, key, timeout, *, query=None, urls=None):
    global tiny_next, tiny_budget
    with tiny_lock:
        if tiny_budget <= 0:
            return None
        if urls is not None:
            batch = urls[:min(10, tiny_budget)]
            if not batch:
                return None
            payload = json.dumps({"urls": batch, "format": "markdown", "links": True, "ttl": 0}).encode()
            request = Request(endpoint, data=payload, headers={"X-API-Key": key, "Content-Type": "application/json"})
            tiny_budget -= len(batch)
        else:
            request = Request(endpoint + "?" + urlencode(query), headers={"X-API-Key": key})
            tiny_budget -= 1
        time.sleep(max(0, tiny_next - time.monotonic()))
        tiny_next = time.monotonic() + 2.2
        try:
            with urlopen(request, timeout=timeout) as response:
                return json.load(response).get("results", [])
        except HTTPError as error:
            if error.code in STOP_OPTIONAL_HTTP:
                tiny_budget = 0
            raise


def tinyfish_search(query, land):
    key = os.environ.get("TINYFISH_API_KEY", "").strip()
    if not key:
        return None
    return tinyfish_request("https://api.search.tinyfish.ai", key, 15,
                            query={"query": query, "location": land})


def tinyfish_fetch(urls):
    key = os.environ.get("TINYFISH_API_KEY", "").strip()
    if not key:
        return []
    return tinyfish_request("https://api.fetch.tinyfish.ai", key, 40, urls=urls) or []


def apply_fetch(store, result, hits):
    if result.get("afhaalvoorraad_only") or result.get("variantvoorraad_gemengd"):
        return result
    for hit in hits:
        url = hit.get("final_url") or hit.get("url","")
        if not store["domein"] or not same_site(store["domein"], host(url)):
            continue
        title = hit.get("title","")
        visible = hit.get("text","")
        if not visible:
            continue
        result.update(eigen_site=True, poging=True, tinyfish_fetch=True)
        primary = re.split(r"(?im)^#{1,3} .*?(?:gerelateerde|related|ähnliche|kunden kauften auch|produits associés)", visible, maxsplit=1)[0]
        primary = RELATED_PRODUCTS.split(primary, maxsplit=1)[0]
        if not product_url_allowed(url):
            continue
        if target_identity(title, primary):
            result["url"] = url
            result["product_title"] = title
            result["product_identity_text"] = "12 Collector Boosters English"
            positive = re.search(r"add to cart|in winkelwagen|in den warenkorb|ajouter au panier|précommander|pre[- ]?order now|jetzt vorbestellen|nu (?:voor)?bestellen",primary,re.I)
            negative = re.search(r"uitverkocht|sold out|ausverkauft|épuisé|out of stock|nicht verfügbar",primary,re.I)
            soon = re.search(r"prijs en voorraad volgen|coming soon|binnenkort beschikbaar|notify me|benachrichtigen|join (?:the )?waiting list|join waitlist|warteliste|wachtlijst",primary,re.I)
            result["status"] = "kans_onvolledig" if positive else "onbekend"
            if negative and not positive:
                result["status"] = "uitverkocht"
            if soon and not positive and not (negative and url in CARDCOSMOS_COLLECTOR_ROUTES):
                result["status"] = "binnenkort"
            if WAITLIST.search(primary) or re.search(r"preis und verfügbarkeit stehen noch nicht fest|bald verfügbar\s*[–-]\s*preis folgt", primary, re.I):
                result.update(status="binnenkort", wachtlijst=True, actieve_bestelknop=False)
                return result
            if PREORDER_BLOCKED.search(primary):
                result.update(status="binnenkort", preorder_geblokkeerd=True, actieve_bestelknop=False)
                return result
            if positive and (negative or soon):
                result["bewijs_conflict"] = True
            return result
    return result

fire_lock = threading.Lock()
fire_budget = optional_call_budget("FIRECRAWL_MAX_CALLS")


def firecrawl_request(endpoint, payload, timeout):
    global fire_budget
    key = os.environ.get("FIRECRAWL_API_KEY", "").strip()
    if not key or os.environ.get("ENABLE_PAID_FALLBACK") != "1":
        return {}
    with fire_lock:
        if fire_budget <= 0:
            return {}
        fire_budget -= 1
        request = Request("https://api.firecrawl.dev/v2/" + endpoint, data=json.dumps(payload).encode(),
                          headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=timeout) as response:
                return json.load(response).get("data", {})
        except HTTPError as error:
            if error.code in STOP_OPTIONAL_HTTP:
                fire_budget = 0
            raise


def firecrawl_scrape(url):
    data = firecrawl_request("scrape", {"url": url, "formats": ["markdown"], "maxAge": 0}, 40)
    if not data:
        return []
    meta = data.get("metadata", {})
    return [{"url": url, "final_url": meta.get("sourceURL") or url,
             "title": meta.get("title", ""), "text": data.get("markdown", "")}]


def firecrawl_search(query):
    return firecrawl_request("search", {"query": query, "limit": 3}, 15).get("web", [])


google_lock = threading.Lock()
google_blocked_until = 0.0

def product_search_query(store):
    scope = ("site:" + store["domein"]) if store["domein"] else ('"' + store["winkel"] + '" ' + {"NL":"Nederland","DE":"Deutschland","BE":"België","LU":"Luxembourg"}[store["land"]])
    sku = ' OR "281026-1"' if store["domein"] == "tbhstore.eu" else ""
    return scope + ' Lorcana (("Into the Inkdark" OR "In die Dunkeltinte" OR "donkere inkt" OR "encre sombre") (collector OR sammler) OR "4005555051169" OR "RAV12005116" OR "RAVS1505116"' + sku + ')'


def search_fallback(store, result):
    global google_blocked_until
    if store.get("read_only_p2"):
        return result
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
                    if not target_identity(preferred_product_title(page.title, page.heading), visible):
                        continue
                    offers = target_stock_offers(page, result)
                    online = [offer for offer in offers if not offer_pickup_only(offer)]
                    if offers and not online:
                        return result | {"afhaalvoorraad_only": True, "actieve_bestelknop": False}
                    for offer in online:
                        availability = str(offer["availability"]).split("/")[-1].lower()
                        if availability in OPEN:
                            return result | {"status":"kans_onvolledig","prijs":offer.get("price")}
                        if availability in CLOSED:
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
    if store["domein"] and fire_budget > 0 and os.environ.get("FIRECRAWL_API_KEY", "").strip() and os.environ.get("ENABLE_PAID_FALLBACK") == "1":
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
                    if not target_identity(preferred_product_title(page.title, page.heading), visible):
                        continue
                    offers = target_stock_offers(page, result)
                    online = [offer for offer in offers if not offer_pickup_only(offer)]
                    if offers and not online:
                        return result | {"afhaalvoorraad_only": True, "actieve_bestelknop": False}
                    for offer in online:
                        availability = str(offer["availability"]).split("/")[-1].lower()
                        if availability in OPEN:
                            return result | {"status":"kans_onvolledig","prijs":offer.get("price"),"poging":True}
                        if availability in CLOSED:
                            return result | {"status":"uitverkocht","poging":True}
                except Exception as error:
                    result.setdefault("fouten", []).append(type(error).__name__)
        except Exception as error:
            result.setdefault("fouten", []).append("Firecrawl: " + type(error).__name__)
    if os.environ.get("ENABLE_PAID_FALLBACK") == "1" and fire_budget > 0:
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
    if not url or not product_url_allowed(url):
        return False
    parts = urlsplit(url)
    if parts._replace(fragment="").geturl() in (FEENTURM_COLLECTOR_ROUTE, TOYSPLANETS_COLLECTOR_ROUTE, *CARDCOSMOS_COLLECTOR_ROUTES):
        return True
    path = parts.path
    return bool(COLLECTOR.search(path) and EXACT.search(path) and "inklands" not in path.lower())

def browser_candidate(store, result):
    if (result.get("http_rate_limited") or result.get("http_forbidden") or result.get("afhaalvoorraad_only")
            or result.get("variantvoorraad_gemengd") or os.environ.get("ENABLE_BROWSER") != "1"):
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
            headings = page.locator("h1").all_text_contents()
            title = preferred_product_title(page.title(), headings[0] if headings else "")
            body = RELATED_PRODUCTS.split(page.locator("body").inner_text(timeout=5000), maxsplit=1)[0]
            result=apply_fetch(store,result,[{"url":page.url,"title":title,"text":body}])
            result.pop("tinyfish_fetch",None)
            result["browser_poging"]=True
            product = page.locator(
                ':is(.product, product-info, [data-product-root], [itemscope][itemtype$="/Product"]):has(h1)'
            )
            forms = product.locator(
                ":is(form[action*='/cart/add'], form.cart, form[action*='add-to-cart'])"
                ":not(:is(.related, .upsells, product-recommendations, [data-product-recommendations]) *)"
            )
            result["actieve_bestelknop"] = False
            if target_identity(title, body) and forms.count() == 1:
                buttons = forms.get_by_role("button", name=re.compile(
                    r"add to cart|in winkelwagen|in den warenkorb|ajouter au panier|précommander|pre.?order|vorbestellen|bestellen", re.I
                ))
                result["actieve_bestelknop"] = any(
                    buttons.nth(i).is_visible() and buttons.nth(i).is_enabled()
                    for i in range(min(buttons.count(), 30))
                )
            if ordering_blocked(result):
                result["actieve_bestelknop"]=False
            if result["actieve_bestelknop"] and result["status"]=="kans_onvolledig":
                result["browser_positief"]=True
                result["browser_evidence_url"]=page.url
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


def merge_dondersteen_products(previous, observations):
    products = dict(previous or {})
    new_ids = []
    for item in observations:
        if item.get("status") != "product_discovered":
            continue
        key = str(item["product_id"])
        url = item["url"]
        if not same_site("de-dondersteen.nl", host(url)) or not product_url_allowed(url):
            continue
        if key not in products:
            new_ids.append(key)
        products[key] = url
    return products, new_ids


def update_route_cache(results):
    cache = load_route_cache()
    for row in results:
        if "dondersteen_observations" in row:
            key = int(row["id"])
            entry = cache.get(key, {k: row[k] for k in ("id", "winkel", "land", "url")})
            products, new_ids = merge_dondersteen_products(entry.get("dondersteen_products"), row["dondersteen_observations"])
            entry["dondersteen_products"] = products
            row["dondersteen_new_product_ids"] = new_ids
            cache[key] = entry
        if not row.get("eigen_site") or row.get("status") not in {"uitverkocht", "binnenkort", "kans_open", "kans_onvolledig"}:
            continue
        if not candidate_route(row.get("url", "")):
            continue
        cache[int(row["id"])] = cache.get(int(row["id"]), {}) | {k: row[k] for k in ("id", "winkel", "land", "url")} | {"status": row["status"], "verified_utc": datetime.now(timezone.utc).isoformat()}
    tmp = ROUTE_CACHE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(ROUTE_CACHE)


def load_organized_play_rows(rows, path=Path("organized_play_evidence.json"), snapshot=None):
    """Attach candidate evidence only; never change eligibility or stock status."""
    from organized_play import event_identity, link_evidence, write_unresolved
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        evidence = payload["stores"]
        if not isinstance(evidence, list) or any(
            not isinstance(item, dict) or
            any(not isinstance(item.get(field), str) for field in
                ("name", "country", "event_date", "evidence_url"))
            for item in evidence
        ):
            raise ValueError("Invalid Organized Play evidence")
        if snapshot is not None and Path(snapshot).exists():
            try:
                previous = json.loads(Path(snapshot).read_text(encoding="utf-8"))["records"]
                if isinstance(previous, list):
                    # Current records supersede recovered copies of the same event.
                    current_events = {event_identity(item) for item in evidence}
                    current_urls = {item["evidence_url"] for item in evidence}
                    for item in previous:
                        if isinstance(item, dict) and all(isinstance(item.get(k), str) for k in ("name", "country", "event_date", "evidence_url")):
                            if item["evidence_url"] not in current_urls and event_identity(item) not in current_events:
                                evidence.append(item | {"official_event_verified": False, "held_result_verified": False})
            except (OSError, ValueError, KeyError, TypeError):
                print("WARNING: Invalid recovered snapshot ignored")
        linked, unresolved = link_evidence(rows, evidence)
        if snapshot is not None:
            try:
                write_unresolved(snapshot, unresolved)
            except OSError:
                print("WARNING: Unresolved snapshot unavailable; continuing scan")
        if unresolved:
            print(f"INFO: {len(unresolved)} unresolved Organized Play evidence records")
        return linked
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"WARNING: Organized Play evidence unavailable: {type(error).__name__}")
        return rows


def make_stores(snapshot=None, online_only=False):
    trial = {int(row["winkel_id"]): row for row in read_csv(TRIAL)}
    # Reuse observed product routes without modifying curated database.
    try:
        cached = {int(r["id"]): r for r in json.loads(Path("runs/latest-direct.json").read_text(encoding="utf-8"))["winkels"] if r.get("eigen_site") and r.get("status") in {"uitverkocht","binnenkort","kans_open","kans_onvolledig"} and candidate_route(r.get("url", ""))}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        cached = {}
    cached = {**cached, **load_route_cache()}
    for position, row in enumerate((load_organized_play_rows(read_csv(DATABASE), snapshot=snapshot) if snapshot is not None else load_organized_play_rows(read_csv(DATABASE)))):
        if row["land"] not in {"NL", "DE", "BE", "LU"}:
            continue
        if row["land"] == "LU" and not row["domein"].strip():
            continue
        if (row.get("controleprioriteit") == "uitgesloten") != online_only or row["winkel"].casefold() == "cardjinx":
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
        aliases = list(CARDCOSMOS_COLLECTOR_ROUTES) if known == "cardcosmos.de" else []
        if row["winkel"].casefold() == "outpost brussels" and known == "web.outpost.be":
            # Keep the physical store ID; use its dedicated Brussels storefront.
            # Retain the original merchant domain for existing routes.
            aliases.append(OUTPOST_BRUSSELS_COLLECTOR_ROUTE)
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
        physical = row.get("fysieke_lgs_status", "ongeverifieerd")
        priority = "P2" if online_only else "P0" if row.get("controleprioriteit") == "P0" else "verificatie"
        yield {"id": index, "land": row["land"], "domein": known, "winkel": row["winkel"], "url": routes[0] if routes else "", "fallback": routes[1:], "prioriteit": priority, "fysieke_lgs_status": physical, "fysieke_lgs_adres": row.get("fysieke_lgs_adres", ""), "fysieke_lgs_bewijs_url": row.get("fysieke_lgs_bewijs_url", ""), "webshop_id": row.get("webshop_id", ""), "verzendclassificatie": row.get("verzendclassificatie", ""), "championship_gehouden_datum": row.get("championship_gehouden_datum", ""), "play_hub_niveau": row.get("play_hub_niveau", ""), "organized_play_evidence": row.get("organized_play_evidence", [])}


def apply_shipping(result, classification):
    classification = classification if classification in {"NL_bevestigd", "NL_geen_verzending"} else "NL_te_verifieren"
    result["verzendclassificatie"] = classification
    if classification == "NL_geen_verzending":
        result["verzending_nederland_bevestigd"] = False
        if result.get("status", "").startswith("kans_"):
            result.update(status="kans_onvolledig", verzendbeperking=True)
    return result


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


def merchant_status_scope(row):
    if not row.get("eigen_site") or row.get("status") not in {
        "uitverkocht", "binnenkort", "kans_onvolledig", "kans_open",
    }:
        return None
    if row.get("afhaalvoorraad_only"):
        return "afhalen_vestiging_onbekend"
    return "webshop"


def finalize_scan_evidence(row, store):
    apply_shipping(row, store.get("verzendclassificatie"))
    # Same merchant, two technical routes: not independent external evidence.
    row["technisch_gecorroboreerd"] = bool(row.get("browser_positief") and row.get("http_offer_url") and row.get("http_offer_url") == row.get("browser_evidence_url") == row.get("url") and row.get("http_offer_availability") in OPEN and not row.get("bewijs_conflict"))
    row["onafhankelijk_bevestigd"] = False  # No validated independent stock source yet.
    if not has_product_shipping_evidence(row):
        row["verzending_nederland_bevestigd"] = False
    finalize_order_status(row, store)
    row["betrouwbaarheid"] = confidence_level(row)
    return row


def has_product_shipping_evidence(result):
    return (
        result.get("shipping_evidence_scope") == "product_offer"
        and bool(result.get("url"))
        and result.get("shipping_evidence_url") == result["url"]
        and not result.get("shipping_conflict")
    )


def finalize_order_status(result, store):
    """Fail closed: only explicit, complete read-only evidence permits promotion."""
    from decimal import Decimal, InvalidOperation
    try:
        price = Decimal(str(result.get("prijs")))
        valid_price = price.is_finite() and price > 0
    except (InvalidOperation, ValueError):
        valid_price = False
    url = result.get("url", "")
    valid = (
        result.get("eigen_site") is True
        and bool(store.get("domein")) and same_site(store["domein"], host(url))
        and product_url_allowed(url)
        and bool(EXACT.search(result.get("product_title", "")))
        and bool(COLLECTOR.search(result.get("product_title", "")))
        and result.get("product_identity_text") == "12 Collector Boosters English"
        and has_product_shipping_evidence(result)
        and valid_price and result.get("valuta") == "EUR"
        and store.get("fysieke_lgs_status") == "ja"
        and store.get("verzendclassificatie") == "NL_bevestigd"
        and all(result.get(k) is True for k in ("actieve_bestelknop", "verzending_nederland_bevestigd", "onafhankelijk_bevestigd"))
        and not ordering_blocked(result)
        and not any(result.get(k) for k in ("bewijs_conflict", "verzendbeperking", "afhaalvoorraad_only"))
    )
    if result.get("status") in {"kans_open", "kans_onvolledig"}:
        result["status"] = "kans_open" if valid else "kans_onvolledig"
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
        result = {"url": url, "source_url": url, "evidence_class": "discovery_only", "onafhankelijk_bevestigd": False, "checked_at": datetime.now(timezone.utc).isoformat(), "status": "onbekend"}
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
            if source_type == "reference_only":
                return result | {"reference_only": True}
            result["voorraadsignalen"] = [str(o.get("availability")) for o in offers_for(page)]
            result["nader_verifieren"] = any(s.rsplit("/",1)[-1].lower() in OPEN for s in result["voorraadsignalen"])
            if host(url) in COMPARATOR_DOMAINS:
                result.update(reference_only=True, merchant_confirmation=False)
                result["openbare_winkelverwijzingen"] = list(dict.fromkeys(urljoin(final, link) for link in page.links))[:250]
                result["openbare_winkeltekst"] = " ".join(page.visible)[:45000]
                result["nader_verifieren"] |= bool(re.search(
                    r"(?:in stock at [1-9]\d*\s+(?:of \d+\s+)?shops?|bij [1-9]\d*\s+winkels? op voorraad)",
                    result["openbare_winkeltekst"], re.I,
                ))
        except Exception as error:
            result.update(status="technische_fout", error=type(error).__name__)
        return result
    with ThreadPoolExecutor(max_workers=6) as executor:
        unique = {e["url"]: e for e in entries if isinstance(e, dict) and isinstance(e.get("url"), str)}
        return list(executor.map(check, unique.values()))


SIGNAL_JOURNAL = Path("runs/positive-signals.jsonl")


def append_signal_event(event):
    """Repair an interrupted append and commit one complete JSONL record."""
    from fcntl import LOCK_EX, flock

    encoded = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
    with SIGNAL_JOURNAL.open("a+b") as handle:
        flock(handle, LOCK_EX)
        end = handle.seek(0, os.SEEK_END)
        cursor = end
        while cursor:
            start = max(0, cursor - 4096)
            handle.seek(start)
            newline = handle.read(cursor - start).rfind(b"\n")
            if newline >= 0:
                cursor = start + newline + 1
                break
            cursor = start
        if cursor != end:
            handle.truncate(cursor)
        handle.write(encoded)
        handle.flush()
        os.fsync(handle.fileno())


def record_signal(row, started):
    if row.get("status") not in {"kans_open", "kans_onvolledig"}:
        return
    event = {**row, "scan_start_utc": started.isoformat(),
             "detected_utc": datetime.now(timezone.utc).isoformat()}
    append_signal_event(event)
    from supabase_storage import persist
    import hashlib
    event_key = hashlib.sha256(json.dumps([row.get("id"), row.get("url"), started.isoformat()], ensure_ascii=False).encode()).hexdigest()
    persist("positive_signal", [{"event_key":event_key,"shop_id":row["id"],"detected_at":event["detected_utc"],"evidence":event}])


def allocation_score(store):
    """Heuristic scheduling score, not a probability or confirmed allocation."""
    from organized_play import championship_score
    tier = (store.get("play_hub_niveau") or "").strip().casefold()
    routes = [store.get("url", ""), *store.get("fallback", [])]
    return ({"legendary": 40, "standard": 30, "welcome": 0}.get(tier, 0)
            + 25 * any(candidate_route(u) for u in routes)
            + championship_score(store)
            + 10 * (store.get("verzendclassificatie") == "NL_bevestigd"))


def sale_time_routes(discovery, started):
    """Prioritize known product routes near an unambiguous announced opening."""
    times_by_route = {}
    for source in discovery:
        for announcement in source.get("aankondigingen", []):
            if announcement["signal"] != "verify_announcement":
                continue
            url = announcement["url"]
            # Feed product links identify their own route. Only a single matching
            # product link can associate an article's opening time to a product.
            candidates = ([url] if announcement_product_route(url) else [
                route for route in source.get("kandidaat_urls", [])
                if announcement_product_route(route) and same_site(host(url), host(route))
            ])
            if len(candidates) == 1:
                key = candidates[0].rstrip("/")
                times_by_route.setdefault(key, set()).update(announcement.get("opening_times_utc", []))

    ready = set()
    for route, times in times_by_route.items():
        if len(times) != 1:
            continue
        opening = datetime.fromisoformat(next(iter(times)))
        until_opening = opening - started
        if -timedelta(hours=1) <= until_opening <= timedelta(minutes=15):
            ready.add(route)
    return ready


def store_priority(store, sale_routes=()):
    due = any(url.rstrip("/") in sale_routes for url in [store.get("url", ""), *store.get("fallback", [])])
    return (store.get("prioriteit") != "P0", not due, -allocation_score(store))


def verify_pending_locations(stores, started):
    """Recheck up to five first-party address leads, rotating across scheduled runs."""
    from organized_play import normalize_name

    pending = sorted(
        (store for store in stores if store.get("fysieke_lgs_status") == "ongeverifieerd"
         and store.get("fysieke_lgs_adres") and store.get("fysieke_lgs_bewijs_url")
         and same_site(store.get("domein"), host(store["fysieke_lgs_bewijs_url"]))
         and product_url_allowed(store["fysieke_lgs_bewijs_url"])),
        key=lambda store: store["id"],
    )
    if not pending:
        return []
    offset = int(started.timestamp() // 3600) * 5 % len(pending)

    def check(store):
        source = store["fysieke_lgs_bewijs_url"]
        row = {k: store[k] for k in ("id", "winkel", "land", "fysieke_lgs_adres")}
        row.update(source_url=source, checked_at=datetime.now(timezone.utc).isoformat())
        try:
            final, page = read_page(source)
        except (OSError, ValueError, LookupError) as error:
            return row | {"status": "onbereikbaar", "error": getattr(error, "code", type(error).__name__)}
        visible = " ".join(page.visible)
        address = normalize_name(store["fysieke_lgs_adres"])
        match = bool(len(address) >= 12 and address in normalize_name(visible))
        opening = bool(re.search(r"openingstijden|öffnungszeiten|horaires d[’']ouverture|opening hours", visible, re.I))
        return row | {"url": final, "status": "adres_en_openingstijden" if match and opening else "onbeslist",
                      "adres_aangetroffen": match, "openingstijden_aangetroffen": opening}

    with ThreadPoolExecutor(max_workers=5) as executor:
        return list(executor.map(check, (pending[offset:] + pending[:offset])[:5]))


def comparator_embedded_merchant(link, source, known):
    """Extract explicit merchant URLs without requesting tracking endpoints."""
    parts = urlsplit(link)
    if parts.scheme != "https" or not same_site(host(source), host(link)):
        return None
    targets = set()
    for key, value in parse_qsl(parts.query, max_num_fields=40):
        if key.casefold() not in {"url", "target", "redirect", "destination", "merchant_url", "product_url", "to", "u"}:
            continue
        try:
            dest = urlsplit(value)
            if dest.scheme != "https" or dest.username or dest.password or dest.port not in (None, 443):
                continue
            if excluded_nl_merchant(value) or not any(same_site(h, host(value)) for h in known):
                continue
            if candidate_route(value):
                targets.add(value)
        except ValueError:
            continue
    return next(iter(targets)) if len(targets) == 1 else None


class NoOfferRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def restockhero_offer_target(link, source, known, *, discovery_only=False):
    """One read-only request to an exact offer endpoint; never follow its redirect."""
    parts = urlsplit(link)
    if host(source) not in {"restockhero.eu", "www.restockhero.eu"}:
        return None
    if parts.netloc not in {"restockhero.eu", "www.restockhero.eu"} or parts.scheme != "https":
        return None
    if not re.fullmatch(r"/api/go/offer/[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", parts.path):
        return None
    if parts.fragment:
        return None
    try:
        params = parse_qsl(parts.query, strict_parsing=True, max_num_fields=2)
    except ValueError:
        return None
    if len(dict(params)) != len(params) or any(pair not in {("plain", "1"), ("utm_source", "seo")} for pair in params):
        return None
    endpoint = parts._replace(query="plain=1" if ("plain", "1") in params else "").geturl()
    try:
        with build_opener(NoOfferRedirect()).open(Request(endpoint, headers={"User-Agent": "LorcanaAvailabilityCheck/1.0"}), timeout=4) as response:
            if response.headers.get_content_type() != "text/plain":
                return None
            target = response.read(2049).decode("utf-8").strip()
            if len(target) > 2048 or any(character.isspace() for character in target):
                return None
    except HTTPError as error:
        try:
            if error.code not in (301, 302, 303, 307, 308):
                return None
            target = error.headers.get("Location", "")
        finally:
            error.close()
    except (OSError, ValueError):
        return None
    try:
        dest = urlsplit(target)
        if dest.scheme != "https" or dest.username or dest.password or dest.port not in (None, 443):
            return None
        if not discovery_only and (excluded_nl_merchant(target) or not any(same_site(h, host(target)) for h in known)):
            return None
        return target if candidate_route(target) else None
    except ValueError:
        return None


def comparator_product_url(url):
    """Keep variant queries while removing comparator referral parameters."""
    parts = urlsplit(url)
    if not parts.query:
        return url
    fields = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=40)
    filters = [(key, value) for key, value in fields if not key.casefold().startswith("utm_")]
    return parts._replace(query=urlencode(filters)).geturl() if len(fields) != len(filters) else url


def follow_comparator_leads(stores, discovery, diagnostics=None, rendered_links=None):
    """Bounded read-only discovery; only known merchant domains, never stock proof."""
    rendered_links = rendered_links or {}
    known = {s["domein"] for s in stores if s.get("domein")}
    seen = set()
    leads = []
    leads_by_route = {}
    offer_attempts = 0
    def note(source, reason, count=1):
        if diagnostics is not None:
            bucket = diagnostics.setdefault(source, {})
            bucket[reason] = bucket.get(reason, 0) + count
    def read(url):
        safe_read_url(url)
        return read_page(url)
    for row in discovery:
        source = row.get("source_url") or row.get("url", "")
        if host(source) not in COMPARATOR_DOMAINS:
            continue
        routes = list(row.get("kandidaat_urls", []))
        if row.get("productidentiteit") and row.get("nader_verifieren"):
            routes.insert(0, row.get("url") or source)
        for url in list(dict.fromkeys(routes))[:3]:
            if not same_site(host(source), host(url)) or url in seen or len(seen) >= 9:
                continue
            seen.add(url)
            try:
                if url == row.get("url") and "openbare_winkelverwijzingen" in row:
                    final, links, visible = url, row["openbare_winkelverwijzingen"], row["openbare_winkeltekst"]
                else:
                    final, page = read(url)
                    links = list(dict.fromkeys(urljoin(final, x) for x in page.links))
                    visible = " ".join(page.visible)
                if host(source) == "restockhero.eu" and re.search(r"\bL[’']Antre de Po\b", visible, re.I):
                    note(source, "nl_shipping_policy_match")
                if same_site(host(source), host(final)):
                    dynamic = [
                        link for link in rendered_links.get(final, ())
                        if link.startswith("https://") and (product_url_allowed(link) or same_site(host(source), host(link)))
                    ]
                    merged = list(dict.fromkeys(dynamic + links))
                    note(source, 'new_rendered_links', len(merged) - len(links))
                    links = merged
                # Public merchant names are hints, not current offer attribution.
                merchant_hints = []
                for store in stores:
                    name = store.get("winkel", "").strip()
                    domain = store.get("domein", "")
                    if len(name) < 4 or not domain or not re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", visible, re.I):
                        continue
                    for route in [store.get("url", ""), *store.get("fallback", [])]:
                        if candidate_route(route) and same_site(domain, host(route)):
                            merchant_hints.append(route)
                            break
                links = list(dict.fromkeys(merchant_hints + links))
                note(source, 'unique_links', len(links))
                for link in links[:100]:
                    if len(leads) >= 12:
                        return leads
                    if excluded_nl_merchant(link):
                        note(source, "nl_shipping_excluded")
                        continue
                    if announcement_product_route(link) and host(link) not in COMPARATOR_DOMAINS:
                        try:
                            link = comparator_product_url(link)
                        except ValueError:
                            continue
                    existing = leads_by_route.get(link.rstrip("/"))
                    if existing:
                        sources = existing.setdefault("source_urls", [existing["source_url"]])
                        if source not in sources:
                            sources.append(source)
                        continue
                    if link in seen or len(seen) >= 21:
                        note(source, 'duplicate_or_budget')
                        continue
                    if not any(same_site(h, host(link)) for h in known):
                        try:
                            resolved = comparator_embedded_merchant(link, source, known)
                        except ValueError:
                            resolved = None
                        if not resolved and offer_attempts < 3 and '/api/go/offer/' in link:
                            offer_attempts += 1
                            resolved = restockhero_offer_target(link, source, known, discovery_only=True)
                            note(source, 'offer_resolution_attempt')
                        if not resolved:
                            note(source, 'unknown_or_indirect_domain')
                            parts = urlsplit(link)
                            if same_site(host(source), host(link)):
                                note(source, 'rejected_same_comparator_domain')
                            elif parts.scheme != 'https':
                                note(source, 'rejected_non_https')
                            else:
                                note(source, 'rejected_external_domain')
                                if announcement_product_route(link) and host(link) not in COMPARATOR_DOMAINS:
                                    candidate = {"url": link, "source_url": source, "reference_only": True, "merchant_candidate": True, "evidence_class": "discovery_only", "onafhankelijk_bevestigd": False, "merchant_confirmation": False}
                                    leads.append(candidate)
                                    leads_by_route[link.rstrip("/")] = candidate
                            continue
                        link = comparator_product_url(resolved)
                        note(source, 'embedded_merchant_url')
                        existing = leads_by_route.get(link.rstrip("/"))
                        if existing:
                            sources = existing.setdefault("source_urls", [existing["source_url"]])
                            if source not in sources:
                                sources.append(source)
                            continue
                        if link in seen:
                            continue
                    if excluded_nl_merchant(link):
                        note(source, "nl_shipping_excluded")
                        continue
                    if not candidate_route(link):
                        note(source, 'not_product_route')
                        continue
                    if host(link) in COMPARATOR_DOMAINS:
                        continue
                    if not any(same_site(h, host(link)) for h in known):
                        if announcement_product_route(link):
                            candidate = {"url": link, "source_url": source, "reference_only": True, "merchant_candidate": True, "evidence_class": "discovery_only", "onafhankelijk_bevestigd": False, "merchant_confirmation": False}
                            leads.append(candidate)
                            leads_by_route[link.rstrip("/")] = candidate
                        continue
                    seen.add(link)
                    try:
                        target, product = read(link)
                        visible = " ".join(product.visible)
                        if excluded_nl_merchant(target) or not any(same_site(h, host(target)) for h in known) or not same_site(host(link), host(target)):
                            continue
                        if not target_identity(preferred_product_title(product.title, product.heading), visible):
                            note(source, 'identity_rejected')
                            continue
                        existing = leads_by_route.get(target.rstrip("/"))
                        if existing:
                            existing.setdefault("source_urls", [existing["source_url"]]).append(source)
                            continue
                        lead = {"url": target, "source_url": source, "comparator_url": final, "checked_at": datetime.now(timezone.utc).isoformat(), "productidentiteit": True, "reference_only": True, "merchant_confirmation": False, "kandidaat_urls": [target], "evidence_class": "discovery_only", "onafhankelijk_bevestigd": False}
                        leads.append(lead)
                        leads_by_route[target.rstrip("/")] = lead
                        leads_by_route[link.rstrip("/")] = lead
                    except HTTPError as error:
                        note(source, "merchant_http_" + str(error.code))
                    except Exception as error:
                        note(source, 'merchant_error_' + type(error).__name__)
                        continue
            except Exception as error:
                note(source, 'comparator_error_' + type(error).__name__)
                continue
    return leads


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
            if OUTPOST_BRUSSELS_COLLECTOR_ROUTE in routes:
                routes.remove(OUTPOST_BRUSSELS_COLLECTOR_ROUTE)
                routes.insert(0, OUTPOST_BRUSSELS_COLLECTOR_ROUTE)
            store["url"], store["fallback"] = routes[0], routes[1:]
            count += 1
    return count


def scan_online_only():
    """Separate read-only channel; never consumes primary executor capacity."""
    results = []
    for store in make_stores(online_only=True):
        try:
            row = inspect_store(store | {"read_only_p2": True})
            if row["status"] == "kans_open":
                row["status"] = "kans_onvolledig"
            apply_shipping(row, store.get("verzendclassificatie"))
            results.append(row | {"id": store["id"], "prioriteit": "P2"})
        except Exception as error:
            results.append({"id": store["id"], "winkel": store["winkel"], "status": "technische_fout", "fouten": [type(error).__name__]})
    from organized_play import write_unresolved
    write_unresolved(Path("runs/online-only.json"), results)
    return results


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


def dondersteen_priority_enabled():
    return True


def main():
    started = datetime.now(timezone.utc)
    stores = list(make_stores(snapshot=Path("runs/organized-play-unresolved.json")))
    event_discovery = None
    if os.getenv("ENABLE_PUBLIC_EVENT_DISCOVERY") == "1":
        from organized_play_discovery import discover_events
        event_discovery = discover_events(stores, started.date())
    for store in stores:
        if dondersteen_priority_enabled() and 'dondersteen' in str(store.get('winkel','')).lower():
            routes, observations, blocked = dondersteen_public_routes()
            store['dondersteen_observations'] = observations
            store['dondersteen_blocked'] = blocked
            previous = load_route_cache().get(int(store['id']), {}).get('dondersteen_products', {})
            known = [url for url in previous.values() if same_site('de-dondersteen.nl', host(url)) and product_url_allowed(url)]
            store['fallback'] = list(dict.fromkeys(routes + known + store['fallback']))
    priority_results = {}
    for store in stores:
        if "dondersteen_observations" not in store:
            continue
        try:
            row = inspect_store(store)
        except Exception as error:
            row = {k:store[k] for k in ("id","winkel","land","url")} | {"poging":True,"eigen_site":False,"status":"technische_fout","fouten":[type(error).__name__],"dondersteen_observations":store["dondersteen_observations"]}
        priority_results[store["id"]] = row
        try:
            record_signal(row, started)
        except OSError:
            print("WARNING: Dondersteen signal journal unavailable")
    discovery = scan_discovery_sources()
    vercel_discovery = configured_vercel_discovery(started)
    if vercel_discovery is not None:
        discovery.extend(vercel_discovery["sources"])
    comparator_diagnostics = {}
    discovery.extend(follow_comparator_leads(stores, discovery, comparator_diagnostics))
    for source in discovery:
        source.pop("openbare_winkelverwijzingen", None)
        source.pop("openbare_winkeltekst", None)
    linked = attach_discovered_routes(stores, discovery)
    sale_routes = sale_time_routes(discovery, started)
    comparator_routes = {
        row["url"].rstrip("/"): row.get("source_urls", [row["source_url"]])
        for row in discovery if row.get("kandidaat_urls") == [row["url"]]
        and row.get("productidentiteit") and row.get("merchant_confirmation") is False
    }
    stores.sort(key=lambda store: (not any(u.rstrip("/") in comparator_routes for u in [store["url"], *store["fallback"]]), store_priority(store, sale_routes)))
    def safe_inspect(store):
        try:
            result=priority_results.get(store["id"])
            if result is None:
                result=inspect_store(store)
            else:
                result=result.copy()
            if not result.get("dondersteen_blocked") and result["status"] in {"onbekend","technische_fout","kans_onvolledig","kans_open"}:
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
                row.update(
                    id=store["id"], winkel=store["winkel"], land=store["land"],
                    fysieke_lgs_status=store["fysieke_lgs_status"],
                    webshop_id=store["webshop_id"], prioriteit=store["prioriteit"],
                    gedeeld_webshop_bewijs_van=group[0]["id"],
                    organized_play_evidence=report_event_evidence(store),
                )
                if row["fysieke_lgs_status"] != "ja" and row["status"] == "kans_open":
                    row["status"] = "kans_onvolledig"
                finalize_scan_evidence(row, store)
                row["productstatus_bereik"] = merchant_status_scope(row)
                row["checked_at"] = datetime.now(timezone.utc).isoformat()
                row["comparator_bronnen"] = comparator_routes.get(row["url"].rstrip("/"), [])
                row["quality_merchant_domain"] = store.get("domein", "")
                if row.get("product_identity_text") == "12 Collector Boosters English" and not row.get("bewijs_conflict") and (row.get("tinyfish_fetch") or row.get("firecrawl_scrape")):
                    row["quality_alternative_observations"] = [{"kind": "alternate_exact_product", "provider": "firecrawl_scrape" if row.get("firecrawl_scrape") else "tinyfish_fetch", "url": row.get("url"), "identity": row["product_identity_text"], "verified": True, "checked_at": row["checked_at"]}]
                results.append(row)
                try:
                    if store["id"] not in priority_results or row.get("status") != priority_results[store["id"]].get("status"):
                        record_signal(row, started)
                except OSError:
                    print("WARNING: Signal journal unavailable; continuing scan")
    results.sort(key=lambda row: row["id"])
    from quality_kpi import classify, summarize
    for row in results:
        row["quality_kpi_class"] = classify(row)
    quality = summarize(results)
    from supabase_storage import persist
    storage_status = persist("shop_state", [{"shop_id":r["id"],"status":r["status"],"product_url":r.get("url"),"checked_at":r.get("checked_at",started.isoformat()),"evidence":r} for r in results])
    try:
        update_route_cache(results)
    except OSError:
        print("WARNING: Route cache unavailable; continuing report")
    summary = {
        "onafhankelijke_productbronnen": discovery,
        "winkels_met_nieuwe_zoekroute": linked,
        "supabase_storage": storage_status,
        "productstatus_bekend": sum(row["status"] in {"uitverkocht","binnenkort","kans_open"} for row in results),
        "onbeslist": sum(row["status"] in {"onbekend","technische_fout","geen_route","kans_onvolledig"} for row in results),
        "start_utc": started.isoformat(),
        "einde_utc": datetime.now(timezone.utc).isoformat(),
        "totaal": len(results),
        "direct_geprobeerd": sum(row["poging"] for row in results),
        "productidentiteit_geverifieerd": sum(row.get("product_identity_text") == "12 Collector Boosters English" for row in results),
        "eigen_sites": sum(row["eigen_site"] for row in results),
        "kansen_nader_verifieren": [row for row in results if row["status"].startswith("kans_")],
        "winkels": results,
        "quality_kpi": quality,
        "comparator_opvolging": comparator_diagnostics,
        "kandidaat_winkeldatabase": [row for row in discovery if row.get("merchant_candidate")],
    }
    if event_discovery is not None:
        summary["organized_play_discovery"] = event_discovery
    if os.getenv("ENABLE_P1_VERIFICATION") == "1":
        summary["p1_verificaties"] = verify_pending_locations(stores, started)
    if vercel_discovery is not None:
        summary["vercel_discovery_dekking"] = {
            key: value for key, value in vercel_discovery.items() if key != "sources"
        }
    summary["kansen_nader_verifieren"].extend({"url": r["url"], "winkel": host(r["url"]), "status": "kans_onvolledig", "bron": "productontdekking", "evidence_class": "discovery_only", "onafhankelijk_bevestigd": False, "voorraadsignalen": r["voorraadsignalen"]} for r in summary["onafhankelijke_productbronnen"] if r.get("nader_verifieren") and not r.get("reference_only") and not excluded_nl_merchant(r["url"]))
    planned_ids = {store["id"] for store in stores}
    if len(planned_ids) != len(stores) or {row["id"] for row in results} != planned_ids or len(results) != len(stores):
        raise ValueError("Winkel-ID's in de scan komen niet overeen met de planning")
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

