import io
import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import combine_report as report


class RenderRetryTests(unittest.TestCase):
    def run_fetch(self, responses, elapsed=0):
        opener = Mock()
        opener.open.side_effect = responses
        clock = Mock(side_effect=[0, 0, elapsed, elapsed + 10])
        with patch.object(report, "build_opener", return_value=opener), \
             patch.object(report, "monotonic", clock), \
             patch.object(report, "sleep") as pause:
            result = report.fetch_render()
        return result, opener, pause

    def test_starting_recovers_first_cycle(self):
        ready = {"status": "ok", "winkels": [{"id": 1}]}
        result, opener, pause = self.run_fetch([
            io.BytesIO(b'{"status":"starting"}'),
            io.BytesIO(json.dumps(ready).encode()),
        ])
        self.assertEqual(result, ready)
        pause.assert_called_once_with(10)
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 35)

    def test_repeated_503_stops_after_one_retry(self):
        error = HTTPError("https://example.com", 503, "loading", {}, None)
        result, opener, _ = self.run_fetch([error, error])
        self.assertEqual(result, {"status": "error", "error": "HTTPError"})
        self.assertEqual(opener.open.call_count, 2)

    def test_late_starting_response_leaves_no_retry_budget(self):
        result, opener, pause = self.run_fetch(
            [io.BytesIO(b'{"status":"starting"}')], elapsed=40,
        )
        self.assertEqual(result["status"], "starting")
        opener.open.assert_called_once()
        pause.assert_not_called()
