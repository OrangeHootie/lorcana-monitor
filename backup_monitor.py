"""Read-only independent monitor. No API credits or repository writes."""
import json, os, threading, time
from urllib.request import urlopen
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import monitor
state = {"status":"starting","winkels":[]}
lock = threading.Lock()
def cycle():
    global state
    while True:
        started = datetime.now(timezone.utc)
        try:
            # Refresh the public database without writing back to GitHub.
            with urlopen("https://raw.githubusercontent.com/OrangeHootie/lorcana-monitor/main/lorcana_winkeldatabase.csv", timeout=15) as response:
                data = response.read(2_000_000)
            if not data or b"winkel_id" not in data.splitlines()[0]:
                raise ValueError("Invalid database")
            temp = Path("backup-database.tmp")
            temp.write_bytes(data)
            temp.replace(monitor.DATABASE)
            stores = [s for s in monitor.make_stores() if any(monitor.EXACT.search(u) and monitor.COLLECTOR.search(u) for u in [s["url"],*s["fallback"]])]
            def check(s):
                try:
                    return monitor.inspect_store(s)
                except Exception as e:
                    return {"id":s["id"],"winkel":s["winkel"],"status":"technische_fout","error":type(e).__name__}
            with ThreadPoolExecutor(max_workers=4) as pool:
                rows=list(pool.map(check,stores))
            with lock:
                state={"status":"ok" if stores else "no_routes","start_utc":started.isoformat(),"einde_utc":datetime.now(timezone.utc).isoformat(),"totaal":len(stores),"winkels":rows}
        except Exception as e:
            with lock:
                state={"status":"error","error":type(e).__name__,"winkels":[]}
        print(json.dumps({"cycle":state.get("einde_utc"),"status":state["status"],"total":state.get("totaal",0)}),flush=True)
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
