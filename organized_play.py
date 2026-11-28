"""Non-destructive matching of unverified Organized Play evidence."""
import unicodedata
from collections import Counter, defaultdict

def normalize_name(value):
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = text.replace("&", "and")
    return "".join(c for c in text if c.isalnum())

def key(name, country):
    return (normalize_name(name), str(country or "").strip().upper())

def link_evidence(rows, evidence):
    """Return copied rows and unresolved evidence; never infer stock or allocation."""
    rows = [dict(row) for row in rows]
    counts = Counter(key(r.get("winkel"), r.get("land")) for r in rows)
    grouped = defaultdict(list)
    unresolved = []
    seen = set()
    for item in evidence:
        k = key(item.get("name"), item.get("country"))
        identity = (k, item.get("event_date"), item.get("evidence_url"))
        if identity in seen:
            continue
        seen.add(identity)
        if not k[0] or k[1] not in {"NL", "BE", "DE"} or counts[k] != 1:
            unresolved.append(dict(item))
            continue
        grouped[k].append(dict(item))
    for row in rows:
        k = key(row.get("winkel"), row.get("land"))
        if k in grouped:
            row["organized_play_evidence"] = grouped[k]
    return rows, unresolved
