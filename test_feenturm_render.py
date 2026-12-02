from unittest import TestCase
from unittest.mock import patch

import combine_report
import fast_monitor
import monitor


class FeenturmRenderTests(TestCase):
    def test_exact_display_sold_out_and_other_pack_size_rejected(self):
        url = monitor.FEENTURM_COLLECTOR_ROUTE
        store = dict(id=55, winkel="Feenturm", land="DE", domein="feenturm.de",
                     url=url, fallback=[], platform_checked=True)
        for packs in (12, 24):
            with self.subTest(packs=packs):
                page = monitor.ShopPage()
                page.feed(f"<h1>Into the Inkdark Collector Booster Display ({packs} Booster) - EN</h1>"
                          f"<p>Enthält {packs} Collector Booster. Englische Ausgabe.</p>"
                          "<button disabled>Ausverkauft</button>")
                with patch.object(monitor, "read_page", return_value=(url, page)), patch.object(
                    monitor, "search_fallback", side_effect=lambda _, row: row
                ):
                    payload = fast_monitor.scan([store])
                self.assertEqual(payload["winkels"][0]["status"], "uitverkocht" if packs == 12 else "onbekend")
                direct = dict(totaal=1, direct_geprobeerd=1, winkels=[
                    dict(id=55, winkel="Feenturm", land="DE", url="https://feenturm.de/",
                         eigen_site=True, status="onbekend")
                ])
                result = combine_report.merge(direct, {}, "fixture", dict(payload, status="ok"))
                self.assertEqual(result["productstatus_bekend"], int(packs == 12))
