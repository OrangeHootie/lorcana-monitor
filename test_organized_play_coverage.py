import csv
import json
import unittest
from pathlib import Path
from organized_play import link_evidence, championship_score

class CoverageTests(unittest.TestCase):
    def test_exact_baseline_and_offline_score(self):
        with open("lorcana_winkeldatabase.csv", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        ids = [0,1,2,3,4,5,6,7,8,9,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47,48,49,50,51,52,53,54,55,56,57,58,59,60,61,62,63,64,65,66,67,68,69,70,71,72,73,74,75,76,77,82,83,84,85,86,87,88,89,90,91,92,93,94,95,96,97,98,99,100,101,102,103,104,106,107,108,109,110,111,112,113,114,115,118,119,120,121,122,123,124,126,127,128,129,130,131,134,135,136,137,138,139,140,141,142,143,144,145,146,147,148,149,150,151,152,153,154,155,156,157,158,159,160,161,162,163,164,165,166,168,170,171,172,173,174,175,176,177,178,179,180,181,182,183,184,200,201,202,203,204,205,206,207,208,209,210,211,212,213,214,215,216,217,218,219,220,221,222,223,224,225,226,227,228,229,230,231,232,233,234,235,236,237,238,239,240,241,242,243,244,245,246,247]
        p0 = [0,1,2,4,5,9,14,16,17,19,20,21,23,25,26,27,29,32,33,36,37,39,40,42,43,52,68,69,72,73,74,77,93,121,141,148,153,154,158,180,181,212,216,226,227,228,229,230,234,236,238,239,241,242,243,244,245,246,247]
        evidence = json.loads(Path("organized_play_evidence.json").read_text())["stores"]
        linked, unresolved = link_evidence(rows, evidence)
        self.assertEqual(sorted(int(r["winkel_id"]) for r in linked), ids)
        self.assertEqual(sorted(int(r["winkel_id"]) for r in linked if r["fysieke_lgs_status"] == "ja"), p0)
        self.assertEqual(rows, [{k:v for k,v in r.items() if k != "organized_play_evidence"} for r in linked])
        before, after = [15 * bool(r.get("championship_gehouden_datum")) for r in rows], [championship_score(r) for r in linked]
        print("OFFLINE_COVERAGE", len(ids), len(p0), "score_changed", sum(a != b for a,b in zip(before,after)), "old_total", sum(before), "new_total", sum(after), "unresolved", len(unresolved))
        self.assertTrue(all(s in (0,5) for s in after))

    def test_persistent_unresolved(self):
        import tempfile
        from organized_play import write_unresolved
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "unresolved.json"
            write_unresolved(path, [{"event_id": "123"}])
            self.assertEqual(json.loads(path.read_text())["records"], [{"event_id": "123"}])
            write_unresolved(path, [])
            self.assertEqual(json.loads(path.read_text())["records"], [])

    def test_snapshot_failure_preserves_previous(self):
        import tempfile
        from unittest.mock import patch
        from organized_play import write_unresolved
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "snapshot.json"
            write_unresolved(path, [{"old": True}])
            with patch("os.replace", side_effect=OSError("interrupted")):
                with self.assertRaises(OSError):
                    write_unresolved(path, [{"new": True}])
            self.assertEqual(json.loads(path.read_text())["records"], [{"old": True}])
            self.assertEqual(list(Path(d).iterdir()), [path])

    def test_scan_order(self):
        import monitor
        stores = list(monitor.make_stores())
        old = sorted(stores, key=lambda s: (s.get("prioriteit") != "P0", -(monitor.allocation_score(s) - championship_score(s) + 15 * bool(s.get("championship_gehouden_datum")))))
        new = sorted(stores, key=monitor.store_priority)
        self.assertEqual(sorted(s["id"] for s in old), sorted(s["id"] for s in new))
        p0 = sum(s["prioriteit"] == "P0" for s in new)
        self.assertTrue(all(s["prioriteit"] == "P0" for s in new[:p0]))
        print("ORDER_METRIC", len(new), p0, "changed_positions", sum(a["id"] != b["id"] for a,b in zip(old,new)))

    def test_platform_parallel_and_false_positives(self):
        import monitor
        import threading
        from unittest.mock import patch
        barrier = threading.Barrier(2)
        class Response:
            def __init__(self, url): self.url = url
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def geturl(self): return self.url
            def read(self, size):
                barrier.wait(timeout=2)
                data = [{"name":"Unrelated booster", "permalink":"https://example.org/wrong", "is_purchasable":True, "is_in_stock":True}]
                if "suggest.json" in self.url:
                    data = {"resources":{"results":{"products":data}}}
                return json.dumps(data).encode()
        class Opener:
            def open(self, request, timeout): return Response(request.full_url)
        with patch.object(monitor, "build_opener", return_value=Opener()):
            self.assertEqual(monitor.platform_routes({"domein":"example.org"}), ([], []))
        self.assertEqual(barrier.n_waiting, 0)
        self.assertFalse(barrier.broken)
