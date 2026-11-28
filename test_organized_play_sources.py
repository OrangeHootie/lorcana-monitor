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
        audit = json.loads(Path("organized_play_unresolved.json").read_text())
        b = audit["records"] + audit.get("resolved_records", [])
        for event in b:
            self.assertIsInstance(event["official_event_verified"], bool)
            self.assertTrue(event["evidence_url"].startswith("https://tcg.ravensburgerplay.com/events/"))
            self.assertEqual(event["allocation"], "unknown")
            row = index[str(event["database_id"])]
            self.assertEqual(row["fysieke_lgs_bewijs_url"], event["evidence_url"])
            self.assertEqual(row["controleprioriteit"], "P0")
            self.assertEqual(row["verzending_nederland"] == "ja", event["shipping_nl"] == "confirmed_policy")
            self.assertTrue(any(x["evidence_url"] == event["evidence_url"] and x["official_event_verified"] == event["official_event_verified"] for x in a))
            if event["shipping_nl"] == "confirmed_policy":
                self.assertTrue(event["shipping_evidence_url"].startswith("https://"))

    def test_event_ids_and_registration(self):
        stores = json.loads(Path("organized_play_evidence.json").read_text())["stores"]
        ids = [r["event_id"] for r in stores]
        self.assertEqual(len(ids), len(set(ids)))
        for r in stores:
            self.assertEqual(r["event_id"], r["evidence_url"].rsplit("/", 1)[-1])
            if r.get("held_result_verified") is True:
                self.assertIs(r["official_event_verified"], True)
                self.assertEqual(r["event_held_status"], "confirmed")
                self.assertEqual(r["held_evidence_url"], r["evidence_url"])
            else:
                self.assertEqual(r["event_held_status"], "unknown")
            if r.get("registered_players") == 0:
                self.assertEqual(r["registration_status"], "zero_players_listed")
