"""Offline compatibility test for the standalone Vercel discovery handler."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import Mock, patch
from urllib.error import HTTPError
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from combine_report import merge_vercel
from monitor import attach_discovered_routes, configured_vercel_discovery, load_vercel_discovery
from vercel_fallback import URL, check_discovery


NODE_FIXTURE = """
const discover = require("./vercel-discovery/api/discover.js");
const calls = [];
global.fetch = async (url, options) => {
  calls.push({url, redirect: options.redirect});
  if (new URL(url).hostname === "mtcg.app") {
    throw new DOMException("fixture timeout", "TimeoutError");
  }
  if (new URL(url).hostname === "business.cardsandtoys.de") {
    return {ok: false, status: 403};
  }
  return {ok: true, text: async () => [
    '<a href="/products/into-the-inkdark-collector-booster-box-en">lead</a>',
    '<a href="/products/into-the-inkdark-collector-booster-box-en#top">duplicate</a>',
    '<a href="/products/into-the-inkdark-collector-booster-box-en?add-to-cart=123">cart</a>',
    '<a href="/products/into-the-inkdark-collector-booster-box-en/feed/">feed</a>',
    '<a href="/products/into-the-inkdark-collector-booster-pack-en">single pack</a>',
    '<a href="/products/into-the-inkdark-collector-accessory">not a box</a>',
    '<a href="/products/into-the-inklands-collector-booster-box">different set</a>',
    '<a href="https://elsewhere.example/into-the-inkdark-collector-booster-box">external</a>',
    '<script type="application/ld+json">{"availability":"https://schema.org/InStock"}</script>',
  ].join("")};
};
const response = {
  status(code) { this.code = code; return this; },
  json(payload) { console.log(JSON.stringify({code: this.code, payload, calls})); }
};
discover({method: "GET"}, response).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""


class VercelDiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = subprocess.run(["node", "-e", NODE_FIXTURE], text=True,
                                capture_output=True, check=True, timeout=15)
        cls.fixture = json.loads(result.stdout)
        cls.results = cls.fixture["payload"]["results"]

    def test_exact_source_coverage_includes_http_failure_and_timeout(self):
        audit = json.loads(Path("runs/2026-12-01-batch-100-coverage.json").read_text(encoding="utf-8"))
        expected = audit["discovery"]["sources"]
        self.assertEqual(len(set(expected)), 13)
        self.assertEqual(self.fixture["code"], 200)
        self.assertEqual(self.fixture["payload"]["source"], "vercel-discovery")
        self.assertEqual([row["url"] for row in self.results], expected)
        self.assertEqual(self.fixture["calls"], [{"url": url, "redirect": "error"} for url in expected])
        self.assertEqual(sum(row["status"] == "reached" for row in self.results), 11)
        blocked, = [row for row in self.results if row["status"] == 403]
        timed_out, = [row for row in self.results if row["status"] == "error"]
        self.assertNotIn("candidates", blocked)
        self.assertNotIn("candidates", timed_out)
        self.assertEqual(timed_out["error"], "TimeoutError")

    def import_snapshot(self, payload, elapsed=timedelta(seconds=1)):
        now = datetime.fromisoformat(self.fixture["payload"]["checked_at"]) + elapsed
        with TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            return load_vercel_discovery(path, now)

    def test_rejects_wrong_origin_stale_and_future_envelope(self):
        payload = self.fixture["payload"]
        self.assertEqual(self.import_snapshot(payload | {"source": "vercel"})["status"], "invalid_snapshot")
        for elapsed in (timedelta(minutes=76), timedelta(seconds=-1)):
            with self.subTest(elapsed=elapsed):
                self.assertEqual(self.import_snapshot(payload, elapsed)["status"], "stale_or_undated")

    def test_source_rows_cannot_fabricate_coverage_or_stock(self):
        payload = deepcopy(self.fixture["payload"])
        duplicate, missing, reached = payload["results"][:3]
        payload["results"].remove(missing)
        payload["results"].append(duplicate)
        payload["results"].append({"url": "https://elsewhere.example", "status": "reached"})
        reached["candidates"].append("https://elsewhere.example/into-the-inkdark-collector-booster-box")
        reached.update(identity=True, signals=["PreOrder"], nader_verifieren=True)
        imported = self.import_snapshot(payload)
        rows = {row["url"]: row for row in imported["sources"]}
        self.assertEqual((imported["expected"], imported["reported"], imported["unexpected"]), (13, 12, 1))
        self.assertEqual(rows[duplicate["url"]]["status"], "duplicate_source")
        self.assertEqual(rows[missing["url"]]["status"], "source_missing")
        sanitized = rows[reached["url"]]
        self.assertEqual(len(sanitized["kandidaat_urls"]), 1)
        self.assertNotIn("signals", sanitized)
        self.assertNotIn("nader_verifieren", sanitized)
        self.assertNotIn("identity", sanitized)

    def test_scanner_attaches_only_matching_product_candidates(self):
        imported = self.import_snapshot(self.fixture["payload"])
        self.assertEqual((imported["expected"], imported["reported"], imported["reached"]), (13, 13, 11))
        self.assertEqual(sum(row.get("http") == 403 for row in imported["sources"]), 1)
        self.assertEqual(sum(row.get("error") == "TimeoutError" for row in imported["sources"]), 1)
        leads = imported["sources"]
        store = {"domein": "keepseven.de", "url": "https://keepseven.de/", "fallback": []}
        unrelated = {"domein": "elsewhere.example", "url": "", "fallback": []}
        self.assertEqual(attach_discovered_routes([store, unrelated], leads), 1)
        self.assertEqual(store["url"], "https://keepseven.de/products/into-the-inkdark-collector-booster-box-en")
        self.assertEqual(store["fallback"], ["https://keepseven.de/"])
        self.assertEqual(unrelated["url"], "")

    def test_locale_urls_keep_transport_rows_and_share_source_host(self):
        payload = deepcopy(self.fixture["payload"])
        variants = [row for row in payload["results"] if "restockhero.eu" in row["url"]]
        self.assertEqual(len(variants), 2)
        reached_hosts = self.import_snapshot(payload)["reached_source_hosts"]
        variants[0]["status"] = 403
        imported = self.import_snapshot(payload)
        self.assertEqual((imported["expected"], imported["reported"], imported["reached"]), (13, 13, 10))
        self.assertEqual(imported["reached_source_hosts"], reached_hosts)

    def test_category_match_cannot_attach_as_a_product_route(self):
        payload = deepcopy(self.fixture["payload"])
        category = "https://keepseven.de/product-category/into-the-inkdark-collector-booster-box"
        row = next(row for row in payload["results"] if "keepseven.de" in row["url"])
        row["candidates"] = [category]
        imported = self.import_snapshot(payload)
        self.assertEqual(next(source for source in imported["sources"] if source["url"] == row["url"])
                         ["kandidaat_urls"], [])

    def test_discovery_payload_cannot_confirm_stock(self):
        row = next(row for row in self.results if row["status"] == "reached")
        self.assertTrue(row["candidates"])
        shop = {"id": 1, "winkel": "Fixture", "land": "NL", "status": "onbekend"}
        payload = deepcopy(self.fixture["payload"])
        record = next(record for record in payload["results"] if record["url"] == row["url"])
        record.update(identity=True, signals=["PreOrder"])
        findings = merge_vercel({row["url"].rstrip("/"): [shop]},
                                {"data": payload}, datetime.now(timezone.utc), None)
        self.assertEqual(findings, ([], []))
        self.assertEqual(shop["status"], "onbekend")


    def test_scanner_uses_one_protected_discovery_request(self):
        now = datetime.now(timezone.utc)
        payload = deepcopy(self.fixture["payload"])
        payload["checked_at"] = (now - timedelta(seconds=1)).isoformat()
        for row in payload["results"]:
            row["checked_at"] = payload["checked_at"]
        opener = Mock()
        opener.open.return_value = BytesIO(json.dumps(payload).encode())
        env = {
            "ENABLE_VERCEL_DISCOVERY": "1",
            "VERCEL_FALLBACK_URL": URL,
            "VERCEL_AUTOMATION_BYPASS_SECRET": "offline-fixture",
        }
        with patch.dict("os.environ", env, clear=True), patch("urllib.request.build_opener", return_value=opener):
            imported = configured_vercel_discovery(now - timedelta(seconds=5))
        opener.open.assert_called_once()
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, URL.removesuffix("/check") + "/discover")
        self.assertEqual(request.get_header("X-vercel-protection-bypass"), "offline-fixture")
        self.assertEqual((imported["expected"], imported["reported"], imported["reached"]), (13, 13, 11))

    def test_discovery_errors_or_missing_configuration_leave_no_leads(self):
        env = {"ENABLE_VERCEL_DISCOVERY": "1", "VERCEL_FALLBACK_URL": URL,
               "VERCEL_AUTOMATION_BYPASS_SECRET": "offline-fixture"}
        opener = Mock()
        opener.open.side_effect = HTTPError(URL, 403, "offline fixture", None, None)
        with patch.dict("os.environ", env, clear=True), patch("urllib.request.build_opener", return_value=opener):
            self.assertEqual(configured_vercel_discovery(datetime.now(timezone.utc)),
                             {"status": "http_error", "http": 403, "sources": []})
            opener.open.assert_called_once()
        with patch.dict("os.environ", env | {"VERCEL_FALLBACK_URL": "https://example.org/api/check"}, clear=True):
            self.assertEqual(check_discovery(), {"status": "configuration_missing"})
        with patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(configured_vercel_discovery(datetime.now(timezone.utc)))

    def test_import_rejects_action_fragment_and_feed_links(self):
        payload = deepcopy(self.fixture["payload"])
        row = next(row for row in payload["results"] if "keepseven.de" in row["url"])
        box = "https://keepseven.de/products/into-the-inkdark-collector-booster-box-en"
        row["candidates"] = [box, box + "?add-to-cart=1", box + "#details", box + "/feed/"]
        result = next(item for item in self.import_snapshot(payload)["sources"] if item["url"] == row["url"])
        self.assertEqual(result["kandidaat_urls"], [box])
