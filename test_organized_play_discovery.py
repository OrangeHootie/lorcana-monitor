from datetime import date
import unittest

from monitor import report_event_evidence
from organized_play import championship_score
from organized_play_discovery import INDEX, discover_events


def calendar_row(event_id, title, venue, city, day="05-02-2027", host="tcg.ravensburgerplay.com"):
    return f"""<tr><td data-label="Evenementnaam"><a href="https://{host}/events/{event_id}">{title}</a></td>
    <td data-label="Datum"><span>vr</span>{day} 18:00</td>
    <td data-label="Winkel">{venue}</td><td data-label="Plaats">{city}</td></tr>"""


def detail_page(title, venue, city, country):
    return f"""<h1 data-testid="event-title">{title}</h1><p>Feb 5, 2027</p>
    <a href="/stores/venue" aria-label="View store page for {venue}">{venue}</a>
    <a data-testid="event-address-link"><span>1 Main Street, {city}, {country}</span></a>"""


class PublicEventDiscoveryTests(unittest.TestCase):
    def test_calendar_to_report_with_deduplication_and_country_check(self):
        official = "https://tcg.ravensburgerplay.com/events/"
        championship = "Hyperia City Set Championship"
        prerelease = "Into the Inkdark Prerelease"
        qualifier = calendar_row("101", championship, "Alpha", "Delft")
        records = {
            f"{INDEX}?type=championships": qualifier * 2 + calendar_row(
                "102", championship, "Alpha", "Delft", host="example.org"),
            f"{INDEX}?type=sealed": (
                calendar_row("201", prerelease, "Beta", "Ieper")
                + calendar_row("202", prerelease, "Beta", "Ieper")
                + calendar_row("203", prerelease, "Beta", "Ieper", day="05-02-2025")
            ),
            official + "101": detail_page(championship, "Alpha", "Delft", "NL"),
            official + "201": detail_page(prerelease, "Beta", "Ieper", "BE"),
            official + "202": detail_page(prerelease, "Beta", "Ieper", "DE"),
        }
        stores = [{"winkel": "Alpha", "land": "NL"}, {"winkel": "Beta", "land": "BE"}]
        stats = discover_events(stores, date(2026, 12, 3), records.__getitem__)
        self.assertEqual(stats["championship"]["detail_attempts"], 1)
        self.assertEqual(stats["prerelease"]["detail_attempts"], 2)
        self.assertEqual([report_event_evidence(s)[0]["event_id"] for s in stores], ["101", "201"])
        self.assertEqual([championship_score(s) for s in stores], [5, 0])
        self.assertTrue(all(not report_event_evidence(s)[0]["held_result_verified"] for s in stores))
        self.assertEqual(discover_events(stores, date(2026, 12, 3), records.__getitem__)["championship"]["eligible"], 0)

    def test_unavailable_indexes_leave_existing_stores_intact(self):
        def unavailable(_):
            raise OSError("timeout")

        stores = [{"winkel": "Alpha", "land": "NL"}]
        status = discover_events(stores, date(2026, 12, 3), unavailable)
        self.assertTrue(all(item["index_error"] for item in status.values()))
        self.assertEqual(stores, [{"winkel": "Alpha", "land": "NL"}])
