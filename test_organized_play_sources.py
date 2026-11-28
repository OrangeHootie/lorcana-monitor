import csv
import json
import unittest
from pathlib import Path

class SourcesTests(unittest.TestCase):
    def test_candidate_sources(self):
        with open("lorcana_winkeldatabase.csv", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        ids = [r["winkel_id"] for r in rows]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len(ids), 220)
        index = {r["winkel_id"]: r for r in rows}
        a = json.loads(Path("organized_play_evidence.json").read_text())["stores"]
        b = json.loads(Path("organized_play_unresolved.json").read_text())["records"]
        for event in b:
            self.assertTrue(event["official_event_verified"])
            self.assertTrue(event["evidence_url"].startswith("https://tcg.ravensburgerplay.com/events/"))
            self.assertEqual(event["allocation"], "unknown")
            row = index[str(event["database_id"])]
            self.assertEqual(row["fysieke_lgs_bewijs_url"], event["evidence_url"])
            self.assertEqual(row["fysieke_lgs_status"], "ja")
            self.assertEqual(row["verzending_nederland"] == "ja", event["shipping_nl"] == "confirmed_policy")
            self.assertTrue(any(x["evidence_url"] == event["evidence_url"] and x["official_event_verified"] for x in a))
            if event["shipping_nl"] == "confirmed_policy":
                self.assertTrue(event["shipping_evidence_url"].startswith("https://"))
