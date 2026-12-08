"""Recognise a response blocked by an edge proxy (Cloudflare bot protection) rather
than by the target service.

A challenge page means the service never saw the request, so no credentials were
checked; diagnostics and deploys must not report it as "credentials rejected".
``cf-mitigated: challenge`` alone is enough; the ``server`` header is only needed for
the body-marker test.
"""
from __future__ import annotations

from typing import Any, Optional

_CHALLENGE_MARKERS = (
    "_cf_chl_opt",
    "challenge-platform",
    "cf-browser-verification",
    "<title>Just a moment...</title>",
    "Attention Required! | Cloudflare",
)

EDGE_BLOCK_ADVICE = (
    "The request was stopped by Cloudflare in front of the server, not by the server itself. "
    "In the Cloudflare dashboard add a WAF custom rule that skips the bot and challenge checks for the deploy "
    "and health paths (or for this backend's IP address), or turn off Bot Fight Mode / Under Attack mode for the site. "
    "If the site is behind Cloudflare Access, send a service token as custom headers "
    "(CF-Access-Client-Id / CF-Access-Client-Secret)."
)


def edge_block(resp: Any) -> Optional[str]:
    status = getattr(resp, "status_code", None)
    if status not in (403, 429, 503):
        return None
    headers = getattr(resp, "headers", {}) or {}
    mitigated = (headers.get("cf-mitigated") or "").lower() == "challenge"
    if not mitigated and "cloudflare" in (headers.get("server") or "").lower():
        try:
            body = (resp.text or "")[:6000]
        except Exception:
            body = ""
        mitigated = any(m in body for m in _CHALLENGE_MARKERS)
    if not mitigated:
        return None
    ray = headers.get("cf-ray") or "unknown"
    return f"HTTP {status} — blocked by Cloudflare bot protection (ray {ray})"
