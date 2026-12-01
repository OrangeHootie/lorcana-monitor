"""Offline compatibility test for the standalone Vercel discovery handler."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import unittest

from combine_report import merge_vercel
from monitor import attach_discovered_routes, candidate_route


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
    '<a href="/products/into-the-inkdark-collector-booster-box-en">duplicate</a>',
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

    def test_scanner_attaches_only_matching_product_candidates(self):
        reached = [row for row in self.results if row["status"] == "reached"]
        leads = [{"url": row["url"], "kandidaat_urls": [
            url for url in row["candidates"] if candidate_route(url)
        ], "reference_only": True, "evidence_class": "discovery_only",
            "onafhankelijk_bevestigd": False} for row in reached]
        store = {"domein": "keepseven.de", "url": "https://keepseven.de/", "fallback": []}
        unrelated = {"domein": "elsewhere.example", "url": "", "fallback": []}
        self.assertEqual(attach_discovered_routes([store, unrelated], leads), 1)
        self.assertEqual(store["url"], "https://keepseven.de/products/into-the-inkdark-collector-booster-box-en")
        self.assertEqual(store["fallback"], ["https://keepseven.de/"])
        self.assertEqual(unrelated["url"], "")

    def test_discovery_payload_cannot_confirm_stock(self):
        row = next(row for row in self.results if row["status"] == "reached")
        self.assertTrue(row["candidates"])
        shop = {"id": 1, "winkel": "Fixture", "land": "NL", "status": "onbekend"}
        findings = merge_vercel({row["url"].rstrip("/"): [shop]},
                                {"data": self.fixture["payload"]}, datetime.now(timezone.utc), None)
        self.assertEqual(findings, ([], []))
        self.assertEqual(shop["status"], "onbekend")
