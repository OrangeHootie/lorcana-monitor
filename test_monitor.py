from unittest.mock import Mock, patch
from urllib.parse import parse_qs
import json
import unittest
import monitor as m

class MonitorTests(unittest.TestCase):
    def test_comicasa_catalog_discovers_only_safe_matching_product_routes(self):
        matching = {"id": 123, "code": "lorcana-collector-display", "product":
                    "Into the Inkdark Collector Booster Box Engels", "availability": 1}
        items = [matching, matching | {"id": 456, "product": "Into the Inkdark Collector Booster Pack"},
                 matching | {"id": True}, matching | {"code": "../cart"}, matching]

        def catalog_response(request, timeout):
            self.assertEqual(request.full_url, m.COMICASA_CATALOG)
            self.assertEqual(request.get_method(), "POST")
            query = parse_qs(request.data.decode())["pageContext[filter][searchText]"][0]
            response = Mock()
            response.geturl.return_value = m.COMICASA_CATALOG
            response.read.return_value = json.dumps({
                "page": {"items": [] if query == "donkere inkt" else items}
            }).encode()
            context = Mock()
            context.__enter__ = Mock(return_value=response)
            context.__exit__ = Mock(return_value=False)
            return context

        with patch.object(m, "build_opener") as opener:
            opener.return_value.open.side_effect = catalog_response
            routes, signals = m.platform_routes({"domein": "comicasa.nl"})
            self.assertEqual(opener.return_value.open.call_count, 3)
        self.assertEqual(routes, ["https://www.comicasa.nl/lorcana-collector-display/p/123"])
        self.assertEqual(signals, [])

    def test_comicasa_catalog_failure_preserves_fallback(self):
        with patch.object(m, "build_opener") as opener:
            opener.return_value.open.side_effect = OSError
            self.assertEqual(m.platform_routes({"domein": "comicasa.nl"}), ([], []))

    def test_names(self):
        for name in ["Into the Inkdark Collector Booster Box","In die Dunkeltinte Collector Display","Encre sombre présentoir de boosters collector"]:
            self.assertTrue(m.EXACT.search(name),name)
            self.assertTrue(m.COLLECTOR.search(name),name)
    def test_packs_language(self):
        for text in ["12 Collector Boosters Engels","12x Collector Boosters Englisch","12 boosters collector anglais"]:
            self.assertTrue(m.PACKS.search(text),text)
            self.assertTrue(m.ENGLISH.search(text),text)
    def test_fetch(self):
        store={"domein":"example.com"}
        result={"status":"onbekend"}
        hit={"url":"https://example.com/product","title":"Into the Inkdark Collector Booster Box","text":"12 Collector Boosters Engels. In winkelwagen."}
        self.assertEqual(m.apply_fetch(store,result.copy(),[hit])["status"],"kans_onvolledig")
        hit["text"]="12 Collector Boosters Engels. UITVERKOCHT"
        self.assertEqual(m.apply_fetch(store,result.copy(),[hit])["status"],"uitverkocht")
        hit["text"]="12 Collector Boosters Engels. Prijs en voorraad volgen."
        self.assertEqual(m.apply_fetch(store,result.copy(),[hit])["status"],"binnenkort")
        hit["text"]="12 cards English"
        self.assertEqual(m.apply_fetch(store,result.copy(),[hit])["status"],"onbekend")
    def test_direct_and_rendered_identity_reject_ambiguous_offers(self):
        url = "https://example.com/products/into-the-inkdark-collector-booster-box"
        store = dict(id=1, winkel="Fixture", land="NL", domein="example.com",
                     url=url, fallback=[], platform_checked=True)
        name = "Into the Inkdark Collector Booster Box"
        samples = [
            (name, "12 Collector Boosters. Taal: Engels.", True),
            (name, "12 Collector Boosters. " + "Product release and shipping details. " * 5 + "Taal: Engels.", True),
            (name, "Current product. Related products: 12 Collector Boosters. Taal: Engels.", False),
            (name + " - ENG", "12 Collector Boosters.", True),
            (name + " - DE", "Menu: English. 12 Collector Boosters.", False),
            (name, "English menu. " + "Shop category navigation. " * 3 + "12 Collector Boosters.", False),
            (name, "12 Collector Boosters en 12 kaarten per booster.", False),
            (name, "12 Collector Boosters English. Taal: Duits.", False),
            (name, "12 kaarten per booster. Related products: 12 Collector Boosters English.", False),
            (name, "24 Collector Boosters English.", False),
            (name, "Sealed case of 4 collector booster boxes, each with 12 Collector Boosters English.", False),
            ("Into the Inkdark Single Collector Booster", "12 cards English.", False),
            ("Into the Inkdark Booster Display - EN", "24 boosters. Related products: 12 Collector Boosters English.", False),
        ]
        for title, body, expected in samples:
            with self.subTest(title=title, body=body):
                page = m.ShopPage()
                page.feed(f"<title>{title}</title><p>{body}</p>")
                page.structured.append({"@type": "Product", "name": title,
                                        "offers": {"availability": "https://schema.org/InStock"}})
                with patch.object(m, "read_page", return_value=(url, page)), patch.object(
                    m, "search_fallback", side_effect=lambda _store, result: result,
                ):
                    direct = m.inspect_store(store)
                rendered = m.apply_fetch(store, {"status": "onbekend"}, [
                    {"url": url, "title": title, "text": body + " Pre-order now."},
                ])
                for observed in (direct, rendered):
                    self.assertEqual(observed["status"], "kans_onvolledig" if expected else "onbekend")
                    self.assertEqual("product_identity_text" in observed, expected)

    def test_heading_is_authoritative_for_known_misleading_slug(self):
        url = m.FEENTURM_COLLECTOR_ROUTE
        store = dict(id=55, winkel="Fixture", land="DE", domein="feenturm.de",
                     url=url, fallback=[], platform_checked=True)
        document_title = "Into the Inkdark Collector Booster Box - EN"
        for heading, expected in [
            ("Into the Inkdark Collector Booster Display (12 Booster) - EN", True),
            ("Into the Inkdark Booster Display (24 Booster) - EN", False),
        ]:
            with self.subTest(heading=heading):
                page = m.ShopPage()
                page.feed(f"<title>{document_title}</title><h1>{heading}</h1>")
                page.structured.append({"@type": "Product", "name": document_title,
                                        "offers": {"availability": "OutOfStock"}})
                with patch.object(m, "read_page", return_value=(url, page)), patch.object(
                    m, "search_fallback", side_effect=lambda _store, result: result,
                ):
                    result = m.inspect_store(store)
                self.assertEqual(result["status"], "uitverkocht" if expected else "onbekend")
                self.assertEqual("product_identity_text" in result, expected)

    def test_in_stock_german_structured_product_does_not_upgrade_english_page(self):
        name = "Into the Inkdark Collector Booster Box"
        page = m.ShopPage()
        page.structured = [
            {"@type": "Product", "name": name + " Deutsch", "offers": {"availability": "InStock"}},
            {"@type": "Product", "name": name + " English", "offers": {"availability": "OutOfStock"}},
        ]
        self.assertEqual(list(m.offers_for(page)), [{"availability": "OutOfStock"}])

    def test_pickup_stock_is_separate_from_online_offers(self):
        url = "https://example.com/products/into-the-inkdark-collector-booster-box"
        store = dict(id=1, winkel="Fixture", land="NL", domein="example.com",
                     url=url, fallback=[], platform_checked=True)
        name = "Into the Inkdark Collector Booster Box - EN"
        delivery = {"shippingDestination": {"addressCountry": "NL"},
                    "shippingRate": {"currency": "EUR", "value": "5.95"}}
        base = {"availability": "https://schema.org/InStock", "shippingDetails": delivery}
        pickup = "https://schema.org/OnSitePickup"
        for offers, expected in [
            ([base | {"availability": "https://schema.org/InStoreOnly"}], "onbekend"),
            ([base | {"availableDeliveryMethod": {"@id": pickup}}], "onbekend"),
            ([base | {"availableDeliveryMethod": [pickup, "https://schema.org/ParcelService"]}], "kans_onvolledig"),
            ([base | {"availableDeliveryMethod": pickup}, {"availability": "OutOfStock"}], "uitverkocht"),
        ]:
            with self.subTest(offers=offers):
                page = m.ShopPage()
                page.feed(f"<title>{name}</title><p>12 Collector Boosters</p>")
                page.structured.append({"@type": "Product", "name": name, "offers": offers})
                with patch.object(m, "read_page", return_value=(url, page)):
                    row = m.inspect_store(store)
                self.assertEqual(row["status"], expected)
                if expected == "onbekend":
                    self.assertTrue(row["afhaalvoorraad_only"])
                    self.assertFalse(m.offer_shipping_evidence(offers[0], url)["verzending_nederland_bevestigd"])
                    self.assertEqual(m.apply_fetch(store, row, [
                        {"url": url, "title": name, "text": "12 Collector Boosters. Pre-order now."},
                    ])["status"], "onbekend")

    def test_french_collector_display_requires_twelve_and_english_evidence(self):
        title = "Disney Lorcana TCG Chapitre 15 Entrez en Encresombre Collector Booster Display (12)"
        body = "Le display de boosters en version anglaise contient 12 Boosters. Ce produit n'est pas encore en stock."
        url = m.TOYSPLANETS_COLLECTOR_ROUTE
        self.assertTrue(m.candidate_route(url))
        store = dict(id=243, winkel="Dragon Comics", land="BE", domein="toysplanets.be",
                     url=url, fallback=[], platform_checked=True)
        for heading, description, expected in [
            (title, body, "binnenkort"),
            (title, "Épuisé. " + body, "uitverkocht"),
            (title.replace("(12)", "(24)"), body, "onbekend"),
            (title, body.replace("anglaise", "française"), "onbekend"),
            (title.replace("Collector Booster", "Booster"), body, "onbekend"),
        ]:
            with self.subTest(heading=heading, description=description):
                page = m.ShopPage()
                page.feed(f"<title>{heading}</title><p>{description}</p>")
                with patch.object(m, "read_page", return_value=(url, page)), patch.object(
                    m, "search_fallback", side_effect=lambda _store, row: row,
                ):
                    self.assertEqual(m.inspect_store(store)["status"], expected)

        hit = {"url": url, "title": title, "text": "Version anglaise, contient 12 Boosters. Précommander"}
        self.assertEqual(m.apply_fetch(store, {}, [hit])["status"], "kans_onvolledig")

    def test_purchase_evidence(self):
        store={"domein":"example.com"}
        hit={"url":"https://example.com/product","title":"Into the Inkdark Collector Booster Box","text":"12 Collector Boosters English. Product information."}
        self.assertEqual(m.apply_fetch(store,{"status":"onbekend"},[hit])["status"],"onbekend")
        hit["text"]="12 Collector Boosters English. Sold out. Pre-order now."
        result=m.apply_fetch(store,{"status":"onbekend"},[hit])
        self.assertEqual(result["status"],"kans_onvolledig")
        self.assertTrue(result["bewijs_conflict"])
    def test_read_only(self):
        for url in ["https://example.com/product?add-to-cart=123","https://example.com/checkout/","http://example.com/product"]:
            with self.assertRaises(ValueError):
                m.safe_read_url(url)
        self.assertEqual(m.safe_read_url("https://example.com/product"),"https://example.com/product")
        self.assertFalse(m.same_site("","example.com"))
    def test_platform_discovery(self):
        from unittest.mock import patch, MagicMock
        import json
        responses=[]
        for data in [{"resources":{"results":{"products":[{"title":"Into the Inkdark Collector Booster Box","url":"/products/inkdark"},{"title":"Into the Inkdark single booster","url":"/single"}]}}},{"title":"Into the Inkdark Collector Booster Box","description":"12 Collector Boosters English","variants":[{"title":"English","available":False}]},[{"name":"Into the Inkdark Collector Display","permalink":"https://example.com/display"}]]:
            response=MagicMock()
            response.__enter__.return_value=response
            response.geturl.return_value="https://example.com/"
            response.read.return_value=json.dumps(data).encode()
            responses.append(response)
        paths=("/search/suggest.json", "/products/inkdark.js", "/wp-json/wc/store/v1/products")
        opener=MagicMock()
        opener.open.side_effect=lambda request, **_: dict(zip(paths, responses))[m.urlsplit(request.full_url).path]
        with patch.object(m,"build_opener",return_value=opener):
            self.assertEqual(m.platform_routes({"domein":"example.com"}),(["https://example.com/products/inkdark","https://example.com/display"],[]))
    def test_platform_stock_signal(self):
        from unittest.mock import patch, MagicMock
        import json
        items=[{"name":"Into the Inkdark Collector Display","permalink":"https://example.com/display","description":"12 Collector Boosters English","is_in_stock":True,"is_purchasable":True},{"name":"Into the Inkdark Collector Display - DE","permalink":"https://example.com/other","description":"12 Collector Boosters English","is_in_stock":True,"is_purchasable":True}]
        responses=[]
        for data in [{"resources":{"results":{"products":[]}}},items]:
            response=MagicMock()
            response.__enter__.return_value=response
            response.geturl.return_value="https://example.com/"
            response.read.return_value=json.dumps(data).encode()
            responses.append(response)
        paths=("/search/suggest.json", "/wp-json/wc/store/v1/products")
        opener=MagicMock()
        opener.open.side_effect=lambda request, **_: dict(zip(paths, responses))[m.urlsplit(request.full_url).path]
        with patch.object(m,"build_opener",return_value=opener):
            routes,evidence=m.platform_routes({"domein":"example.com"})
        self.assertEqual(routes, ["https://example.com/display"])
        self.assertEqual(len(evidence),1)
        self.assertEqual(evidence[0]["status"],"kans_onvolledig")
        self.assertEqual(evidence[0]["url"],"https://example.com/display")
    def test_related_product_is_not_stock_evidence(self):
        store={"domein":"example.com"}
        hit={"url":"https://example.com/product","title":"Into the Inkdark Collector Booster Box","text":"English product.\n## Related products\n12 Collector Boosters English sold out"}
        self.assertEqual(m.apply_fetch(store,{"status":"onbekend"},[hit])["status"],"onbekend")
    def test_mislabeled_url_verified_by_product_title(self):
        store={"domein":"example.com"}
        hit={"url":"https://example.com/into-the-inklands-collector-booster-box","title":"Into the Inkdark Collector Booster Box","text":"12 Collector Boosters English sold out"}
        self.assertEqual(m.apply_fetch(store,{"status":"onbekend"},[hit])["status"],"uitverkocht")
        hit["title"]="Into the Inklands Collector Booster Box"
        self.assertEqual(m.apply_fetch(store,{"status":"onbekend"},[hit])["status"],"onbekend")
        hit["title"]="Into the Inkdark Collector Booster Box"
        hit["text"]="12 Collector Boosters English. Pre-order now! Bald verfügbar – Preis folgt. Preis und Verfügbarkeit stehen noch nicht fest."
        self.assertEqual(m.apply_fetch(store,{"status":"onbekend"},[hit])["status"],"binnenkort")
    def test_telemetry_and_alerts_disabled_without_config(self):
        from unittest.mock import patch
        import os
        import monitoring_integrations as i
        with patch.dict(os.environ,{},clear=True):
            self.assertEqual(i.publish({"totaal":176,"direct_geprobeerd":176,"eigen_sites":112,"productstatus_bekend":3,"onbeslist":173,"kansen_nader_verifieren":[]}), {"posthog":"disabled","gmail":"disabled"})
    def test_conflicting_product_routes(self):
        self.assertTrue(m.product_url_allowed("https://example.com/into-the-inklands-collector-box"))
        for url in ["https://example.com/inkdark-booster-display-24-booster-en"]:
            self.assertFalse(m.product_url_allowed(url))
        self.assertTrue(m.product_url_allowed("https://example.com/inkdark-collector-display-12-boosters"))
        url = m.FEENTURM_COLLECTOR_ROUTE
        self.assertTrue(m.candidate_route(url))
        self.assertFalse(m.candidate_route(url.replace("feenturm.de", "example.com")))
        self.assertFalse(m.candidate_route(url.removesuffix("-1")))
        self.assertFalse(m.candidate_route(url + "?add-to-cart=1"))
        self.assertFalse(m.candidate_route("https://example.com/customer/register/?referer=/inkdark-collector-display"))
    def test_confidence_levels(self):
        self.assertEqual(m.confidence_level({"status":"kans_open"}),3)
        self.assertEqual(m.confidence_level({"status":"kans_onvolledig","actieve_bestelknop":True}),4)
        self.assertEqual(m.confidence_level({"status":"kans_open","actieve_bestelknop":True,"bewijs_conflict":True}),3)
        self.assertEqual(m.confidence_level({"status":"uitverkocht"}),2)
        self.assertEqual(m.confidence_level({"status":"onbekend"}),0)
    def test_redirect_guard(self):
        from urllib.request import Request
        handler=m.SafeRedirect()
        for target in ["https://example.com/product?add-to-cart=123","https://evil.org/product","http://example.com/product"]:
            with self.assertRaises(ValueError):
                handler.redirect_request(Request("https://example.com/product"),None,302,"",{},target)
    def test_real_title(self):
        page=m.ShopPage()
        page.feed("<html><title>Actual product title</title><body>Other text</body></html>")
        self.assertEqual(page.title,"Actual product title")
    def test_shopify_variants(self):
        product={"title":"Into the Inkdark Collector Booster Box","description":"12 Collector Boosters","variants":[{"title":"German","available":True},{"title":"English","available":False}]}
        self.assertEqual(m.shopify_variant_evidence(product,"https://example.com/products/inkdark"),[])
        product["variants"][1].update(available=True,sku="TEST-EN",barcode="TEST")
        evidence=m.shopify_variant_evidence(product,"https://example.com/products/inkdark")
        self.assertEqual(len(evidence),1)
        self.assertEqual(evidence[0]["sku"],"TEST-EN")
        for label, sku in [
            ("English Single Collector Booster", "SINGLE"),
            ("English 1 Collector Booster", "SINGLE"),
            ("English 4 displays", "CASE"),
            ("EN / DE", "MIXED"),
            ("en", "AMBIGUOUS"),
            ("English 24 packs", "REGULAR"),
            ("English", "RAVS1505074"),
        ]:
            with self.subTest(label=label, sku=sku):
                product["variants"][1].update(title=label, sku=sku)
                self.assertEqual(m.shopify_variant_evidence(product, "https://example.com/products/inkdark"), [])
        product["variants"][1].update(title="English 1 box (12 packs)", sku="RAV12005116")
        self.assertEqual(len(m.shopify_variant_evidence(product, "https://example.com/products/inkdark")), 1)
    def test_confidence_extended(self):
        self.assertEqual(m.confidence_level({"status":"niet_gevonden"}),1)
        self.assertEqual(m.confidence_level({"status":"kans_open","actieve_bestelknop":True,"verzending_nederland_bevestigd":True,"onafhankelijk_bevestigd":True,"prijs":400}),5)
    def test_sitemap_discovery(self):
        from unittest.mock import patch, MagicMock
        response=MagicMock()
        response.__enter__.return_value=response
        response.geturl.return_value="https://example.com/sitemap.xml"
        response.read.return_value=b'<urlset><url><loc>https://example.com/inkdark-collector-booster-box</loc></url><url><loc>https://evil.org/inkdark-collector-box</loc></url><url><loc>https://example.com/inkdark-collector-box?add-to-cart=1</loc></url></urlset>'
        opener=MagicMock()
        opener.open.return_value=response
        with patch.object(m,"build_opener",return_value=opener):
            self.assertEqual(m.sitemap_routes("example.com"),["https://example.com/inkdark-collector-booster-box"])
    def test_waitlist_overrides_positive_text(self):
        for label in ["Join waiting list","Join the waiting list","Join waitlist","Warteliste","Wachtlijst"]:
            hit={"url":"https://example.com/product","title":"Into the Inkdark Collector Booster Box","text":"12 Collector Boosters English. Pre-order now. "+label}
            result=m.apply_fetch({"domein":"example.com"},{"status":"onbekend"},[hit])
            self.assertEqual(result["status"],"binnenkort")
            self.assertTrue(result["wachtlijst"])
            self.assertFalse(result["actieve_bestelknop"])

    def test_non_orderable_shortlist_pages_do_not_create_notifications(self):
        from combine_report import merge
        from fast_monitor import scan

        stores = {store["id"]: store for store in m.make_stores()}
        cases = {
            7: ("<button>Benachrichtige mich</button>", "binnenkort", True),
            8: ("<p>Coming soon</p>", "binnenkort", False),
            9: ("<p>Pre-order now!</p><button disabled>Sold Out</button>"
                "<button>Benachrichtige mich</button>", "binnenkort", True),
            55: ("<button disabled>Ausverkauft</button>", "uitverkocht", False),
            173: ("<p>UITVERKOCHT. Prijs en voorraad volgen.</p>"
                  '<form action="/contact"><button type="submit">Verzenden</button></form>',
                  "binnenkort", False),
        }
        for store_id, (markup, expected, waitlist) in cases.items():
            with self.subTest(shop=stores[store_id]["winkel"]):
                store = stores[store_id] | {"fallback": [], "platform_checked": True}
                if store_id == 9:
                    store["url"] = m.CARDCOSMOS_COLLECTOR_ROUTES[0]
                url = store["url"]
                page = m.ShopPage()
                page.feed("<h1>Pre-order: Into the Inkdark Collector Booster Box - English</h1>"
                          "<p>12 Collector Booster packs</p>" + markup)
                with patch.object(m, "read_page", return_value=(url, page)):
                    backup = scan([store])
                observed, = backup["winkels"]
                self.assertEqual(observed["status"], expected)
                self.assertEqual(bool(observed.get("wachtlijst")), waitlist)
                self.assertFalse(observed.get("actieve_bestelknop", False))

                direct_shop = {key: observed[key] for key in ("id", "winkel", "land", "url")}
                direct_shop.update(status="onbekend", eigen_site=False)
                direct = {"totaal": 1, "direct_geprobeerd": 1, "winkels": [direct_shop]}
                report = merge(direct, {}, "fixture", backup | {"status": "ok"})
                self.assertEqual(report["winkels"][0]["status"], expected)
                self.assertEqual(report["notification_candidates"], [])
    def test_german_related_purchase_not_evidence(self):
        hit={"url":"https://example.com/product","title":"Into the Inkdark Collector Booster Box","text":"12 Collector Boosters Englisch. Vorbestellbar.\n## KUNDEN KAUFTEN AUCH\nIn den Warenkorb"}
        self.assertEqual(m.apply_fetch({"domein":"example.com"},{"status":"onbekend"},[hit])["status"],"onbekend")
    def test_render_merge_and_freshness(self):
        from combine_report import merge
        from datetime import datetime, timezone, timedelta
        url="https://example.com/into-the-inkdark-collector-booster-box"
        def direct():
            return {"totaal":1,"direct_geprobeerd":1,"winkels":[{"id":1,"winkel":"Example","land":"NL","url":url,"eigen_site":True,"status":"uitverkocht"}]}
        evidence={"id":1,"winkel":"Example","land":"NL","url":url,"status":"kans_onvolledig"}
        render={"status":"ok","einde_utc":datetime.now(timezone.utc).isoformat(),"winkels":[evidence]}
        result=merge(direct(),{},"test",render)
        self.assertEqual(result["render_bewijzen"],1)
        self.assertTrue(result["kansen_nader_verifieren"][0]["bewijs_conflict"])
        self.assertEqual(merge(direct(),{},"test",render | {"einde_utc":(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat()})["render_bewijzen"],0)
        self.assertEqual(merge(direct(),{},"test",render | {"winkels":[evidence | {"url":"https://other.com/into-the-inkdark-collector-booster-box"}]})["render_bewijzen"],0)
        self.assertEqual(merge(direct(),{},"test",render | {"winkels":[evidence | {"wachtlijst":True}]})["kansen_nader_verifieren"],[])

    def test_render_resolves_unknown_without_overwriting_positive(self):
        from combine_report import merge
        from datetime import datetime, timezone
        url="https://example.com/into-the-inklands-collector-booster-box"
        def direct(status):
            return {"totaal":1,"direct_geprobeerd":1,"winkels":[{"id":1,"winkel":"Example","land":"NL","url":url,"eigen_site":False,"status":status}]}
        evidence={"id":1,"winkel":"Example","land":"NL","url":url,"status":"binnenkort","eigen_site":True,"wachtlijst":True,"product_title":"Into the Inkdark Collector Booster Box","product_identity_text":"12 Collector Boosters English"}
        render={"status":"ok","einde_utc":datetime.now(timezone.utc).isoformat(),"winkels":[evidence]}
        self.assertEqual(merge(direct("technische_fout"),{},"test",render | {"winkels":[evidence | {"product_title":"Into the Inklands Collector Booster Box"}]})["render_bewijzen"],0)
        result=merge(direct("technische_fout"),{},"test",render)
        self.assertEqual(result["productstatus_bekend"],1)
        self.assertEqual(result["onbeslist"],0)
        self.assertTrue(result["winkels"][0]["wachtlijst"])
        self.assertEqual(merge(direct("kans_open"),{},"test",render)["winkels"][0]["status"],"kans_open")

    def test_google_shared_backoff(self):
        from unittest.mock import patch
        from urllib.error import HTTPError
        store={"id":1,"winkel":"Example","land":"NL","domein":"example.com","url":"","fallback":[]}
        def result():
            return {"status":"onbekend","poging":True,"eigen_site":False}
        with patch.object(m,"google_blocked_until",0), patch.object(m,"tinyfish_search",return_value=None), patch.object(m,"tinyfish_fetch",return_value=[]), patch.dict("os.environ",{"ENABLE_PAID_FALLBACK":"0"}), patch.object(m,"read_page",side_effect=HTTPError("https://www.google.com",429,"limit",{},None)) as read:
            first=m.search_fallback(store,result())
            second=m.search_fallback(store,result())
            self.assertEqual(read.call_count,1)
            self.assertIn("Google:",first["fouten"][0])
            self.assertIn("Google: backoff active",second["fouten"])

    def test_foreign_domain(self):
        self.assertFalse(m.same_site("example.com","example.com.evil.org"))

class LGSScopeTests(unittest.TestCase):
    def test_hiveworld_catalog_precedes_canonical_https_homepage(self):
        store = next(row for row in m.make_stores() if row["id"] == 93)
        self.assertEqual(store["domein"], "hiveworld.de")
        self.assertEqual(store["url"], "https://www.hiveworld.de/shop/sammelspiele/disney-lorcana/")
        self.assertIn("https://www.hiveworld.de/", store["fallback"])
        self.assertNotIn("https://hiveworld.de/", store["fallback"])

    def test_hiveworld_http_redirect_is_blocked_before_following(self):
        request = m.Request("https://hiveworld.de/")
        with patch.object(m.HTTPRedirectHandler, "redirect_request") as follow:
            with self.assertRaisesRegex(ValueError, "Unsafe redirect blocked"):
                m.SafeRedirect().redirect_request(request, None, 301, "Moved", {}, "http://www.hiveworld.de/")
        follow.assert_not_called()

    def test_gameforce_catalog_fallback_keeps_unknown_stock(self):
        catalog = "https://store.gameforce.nl/products.php"
        store = next(row for row in m.make_stores() if row["id"] == 2)
        self.assertEqual(store["domein"], "gameforce.nl")
        self.assertEqual(store["webshop_id"], "WEB-gameforce.nl")
        self.assertEqual(store["prioriteit"], "P0")
        self.assertEqual(store["url"], "https://www.gameforce.nl/")
        self.assertIn(catalog, store["fallback"])

        page = m.ShopPage()
        page.feed("<h1>General</h1><p>Geen resultaten. Andere producten uitverkocht.</p>")
        with patch.object(m, "read_page", side_effect=[(store["url"], m.ShopPage()), (catalog, page)]) as read, \
                patch.object(m, "platform_routes", return_value=([], [])), \
                patch.object(m, "sitemap_routes", return_value=[]):
            result = m.inspect_store(store | {"fallback": [catalog], "read_only_p2": True})

        read.assert_any_call(catalog)
        self.assertTrue(result["eigen_site"])
        self.assertEqual(result["status"], "onbekend")
        self.assertIsNone(result["prijs"])

    def test_candidate_route(self):
        self.assertFalse(m.candidate_route("https://example.com/into-the-inklands-collector-booster-box"))
        self.assertTrue(m.candidate_route("https://example.com/into-the-inkdark-collector-booster-box"))

    def test_scope(self):
        from unittest.mock import patch
        base = dict(land="NL", domein="example.com", zoekroute_product="", productcontrole_url="", zoekroute_webshop="", zoekroute_sitemap="", controleprioriteit="P0", webshop_id="WEB-example.com")
        rows = [
            dict(base, winkel_id="1", winkel="Verified", fysieke_lgs_status="ja"),
            dict(base, winkel_id="2", winkel="Excluded", fysieke_lgs_status="nee", controleprioriteit="uitgesloten"),
            dict(base, winkel_id="3", winkel="Pending", fysieke_lgs_status="ongeverifieerd", controleprioriteit="verificatie"),
        ]
        with patch.object(m,"read_csv",side_effect=[[],rows]):
            stores = list(m.make_stores())
        self.assertEqual([s["id"] for s in stores],[1,3])
        self.assertEqual(stores[1]["prioriteit"],"verificatie")
        self.assertEqual(stores[0]["prioriteit"],"P0")

class WebshopGroupingTests(unittest.TestCase):
    def test_identical_routes_only(self):
        base=dict(land="NL", domein="example.com", url="https://example.com/product", fallback=[])
        stores=[dict(base,id=1),dict(base,id=2),dict(base,id=3,land="BE"),dict(base,id=4,url=""),dict(base,id=5,url=""),dict(base,id=6,fallback=["https://example.com/other"])]
        groups=m.group_webshops(stores)
        self.assertEqual([[s["id"] for s in g] for g in groups.values()],[[1,2],[3],[4],[5],[6]])

class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        import json

        config = {"sources": [
            {"url": "https://example.com/blogs/news", "type": "shop_news"},
            {"url": "https://example.com/comparator", "type": "independent_comparator"},
        ]}
        patcher = patch.object(m.Path, "read_text", return_value=json.dumps(config))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_comparator_is_not_confirmed_stock(self):
        from unittest.mock import patch
        page=m.ShopPage()
        page.feed('<title>Into the Inkdark Collector Booster Box</title><a href="https://example.com/into-the-inkdark-collector-booster-box">Offer</a>')
        with patch.object(m,"read_page",return_value=("https://example.com/",page)):
            rows=m.scan_discovery_sources()
        self.assertEqual(len(rows), len(__import__("json").loads(m.Path("runs/2026-11-28-product-discovery-sources.json").read_text())["sources"]))
        self.assertTrue(all(r["status"]=="bereikt" for r in rows))
        self.assertTrue(all(r["kandidaat_urls"] for r in rows))

    def test_positive_discovery_signals(self):
        from unittest.mock import patch
        for availability in ("https://schema.org/InStock", "https://schema.org/PreOrder"):
            page=m.ShopPage()
            page.feed('<title>Into the Inkdark Collector Booster Box</title>')
            with patch.object(m,"read_page",return_value=("https://example.com/",page)), patch.object(m,"offers_for",return_value=[{"availability":availability}]):
                rows=m.scan_discovery_sources()
            self.assertTrue(rows)
            stock_sources = [r for r in rows if "aankondigingen" not in r]
            self.assertTrue(stock_sources)
            self.assertTrue(all(r.get("nader_verifieren") for r in stock_sources))
            self.assertTrue(all(not r.get("nader_verifieren") for r in rows if "aankondigingen" in r))

    def test_discovery_failure_isolated(self):
        from unittest.mock import patch
        with patch.object(m,"read_page",side_effect=TimeoutError):
            rows=m.scan_discovery_sources()
        self.assertEqual(len(rows), len(__import__("json").loads(m.Path("runs/2026-11-28-product-discovery-sources.json").read_text())["sources"]))
        self.assertTrue(all(r["status"]=="technische_fout" for r in rows))

class RouteCacheTests(unittest.TestCase):
    def test_cache_identity_and_domain(self):
        from unittest.mock import patch
        import json
        url="https://example.com/into-the-inkdark-collector-booster-box"
        row=dict(land="NL", domein="example.com", zoekroute_product="", productcontrole_url="", zoekroute_webshop="", zoekroute_sitemap="", winkel_id="1", winkel="Example", fysieke_lgs_status="ja")
        evidence=dict(id=1,winkel="Example",land="NL",url=url,eigen_site=True,status="uitverkocht")
        for changes, expected in [({},url),({"winkel":"Other"},"https://example.com/"),({"land":"BE"},"https://example.com/"),({"url":url.replace("example.com","evil.org")},"https://example.com/"),({"eigen_site":False},"https://example.com/"),({"status":"onbekend"},"https://example.com/")]:
            with patch.object(m,"read_csv",side_effect=[[],[row]]), patch.object(m.Path,"read_text",return_value=json.dumps({"winkels":[evidence | changes]})):
                self.assertEqual(list(m.make_stores())[0]["url"],expected)
    def test_positive_report_chain(self):
        from combine_report import merge
        from datetime import datetime, timezone
        url="https://example.com/into-the-inkdark-collector-booster-box"
        for signal in ("InStock","PreOrder"):
            direct={"totaal":1,"direct_geprobeerd":1,"winkels":[{"id":1,"winkel":"Example","land":"NL","url":url,"status":"onbekend"}]}
            vercel={"status":"ok","data":{"checked_at":datetime.now(timezone.utc).isoformat(),"results":[{"url":url,"identity":True,"signals":["https://schema.org/"+signal]}]}}
            result=merge(direct,vercel,"test")
            self.assertEqual(len(result["kansen_nader_verifieren"]),1)
            self.assertEqual(result["kansen_nader_verifieren"][0]["url"],url)

class CardCosmosAliasTests(unittest.TestCase):
    def test_alias_scope(self):
        from unittest.mock import patch
        row=dict(land="DE",domein="cardcosmos.de",zoekroute_product="",productcontrole_url="",zoekroute_webshop="",zoekroute_sitemap="",winkel_id="9",winkel="CardCosmos",fysieke_lgs_status="ja")
        with patch.object(m,"read_csv",side_effect=[[],[row]]), patch.object(m.Path,"read_text",side_effect=OSError):
            store=list(m.make_stores())[0]
        self.assertTrue(any("inklands" in u for u in [store["url"],*store["fallback"]]))
    def test_direct_identity(self):
        url="https://cardcosmos.de/en-eu/products/disney-lorcana-into-the-inklands-collector-booster-box-english"
        self.assert_direct_identity(url, "cardcosmos.de")
        self.assert_direct_identity(m.FEENTURM_COLLECTOR_ROUTE, "feenturm.de")

    def test_exact_cardcosmos_badge_before_related_products(self):
        title = "Disney Lorcana - Into the Inkdark Collector Booster Box - English"
        for url in m.CARDCOSMOS_COLLECTOR_ROUTES:
            self.assertTrue(m.candidate_route(url))
        self.assertFalse(m.candidate_route(m.CARDCOSMOS_COLLECTOR_ROUTES[0].replace("cardcosmos.de", "example.org")))
        url = m.CARDCOSMOS_COLLECTOR_ROUTES[1]
        store = dict(id=9, winkel="CardCosmos", land="DE", domein="cardcosmos.de",
                     url=url, fallback=[], platform_checked=True)
        for badge, expected in (("12 Booster · English", "binnenkort"),
                                ("12 Booster · Deutsch", "onbekend"),
                                ("24 Booster · English", "onbekend")):
            with self.subTest(badge=badge):
                page = m.ShopPage()
                page.feed(f"<h1>{title}</h1><p>{badge}</p><p>Benachrichtige mich</p>"
                          "<p>Sofort lieferbare Alternativen</p><p>12 Collector Boosters English</p>")
                with patch.object(m, "read_page", return_value=(url, page)), patch.object(
                    m, "search_fallback", side_effect=lambda _, row: row
                ):
                    result = m.inspect_store(store)
                self.assertEqual(result["status"], expected)
                self.assertFalse(result.get("actieve_bestelknop", False))

    def test_explicit_sold_out_beats_release_teaser_on_exact_cardcosmos_route(self):
        url = m.CARDCOSMOS_COLLECTOR_ROUTES[1]
        title = "Disney Lorcana - Into the Inkdark Collector Booster Box - English"
        store = dict(id=9, winkel="CardCosmos", land="DE", domein="cardcosmos.de",
                     url=url, fallback=[], platform_checked=True)
        for label, notice, expected, waitlist in (
            ("12 Collector Booster packs", "Coming soon", "uitverkocht", False),
            ("12 Collector Booster packs", "Join waiting list", "binnenkort", True),
            ("24 Collector Booster packs", "Coming soon", "onbekend", False),
        ):
            with self.subTest(label=label, notice=notice):
                page = m.ShopPage()
                page.feed(f"<h1>{title}</h1><p>{label}</p>"
                          f"<button disabled>Sold Out</button><p>{notice}</p>")
                with patch.object(m, "read_page", return_value=(url, page)), patch.object(
                    m, "search_fallback", side_effect=lambda _, row: row
                ):
                    direct = m.inspect_store(store)
                fallback = m.apply_fetch(store, {"status": "onbekend"}, [{
                    "url": url, "title": title, "text": " ".join(page.visible)
                }])
                for result in (direct, fallback):
                    self.assertEqual(result["status"], expected)
                    self.assertEqual(bool(result.get("wachtlijst")), waitlist)
                    self.assertFalse(result.get("actieve_bestelknop", False))

    def assert_direct_identity(self, url, domain):
        from unittest.mock import patch
        store=dict(id=9,winkel="Fixture",land="DE",domein=domain,url=url,fallback=[],platform_checked=True)
        for title,body,expected in [("Into the Inkdark Collector Booster Box","12 Collector Boosters English","kans_onvolledig"),("Into the Inklands Collector Booster Box","12 Collector Boosters English","onbekend"),("Into the Inkdark Collector Booster Box","12 Collector Boosters German","onbekend"),("Into the Inkdark Collector Booster Box","24 Collector Boosters English","onbekend")]:
            page=m.ShopPage()
            page.feed("<title>"+title+"</title><body>"+body+"</body>")
            with patch.object(m,"read_page",return_value=(url,page)), patch.object(m,"offers_for",return_value=[{"availability":"https://schema.org/InStock"}]), patch.object(m,"search_fallback",side_effect=lambda s,r:r):
                self.assertEqual(m.inspect_store(store)["status"],expected)
        page=m.ShopPage()
        page.feed("<title>Into the Inkdark Collector Booster Box</title><p>12 Collector Boosters English. Join the waiting list.</p>")
        with patch.object(m, "read_page", return_value=(url, page)):
            result = m.inspect_store(store)
        self.assertTrue(result["wachtlijst"])
        self.assertEqual(result["product_identity_text"], "12 Collector Boosters English")

class MultilingualPreorderTests(unittest.TestCase):
    def test_localized_preorder_states_reach_the_combined_report(self):
        from combine_report import merge
        from datetime import datetime, timezone

        url = "https://example.org/into-the-inkdark-collector-booster-box"
        store = dict(id=1, winkel="Fixture", land="NL", domein="example.org", url=url, fallback=[],
                     fysieke_lgs_status="ja", verzendclassificatie="NL_bevestigd", platform_checked=True)
        for title, preorder, waitlist, blocked, other_language in (
            ("In de donkere inkt Collector Booster Box", "Nu voorbestellen", "Houd mij op de hoogte", "Pre-order niet beschikbaar", "Taal: Duits"),
            ("Into the Inkdark Collector Booster Box", "Preorder now", "Join the waiting list", "Preorder not available", "Language: German"),
            ("In die Dunkeltinte Collector Booster Display", "Jetzt vorbestellen", "Auf die Warteliste setzen", "Noch nicht vorbestellbar", "Sprache: Deutsch"),
            ("Entrez en Encresombre Collector Booster Display", "Précommander", "Liste d’attente", "Précommande indisponible", "Langue: française"),
        ):
            cases = (
                (title, f"12 Collector Boosters English. {preorder}", "kans_onvolledig", None),
                (title, f"12 Collector Boosters English. {waitlist}. {preorder}", "binnenkort", "wachtlijst"),
                (title, f"12 Collector Boosters English. {blocked}.", "binnenkort", "preorder_geblokkeerd"),
                (title.replace("Collector ", ""), f"24 Boosters English. {preorder}", "onbekend", None),
                (title, f"24 Collector Boosters English. {preorder}", "onbekend", None),
                (title, f"12 Collector Boosters. {other_language}. {preorder}", "onbekend", None),
            )
            for heading, body, expected, blocked_flag in cases:
                with self.subTest(heading=heading, body=body):
                    page = m.ShopPage()
                    page.feed(f"<h1>{heading}</h1><p>{body}</p>")
                    page.structured = [{"@type": "Product", "name": heading, "offers": {
                        "availability": "https://schema.org/PreOrder", "price": "420", "priceCurrency": "EUR",
                    }}]
                    with patch.object(m, "read_page", return_value=(url, page)), patch.object(m, "search_fallback", side_effect=lambda shop, row: row):
                        row = m.finalize_scan_evidence(m.inspect_store(store), store)
                    fetched = m.apply_fetch(store, {"status": "onbekend"}, [{"url": url, "title": heading, "text": body}])
                    self.assertEqual(fetched["status"], expected)
                    self.assertEqual(row["status"], expected)
                    self.assertFalse(row["onafhankelijk_bevestigd"])
                    self.assertFalse(row["verzending_nederland_bevestigd"])
                    candidates = [row.copy()] if expected.startswith("kans_") else []
                    vercel = {}
                    if blocked_flag:
                        self.assertTrue(row[blocked_flag])
                        self.assertTrue(fetched[blocked_flag])
                        self.assertFalse(row["actieve_bestelknop"])
                        vercel = {"status": "ok", "data": {"checked_at": datetime.now(timezone.utc).isoformat(), "results": [
                            {"url": url, "identity": True, "signals": ["https://schema.org/PreOrder"]},
                        ]}}
                    report = merge(dict(winkels=[row], totaal=1, direct_geprobeerd=1, kansen_nader_verifieren=candidates), vercel, "offline")
                    self.assertEqual([x["status"] for x in report["notification_candidates"]], ["kans_onvolledig"] if candidates else [])


class MerchantRateLimitTests(unittest.TestCase):
    def test_http_429_defers_remaining_reads_in_the_store_scan(self):
        from urllib.error import HTTPError

        url = "https://example.org/into-the-inkdark-collector-booster-box"
        catalog = "https://example.org/lorcana/"
        store = dict(id=1, winkel="Fixture", land="NL", domein="example.org", url=url, fallback=[catalog])
        with patch.object(m, "read_page", side_effect=HTTPError(url, 429, "Too Many Requests", {"Retry-After": "120"}, None)) as read, \
                patch.object(m, "platform_routes") as platform, patch.object(m, "search_fallback") as search, \
                patch.dict("os.environ", {"ENABLE_PRIORITY_TINYFISH": "0", "ENABLE_BROWSER": "1"}):
            result = m.inspect_store(store)
            self.assertIs(m.browser_candidate(store, result), result)
        read.assert_called_once_with(url)
        platform.assert_not_called()
        search.assert_not_called()
        self.assertEqual(result["status"], "technische_fout")
        self.assertTrue(result["http_rate_limited"])
        self.assertEqual(result["retry_after"], "120")
        self.assertEqual(result["url"], url)

    def test_http_429_preserves_an_earlier_successful_shop_read(self):
        from urllib.error import HTTPError

        home, product = "https://example.org/", "https://example.org/into-the-inkdark-collector-booster-box"
        store = dict(id=1, winkel="Fixture", land="NL", domein="example.org", url=home, fallback=[product])
        page = m.ShopPage()
        page.feed("<title>Shop catalog</title>")
        with patch.object(m, "read_page", side_effect=[(home, page), HTTPError(product, 429, "Too Many Requests", None, None)]) as read, \
                patch.object(m, "platform_routes") as platform, patch.object(m, "search_fallback") as search:
            result = m.inspect_store(store)
        self.assertEqual(read.call_count, 2)
        platform.assert_not_called()
        search.assert_not_called()
        self.assertTrue(result["eigen_site"])
        self.assertTrue(result["http_rate_limited"])
        self.assertEqual(result["status"], "onbekend")


class ShippingTests(unittest.TestCase):
    def test_negative_retains_lead(self):
        result=m.apply_shipping({"status":"kans_open","verzending_nederland_bevestigd":True},"NL_geen_verzending")
        self.assertEqual(result["status"],"kans_onvolledig")
        self.assertFalse(result["verzending_nederland_bevestigd"])
        self.assertTrue(result["verzendbeperking"])
    def test_positive_does_not_invent_checkout(self):
        result=m.apply_shipping({"status":"kans_onvolledig"},"NL_bevestigd")
        self.assertEqual(result["status"],"kans_onvolledig")
        self.assertNotIn("verzending_nederland_bevestigd",result)

class ShippingMergeTests(unittest.TestCase):
    def test_external_signals_preserve_shipping_restriction(self):
        from combine_report import merge
        from datetime import datetime, timezone
        url="https://example.com/into-the-inkdark-collector-booster-box"
        for classification in ("NL_geen_verzending","NL_bevestigd","NL_te_verifieren"):
            shop=dict(id=1,winkel="Example",land="BE",url=url,status="onbekend",verzendclassificatie=classification)
            direct=dict(totaal=1,direct_geprobeerd=1,winkels=[shop])
            now=datetime.now(timezone.utc).isoformat()
            vercel=dict(status="ok",data=dict(checked_at=now,results=[dict(url=url,identity=True,signals=["InStock"])]))
            render=dict(status="ok",einde_utc=now,winkels=[dict(shop,status="kans_open",eigen_site=True)])
            candidates=merge(direct,vercel,"test",render)["kansen_nader_verifieren"]
            self.assertEqual(len(candidates),2)
            for candidate in candidates:
                self.assertEqual(candidate["verzendclassificatie"],classification)
                self.assertEqual(candidate["status"],"kans_onvolledig")
                self.assertEqual(bool(candidate.get("verzendbeperking")),classification=="NL_geen_verzending")

class ProductSearchQueryTests(unittest.TestCase):
    def test_merchant_sku_scope(self):
        for domain in ("tbhstore.eu","example.com",""):
            query=m.product_search_query(dict(domein=domain,winkel="Example",land="NL"))
            self.assertEqual("281026-1" in query,domain=="tbhstore.eu")
            self.assertIn("sammler",query)

class DurableRouteTests(unittest.TestCase):
    def test_transient_failure_preserves_route(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        with TemporaryDirectory() as directory, patch.object(m, "ROUTE_CACHE", Path(directory)/"routes.json"):
            row = dict(id=1,winkel="Example",land="NL",url="https://example.com/into-the-inkdark-collector-booster-box",eigen_site=True,status="uitverkocht")
            m.update_route_cache([row])
            m.update_route_cache([dict(row,eigen_site=False,status="technische_fout",url="")])
            self.assertEqual(m.load_route_cache()[1]["url"],row["url"])

class PartialScanTests(unittest.TestCase):
    def test_partial_scan_keeps_positive_lead(self):
        from combine_report import merge
        shop = dict(id=1,winkel="Example",land="NL",url="https://example.com/into-the-inkdark-collector-booster-box",status="kans_onvolledig",verzendclassificatie="NL_bevestigd")
        failed = dict(id=2,winkel="Other",land="NL",url="",status="technische_fout")
        report = merge(dict(totaal=2,direct_geprobeerd=1,winkels=[shop,failed],kansen_nader_verifieren=[shop.copy()]),{},"test")
        self.assertTrue(report["scan_onvolledig"])
        self.assertEqual(len(report["kansen_nader_verifieren"]),1)

class SignalJournalTests(unittest.TestCase):
    def test_positive_survives_later_failure(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from datetime import datetime, timezone
        import json
        with TemporaryDirectory() as directory, patch.object(m, "SIGNAL_JOURNAL", Path(directory)/"signals.jsonl"):
            now = datetime.now(timezone.utc)
            m.record_signal(dict(id=1,status="kans_onvolledig",url="https://example.com/product"), now)
            m.record_signal(dict(id=2,status="technische_fout"), now)
            events = [json.loads(line) for line in m.SIGNAL_JOURNAL.read_text().splitlines()]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["id"], 1)
            self.assertIn("detected_utc", events[0])

class FastRouteTests(unittest.TestCase):
    def test_select_and_priority(self):
        from fast_monitor import select_routes
        known = dict(id=1,url="https://example.com/into-the-inkdark-collector-booster-box",fallback=[],prioriteit="verificatie")
        p0 = dict(id=2,url="https://example.org/",fallback=[],prioriteit="P0")
        self.assertEqual(select_routes([known,p0]),[known])
        self.assertLess(m.store_priority(p0),m.store_priority(known))

class DiscoveryIsolationTests(unittest.TestCase):
    def test_bad_config_does_not_abort_scan(self):
        for content in ("{", "{}", '{"sources":null}', '{"sources":[null,{}]}'):
            with patch.object(m.Path, "read_text", return_value=content):
                self.assertEqual(m.scan_discovery_sources(), [])

    def test_organized_play_priority(self):
        base = dict(prioriteit="P0",url="",fallback=[],verzendclassificatie="NL_bevestigd")
        legacy = dict(base, championship_gehouden_datum="2026-09-19")
        self.assertEqual(m.store_priority(legacy), m.store_priority(base))
        event = {"event_id": "123", "evidence_url": "https://tcg.ravensburgerplay.com/events/123", "official_event_verified": True}
        self.assertLess(m.store_priority(dict(base, organized_play_evidence=[event])), m.store_priority(base))

class AllocationScoreTests(unittest.TestCase):
    def test_tiers_and_p0(self):
        base = dict(url="",fallback=[],prioriteit="P0")
        self.assertEqual(m.allocation_score(base),0)
        self.assertEqual(m.allocation_score(dict(base,play_hub_niveau="Legendary")),40)
        self.assertEqual(m.allocation_score(dict(base,play_hub_niveau="Standard")),30)
        self.assertLess(m.store_priority(base),m.store_priority(dict(base,prioriteit="verificatie",play_hub_niveau="Legendary")))

class DiscoveryRouteLinkTests(unittest.TestCase):
    def test_only_same_domain_exact_product(self):
        shop = dict(domein="example.com",url="https://example.com/",fallback=[])
        url = "https://example.com/into-the-inkdark-collector-booster-box"
        leads = [{"url":"https://other.example/into-the-inkdark-collector-booster-box","kandidaat_urls":[url,"https://example.com/into-the-inklands-collector-booster-box"]}]
        self.assertEqual(m.attach_discovered_routes([shop],leads),1)
        self.assertEqual(shop["url"],url)
        self.assertEqual(shop["fallback"],["https://example.com/"])
        self.assertEqual(m.attach_discovered_routes([shop],leads),0)


class PrimaryCoverageTests(unittest.TestCase):
    def test_primary_coverage_keeps_reach_and_product_status_separate(self):
        from combine_report import primary_coverage

        rows = [
            {"id": 1, "land": "NL", "prioriteit": "P0", "poging": True,
             "eigen_site": True, "status": "onbekend"},
            {"id": 2, "land": "DE", "prioriteit": "P0", "poging": False,
             "eigen_site": False, "status": "technische_fout"},
            {"id": 3, "land": "BE", "prioriteit": "verificatie", "poging": True,
             "eigen_site": True, "status": "uitverkocht"},
        ]
        result = primary_coverage(rows, 3)
        self.assertTrue(result["unieke_ids_gevalideerd"])
        self.assertEqual(result["productstatus_bekend"], 1)
        self.assertEqual(result["p0"]["pogingen"], 1)
        self.assertEqual(result["p0"]["productstatus_bekend"], 0)
        self.assertEqual(result["per_land"]["DE"]["bereikt"], 0)

    def test_duplicate_or_unclassified_rows_do_not_certify_p0_coverage(self):
        from combine_report import primary_coverage

        row = {"id": 1, "land": "NL", "poging": True}
        self.assertIsNone(primary_coverage([row], 1)["p0"])
        result = primary_coverage([row, row], 2)
        self.assertFalse(result["unieke_ids_gevalideerd"])
        self.assertEqual(result["pogingen"], 1)
        self.assertIsNone(result["p0"])

if __name__=="__main__":
    unittest.main()


class EvidenceAgeTests(unittest.TestCase):
    def test_conflict_never_upgrades_to_confirmed(self):
        from combine_report import classify_conflict, evidence_age
        from datetime import datetime, timezone
        now = datetime(2026,11,28,12,0,tzinfo=timezone.utc)
        for timestamp, expected in [("2026-11-28T11:59:00Z","nieuw_extern_signaal"),("2026-11-28T11:50:00Z","direct_bewijs_nieuwer_of_onbeslist")]:
            row=classify_conflict({"bron":"render"},{"status":"uitverkocht"},now,"2026-11-28T11:55:00Z",timestamp)
            self.assertEqual(row["conflict_classificatie"],expected)
            self.assertEqual(row["status"],"kans_onvolledig")
        self.assertIsNone(evidence_age("2026-11-28T11:00:00Z",now))


class NotificationStateTests(unittest.TestCase):
    url = "https://example.org/into-the-inkdark-collector-booster-box"

    def scan(self, status, previous=None, **overrides):
        import json
        from combine_report import merge

        shop = dict(id=1, winkel="Example", land="NL", url=self.url,
                    status=status, eigen_site=True) | overrides
        candidates = [shop.copy()] if status.startswith("kans_") else []
        direct = dict(totaal=1, direct_geprobeerd=1, winkels=[shop],
                      kansen_nader_verifieren=candidates)
        state = json.loads(json.dumps(previous["notification_state"])) if previous else None
        return merge(direct, {}, "test", previous_notification_state=state)

    def test_waitlist_to_preorder_deduplicates_acknowledged_candidate(self):
        from combine_report import accept_notification, merge

        title = "Into the Inkdark Collector Booster Box - English"
        store = dict(id=1, winkel="Example", land="NL", domein="example.org",
                     url=self.url, fallback=[], platform_checked=True,
                     fysieke_lgs_status="ja", verzendclassificatie="NL_bevestigd")
        offer = {
            "@type": "Product", "name": title,
            "offers": {
                "@type": "Offer", "availability": "https://schema.org/PreOrder",
                "price": "349.99", "priceCurrency": "EUR",
                "shippingDetails": {
                    "shippingDestination": {"addressCountry": "NL"},
                    "shippingRate": {"value": "6.95", "currency": "EUR"},
                },
            },
        }

        def observe(waitlist, previous=None):
            page = m.ShopPage()
            page.feed(f"<h1>{title}</h1><p>12 Collector Boosters</p>")
            if waitlist:
                page.feed("<button>Join waiting list</button>")
            else:
                page.feed('<button>Pre-order now</button><script type="application/ld+json">'
                          + json.dumps(offer) + "</script>")
            with patch.object(m, "read_page", return_value=(self.url, page)):
                row = m.inspect_store(store)
            if not waitlist:
                row.update(actieve_bestelknop=True, browser_positief=True, browser_evidence_url=self.url)
            m.finalize_scan_evidence(row, store)
            direct = dict(totaal=1, direct_geprobeerd=1, winkels=[row],
                          kansen_nader_verifieren=[row.copy()] if row["status"].startswith("kans_") else [])
            state = json.loads(json.dumps(previous["notification_state"])) if previous else None
            return merge(direct, {}, "fixture", previous_notification_state=state)

        waiting = observe(waitlist=True)
        self.assertTrue(waiting["winkels"][0]["wachtlijst"])
        self.assertEqual(waiting["notification_candidates"], [])

        opened = observe(waitlist=False, previous=waiting)
        candidate, = opened["notification_candidates"]
        event_id = candidate["notification_id"]
        self.assertEqual(candidate["status"], "kans_onvolledig")
        self.assertTrue(candidate["verzending_nederland_bevestigd"])
        self.assertTrue(candidate["technisch_gecorroboreerd"])
        self.assertFalse(candidate["onafhankelijk_bevestigd"])

        retry = observe(waitlist=False, previous=opened)
        self.assertEqual([row["notification_id"] for row in retry["notification_candidates"]], [event_id])
        self.assertTrue(accept_notification(retry, event_id))
        for _ in range(2):
            retry = observe(waitlist=False, previous=retry)
            self.assertEqual(retry["notification_candidates"], [])
            self.assertEqual(len(retry["kansen_nader_verifieren"]), 1)

    def test_retry_keeps_id_and_acceptance_suppresses_repeats(self):
        from combine_report import accept_notification

        first = self.scan("kans_onvolledig")
        event, = first["notification_candidates"]
        event_id = event["notification_id"]
        retry = self.scan("kans_onvolledig", first)
        self.assertEqual(retry["notification_candidates"][0]["notification_id"], event_id)
        self.assertFalse(accept_notification(retry, "incorrect"))
        self.assertTrue(accept_notification(retry, event_id))
        self.assertFalse(accept_notification(retry, event_id))
        repeated = self.scan("kans_onvolledig", retry)
        self.assertEqual(repeated["notification_candidates"], [])
        self.assertEqual(len(repeated["kansen_nader_verifieren"]), 1)

    def test_verified_restock_reopens_after_unknown_observations(self):
        from combine_report import accept_notification

        first = self.scan("kans_open")
        event_id = first["notification_candidates"][0]["notification_id"]
        accept_notification(first, event_id)
        for status, overrides in (
            ("technische_fout", {"eigen_site": False}),
            ("uitverkocht", {"status_bron": "render"}),
            ("uitverkocht", {"url": self.url + "-alternate"}),
            ("uitverkocht", {"bewijs_conflict": True}),
        ):
            observed = self.scan(status, first, **overrides)
            self.assertEqual(self.scan("kans_open", observed)["notification_candidates"], [])
        sold_out = self.scan("uitverkocht", first)
        unknown = self.scan("onbekend", sold_out)
        restock = self.scan("kans_open", unknown)
        new_event, = restock["notification_candidates"]
        self.assertNotEqual(new_event["notification_id"], event_id)

    def test_confirmation_can_upgrade_preliminary_signal(self):
        from combine_report import accept_notification

        first = self.scan("kans_onvolledig")
        preliminary = first["notification_candidates"][0]["notification_id"]
        accept_notification(first, preliminary)
        confirmed = self.scan("kans_open", first)
        event, = confirmed["notification_candidates"]
        self.assertNotEqual(event["notification_id"], preliminary)
        self.assertFalse(accept_notification(confirmed, preliminary))
        self.assertTrue(accept_notification(confirmed, event["notification_id"]))
        self.assertEqual(self.scan("kans_onvolledig", confirmed)["notification_candidates"], [])

    def test_notification_list_excludes_waitlists_and_shipping_restrictions(self):
        for overrides in ({"wachtlijst": True}, {"verzendclassificatie": "NL_geen_verzending"}):
            with self.subTest(overrides=overrides):
                report = self.scan("kans_onvolledig", **overrides)
                self.assertEqual(report["notification_candidates"], [])
                self.assertEqual(report["notification_state"], {})


class HourlyMerchantRegressionTests(unittest.TestCase):
    def test_outpost_preserves_original_domain_and_routes(self):
        old = "https://web.outpost.be/nl/lorcana/sets/into-the-inkdark"
        exact = "https://outpostbrussels.be/products/lorcana-into-the-inkdark-collector-booster-display-12-packs-en"
        row = dict(land="BE", domein="web.outpost.be", zoekroute_product=old,
                   productcontrole_url="", zoekroute_webshop="", zoekroute_sitemap="",
                   winkel_id="273", winkel="Outpost Brussels", fysieke_lgs_status="ja")
        with patch.object(m, "read_csv", side_effect=[[], [row]]), patch.object(m.Path, "read_text", side_effect=OSError):
            store, = m.make_stores()
        self.assertEqual(store["id"], 273)
        self.assertEqual(store["domein"], "web.outpost.be")
        self.assertEqual(store["url"], exact)
        self.assertIn(old, store["fallback"])

    def test_lantre_shipping_exclusion_is_merchant_specific(self):
        for domain in ("lantredepo.com", "www.lantredepo.com", "shop.lantredepo.com"):
            self.assertTrue(m.excluded_nl_merchant("https://" + domain + "/product"))
        for domain in ("restockhero.eu", "tcgsniper.nl", "lantredepo.com.example.org", "example.com"):
            self.assertFalse(m.excluded_nl_merchant("https://" + domain + "/product"))

    def test_tcgsniper_followup_preserves_unconfirmed_merchant_lead(self):
        source = "https://www.tcgsniper.nl/product/357543-disney-lorcana-into-the-inkdark-collector-booster-display"
        excluded = "https://lantredepo.com/products/into-the-inkdark-collector-booster-box"
        allowed = "https://example.com/products/into-the-inkdark-collector-booster-box"
        comparator = m.ShopPage()
        comparator.feed('<a href="' + excluded + '">Offer</a><a href="' + allowed + '">Offer</a>')
        product = m.ShopPage()
        product.feed('<title>Into the Inkdark Collector Booster Box</title><h1>Into the Inkdark Collector Booster Box</h1><p>12 Collector Boosters English</p>')
        diagnostics = {}
        with patch.object(m, "safe_read_url", side_effect=lambda url: url), patch.object(m, "read_page", side_effect=[(source, comparator), (allowed, product)]) as read:
            leads = m.follow_comparator_leads(
                [{"domein": "lantredepo.com"}, {"domein": "example.com"}],
                [{"source_url": source, "kandidaat_urls": [source]}], diagnostics)
        self.assertEqual([x.args[0] for x in read.call_args_list], [source, allowed])
        self.assertEqual(diagnostics[source]["nl_shipping_excluded"], 1)
        self.assertEqual(len(leads), 1)
        self.assertEqual(leads[0]["url"], allowed)
        self.assertEqual(leads[0]["evidence_class"], "discovery_only")
        self.assertFalse(leads[0]["onafhankelijk_bevestigd"])


class EmbeddedComparatorRegressionTests(unittest.TestCase):
    def test_explicit_merchant_target_and_rejections(self):
        from urllib.parse import urlencode
        source = "https://restockhero.eu/product"
        target = "https://example.com/products/into-the-inkdark-collector-booster-box"
        known = {"example.com", "lantredepo.com"}
        def link(value):
            return source + "?" + urlencode({"url": value})
        self.assertEqual(m.comparator_embedded_merchant(link(target), source, known), target)
        for value in (target.replace("example.com", "evil.com"),
                      target.replace("example.com", "lantredepo.com"),
                      target.replace("example.com", "example.com.evil.com"),
                      target.replace("https:", "http:"),
                      target.replace("example.com", "user@example.com"),
                      target.replace("example.com", "example.com:8443"),
                      "https://example.com/cart"):
            self.assertIsNone(m.comparator_embedded_merchant(link(value), source, known), value)
        self.assertIsNone(m.comparator_embedded_merchant(link(target).replace("restockhero.eu", "evil.com"), source, known))

    def test_ambiguous_embedded_targets_rejected(self):
        from urllib.parse import urlencode
        source = "https://restockhero.eu/product"
        a = "https://example.com/products/into-the-inkdark-collector-booster-box"
        b = a.replace("example.com", "other.com")
        link = source + "?" + urlencode({"url": a, "target": b})
        self.assertIsNone(m.comparator_embedded_merchant(link, source, {"example.com", "other.com"}))


class RenderedEmbeddedComparatorRegressionTests(unittest.TestCase):
    def test_rendered_tracking_link_reaches_known_merchant(self):
        from urllib.parse import urlencode
        source = "https://restockhero.eu/product"
        target = "https://example.com/products/into-the-inkdark-collector-booster-box"
        tracking = "https://restockhero.eu/go?" + urlencode({"url": target})
        comparator = m.ShopPage()
        product = m.ShopPage()
        product.feed("<title>Into the Inkdark Collector Booster Box</title><h1>Into the Inkdark Collector Booster Box</h1><p>12 Collector Boosters English</p>")
        diagnostics = {}
        with patch.object(m, "safe_read_url", side_effect=lambda url: url), patch.object(m, "read_page", side_effect=[(source, comparator), (target, product)]) as read:
            leads = m.follow_comparator_leads(
                [{"domein": "example.com"}],
                [{"source_url": source, "kandidaat_urls": [source]}],
                diagnostics, rendered_links={source: [tracking]})
        self.assertEqual([x.args[0] for x in read.call_args_list], [source, target])
        self.assertEqual(diagnostics[source]["embedded_merchant_url"], 1)
        self.assertEqual(leads[0]["evidence_class"], "discovery_only")
        self.assertFalse(leads[0]["onafhankelijk_bevestigd"])


class RestockHeroOfferTests(unittest.TestCase):
    def test_public_offer_tracking_query_is_stripped_and_plain_target_is_validated(self):
        from email.message import Message
        from io import BytesIO

        source = "https://restockhero.eu/product"
        endpoint = "https://restockhero.eu/api/go/offer/12345678-1234-1234-1234-123456789abc"
        target = "https://example.com/products/into-the-inkdark-collector-booster-box"
        headers = Message()
        headers["Content-Type"] = "text/plain; charset=utf-8"
        response = BytesIO(target.encode())
        response.headers = headers
        with patch.object(m, "build_opener") as opener:
            opener.return_value.open.return_value = response
            result = m.restockhero_offer_target(endpoint + "?utm_source=seo&plain=1", source, {"example.com"})
            self.assertEqual(result, target)
            self.assertEqual(opener.return_value.open.call_args.args[0].full_url, endpoint + "?plain=1")
        with patch.object(m, "build_opener") as opener:
            self.assertIsNone(m.restockhero_offer_target(endpoint + "?plain=1&target=invalid", source, {"example.com"}))
            opener.assert_not_called()

    def test_redirect_allowlist_and_no_follow(self):
        from urllib.error import HTTPError
        from email.message import Message
        source = "https://restockhero.eu/product"
        link = "https://restockhero.eu/api/go/offer/12345678-1234-1234-1234-123456789abc?plain=1"
        target = "https://example.com/products/into-the-inkdark-collector-booster-box"
        known = {"example.com", "lantredepo.com"}
        for dest, expected in [(target, target), (target.replace("example.com", "evil.com"), None), (target.replace("example.com", "lantredepo.com"), None), (target.replace("https:", "http:"), None), (target.replace("example.com", "example.com:8443"), None), ("https://example.com/cart", None)]:
            with self.subTest(dest=dest), patch.object(m, "build_opener") as opener:
                headers = Message()
                headers["Location"] = dest
                opener.return_value.open.side_effect = HTTPError(link, 302, "redirect", headers, None)
                self.assertEqual(m.restockhero_offer_target(link, source, known), expected)
                self.assertIsInstance(opener.call_args.args[0], m.NoOfferRedirect)
                opener.return_value.open.assert_called_once()
        with patch.object(m, "build_opener") as opener:
            self.assertIsNone(m.restockhero_offer_target(link.replace("restockhero.eu", "evil.com"), source, known))
            opener.assert_not_called()
        with patch.object(m, "build_opener") as opener:
            opener.return_value.open.side_effect = TimeoutError()
            self.assertIsNone(m.restockhero_offer_target(link, source, known))

    def test_offer_attempt_budget(self):
        source = "https://restockhero.eu/product"
        page = m.ShopPage()
        for i in range(5):
            page.feed('<a href="https://restockhero.eu/api/go/offer/12345678-1234-1234-1234-%012d?plain=1">offer</a>' % i)
        with patch.object(m, "safe_read_url", side_effect=lambda url: url), patch.object(m, "read_page", return_value=(source, page)), patch.object(m, "restockhero_offer_target", return_value=None) as resolve:
            m.follow_comparator_leads([{"domein":"example.com"}], [{"source_url":source,"kandidaat_urls":[source]}])
            self.assertEqual(resolve.call_count, 3)


class PublicMerchantHintTests(unittest.TestCase):
    def test_public_name_routes_to_known_merchant_without_stock_promotion(self):
        source = "https://www.tcgsniper.nl/product/inkdark-collector-booster-display"
        route = "https://dracoon.nl/product/disney-lorcana-into-the-inkdark-collector-booster-display-engels/"
        comparator = m.ShopPage()
        comparator.feed("<p>Historical price: Dracoon</p>")
        product = m.ShopPage()
        product.feed("<h1>Into the Inkdark Collector Booster Box English</h1><p>12 Collector Boosters English</p>")
        stores = [{"winkel":"Dracoon","domein":"dracoon.nl","url":route,"fallback":[]}]
        with patch.object(m, "read_page", side_effect=[(source, comparator),(route, product)]) as read:
            leads = m.follow_comparator_leads(stores,[{"url":source,"kandidaat_urls":[source]}])
        self.assertEqual([x.args[0] for x in read.call_args_list],[source,route])
        self.assertEqual(leads[0]["kandidaat_urls"],[route])
        self.assertFalse(leads[0]["merchant_confirmation"])
        self.assertTrue(leads[0]["reference_only"])

    def test_positive_tcg_sniper_report_with_no_links_checks_dracoon_waitlist(self):
        source = "https://www.tcgsniper.nl/product/inkdark-collector-booster-display"
        route = "https://dracoon.nl/product/disney-lorcana-into-the-inkdark-collector-booster-display-engels/"
        comparator = m.ShopPage()
        comparator.feed("<title>Into the Inkdark Collector Booster Display</title>"
                        "<p>Bij 1 winkel op voorraad. Laagste in 90 dagen bij Dracoon.</p>")
        product = m.ShopPage()
        product.feed("<h1>Into the Inkdark Collector Booster Display Engels</h1>"
                     "<p>12 Collector Boosters English. Dit product is aangekondigd en nog niet te bestellen.</p>")
        store = {"id": 34, "land": "NL", "winkel": "Dracoon", "domein": "dracoon.nl", "url": route, "fallback": []}
        with patch.object(m.Path, "read_text", return_value=m.json.dumps({"sources": [{"url": source}]})):
            with patch.object(m, "read_page", side_effect=lambda url: (url, {source: comparator, route: product}[url])) as read:
                discovery = m.scan_discovery_sources()
                leads = m.follow_comparator_leads([store], discovery)
                result = m.inspect_store(store)
        self.assertEqual([call.args[0] for call in read.call_args_list], [source, route, route])
        self.assertEqual(discovery[0]["kandidaat_urls"], [])
        self.assertEqual(leads[0]["source_url"], source)
        self.assertEqual(result["status"], "binnenkort")
        self.assertFalse(result["actieve_bestelknop"])
        self.assertFalse(leads[0]["merchant_confirmation"])

    def test_restockhero_offer_is_excluded_before_merchant_read(self):
        source = "https://restockhero.eu/en/price-comparison/disney-lorcana/into-the-inkdark-collector-booster-box-922981"
        link = "https://restockhero.eu/api/go/offer/12345678-1234-1234-1234-123456789abc?plain=1"
        target = "https://lantredepo.com/precommande-disney-lorcana-display-de-12-boosters-collector-into-the-inkdark-en/"
        self.assertTrue(m.candidate_route(target))
        row = {"url": source, "productidentiteit": True, "nader_verifieren": True,
               "openbare_winkelverwijzingen": [link], "openbare_winkeltekst": "L'Antre de Po in stock"}
        diagnostics = {}
        with patch.object(m, "restockhero_offer_target", return_value=target), patch.object(m, "read_page") as read:
            leads = m.follow_comparator_leads([], [row], diagnostics)
        self.assertEqual(leads, [])
        read.assert_not_called()
        self.assertEqual(diagnostics[source]["nl_shipping_excluded"], 1)

    def test_comparator_sources_share_variant_route_without_referral_duplicates(self):
        source = "https://restockhero.eu/product"
        other = "https://tcgsniper.nl/product"
        route = "https://shop.example.com/into-the-inkdark-collector-booster-box?variant=12"
        store = {"winkel": "Fixture", "domein": "shop.example.com", "url": route}
        product = m.ShopPage()
        product.feed("<h1>Into the Inkdark Collector Booster Box English</h1><p>12 Collector Boosters</p>")
        discovery = [
            {"url": url, "productidentiteit": True, "nader_verifieren": True,
             "openbare_winkelverwijzingen": [route + "&utm_source=" + m.host(url)],
             "openbare_winkeltekst": ""}
            for url in (source, other)
        ]
        with patch.object(m, "read_page", return_value=(route, product)) as read:
            leads = m.follow_comparator_leads([store], discovery)
        read.assert_called_once_with(route)
        self.assertEqual(len(leads), 1)
        self.assertEqual(leads[0]["source_urls"], [source, other])

    def test_outpost_tries_original_route_if_exact_alias_fails(self):
        original = "https://web.outpost.be/nl/lorcana/sets/into-the-inkdark"
        exact = m.OUTPOST_BRUSSELS_COLLECTOR_ROUTE
        store = {"id": 273, "land": "BE", "winkel": "Outpost Brussels", "domein": "web.outpost.be",
                 "url": exact, "fallback": [original], "platform_checked": True}
        with patch.object(m, "read_page", side_effect=[OSError("unavailable"), (original, m.ShopPage())]) as read:
            with patch.object(m, "search_fallback", side_effect=lambda store, row: row):
                result = m.inspect_store(store)
        self.assertEqual([call.args[0] for call in read.call_args_list], [exact, original])
        self.assertTrue(result["eigen_site"])
