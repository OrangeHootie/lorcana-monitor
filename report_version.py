"""Version metadata for the archived and hourly combined preorder reports."""
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

BACKLOG = "optimization_backlog.json"
RELEASES = "runs/operational-release.json"
DATABASE = "lorcana_winkeldatabase.csv"
CONFIG_FILES = (
    ".github/workflows/lorcana-preorder.yml",
    "organized_play_evidence.json",
    "runs/2026-11-28-product-discovery-sources.json",
    "vercel-discovery/sources.json",
    "runs/2026-11-27-eenmalige-preorderproef.csv",
    "runs/product-route-cache.json",
)
DEVELOPMENT = "refs/remotes/origin/intelligence-3-public-signals"
PRODUCTION = "refs/remotes/origin/main"
SHA = re.compile(r"[0-9a-f]{40}")


def git_blob(revision, path):
    result = subprocess.run(
        ["git", "show", f"{revision}:{path}"], capture_output=True, check=False,
    )
    return result.stdout if result.returncode == 0 else None


def git_json(revision, path):
    raw = git_blob(revision, path)
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError):
        return None
    return value if isinstance(value, dict) else None


def ancestor(commit, revision):
    if not all(isinstance(sha, str) and SHA.fullmatch(sha) for sha in (commit, revision)):
        return False
    return subprocess.run(
        ["git", "merge-base", "--is-ancestor", commit, revision],
        capture_output=True, check=False,
    ).returncode == 0


def sha256(content):
    return hashlib.sha256(content).hexdigest() if content is not None else None


def scan_versions(report):
    commit = report.get("code_commit")
    if not isinstance(commit, str) or not SHA.fullmatch(commit):
        return {"scanner_commit": None, "database_sha256": None, "configuration_version": None}
    config = {path: sha256(git_blob(commit, path)) for path in CONFIG_FILES}
    return {
        "scanner_commit": commit,
        "scanner_source_sha256": sha256(git_blob(commit, "monitor.py")),
        "database_sha256": sha256(git_blob(commit, DATABASE)),
        "configuration_version": sha256(json.dumps(config, sort_keys=True).encode()) if any(config.values()) else None,
    }


def release_entries(release_ledger):
    releases = (release_ledger or {}).get("releases", [])
    if not isinstance(releases, list):
        return []
    return [
        entry for entry in releases
        if isinstance(entry, dict)
        and isinstance(entry.get("batch"), str)
        and isinstance(entry.get("implementation_commit"), str)
        and SHA.fullmatch(entry["implementation_commit"])
    ]


def latest_approved_release(release_ledger, production_commit):
    for entry in reversed(release_entries(release_ledger)):
        commit = entry["implementation_commit"]
        batch = entry["batch"]
        return {
            "batch": batch,
            "implementation_commit": commit,
            "observed_in_production_report": (
                ancestor(commit, production_commit)
                if isinstance(production_commit, str) and SHA.fullmatch(production_commit)
                else None
            ),
        }
    return None


def version_overview(report, backlog, release_ledger, production_report, *, hourly):
    completed = [batch for batch in backlog.get("batch_history", []) if batch.get("status") == "completed"]
    latest = completed[-1] if completed else {}
    validated, passed, implemented = [], [], {}
    for entry in completed:
        verification = entry.get("verification", {})
        commit = verification.get("code_commit")
        ci_passed = verification.get("ci") == "success" and isinstance(commit, str) and SHA.fullmatch(commit)
        if ci_passed:
            passed.append(entry)
        if ci_passed or verification.get("validation") == "verified":
            validated.append(entry)
        if isinstance(commit, str) and SHA.fullmatch(commit):
            for action in entry.get("implemented_action_ids", entry.get("closed_action_ids", [])):
                implemented[action] = (entry, commit, bool(ci_passed))

    # Only the release ledger read from main can authorize a production batch.
    production_commit = (report if hourly else production_report).get("code_commit")
    approved = {(release["batch"], release["implementation_commit"])
                for release in release_entries(release_ledger)}
    live, pending = [], []
    ancestry_cache = {}
    for action, (entry, commit, ci_passed) in implemented.items():
        batch_id = entry["batch"]
        if ci_passed and (batch_id, commit) in approved:
            if commit not in ancestry_cache:
                ancestry_cache[commit] = ancestor(commit, production_commit)
            if ancestry_cache[commit]:
                live.append((action, batch_id))
                continue
        pending.append(action)

    last_ci = passed[-1] if passed else {}
    return {
        "schema_version": 1,
        "production_report_scanner_commit": production_commit,
        "release_ledger_status": "available" if release_ledger is not None else "unavailable",
        "latest_approved_release": latest_approved_release(release_ledger, production_commit),
        "latest_completed_batch": latest.get("batch"),
        "latest_validated_batch": validated[-1]["batch"] if validated else None,
        "latest_released_batch": next((entry["batch"] for entry in reversed(completed)
                                       if any(batch == entry["batch"] for _, batch in live)), None),
        **scan_versions(report),
        "ci": {
            "latest_batch_status": latest.get("verification", {}).get("ci", "unknown"),
            "last_successful_batch": last_ci.get("batch"),
            "last_successful_run_id": last_ci.get("verification", {}).get("github_run_id"),
            "last_successful_commit": last_ci.get("verification", {}).get("code_commit"),
        },
        "operational_optimizations": sorted(action for action, _ in live),
        "not_operational_optimizations": sorted(pending),
    }


def add_version_overview(report, *, hourly=False):
    revision = "HEAD" if hourly else PRODUCTION
    backlog_ref = subprocess.run(
        ["git", "rev-parse", "--verify", DEVELOPMENT if hourly else "HEAD"],
        capture_output=True, text=True, check=False,
    )
    backlog_commit = backlog_ref.stdout.strip() if backlog_ref.returncode == 0 else None
    backlog = git_json(backlog_commit, BACKLOG) if backlog_commit else None
    if backlog is None and not hourly:
        raise RuntimeError("Optimization backlog unavailable from the development ref")
    production_report = {} if hourly else git_json(PRODUCTION, "runs/latest-report.json") or {}
    ledger = git_json(revision, RELEASES)
    report["version_sync"] = version_overview(
        report, backlog or {}, ledger, production_report, hourly=hourly,
    )
    report["version_sync"]["sync_status"] = "current" if backlog is not None else "backlog_unavailable"
    report["version_sync"]["backlog_source_commit"] = backlog_commit
    report["version_sync"]["backlog_version"] = backlog.get("version") if backlog is not None else None


def write_report(path, report):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=Path("runs/latest-report.json"))
    args = parser.parse_args()
    payload = json.loads(args.report.read_text(encoding="utf-8"))
    add_version_overview(payload)
    write_report(args.report, payload)
