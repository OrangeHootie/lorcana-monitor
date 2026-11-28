"""Non-destructive matching of unverified Organized Play evidence."""
import unicodedata
from urllib.parse import urlsplit
from collections import Counter, defaultdict

def normalize_name(value):
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = text.replace("&", "and")
    return "".join(c for c in text if c.isalnum())

def key(name, country):
    return (normalize_name(name), str(country or "").strip().upper())

def event_identity(item):
    url = urlsplit(str(item.get("evidence_url") or ""))
    parts = url.path.strip("/").split("/")
    if url.scheme == "https" and url.netloc == "tcg.ravensburgerplay.com" and len(parts) == 2 and parts[0] == "events" and parts[1].isdigit():
        if str(item.get("event_id") or parts[1]) == parts[1]:
            return ("official", parts[1])
    return ("legacy", key(item.get("name"), item.get("country")), item.get("event_date"), item.get("evidence_url"))

def championship_score(store):
    events = [e for e in store.get("organized_play_evidence", []) if e.get("official_event_verified") is True]
    if any(e.get("event_held_status") == "confirmed" and e.get("held_evidence_url") for e in events):
        return 15
    if store.get("championship_gehouden_datum"):
        return 15
    return 5 if events else 0

def link_evidence(rows, evidence):
    """Return copied rows and unresolved evidence; never infer stock or allocation."""
    rows = [dict(row) for row in rows]
    counts = Counter(key(r.get("winkel"), r.get("land")) for r in rows)
    grouped = defaultdict(list)
    unresolved = []
    seen = set()
    owners = defaultdict(set)
    for item in evidence:
        owners[event_identity(item)].add((key(item.get('name'), item.get('country')), item.get('event_date')))
    for item in evidence:
        k = key(item.get("name"), item.get("country"))
        identity = event_identity(item)
        if len(owners[identity]) != 1:
            unresolved.append(dict(item))
            continue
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
