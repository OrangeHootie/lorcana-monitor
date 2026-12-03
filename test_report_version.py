import io
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import report_version as version


class ReportVersionTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        previous = Path.cwd()
        os.chdir(workspace.name)
        self.addCleanup(os.chdir, previous)
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.com")
        Path("runs").mkdir()
        Path(version.DATABASE).write_bytes(b"original database bytes\n")
        Path(version.CONFIG_FILES[-1]).write_text('{"routes":[]}', encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "Scanner fixture")
        self.scanner = self.git("rev-parse", "HEAD")
        self.report = {"code_commit": self.scanner, "winkels": [{"id": 1}], "rapport_utc": "existing timestamp"}

    def git(self, *args):
        return subprocess.check_output(["git", *args], text=True).strip()

    def backlog(self):
        return {"batch_history": [
            {"batch": "025", "status": "completed", "implemented_action_ids": ["VERSION-01"],
             "verification": {"ci": "success", "github_run_id": 123, "code_commit": self.scanner}},
            {"batch": "026", "status": "completed", "verification": {"ci": "not_triggered"}},
            {"batch": "027", "status": "ready_for_manual_start"},
        ]}

    def test_archive_then_hourly_scan_use_same_batches_and_input_bytes(self):
        path = Path(version.BACKLOG)
        path.write_text(json.dumps(self.backlog()), encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "Archive a completed batch")
        self.git("update-ref", version.DEVELOPMENT, "HEAD")
        self.git("update-ref", version.PRODUCTION, self.scanner)
        Path(version.DATABASE).write_bytes(b"post-scan mutations")

        saved = Path("runs/latest-report.json")
        archive = self.report.copy()
        version.add_version_overview(archive)
        version.write_report(saved, archive)
        hourly = self.report.copy()
        version.add_version_overview(hourly, hourly=True)
        synced = json.loads(saved.read_text(encoding="utf-8"))
        self.assertIsNone(synced["version_sync"]["production_report_scanner_commit"])
        self.assertEqual(hourly["version_sync"]["production_report_scanner_commit"], self.scanner)
        self.assertEqual(synced | {"version_sync": synced["version_sync"] | {
            "production_report_scanner_commit": self.scanner
        }}, hourly)
        self.assertEqual(synced["winkels"], self.report["winkels"])
        self.assertEqual(synced["rapport_utc"], self.report["rapport_utc"])
        meta = synced["version_sync"]
        self.assertEqual(meta["latest_completed_batch"], "026")
        self.assertEqual(meta["latest_validated_batch"], "025")
        self.assertIsNone(meta["latest_released_batch"])
        self.assertEqual(meta["ci"]["latest_batch_status"], "not_triggered")
        self.assertEqual(meta["ci"]["last_successful_run_id"], 123)
        self.assertEqual(meta["database_sha256"], version.sha256(b"original database bytes\n"))
        self.assertEqual(meta["not_operational_optimizations"], ["VERSION-01"])
        self.assertEqual(meta["sync_status"], "current")

    def test_release_needs_main_ledger_and_scanner_ancestry(self):
        # A hypothetical development release declaration takes no effect until on main.
        Path(version.BACKLOG).write_text(json.dumps(self.backlog()), encoding="utf-8")
        ledger = {"releases": [{"batch": "025", "implementation_commit": self.scanner}]}
        Path(version.RELEASES).write_text(json.dumps(ledger), encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "Add release fixture")
        self.git("update-ref", version.PRODUCTION, self.scanner)
        report = self.report.copy()
        version.add_version_overview(report)
        self.assertEqual(report["version_sync"]["operational_optimizations"], [])

        self.git("update-ref", version.PRODUCTION, "HEAD")
        with patch.object(version, "git_json", wraps=version.git_json) as read:
            version.add_version_overview(report)
        read.assert_any_call(version.PRODUCTION, version.RELEASES)
        self.assertIsNone(report["version_sync"]["latest_released_batch"])

        report["code_commit"] = self.git("rev-parse", "HEAD")
        accepted = version.version_overview(report, self.backlog(), ledger, {}, hourly=True)
        self.assertEqual(accepted["latest_released_batch"], "025")
        self.assertEqual(accepted["operational_optimizations"], ["VERSION-01"])
        missing_commit = report | {"code_commit": "0" * 40}
        rejected = version.version_overview(missing_commit, self.backlog(), ledger, {}, hourly=True)
        self.assertIsNone(rejected["latest_released_batch"])
        self.assertEqual(rejected["not_operational_optimizations"], ["VERSION-01"])

    def test_approved_release_is_distinct_from_older_product_report(self):
        old = self.scanner
        Path(version.DATABASE).write_bytes(b"release inputs")
        self.git("commit", "-qam", "New implementation")
        released = self.git("rev-parse", "HEAD")
        ledger = {"releases": [{"batch": "027", "implementation_commit": released}]}
        meta = version.version_overview(self.report, self.backlog(), ledger,
                                       {"code_commit": old}, hourly=False)
        self.assertEqual(meta["release_ledger_status"], "available")
        self.assertEqual(meta["production_report_scanner_commit"], old)
        self.assertEqual(meta["latest_approved_release"], {
            "batch": "027", "implementation_commit": released,
            "observed_in_production_report": False,
        })
        self.assertIsNone(meta["latest_released_batch"])

        current = version.version_overview(self.report, self.backlog(), ledger,
                                          {"code_commit": released}, hourly=False)
        self.assertTrue(current["latest_approved_release"]["observed_in_production_report"])
        unavailable = version.version_overview(self.report, self.backlog(), None,
                                              {"code_commit": old}, hourly=False)
        self.assertEqual(unavailable["release_ledger_status"], "unavailable")
        self.assertIsNone(unavailable["latest_approved_release"])

    def test_unavailable_or_incomplete_ledger_cannot_break_hourly_report(self):
        for value in ("{", "[]", '{"releases":[null, {"batch":"133"}]}'):
            with self.subTest(value=value):
                Path(version.RELEASES).write_text(value, encoding="utf-8")
                self.git("add", version.RELEASES)
                self.git("commit", "-qm", "Write incomplete release register")
                report = self.report.copy()
                version.add_version_overview(report, hourly=True)
                self.assertIsNone(report["version_sync"]["latest_approved_release"])

    def test_production_entrypoint_writes_versions_and_preserves_shop_rows(self):
        import runpy
        from urllib.error import URLError
        import monitor  # Keep the scanner import available after the fixture changes cwd.

        source_dir = Path(__file__).resolve().parent
        direct = {"totaal": 1, "direct_geprobeerd": 1, "winkels": [
            {"id": 1, "winkel": "Fixture", "land": "NL", "status": "onbekend",
             "url": "https://example.com/", "eigen_site": True},
        ]}
        Path("runs/latest-direct.json").write_text(json.dumps(direct), encoding="utf-8")
        Path("runs/latest-vercel.json").write_text("{}", encoding="utf-8")
        ledger = {"releases": [{"batch": "133", "implementation_commit": self.scanner}]}
        Path(version.RELEASES).write_text(json.dumps(ledger), encoding="utf-8")
        self.git("add", version.RELEASES)
        self.git("commit", "-qm", "Write release fixture")
        scanner = self.git("rev-parse", "HEAD")
        # Use the actual writer and merge with a locally simulated Render error.
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "GITHUB_RUN_ID": "fixture"}), patch(
            "urllib.request.build_opener", side_effect=URLError("fixture")
        ):
            runpy.run_path(str(source_dir / "combine_report.py"), run_name="__main__")
        report = json.loads(Path("runs/latest-report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["github_run_id"], "fixture")
        self.assertEqual(report["code_commit"], scanner)
        self.assertEqual([row["id"] for row in report["winkels"]], [1])
        self.assertEqual(report["render_status"], "error")
        self.assertEqual(report["version_sync"]["production_report_scanner_commit"], scanner)
        self.assertTrue(report["version_sync"]["latest_approved_release"]["observed_in_production_report"])

    def test_missing_development_ref_does_not_interrupt_hourly_report(self):
        report = self.report.copy()
        version.add_version_overview(report, hourly=True)
        self.assertEqual(report["version_sync"]["sync_status"], "backlog_unavailable")
        self.assertEqual(report["version_sync"]["scanner_commit"], self.scanner)
        self.assertIsNone(report["version_sync"]["latest_completed_batch"])

    def test_revert_release_restores_scanner_inputs_and_clears_operational_metadata(self):
        database = Path(version.DATABASE)
        database.write_bytes(b"released database bytes\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Implement scanner change")
        implementation = self.git("rev-parse", "HEAD")

        backlog = self.backlog()
        backlog["batch_history"][0]["verification"]["code_commit"] = implementation
        Path(version.BACKLOG).write_text(json.dumps(backlog), encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "Archive validated implementation")
        self.git("update-ref", version.DEVELOPMENT, "HEAD")
        self.git("checkout", "--detach", self.scanner)
        self.git("cherry-pick", "--ff", implementation)
        Path(version.RELEASES).write_text(json.dumps({"releases": [
            {"batch": "025", "implementation_commit": implementation}
        ]}), encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "Approve fixture release")
        release = self.git("rev-parse", "HEAD")
        self.assertTrue(version.ancestor(implementation, release))
        released = self.report | {"code_commit": release}
        version.add_version_overview(released, hourly=True)
        self.assertEqual(released["version_sync"]["latest_released_batch"], "025")
        self.assertEqual(released["version_sync"]["operational_optimizations"], ["VERSION-01"])
        self.assertEqual(released["version_sync"]["database_sha256"],
                         version.sha256(b"released database bytes\n"))

        self.git("revert", "--no-edit", release, implementation)
        rollback = self.git("rev-parse", "HEAD")
        self.assertTrue(version.ancestor(implementation, rollback))
        self.assertEqual(self.git("rev-parse", "HEAD^{tree}"),
                         self.git("rev-parse", self.scanner + "^{tree}"))
        restored = self.report | {"code_commit": rollback}
        version.add_version_overview(restored, hourly=True)
        meta = restored["version_sync"]
        self.assertEqual(meta["scanner_commit"], rollback)
        self.assertEqual(meta["database_sha256"], version.sha256(b"original database bytes\n"))
        self.assertEqual(meta["operational_optimizations"], [])
        self.assertEqual(meta["not_operational_optimizations"], ["VERSION-01"])
        self.assertIsNone(meta["latest_released_batch"])
        self.assertEqual(meta["latest_validated_batch"], "025")
        self.assertEqual(restored["winkels"], self.report["winkels"])


class ProductionRenderRetryTests(unittest.TestCase):
    def fetch(self, handler, oversleep=0):
        import combine_report as report

        self.elapsed = 0
        opener = Mock()
        opener.open.side_effect = handler

        def pause(seconds):
            self.elapsed += seconds + oversleep

        with patch.object(report, "build_opener", return_value=opener), patch.object(
            report, "monotonic", side_effect=lambda: self.elapsed
        ), patch.object(report, "sleep", side_effect=pause):
            result = report.fetch_render()
        return result, opener.open.call_count

    def test_measured_startup_windows(self):
        for ready_at in (7.2, 9.3, 9.5, 10.5):
            with self.subTest(ready_at=ready_at):
                def handler(*args, timeout):
                    self.assertLessEqual(self.elapsed + timeout, 45)
                    data = {"status": "starting"} if self.elapsed < ready_at else {
                        "status": "ok", "winkels": [],
                    }
                    return io.BytesIO(json.dumps(data).encode())

                result, calls = self.fetch(handler)
                self.assertEqual((result["status"], calls, self.elapsed), ("ok", 2, 15))

    def test_503_retries_once_but_other_http_errors_do_not(self):
        for status, expected in ((503, 2), (403, 1)):
            with self.subTest(status=status):
                def handler(*args, **kwargs):
                    raise HTTPError("https://example.com/health", status, "fixture", {}, None)

                result, calls = self.fetch(handler)
                self.assertEqual((result["status"], calls), ("error", expected))

    def test_slow_initial_response_leaves_no_retry_budget(self):
        def handler(*args, **kwargs):
            self.elapsed = 31
            return io.BytesIO(b'{"status":"starting"}')

        result, calls = self.fetch(handler)
        self.assertEqual((result["status"], calls), ("starting", 1))

    def test_retry_oversleep_does_not_issue_late_request(self):
        result, calls = self.fetch(
            lambda *a, **k: io.BytesIO(b'{"status":"starting"}'), oversleep=31,
        )
        self.assertEqual((result["status"], calls), ("starting", 1))

    def test_retry_result_still_requires_fresh_evidence_in_merge(self):
        import combine_report as report

        for age in (2, 901):
            with self.subTest(age=age):
                payload = {
                    "status": "ok",
                    "einde_utc": (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat(),
                    "winkels": [],
                }

                def handler(*args, **kwargs):
                    return io.BytesIO(json.dumps(payload if self.elapsed else {"status": "starting"}).encode())

                result, calls = self.fetch(handler)
                merged = report.merge({"totaal": 0, "direct_geprobeerd": 0, "winkels": []},
                                      {}, "fixture", result)
                self.assertEqual(calls, 2)
                self.assertEqual(merged["render_status"], "ok" if age == 2 else "stale_or_invalid")

    def test_malformed_payload_cannot_break_merge(self):
        result, calls = self.fetch(lambda *a, **k: io.BytesIO(b'[]'))
        self.assertEqual((result["error"], calls), ("InvalidPayload", 1))
