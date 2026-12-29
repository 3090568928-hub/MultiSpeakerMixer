# -*- coding: utf-8 -*-
"""Request gatekeeping for the loopback console API (pure functions, unit-tested).

Layers, in order:
1. Host header allow-list      -> blocks DNS-rebinding (a remote page resolving to 127.0.0.1)
2. Origin / Sec-Fetch-Site     -> blocks cross-site requests from any other browser tab
3. X-UI-Token (random/launch)  -> blocks other local processes and blind CSRF
4. JSON-only POST bodies       -> HTML forms cannot send application/json cross-site
"""
from __future__ import annotations

import hmac
from dataclasses import dataclass
from typing import Mapping

TOKEN_HEADER = "x-ui-token"
BEACON_PATHS = frozenset({"/api/bye"})
MAX_BODY_BYTES = 64 * 1024


@dataclass(frozen=True)
class Verdict:
    status: int
    reason: str


def tokens_equal(supplied: str, expected: str) -> bool:
    if not supplied or not expected:
        return False
    return hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


def allowed_hosts(port: int) -> frozenset[str]:
    return frozenset({f"127.0.0.1:{port}", f"localhost:{port}"})


def allowed_origins(port: int) -> frozenset[str]:
    return frozenset({f"http://127.0.0.1:{port}", f"http://localhost:{port}"})


def check_request(
    method: str,
    path: str,
    headers: Mapping[str, str],
    token: str,
    port: int,
    query_token: str = "",
) -> Verdict | None:
    """Return ``None`` when the request may proceed, otherwise the HTTP error to send."""
    h = {str(k).lower(): str(v) for k, v in headers.items()}
    if h.get("host", "").lower() not in allowed_hosts(port):
        return Verdict(403, "host not allowed")
    origin = h.get("origin")
    if origin is not None and origin.lower() not in allowed_origins(port):
        return Verdict(403, "cross-origin request blocked")
    site = h.get("sec-fetch-site")
    if site is not None and site.lower() not in ("same-origin", "none"):
        return Verdict(403, "cross-site request blocked")
    if not path.startswith("/api/"):
        return None
    supplied = h.get(TOKEN_HEADER, "")
    if not supplied and path in BEACON_PATHS:
        supplied = query_token  # navigator.sendBeacon cannot set headers; endpoint is harmless
    if not supplied:
        return Verdict(401, "missing token")
    if not tokens_equal(supplied, token):
        return Verdict(401, "invalid token")
    if method.upper() == "POST" and path not in BEACON_PATHS:
        ctype = h.get("content-type", "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            return Verdict(415, "application/json required")
        try:
            length = int(h.get("content-length", "0") or "0")
        except ValueError:
            return Verdict(400, "bad content-length")
        if length < 0 or length > MAX_BODY_BYTES:
            return Verdict(413, "body too large")
    return None
