"""Conservative, mutually exclusive scan-quality metrics (batch 208)."""
from collections import Counter

KNOWN = {"uitverkocht", "binnenkort", "kans_open"}
IDENTITY = "12 Collector Boosters English"

def classify(row):
    if row.get("product_identity_text") == IDENTITY and row.get("status") in KNOWN and row.get("eigen_site") and not row.get("bewijs_conflict"):
        return "A"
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
                "catalogue_and_alternative_evidence_supported": False}
    return {"schema_version": 1, "total": group(rows),
            "p0_physical": group([r for r in rows if r.get("fysieke_lgs_status") == "ja"]),
            "by_country": {c: group([r for r in rows if r.get("land") == c]) for c in sorted({r.get("land", "") for r in rows})},
            "detection_latency": None, "autonomous_detection": None}
