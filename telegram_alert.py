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
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat = os.environ.get("TELEGRAM_CHAT_ID", "")
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) or not re.fullmatch(r"[0-9]+", chat):
        return {"status": "configuration_missing"}
    data = json.dumps({"chat_id": chat, "text": message[:4096], "allow_paid_broadcast": False, "link_preview_options": {"is_disabled": True}}).encode()
    try:
        req = urllib.request.Request("https://api.telegram.org/bot" + token + "/sendMessage", data=data, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=10) as response:
            result = json.loads(response.read(65536))
        if result.get("ok") is True and result.get("result", {}).get("message_id"):
            return {"status": "accepted", "message_id": result["result"]["message_id"]}
        return {"status": "rejected"}
    except urllib.error.HTTPError as exc:
        return {"status": "http_error", "code": exc.code}
    except Exception:
        return {"status": "transport_error"}

if __name__ == "__main__":
    result = send_message("TEST – Lorcana Preorder Intelligence 2.0. Dit is een verbindingsproef, geen echte preorder.")
    print(json.dumps(result))
    raise SystemExit(0 if result["status"] == "accepted" else 1)
