import json, os
from hashlib import sha256
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import subprocess
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, Request, HTTPRedirectHandler
from report_version import add_version_overview, write_report
from monitor import CARDCOSMOS_COLLECTOR_ROUTES, TOYSPLANETS_COLLECTOR_ROUTE, product_url_allowed, candidate_route, same_site, host, EXACT, COLLECTOR, PACKS, ENGLISH, apply_shipping, excluded_nl_merchant, merchant_status_scope, ordering_blocked

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def fetch_render():
    deadline = monotonic() + 45
    retry_delay = 15
    request = Request(
        "https://lorcana-monitor-backup.onrender.com/health",
        headers={"Accept": "application/json"},
    )
    result = {"status": "error", "error": "TimeoutError"}
    for attempt in range(2):
        remaining = deadline - monotonic()
        if remaining <= 0:
            return result
        try:
            with build_opener(NoRedirect()).open(request, timeout=remaining) as response:
                result = json.loads(response.read(200000))
            if not isinstance(result, dict):
                return {"status": "error", "error": "InvalidPayload"}
            retryable = result.get("status") == "starting"
        except Exception as exc:
            result = {"status": "error", "error": type(exc).__name__}
            retryable = isinstance(exc, HTTPError) and exc.code == 503
        if attempt or not retryable or deadline - monotonic() <= retry_delay + 1:
            return result
        sleep(retry_delay)


def fresh_render(data, now):
    try:
        age=(now-datetime.fromisoformat(data['einde_utc'])).total_seconds()
        return data.get('status')=='ok' and 0<=age<=900 and isinstance(data.get('winkels'),list)
    except (KeyError,ValueError,TypeError): return False

def evidence_age(timestamp, now):
    try:
        age = (now - datetime.fromisoformat(timestamp.replace("Z","+00:00"))).total_seconds()
        return age if 0 <= age <= 900 else None
    except (AttributeError, TypeError, ValueError):
        return None

def classify_conflict(candidate, shop, now, direct_time, external_time):
    direct_age = evidence_age(direct_time, now)
    external_age = evidence_age(external_time, now)
    candidate["bewijs_ouderdom_seconden"] = external_age
    candidate["direct_bewijs_ouderdom_seconden"] = direct_age
    if candidate.get("bron") in {"render","vercel"} and shop.get("status") in {"uitverkocht","binnenkort"}:
        candidate.update(status="kans_onvolledig", bewijs_conflict=True,
                         conflict_classificatie="nieuw_extern_signaal" if external_age is not None and (direct_age is None or external_age < direct_age) else "direct_bewijs_nieuwer_of_onbeslist")
    return candidate

def merge_vercel(by_url, vercel, now, direct_time):
    data = vercel.get("data", {})
    if data.get("source") == "vercel-discovery":
        return [], []
    findings = defaultdict(list)
    for evidence in data.get("results", []):
        url = evidence.get("url", "").rstrip("/")
        if url in by_url and evidence.get("identity") is True and evidence not in findings[url]:
            findings[url].append(evidence)

    candidates, shared_evidence = [], []
    for url, records in findings.items():
        shops = by_url[url]
        if any(ordering_blocked(shop) or shop.get("variantvoorraad_gemengd") for shop in shops):
            continue
        positive = next((record for record in records if any(
            signal.rsplit("/", 1)[-1].lower() in {"instock", "preorder"}
            for signal in record.get("signals", [])
        )), None)
        evidence = positive or records[-1]
        webshop_ids = {shop.get("webshop_id", "") for shop in shops}
        webshop_id = next(iter(webshop_ids)) if len(webshop_ids) == 1 else ""
        if len(shops) == 1:
            shop, = shops
            shop["vercel_bewijs"] = evidence
            attribution = {key: shop[key] for key in ("id", "winkel", "land")}
        else:
            attribution = {
                "winkel": host(url),
                "winkel_ids": sorted(shop["id"] for shop in shops),
            }
            shared_evidence.append(dict(
                attribution, url=url, webshop_id=webshop_id, productstatus_bereik="webshop",
                bevindingen=records,
            ))
        if positive is None:
            continue
        candidate = dict(
            attribution, url=evidence["url"], webshop_id=webshop_id, status="kans_onvolledig",
            bron="vercel", productstatus_bereik="webshop", bewijs_conflict=False,
        )
        # Preserve a conflict from any matched record and use the freshest applicable timestamp.
        closed = [shop for shop in shops if shop.get("status") in {"uitverkocht", "binnenkort"}]
        def direct_age(shop):
            age = evidence_age(shop.get("checked_at") or direct_time, now)
            return age if age is not None else float("inf")

        reference = min(closed or shops, key=direct_age)
        classify_conflict(candidate, reference, now, reference.get("checked_at") or direct_time,
                          vercel.get("data", {}).get("checked_at"))
        shipping = {shop.get("verzendclassificatie") for shop in shops}
        if "NL_geen_verzending" in shipping:
            apply_shipping(candidate, "NL_geen_verzending")
        else:
            apply_shipping(candidate, "NL_bevestigd" if shipping == {"NL_bevestigd"} else None)
        candidates.append(candidate)
    return candidates, shared_evidence


def update_notification_state(previous, shops, candidates):
    """Track one notification per offer episode and evidence level."""
    state = {url: dict(entry) for url, entry in previous.items()}
    current = {}
    for row in candidates:
        url = row.get("url", "").rstrip("/")
        status = row.get("status")
        if (not product_url_allowed(url) or excluded_nl_merchant(url) or status not in {"kans_open", "kans_onvolledig"}
                or ordering_blocked(row) or row.get("verzendbeperking")
                or row.get("verzendclassificatie") == "NL_geen_verzending"):
            continue
        if url not in current or status == "kans_open":
            current[url] = row

    for shop in shops:
        url = shop.get("url", "").rstrip("/")
        if (url in state and url not in current and shop.get("status") == "uitverkocht"
                and shop.get("eigen_site") and shop.get("status_bron") != "render"
                and not shop.get("bewijs_conflict")):
            state[url]["closed"] = True

    pending = []
    for url, row in current.items():
        entry = state.get(url)
        if entry is None or entry["closed"]:
            entry = {"episode": 1 if entry is None else entry["episode"] + 1,
                     "status": row["status"], "closed": False, "accepted": False}
            state[url] = entry
        elif entry["status"] != "kans_open" and row["status"] == "kans_open":
            entry.update(status="kans_open", accepted=False)
        if not entry["accepted"] and entry["status"] == row["status"]:
            pending.append(dict(row, notification_id=notification_id(url, entry)))
    return state, pending


def notification_id(url, entry):
    payload = json.dumps([url, entry["episode"], entry["status"]], ensure_ascii=False)
    return sha256(payload.encode()).hexdigest()


def accept_notification(report, accepted_id):
    """Record an explicitly accepted delivery for the current pending event."""
    for candidate in report["notification_candidates"]:
        if candidate["notification_id"] == accepted_id:
            url = candidate["url"].rstrip("/")
            report["notification_state"][url]["accepted"] = True
            report["notification_candidates"].remove(candidate)
            return True
    return False


def early_warnings(discovery):
    """Expose exact-product announcements for follow-up, without stock claims."""
    by_url = {}
    opening_times = defaultdict(set)
    for source in discovery:
        for announcement in source.get("aankondigingen", []):
            url = announcement["url"]
            if announcement["signal"] != "verify_announcement" or not product_url_allowed(url):
                continue
            warning = by_url.setdefault(url, {"url": url, "title": announcement["title"],
                                              "evidence_class": "announcement_only", "sources": []})
            original = source["source_url"]
            if original not in warning["sources"]:
                warning["sources"].append(original)
            opening_times[url].update(announcement.get("opening_times_utc", []))
    for url, times in opening_times.items():
        if len(times) == 1:
            by_url[url]["opening_at_utc"] = next(iter(times))
        elif times:
            by_url[url]["opening_time_conflict"] = True
    return list(by_url.values())


def primary_coverage(shops, planned):
    """Count primary observations before merging external evidence."""
    def counts(rows):
        return {
            "in_rapport": len(rows),
            "pogingen": sum(row.get("poging") is True for row in rows),
            "bereikt": sum(row.get("eigen_site") is True for row in rows),
            "niet_bereikt": sum(row.get("poging") is True and row.get("eigen_site") is not True for row in rows),
            "niet_geprobeerd": sum(row.get("poging") is not True for row in rows),
            "productstatus_bekend": sum(
                row.get("status") in {"uitverkocht", "binnenkort", "kans_open"}
                for row in rows
            ),
        }

    by_id = {}
    for row in shops:
        if type(row.get("id")) is int:
            by_id.setdefault(row["id"], row)
    rows = list(by_id.values())
    result = counts(rows)
    result["beoogd"] = planned
    result["unieke_ids_gevalideerd"] = len(rows) == len(shops) == planned
    result["per_land"] = {
        land: counts([row for row in rows if row.get("land") == land])
        for land in ("NL", "BE", "DE", "LU")
    }
    result["p0"] = None
    result["p0_physical"] = None
    if result["unieke_ids_gevalideerd"] and all(row.get("prioriteit") for row in rows):
        p0 = [row for row in rows if row["prioriteit"] == "P0"]
        result["p0"] = counts(p0)
        result["p0"]["per_land"] = {
            land: counts([row for row in p0 if row.get("land") == land])
            for land in ("NL", "BE", "DE", "LU")
        }
    if result["unieke_ids_gevalideerd"] and all(row.get("fysieke_lgs_status") for row in rows):
        physical = [row for row in rows if row["fysieke_lgs_status"] == "ja"]
        result["p0_physical"] = counts(physical)
        result["p0_physical"]["per_land"] = {
            land: counts([row for row in physical if row.get("land") == land])
            for land in ("NL", "BE", "DE", "LU")
        }
    return result


def merge(direct, vercel, run_id, render=None, previous_notification_state=None):
    shops=direct["winkels"]
    coverage = primary_coverage(shops, direct["totaal"])
    assert len(shops)==direct["totaal"]
    partial = direct["direct_geprobeerd"] != direct["totaal"]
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
    by_url = defaultdict(list)
    for shop in shops:
        if shop.get("url"):
            by_url[shop["url"].rstrip("/")].append(shop)
    candidates = [row for row in direct.get("kansen_nader_verifieren", []) if not excluded_nl_merchant(row.get("url", ""))]
    direct_candidate_count = len(candidates)
    render=render or {"status":"not_checked"}
    render_count=0
    if fresh_render(render,now):
        by_id={s["id"]:s for s in shops}
        for evidence in render["winkels"]:
            shop=by_id.get(evidence.get("id"))
            if not shop or shop["winkel"]!=evidence.get("winkel") or shop.get("land")!=evidence.get("land"): continue
            url=evidence.get("url","")
            if url in (*CARDCOSMOS_COLLECTOR_ROUTES, TOYSPLANETS_COLLECTOR_ROUTE) or not candidate_route(url):
                title = evidence.get("product_title", "")
                detail = evidence.get("product_identity_text", "")
                if not (product_url_allowed(url) and EXACT.search(title) and COLLECTOR.search(title) and PACKS.search(detail) and ENGLISH.search(detail)):
                    continue
            if not same_site(host(url),host(shop.get("url",""))): continue
            shop["render_bewijs"]=evidence
            render_count+=1
            if shop.get("variantvoorraad_gemengd"):
                continue
            if shop.get("status") in {"onbekend","technische_fout","geen_route"} and evidence.get("eigen_site") and evidence.get("status") in {"uitverkocht","binnenkort"}:
                shop.update(status=evidence["status"], url=url, status_bron="render", betrouwbaarheid=2,
                            productstatus_bereik=merchant_status_scope(evidence))
                shop.pop("gedeeld_webshop_bewijs_van", None)
                if ordering_blocked(evidence):
                    shop.update(wachtlijst=bool(evidence.get("wachtlijst")),
                                preorder_geblokkeerd=bool(evidence.get("preorder_geblokkeerd")),
                                actieve_bestelknop=False)
            if evidence.get("status", "").startswith("kans_") and not (ordering_blocked(evidence) or ordering_blocked(shop)):
                candidates.append({"id":shop["id"],"winkel":shop["winkel"],"land":shop["land"],"url":url,"status":"kans_onvolledig","bron":"render","productstatus_bereik":merchant_status_scope(evidence),"bewijs_conflict":shop.get("status") in {"uitverkocht","binnenkort"}})
    elif render.get("status")=="ok":
        render={"status":"stale_or_invalid"}
    by_id = {s["id"]: s for s in shops}
    for candidate in candidates:
        shop = by_id.get(candidate.get("id"), {})
        if not shop:
            matches = [s for s in shops if s["winkel"] == candidate.get("winkel") and (not candidate.get("land") or s.get("land") == candidate["land"])]
            shop = matches[0] if len(matches) == 1 else {}
        external_time = render.get("einde_utc") if candidate.get("bron") == "render" else vercel.get("data",{}).get("checked_at")
        if candidate.get("bron") in {"render","vercel"}:
            classify_conflict(candidate, shop, now, shop.get("checked_at") or direct.get("einde_utc"), external_time)
        if shop:
            candidate["webshop_id"] = shop.get("webshop_id", "")
        apply_shipping(candidate, shop.get("verzendclassificatie"))
    vercel_candidates, shared_vercel_evidence = merge_vercel(by_url, vercel, now, direct.get("einde_utc"))
    candidates[direct_candidate_count:direct_candidate_count] = vercel_candidates
    candidates = [row for row in candidates if not excluded_nl_merchant(row.get("url", ""))]
    notification_state, notification_candidates = update_notification_state(
        previous_notification_state or {}, shops, candidates
    )
    known=sum(s.get("status") in {"uitverkocht","binnenkort","kans_open"} for s in shops)
    for profile,shop in zip(profiles,shops):
        profile.update(
            status=shop.get("status"),
            webshop_id=shop.get("webshop_id", ""),
            productstatus_bereik=shop.get("productstatus_bereik"),
        )
    return dict(direct,primaire_dekking=coverage,vroege_signalen=early_warnings(direct.get("onafhankelijke_productbronnen", [])),notification_state=notification_state,notification_candidates=notification_candidates,scan_onvolledig=partial,productstatus_bekend=known,onbeslist=len(shops)-known,render_status=render.get("status"),render_error=render.get("error"),render_bewijzen=render_count,winkelprofielen=profiles,github_run_id=run_id,github_run_attempt=os.getenv("GITHUB_RUN_ATTEMPT",""),vercel_status=vercel.get("status"),vercel_gedeeld_webshop_bewijs=shared_vercel_evidence,kansen_nader_verifieren=candidates,rapport_utc=datetime.now(timezone.utc).isoformat(), code_commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip() if os.getenv("GITHUB_ACTIONS") == "true" else None, productstatusdekking=round(known/max(1,len(shops)),4), bereikdekking=round(sum(bool(s.get("eigen_site")) for s in shops)/max(1,len(shops)),4))

if __name__=="__main__":
    p=Path("runs")
    latest = p / "latest-report.json"
    previous = json.loads(latest.read_text()) if latest.exists() else {}
    direct = json.loads((p / "latest-direct.json").read_text())
    vercel = json.loads((p / "latest-vercel.json").read_text())
    is_recovery = os.getenv("SCAN_MODE") == "render_recovery"
    if is_recovery and direct.get("einde_utc") != previous.get("einde_utc"):
        print("Direct sweep does not match the previous combined report")
        raise SystemExit(0)
    render = fetch_render()
    now = datetime.now(timezone.utc)
    if is_recovery:
        # Keep the original sweep if the backup has no newer snapshot.
        if (not fresh_render(render, now)
                or datetime.fromisoformat(render["einde_utc"]) <= datetime.fromisoformat(previous["rapport_utc"])):
            print("No newer Render snapshot for the current direct sweep")
            raise SystemExit(0)
        direct["kansen_nader_verifieren"] = [
            row for row in direct.get("kansen_nader_verifieren", [])
            if evidence_age(row.get("checked_at"), now) is not None
        ]
    result = merge(direct, vercel, os.environ["GITHUB_RUN_ID"], render, previous.get("notification_state"))
    if is_recovery:
        if not result["render_bewijzen"]:
            print("Newer Render snapshot contained no usable product evidence")
            raise SystemExit(0)
        result.update(scan_mode="render_recovery", direct_github_run_id=previous["github_run_id"],
                      code_commit=previous.get("code_commit"),
                      recovery_code_commit=result["code_commit"],
                      render_recovery_previous_report_utc=previous["rapport_utc"])
    add_version_overview(result, hourly=True)
    write_report(p / "latest-report.json", result)
    print("Combined report:",result["github_run_id"],result["totaal"],"candidates",len(result["kansen_nader_verifieren"]))
