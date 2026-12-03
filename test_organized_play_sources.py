import csv
import json
import unittest
from pathlib import Path

class SourcesTests(unittest.TestCase):
    def test_verified_prereleases_are_reported_without_championship_points(self):
        from monitor import make_stores, report_event_evidence
        from organized_play import championship_score

        stores = {store["id"]: store for store in make_stores()}
        samples = ((90, "1008144", "NL"), (266, "1007178", "BE"),
                   (308, "1229661", "DE"), (310, "1000019", "DE"))
        for shop_id, event_id, country in samples:
            with self.subTest(shop_id=shop_id):
                store = stores[shop_id]
                self.assertEqual(store["land"], country)
                events = store["organized_play_evidence"]
                prerelease, = [event for event in events if event["event_id"] == event_id]
                self.assertEqual(championship_score({"organized_play_evidence": [prerelease]}), 0)
                self.assertEqual(championship_score(store), championship_score({
                    "organized_play_evidence": [event for event in events if event is not prerelease],
                }))
                reported, = [event for event in report_event_evidence(store) if event["event_id"] == event_id]
                self.assertEqual(reported["event_type"], "prerelease")
                self.assertFalse(reported["held_result_verified"])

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
