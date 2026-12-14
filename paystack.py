import os
import requests

BASE = "https://api.paystack.co"
_banks_cache = []

_resolve_cache = {}


class ResolveLimitError(Exception):
    pass


def is_test_mode():
    return os.environ.get("PAYSTACK_SECRET_KEY", "").startswith("sk_test_")

class PaystackError(Exception):
    pass


def _call(method, path, **kwargs):
    key = os.environ.get("PAYSTACK_SECRET_KEY", "")
    if not key:
        raise PaystackError("Payment provider is not configured.")
    headers = {"Authorization": f"Bearer {key}"}
    try:
        response = requests.request(method, BASE + path, headers=headers,
                                    timeout=15, **kwargs)
        data = response.json()
    except (requests.RequestException, ValueError):
        raise PaystackError("Could not reach the payment provider. Try again.")
    if not data.get("status"):
        raise PaystackError(data.get("message", "Payment provider error."))
    return data["data"]


def list_banks():
    global _banks_cache
    if not _banks_cache:
        seen = {}
        for page in range(1, 6):
            chunk = _call("GET", "/bank", params={"country": "nigeria",
                                                  "perPage": 100, "page": page})
            new = [b for b in chunk if b["code"] not in seen]
            if not new:
                break
            for b in new:
                seen[b["code"]] = {"name": b["name"], "code": b["code"]}
        _banks_cache = sorted(seen.values(), key=lambda b: b["name"])
    return _banks_cache


def resolve_account(account_number, bank_code):
    key = (account_number, bank_code)
    if key in _resolve_cache:
        return _resolve_cache[key]
    try:
        data = _call("GET", "/bank/resolve",
                     params={"account_number": account_number, "bank_code": bank_code})
    except PaystackError as error:
        if "daily limit" in str(error).lower():
            raise ResolveLimitError(str(error))
        raise
    _resolve_cache[key] = data["account_name"]
    return data["account_name"]


def create_recipient(name, account_number, bank_code):
    data = _call("POST", "/transferrecipient",
                 json={"type": "nuban", "name": name,
                       "account_number": account_number,
                       "bank_code": bank_code, "currency": "NGN"})
    return data["recipient_code"]


def send_transfer(amount_kobo, recipient_code, reference, reason):
    data = _call("POST", "/transfer",
                 json={"source": "balance", "amount": amount_kobo,
                       "recipient": recipient_code, "reference": reference,
                       "reason": reason[:100]})
    return data.get("status", "pending")