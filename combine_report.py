import json, os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

def merge(direct, vercel, run_id):
    shops=direct["winkels"]
    assert len(shops)==direct["totaal"]==direct["direct_geprobeerd"]
    assert len({s["id"] for s in shops})==len(shops)
    by_url={s["url"].rstrip("/"):s for s in shops if s.get("url")}
    candidates=list(direct.get("kansen_nader_verifieren",[]))
    for evidence in vercel.get("data",{}).get("results",[]):
        shop=by_url.get(evidence.get("url","").rstrip("/"))
        if shop is None or evidence.get("identity") is not True: continue
        shop["vercel_bewijs"]=evidence
        if any(s.rsplit("/",1)[-1].lower() in {"instock","preorder"} for s in evidence.get("signals",[])):
            candidates.append({"winkel":shop["winkel"],"url":evidence["url"],"status":"kans_onvolledig","bron":"vercel","bewijs_conflict":shop.get("status")=="uitverkocht"})
    return dict(direct,github_run_id=run_id,vercel_status=vercel.get("status"),kansen_nader_verifieren=candidates,rapport_utc=datetime.now(timezone.utc).isoformat())

if __name__=="__main__":
    p=Path("runs")
    result=merge(json.loads((p/"latest-direct.json").read_text()),json.loads((p/"latest-vercel.json").read_text()),os.environ["GITHUB_RUN_ID"])
    tmp=p/"latest-report.tmp"
    tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2))
    tmp.replace(p/"latest-report.json")
    print("Combined report:",result["github_run_id"],result["totaal"],"candidates",len(result["kansen_nader_verifieren"]))
