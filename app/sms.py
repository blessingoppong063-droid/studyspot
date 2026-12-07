"""SMS gateway wrapper (Africa's Talking sandbox).

Set AT_API_KEY (and optionally AT_USERNAME, default "sandbox") to send real
sandbox messages. Without a key, messages are printed to the terminal so the
app still runs during development.
"""
import os
import urllib.parse
import urllib.request

API_URL = "https://api.sandbox.africastalking.com/version1/messaging"


def send_sms(phone, message):
    """Send one SMS. Returns True on success, False on failure (never raises)."""
    api_key = os.environ.get("AT_API_KEY")
    if not api_key:
        print(f"[SMS stub] to {phone}: {message}")
        return True
    try:
        data = urllib.parse.urlencode(
            {
                "username": os.environ.get("AT_USERNAME", "sandbox"),
                "to": phone,
                "message": message,
            }
        ).encode()
        request = urllib.request.Request(
            API_URL, data=data, headers={"apiKey": api_key, "Accept": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return 200 <= response.status < 300
    except Exception as exc:  # FR-4.4: a failed SMS must never break the queue
        print(f"[SMS error] {exc}")
        return False
