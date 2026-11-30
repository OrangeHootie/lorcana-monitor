import unittest
from unittest.mock import Mock
from tempfile import TemporaryDirectory
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import patch
import json
import monitor
from supabase_storage import persist

class StorageTests(unittest.TestCase):
    def test_disabled_no_network(self):
        opener=Mock()
        self.assertEqual(persist("shop_state",[],{},opener)["status"],"disabled")
        opener.open.assert_not_called()
    def test_invalid_host_no_network(self):
        opener=Mock()
        env={"ENABLE_SUPABASE_STORAGE":"1","SUPABASE_URL":"https://example.com","SUPABASE_SERVICE_ROLE_KEY":"fake"}
        self.assertEqual(persist("shop_state",[],env,opener)["status"],"configuration_invalid")
        opener.open.assert_not_called()
    def test_network_failure_isolated(self):
        opener=Mock()
        opener.open.side_effect=TimeoutError()
        env={"ENABLE_SUPABASE_STORAGE":"1","SUPABASE_URL":"https://test.supabase.co","SUPABASE_SERVICE_ROLE_KEY":"fake"}
        self.assertEqual(persist("shop_state",[],env,opener),{"status":"error","type":"TimeoutError"})
    def test_signal_survives_subsequent_exception(self):
        with TemporaryDirectory() as d:
            path=Path(d)/"signals.jsonl"
            with patch.object(monitor,"SIGNAL_JOURNAL",path):
                try:
                    monitor.record_signal({"id":1,"status":"kans_open"},datetime.now(timezone.utc))
                    raise RuntimeError("simulated failure")
                except RuntimeError:
                    pass
            self.assertEqual(json.loads(path.read_text())["id"],1)

    def test_journal_recovers_after_process_kill(self):
        import os
        import signal
        import subprocess
        import sys

        cases = {
            "committed": (
                'monitor.record_signal({"id": 2, "status": "kans_open"}, now)',
                [1, 2, 3],
            ),
            "partial": (
                'with monitor.SIGNAL_JOURNAL.open("ab", buffering=0) as handle:\n'
                '    handle.write(b\'{"id": 2, "details": "\' + b"x" * 8192 + b"\\xc3")\n'
                '    os.fsync(handle.fileno())',
                [1, 3],
            ),
        }
        for scenario, (write, expected_ids) in cases.items():
            with self.subTest(scenario=scenario), TemporaryDirectory() as directory:
                journal = Path(directory) / "signals.jsonl"
                now = datetime.now(timezone.utc)
                prefix = (
                    "import os, signal, sys, monitor\n"
                    "from datetime import datetime, timezone\n"
                    "from pathlib import Path\n"
                    "monitor.SIGNAL_JOURNAL = Path(sys.argv[1])\n"
                    "now = datetime.now(timezone.utc)\n"
                )
                with patch.object(monitor, "SIGNAL_JOURNAL", journal), patch(
                    "supabase_storage.persist", return_value={"status": "disabled"}
                ):
                    monitor.record_signal({"id": 1, "status": "kans_open"}, now)
                    child = subprocess.run(
                        [sys.executable, "-c", prefix + write + "\nos.kill(os.getpid(), signal.SIGKILL)", str(journal)],
                        env=os.environ | {"ENABLE_SUPABASE_STORAGE": "0"},
                        timeout=10,
                    )
                    self.assertEqual(child.returncode, -signal.SIGKILL)
                    monitor.record_signal({"id": 3, "status": "kans_open"}, now)
                records = [json.loads(line) for line in journal.read_bytes().splitlines()]
                self.assertEqual([row["id"] for row in records], expected_ids)
