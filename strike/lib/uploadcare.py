"""Uploadcare signed URL generation for secure CDN delivery.

DB stores only Uploadcare UUIDs — this module generates time-limited
signed CDN URLs on the fly when serving messages.

Ref: https://uploadcare.com/docs/security/secure-delivery/
"""

from __future__ import annotations

import hashlib
import hmac
import os
import time

UPLOADCARE_CDN = "https://ucarecdn.com"
URL_EXPIRY_SECONDS = 3600  # 1 hour


def _get_secret_key() -> str:
    key = os.environ.get("UPLOADCARE_SECRET_KEY", "")
    if not key:
        raise RuntimeError("UPLOADCARE_SECRET_KEY environment variable is not set")
    return key


def generate_signed_url(uuid: str, secret_key: str | None = None) -> str:
    """Generate a time-limited signed Uploadcare CDN URL.

    Format: https://ucarecdn.com/{uuid}/?token=exp={expiry}&hmac={signature}
    """
    secret = secret_key or _get_secret_key()
    expiry = int(time.time()) + URL_EXPIRY_SECONDS
    url_path = f"/{uuid}/"
    signature_string = f"{url_path}{expiry}"
    signature = hmac.new(
        secret.encode(), signature_string.encode(), hashlib.sha256
    ).hexdigest()
    return f"{UPLOADCARE_CDN}{url_path}?token=exp={expiry}&hmac={signature}"
