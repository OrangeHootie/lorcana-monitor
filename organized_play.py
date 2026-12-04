"""Non-destructive matching of unverified Organized Play evidence."""
import unicodedata
import re
from urllib.parse import urlsplit
from collections import Counter, defaultdict

def normalize_name(value):
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = text.replace("&", "and")
    return "".join(c for c in text if c.isalnum())

def key(name, country):
    return (normalize_name(name), str(country or "").strip().upper())

def official_id(item):
    raw = item.get("evidence_url")
    if not isinstance(raw, str) or re.search(r"[\s\\\\]", raw):
        return None
    try:
        url = urlsplit(raw)
    except ValueError:
        return None
    match = re.fullmatch(r"/events/([1-9][0-9]*)/?", url.path)
    if url.scheme != "https" or url.netloc != "tcg.ravensburgerplay.com" or not match:
        return None
    ident = match.group(1)
    if "event_id" in item and str(item["event_id"]) != ident:
        return None
    return ident

def event_identity(item):
    ident = official_id(item)
    if ident:
        return ("official", ident)
    return ("legacy", key(item.get("name"), item.get("country")), item.get("event_date"), str(item.get("evidence_url")))

def invalid_claim(item):
    return not official_id(item) and ("event_id" in item or item.get("official_event_verified") is True)

def championship_score(store):
    events = [
        e for e in store.get("organized_play_evidence", [])
        if e.get("event_type", "championship") == "championship"
        and official_id(e) and e.get("official_event_verified") is True
    ]
    if any(e.get("event_held_status") == "confirmed" and official_id({"evidence_url": e.get("held_evidence_url"), "event_id": official_id(e)}) and e.get("held_result_verified") is True for e in events):
        return 15
    return 5 if events else 0

def link_evidence(rows, evidence):
    """Return copied rows and unresolved evidence; never infer stock or allocation."""
    rows = [dict(row) for row in rows]
    counts = Counter(key(r.get("winkel"), r.get("land")) for r in rows)
    row_ids = {key(row.get("winkel"), row.get("land")): row.get("winkel_id") for row in rows}
    grouped = defaultdict(list)
    unresolved = []
    seen = set()
    owners = defaultdict(set)
    claimed_store_ids = defaultdict(set)
    for item in evidence:
        identity = event_identity(item)
        held_id = None
        if item.get("held_result_verified") is True:
            held_id = official_id({"evidence_url": item.get("held_evidence_url")})
        owners[identity].add((
            key(item.get("name"), item.get("country")),
            item.get("event_date"),
            repr(item.get("event_type", "championship")),
            repr(item.get("official_event_verified")),
            repr(item.get("event_held_status")),
            repr(item.get("held_result_verified")),
            held_id,
            repr(item.get("shipping_nl")),
            repr(item.get("allocation")),
        ))
        if item.get("database_id") is not None:
            claimed_store_ids[identity].add(str(item["database_id"]))
    for item in evidence:
        k = key(item.get("name"), item.get("country"))
        identity = event_identity(item)
        claimed_ids = claimed_store_ids[identity]
        matched_id = row_ids.get(k)
        wrong_owner = matched_id is not None and bool(claimed_ids - {str(matched_id)})
        if invalid_claim(item) or len(owners[identity]) != 1 or len(claimed_ids) > 1 or wrong_owner:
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


def write_unresolved(path, records):
    """Atomic local snapshot, without modifying candidate source files."""
    import json
    import os
    import tempfile
    from pathlib import Path
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            name = handle.name
            json.dump({"records": records}, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)
