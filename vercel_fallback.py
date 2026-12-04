import json, os, urllib.request, urllib.error
from datetime import datetime, timezone

URL="https://lorcana-monitor-fallback-jeroenkarssies-5242.vercel.app/api/check"
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def check():
    if os.getenv("VERCEL_FALLBACK_URL") != URL or not os.getenv("VERCEL_AUTOMATION_BYPASS_SECRET"):
        return {"status":"configuration_missing"}
    return request_fallback()


def request_fallback():
    return request_vercel(URL, "vercel")


def check_discovery():
    """Fetch one protected discovery snapshot from the same existing Vercel project."""
    if os.getenv("ENABLE_VERCEL_DISCOVERY") != "1":
        return {"status": "disabled"}
    if os.getenv("VERCEL_FALLBACK_URL") != URL or not os.getenv("VERCEL_AUTOMATION_BYPASS_SECRET"):
        return {"status": "configuration_missing"}
    discovery_url = URL.removesuffix("/check") + "/discover"
    return request_vercel(discovery_url, "vercel-discovery")


def request_vercel(url, source):
    try:
        req = urllib.request.Request(url, headers={
            "x-vercel-protection-bypass": os.environ["VERCEL_AUTOMATION_BYPASS_SECRET"],
            "Accept": "application/json",
        })
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=20) as response:
            data = json.loads(response.read(100000))
        if not isinstance(data, dict) or data.get("source") != source or not isinstance(data.get("results"), list):
            return {"status": "invalid_response"}
        return {"status": "ok", "data": data}
    except urllib.error.HTTPError as e:
        return {"status":"http_error","http":e.code}
    except Exception as e:
        return {"status":"error","type":type(e).__name__}

if __name__=="__main__":
    result=check()
    with open("runs/latest-vercel.json","w") as f:
        json.dump(result,f,ensure_ascii=False,indent=2)
    print("Vercel fallback:",result["status"],"HTTP",result.get("http",""),"results",len(result.get("data",{}).get("results",[])))
