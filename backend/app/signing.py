"""Short-lived signed URLs.

<video> and <img> tags can't send an Authorization header, so the API hands signed
URLs to signed-in users. A URL is valid only for its path and until it expires. Video links
also carry the member they were made for (`u`), so a shared link shows up in the log.
"""

import hashlib
import hmac
import time
from urllib.parse import urlencode

from app.config import settings


def _sig(path: str, exp: int, user: str | None = None) -> str:
    msg = (f"{path}|{exp}|{user}" if user else f"{path}|{exp}").encode()
    return hmac.new(settings.url_signing_secret.encode(), msg, hashlib.sha256).hexdigest()[:32]


def sign_path(path: str, ttl_s: int | None = None, user: str | None = None) -> str:
    exp = int(time.time()) + (ttl_s or settings.signed_url_ttl_s)
    params = {"exp": exp, "sig": _sig(path, exp, user)}
    if user:
        params["u"] = user
    return f"{path}?{urlencode(params)}"


def verify(path: str, exp: int, sig: str, user: str | None = None) -> bool:
    if exp < time.time():
        return False
    return hmac.compare_digest(_sig(path, exp, user), sig)
