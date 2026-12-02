"""Read-only independent monitor. No API credits or repository writes."""
import json, os, threading, time
from urllib.request import urlopen
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import monitor
import fast_monitor
state = {"status":"starting","winkels":[]}
last_success = None
lock = threading.Lock()
def record_stage(stage, started):
    progress = {"stage": stage, "cycle_start_utc": started.isoformat()}
    with lock:
        state.update(progress)
    print(json.dumps(progress), flush=True)


def cycle():
    global state, last_success
    while True:
        started = datetime.now(timezone.utc)
        gap = (started-last_success).total_seconds() if last_success else None
        try:
            record_stage("database_fetch", started)
            # Refresh the public database without writing back to GitHub.
            with urlopen("https://raw.githubusercontent.com/OrangeHootie/lorcana-monitor/main/lorcana_winkeldatabase.csv", timeout=15) as response:
                data = response.read(2_000_000)
            if not data or b"winkel_id" not in data.splitlines()[0]:
                raise ValueError("Invalid database")
            temp = Path("backup-database.tmp")
            temp.write_bytes(data)
            temp.replace(monitor.DATABASE)
            record_stage("route_cache", started)
            # Refresh durable routes independently of the deployed code snapshot.
            try:
                with urlopen("https://raw.githubusercontent.com/OrangeHootie/lorcana-monitor/main/runs/product-route-cache.json", timeout=10) as response:
                    cache = json.loads(response.read(500000))
                if isinstance(cache, dict):
                    tmp = monitor.ROUTE_CACHE.with_suffix(".backup.tmp")
                    tmp.write_text(json.dumps(cache))
                    tmp.replace(monitor.ROUTE_CACHE)
            except Exception:
                pass  # Keep last local routes when upstream is unavailable.
            record_stage("store_selection", started)
            all_stores = list(monitor.make_stores())
            record_stage("discovery", started)
            discovery = monitor.scan_discovery_sources()
            record_stage("route_selection", started)
            linked = monitor.attach_discovered_routes(all_stores, discovery)
            stores = fast_monitor.select_routes(all_stores)
            record_stage("shop_scan", started)
            rows = fast_monitor.scan(stores)["winkels"]
            with lock:
                state={"status":"ok" if stores else "no_routes","start_utc":started.isoformat(),"einde_utc":datetime.now(timezone.utc).isoformat(),"totaal":len(stores),"winkels":rows,"gap_since_success_seconds":gap,"winkels_met_nieuwe_zoekroute":linked}
                if stores: last_success = datetime.now(timezone.utc)
        except Exception as e:
            with lock:
                state={"stage":state.get("stage"),"status":"error","error":type(e).__name__,"einde_utc":datetime.now(timezone.utc).isoformat(),"last_success_utc":last_success.isoformat() if last_success else None,"winkels":[]}
        print(json.dumps({"cycle":state.get("einde_utc"),"status":state["status"],"stage":state.get("stage"),"total":state.get("totaal",0),"gap_since_success_seconds":gap,"error":state.get("error")}),flush=True)
        time.sleep(max(0,300-(datetime.now(timezone.utc)-started).total_seconds()))
class Handler(BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.send_response(200 if self.path in ("/","/health") else 404)
        self.end_headers()
    def do_GET(self):
        if self.path not in ("/","/health"):
            self.send_error(404); return
        with lock:
            body=json.dumps(state,ensure_ascii=False).encode()
        self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Cache-Control","no-store"); self.end_headers(); self.wfile.write(body)
if __name__=="__main__":
    for key in ("TINYFISH_API_KEY","FIRECRAWL_API_KEY","ENABLE_PAID_FALLBACK"):
        os.environ.pop(key,None)
    threading.Thread(target=cycle,daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0",int(os.environ.get("PORT","10000"))),Handler).serve_forever()
