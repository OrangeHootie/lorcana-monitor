"""Opt-in Telegram transport; no paid broadcasts, no credentials in logs."""
import json
import os
import re
import urllib.request
import urllib.error

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def send_message(message):
    return {"status": "disabled"}

def _legacy_send_message(message):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    issues = {}
    for name, value, pattern in (
        ("TELEGRAM_BOT_TOKEN", token, r"[0-9]+:[A-Za-z0-9_-]+"),
        ("TELEGRAM_CHAT_ID", chat, r"[0-9]+"),
    ):
        if not value:
            issues[name] = "missing_or_empty"
        elif not re.fullmatch(pattern, value):
            issues[name] = "invalid_format"
    if issues:
        return {"status": "configuration_missing", "issues": issues}
    data = json.dumps({"chat_id": chat, "text": message[:4096], "allow_paid_broadcast": False, "link_preview_options": {"is_disabled": True}}).encode()
    try:
        req = urllib.request.Request("https://api.telegram.org/bot" + token + "/sendMessage", data=data, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=10) as response:
            result = json.loads(response.read(65536))
        if result.get("ok") is True and result.get("result", {}).get("message_id"):
            return {"status": "accepted", "message_id": result["result"]["message_id"]}
        return {"status": "rejected"}
    except urllib.error.HTTPError as exc:
        return {"status": "http_error", "code": exc.code, "hint": {400: "Check chat ID and start bot", 401: "Check bot token", 403: "Bot blocked or chat not started", 429: "Rate limit"}.get(exc.code, "API error")}
    except Exception:
        return {"status": "transport_error"}

def alert_candidate(row, sent):
    if row.get("status") not in {"kans_open", "kans_onvolledig"} or row.get("wachtlijst") or row.get("verzendbeperking") or row.get("verzendclassificatie") == "NL_geen_verzending":
        return
    url = str(row.get("url", ""))
    if not url.startswith("https://"):
        return
    key = (url, row["status"])
    if key in sent:
        return
    message = ("LORCANA – PREORDERSIGNAAL (controleer bestelbaarheid)\n"
               "Into the Inkdark | Collector Booster Box | English | 12 boosters gezocht\n"
               + str(row.get("winkel", "")) + "\n"
               + "Prijs: " + str(row.get("prijs") or "onbekend") + "\n"
               + "Status: " + row["status"] + "\n" + url)
    result = send_message(message)
    print("Telegram:", json.dumps(result))
    if result["status"] == "accepted":
        sent.add(key)

if __name__ == "__main__":
    result = send_message("TEST – Lorcana Preorder Intelligence 2.0. Dit is een verbindingsproef, geen echte preorder.")
    print(json.dumps(result))
    raise SystemExit(0 if result["status"] == "accepted" else 1)
