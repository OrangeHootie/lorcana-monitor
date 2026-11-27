import os

def publish(summary):
    result = {"posthog":"disabled","gmail":"disabled"}
    key = os.getenv("POSTHOG_PROJECT_API_KEY")
    host = os.getenv("POSTHOG_HOST", "").strip().rstrip("/")
    host = {"https://eu.posthog.com":"https://eu.i.posthog.com","https://us.posthog.com":"https://us.i.posthog.com"}.get(host,host)
    if os.getenv("ENABLE_POSTHOG") == "1" and key and host in {"https://eu.i.posthog.com","https://us.i.posthog.com"}:
        try:
            from posthog import Posthog
            client = Posthog(key, host=host, enable_exception_autocapture=True)
            try:
                props = {k:summary.get(k,0) for k in ("totaal","direct_geprobeerd","eigen_sites","productstatus_bekend","onbeslist")}
                props["$process_person_profile"] = False
                props["github_run_id"] = os.getenv("GITHUB_RUN_ID","")
                props["github_run_attempt"] = summary.get("github_run_attempt","")
                props["render_status"] = summary.get("render_status","unknown")
                props["render_bewijzen"] = summary.get("render_bewijzen",0)
                props["vercel_status"] = summary.get("vercel_status","unknown")
                props["candidate_count"] = len(summary.get("kansen_nader_verifieren",[]))
                client.capture("lorcana_monitor_round", distinct_id="lorcana-monitor", properties=props)
            finally:
                client.shutdown()
            result["posthog"]="submitted"
        except Exception as exc:
            result["posthog"]="error:"+type(exc).__name__
    return result
