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

if __name__ == "__main__":
    unittest.main()
