"""Offline prototype for coordinating fallback workers through one SQLite database.

Callers must pass the nominal scheduled round, including on retries. Sharing
the round ID alone does not coordinate workers with separate databases.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from math import isfinite
import json
import re
import sqlite3
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener
from uuid import uuid4

from supabase_storage import NoRedirect


def fallback_round_id(scheduled_for: datetime) -> str:
    """Map timestamps within the same nominal UTC hour to one fallback round."""
    if scheduled_for.utcoffset() is None:
        raise ValueError("The scheduled round must include a time zone")
    hour = scheduled_for.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return hour.isoformat(timespec="seconds")


class FallbackClaims:
    """Atomic claims, with expiring ownership and durable completion per round."""

    def __init__(self, database, clock=time.time):
        self.database = database
        self.clock = clock
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS fallback_claim (
                    round_id TEXT PRIMARY KEY NOT NULL,
                    token TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    completed INTEGER NOT NULL DEFAULT 0
                )
            """)

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            yield connection, self.clock()

    @staticmethod
    def _expires(now, lease_seconds):
        if not isfinite(lease_seconds) or lease_seconds <= 0:
            raise ValueError("Lease duration must be positive and finite")
        return now + lease_seconds

    def claim(self, round_id, lease_seconds):
        """Return the ownership token, or None for a claimed or completed round."""
        token = uuid4().hex
        with self._transaction() as (connection, now):
            result = connection.execute("""
                INSERT INTO fallback_claim (round_id, token, expires_at) VALUES (?, ?, ?)
                ON CONFLICT (round_id) DO UPDATE SET
                    token = excluded.token, expires_at = excluded.expires_at
                WHERE fallback_claim.completed = 0 AND fallback_claim.expires_at <= ?
            """, (round_id, token, self._expires(now, lease_seconds), now))
            return token if result.rowcount == 1 else None

    def renew(self, round_id, token, lease_seconds):
        """Extend current ownership before it expires."""
        with self._transaction() as (connection, now):
            result = connection.execute("""
                UPDATE fallback_claim SET expires_at = MAX(expires_at, ?)
                WHERE round_id = ? AND token = ? AND completed = 0 AND expires_at > ?
            """, (self._expires(now, lease_seconds), round_id, token, now))
            return result.rowcount == 1

    def complete(self, round_id, token):
        """Record completion only while the caller still owns the claim."""
        with self._transaction() as (connection, now):
            result = connection.execute("""
                UPDATE fallback_claim SET completed = 1
                WHERE round_id = ? AND token = ? AND completed = 0 AND expires_at > ?
            """, (round_id, token, now))
            return result.rowcount == 1

    def release(self, round_id, token):
        """Allow immediate retry after an owner has stopped unsuccessful work."""
        with self._transaction() as (connection, now):
            result = connection.execute("""
                DELETE FROM fallback_claim
                WHERE round_id = ? AND token = ? AND completed = 0 AND expires_at > ?
            """, (round_id, token, now))
            return result.rowcount == 1


class SupabaseFallbackClaims:
    """Optional server-side RPC adapter. Credentials stay in the runner."""

    def __init__(self, base_url, service_key, opener=None):
        base_url = base_url.rstrip("/")
        if not re.fullmatch(r"https://[a-z0-9]+\.supabase\.co", base_url) or not service_key:
            raise ValueError("Fallback coordinator configuration is invalid")
        self.base_url = base_url + "/rest/v1/rpc/"
        self.service_key = service_key
        self.opener = opener or build_opener(NoRedirect())

    def _invoke(self, function, payload):
        request = Request(self.base_url + function, data=json.dumps(payload).encode(),
                          headers={"apikey": self.service_key,
                                   "Authorization": "Bearer " + self.service_key,
                                   "Content-Type": "application/json"},
                          method="POST")
        for attempt in range(2):
            try:
                with self.opener.open(request, timeout=8) as response:
                    result = json.loads(response.read(1024))
                break
            except HTTPError as error:
                if attempt or error.code not in {502, 503, 504}:
                    raise
            except (TimeoutError, ConnectionError, URLError):
                if attempt:
                    raise
        if type(result) is not bool:
            raise ValueError("Invalid fallback coordinator response")
        return result

    def claim(self, round_id, lease_seconds):
        token = str(uuid4())
        granted = self._invoke("claim_preorder_fallback", {
            "p_round": round_id, "p_token": token, "p_lease_seconds": lease_seconds,
        })
        return token if granted else None

    def complete(self, round_id, token):
        return self._invoke("complete_preorder_fallback", {
            "p_round": round_id, "p_token": token,
        })
