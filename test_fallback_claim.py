from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from fallback_claim import FallbackClaims, fallback_round_id


class FallbackClaimTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "claims.db"
        self.now = 100
        self.register = FallbackClaims(self.database, lambda: self.now)
        self.other_worker = FallbackClaims(self.database, lambda: self.now)
        self.round_id = fallback_round_id(datetime.fromisoformat("2026-12-01T08:17:00+01:00"))

    def test_round_identity_uses_nominal_utc_hour(self):
        chatgpt = datetime.fromisoformat("2026-12-01T08:25:20+01:00")
        next_round = datetime.fromisoformat("2026-12-01T08:17:00+00:00")

        self.assertEqual(self.round_id, fallback_round_id(chatgpt))
        self.assertNotEqual(self.round_id, fallback_round_id(next_round))
        with self.assertRaises(ValueError):
            fallback_round_id(datetime(2026, 12, 1, 8, 17))

    def test_concurrent_workers_share_one_claim_and_keep_completion(self):
        barrier = Barrier(8)

        def attempt(_):
            worker = FallbackClaims(self.database, lambda: self.now)
            barrier.wait(timeout=5)
            return worker.claim(self.round_id, 30)

        with ThreadPoolExecutor(max_workers=8) as executor:
            winners = [token for token in executor.map(attempt, range(8)) if token]
        self.assertEqual(len(winners), 1)
        self.assertTrue(self.register.complete(self.round_id, winners[0]))

        self.now += 60
        reopened = FallbackClaims(self.database, lambda: self.now)
        self.assertIsNone(reopened.claim(self.round_id, 30))
        self.assertFalse(reopened.release(self.round_id, winners[0]))

    def test_expiry_allows_retry_and_rejects_stale_owner(self):
        old_token = self.register.claim(self.round_id, 10)
        self.now += 10

        self.assertFalse(self.register.complete(self.round_id, old_token))
        new_token = self.other_worker.claim(self.round_id, 10)
        self.assertIsNotNone(new_token)
        self.assertNotEqual(old_token, new_token)
        self.assertFalse(self.register.release(self.round_id, old_token))
        self.assertFalse(self.register.renew(self.round_id, old_token, 60))
        self.assertFalse(self.register.complete(self.round_id, old_token))
        self.assertIsNone(self.register.claim(self.round_id, 10))
        self.assertTrue(self.other_worker.complete(self.round_id, new_token))

    def test_renewal_and_explicit_release(self):
        token = self.register.claim(self.round_id, 10)
        self.now += 8
        self.assertTrue(self.register.renew(self.round_id, token, 10))
        self.now += 3
        self.assertIsNone(self.other_worker.claim(self.round_id, 10))

        self.assertTrue(self.register.release(self.round_id, token))
        self.assertIsNotNone(self.other_worker.claim(self.round_id, 10))

    def test_bad_lease_does_not_claim_round(self):
        for duration in (0, -1, float("inf"), float("nan")):
            with self.subTest(duration=duration), self.assertRaises(ValueError):
                self.register.claim(self.round_id, duration)
        self.assertIsNotNone(self.other_worker.claim(self.round_id, 10))
