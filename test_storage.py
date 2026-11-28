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
