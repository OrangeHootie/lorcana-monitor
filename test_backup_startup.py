import threading
import unittest
from unittest.mock import patch

import backup_monitor as backup


class StartupTests(unittest.TestCase):
    def test_blocked_first_fetch_exposes_stage_and_timeout(self):
        entered = threading.Event()
        resume = threading.Event()

        def stalled(*args, **kwargs):
            entered.set()
            resume.wait(2)
            raise TimeoutError()

        with patch.object(backup, "state", {"status": "starting", "winkels": []}), \
             patch.object(backup, "urlopen", stalled), \
             patch.object(backup.time, "sleep", side_effect=SystemExit):
            worker = threading.Thread(target=backup.cycle, daemon=True)
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                with backup.lock:
                    self.assertEqual(backup.state["stage"], "database_fetch")
                    self.assertEqual(backup.state["status"], "starting")
                    self.assertEqual(backup.state["winkels"], [])
            finally:
                resume.set()
                worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(backup.state["error"], "TimeoutError")
            self.assertEqual(backup.state["stage"], "database_fetch")
