"""A Cloudflare browser challenge is reported as an edge block, never as bad credentials."""
from __future__ import annotations

import httpx

from app.remote_servers.edge import EDGE_BLOCK_ADVICE, edge_block


def test_cf_mitigated_header_is_a_challenge():
    resp = httpx.Response(403, headers={"cf-mitigated": "challenge", "cf-ray": "8abc123-LHR"}, text="")
    msg = edge_block(resp)
    assert msg is not None
    assert "Cloudflare" in msg and "8abc123-LHR" in msg and "403" in msg
    assert "WAF" in EDGE_BLOCK_ADVICE


def test_challenge_page_body_behind_cloudflare_server():
    body = "<html><head><title>Just a moment...</title></head><script>window._cf_chl_opt={}</script></html>"
    resp = httpx.Response(503, headers={"server": "cloudflare"}, text=body)
    assert edge_block(resp) == "HTTP 503 — blocked by Cloudflare bot protection (ray unknown)"


def test_real_auth_failure_is_not_a_challenge():
    assert edge_block(httpx.Response(401, headers={"server": "cloudflare"}, text="Unauthorized")) is None
    assert edge_block(httpx.Response(403, json={"detail": "Invalid token"})) is None
    # Behind Cloudflare, but the origin itself refused: no challenge markers.
    assert edge_block(httpx.Response(403, headers={"server": "cloudflare"}, text="Forbidden")) is None
    # Markers without the Cloudflare server header are not trusted.
    assert edge_block(httpx.Response(403, text="<title>Just a moment...</title>")) is None


def test_success_is_never_a_block():
    assert edge_block(httpx.Response(200, headers={"cf-mitigated": "challenge"})) is None
