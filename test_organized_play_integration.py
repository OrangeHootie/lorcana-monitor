import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import monitor

class IntegrationTests(unittest.TestCase):
    def compare(self, path):
        with patch.object(monitor, "load_organized_play_rows", side_effect=lambda rows: rows):
            baseline = list(monitor.make_stores())
        original = monitor.load_organized_play_rows
        with patch.object(monitor, "load_organized_play_rows", side_effect=lambda rows: original(rows, path)):
            actual = list(monitor.make_stores())
        self.assertEqual(baseline, [{k:v for k,v in r.items() if k != "organized_play_evidence"} | {"organized_play_evidence": []} for r in actual])
        self.assertEqual(len({r["id"] for r in actual}), len(actual))
        return actual

    def test_real_database(self):
        rows = self.compare(Path("organized_play_evidence.json"))
        matched = [r for r in rows if r["organized_play_evidence"]]
        self.assertTrue(matched)
        from organized_play import key
        for row in matched:
            for event in row["organized_play_evidence"]:
                self.assertEqual(key(row["winkel"], row["land"]), key(event["name"], event["country"]))

    def test_missing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(any(r["organized_play_evidence"] for r in self.compare(Path(d)/"missing.json")))

    def test_corrupt(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"bad.json"
            p.write_text("{", encoding="utf-8")
            self.assertFalse(any(r["organized_play_evidence"] for r in self.compare(p)))

    def test_invalid_types(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"bad.json"
            for value in ('{"stores": {}}', '{"stores": [42]}', '{"stores": [{"name": []}]}'):
                with self.subTest(value=value):
                    p.write_text(value, encoding="utf-8")
                    self.assertFalse(any(r["organized_play_evidence"] for r in self.compare(p)))

if __name__ == "__main__":
    unittest.main()
