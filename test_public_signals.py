import unittest
from public_signals import classify

class PublicSignalsTests(unittest.TestCase):
    def test_announcement(self):
        for text in ("Into the Inkdark Collector Box preorder tomorrow", "In die Dunkeltinte Collector Display Vorbestellung", "In de donkere inkt collector voorbestellen"):
            self.assertEqual(classify(text), "verify_announcement")
    def test_negative(self):
        self.assertEqual(classify("Into the Inkdark Collector preorder sold out"), "unavailable_hint")
    def test_wrong_set(self):
        self.assertEqual(classify("Into the Inklands Collector preorder"), "irrelevant")
    def test_standard_booster(self):
        self.assertEqual(classify("Into the Inkdark booster preorder"), "irrelevant")
    def test_mention(self):
        self.assertEqual(classify("Into the Inkdark Collector"), "product_mention")

    def test_feed_and_news_discovery_keep_announcements_out_of_stock_evidence(self):
        import json
        from unittest.mock import MagicMock, patch

        import monitor

        base = "https://example.org"
        product = base + "/products/into-the-inkdark-collector-booster-box"
        article = base + "/blogs/news/into-the-inkdark-collector-booster-box"
        title = "Into the Inkdark Collector Booster Box - English"
        details = "12 Collector Boosters English. Preorder tomorrow."
        rss = f"<rss><channel><item><title>{title}</title><description>{details}</description><link>{product}</link></item><item><title>{title} (24 packs)</title><description>{details}</description><link>{product}</link></item></channel></rss>"
        atom = f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>{title}</title><summary>{details}</summary><link href="{product}"/></entry><entry><title>{title}</title><summary>{details}</summary><link href="https://elsewhere.org/product"/></entry></feed>'
        documents = {base + "/feed.xml": rss, base + "/news.atom": atom}
        config = {"sources": [
            *({"url": url, "type": "announcement_feed"} for url in documents),
            {"url": article, "type": "shop_news"},
        ]}
        page = monitor.ShopPage()
        page.feed(f'<h1>{title}</h1><p>{details}</p><a href="{product}">Product</a>')
        page.structured = [{"@type": "Product", "name": title, "offers": {"availability": "InStock"}}]

        def open_feed(request, timeout):
            response = MagicMock()
            response.__enter__.return_value = response
            response.geturl.return_value = request.full_url
            response.read.return_value = documents[request.full_url].encode()
            return response

        with (
            patch.object(monitor.Path, "read_text", return_value=json.dumps(config)),
            patch.object(monitor, "build_opener", return_value=MagicMock(open=open_feed)),
            patch.object(monitor, "read_page", return_value=(article, page)),
        ):
            reports = monitor.scan_discovery_sources()
        self.assertEqual(len(reports), 3)
        for report in reports:
            with self.subTest(source=report["source_url"]):
                self.assertEqual(report["kandidaat_urls"], [product])
                self.assertEqual(len(report["aankondigingen"]), 1)
                self.assertEqual(report["aankondigingen"][0]["signal"], "verify_announcement")
                self.assertFalse(report.get("nader_verifieren"))
                self.assertNotIn("voorraadsignalen", report)
                self.assertFalse(report["onafhankelijk_bevestigd"])

    def test_rejects_feeds_with_document_types(self):
        from public_signals import feed_entries

        with self.assertRaises(ValueError):
            feed_entries('<!DOCTYPE rss><rss/>'.encode("utf-16"))

    def test_news_product_link_is_checked_before_stock_is_reported(self):
        import json
        from unittest.mock import patch

        import monitor
        from combine_report import merge

        base = "https://example.org"
        news = base + "/blogs/news/into-the-inkdark-collector-booster-box"
        product = base + "/products/into-the-inkdark-collector-booster-box"
        external = "https://elsewhere.org/products/into-the-inkdark-collector-booster-box"
        title = "Into the Inkdark Collector Booster Box - English"
        article = monitor.ShopPage()
        article.feed(f'<h1>{title}</h1><p>12 Collector Boosters English. Preorder tomorrow.</p>'
                     f'<a href="{external}">External</a><a href="{product}">Product</a>')
        config = {"sources": [{"url": news, "type": "shop_news"}]}
        with (
            patch.object(monitor.Path, "read_text", return_value=json.dumps(config)),
            patch.object(monitor, "read_page", return_value=(news, article)),
        ):
            discovery = monitor.scan_discovery_sources()
        self.assertEqual(discovery[0]["kandidaat_urls"], [product])
        store = dict(id=1, winkel="Fixture", land="NL", domein="example.org", url=base + "/", fallback=[])
        self.assertEqual(monitor.attach_discovered_routes([store], discovery), 1)
        self.assertEqual((store["url"], store["fallback"]), (product, [base + "/"]))
        self.assertEqual(monitor.attach_discovered_routes([store], discovery), 0)

        for availability, status in (("OutOfStock", "uitverkocht"), ("InStock", "kans_onvolledig")):
            with self.subTest(availability=availability):
                page = monitor.ShopPage()
                page.feed(f"<title>{title}</title><p>12 Collector Boosters English</p>")
                page.structured = [{"@type": "Product", "name": title, "offers": {"availability": availability}}]
                with patch.object(monitor, "read_page", return_value=(product, page)) as read:
                    row = monitor.finalize_scan_evidence(monitor.inspect_store(store), store)
                read.assert_called_once_with(product)
                candidates = [row.copy()] if row["status"].startswith("kans_") else []
                report = merge(dict(winkels=[row], totaal=1, direct_geprobeerd=1,
                                    kansen_nader_verifieren=candidates), {}, "offline")
                self.assertEqual(report["winkels"][0]["status"], status)
                self.assertEqual(len(report["kansen_nader_verifieren"]), int(availability == "InStock"))
                self.assertFalse(row.get("verzending_nederland_bevestigd"))

    def test_early_warnings_are_deduplicated_and_never_become_notification_candidates(self):
        from combine_report import merge

        url = "https://example.org/blogs/news/preorder"
        title = "Into the Inkdark Collector Booster Box - English"
        sources = ["https://example.org/blogs/news.atom", "https://example.org/blogs/news"]
        entry = {"url": url, "title": title, "signal": "verify_announcement"}
        sources_data = [{"source_url": source, "aankondigingen": [entry, entry]} for source in sources]
        sources_data[1]["aankondigingen"].append(entry | {
            "url": "https://example.org/blogs/news/sold-out", "signal": "unavailable_hint",
        })
        report = merge(dict(winkels=[], totaal=0, direct_geprobeerd=0,
                            onafhankelijke_productbronnen=sources_data), {}, "offline")
        self.assertEqual(report["vroege_signalen"], [{
            "url": url, "title": title, "evidence_class": "announcement_only", "sources": sources,
        }])
        self.assertEqual(report["kansen_nader_verifieren"], [])
        self.assertEqual(report["notification_candidates"], [])

    def test_opening_requires_explicit_time_zone_and_preorder_context(self):
        from public_signals import announced_opening_times

        for phrase in ("Pre-orders open on 2027-01-08 19:00 CET",
                       "Voorbestellingen starten op 2027-01-08T19:00+01:00",
                       "Vorbestellungen starten am 2027-01-08 18:00 UTC"):
            self.assertEqual(announced_opening_times(phrase), ["2027-01-08T18:00:00+00:00"])
        for phrase in ("Preorders open tomorrow evening", "Preorders open 2027-01-08 19:00",
                       "Preorders open 2027-02-31 19:00 CET", "Release 2027-01-08 19:00 CET"):
            self.assertEqual(announced_opening_times(phrase), [])

    def test_opening_is_available_to_report_consumer_without_stock_notification(self):
        import json
        from combine_report import merge
        from monitor import announcement_signals

        url = "https://example.org/blogs/news/preorder"
        title = "Into the Inkdark Collector Booster Box - English"

        def source(opening, channel):
            return announcement_signals(url, [{
                "title": title,
                "description": "12 Collector Boosters English. " + opening,
            }], {"source_url": url + channel})

        first = source("Preorders open 2027-01-08 19:00 CET.", "/first")
        equivalent = source("Preorders open 2027-01-08T18:00Z.", "/equivalent")
        conflicting = source("Preorders open 2027-01-08 20:00 CET.", "/other")
        vague = source("Preorders open tomorrow evening.", "/vague")

        def consume(*sources):
            report = merge(dict(winkels=[], totaal=0, direct_geprobeerd=0,
                                onafhankelijke_productbronnen=sources), {}, "offline")
            snapshot = json.loads(json.dumps(report))
            self.assertEqual(snapshot["kansen_nader_verifieren"], [])
            self.assertEqual(snapshot["notification_candidates"], [])
            warning, = snapshot["vroege_signalen"]
            return warning

        self.assertEqual(consume(first, equivalent)["opening_at_utc"], "2027-01-08T18:00:00+00:00")
        conflict = consume(first, conflicting)
        self.assertTrue(conflict["opening_time_conflict"])
        self.assertNotIn("opening_at_utc", conflict)
        self.assertNotIn("opening_at_utc", consume(vague))

    def test_localized_announcements_keep_openings_separate_from_waitlists(self):
        from combine_report import merge
        from monitor import announcement_signals

        url = "https://example.org/blogs/news/preorder"
        for title, opening, waitlist, blocked in (
            ("In de donkere inkt Collector Booster Box - Engels", "Voorbestellingen starten op", "Schrijf je in op de wachtlijst", "Pre-order niet beschikbaar"),
            ("Into the Inkdark Collector Booster Box - English", "Preorders open on", "Join the waiting list", "Preorder not available"),
            ("In die Dunkeltinte Collector Booster Display - Englisch", "Vorbestellungen starten am", "Auf die Warteliste setzen", "Nicht vorbestellbar"),
            ("Entrez en Encresombre Collector Booster Display - anglais", "Ouverture des précommandes le", "Inscrivez-vous sur la liste d’attente", "Précommande indisponible"),
        ):
            for label, signal in ((opening, "verify_announcement"), (waitlist, "waitlist_hint"), (blocked, "unavailable_hint")):
                with self.subTest(title=title, label=label):
                    source = announcement_signals(url, [{"title": title, "description": f"12 Collector Boosters. {label} 2027-01-08 19:00 CET"}], {"source_url": url})
                    self.assertEqual(source["aankondigingen"][0]["signal"], signal)
                    report = merge(dict(winkels=[], totaal=0, direct_geprobeerd=0, onafhankelijke_productbronnen=[source]), {}, "offline")
                    self.assertEqual(report["notification_candidates"], [])
                    if signal == "verify_announcement":
                        self.assertEqual(report["vroege_signalen"][0]["opening_at_utc"], "2027-01-08T18:00:00+00:00")
                    else:
                        self.assertEqual(report["vroege_signalen"], [])

            for wrong_title, wrong_packs in ((title.replace("Collector ", ""), 12), (title, 24)):
                source = announcement_signals(url, [{"title": wrong_title, "description": f"{wrong_packs} Collector Boosters. {opening} 2027-01-08 19:00 CET"}], {"source_url": url})
                self.assertEqual(source["aankondigingen"], [])

    def test_sale_time_prioritizes_only_matching_routes_within_existing_tiers(self):
        from datetime import datetime, timezone
        from unittest.mock import patch
        from monitor import sale_time_routes, store_priority

        due = "https://example.org/products/into-the-inkdark-collector-booster-box"
        ordinary = "https://elsewhere.org/products/into-the-inkdark-collector-booster-box"
        article = "https://example.org/blogs/news/preorder"
        start = datetime(2027, 1, 8, 18, 0, tzinfo=timezone.utc)

        def source(*times, candidates=(due,)):
            return {"kandidaat_urls": list(candidates), "aankondigingen": [{
                "url": article, "signal": "verify_announcement", "opening_times_utc": list(times),
            }]}

        imminent = source("2027-01-08T18:15:00+00:00")
        self.assertEqual(sale_time_routes([imminent], start), {due})
        self.assertEqual(sale_time_routes([source("2027-01-08T17:00:00+00:00")], start), {due})
        self.assertEqual(sale_time_routes([source()], start), set())
        self.assertEqual(sale_time_routes([source("2027-01-08T18:16:00+00:00")], start), set())
        self.assertEqual(sale_time_routes([imminent, source("2027-01-08T18:10:00+00:00")], start), set())
        self.assertEqual(sale_time_routes([source("2027-01-08T18:15:00+00:00", candidates=(ordinary,))], start), set())
        self.assertEqual(sale_time_routes([source("2027-01-08T18:15:00+00:00", candidates=(due, due + "-alt"))], start), set())

        stores = [
            {"id": 1, "url": ordinary, "prioriteit": "P0"},
            {"id": 2, "url": due, "prioriteit": "verificatie"},
            {"id": 3, "url": due, "prioriteit": "P0"},
        ]
        with patch("monitor.allocation_score", return_value=0):
            ordered = sorted(stores, key=lambda shop: store_priority(shop, {due}))
        self.assertEqual([store["id"] for store in ordered], [3, 1, 2])

    def test_reference_markup_is_not_used_as_retail_stock(self):
        import json
        from unittest.mock import patch

        import monitor

        source = "https://reference.example.org/into-the-inkdark-collector-booster-box"
        product = "https://merchant.example.net/products/into-the-inkdark-collector-booster-box"
        config = {"sources": [{"url": source, "type": "reference_only"}]}
        page = monitor.ShopPage()
        title = "Into the Inkdark Collector Booster Box - English"
        page.feed(f'<title>{title}</title><a href="{product}">Check seller</a>')
        page.structured = [{"@type": "Product", "name": title, "offers": {"availability": "InStock"}}]
        with (
            patch.object(monitor.Path, "read_text", return_value=json.dumps(config)),
            patch.object(monitor, "read_page", return_value=(source, page)),
        ):
            result, = monitor.scan_discovery_sources()
        self.assertTrue(result["reference_only"])
        self.assertFalse(result.get("nader_verifieren"))
        self.assertNotIn("voorraadsignalen", result)
        self.assertEqual(result["kandidaat_urls"], [product])
        stores = [{"domein": "reference.example.org", "url": "", "fallback": []},
                  {"domein": "merchant.example.net", "url": "", "fallback": []}]
        self.assertEqual(monitor.attach_discovered_routes(stores, [result]), 1)
        self.assertEqual(stores[0]["url"], "")
        self.assertEqual(stores[1]["url"], product)
