import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import monitor

class Response(io.BytesIO):
    headers = {}
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.close()

class DondersteenTests(unittest.TestCase):
    def test_public_feed_discovery(self):
        target = "/products/into-the-inkdark-collector-booster-box-english"
        payload = {"products":[{"title":"Into the Inkdark Collector Booster Box English","url":target}]}
        with patch("monitor.build_opener") as opener:
            opener.return_value.open.side_effect = lambda *a, **k: Response(json.dumps(payload).encode())
            routes, evidence, blocked = monitor.dondersteen_public_routes()
        self.assertIn("https://de-dondersteen.nl"+target,routes)
        self.assertFalse(blocked)
        self.assertTrue(evidence)

    def test_stop_on_access_limit(self):
        for code in (403,429):
            with self.subTest(code=code), patch("monitor.build_opener") as opener:
                opener.return_value.open.side_effect = HTTPError("https://de-dondersteen.nl",code,"blocked",{},None)
                routes,evidence,blocked = monitor.dondersteen_public_routes()
                self.assertTrue(blocked)
                self.assertEqual(opener.return_value.open.call_count,1)
                self.assertEqual(evidence[0]["code"],code)

    def test_persistent_product_ids(self):
        url = "https://de-dondersteen.nl/products/into-the-inkdark-collector-booster-box-english"
        observations = [{"status":"product_discovered","product_id":"123","url":url}]
        products, new_ids = monitor.merge_dondersteen_products({}, observations)
        self.assertEqual(new_ids, ["123"])
        self.assertEqual(products, {"123":url})
        products, new_ids = monitor.merge_dondersteen_products(products, observations)
        self.assertEqual(new_ids, [])
        self.assertEqual(products, {"123":url})
        self.assertEqual(monitor.merge_dondersteen_products(products, [])[0], products)

    def test_route_cache_two_rounds(self):
        import tempfile
        from pathlib import Path
        url = "https://de-dondersteen.nl/products/into-the-inkdark-collector-booster-box-english"
        row = {"id":1,"winkel":"Dondersteen","land":"NL","url":url,
               "eigen_site":False,"status":"onbekend",
               "dondersteen_observations":[{"status":"product_discovered","product_id":"123","url":url}]}
        with tempfile.TemporaryDirectory() as tmp, patch.object(monitor,"ROUTE_CACHE",Path(tmp)/"cache.json"):
            monitor.update_route_cache([row])
            self.assertEqual(row["dondersteen_new_product_ids"],["123"])
            self.assertEqual(monitor.load_route_cache()[1]["dondersteen_products"],{"123":url})
            second = dict(row, dondersteen_observations=[])
            monitor.update_route_cache([second])
            self.assertEqual(second["dondersteen_new_product_ids"],[])
            self.assertEqual(monitor.load_route_cache()[1]["dondersteen_products"],{"123":url})

if __name__ == "__main__":
    unittest.main()
