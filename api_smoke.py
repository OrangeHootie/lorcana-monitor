import json
import os
import sys
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from urllib.error import HTTPError

def run(name, url, key, header, payload, validate):
    if not key:
        print(name + ": FAIL missing secret")
        return False
    headers = {header: key, "Content-Type":"application/json"}
    try:
        with urlopen(Request(url, headers=headers, data=json.dumps(payload).encode() if payload is not None else None), timeout=60) as response:
            data = json.load(response)
            ok = bool(validate(data))
            print(name + ": " + ("PASS" if ok else "FAIL invalid response"))
            return ok
    except HTTPError as e:
        print(name + ": FAIL HTTP " + str(e.code))
    except Exception as e:
        print(name + ": FAIL " + type(e).__name__)
    return False

tiny = os.getenv("TINYFISH_API_KEY","").strip()
fire = os.getenv("FIRECRAWL_API_KEY","").strip()
url = "https://tcggeek.nl/product/disney-lorcana-into-the-inkdark-collector-booster-box/"
results = [
    run("TinyFish Search","https://api.search.tinyfish.ai?"+urlencode({"query":"Lorcana Into the Inkdark collector booster box","location":"NL"}),tiny,"X-API-Key",None,lambda x: isinstance(x.get("results"),list) and bool(x["results"])),
    run("TinyFish Fetch","https://api.fetch.tinyfish.ai",tiny,"X-API-Key",{"urls":[url],"ttl":0},lambda x:any(y.get("text") for y in x.get("results",[]))),
    run("Firecrawl Search","https://api.firecrawl.dev/v2/search","Bearer "+fire if fire else None,"Authorization",{"query":"site:tcggeek.nl Into the Inkdark collector booster box","limit":1},lambda x:x.get("success") and bool(x.get("data",{}).get("web"))),
    run("Firecrawl Scrape","https://api.firecrawl.dev/v2/scrape","Bearer "+fire if fire else None,"Authorization",{"url":url,"formats":["markdown"],"maxAge":0},lambda x:x.get("success") and bool(x.get("data",{}).get("markdown")))
]
sys.exit(0 if all(results) else 1)
