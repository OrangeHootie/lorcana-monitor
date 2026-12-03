"""Skip a scheduled scan when this UTC hour already has a complete measurement."""
import json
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


if __name__ == "__main__":
    try:
        previous = json.loads(Path("runs/latest-report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = {}
    print("skip_scan=" + str(already_scanned(previous, datetime.now(timezone.utc))).lower())
