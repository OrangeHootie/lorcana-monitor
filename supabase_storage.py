"""Optional storage; disabled by default, no provisioning or paid services."""
import json
import os
import re
from urllib.request import Request, build_opener, HTTPRedirectHandler

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def persist(table, rows, env=None, opener=None):
    env = os.environ if env is None else env
    if env.get("ENABLE_SUPABASE_STORAGE") != "1":
        return {"status":"disabled"}
    url = env.get("SUPABASE_URL","").rstrip("/")
    key = env.get("SUPABASE_SERVICE_ROLE_KEY","")
    if not re.fullmatch(r"https://[a-z0-9]+\.supabase\.co",url) or not key or table not in {"shop_state","positive_signal"}:
        return {"status":"configuration_invalid"}
    try:
        req = Request(url+"/rest/v1/"+table, data=json.dumps(rows).encode(), method="POST",
                      headers={"apikey":key,"Authorization":"Bearer "+key,"Content-Type":"application/json","Prefer":"resolution=merge-duplicates,return=minimal"})
        with (opener or build_opener(NoRedirect())).open(req,timeout=8) as response:
            return {"status":"ok" if 200 <= response.status < 300 else "error"}
    except Exception as exc:
        return {"status":"error","type":type(exc).__name__}
