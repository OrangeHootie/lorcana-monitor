from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError
import vercel_fallback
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

    def test_comicasa_catalog_candidate_is_checked_on_the_product_page(self):
        store = next(row for row in m.make_stores() if row["id"] == 4)
        candidate = "https://www.comicasa.nl/inkdark-collector-booster-box/p/123"
        detail = m.ShopPage()
        detail.feed("<title>Into the Inkdark Collector Booster Box Engels</title>"
                    "<p>12 Collector Boosters. Coming soon.</p>")

        def read(url):
            return url, detail if url == candidate else m.ShopPage()

        with patch.object(m, "comicasa_routes", return_value=[candidate]), \
                patch.object(m, "read_page", side_effect=read) as pages:
            result = m.inspect_store(store)

        pages.assert_any_call(candidate)
        self.assertEqual(result["url"], candidate)
        self.assertEqual(result["status"], "binnenkort")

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
        opener=MagicMock()
        opener.open.side_effect=responses
        with patch.object(m,"build_opener",return_value=opener):
            self.assertEqual(m.platform_routes({"domein":"example.com"}),(["https://example.com/products/inkdark","https://example.com/display"],[]))
    def test_platform_stock_signal(self):
        from unittest.mock import patch, MagicMock
        import json
        items=[{"name":"Into the Inkdark Collector Display","permalink":"https://example.com/display","description":"12 Collector Boosters English","is_in_stock":True,"is_purchasable":True},{"name":"Into the Inkdark Collector Display","permalink":"https://example.com/other","description":"12 Collector Boosters German","is_in_stock":True}]
        responses=[]
        for data in [{"resources":{"results":{"products":[]}}},items]:
            response=MagicMock()
            response.__enter__.return_value=response
            response.geturl.return_value="https://example.com/"
            response.read.return_value=json.dumps(data).encode()
            responses.append(response)
        opener=MagicMock()
        opener.open.side_effect=responses
        with patch.object(m,"build_opener",return_value=opener):
            routes,evidence=m.platform_routes({"domein":"example.com"})
        self.assertEqual(len(routes),2)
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
    def test_confidence_extended(self):
        self.assertEqual(m.confidence_level({"status":"niet_gevonden"}),1)
        self.assertEqual(m.confidence_level({"status":"kans_open","actieve_bestelknop":True,"verzending_nederland_bevestigd":True,"onafhankelijk_bevestigd":True,"prijs":400}),5)
    def test_sitemap_discovery(self):
        from unittest.mock import patch, MagicMock
        response=MagicMock()
        response.__enter__.return_value=response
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
                patch.object(m, "sitemap_routes", return_value=[]), \
                patch.object(m, "search_fallback", side_effect=lambda store, result: result):
            result = m.inspect_store(store | {"fallback": [catalog]})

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
        rows = [dict(base, winkel_id=str(i), winkel=status, fysieke_lgs_status=status) for i,status in enumerate(("ja","nee","ongeverifieerd"),1)]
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
        fixture = patch.object(m.Path, "read_text", return_value='{"sources":[{"url":"https://example.com/","type":"category"}]}')
        fixture.start()
        self.addCleanup(fixture.stop)

    def test_comparator_is_not_confirmed_stock(self):
        from unittest.mock import patch
        page=m.ShopPage()
        page.feed('<title>Into the Inkdark Collector Booster Box</title><a href="https://example.com/into-the-inkdark-collector-booster-box">Offer</a>')
        with patch.object(m,"read_page",return_value=("https://example.com/",page)):
            rows=m.scan_discovery_sources()
        self.assertEqual(len(rows), 1)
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
            self.assertTrue(all(r.get("nader_verifieren") for r in rows))

    def test_discovery_failure_isolated(self):
        from unittest.mock import patch
        with patch.object(m,"read_page",side_effect=TimeoutError):
            rows=m.scan_discovery_sources()
        self.assertEqual(len(rows), 1)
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
        from unittest.mock import patch
        url="https://cardcosmos.de/en-eu/products/disney-lorcana-into-the-inklands-collector-booster-box-english"
        store=dict(id=9,winkel="CardCosmos",land="DE",domein="cardcosmos.de",url=url,fallback=[],platform_checked=True)
        for title,body,expected in [("Into the Inkdark Collector Booster Box","12 Collector Boosters English","kans_onvolledig"),("Into the Inklands Collector Booster Box","12 Collector Boosters English","onbekend"),("Into the Inkdark Collector Booster Box","12 Collector Boosters German","onbekend"),("Into the Inkdark Collector Booster Box","24 Collector Boosters English","onbekend")]:
            page=m.ShopPage()
            page.feed("<title>"+title+"</title><body>"+body+"</body>")
            with patch.object(m,"read_page",return_value=(url,page)), patch.object(m,"offers_for",return_value=[{"availability":"https://schema.org/InStock"}]), patch.object(m,"search_fallback",side_effect=lambda s,r:r):
                self.assertEqual(m.inspect_store(store)["status"],expected)

class ToysplanetsRouteTests(unittest.TestCase):
    def test_exact_display_requires_english_twelve_packs(self):
        url = m.TOYSPLANETS_COLLECTOR_ROUTE
        store = dict(id=243, winkel="Dragon Comics", land="BE", domein="toysplanets.be",
                     url=url, fallback=[], platform_checked=True)
        title = "Disney Lorcana TCG Chapitre 15 Entrez en Encresombre Collector Booster Display (12)"
        self.assertTrue(m.candidate_route(url))
        for description, expected in (
            ("Épuisé. En version anglaise contient 12 Boosters.", "uitverkocht"),
            ("Épuisé. En version française contient 12 Boosters.", "onbekend"),
            ("Épuisé. En version anglaise contient 24 Boosters.", "onbekend"),
        ):
            with self.subTest(description=description):
                page = m.ShopPage()
                page.feed(f"<h1>{title}</h1><p>{description}</p>")
                with patch.object(m, "read_page", return_value=(url, page)), \
                        patch.object(m, "search_fallback", side_effect=lambda shop, row: row), \
                        patch.dict("os.environ", {"ENABLE_PRIORITY_TINYFISH": "0"}):
                    result = m.inspect_store(store)
                self.assertEqual(result["status"], expected)
                self.assertFalse(result.get("actieve_bestelknop"))

    def test_open_label_without_checkout_proof_is_only_a_lead(self):
        url = m.TOYSPLANETS_COLLECTOR_ROUTE
        title = "Disney Lorcana Entrez en Encresombre Collector Booster Display (12)"
        text = "Version anglaise, contient 12 Boosters. Précommander"
        store = {"domein": "toysplanets.be"}
        result = m.apply_fetch(store, {}, [{"url": url, "title": title, "text": text}])
        self.assertEqual(result["status"], "kans_onvolledig")
        self.assertFalse(result.get("verzending_nederland_bevestigd"))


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
                        row = m.apply_shipping(m.inspect_store(store), store.get("verzendclassificatie"))
                    fetched = m.apply_fetch(store, {"status": "onbekend"}, [{"url": url, "title": heading, "text": body}])
                    self.assertEqual(fetched["status"], expected)
                    self.assertEqual(row["status"], expected)
                    self.assertFalse(row.get("onafhankelijk_bevestigd"))
                    self.assertFalse(row.get("verzending_nederland_bevestigd"))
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
        self.assertLess(m.store_priority(dict(base,championship_gehouden_datum="2026-09-19")),m.store_priority(base))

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
            page.feed(f"<title>{title}</title><h1>{title}</h1><p>12 Collector Boosters</p>")
            if waitlist:
                page.feed("<button>Join waiting list</button>")
            else:
                page.feed('<button>Pre-order now</button><script type="application/ld+json">'
                          + json.dumps(offer) + "</script>")
            with patch.object(m, "read_page", return_value=(self.url, page)):
                row = m.inspect_store(store)
            if not waitlist:
                row["actieve_bestelknop"] = True
            m.apply_shipping(row, store["verzendclassificatie"])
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
        self.assertEqual(candidate["prijs"], "349.99")
        self.assertTrue(candidate["actieve_bestelknop"])
        self.assertIsNot(candidate.get("onafhankelijk_bevestigd"), True)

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


class ProtectedVercelDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.sources = json.loads(Path("vercel-discovery/sources.json").read_text())

    def test_scanner_uses_one_protected_discovery_request(self):
        now = datetime.now(timezone.utc)
        stamp = (now - timedelta(seconds=1)).isoformat()
        payload = {"source": "vercel-discovery", "checked_at": stamp, "results": [
            {"url": url, "checked_at": stamp, "status": "reached" if i < 11 else 403,
             "candidates": []} for i, url in enumerate(self.sources)
        ]}
        opener = Mock()
        opener.open.return_value = BytesIO(json.dumps(payload).encode())
        env = {
            "ENABLE_VERCEL_DISCOVERY": "1",
            "VERCEL_FALLBACK_URL": vercel_fallback.URL,
            "VERCEL_AUTOMATION_BYPASS_SECRET": "offline-fixture",
        }
        with patch.dict("os.environ", env, clear=True), patch("urllib.request.build_opener", return_value=opener):
            imported = m.configured_vercel_discovery(now - timedelta(seconds=5))
        opener.open.assert_called_once()
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, vercel_fallback.URL.removesuffix("/check") + "/discover")
        self.assertEqual(request.get_header("X-vercel-protection-bypass"), "offline-fixture")
        self.assertEqual((imported["expected"], imported["reported"], imported["reached"]), (13, 13, 11))

    def test_discovery_errors_or_missing_configuration_leave_no_leads(self):
        env = {"ENABLE_VERCEL_DISCOVERY": "1", "VERCEL_FALLBACK_URL": vercel_fallback.URL,
               "VERCEL_AUTOMATION_BYPASS_SECRET": "offline-fixture"}
        opener = Mock()
        opener.open.side_effect = HTTPError(vercel_fallback.URL, 403, "offline fixture", None, None)
        with patch.dict("os.environ", env, clear=True), patch("urllib.request.build_opener", return_value=opener):
            self.assertEqual(m.configured_vercel_discovery(datetime.now(timezone.utc)),
                             {"status": "http_error", "http": 403, "sources": []})
            opener.open.assert_called_once()
        with patch.dict("os.environ", env | {"VERCEL_FALLBACK_URL": "https://example.org/api/check"}, clear=True):
            self.assertEqual(vercel_fallback.check_discovery(), {"status": "configuration_missing"})
        with patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(m.configured_vercel_discovery(datetime.now(timezone.utc)))

    def test_import_rejects_action_fragment_and_feed_links(self):
        now = datetime.now(timezone.utc)
        stamp = now.isoformat()
        row = {"url": next(url for url in self.sources if "keepseven.de" in url),
               "checked_at": stamp, "status": "reached"}
        payload = {"source": "vercel-discovery", "checked_at": stamp, "results": [row]}
        box = "https://keepseven.de/products/into-the-inkdark-collector-booster-box-en"
        row["candidates"] = [box, box + "?add-to-cart=1", box + "#details", box + "/feed/"]
        result = next(item for item in m.parse_vercel_discovery(payload, now)["sources"] if item["url"] == row["url"])
        self.assertEqual(result["kandidaat_urls"], [box])


class MainMerchantExclusionTests(unittest.TestCase):
    def test_lantre_shipping_exclusion_is_merchant_specific(self):
        import monitor
        for domain in ("lantredepo.fr", "lantredepo.com", "www.lantredepo.be"):
            self.assertTrue(monitor.excluded_nl_merchant("https://" + domain + "/products/collector"))
        for domain in ("restockhero.eu", "lantredepo.com.example.org", "example.org"):
            self.assertFalse(monitor.excluded_nl_merchant("https://" + domain + "/products/collector"))


class MainOutpostRouteTests(unittest.TestCase):
    def test_outpost_preserves_original_domain_and_routes(self):
        row = dict(winkel_id="273", winkel="Outpost Brussels", land="BE", domein="web.outpost.be", zoekroute_product="", productcontrole_url="", zoekroute_webshop="https://web.outpost.be/nl/lorcana/sealed", zoekroute_sitemap="")
        with patch.object(m, "read_csv", side_effect=[[], [row]]), patch.object(m, "load_route_cache", return_value={}):
            store = list(m.make_stores())[0]
        self.assertEqual(store["domein"], "web.outpost.be")
        self.assertEqual(store["url"], "https://outpostbrussels.be/products/lorcana-into-the-inkdark-collector-booster-display-12-packs-en")
        self.assertIn(row["zoekroute_webshop"], store["fallback"])


class MainTCGSniperTests(unittest.TestCase):
    def test_tcgsniper_signal_is_unconfirmed(self):
        import json
        from types import SimpleNamespace
        source = "https://www.tcgsniper.nl/product/357543-disney-lorcana-into-the-inkdark-collector-booster-display"
        page = SimpleNamespace(title="Into the Inkdark Collector Booster Display", links=[])
        with patch.object(m.Path, "read_text", return_value=json.dumps({"sources":[{"url":source,"type":"independent_comparator"}]})), patch.object(m, "read_page", return_value=(source,page)), patch.object(m, "offers_for", return_value=[{"availability":"https://schema.org/InStock"}]):
            result = m.scan_discovery_sources()[0]
        self.assertTrue(result["nader_verifieren"])
        self.assertTrue(result["reference_only"])
        self.assertEqual(result["evidence_class"], "discovery_only")
        self.assertFalse(result["merchant_confirmation"])
