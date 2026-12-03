from datetime import datetime, timezone
from unittest import TestCase

from scan_slot import already_scanned


class ScanSlotTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 3, 8, 47, tzinfo=timezone.utc)
        self.complete = {
            "scan_onvolledig": False,
            "github_run_id": "4242",
            "totaal": 212,
            "direct_geprobeerd": 212,
            "einde_utc": "2026-12-03T08:19:00+00:00",
            "rapport_utc": "2026-12-03T08:19:01+00:00",
        }

    def test_completed_same_hour_skips_recovery(self):
        self.assertTrue(already_scanned(self.complete, self.now))

    def test_older_scan_does_not_skip_even_if_published_this_hour(self):
        self.assertFalse(already_scanned(
            self.complete | {"einde_utc": "2026-12-03T07:59:58Z"}, self.now
        ))

    def test_missing_partial_invalid_and_future_reports_do_not_skip(self):
        for changes in (
            {"scan_onvolledig": True}, {"direct_geprobeerd": 211}, {"totaal": 0},
            {"github_run_id": ""}, {"einde_utc": "2026-12-03T08:19:00"},
            {"rapport_utc": "2026-12-03T08:48:00+00:00"},
            {"rapport_utc": "2026-12-03T08:18:00+00:00"},
        ):
            with self.subTest(changes=changes):
                self.assertFalse(already_scanned(self.complete | changes, self.now))
        self.assertFalse(already_scanned({}, self.now))
