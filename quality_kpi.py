"""Conservative, mutually exclusive scan-quality metrics (batch 208)."""
from collections import Counter
from datetime import datetime
from urllib.parse import urlsplit

def fresh(obs, row):
    try:
        age = (datetime.fromisoformat(row["checked_at"]) - datetime.fromisoformat(obs["checked_at"])).total_seconds()
        return 0 <= age <= 4500
    except (KeyError, TypeError, ValueError):
        return False

def merchant_host(url):
    return (urlsplit(url).hostname or "").removeprefix("www.")

def valid_observation(obs, row):
    return bool(obs.get("url") and row.get("quality_merchant_domain") and merchant_host(obs["url"]) == row["quality_merchant_domain"].removeprefix("www.") and fresh(obs, row))

KNOWN = {"uitverkocht", "binnenkort", "kans_open"}
IDENTITY = "12 Collector Boosters English"

def classify(row):
    if row.get("product_identity_text") == IDENTITY and row.get("status") in KNOWN and row.get("eigen_site") and not row.get("bewijs_conflict"):
        return "A"
    if not row.get("bewijs_conflict"):
        for obs in row.get("quality_catalogue_observations", []):
            if valid_observation(obs, row) and obs.get("kind") == "catalogue_query" and obs.get("provider") in {"shopify", "woo"} and obs.get("query") == "Into the Inkdark" and obs.get("match") is False and type(obs.get("items")) is int and type(obs.get("limit")) is int and 0 <= obs["items"] < obs["limit"] and obs.get("scope_verified") is True:
                return "B"
        for obs in row.get("quality_alternative_observations", []):
            if valid_observation(obs, row) and obs.get("kind") == "alternate_exact_product" and obs.get("identity") == IDENTITY and obs.get("provider") in {"tinyfish_fetch", "firecrawl_scrape"} and obs.get("verified") is True:
                return "C"
    # No negative catalogue or alternate coverage inferred from HTTP success.
    if row.get("eigen_site") is True:
        return "D"
    if row.get("poging") is True and row.get("eigen_site") is False:
        return "E"
    return "U"

def summarize(rows):
    ids = [r["id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate shop IDs")
    def group(items):
        counts = Counter(classify(r) for r in items)
        n = len(items)
        return {"planned": n, "counts": {k: counts[k] for k in "ABCDEU"},
                "effective_lower_bound": sum(counts[k] for k in "ABC") / n if n else None,
                "complete_measurement": False,
                "catalogue_and_alternative_evidence_supported": True}
    return {"schema_version": 2, "total": group(rows),
            "p0_physical": group([r for r in rows if r.get("fysieke_lgs_status") == "ja"]),
            "by_country": {c: group([r for r in rows if r.get("land") == c]) for c in sorted({r.get("land", "") for r in rows})},
            "detection_latency": None, "autonomous_detection": None}
