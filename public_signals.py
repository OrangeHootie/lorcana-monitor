"""Conservative public announcement triage; never confirms checkout."""
import re
import unicodedata

def classify(text):
    t = unicodedata.normalize("NFKC", text).casefold()
    target = re.search(r"into the inkdark|in die dunkeltinte|in de donkere inkt", t)
    collector = re.search(r"collector", t)
    if not (target and collector):
        return "irrelevant"
    if re.search(r"sold out|out of stock|ausverkauft|uitverkocht|épuisé", t):
        return "unavailable_hint"
    if re.search(r"pre.?order|voorbestell|vorbestell|précommande|reserv|allocation|allocatie|zuteilung|restock", t):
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
