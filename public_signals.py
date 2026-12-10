"""Conservative public announcement triage; never confirms checkout."""
import re
import unicodedata

WAITLIST = re.compile(
    r"\b(?:wait(?:ing)?[ -]?list|warteliste|wachtlijst|liste\s+d['’]attente|"
    r"notify me|benachrichtige mich|houd mij op de hoogte|m['’](?:avertir|informer|alerter))\b", re.I,
)
PREORDER_BLOCKED = re.compile(
    r"\b(?:pre[- ]?orders?\s+(?:unavailable|not\s+(?:available|open)|niet\s+beschikbaar)|"
    r"(?:not\s+(?:available|open)\s+for|unavailable\s+for)\s+pre[- ]?orders?|"
    r"voorbestell\w*\s+(?:nog\s+)?niet\s+(?:beschikbaar|mogelijk|geopend)|"
    r"nog\s+niet\s+te\s+(?:voor)?bestellen|"
    r"(?:noch\s+)?nicht\s+vorbestellbar|vorbestellungen?\s+(?:noch\s+)?nicht\s+(?:möglich|verfügbar)|"
    r"pr[ée]commandes?\s+(?:indisponibles?|non\s+disponibles?)|pas\s+de\s+pr[ée]commandes?)\b", re.I,
)


def classify(text):
    t = unicodedata.normalize("NFKC", text).casefold()
    target = re.search(r"into the inkdark|(?:in die )?dunkeltinte|(?:in de )?donkere inkt|encre[\s-]*sombre", t)
    collector = re.search(r"collector", t)
    if not (target and collector):
        return "irrelevant"
    if WAITLIST.search(t):
        return "waitlist_hint"
    if PREORDER_BLOCKED.search(t) or re.search(r"sold out|out of stock|ausverkauft|uitverkocht|[ée]puis[ée]", t):
        return "unavailable_hint"
    if re.search(r"pre[- ]?order|voorbestell|vorbestell|pr[ée]command|r[ée]serv|allocation|allocatie|zuteilung|restock", t):
        return "verify_announcement"
    return "product_mention"


def feed_entries(raw):
    """Read bounded RSS and Atom entry text and alternate links."""
    from xml.etree import ElementTree

    if b"<!DOCTYPE" in raw.replace(b"\x00", b"").upper():
        raise ValueError("Feed document types are unsupported")
    root = ElementTree.fromstring(raw)
    tag = lambda node: node.tag.rsplit("}", 1)[-1]
    feed_type = tag(root)
    if feed_type not in {"rss", "feed"}:
        raise ValueError("Unsupported feed")
    entries = []
    for entry in root.iter():
        if tag(entry) != ("item" if feed_type == "rss" else "entry"):
            continue
        fields = {}
        for node in entry:
            name = tag(node)
            if name in {"title", "description", "summary", "content", "encoded"}:
                fields[name] = " ".join(node.itertext())
            elif name == "link" and node.get("rel", "alternate") == "alternate":
                fields.setdefault("link", node.get("href") or node.text or "")
        entries.append(fields)
        if len(entries) == 30:
            break
    return entries


def announced_opening_times(text):
    """Recognize explicitly labelled preorder openings with an unambiguous offset."""
    from datetime import datetime, timezone

    pattern = (
        r"\b(?:pre[- ]?orders?\s+(?:open|start)s?|voorbestellingen\s+(?:openen|starten)"
        r"|vorbestellungen\s+(?:starten|öffnen)|pr[ée]commandes?\s+(?:ouvrent|d[ée]butent)"
        r"|ouverture\s+des\s+pr[ée]commandes?)\s*(?:on\s+|op\s+|am\s+|le\s+|:\s*)?"
        r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}(?::\d{2})?)\s*"
        r"(Z|[+-]\d{2}:\d{2}|UTC|CET|CEST)(?![\w:])"
    )
    offsets = {"Z": "+00:00", "UTC": "+00:00", "CET": "+01:00", "CEST": "+02:00"}
    times = set()
    for date, time, offset in re.findall(pattern, text, flags=re.I):
        try:
            value = datetime.fromisoformat(f"{date}T{time}{offsets.get(offset.upper(), offset)}")
        except ValueError:
            continue
        times.add(value.astimezone(timezone.utc).isoformat())
    return sorted(times)
