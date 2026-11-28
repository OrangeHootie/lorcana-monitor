import unittest
from organized_play import normalize_name, link_evidence

class OrganizedPlayTests(unittest.TestCase):
    def setUp(self):
        self.row = {"winkel": "Card&Crunch", "land": "BE", "id": 62, "prioriteit": "P0"}
        self.event = {"name": "Card & Crunch", "country": "BE", "event_date": "2026-09-13", "evidence_url": "https://example.org/event/1"}

    def test_normalization(self):
        self.assertEqual(normalize_name(" CARD & Crunch "), normalize_name("Card&Crunch"))

    def test_country(self):
        rows, unresolved = link_evidence([self.row], [dict(self.event, country="NL")])
        self.assertEqual(rows, [self.row])
        self.assertEqual(len(unresolved), 1)

    def test_deduplication(self):
        rows, unresolved = link_evidence([self.row], [self.event, self.event])
        self.assertEqual(rows[0]["organized_play_evidence"], [self.event])
        self.assertEqual(unresolved, [])

    def test_ambiguous(self):
        rows, unresolved = link_evidence([self.row, dict(self.row, id=63)], [self.event])
        self.assertEqual(len(rows), 2)
        self.assertTrue(all("organized_play_evidence" not in r for r in rows))
        self.assertEqual(unresolved, [self.event])

    def test_preservation(self):
        other = {"winkel": "Other", "land": "NL", "id": 99}
        rows, unresolved = link_evidence([self.row, other], [self.event])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1], other)
        self.assertEqual({k: rows[0][k] for k in self.row}, self.row)
        self.assertNotIn("organized_play_evidence", self.row)

    def test_multiple_events(self):
        second = dict(self.event, event_date="2026-10-01", evidence_url="https://example.org/event/2")
        rows, unresolved = link_evidence([self.row], [self.event, second])
        self.assertEqual(rows[0]["organized_play_evidence"], [self.event, second])

    def test_official_duplicate(self):
        e = dict(self.event, evidence_url="https://tcg.ravensburgerplay.com/events/123", event_id="123")
        rows, unresolved = link_evidence([self.row], [e, dict(e, evidence_url=e["evidence_url"] + "?x=1")])
        self.assertEqual(len(rows[0]["organized_play_evidence"]), 1)

    def test_official_conflict(self):
        e = dict(self.event, evidence_url="https://tcg.ravensburgerplay.com/events/123")
        rows, unresolved = link_evidence([self.row], [e, dict(e, country="NL")])
        self.assertEqual(len(unresolved), 2)
        self.assertNotIn("organized_play_evidence", rows[0])

    def test_championship_score(self):
        from organized_play import championship_score
        e = {"official_event_verified": True, "event_held_status": "unknown", "evidence_url": "https://tcg.ravensburgerplay.com/events/123"}
        self.assertEqual(championship_score({"organized_play_evidence": [e]}), 5)
        self.assertEqual(championship_score({"organized_play_evidence": [dict(e, official_event_verified=False)]}), 0)
        self.assertEqual(championship_score({"organized_play_evidence": [dict(e, event_held_status="confirmed", held_evidence_url=e["evidence_url"], held_result_verified=True)]}), 15)

    def test_bad_official_claims(self):
        for url in ("https://tcg.ravensburgerplay.com.evil.org/events/123", "https://[broken", "http://tcg.ravensburgerplay.com/events/123", "https://tcg.ravensburgerplay.com/events/", "https://tcg.ravensburgerplay.com/events/１２３"):
            e = dict(self.event, evidence_url=url, official_event_verified=True)
            rows, unresolved = link_evidence([self.row], [e])
            self.assertEqual(unresolved, [e])
            self.assertEqual(rows, [self.row])

    def test_mismatch_and_classification_conflict(self):
        e = dict(self.event, evidence_url="https://tcg.ravensburgerplay.com/events/123", event_id="123", official_event_verified=True)
        for other in (dict(e, official_event_verified=False), dict(e, event_held_status="confirmed")):
            rows, unresolved = link_evidence([self.row], [e, other])
            self.assertEqual(len(unresolved), 2)
        self.assertEqual(link_evidence([self.row], [dict(e, event_id="999")])[0], [self.row])

    def test_legacy_date_not_result(self):
        from organized_play import championship_score
        self.assertEqual(championship_score({"championship_gehouden_datum": "2026-09-05"}), 0)

if __name__ == "__main__":
    unittest.main()
