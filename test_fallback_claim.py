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


class RemoteFallbackTests(unittest.TestCase):
    def setUp(self):
        import os
        from unittest.mock import patch
        import vercel_fallback

        self.fallback = vercel_fallback
        self.env = {
            "ENABLE_FALLBACK_CLAIMS": "1",
            "FALLBACK_SCHEDULED_FOR": "2026-12-01T08:17:00+01:00",
            "SUPABASE_URL": "https://claims.supabase.co",
            "SUPABASE_SERVICE_ROLE_KEY": "test-key",
            "VERCEL_FALLBACK_URL": vercel_fallback.URL,
            "VERCEL_AUTOMATION_BYPASS_SECRET": "test-bypass",
        }
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.now = 100
        self.coordinator = FallbackClaims(Path(directory.name) / "mock.db", lambda: self.now)
        environment = patch.dict(os.environ, self.env, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        backend = patch.object(vercel_fallback, "SupabaseFallbackClaims", return_value=self.coordinator)
        self.backend = backend.start()
        self.addCleanup(backend.stop)
        request = patch.object(vercel_fallback, "request_fallback", return_value={"status": "ok", "data": {}})
        self.request = request.start()
        self.addCleanup(request.stop)

    def test_equivalent_slots_invoke_fallback_once(self):
        import os

        first = self.fallback.check()
        os.environ["FALLBACK_SCHEDULED_FOR"] = "2026-12-01T07:25:20Z"
        self.assertEqual(self.fallback.check(),
                         {"status": "fallback_already_claimed", "round_id": first["round_id"]})
        self.assertEqual(first["status"], "ok")
        self.request.assert_called_once()

    def test_delayed_attempt_and_retry_keep_original_round(self):
        import os

        self.request.side_effect = [{"status": "error"}, {"status": "ok", "data": {}}]
        scheduled = datetime.fromisoformat(self.env["FALLBACK_SCHEDULED_FOR"])
        self.now = scheduled.timestamp() + 56 * 60  # execution fell in the next UTC hour
        first = self.fallback.check()
        self.now += 90
        os.environ["FALLBACK_SCHEDULED_FOR"] = "2026-12-01T07:25:20Z"
        retry = self.fallback.check()

        self.assertEqual(first["status"], "error")
        self.assertEqual(retry["status"], "ok")
        self.assertEqual(first["round_id"], "2026-12-01T07:00:00+00:00")
        self.assertEqual(retry["round_id"], first["round_id"])

        os.environ["FALLBACK_SCHEDULED_FOR"] = "2026-12-01T08:17:00Z"
        self.request.side_effect = None
        self.assertEqual(self.fallback.check()["round_id"], "2026-12-01T08:00:00+00:00")

    def test_missing_or_unqualified_schedule_stops_guarded_work(self):
        import os

        for value in (None, "2026-12-01T08:17:00", "invalid"):
            with self.subTest(value=value):
                if value is None:
                    os.environ.pop("FALLBACK_SCHEDULED_FOR", None)
                else:
                    os.environ["FALLBACK_SCHEDULED_FOR"] = value
                self.assertEqual(self.fallback.check()["status"], "fallback_guard_unavailable")
        self.backend.assert_not_called()
        self.request.assert_not_called()

    def test_failure_retains_claim_until_retry_is_safe(self):
        self.request.side_effect = [{"status": "error"}, {"status": "ok", "data": {}}]
        self.assertEqual(self.fallback.check()["status"], "error")
        self.assertEqual(self.fallback.check()["status"], "fallback_already_claimed")
        self.now += 90
        self.assertEqual(self.fallback.check()["status"], "ok")
        self.assertEqual(self.request.call_count, 2)

    def test_unavailable_guard_does_not_run_fallback(self):
        self.backend.side_effect = TimeoutError
        self.assertEqual(self.fallback.check()["status"], "fallback_guard_unavailable")
        self.request.assert_not_called()

    def test_lost_claim_does_not_publish_stale_data(self):
        def slow_request():
            self.now += 91
            return {"status": "ok", "data": {"stale": True}}

        self.request.side_effect = slow_request
        self.assertEqual(self.fallback.check(), {
            "status": "fallback_claim_lost", "round_id": "2026-12-01T07:00:00+00:00",
        })

    def test_guard_disabled_preserves_existing_path(self):
        import os

        del os.environ["ENABLE_FALLBACK_CLAIMS"]
        self.assertEqual(self.fallback.check(), {"status": "ok", "data": {}})
        self.backend.assert_not_called()


class SupabaseClaimAdapterTests(unittest.TestCase):
    def test_rpc_uses_same_token_and_requires_boolean_response(self):
        import json
        from unittest.mock import MagicMock
        from fallback_claim import SupabaseFallbackClaims

        opener = MagicMock()
        response = opener.open.return_value.__enter__.return_value
        response.read.side_effect = [b"true", b"false", b'{"ok": true}']
        claims = SupabaseFallbackClaims("https://claims.supabase.co", "test-key", opener)
        round_id = "2026-12-01T07:00:00+00:00"
        token = claims.claim(round_id, 90)
        self.assertFalse(claims.complete(round_id, token))
        with self.assertRaises(ValueError):
            claims.claim(round_id, 90)
        first, second, _ = [entry.args[0] for entry in opener.open.call_args_list]
        self.assertTrue(first.full_url.endswith("/rpc/claim_preorder_fallback"))
        self.assertTrue(second.full_url.endswith("/rpc/complete_preorder_fallback"))
        self.assertEqual(json.loads(first.data),
                         {"p_round": round_id, "p_token": token, "p_lease_seconds": 90})
        self.assertEqual(json.loads(second.data), {"p_round": round_id, "p_token": token})

    def test_rpc_retries_lost_response_with_same_token(self):
        from unittest.mock import MagicMock
        from urllib.error import URLError
        from fallback_claim import SupabaseFallbackClaims

        opener = MagicMock()
        response = opener.open.return_value.__enter__.return_value
        response.read.side_effect = [TimeoutError(), b"true", URLError("reset"), b"true"]
        claims = SupabaseFallbackClaims("https://claims.supabase.co", "test-key", opener)
        round_id = "2026-12-01T07:00:00+00:00"

        token = claims.claim(round_id, 90)
        self.assertTrue(claims.complete(round_id, token))
        requests = [entry.args[0] for entry in opener.open.call_args_list]
        self.assertEqual(len(requests), 4)
        self.assertEqual(requests[0].data, requests[1].data)
        self.assertEqual(requests[2].data, requests[3].data)
