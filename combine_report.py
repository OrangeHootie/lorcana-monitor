import json, os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

def merge(direct, vercel, run_id):
    shops=direct["winkels"]
    assert len(shops)==direct["totaal"]==direct["direct_geprobeerd"]
    assert len({s["id"] for s in shops})==len(shops)
    profiles=[]
    for shop in shops:
        errors=" ".join(shop.get("fouten",[]))
        classification=("reached" if shop.get("eigen_site") else "http_403" if "403" in errors else "http_429" if "429" in errors else "no_route" if not shop.get("url") else "other")
        profiles.append({"id":shop["id"],"winkel":shop["winkel"],"classification":classification,"errors":shop.get("fouten",[]),"manual_url":shop.get("url") or shop.get("zoekroute"),"status":shop.get("status"),"successful_route":shop.get("url") if shop.get("eigen_site") else None})
    now=datetime.now(timezone.utc)
    try:
        checked=datetime.fromisoformat(vercel.get("data",{}).get("checked_at","").replace("Z","+00:00"))
        fresh=0 <= (now-checked).total_seconds() <= 900
    except (ValueError,TypeError):
        fresh=False
    if not fresh and vercel.get("status")=="ok":
        vercel={"status":"stale_or_undated"}
    by_url={s["url"].rstrip("/"):s for s in shops if s.get("url")}
    candidates=list(direct.get("kansen_nader_verifieren",[]))
    for evidence in vercel.get("data",{}).get("results",[]):
        shop=by_url.get(evidence.get("url","").rstrip("/"))
        if shop is None or evidence.get("identity") is not True or shop.get("wachtlijst"): continue
        shop["vercel_bewijs"]=evidence
        if any(s.rsplit("/",1)[-1].lower() in {"instock","preorder"} for s in evidence.get("signals",[])):
            candidates.append({"winkel":shop["winkel"],"url":evidence["url"],"status":"kans_onvolledig","bron":"vercel","bewijs_conflict":shop.get("status")=="uitverkocht"})
    return dict(direct,winkelprofielen=profiles,github_run_id=run_id,github_run_attempt=os.getenv("GITHUB_RUN_ATTEMPT",""),vercel_status=vercel.get("status"),kansen_nader_verifieren=candidates,rapport_utc=datetime.now(timezone.utc).isoformat())

if __name__=="__main__":
    p=Path("runs")
    result=merge(json.loads((p/"latest-direct.json").read_text()),json.loads((p/"latest-vercel.json").read_text()),os.environ["GITHUB_RUN_ID"])
    tmp=p/"latest-report.tmp"
    tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2))
    tmp.replace(p/"latest-report.json")
    print("Combined report:",result["github_run_id"],result["totaal"],"candidates",len(result["kansen_nader_verifieren"]))
