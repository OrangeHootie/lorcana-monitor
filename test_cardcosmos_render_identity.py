from unittest import TestCase
from unittest.mock import patch

import combine_report
import fast_monitor
import monitor


class CardCosmosRenderIdentityTests(TestCase):
    def test_backup_carries_only_verified_identity_into_merge(self):
        for url in monitor.CARDCOSMOS_COLLECTOR_ROUTES:
            for packs in (12, 24):
                with self.subTest(url=url, packs=packs):
                    store = dict(id=9, winkel="CardCosmos", land="DE",
                                 domein="cardcosmos.de", url=url, fallback=[],
                                 platform_checked=True)
                    page = monitor.ShopPage()
                    page.feed(f"<h1>Into the Inkdark Collector Booster Box - English</h1>"
                              f"<p>{packs} Collector Booster packs</p>"
                              "<button disabled>Sold Out</button>")
                    with patch.object(monitor, "read_page", return_value=(url, page)), patch.object(
                        monitor, "search_fallback", side_effect=lambda _, row: row
                    ):
                        payload = fast_monitor.scan([store])
                    direct = dict(totaal=1, direct_geprobeerd=1, winkels=[
                        dict(id=9, winkel="CardCosmos", land="DE", url=url,
                             eigen_site=False, status="onbekend")
                    ])
                    result = combine_report.merge(direct, {}, "fixture", dict(payload, status="ok"))
                    self.assertEqual(result["render_bewijzen"], int(packs == 12))
                    self.assertEqual(result["productstatus_bekend"], int(packs == 12))
