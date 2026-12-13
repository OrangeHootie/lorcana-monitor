import csv
import json
import unittest
from pathlib import Path
from organized_play import link_evidence, championship_score

class CoverageTests(unittest.TestCase):
    def test_exact_baseline_and_offline_score(self):
        with open("lorcana_winkeldatabase.csv", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        ids = [0,1,2,3,4,5,6,7,8,9,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47,48,49,50,51,52,53,54,55,56,57,58,59,60,61,62,63,64,65,66,67,68,69,70,71,72,73,74,75,76,77,82,83,84,85,86,87,88,89,90,91,92,93,94,95,96,97,98,99,100,101,102,103,104,106,107,108,109,110,111,112,113,114,115,118,119,120,121,122,123,124,126,127,128,129,130,131,134,135,136,137,138,139,140,141,142,143,144,145,146,147,148,149,150,151,152,153,154,155,156,157,158,159,160,161,162,163,164,165,166,168,170,171,172,173,174,175,176,177,178,179,180,181,182,183,184,200,201,202,203,204,205,206,207,208,209,210,211,212,213,214,215,216,217,218,219,220,221,222,223,224,225,226,227,228,229,230,231,232,233,234,235,236,237,238,239,240,241,242,243,244,245,246,247,248,249,250,251,252,253,254,255,256,257,258,259,260,261,262,263,264,265,266,267,268,269,270,271,272,273,274,275,276,277,278,279,280,281,282,283,284,285,286,287,288,289,290,291,292,293,294,295,296,297,298,299,300,301,302,303,304,305,306,307,308,309,310,311,312,313,314,315]
        p0 = [0,1,2,4,5,9,14,16,17,19,20,21,23,25,26,27,29,32,33,36,37,39,40,42,43,52,68,69,72,73,74,77,93,121,141,148,153,154,158,180,181,212,216,226,227,228,229,230,234,236,238,239,241,242,243,244,245,246,247]
        evidence = json.loads(Path("organized_play_evidence.json").read_text())["stores"]
        linked, unresolved = link_evidence(rows, evidence)
        self.assertEqual(sorted(int(r["winkel_id"]) for r in linked), ids)
        self.assertEqual(sorted(int(r["winkel_id"]) for r in linked if r["controleprioriteit"] == "P0"), p0)
        self.assertEqual(rows, [{k:v for k,v in r.items() if k != "organized_play_evidence"} for r in linked])
        before, after = [15 * bool(r.get("championship_gehouden_datum")) for r in rows], [championship_score(r) for r in linked]
        print("OFFLINE_COVERAGE", len(ids), len(p0), "score_changed", sum(a != b for a,b in zip(before,after)), "old_total", sum(before), "new_total", sum(after), "unresolved", len(unresolved))
        self.assertTrue(all(score in (0, 5, 15) for score in after))
        verified_ids = {
            e["database_id"] for e in evidence if e.get("held_result_verified") is True
        }
        self.assertEqual({int(row["winkel_id"]) for row, score in zip(linked, after) if score == 15}, verified_ids)

    def test_persistent_unresolved(self):
        import tempfile
        from organized_play import write_unresolved
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "unresolved.json"
            write_unresolved(path, [{"event_id": "123"}])
            self.assertEqual(json.loads(path.read_text())["records"], [{"event_id": "123"}])
            write_unresolved(path, [])
            self.assertEqual(json.loads(path.read_text())["records"], [])

    def test_snapshot_failure_preserves_previous(self):
        import tempfile
        from unittest.mock import patch
        from organized_play import write_unresolved
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "snapshot.json"
            write_unresolved(path, [{"old": True}])
            with patch("os.replace", side_effect=OSError("interrupted")):
                with self.assertRaises(OSError):
                    write_unresolved(path, [{"new": True}])
            self.assertEqual(json.loads(path.read_text())["records"], [{"old": True}])
            self.assertEqual(list(Path(d).iterdir()), [path])

    def test_scan_order(self):
        import monitor
        stores = list(monitor.make_stores())
        old = sorted(stores, key=lambda s: (s.get("prioriteit") != "P0", -(monitor.allocation_score(s) - championship_score(s) + 15 * bool(s.get("championship_gehouden_datum")))))
        new = sorted(stores, key=monitor.store_priority)
        self.assertEqual(sorted(s["id"] for s in old), sorted(s["id"] for s in new))
        p0 = sum(s["prioriteit"] == "P0" for s in new)
        self.assertTrue(all(s["prioriteit"] == "P0" for s in new[:p0]))

        groups = list(monitor.group_webshops(new).values())
        p0_group_count = sum(any(s["prioriteit"] == "P0" for s in group) for group in groups)
        self.assertTrue(all(group[0]["prioriteit"] == "P0" for group in groups[:p0_group_count]))
        self.assertTrue(all(group[0]["prioriteit"] != "P0" for group in groups[p0_group_count:]))
        by_id = {store["id"]: store for store in new}
        for store_id, domain in [(248, "retrogamecollector.be"), (249, "shop.magicvortex.be")]:
            self.assertEqual(by_id[store_id]["prioriteit"], "verificatie")
            self.assertEqual(by_id[store_id]["domein"], domain)
            self.assertTrue(by_id[store_id]["url"])
        print("ORDER_METRIC", len(new), p0, "changed_positions", sum(a["id"] != b["id"] for a,b in zip(old,new)))

    def test_platform_parallel_and_false_positives(self):
        import monitor
        import threading
        from unittest.mock import patch
        barrier = threading.Barrier(2)
        class Response:
            def __init__(self, url): self.url = url
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def geturl(self): return self.url
            def read(self, size):
                barrier.wait(timeout=2)
                data = [{"name":"Unrelated booster", "permalink":"https://example.org/wrong", "is_purchasable":True, "is_in_stock":True}]
                if "suggest.json" in self.url:
                    data = {"resources":{"results":{"products":data}}}
                return json.dumps(data).encode()
        class Opener:
            def open(self, request, timeout): return Response(request.full_url)
        with patch.object(monitor, "build_opener", return_value=Opener()):
            self.assertEqual(monitor.platform_routes({"domein":"example.org"}), ([], []))
        self.assertEqual(barrier.n_waiting, 0)
        self.assertFalse(barrier.broken)

    def test_explicit_exclusion(self):
        import monitor
        rows = monitor.read_csv(monitor.DATABASE)
        stores = list(monitor.make_stores())
        missing = {int(r["winkel_id"]): r for r in rows if int(r["winkel_id"]) not in {s["id"] for s in stores}}
        self.assertEqual(set(missing), {11, 313, 314})
        self.assertEqual(missing[313]["land"], "LU")
        self.assertFalse(missing[313]["domein"])
        self.assertEqual(missing[11]["winkel"], "Brothers in Cards")
        self.assertEqual(missing[11]["controleprioriteit"], "uitgesloten")
        self.assertEqual(sum(s["prioriteit"] == "P0" for s in stores), 59)

    def test_hard_process_crash_restart(self):
        import subprocess
        import sys
        import tempfile
        from organized_play import write_unresolved
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "snapshot.json"
            write_unresolved(path, [{"old": True}])
            code = "import os,sys,signal; from organized_play import write_unresolved; os.replace=lambda *a: os.kill(os.getpid(),signal.SIGKILL); write_unresolved(sys.argv[1],[{'new':True}])"
            child = subprocess.run([sys.executable, "-c", code, str(path)])
            self.assertEqual(child.returncode, -9)
            self.assertEqual(json.loads(path.read_text())["records"], [{"old": True}])
            subprocess.run([sys.executable, "-c", "import sys; from organized_play import write_unresolved; write_unresolved(sys.argv[1],[{'new':True}])", str(path)], check=True)
            self.assertEqual(json.loads(path.read_text())["records"], [{"new": True}])

    def test_platform_latency_fixture(self):
        import monitor
        import time
        from unittest.mock import patch
        from concurrent.futures import ThreadPoolExecutor
        class Response:
            def __init__(self, url): self.url = url
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def geturl(self): return self.url
            def read(self, size):
                time.sleep(0.15)
                items = [{"name":"Disney Lorcana Into the Inkdark Collector Booster Box English 12 Collector Boosters", "permalink":"https://example.org/into-the-inkdark-collector-booster-box", "is_purchasable":True, "is_in_stock":True}, {"name":"Unrelated booster","permalink":"https://example.org/wrong","is_purchasable":True,"is_in_stock":True}]
                return json.dumps({"resources":{"results":{"products":[]}}} if "suggest.json" in self.url else items).encode()
        class Opener:
            def open(self, request, timeout): return Response(request.full_url)
        class Sequential:
            def __init__(self, **kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def map(self, fn, items): return map(fn, items)
        with patch.object(monitor, "build_opener", return_value=Opener()):
            with patch.object(monitor, "ThreadPoolExecutor", Sequential):
                t = time.monotonic()
                old = monitor.platform_routes({"domein":"example.org"})
                sequential = time.monotonic()-t
            t = time.monotonic()
            new = monitor.platform_routes({"domein":"example.org"})
            parallel = time.monotonic()-t
        self.assertEqual(old, new)
        self.assertEqual(len(new[0]), 1)
        self.assertEqual(len(new[1]), 1)
        self.assertEqual(new[1][0]["status"], "kans_onvolledig")
        print("API_BENCHMARK", round(sequential,3), round(parallel,3), "positive",len(new[1]),"false_positive",0)

    def test_sitemap_budget_and_domain(self):
        import monitor
        import threading
        from unittest.mock import patch
        calls = []
        lock = threading.Lock()
        class Response:
            def __init__(self,url): self.url=url
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def geturl(self): return self.url
            def read(self,size):
                return ("<urlset><url><loc>https://evil.org/into-the-inkdark-collector-booster-box</loc></url><url><loc>https://example.org/into-the-inkdark-collector-booster-box</loc></url>" + "".join("<url><loc>https://example.org/product-sitemap-%s.xml</loc></url>" % i for i in range(10))+"</urlset>").encode()
        class Opener:
            def open(self,request,timeout):
                with lock: calls.append(request.full_url)
                return Response(request.full_url)
        with patch.object(monitor,"build_opener",return_value=Opener()):
            self.assertEqual(monitor.sitemap_routes("example.org"),["https://example.org/into-the-inkdark-collector-booster-box"])
        self.assertEqual(len(calls),5)
        self.assertEqual(len(set(calls)),5)

    def test_sitemap_latency(self):
        import monitor, time
        from unittest.mock import patch
        class Response:
            def __init__(self,url): self.url=url
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def geturl(self): return self.url
            def read(self,size):
                time.sleep(.15)
                return b"<urlset><url><loc>https://example.org/into-the-inkdark-collector-booster-box</loc></url></urlset>"
        class Opener:
            def open(self,request,timeout): return Response(request.full_url)
        class Sequential:
            def __init__(self,**kwargs): pass
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def map(self,fn,items): return map(fn,items)
        with patch.object(monitor,"build_opener",return_value=Opener()):
            with patch.object(monitor,"ThreadPoolExecutor",Sequential):
                t=time.monotonic(); old=monitor.sitemap_routes("example.org"); a=time.monotonic()-t
            t=time.monotonic(); new=monitor.sitemap_routes("example.org"); b=time.monotonic()-t
        self.assertEqual(old,new)
        self.assertEqual(len(new),1)
        print("SITEMAP_BENCHMARK",round(a,3),round(b,3))

    def test_negative_api_variants(self):
        import monitor
        from unittest.mock import patch
        titles=["Into the Inkdark Collector Booster Box German 12 Collector Boosters","Into the Inkdark single Collector Booster English","Into the Inkdark Booster Box English 24 boosters"]
        class Response:
            def __init__(self,url): self.url=url
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def geturl(self): return self.url
            def read(self,size):
                items=[{"name":t,"permalink":"https://example.org/product/"+str(i),"is_purchasable":True,"is_in_stock":True} for i,t in enumerate(titles)]
                return json.dumps({"resources":{"results":{"products":[]}}} if "suggest.json" in self.url else items).encode()
        class Opener:
            def open(self,request,timeout): return Response(request.full_url)
        with patch.object(monitor,"build_opener",return_value=Opener()):
            self.assertEqual(monitor.platform_routes({"domein":"example.org"})[1],[])

    def test_p2_isolation(self):
        import monitor
        primary=list(monitor.make_stores())
        secondary=list(monitor.make_stores(online_only=True))
        self.assertEqual(len(primary),285)
        self.assertEqual({s["id"] for s in primary if s["land"] == "LU"}, {311, 312})
        self.assertEqual(sum(s["prioriteit"]=="P0" for s in primary),59)
        self.assertEqual([s["id"] for s in secondary],[11])
        self.assertTrue(all(s["prioriteit"]=="P2" for s in secondary))
        self.assertFalse({s["id"] for s in primary}&{s["id"] for s in secondary})

    def test_p2_execution(self):
        import monitor, tempfile
        from unittest.mock import patch
        before=list(monitor.make_stores())
        with tempfile.TemporaryDirectory() as d:
            with patch.object(monitor,"inspect_store",return_value={"status":"kans_open","url":"https://example.org/product"}) as inspect, patch.object(monitor,"apply_shipping"), patch("organized_play.write_unresolved") as save:
                result=monitor.scan_online_only()
            self.assertEqual(inspect.call_count,1)
            self.assertEqual(result[0]["id"],11)
            self.assertEqual(result[0]["status"],"kans_onvolledig")
            save.assert_called_once()
        self.assertEqual(before,list(monitor.make_stores()))

    def test_api_ambiguous_availability(self):
        import monitor
        from unittest.mock import patch
        base={"name":"Into the Inkdark Collector Booster Box English 12 Collector Boosters","permalink":"https://example.org/product/target","is_purchasable":True,"is_in_stock":True}
        for change in ({"description":"German and English"},{"description":"join waiting list"},{"is_in_stock":False,"backorders_allowed":True},{"is_on_backorder":True},{"is_purchasable":False}):
            with self.subTest(change=change):
                class Response:
                    def __init__(self,url): self.url=url
                    def __enter__(self): return self
                    def __exit__(self,*args): pass
                    def geturl(self): return self.url
                    def read(self,size):
                        return json.dumps({"resources":{"results":{"products":[]}}} if "suggest.json" in self.url else [base | change]).encode()
                class Opener:
                    def open(self,request,timeout): return Response(request.full_url)
                with patch.object(monitor,"build_opener",return_value=Opener()):
                    routes,signals=monitor.platform_routes({"domein":"example.org"})
                self.assertEqual(len(routes),1)
                self.assertEqual(signals,[])

    def test_p2_http_fixture(self):
        import monitor
        from unittest.mock import patch
        before=list(monitor.make_stores())
        secondary=list(monitor.make_stores(online_only=True))
        self.assertEqual(len(secondary),1)
        class Response:
            def __init__(self,url): self.url=url
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def geturl(self): return self.url
            def read(self,*args): return b'<html><head><title>Into the Inkdark Collector Booster Box</title></head><body>English 12 Collector Boosters join waiting list</body></html>'
            from email.message import Message
            headers=Message()
            headers["Content-Type"]="text/html; charset=utf-8"
        class Opener:
            def open(self,request,timeout=None): return Response(request.full_url)
        with patch.object(monitor,"build_opener",return_value=Opener()), patch.dict("os.environ",{"ENABLE_PRIORITY_TINYFISH":"0"}):
            result=monitor.scan_online_only()
        self.assertEqual(result[0]["id"],11)
        self.assertEqual(result[0]["status"],"binnenkort",result[0])
        self.assertTrue(result[0]["wachtlijst"])
        self.assertEqual(before,list(monitor.make_stores()))
        self.assertEqual(sum(s["prioriteit"]=="P0" for s in before),59)

    def test_real_scanner_snapshot(self):
        import monitor
        path=Path("runs/organized-play-unresolved.json")
        stores=list(monitor.make_stores(snapshot=path))
        self.assertEqual(len(stores),285)
        self.assertTrue(isinstance(json.loads(path.read_text())["records"],list))

    def test_recovered_candidate_and_corrupt_source(self):
        import monitor, tempfile
        from organized_play import write_unresolved
        with tempfile.TemporaryDirectory() as d:
            source=Path(d)/"source.json"
            snapshot=Path(d)/"snapshot.json"
            candidate={"name":"Unmatched fixture","country":"NL","event_date":"2026-09-01","evidence_url":"https://tcg.ravensburgerplay.com/events/999999","official_event_verified":True}
            write_unresolved(snapshot,[candidate])
            source.write_text('{"stores":[]}')
            self.assertEqual(monitor.load_organized_play_rows([],source,snapshot),[])
            records=json.loads(snapshot.read_text())["records"]
            self.assertEqual(len(records),1)
            self.assertFalse(records[0]["official_event_verified"])
            previous=snapshot.read_bytes()
            source.write_text("invalid json")
            self.assertEqual(monitor.load_organized_play_rows([],source,snapshot),[])
            self.assertEqual(snapshot.read_bytes(),previous)

    def test_order_signal_pipeline_readonly(self):
        import monitor, tempfile
        from unittest.mock import patch
        from datetime import datetime, timezone
        store={"id":999,"domein":"example.org"}
        url="https://example.org/products/inkdark-collector-booster-box"
        title="Into the Inkdark Collector Booster Box"
        with tempfile.TemporaryDirectory() as d:
            journal=Path(d)/"signals.jsonl"
            with patch.object(monitor,"SIGNAL_JOURNAL",journal), patch("supabase_storage.persist") as persist:
                for suffix,status,conflict in (("add to cart","kans_onvolledig",False),("add to cart sold out","kans_onvolledig",True),("join waiting list","binnenkort",False)):
                    row=monitor.apply_fetch(store,{"id":999,"status":"onbekend"},[{"url":url,"title":title,"text":"English 12 Collector Boosters "+suffix}])
                    self.assertEqual(row["status"],status)
                    self.assertEqual(bool(row.get("bewijs_conflict")),conflict)
                    monitor.record_signal(row,datetime.now(timezone.utc))
                self.assertEqual(persist.call_count,2)
                self.assertEqual(len(journal.read_text().splitlines()),2)
        for route in ("/cart","/checkout","/basket","/products/x?add-to-cart=1","/products/x?wc-ajax=checkout"):
            with self.subTest(route=route), self.assertRaises(ValueError):
                monitor.safe_read_url("https://example.org"+route)
        self.assertEqual(monitor.safe_read_url(url),url)
        positive={"status":"kans_open","actieve_bestelknop":True,"verzending_nederland_bevestigd":True,"onafhankelijk_bevestigd":True,"prijs":99}
        self.assertEqual(monitor.confidence_level(positive),5)
        self.assertLess(monitor.confidence_level(positive|{"bewijs_conflict":True}),5)
        self.assertEqual(monitor.apply_shipping(positive.copy(),"NL_geen_verzending")["status"],"kans_onvolledig")

    def test_final_positive_gate(self):
        import monitor, tempfile
        from unittest.mock import patch
        from datetime import datetime, timezone
        store={"id":999,"domein":"example.org","fysieke_lgs_status":"ja","verzendclassificatie":"NL_bevestigd"}
        url="https://example.org/products/inkdark-collector-booster-box"
        row=monitor.apply_fetch(store,{"id":999,"status":"onbekend"},[{"url":url,"title":"Into the Inkdark Collector Booster Box","text":"English 12 Collector Boosters add to cart"}])
        row.update(prijs="99.95",valuta="EUR",actieve_bestelknop=True,verzending_nederland_bevestigd=True,onafhankelijk_bevestigd=True,shipping_evidence_url=url,shipping_evidence_scope="product_offer")
        self.assertEqual(monitor.finalize_order_status(row.copy(),store)["status"],"kans_open")
        for key in ("eigen_site","product_title","product_identity_text","prijs","valuta","actieve_bestelknop","verzending_nederland_bevestigd","onafhankelijk_bevestigd","shipping_evidence_url","shipping_evidence_scope"):
            with self.subTest(key=key):
                missing=row.copy()
                del missing[key]
                self.assertEqual(monitor.finalize_order_status(missing,store)["status"],"kans_onvolledig")
        for key in ("bewijs_conflict","wachtlijst","verzendbeperking","shipping_conflict"):
            self.assertEqual(monitor.finalize_order_status(row|{key:True},store)["status"],"kans_onvolledig")
        for key in ("fysieke_lgs_status","verzendclassificatie"):
            self.assertEqual(monitor.finalize_order_status(row.copy(),store|{key:"onbekend"})["status"],"kans_onvolledig")
        for unsupported in ({"shipping_evidence_scope": "store_policy"}, {"shipping_evidence_url": url + "-other"}):
            self.assertEqual(monitor.finalize_order_status(row | unsupported, store)["status"], "kans_onvolledig")
        for price in ("NaN","Infinity","0","-1"):
            self.assertEqual(monitor.finalize_order_status(row|{"prijs":price},store)["status"],"kans_onvolledig")
        with tempfile.TemporaryDirectory() as d:
            journal=Path(d)/"signals.jsonl"
            with patch.object(monitor,"SIGNAL_JOURNAL",journal), patch("supabase_storage.persist"):
                monitor.record_signal(monitor.finalize_order_status(row.copy(),store),datetime.now(timezone.utc))
            self.assertEqual(json.loads(journal.read_text())["status"],"kans_open")

    def test_offer_shipping_evidence(self):
        import monitor
        url = "https://example.org/products/inkdark"
        detail = {"shippingDestination":{"addressCountry":"NL"},"shippingRate":{"currency":"EUR","value":"5.95"}}
        def check(details):
            return monitor.offer_shipping_evidence({"shippingDetails":details},url)
        self.assertTrue(check(detail)["verzending_nederland_bevestigd"])
        self.assertEqual(check(detail)["shipping_evidence_url"],url)
        self.assertEqual(check(detail)["shipping_evidence_scope"],"product_offer")
        for destination in ({}, {"addressCountry":"DE"}):
            self.assertFalse(check(detail|{"shippingDestination":destination})["verzending_nederland_bevestigd"])
        for value in ("NaN","Infinity","-1","invalid",None):
            self.assertFalse(check(detail|{"shippingRate":{"currency":"EUR","value":value}})["verzending_nederland_bevestigd"])
        conflict=check([detail,detail|{"doesNotShip":True}])
        self.assertTrue(conflict["shipping_conflict"])
        self.assertFalse(conflict["verzending_nederland_bevestigd"])
        self.assertFalse(check([])["verzending_nederland_bevestigd"])
        rates=check([detail,detail|{"shippingRate":{"currency":"EUR","value":"6.95"}}])
        self.assertTrue(rates["shipping_conflict"])
        self.assertFalse(rates["verzending_nederland_bevestigd"])

    def test_http_browser_journal_pipeline(self):
        import monitor, tempfile, types, sys
        from unittest.mock import patch, MagicMock
        from email.message import Message
        from datetime import datetime, timezone
        url="https://example.org/products/into-the-inkdark-collector-booster-box"
        title="Into the Inkdark Collector Booster Box"
        body="English 12 Collector Boosters add to cart"
        offer={"@type":"Offer","availability":"https://schema.org/InStock","price":"99.95","priceCurrency":"EUR","shippingDetails":{"shippingDestination":{"addressCountry":"NL"},"shippingRate":{"currency":"EUR","value":"5.95"}}}
        store={"id":999,"winkel":"Fixture","land":"NL","url":url,"domein":"example.org","fallback":[],"platform_checked":True,"fysieke_lgs_status":"ja","verzendclassificatie":"NL_bevestigd"}
        for variant in ("positive","conflict","url_mismatch","disabled_button","unrelated_button","ambiguous_forms","missing_shipping","shipping_conflict"):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as d:
                offers=[offer] if variant!="conflict" else [offer,offer|{"availability":"https://schema.org/OutOfStock"}]
                if variant == "missing_shipping":
                    offers=[{k:v for k,v in offer.items() if k!="shippingDetails"}]
                if variant == "shipping_conflict":
                    offers=[offer|{"shippingDetails":[offer["shippingDetails"],offer["shippingDetails"]|{"doesNotShip":True}]}]
                html=('<html><head><title>'+title+'</title><script type="application/ld+json">'+json.dumps({"@type":"Product","name":title,"offers":offers})+'</script></head><body>'+body+'</body></html>').encode()
                response=MagicMock()
                response.__enter__.return_value=response
                response.geturl.return_value=url
                response.read.return_value=html
                response.headers=Message()
                response.headers["Content-Type"]="text/html; charset=utf-8"
                opener=MagicMock()
                opener.open.return_value=response
                page=MagicMock()
                page.url=url if variant!="url_mismatch" else url+"-other"
                page.title.return_value=title
                page.locator.return_value.inner_text.return_value=body
                page.locator.return_value.all_text_contents.return_value=[title]
                forms = page.locator.return_value.locator.return_value
                forms.count.return_value = {"unrelated_button": 0, "ambiguous_forms": 2}.get(variant, 1)
                buttons = forms.get_by_role.return_value
                buttons.count.return_value=1
                buttons.nth.return_value.is_visible.return_value=True
                buttons.nth.return_value.is_enabled.return_value=variant!="disabled_button"
                playwright=MagicMock()
                playwright.return_value.__enter__.return_value.chromium.launch.return_value.new_page.return_value=page
                module=types.ModuleType("playwright.sync_api")
                module.sync_playwright=playwright
                journal=Path(d)/"signals.jsonl"
                with patch.object(monitor,"build_opener",return_value=opener), patch.dict(sys.modules,{"playwright.sync_api":module}), patch.dict("os.environ",{"ENABLE_BROWSER":"1","ENABLE_PRIORITY_TINYFISH":"0"}), patch.object(monitor,"SIGNAL_JOURNAL",journal), patch("supabase_storage.persist"):
                    row=monitor.inspect_store(store)
                    row=monitor.browser_candidate(store,row)
                    row=monitor.finalize_scan_evidence(row,store)
                    monitor.record_signal(row,datetime.now(timezone.utc))
                self.assertEqual(row["status"],"kans_onvolledig",row)
                self.assertFalse(row["onafhankelijk_bevestigd"])
                if variant == "positive":
                    self.assertTrue(row["technisch_gecorroboreerd"])
                if variant in {"disabled_button", "unrelated_button", "ambiguous_forms"}:
                    self.assertFalse(row["actieve_bestelknop"])
                self.assertEqual(json.loads(journal.read_text())["status"],row["status"])
                self.assertEqual(page.goto.call_count,1)
                page.click.assert_not_called()

    def test_encoded_mutating_get(self):
        import monitor
        base = "https://example.org"
        for suffix in ("/%63art/add", "/%2563art/add", "/cart.js", "/checkout;session=x", "/products/x?%2561dd-to-cart=1", "/products/x?action=remove_item", "/products/x?wc%2Dajax=add_to_cart", "/products/x?action=update_cart", "/products/x?empty_cart=1"):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                monitor.safe_read_url(base+suffix)
        for suffix in ("/products/collector-box?variant=123", "/search?q=lorcana", "/sitemap.xml", "/products/collector-box.js"):
            self.assertEqual(monitor.safe_read_url(base+suffix),base+suffix)

    def test_comparator_discovery_only(self):
        import monitor
        from unittest.mock import patch
        from types import SimpleNamespace
        sources = ["https://restockhero.eu/en/price-comparison/disney-lorcana/into-the-inkdark-collector-booster-box-922981", "https://tcgping.com/game/lorcana", "https://lorcanacompare.com/sealed"]
        product = "https://example.org/products/into-the-inkdark-collector-booster-box"
        page = SimpleNamespace(title="Into the Inkdark Collector Booster Box", links=[product, product])
        with patch.object(monitor.Path, "read_text", return_value=json.dumps({"sources":[{"url":u} for u in sources+sources]})), patch.object(monitor,"read_page",side_effect=lambda u:(u,page)), patch.object(monitor,"offers_for",return_value=[{"availability":"https://schema.org/InStock"}]):
            rows=monitor.scan_discovery_sources()
        self.assertEqual(len(rows),3)
        for row in rows:
            self.assertIn(row["source_url"],sources)
            self.assertEqual(row["evidence_class"],"discovery_only")
            self.assertFalse(row["onafhankelijk_bevestigd"])
            self.assertEqual(row["kandidaat_urls"],[product])
            self.assertTrue(row["productidentiteit"])
            self.assertTrue(row["nader_verifieren"])
            self.assertTrue(row["checked_at"])
            self.assertNotEqual(row["status"],"kans_open")

    def test_comparator_followup(self):
        import monitor
        from types import SimpleNamespace
        from unittest.mock import patch
        source = "https://tcgping.com/game/lorcana"
        internal = "https://tcgping.com/product/into-the-inkdark-collector-booster-box"
        merchant = "https://example.org/products/into-the-inkdark-collector-booster-box"
        bad = merchant+"?add-to-cart=1"
        pages = {internal: SimpleNamespace(visible=[], links=[bad, "https://unknown.org/products/into-the-inkdark-collector-booster-box"]), merchant: SimpleNamespace(title="Into the Inkdark Collector Booster Box", heading="", visible=["English 12 Collector Boosters"])}
        with patch.object(monitor,"read_page",side_effect=lambda u:(u,pages[u])) as read:
            diagnostics = {}
            rows=monitor.follow_comparator_leads([{"domein":"example.org"}],[{"source_url":source,"kandidaat_urls":[internal,internal]}], diagnostics, rendered_links={internal:[merchant, merchant, "mailto:shop@example.org"]})
        self.assertEqual(diagnostics[source]["new_rendered_links"],1)
        self.assertEqual(diagnostics[source]["unique_links"],3)
        self.assertEqual(diagnostics[source]["unknown_or_indirect_domain"],1)
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]["url"],merchant)
        self.assertTrue(rows[1]["merchant_candidate"])
        self.assertFalse(rows[0]["onafhankelijk_bevestigd"])
        self.assertEqual(rows[0]["evidence_class"],"discovery_only")
        self.assertEqual(read.call_count,2)

    def test_incomplete_signal_delivery(self):
        import monitor, combine_report, telegram_alert, tempfile
        from datetime import datetime, timezone
        from unittest.mock import patch
        row = {"id": 9, "winkel": "Fixture", "land": "DE", "url": "https://example.org/products/into-the-inkdark-collector-booster-box", "status": "kans_onvolledig", "eigen_site": True, "poging": True}
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            journal = Path(tmp)/"signals.jsonl"
            with patch.object(monitor,"SIGNAL_JOURNAL",journal), patch("supabase_storage.persist"):
                monitor.record_signal(row, now)
            saved = json.loads(journal.read_text())
        self.assertEqual(saved["status"],"kans_onvolledig")
        direct = {"winkels":[row], "totaal":1, "direct_geprobeerd":1, "kansen_nader_verifieren":[saved]}
        report = combine_report.merge(direct, {"status":"disabled"}, "fixture")
        self.assertEqual(report["kansen_nader_verifieren"][0]["status"],"kans_onvolledig")
        sent=set()
        with patch.object(telegram_alert,"send_message",return_value={"status":"accepted"}) as receiver:
            candidate=report["kansen_nader_verifieren"][0]
            telegram_alert.alert_candidate(candidate,sent)
            telegram_alert.alert_candidate(candidate,sent)
            telegram_alert.alert_candidate(dict(candidate,wachtlijst=True),set())
            telegram_alert.alert_candidate(dict(candidate,verzendclassificatie="NL_geen_verzending"),set())
            receiver.assert_called_once()
            self.assertIn("kans_onvolledig",receiver.call_args.args[0])

    def test_shared_webshop_report_keeps_event_evidence_with_its_venue(self):
        import csv
        import tempfile
        from unittest.mock import patch

        import combine_report
        import monitor

        store_ids = {70, 238, 241}
        stores = [store for store in monitor.make_stores() if store["id"] in store_ids]
        database_rows = [
            row for row in monitor.read_csv(monitor.DATABASE)
            if int(row["winkel_id"]) in store_ids
        ]
        self.assertEqual(len(monitor.group_webshops(stores)), 1)
        stores[0]["organized_play_evidence"].append({
            "evidence_url": "https://example.org/events/123",
            "official_event_verified": True,
        })
        merchant_result = {
            "url": stores[0]["url"], "status": "uitverkocht",
            "poging": True, "eigen_site": True, "afhaalvoorraad_only": True,
        }
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "database.csv"
            latest = Path(tmp) / "latest-direct.json"
            with database.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(database_rows[0]))
                writer.writeheader()
                writer.writerows(database_rows)
            with (
                patch.object(monitor, "DATABASE", database),
                patch.object(monitor, "LATEST", latest),
                patch.object(monitor, "make_stores", return_value=stores),
                patch.object(monitor, "scan_discovery_sources", return_value=[]),
                patch.object(monitor, "follow_comparator_leads", return_value=[]),
                patch.object(monitor, "inspect_store", return_value=merchant_result) as inspect,
                patch.object(monitor, "record_signal"),
                patch.object(monitor, "update_route_cache"),
                patch("supabase_storage.persist", return_value={"status": "disabled"}),
            ):
                monitor.main()
            inspect.assert_called_once()
            direct = json.loads(latest.read_text())

        report = combine_report.merge(direct, {"status": "disabled"}, "fixture")
        rows = {row["id"]: row for row in report["winkels"]}
        self.assertEqual(set(rows), store_ids)
        self.assertEqual({row["webshop_id"] for row in rows.values()}, {"WEB-web.outpost.be"})
        self.assertEqual(len({row["gedeeld_webshop_bewijs_van"] for row in rows.values()}), 1)
        self.assertEqual(
            {row["productstatus_bereik"] for row in report["winkelprofielen"]},
            {"afhalen_vestiging_onbekend"},
        )
        self.assertEqual(rows[70]["organized_play_evidence"], [])
        for store_id, event_id in ((238, "777758"), (241, "843371")):
            reported = {event["event_id"]: event for event in rows[store_id]["organized_play_evidence"]}
            venue = next(store for store in stores if store["id"] == store_id)
            expected_ids = {event["event_id"] for event in venue["organized_play_evidence"] if "event_id" in event}
            self.assertEqual(set(reported), expected_ids)
            self.assertEqual(reported[event_id]["evidence_url"], f"https://tcg.ravensburgerplay.com/events/{event_id}")
            for event in reported.values():
                self.assertNotIn("shipping_nl", event)
                self.assertNotIn("allocation", event)

    def test_vercel_shared_url_keeps_one_webshop_candidate_and_safety_gates(self):
        from datetime import datetime, timedelta, timezone

        from combine_report import merge

        archive = json.loads(Path("runs/2026-11-30-batch-019-coverage.json").read_text())
        store_ids = {70, 238, 241}
        stores = [row for row in archive["store_rows"] if row["id"] in store_ids]
        self.assertEqual({row["id"] for row in stores}, store_ids)
        url, = {row["routes"][0] for row in stores}
        now = datetime.now(timezone.utc)
        evidence = {"url": url, "identity": True, "signals": ["https://schema.org/PreOrder"]}

        def report(order, waitlisted=False, checked_at=now):
            shops = [
                {
                    "id": store["id"], "winkel": store["name"], "land": "BE",
                    "url": url, "webshop_id": store["webshop_id"],
                    "status": "uitverkocht" if store["id"] == 238 else "onbekend",
                    "wachtlijst": waitlisted and store["id"] == 238,
                    "verzendclassificatie": (
                        "NL_geen_verzending" if store["id"] == 238 else "NL_bevestigd"
                    ),
                    "checked_at": (now - timedelta(minutes=2)).isoformat(),
                }
                for store in order
            ]
            direct = {"totaal": len(shops), "direct_geprobeerd": len(shops), "winkels": shops}
            vercel = {"status": "ok", "data": {
                "checked_at": checked_at.isoformat(), "results": [evidence, evidence],
            }}
            return merge(direct, vercel, "fixture")

        for order in (stores, list(reversed(stores))):
            combined = report(order)
            candidate, = combined["kansen_nader_verifieren"]
            self.assertNotIn("id", candidate)
            self.assertEqual(candidate["winkel"], "web.outpost.be")
            self.assertEqual(candidate["winkel_ids"], sorted(store_ids))
            self.assertEqual(candidate["webshop_id"], "WEB-web.outpost.be")
            self.assertEqual(candidate["productstatus_bereik"], "webshop")
            self.assertEqual(candidate["status"], "kans_onvolledig")
            self.assertEqual(candidate["conflict_classificatie"], "nieuw_extern_signaal")
            self.assertTrue(candidate["bewijs_conflict"])
            self.assertTrue(candidate["verzendbeperking"])
            self.assertFalse(candidate["verzending_nederland_bevestigd"])
            self.assertTrue(all("vercel_bewijs" not in row for row in combined["winkels"]))
            merchant, = combined["vercel_gedeeld_webshop_bewijs"]
            self.assertEqual(merchant["winkel_ids"], sorted(store_ids))
            self.assertEqual(merchant["bevindingen"], [evidence])

        for combined in (report(stores, waitlisted=True),
                         report(stores, checked_at=now - timedelta(minutes=16))):
            self.assertEqual(combined["kansen_nader_verifieren"], [])
            self.assertEqual(combined["vercel_gedeeld_webshop_bewijs"], [])

        combined = report([stores[0]])
        candidate, = combined["kansen_nader_verifieren"]
        self.assertEqual(candidate["id"], stores[0]["id"])
        self.assertEqual(candidate["winkel"], stores[0]["name"])
        self.assertEqual(combined["winkels"][0]["vercel_bewijs"], evidence)
        self.assertEqual(combined["vercel_gedeeld_webshop_bewijs"], [])

    def test_parallel_shop_report_survives_one_inspection_failure(self):
        import csv
        import tempfile
        from threading import Barrier
        from unittest.mock import patch

        import monitor

        stores = [store for store in monitor.make_stores()
                  if store["id"] in {1, 70, 238, 241}]
        database_rows = [row for row in monitor.read_csv(monitor.DATABASE)
                         if int(row["winkel_id"]) in {1, 70, 238, 241}]
        concurrent_jobs = Barrier(2)

        def inspect(store):
            concurrent_jobs.wait(timeout=3)
            if store["id"] == 1:
                raise OSError("fixture failure")
            return {"url": store["url"], "status": "uitverkocht",
                    "poging": True, "eigen_site": True}

        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "database.csv"
            latest = Path(tmp) / "latest-direct.json"
            with database.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(database_rows[0]))
                writer.writeheader()
                writer.writerows(database_rows)
            with (
                patch.object(monitor, "DATABASE", database),
                patch.object(monitor, "LATEST", latest),
                patch.object(monitor, "make_stores", return_value=stores),
                patch.object(monitor, "scan_discovery_sources", return_value=[]),
                patch.object(monitor, "follow_comparator_leads", return_value=[]),
                patch.object(monitor, "dondersteen_public_routes", return_value=([], [], False)),
                patch.object(monitor, "dondersteen_priority_enabled", return_value=False),
                patch.object(monitor, "inspect_store", side_effect=inspect) as inspections,
                patch.object(monitor, "record_signal"),
                patch.object(monitor, "update_route_cache"),
                patch("supabase_storage.persist", return_value={"status": "disabled"}),
            ):
                monitor.main()
            report = json.loads(latest.read_text(encoding="utf-8"))
        self.assertEqual(inspections.call_count, 2)
        self.assertFalse(concurrent_jobs.broken)
        self.assertEqual({r["id"]: r["status"] for r in report["winkels"]},
                         {1: "technische_fout", 70: "uitverkocht",
                          238: "uitverkocht", 241: "uitverkocht"})
        self.assertEqual(report["direct_geprobeerd"], 3)

    def test_conflicting_event_claims_do_not_reach_scan_priority_or_report(self):
        import tempfile
        from unittest.mock import patch

        import combine_report
        import monitor

        ids = {1, 21, 238}
        sources = json.loads(Path("organized_play_evidence.json").read_text())["stores"]
        by_id = {
            record["database_id"]: record for record in sources
            if record.get("database_id") in ids and record.get("held_result_verified") is True
        }
        first, other, unrelated = (by_id[store_id] for store_id in (1, 21, 238))
        wrong_held_link = first | {"held_evidence_url": other["held_evidence_url"]}
        competing_owner = other | {"evidence_url": first["evidence_url"], "event_id": first["event_id"]}
        wrong_owner_id = first | {"database_id": other["database_id"]}
        cases = [
            ([first, wrong_held_link], [first, wrong_held_link]),
            ([wrong_held_link, first], [wrong_held_link, first]),
            ([first, competing_owner], [first, competing_owner]),
            ([first, wrong_owner_id], [first, wrong_owner_id]),
            ([wrong_owner_id], [wrong_owner_id]),
        ]
        database_rows = [r for r in monitor.read_csv(monitor.DATABASE) if int(r["winkel_id"]) in ids]
        original_loader = monitor.load_organized_play_rows

        def inspect(store):
            return {"url": store["url"], "status": "uitverkocht", "poging": True, "eigen_site": True}

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            database = tmp / "database.csv"
            latest = tmp / "latest-direct.json"
            event_file = tmp / "events.json"
            snapshot = tmp / "unresolved.json"
            for claims, unresolved in cases:
                with self.subTest(claims=claims):
                    with database.open("w", newline="", encoding="utf-8") as handle:
                        writer = csv.DictWriter(handle, fieldnames=list(database_rows[0]))
                        writer.writeheader()
                        writer.writerows(database_rows)
                    event_file.write_text(json.dumps({"stores": claims + [unrelated]}), encoding="utf-8")

                    def load(rows, **kwargs):
                        return original_loader(rows, path=event_file, snapshot=snapshot)

                    with (
                        patch.object(monitor, "DATABASE", database),
                        patch.object(monitor, "LATEST", latest),
                        patch.object(monitor, "load_organized_play_rows", side_effect=load),
                        patch.object(monitor, "scan_discovery_sources", return_value=[]),
                        patch.object(monitor, "follow_comparator_leads", return_value=[]),
                        patch.object(monitor, "inspect_store", side_effect=inspect) as inspected,
                        patch.object(monitor, "record_signal"),
                        patch.object(monitor, "update_route_cache"),
                        patch("supabase_storage.persist", return_value={"status": "disabled"}),
                    ):
                        monitor.main()
                    self.assertEqual(json.loads(snapshot.read_text())["records"], unresolved)
                    inspected_rows = {call.args[0]["id"]: call.args[0] for call in inspected.call_args_list}
                    self.assertEqual({i: championship_score(row) for i, row in inspected_rows.items()},
                                     {1: 0, 21: 0, 238: 15})
                    self.assertEqual(
                        monitor.store_priority(inspected_rows[1]),
                        monitor.store_priority(inspected_rows[1] | {"organized_play_evidence": []}),
                    )
                    report = combine_report.merge(json.loads(latest.read_text()), {}, "fixture")
                    reported_events = {
                        row["id"]: [event["event_id"] for event in row["organized_play_evidence"]]
                        for row in report["winkels"]
                    }
                    self.assertEqual(reported_events, {1: [], 21: [], 238: [unrelated["event_id"]]})

    def test_current_event_supersedes_recovered_variant_of_same_official_id(self):
        import tempfile

        import monitor

        rows = monitor.read_csv(monitor.DATABASE)
        sources = json.loads(Path("organized_play_evidence.json").read_text())["stores"]
        event = next(record for record in sources if record["database_id"] == 1)
        recovered = event | {"evidence_url": event["evidence_url"] + "/?from=snapshot"}
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.json"
            snapshot = Path(tmp) / "unresolved.json"
            source.write_text(json.dumps({"stores": [event]}), encoding="utf-8")
            snapshot.write_text(json.dumps({"records": [recovered]}), encoding="utf-8")
            result = monitor.load_organized_play_rows(rows, path=source, snapshot=snapshot)
            self.assertEqual(json.loads(snapshot.read_text())["records"], [])
        matched = next(row for row in result if row["winkel_id"] == "1")
        self.assertEqual(matched["organized_play_evidence"], [event])
        self.assertEqual(championship_score(matched), 15)

    def test_product_content_changes_update_report_without_related_stock_signals(self):
        import csv
        import sys
        import tempfile
        import types
        from unittest.mock import MagicMock, patch

        import combine_report
        import monitor

        store = next(s for s in monitor.make_stores() if s["id"] == 9) | {
            "url": "https://example.org/products/into-the-inkdark-collector-booster-box",
            "domein": "example.org", "fallback": [], "platform_checked": True,
        }
        database_row = next(r for r in monitor.read_csv(monitor.DATABASE) if r["winkel_id"] == "9")
        title = "Into the Inkdark Collector Booster Box - English"
        details = "12 Collector Boosters English"
        offer = {"@type": "Offer", "price": "149.95", "priceCurrency": "EUR",
                 "availability": "https://schema.org/PreOrder"}
        cases = [
            (title, details + " Pre-order now. Notify me when available.", "binnenkort", True),
            (title, details + " Add to cart", "kans_onvolledig", False),
            (title, details + " Add to cart. Related products. Another item: Wachtlijst.",
             "kans_onvolledig", False),
            ("Into the Inkdark Booster Box - English",
             "24 Boosters. Set also introduces Collector Booster Boxes. " + details + ". Add to cart.",
             "onbekend", False),
            (title, details + " Benachrichtige mich", "binnenkort", True),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "database.csv"
            latest = Path(tmp) / "latest-direct.json"
            journal = Path(tmp) / "signals.jsonl"
            with database.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(database_row))
                writer.writeheader()
                writer.writerow(database_row)

            browser_page = MagicMock()
            browser_page.url = store["url"]
            browser_forms = browser_page.locator.return_value.locator.return_value
            browser_forms.count.return_value = 1
            buttons = browser_forms.get_by_role.return_value
            buttons.count.return_value = 1
            buttons.nth.return_value.is_visible.return_value = True
            buttons.nth.return_value.is_enabled.return_value = True
            playwright = MagicMock()
            playwright.return_value.__enter__.return_value.chromium.launch.return_value.new_page.return_value = browser_page
            module = types.ModuleType("playwright.sync_api")
            module.sync_playwright = playwright

            with (
                patch.object(monitor, "DATABASE", database),
                patch.object(monitor, "LATEST", latest),
                patch.object(monitor, "SIGNAL_JOURNAL", journal),
                patch.object(monitor, "make_stores", return_value=[store]),
                patch.object(monitor, "scan_discovery_sources", return_value=[]),
                patch.object(monitor, "follow_comparator_leads", return_value=[]),
                patch.object(monitor, "search_fallback", side_effect=lambda _, result: result),
                patch.object(monitor, "update_route_cache"),
                patch.dict(sys.modules, {"playwright.sync_api": module}),
                patch.dict("os.environ", {"ENABLE_BROWSER": "1", "ENABLE_PRIORITY_TINYFISH": "0"}),
                patch("supabase_storage.persist", return_value={"status": "disabled"}),
            ):
                for page_title, body, status, waitlist in cases:
                    with self.subTest(status=status, body=body):
                        page = monitor.ShopPage()
                        markup = json.dumps({"@type": "Product", "name": page_title, "offers": [offer]})
                        page.feed(f'<title>{page_title}</title><script type="application/ld+json">'
                                  f'{markup}</script><body>{body}</body>')
                        browser_page.title.return_value = page_title
                        browser_page.locator.return_value.all_text_contents.return_value = [page_title]
                        browser_page.locator.return_value.inner_text.return_value = body
                        with patch.object(monitor, "read_page", return_value=(store["url"], page)):
                            monitor.main()
                        report = combine_report.merge(json.loads(latest.read_text()), {}, "fixture")
                        row, = report["winkels"]
                        self.assertEqual(row["status"], status)
                        self.assertEqual(row.get("wachtlijst", False), waitlist)
                        self.assertEqual(row.get("actieve_bestelknop", False), status == "kans_onvolledig")
                        self.assertFalse(row["verzending_nederland_bevestigd"])
                        self.assertFalse(row["onafhankelijk_bevestigd"])
                        self.assertEqual(len(report["kansen_nader_verifieren"]), int(status == "kans_onvolledig"))

            records = [json.loads(line) for line in journal.read_text().splitlines()]
            self.assertEqual([item["status"] for item in records], ["kans_onvolledig"] * 2)
            browser_page.click.assert_not_called()

    def test_optional_provider_budgets_are_shared_and_default_to_zero(self):
        import io
        from urllib.error import HTTPError
        from unittest.mock import patch

        import monitor

        simulated_keys = {"TINYFISH_API_KEY": "fixture", "FIRECRAWL_API_KEY": "fixture"}
        urls = [f"https://example.org/product/{number}" for number in range(5)]

        def answer(request, timeout):
            return io.BytesIO(b'{"results":[],"data":{"web":[],"markdown":"fixture"}}')

        with patch.dict("os.environ", {"UNCONFIGURED_TEST_QUOTA": "", "INVALID_TEST_QUOTA": "invalid"}):
            self.assertEqual(monitor.optional_call_budget("UNCONFIGURED_TEST_QUOTA"), 0)
            self.assertEqual(monitor.optional_call_budget("INVALID_TEST_QUOTA"), 0)
        with (
            patch.dict("os.environ", simulated_keys | {"ENABLE_PAID_FALLBACK": "0"}),
            patch.object(monitor, "tiny_budget", 3),
            patch.object(monitor, "tiny_next", 0),
            patch.object(monitor, "fire_budget", 2),
            patch.object(monitor.time, "sleep"),
            patch.object(monitor, "urlopen", side_effect=answer) as request,
        ):
            monitor.firecrawl_search("target")
            monitor.firecrawl_scrape(urls[0])
            request.assert_not_called()
            monitor.tinyfish_search("target", "NL")
            monitor.tinyfish_fetch(urls)
            self.assertIsNone(monitor.tinyfish_search("target", "NL"))
            self.assertEqual(monitor.tinyfish_fetch(urls), [])
            self.assertEqual(request.call_count, 2)
            self.assertEqual(json.loads(request.call_args.args[0].data)["urls"], urls[:2])

        with (
            patch.dict("os.environ", simulated_keys | {"ENABLE_PAID_FALLBACK": "1"}),
            patch.object(monitor, "fire_budget", 1),
            patch.object(monitor, "urlopen", side_effect=answer) as request,
        ):
            monitor.firecrawl_search("target")
            self.assertEqual(monitor.firecrawl_scrape(urls[0]), [])
            request.assert_called_once()

        quota_error = HTTPError("https://api.firecrawl.dev/v2/search", 402, "quota", {}, None)
        with (
            patch.dict("os.environ", simulated_keys | {"ENABLE_PAID_FALLBACK": "1"}),
            patch.object(monitor, "fire_budget", 3),
            patch.object(monitor, "urlopen", side_effect=quota_error) as request,
        ):
            with self.assertRaises(HTTPError):
                monitor.firecrawl_search("target")
            self.assertEqual(monitor.firecrawl_scrape(urls[0]), [])
            self.assertEqual(monitor.firecrawl_search("target"), [])
            request.assert_called_once()

    def test_optional_429_preserves_primary_scan_and_partial_report(self):
        import csv
        import tempfile
        from threading import Event
        from urllib.error import HTTPError
        from unittest.mock import patch

        import combine_report
        import monitor

        ids = {0, 9, 74}
        stores = [s | {"platform_checked": True, "fallback": []}
                  for s in monitor.make_stores() if s["id"] in ids]
        database_rows = [r for r in monitor.read_csv(monitor.DATABASE) if int(r["winkel_id"]) in ids]
        successful = next(s for s in stores if s["id"] == 9)
        limited = Event()
        title = "Into the Inkdark Collector Booster Box - English"
        offer = {"@type": "Product", "name": title,
                 "offers": {"@type": "Offer", "availability": "https://schema.org/OutOfStock"}}
        product = monitor.ShopPage()
        product.feed(f'<title>{title}</title><body>12 Collector Boosters English</body>'
                     f'<script type="application/ld+json">{json.dumps(offer)}</script>')

        def optional_request(request, timeout):
            self.assertIn("api.search.tinyfish.ai", request.full_url)
            limited.set()
            raise HTTPError(request.full_url, 429, "fixture rate limit", {}, None)

        def read(url):
            if url == successful["url"]:
                self.assertTrue(limited.wait(timeout=3))
                return url, product
            if monitor.host(url) == "google.com":
                raise HTTPError(url, 429, "fixture search backoff", {}, None)
            raise OSError("fixture unavailable")

        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "database.csv"
            latest = Path(tmp) / "latest-direct.json"
            with database.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(database_rows[0]))
                writer.writeheader()
                writer.writerows(database_rows)
            with (
                patch.object(monitor, "DATABASE", database),
                patch.object(monitor, "LATEST", latest),
                patch.object(monitor, "make_stores", return_value=stores),
                patch.object(monitor, "scan_discovery_sources", return_value=[]),
                patch.object(monitor, "follow_comparator_leads", return_value=[]),
                patch.object(monitor, "tiny_budget", 10),
                patch.object(monitor, "tiny_next", 0),
                patch.object(monitor, "fire_budget", 2),
                patch.object(monitor, "google_blocked_until", 0),
                patch.object(monitor, "read_page", side_effect=read) as pages,
                patch.object(monitor, "urlopen", side_effect=optional_request) as optional,
                patch.object(monitor, "record_signal"),
                patch.object(monitor, "update_route_cache"),
                patch("supabase_storage.persist", return_value={"status": "disabled"}),
                patch.dict("os.environ", {"TINYFISH_API_KEY": "fixture", "FIRECRAWL_API_KEY": "fixture",
                                          "ENABLE_PAID_FALLBACK": "0", "ENABLE_BROWSER": "0",
                                          "ENABLE_PRIORITY_TINYFISH": "0"}),
            ):
                monitor.main()
            report = combine_report.merge(json.loads(latest.read_text()), {}, "fixture")
        optional.assert_called_once()
        self.assertEqual(sum(monitor.host(call.args[0]) == "google.com" for call in pages.call_args_list), 1)
        self.assertEqual({r["id"]: r["status"] for r in report["winkels"]},
                         {0: "technische_fout", 9: "uitverkocht", 74: "technische_fout"})
        self.assertEqual(report["productstatus_bekend"], 1)
        self.assertEqual(report["onbeslist"], 2)

    def test_platform_routes_add_exact_discovery_without_false_checkout_signals(self):
        from unittest.mock import patch

        import monitor

        title = "Into the Inkdark Collector Booster Box - English"
        details = "12 Collector Boosters English"
        shopify = "shopify.example.org"
        woo = "woo.example.org"
        shopify_exact = f"https://{shopify}/products/into-the-inkdark-collector-booster-box"
        shopify_other = shopify_exact + "-variants"
        woo_exact = f"https://{woo}/into-the-inkdark-collector-booster-box"
        valid_woo = {
            "name": title, "description": details, "permalink": woo_exact,
            "sku": "RAVS1505116", "is_purchasable": True, "is_in_stock": True,
        }
        woo_rejections = [
            valid_woo | {"name": "Into the Inkdark Collector Booster Box (24 packs)", "permalink": woo_exact + "-24"},
            valid_woo | {"permalink": woo_exact + "-notify", "description": details + " Notify me when available"},
            valid_woo | {"permalink": woo_exact + "-backorder", "is_on_backorder": True},
            valid_woo | {"permalink": woo_exact + "-wrong-sku", "sku": "RAVS1505074"},
            valid_woo | {"permalink": woo_exact + "-mixed", "type": "variable", "variations": [41, 42]},
        ]
        shopify_index = {"resources": {"results": {"products": [
            {"title": title, "url": shopify_exact}, {"title": title, "url": shopify_other},
        ]}}}
        shopify_product = {"title": title, "description": details, "variants": [
            {"title": "English", "available": True, "price": 14995, "id": 1},
        ]}
        responses = {
            f"https://{shopify}/search/suggest.json": shopify_index,
            shopify_exact + ".js": shopify_product,
            shopify_other + ".js": shopify_product | {"variants": [
                {"title": "English", "available": False},
                {"title": "German", "available": True},
            ]},
            f"https://{woo}/wp-json/wc/store/v1/products": [valid_woo, *woo_rejections],
        }

        class Response:
            def __init__(self, url):
                self.url = url

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def geturl(self):
                return self.url

            def read(self, size):
                return json.dumps(responses.get(self.url.split("?")[0], [])).encode()

        class Opener:
            def open(self, request, timeout=None):
                return Response(request.full_url)

        checked_urls = []

        def read(url):
            checked_urls.append(url)
            page = monitor.ShopPage()
            if url in (shopify_exact, woo_exact):
                offer = {"@type": "Product", "name": title, "offers": {
                    "@type": "Offer", "availability": "https://schema.org/InStock",
                    "price": "149.95", "priceCurrency": "EUR",
                }}
                page.feed(f'<title>{title}</title><body>{details}</body>'
                          f'<script type="application/ld+json">{json.dumps(offer)}</script>')
            return url, page

        with (
            patch.object(monitor, "build_opener", return_value=Opener()),
            patch.object(monitor, "read_page", side_effect=read),
            patch.object(monitor, "search_fallback", side_effect=lambda _, row: row),
            patch.dict("os.environ", {"ENABLE_PRIORITY_TINYFISH": "0"}),
        ):
            for store_id, domain, exact, expected_source in (
                (1, shopify, shopify_exact, "shopify_variant"),
                (2, woo, woo_exact, "woo_api"),
            ):
                with self.subTest(platform=expected_source):
                    store = {"id": store_id, "winkel": domain, "land": "NL", "domein": domain,
                             "url": f"https://{domain}/", "fallback": [],
                             "fysieke_lgs_status": "ja", "verzendclassificatie": "NL_bevestigd"}
                    direct = monitor.inspect_store(store | {"platform_checked": True})
                    self.assertEqual(direct["status"], "onbekend")
                    routes, evidence = monitor.platform_routes(store)
                    self.assertIn(exact, routes)
                    self.assertNotIn(woo_exact + "-24", routes)
                    self.assertEqual({(r["url"], r["bron"]) for r in evidence}, {(exact, expected_source)})
                    checked = monitor.finalize_scan_evidence(monitor.inspect_store(store), store)
                    self.assertIn(exact, checked_urls)
                    self.assertEqual(checked["url"], exact)
                    self.assertEqual(checked["product_identity_text"], "12 Collector Boosters English")
                    self.assertEqual(checked["status"], "kans_onvolledig")
                    self.assertFalse(checked["verzending_nederland_bevestigd"])
                    self.assertFalse(checked["onafhankelijk_bevestigd"])

    def test_platform_stock_is_not_merged_with_another_product_route(self):
        from unittest.mock import patch

        import monitor

        domain = "example.org"
        home = "https://" + domain + "/"
        offered = home + "products/into-the-inkdark-collector-box"
        alternate = home + "products/into-the-inkdark-collector-box-alt"
        store = {"id": 42, "winkel": "Fixture", "land": "NL", "domein": domain,
                 "url": home, "fallback": []}
        pages = {home: monitor.ShopPage(), offered: monitor.ShopPage()}
        pages[offered].feed("<title>Into the Inkdark Collector Booster Box - English</title>"
                            "<body>12 Collector Boosters English</body>"
                            '<script type="application/ld+json">'
                            '{"@type":"Product","name":"Into the Inkdark Collector Booster Box - English",'
                            '"offers":{"availability":"https://schema.org/OutOfStock"}}'
                            '</script>')
        signal = {"url": offered, "status": "kans_onvolledig", "bron": "shopify_variant"}
        with (
            patch.object(monitor, "platform_routes", return_value=([offered], [signal])),
            patch.object(monitor, "read_page", side_effect=lambda url: (alternate if url == offered else url, pages[url])),
            patch.dict("os.environ", {"ENABLE_PRIORITY_TINYFISH": "0"}),
        ):
            checked = monitor.inspect_store(store)
        self.assertEqual(checked["url"], alternate)
        self.assertEqual(checked["status"], "uitverkocht")
        self.assertNotIn("bron", checked)

    def test_mixed_variant_inventory_preserves_the_english_status_in_final_report(self):
        import csv
        import sys
        import tempfile
        import types
        from datetime import datetime, timezone
        from unittest.mock import Mock, patch

        import combine_report
        import monitor

        selected = next(s for s in monitor.make_stores() if s["id"] == 9)
        store = selected | {"url": "https://example.org/products/into-the-inkdark-collector-booster-box",
                            "domein": "example.org", "fallback": [], "platform_checked": True}
        database_row = next(r for r in monitor.read_csv(monitor.DATABASE) if r["winkel_id"] == "9")
        title = "Into the Inkdark Collector Booster Box - English"
        details = "12 Collector Boosters English"
        english = {"inLanguage": "en-GB", "name": "12 Collector Boosters",
                   "availability": "https://schema.org/OutOfStock"}
        german = {"inLanguage": "de-DE", "name": "12 Collector Boosters",
                  "availability": "https://schema.org/InStock"}
        loose = {"name": "English single Collector Booster", "availability": "https://schema.org/InStock"}
        regular = {"name": "English 24 packs", "availability": "https://schema.org/InStock"}
        generic = {"availability": "https://schema.org/InStock"}
        english_open = english | {"availability": "https://schema.org/InStock",
                                  "price": "145.99", "priceCurrency": "EUR"}
        cases = [
            ([german, loose, regular, generic, english], "uitverkocht", False),
            ([german, loose, generic], "onbekend", False),
            ([german, english_open], "kans_onvolledig", False),
            ([german, english_open, english], "kans_onvolledig", True),
        ]
        staged = {"title": title, "description": details, "variants": [
            {"title": "German", "available": True, "id": 81},
            {"title": "English 12 packs", "available": False, "id": 82},
        ]}
        self.assertEqual(monitor.shopify_variant_evidence(staged, store["url"]), [])
        staged["variants"][1]["available"] = True
        self.assertEqual([r["variant_id"] for r in monitor.shopify_variant_evidence(staged, store["url"])], [82])

        playwright = types.ModuleType("playwright.sync_api")
        playwright.sync_playwright = Mock(side_effect=AssertionError("Browser disabled in offline fixture"))
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "database.csv"
            latest = Path(tmp) / "latest-direct.json"
            with database.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(database_row))
                writer.writeheader()
                writer.writerow(database_row)
            with (
                patch.object(monitor, "DATABASE", database),
                patch.object(monitor, "LATEST", latest),
                patch.object(monitor, "make_stores", return_value=[store]),
                patch.object(monitor, "scan_discovery_sources", return_value=[]),
                patch.object(monitor, "follow_comparator_leads", return_value=[]),
                patch.object(monitor, "search_fallback", side_effect=lambda _, row: row),
                patch.object(monitor, "record_signal"),
                patch.object(monitor, "update_route_cache"),
                patch("supabase_storage.persist", return_value={"status": "disabled"}),
                patch.dict(sys.modules, {"playwright.sync_api": playwright}),
                patch.dict("os.environ", {"ENABLE_PRIORITY_TINYFISH": "0", "ENABLE_BROWSER": "1"}),
            ):
                for offers, status, conflict in cases:
                    with self.subTest(offers=offers):
                        page = monitor.ShopPage()
                        ld = json.dumps([
                            {"@type": "Product", "name": title, "offers": offers},
                            {"@type": "Product", "name": title, "inLanguage": "de-DE", "offers": generic},
                        ])
                        page.feed(f'<title>{title}</title><body>{details} Add to cart</body>'
                                  f'<script type="application/ld+json">{ld}</script>')
                        with patch.object(monitor, "read_page", return_value=(store["url"], page)):
                            monitor.main()
                        now = datetime.now(timezone.utc).isoformat()
                        vercel = {"status": "ok", "data": {"checked_at": now, "results": [
                            {"url": store["url"], "identity": True, "signals": ["https://schema.org/InStock"]},
                        ]}}
                        render = {"status": "ok", "einde_utc": now, "winkels": [
                            {"id": store["id"], "winkel": store["winkel"], "land": store["land"],
                             "url": store["url"], "status": "kans_open", "eigen_site": True},
                        ]}
                        report = combine_report.merge(json.loads(latest.read_text()), vercel, "fixture", render)
                        row, = report["winkels"]
                        self.assertEqual(row["status"], status)
                        self.assertTrue(row["variantvoorraad_gemengd"])
                        self.assertFalse(row.get("actieve_bestelknop", False))
                        self.assertFalse(row.get("browser_poging", False))
                        self.assertFalse(row["verzending_nederland_bevestigd"])
                        self.assertEqual(bool(row.get("bewijs_conflict")), conflict)
                        self.assertEqual(len(report["kansen_nader_verifieren"]), int(status == "kans_onvolledig"))
            playwright.sync_playwright.assert_not_called()
