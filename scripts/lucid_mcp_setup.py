#!/usr/bin/env python3
"""One-time interactive setup for Lucid MCP OAuth credentials.

Run this script once to register a client via Dynamic Client Registration,
complete the OAuth Authorization Code flow with PKCE, and obtain a
refresh token for headless use.

Usage:
    uv run python scripts/lucid_mcp_setup.py

Output:
    Prints env vars to add to your .env file:
        LUCID_MCP_CLIENT_ID=...
        LUCID_MCP_CLIENT_SECRET=...
        LUCID_MCP_REFRESH_TOKEN=...
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import secrets
import sys
import threading
import urllib.parse
import webbrowser

import httpx

MCP_BASE = "https://mcp.lucid.app"
REGISTRATION_ENDPOINT = f"{MCP_BASE}/oauth/register"
AUTHORIZATION_ENDPOINT = f"{MCP_BASE}/oauth/authorize"
TOKEN_ENDPOINT = f"{MCP_BASE}/oauth/token"

REDIRECT_PORT = 19482
REDIRECT_URI = f"http://localhost:{REDIRECT_PORT}/callback"


def _generate_pkce() -> tuple[str, str]:
    """Generate PKCE code_verifier and code_challenge (S256)."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _register_client(client: httpx.Client) -> tuple[str, str]:
    """Register a new OAuth client via Dynamic Client Registration."""
    print("[1/4] Registering OAuth client via DCR...")
    resp = client.post(
        REGISTRATION_ENDPOINT,
        json={
            "client_name": "Open Agent Tag Lucid Integration",
            "redirect_uris": [REDIRECT_URI],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "client_secret_post",
        },
    )
    resp.raise_for_status()
    data = resp.json()
    client_id = data["client_id"]
    client_secret = data.get("client_secret", "")
    print(f"  Client registered: {client_id}")
    return client_id, client_secret


def _get_authorization_code(client_id: str, code_challenge: str) -> str:
    """Open browser for consent and capture the authorization code via local redirect."""
    print("[2/4] Opening browser for Lucid authorization...")

    state = secrets.token_urlsafe(32)
    auth_code: str | None = None
    error_msg: str | None = None
    event = threading.Event()

    class CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            nonlocal auth_code, error_msg
            params = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)

            if params.get("error"):
                error_msg = params["error"][0]
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Authorization failed. Check terminal.")
            elif params.get("state", [None])[0] != state:
                error_msg = "State mismatch"
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"State mismatch. Try again.")
            else:
                auth_code = params["code"][0]
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    b"<html><body><h2>Authorization successful!</h2>"
                    b"<p>You can close this tab and return to the terminal.</p>"
                    b"</body></html>"
                )
            event.set()

        def log_message(self, *args):
            pass  # Suppress HTTP logs

    server = http.server.HTTPServer(("localhost", REDIRECT_PORT), CallbackHandler)
    thread = threading.Thread(target=server.handle_request, daemon=True)
    thread.start()

    auth_url = (
        f"{AUTHORIZATION_ENDPOINT}?"
        + urllib.parse.urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": REDIRECT_URI,
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
    )

    print(f"  Opening: {auth_url}")
    webbrowser.open(auth_url)
    print("  Waiting for authorization callback...")

    event.wait(timeout=300)
    server.server_close()

    if error_msg:
        print(f"  ERROR: {error_msg}", file=sys.stderr)
        sys.exit(1)
    if not auth_code:
        print("  ERROR: Timed out waiting for authorization", file=sys.stderr)
        sys.exit(1)

    print("  Authorization code received.")
    return auth_code


def _exchange_tokens(
    client: httpx.Client,
    client_id: str,
    client_secret: str,
    auth_code: str,
    code_verifier: str,
) -> tuple[str, str]:
    """Exchange authorization code for access + refresh tokens."""
    print("[3/4] Exchanging authorization code for tokens...")
    data = {
        "grant_type": "authorization_code",
        "code": auth_code,
        "redirect_uri": REDIRECT_URI,
        "client_id": client_id,
        "code_verifier": code_verifier,
    }
    if client_secret:
        data["client_secret"] = client_secret

    resp = client.post(TOKEN_ENDPOINT, data=data)
    resp.raise_for_status()
    tokens = resp.json()

    access_token = tokens["access_token"]
    refresh_token = tokens.get("refresh_token", "")

    if not refresh_token:
        print("  WARNING: No refresh_token returned. Token refresh will not work.", file=sys.stderr)

    print("  Tokens received successfully.")
    return access_token, refresh_token


def main() -> None:
    print("=" * 60)
    print("Lucid MCP OAuth Setup")
    print("=" * 60)
    print()

    code_verifier, code_challenge = _generate_pkce()

    with httpx.Client(timeout=30) as client:
        client_id, client_secret = _register_client(client)
        auth_code = _get_authorization_code(client_id, code_challenge)
        access_token, refresh_token = _exchange_tokens(
            client, client_id, client_secret, auth_code, code_verifier
        )

    print()
    print("[4/4] Setup complete! Add these to your .env file:")
    print("=" * 60)
    print(f"LUCID_MCP_CLIENT_ID={client_id}")
    if client_secret:
        print(f"LUCID_MCP_CLIENT_SECRET={client_secret}")
    print(f"LUCID_MCP_REFRESH_TOKEN={refresh_token}")
    print("=" * 60)
    print()
    print(f"Access token (for testing, expires soon): {access_token[:20]}...")
    print()
    print("Open Agent Tag will automatically refresh the access token on startup")
    print("using the refresh token above.")


if __name__ == "__main__":
    main()
