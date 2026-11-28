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
