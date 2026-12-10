"""Skip a scheduled scan when this UTC hour already has a complete measurement."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path


def already_scanned(report, now):
    if not isinstance(report, dict) or report.get("scan_onvolledig") is not False:
        return False
    if not str(report.get("github_run_id", "")).isdigit():
        return False
    planned = report.get("totaal")
    if type(planned) is not int or planned <= 0 or report.get("direct_geprobeerd") != planned:
        return False
    try:
        finished = datetime.fromisoformat(report["einde_utc"])
        published = datetime.fromisoformat(report["rapport_utc"])
    except (KeyError, TypeError, ValueError):
        return False
    if finished.utcoffset() is None or published.utcoffset() is None:
        return False
    start_of_hour = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return start_of_hour <= finished <= published <= now


def scheduled_scan_mode(report, now, recovery_slot):
    """Reuse the direct scan and only refresh backup evidence after broad rate limiting."""
    if not already_scanned(report, now):
        return "full"
    if not recovery_slot or report.get("scan_mode") == "render_recovery":
        return "skip"
    shops = report.get("winkels")
    if not isinstance(shops, list):
        return "skip"
    attempted_rate_limited = {
        row["id"] for row in shops
        if isinstance(row, dict) and type(row.get("id")) is int
        and row.get("poging") is True and row.get("eigen_site") is False
        and row.get("http_rate_limited") is True
    }
    # An isolated throttled store does not justify another workflow pass.
    if len(attempted_rate_limited) * 10 >= report["totaal"]:
        return "render_recovery"
    return "skip"


if __name__ == "__main__":
    try:
        previous = json.loads(Path("runs/latest-report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = {}
    mode = scheduled_scan_mode(previous, datetime.now(timezone.utc), os.getenv("SCAN_SCHEDULE") == "47 * * * *")
    print(f"scan_mode={mode}")
    print("skip_scan=" + str(mode == "skip").lower())
