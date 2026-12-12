import os
import requests


class DojahError(Exception):
    pass


def _get(path, params):
    app_id = os.environ.get("DOJAH_APP_ID", "")
    secret = os.environ.get("DOJAH_SECRET_KEY", "")
    if not app_id or not secret:
        raise DojahError("Identity provider is not configured.")
    base = os.environ.get("DOJAH_BASE_URL", "https://sandbox.dojah.io")
    headers = {"AppId": app_id, "Authorization": secret}
    try:
        response = requests.get(base + path, headers=headers,
                                params=params, timeout=20)
        data = response.json()
    except (requests.RequestException, ValueError):
        raise DojahError("Could not reach the identity provider. Try again.")
    if response.status_code != 200 or "entity" not in data:
        raise DojahError("Identity check failed. Check the number and try again.")
    return data["entity"]


def lookup_nin(nin):
    return _get("/api/v1/kyc/nin", {"nin": nin})


def lookup_bvn(bvn):
    return _get("/api/v1/kyc/bvn/full", {"bvn": bvn})