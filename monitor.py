import csv
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

DATABASE = Path("lorcana_winkeldatabase.csv")
TRIAL = Path("runs/2026-11-27-eenmalige-preorderproef.csv")
LATEST = Path("runs/latest-direct.json")
EXACT = re.compile(r"inkdark|donkere[\s_-]+inkt", re.I)
COLLECTOR = re.compile(r"collector[\s_-]+boosters?[\s_-]+(?:box|display)", re.I)
PACKS = re.compile(r"\b12\s+(?:x\s*)?collector\s+boosters?\b", re.I)
ENGLISH = re.compile(r"\b(?:engels(?:talig)?|english|EN)\b", re.I)
OPEN = {"instock", "preorder", "limitedavailability", "onlineonly"}
CLOSED = {"outofstock", "soldout", "discontinued"}


class ShopPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.structured = []
        self.visible = []
        self.script = False
        self.json_script = False
        self.style = False

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "a" and fields.get("href"):
            self.links.append(fields["href"])
        if tag == "script":
            self.script = True
            self.json_script = fields.get("type", "").lower() == "application/ld+json"
        if tag == "style":
            self.style = True

    def handle_endtag(self, tag):
        if tag == "script":
            self.script = self.json_script = False
        if tag == "style":
            self.style = False

    def handle_data(self, data):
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
    return first == second or first.endswith("." + second) or second.endswith("." + first)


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


def read_page(url):
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; LorcanaAvailabilityCheck/1.0)"})
    with urlopen(request, timeout=8) as response:
        encoding = response.headers.get_content_charset() or "utf-8"
        body = response.read(1_500_000).decode(encoding, errors="replace")
        final_url = response.geturl()
    if not same_site(host(url), host(final_url)):
        raise ValueError("Omleiding naar ander domein")
    page = ShopPage()
    page.feed(body)
    return final_url, page


def inspect_store(store):
    result = {key: store[key] for key in ("id", "winkel", "url")}
    result |= {"poging": False, "eigen_site": False, "status": "geen_route", "prijs": None}
    if not store["url"]:
        return result

    result["poging"] = True
    queue = list(dict.fromkeys([store["url"], *store["fallback"]]))
    seen = set()
    errors = []
    for _ in range(3):
        if not queue:
            break
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            final_url, page = read_page(url)
        except (OSError, ValueError, LookupError) as error:
            errors.append(str(error))
            continue

        visible = " ".join(page.visible)
        if re.search(r"just a moment|quick security check|verify you are human", visible[:500], re.I):
            errors.append("Browsercontrole")
            continue
        result |= {"eigen_site": True, "status": "onbekend", "url": final_url}
        offers = list(offers_for(page))
        for offer in offers:
            availability = str(offer["availability"]).split("/")[-1].lower()
            price = offer.get("price")
            currency = offer.get("priceCurrency")
            if availability in OPEN:
                status = "kans_open" if PACKS.search(visible) and ENGLISH.search(visible) and price else "kans_onvolledig"
                return result | {"status": status, "prijs": price, "valuta": currency}
        if offers and all(str(item["availability"]).split("/")[-1].lower() in CLOSED for item in offers):
            return result | {"status": "uitverkocht"}
        if EXACT.search(visible) and COLLECTOR.search(visible) and PACKS.search(visible):
            if EXACT.search(url) and COLLECTOR.search(url) and re.search(r"coming soon|binnenkort beschikbaar", visible, re.I):
                return result | {"status": "binnenkort"}
        candidates = [
            urljoin(final_url, href)
            for href in page.links
            if EXACT.search(href) and COLLECTOR.search(href)
        ]
        queue = [
            candidate for candidate in dict.fromkeys(candidates + queue)
            if urlsplit(candidate).scheme == "https"
            and same_site(host(final_url), host(candidate))
            and candidate not in seen
        ]
    if errors:
        result["fouten"] = errors
        if not result["eigen_site"]:
            result["status"] = "technische_fout"
    return result


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def make_stores():
    trial = {int(row["winkel_id"]): row for row in read_csv(TRIAL)}
    for position, row in enumerate(read_csv(DATABASE)):
        if row["land"] not in {"NL", "DE", "BE"}:
            continue
        index = int(row.get("winkel_id") or position)
        previous = trial.get(index, {})
        if previous.get("winkel") != row["winkel"]:
            previous = {}
        known = row["domein"].lower().removeprefix("www.")
        evidence = previous.get("bron_url", "")
        if not known and previous.get("controle") == "Eigen site geraadpleegd":
            known = host(evidence)
        options = [
            row["zoekroute_product"],
            row["productcontrole_url"],
            row["zoekroute_webshop"],
            evidence,
            "https://" + known + "/" if known else "",
        ]
        routes = [
            route for route in dict.fromkeys(options)
            if known and route.startswith("https://") and same_site(known, host(route))
        ]
        yield {"id": index, "winkel": row["winkel"], "url": routes[0] if routes else "", "fallback": routes[1:]}


def main():
    started = datetime.now(timezone.utc)
    stores = list(make_stores())
    with ThreadPoolExecutor(max_workers=12) as executor:
        results = list(executor.map(inspect_store, stores))
    summary = {
        "start_utc": started.isoformat(),
        "einde_utc": datetime.now(timezone.utc).isoformat(),
        "totaal": len(results),
        "direct_geprobeerd": sum(row["poging"] for row in results),
        "eigen_sites": sum(row["eigen_site"] for row in results),
        "kansen_nader_verifieren": [row for row in results if row["status"].startswith("kans_")],
        "winkels": results,
    }
    LATEST.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Directe pogingen: {summary['direct_geprobeerd']}/{summary['totaal']}; eigen sites: {summary['eigen_sites']}; signalen: {len(summary['kansen_nader_verifieren'])}")


if __name__ == "__main__":
    main()

