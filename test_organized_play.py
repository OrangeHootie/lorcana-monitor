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

if __name__ == "__main__":
    unittest.main()
