"""
cc_connect.py - one-time Constant Contact authorization + connection test.

What it does:
  1. Reads your API key and client secret from cc_credentials.json
  2. Opens your browser so you can log in to Constant Contact and click Allow
  3. Catches the redirect on http://localhost:8888 and trades it for tokens
  4. Saves the tokens to cc_tokens.json (keep this file private)
  5. Proves the connection by printing your account name and contact lists

Run it again any time: once tokens exist it skips the browser, refreshes the
access token if needed, and re-runs the test.

Requires Python 3.8+ and no extra packages.
"""

import base64
import json
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRED_FILE = HERE / "cc_credentials.json"
TOKEN_FILE = HERE / "cc_tokens.json"

AUTH_URL = "https://authz.constantcontact.com/oauth2/default/v1/authorize"
TOKEN_URL = "https://authz.constantcontact.com/oauth2/default/v1/token"
API_BASE = "https://api.cc.email/v3"
REDIRECT_URI = "http://localhost:8888"  # must match the app settings exactly
SCOPES = "account_read contact_data offline_access"  # offline_access = refresh token
# Constant Contact's security filter rejects Python's default identity (HTTP 403),
# so every request names itself instead.
USER_AGENT = "TFC-CC-Sync/1.0 (+https://tenandfit.com)"


# ---------------------------------------------------------------- credentials
def load_credentials():
    if not CRED_FILE.exists():
        CRED_FILE.write_text(json.dumps(
            {"client_id": "PASTE_API_KEY_HERE",
             "client_secret": "PASTE_CLIENT_SECRET_HERE"}, indent=2))
        sys.exit(f"Created {CRED_FILE.name} next to this script.\n"
                 "Paste your API key and client secret into it, save, and run this again.")
    creds = json.loads(CRED_FILE.read_text())
    cid, secret = creds.get("client_id", ""), creds.get("client_secret", "")
    if not cid or not secret or "PASTE" in cid or "PASTE" in secret:
        sys.exit(f"Fill in {CRED_FILE.name} with your API key and client secret first.")
    return cid, secret


# --------------------------------------------------------------------- tokens
def token_request(client_id, client_secret, fields):
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    req = urllib.request.Request(
        TOKEN_URL,
        data=urllib.parse.urlencode(fields).encode(),
        method="POST",
        headers={
            "Authorization": f"Basic {basic}",
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            tokens = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace").strip()
        if body.lstrip().startswith("<"):                  # an HTML error page, not JSON
            import re
            title = re.search(r"<title>(.*?)</title>", body, re.I | re.S)
            body = f"(web page: {title.group(1).strip() if title else 'no title'})"
        sys.exit(f"Token request failed ({e.code}): {body[:500]}")
    tokens["expires_at"] = time.time() + int(tokens.get("expires_in", 0))
    return tokens


def save_tokens(tokens):
    TOKEN_FILE.write_text(json.dumps(tokens, indent=2))


def authorize(client_id, client_secret):
    """Browser login. Only needed the first time (or if tokens are lost)."""
    state = secrets.token_urlsafe(16)
    result = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" not in query and "error" not in query:
                self.send_response(204)  # ignore favicon and other noise
                self.end_headers()
                return
            result.update({k: v[0] for k, v in query.items()})
            ok = "code" in query and result.get("state") == state
            msg = ("Connected. You can close this tab and go back to the script window."
                   if ok else "Something went wrong. Check the script window for details.")
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(
                f"<html><body style='font-family:sans-serif;padding:2em'>"
                f"<h2>{msg}</h2></body></html>".encode())

        def log_message(self, *args):
            pass

    try:
        server = HTTPServer(("localhost", 8888), Handler)
    except OSError:
        sys.exit("Port 8888 is busy. Close whatever is using it and try again.")

    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": SCOPES,
        "state": state,
    }, quote_via=urllib.parse.quote)

    print("Opening your browser to log in to Constant Contact...")
    print("If it doesn't open, copy this link into your browser:\n")
    print(url, "\n")
    webbrowser.open(url)

    while "code" not in result and "error" not in result:
        server.handle_request()
    server.server_close()

    if "error" in result:
        sys.exit(f"Constant Contact returned an error: {result.get('error')} - "
                 f"{result.get('error_description', '')}")
    if result.get("state") != state:
        sys.exit("Security check failed (state mismatch). Run the script again.")

    # The code expires within minutes, so exchange it immediately.
    tokens = token_request(client_id, client_secret, {
        "code": result["code"],
        "redirect_uri": REDIRECT_URI,
        "grant_type": "authorization_code",
    })
    save_tokens(tokens)
    print(f"Tokens saved to {TOKEN_FILE.name}.")
    return tokens


def get_access_token(client_id, client_secret):
    """Returns a valid access token, refreshing it if it's expired or close to it."""
    tokens = json.loads(TOKEN_FILE.read_text())
    if time.time() < tokens.get("expires_at", 0) - 300:
        return tokens["access_token"]

    print("Access token expired, refreshing...")
    new = token_request(client_id, client_secret, {
        "refresh_token": tokens["refresh_token"],
        "grant_type": "refresh_token",
    })
    # Long-lived refresh tokens may not come back on refresh; keep the old one.
    new.setdefault("refresh_token", tokens["refresh_token"])
    save_tokens(new)
    return new["access_token"]


# ------------------------------------------------------------------------ API
def api_get(path, access_token):
    req = urllib.request.Request(
        API_BASE + path,
        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json",
                 "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        sys.exit(f"API call {path} failed ({e.code}): {body}")


# ----------------------------------------------------------------------- main
def main():
    client_id, client_secret = load_credentials()

    if not TOKEN_FILE.exists():
        authorize(client_id, client_secret)

    token = get_access_token(client_id, client_secret)

    account = api_get("/account/summary", token)
    print("\nConnected to Constant Contact account:",
          account.get("organization_name") or account.get("contact_email") or "(no name set)")

    lists = api_get("/contact_lists?include_count=true&limit=100", token)
    print("\nContact lists:")
    for lst in lists.get("lists", []):
        print(f"  - {lst.get('name')}  ({lst.get('membership_count', '?')} contacts)  "
              f"id={lst.get('list_id')}")
    print("\nIntegration works. Next step is pushing contacts into one of these lists.")


if __name__ == "__main__":
    main()
