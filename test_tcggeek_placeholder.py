from unittest import TestCase
from unittest.mock import patch

import monitor


class TcgGeekPlaceholderTests(TestCase):
    def test_catalog_placeholder_is_upcoming_without_order_evidence(self):
        url = "https://tcggeek.nl/product/disney-lorcana-into-the-inkdark-collector-booster-box/"
        store = dict(id=173, winkel="TCG GEEK", land="NL", domein="tcggeek.nl",
                     url=url, fallback=[], platform_checked=True)
        for packs in (12, 24):
            with self.subTest(packs=packs):
                title = "Disney Lorcana Into the Inkdark Collector Booster Box"
                page = monitor.ShopPage()
                page.feed(f"<h1>{title}</h1>"
                          f"<p>{packs} Collector Boosters. Prijs en voorraad volgen.</p>"
                          "<p>UITVERKOCHT</p><button>Voorraad alert</button>"
                          "<p>Taal: Engels</p>"
                          "<h2>Gerelateerde producten</h2><button>In winkelwagen</button>")
                with patch.object(monitor, "read_page", return_value=(url, page)), patch.object(
                    monitor, "search_fallback", side_effect=lambda _, row: row
                ):
                    direct = monitor.inspect_store(store)
                fallback = monitor.apply_fetch(store, {"status": "onbekend"}, [{
                    "url": url, "title": title, "text": " ".join(page.visible)
                }])
                for result in (direct, fallback):
                    self.assertEqual(result["status"], "binnenkort" if packs == 12 else "onbekend")
                    self.assertFalse(result.get("actieve_bestelknop", False))
                    self.assertEqual(bool(result.get("product_identity_text")), packs == 12)
