import json, os, urllib.request, urllib.error
from datetime import datetime, timezone

URL="https://lorcana-monitor-fallback-jeroenkarssies-5242.vercel.app/api/check"
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def check():
    if os.getenv("VERCEL_FALLBACK_URL") != URL or not os.getenv("VERCEL_AUTOMATION_BYPASS_SECRET"):
        return {"status":"configuration_missing"}
    try:
        req=urllib.request.Request(URL,headers={"x-vercel-protection-bypass":os.environ["VERCEL_AUTOMATION_BYPASS_SECRET"],"Accept":"application/json"})
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=20) as r:
            data=json.loads(r.read(100000))
        if data.get("source")!="vercel" or not isinstance(data.get("results"),list):
            return {"status":"invalid_response"}
        return {"status":"ok","data":data}
    except urllib.error.HTTPError as e:
        return {"status":"http_error","http":e.code}
    except Exception as e:
        return {"status":"error","type":type(e).__name__}

if __name__=="__main__":
    result=check()
    with open("runs/latest-vercel.json","w") as f:
        json.dump(result,f,ensure_ascii=False,indent=2)
    print("Vercel fallback:",result["status"],"HTTP",result.get("http",""),"results",len(result.get("data",{}).get("results",[])))
