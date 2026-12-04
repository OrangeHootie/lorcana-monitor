"""Read-only discovery of upcoming Organized Play events."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html.parser import HTMLParser
import re
from urllib.request import HTTPRedirectHandler, build_opener

from organized_play import key, official_id


INDEX = "https://lorcanaspelen.nl/rph-events"
EVENT_TYPES = {
    "championship": ("championships", re.compile(r"championship|meisterschaft|kampioenschap|championnat", re.I)),
    "prerelease": ("sealed", re.compile(r"pre[- ]?release|avant[- ]premi[eè]re", re.I)),
}
COUNTRIES = {"NL": "NL", "BE": "BE", "DE": "DE", "GERMANY": "DE",
             "DEUTSCHLAND": "DE", "NETHERLANDS": "NL", "BELGIUM": "BE"}
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch_document(url):
    with build_opener(NoRedirect()).open(url, timeout=7) as response:
        return response.read(2_000_000).decode("utf-8")


class Calendar(HTMLParser):
    def __init__(self):
        super().__init__()
        self.row = None
        self.cell = None
        self.rows = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "tr":
            self.row = {}
        elif tag == "td" and self.row is not None:
            self.cell = attrs.get("data-label")
        elif tag == "a" and self.cell == "Evenementnaam":
            self.row["url"] = attrs.get("href", "")

    def handle_data(self, data):
        if self.cell and self.row is not None:
            self.row[self.cell] = self.row.get(self.cell, "") + " " + data.strip()

    def handle_endtag(self, tag):
        if tag == "td":
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append({k: " ".join(v.split()) for k, v in self.row.items()})
            self.row = self.cell = None


class EventPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.venue = ""
        self.title = self.address = ""
        self.field = None
        self.hidden = False
        self.visible = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in {"script", "style"}:
            self.hidden = True
        if tag == "h1" and attrs.get("data-testid") == "event-title":
            self.field = "title"
        if tag == "a":
            if attrs.get("data-testid") == "event-address-link":
                self.field = "address"
            label = attrs.get("aria-label", "")
            if attrs.get("href", "").startswith("/stores/") and label.startswith("View store page for "):
                self.venue = label.removeprefix("View store page for ")

    def handle_data(self, data):
        if not self.hidden:
            self.visible.append(data.strip())
            if self.field:
                setattr(self, self.field, getattr(self, self.field) + data)

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = False
        if (tag, self.field) in {("a", "address"), ("h1", "title")}:
            self.field = None


def discover_events(stores, today, fetch=fetch_document, limit_per_type=4):
    """Attach verified events to uniquely matched stores and return audit counts."""
    by_name = {}
    for store in stores:
        by_name.setdefault(key(store["winkel"], "")[0], []).append(store)
    existing = {official_id(event) for store in stores for event in store.get("organized_play_evidence", [])}

    def discover_type(item):
        event_type, (category, pattern) = item
        calendar = Calendar()
        stats = {"eligible": 0, "detail_attempts": 0, "verified": 0, "detail_errors": 0}
        try:
            calendar.feed(fetch(f"{INDEX}?type={category}"))
        except (OSError, UnicodeError):
            return [], stats | {"index_error": True}
        found = []
        seen = set()
        for row in calendar.rows:
            url = row.get("url", "")
            event_id = official_id({"evidence_url": url})
            name = row.get("Winkel", "")
            if not event_id or event_id in existing or event_id in seen or not by_name.get(key(name, "")[0]):
                continue
            if not pattern.search(row.get("Evenementnaam", "")):
                continue
            date_text = re.search(r"\b\d{2}-\d{2}-\d{4}\b", row.get("Datum", ""))
            try:
                date = datetime.strptime(date_text[0], "%d-%m-%Y").date() if date_text else None
            except ValueError:
                continue
            if date is None or date < today:
                continue
            seen.add(event_id)
            stats["eligible"] += 1
            if stats["detail_attempts"] >= limit_per_type:
                continue
            stats["detail_attempts"] += 1
            event = EventPage()
            try:
                event.feed(fetch(f"https://tcg.ravensburgerplay.com/events/{event_id}"))
            except (OSError, UnicodeError):
                stats["detail_errors"] += 1
                continue
            country = COUNTRIES.get(event.address.rsplit(",", 1)[-1].strip().upper())
            matches = [s for s in by_name[key(name, "")[0]] if s["land"] == country]
            date_label = f"{MONTHS[date.month - 1]} {date.day}, {date.year}"
            city = key(row.get("Plaats", ""), "")[0]
            if (len(matches) != 1 or key(event.venue, "") != key(name, "")
                    or not pattern.search(event.title) or not city or city not in key(event.address, "")[0]
                    or date_label not in " ".join(event.visible)):
                continue
            found.append((matches[0], {
                "event_id": event_id, "event_type": event_type,
                "evidence_url": f"https://tcg.ravensburgerplay.com/events/{event_id}",
                "event_date": date.isoformat(), "official_event_title": event.title.strip(),
                "official_event_verified": True, "held_result_verified": False,
            }))
            stats["verified"] += 1
        return found, stats

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(discover_type, EVENT_TYPES.items()))
    for found, _ in results:
        for store, event in found:
            if event["event_id"] not in existing:
                store.setdefault("organized_play_evidence", []).append(event)
                existing.add(event["event_id"])
    return {event_type: stats for event_type, (_, stats) in zip(EVENT_TYPES, results)}
