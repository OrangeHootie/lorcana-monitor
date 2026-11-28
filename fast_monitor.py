"""Read-only product-route scan; no paid services or notifications."""
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
import monitor

def select_routes(stores):
    return [s for s in stores if any(monitor.candidate_route(u) for u in [s["url"], *s["fallback"]])]

def scan(stores):
    start = datetime.now(timezone.utc)
    rows = []
    def check(s):
        try:
            row = monitor.inspect_store(s)
            return monitor.apply_shipping(row, s.get("verzendclassificatie"))
        except Exception as exc:
            return dict(id=s["id"], winkel=s["winkel"], land=s["land"], status="technische_fout", error=type(exc).__name__)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for future in as_completed([pool.submit(check,s) for s in stores]):
            rows.append(future.result())
    return dict(start_utc=start.isoformat(), einde_utc=datetime.now(timezone.utc).isoformat(), totaal=len(stores), winkels=rows)

if __name__ == "__main__":
    result = scan(select_routes(monitor.make_stores()))
    path = Path("runs/latest-fast.json")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    tmp.replace(path)
    print("Fast route scan:", result["totaal"])
