"""Integration checks against a disposable PostgreSQL instance.

Invoke with the psql command prefix as arguments. The runner must use a fresh
test database and an administrative account to create the test roles.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from threading import Barrier
from uuid import uuid4


def check(prefix):
    command = [*prefix, "-X", "-qAt", "-v", "ON_ERROR_STOP=1"]
    round_id = "2026-12-01T07:00:00+00:00"
    retry_round = "2026-12-01T08:00:00+00:00"

    def run(sql, role="postgres", *, denied=False):
        result = subprocess.run(command, input=f"SET ROLE {role};\n{sql}\n",
                                text=True, capture_output=True, timeout=15)
        if denied:
            assert result.returncode != 0 and "permission denied" in result.stderr, result.stderr
        else:
            assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    def claim(slot, token, seconds=60, role="service_role"):
        return run(f"SELECT public.claim_preorder_fallback('{slot}', '{token}', {seconds});", role)

    def complete(slot, token):
        return run(f"SELECT public.complete_preorder_fallback('{slot}', '{token}');", "service_role")

    assert run("SELECT to_regclass('public.preorder_fallback_claim') IS NULL;") == "t"
    run("CREATE ROLE anon; CREATE ROLE authenticated; CREATE ROLE service_role BYPASSRLS; CREATE ROLE unrelated;")
    run(Path(__file__).with_name("fallback_claim.sql").read_text(encoding="utf-8"))
    print("PostgreSQL", run("SHOW server_version;"), flush=True)

    tokens = [uuid4() for _ in range(8)]
    barrier = Barrier(len(tokens))

    def compete(token):
        barrier.wait(timeout=10)
        return token, claim(round_id, token)

    with ThreadPoolExecutor(max_workers=len(tokens)) as pool:
        results = list(pool.map(compete, tokens))
    winners = [token for token, granted in results if granted == "t"]
    assert len(winners) == 1, results
    winner = winners[0]
    expiry_query = f"SELECT expires_at FROM public.preorder_fallback_claim WHERE round_id = '{round_id}';"
    initial_expiry = run(expiry_query)
    assert claim(round_id, winner, 300) == "t"
    assert run(expiry_query) == initial_expiry
    assert complete(round_id, uuid4()) == "f"
    assert complete(round_id, winner) == "t"
    assert complete(round_id, winner) == "t"
    assert claim(round_id, winner) == "f"
    assert claim(round_id, uuid4()) == "f"
    print("Concurrent claims, lost response replay and completed-round deduplication: OK", flush=True)

    stale, replacement = uuid4(), uuid4()
    assert claim(retry_round, stale, 1) == "t"
    run("SELECT pg_sleep(1.1);")
    assert complete(retry_round, stale) == "f"
    assert claim(retry_round, replacement) == "t"
    assert complete(retry_round, stale) == "f"
    assert complete(retry_round, replacement) == "t"
    assert claim("2026-12-01T08:02:00+00:00", uuid4()) == "f"
    assert claim("2026-12-01T09:00:00+00:00", uuid4(), 0) == "f"
    assert claim("2026-12-01T09:00:00+00:00", uuid4(), 301) == "f"
    print("Lease expiry, stale owner rejection and input validation: OK", flush=True)

    for role in ("anon", "authenticated", "unrelated"):
        run("SELECT * FROM public.preorder_fallback_claim;", role, denied=True)
        run(f"SELECT public.claim_preorder_fallback('{round_id}', '{winner}', 60);", role, denied=True)
        run(f"SELECT public.complete_preorder_fallback('{round_id}', '{winner}');", role, denied=True)
    assert run("SELECT count(*) FROM public.preorder_fallback_claim;", "service_role") == "2"
    assert run("SELECT relrowsecurity FROM pg_class WHERE oid = 'public.preorder_fallback_claim'::regclass;") == "t"
    print("Anonymous, authenticated and unrelated access denied; service role and RLS verified", flush=True)


if __name__ == "__main__":
    check(sys.argv[1:] or ["psql"])
