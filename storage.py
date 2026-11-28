import os
from urllib.parse import quote

import httpx

BUCKET = "purchase-orders"
MAX_BYTES = 5 * 1024 * 1024


class StorageUnavailable(Exception):
    pass


def request(method, path, expected, **kwargs):
    base = os.getenv("SUPABASE_URL", "").rstrip("/")
    key = os.getenv("SUPABASE_STORAGE_KEY")
    if not base or not key:
        raise StorageUnavailable()
    headers = {"apikey": key, **kwargs.pop("headers", {})}
    if not key.startswith("sb_secret_"):
        headers["Authorization"] = f"Bearer {key}"
    try:
        response = httpx.request(method, f"{base}/storage/v1/{path}", headers=headers, timeout=8, **kwargs)
    except httpx.HTTPError:
        raise StorageUnavailable() from None
    if response.status_code not in expected:
        raise StorageUnavailable()
    return response


def upload(key, data):
    path = f"object/{BUCKET}/{quote(key, safe='/')}"
    request("POST", path, {200, 201}, content=data, headers={"Content-Type": "application/pdf"})


def remove(key):
    request("DELETE", f"object/{BUCKET}", {200}, json={"prefixes": [key]})


def signed_url(key):
    result = request(
        "POST", f"object/sign/{BUCKET}/{quote(key, safe='/')}", {200}, json={"expiresIn": 60}
    ).json()
    url = result.get("signedURL", "")
    if not url.startswith("/object/sign/"):
        raise StorageUnavailable()
    return os.environ["SUPABASE_URL"].rstrip("/") + "/storage/v1" + url
