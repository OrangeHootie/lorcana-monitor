import os
import smtplib
import ssl
from email.message import EmailMessage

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
                props["candidate_count"] = len(summary.get("kansen_nader_verifieren",[]))
                client.capture("lorcana_monitor_round", distinct_id="lorcana-monitor", properties=props)
            finally:
                client.shutdown()
            result["posthog"]="submitted"
        except Exception as exc:
            result["posthog"]="error:"+type(exc).__name__
    sender, password, recipient = (os.getenv(k) for k in ("GMAIL_SENDER","GMAIL_APP_PASSWORD","GMAIL_RECIPIENT"))
    if sender and password and recipient and os.getenv("ENABLE_GMAIL_ALERTS") == "1":
        result["gmail"]="no_candidates"
        candidates = summary.get("kansen_nader_verifieren",[])
        if candidates:
            try:
                msg = EmailMessage()
                msg["From"], msg["To"] = sender, recipient
                msg["Subject"] = "Lorcana: mogelijke preorder – verifieer direct"
                msg.set_content("\n".join(str(x.get("winkel",""))+" | "+str(x.get("url",""))+" | "+str(x.get("prijs",""))+" | "+str(x.get("status","")) for x in candidates))
                with smtplib.SMTP_SSL("smtp.gmail.com",465,context=ssl.create_default_context(),timeout=15) as smtp:
                    smtp.login(sender,password)
                    smtp.send_message(msg)
                result["gmail"]="sent"
            except Exception as exc:
                result["gmail"]="error:"+type(exc).__name__
    return result
