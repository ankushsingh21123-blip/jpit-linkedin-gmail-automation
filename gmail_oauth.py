"""Gmail API (OAuth 2.0) sender -- the primary path for live sends.

The operator completes Google's consent screen ONCE; tokens are saved to
token.json (git-ignored) and refreshed automatically afterwards. No Gmail
password is ever stored -- OAuth replaces passwords entirely. SMTP with an
App Password remains as a fallback (see gmail_sender._resolve_transport).

SETUP (one time, free, ~5 minutes):
  1. console.cloud.google.com -> create a project -> enable the Gmail API.
  2. APIs & Services -> Credentials -> Create Credentials -> OAuth client ID
     -> Desktop app.
  3. Download the client JSON and save it here as client_secret.json,
     OR put the id/secret in .env as GMAIL_OAUTH_CLIENT_ID /
     GMAIL_OAUTH_CLIENT_SECRET.
  4. Run the consent flow (opens Google's page in your browser):
         python gmail_oauth.py --auth
     Or, if no browser can open: print the URL, open it yourself, and
     paste the code back:
         python gmail_oauth.py --auth-url
         python gmail_oauth.py --auth-code <code>
  5. Send live with OAuth:
         python main.py --send --live --transport oauth
     (transport "auto" also picks OAuth whenever token.json exists.)

Only the gmail.send scope is requested. The token file contains an
access token (1 hour) plus a refresh token; get_access_token() refreshes
it silently when it is about to expire.

This module uses plain `requests` (already a project dependency) instead
of google-api-python-client, so no extra install is needed.
"""

import base64
import json
import os
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

from client_config import get_env

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
SCOPES = ["https://www.googleapis.com/auth/gmail.send"]

TOKEN_FILE = "token.json"
CLIENT_SECRET_FILE = "client_secret.json"


# ---------------------------------------------------------------------------
# Credentials + tokens
# ---------------------------------------------------------------------------

def load_client_credentials(client_secret_file=CLIENT_SECRET_FILE):
    """Return (client_id, client_secret).

    From client_secret.json (Google's download, "installed" or "web"
    section) when present, else from GMAIL_OAUTH_CLIENT_ID /
    GMAIL_OAUTH_CLIENT_SECRET in .env. Raises RuntimeError with the
    setup steps when neither exists.
    """
    if os.path.exists(client_secret_file):
        with open(client_secret_file, encoding="utf-8") as f:
            data = json.load(f)
        section = data.get("installed") or data.get("web") or {}
        client_id = section.get("client_id", "")
        client_secret = section.get("client_secret", "")
        if client_id and client_secret:
            return client_id, client_secret
    client_id = get_env("GMAIL_OAUTH_CLIENT_ID")
    client_secret = get_env("GMAIL_OAUTH_CLIENT_SECRET")
    if client_id and client_secret:
        return client_id, client_secret
    raise RuntimeError(
        "No Gmail OAuth client credentials found. Create a Desktop-app "
        "OAuth client at console.cloud.google.com (Gmail API enabled) and "
        "save it as client_secret.json, or set GMAIL_OAUTH_CLIENT_ID / "
        "GMAIL_OAUTH_CLIENT_SECRET in .env. See the module docstring."
    )


def build_auth_url(client_id, redirect_uri, state=None):
    """Google consent-screen URL for the gmail.send scope."""
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
    }
    if state:
        params["state"] = state
    return AUTH_URL + "?" + urllib.parse.urlencode(params)


def exchange_code(code, client_id, client_secret, redirect_uri):
    """Exchange an authorisation code for tokens. Returns the token dict
    (access_token, refresh_token, expires_at epoch, token_type)."""
    resp = requests.post(
        TOKEN_URL,
        data={
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
        timeout=30,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Token exchange failed ({resp.status_code}): {resp.text[:300]}")
    data = resp.json()
    return {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token", ""),
        "expires_at": time.time() + int(data.get("expires_in", 3600)),
        "token_type": data.get("token_type", "Bearer"),
    }


def save_token(token, token_file=None):
    """Save a token dict to token.json. The path is resolved at call time
    (not as a default argument) so tests can point TOKEN_FILE elsewhere."""
    token_file = token_file or TOKEN_FILE
    with open(token_file, "w", encoding="utf-8") as f:
        json.dump(token, f, indent=2)
    return token_file


def load_token(token_file=None):
    """Load token.json. Raises RuntimeError when it does not exist."""
    token_file = token_file or TOKEN_FILE
    if not os.path.exists(token_file):
        raise RuntimeError(
            f"Gmail OAuth token not found: {token_file}. Run: "
            "python gmail_oauth.py --auth"
        )
    with open(token_file, encoding="utf-8") as f:
        return json.load(f)


def refresh_access_token(token, client_id=None, client_secret=None,
                         token_file=None):
    """Refresh an expired access token with the refresh token. The
    refreshed token is saved back to token.json and returned."""
    if client_id is None or client_secret is None:
        client_id, client_secret = load_client_credentials()
    if not token.get("refresh_token"):
        raise RuntimeError(
            "No refresh token saved. Re-run: python gmail_oauth.py --auth"
        )
    resp = requests.post(
        TOKEN_URL,
        data={
            "refresh_token": token["refresh_token"],
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Token refresh failed ({resp.status_code}): {resp.text[:300]}")
    data = resp.json()
    token["access_token"] = data["access_token"]
    token["expires_at"] = time.time() + int(data.get("expires_in", 3600))
    save_token(token, token_file)
    return token


def get_access_token(token):
    """Return a valid access token, refreshing first when it is expired
    or about to expire (under 60 seconds left)."""
    if token.get("expires_at", 0) - time.time() < 60:
        token = refresh_access_token(token)
    return token["access_token"]


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------

def build_raw_message(mime_msg):
    """Base64url-encode a MIME message for the Gmail API users.messages.send
    endpoint ({"raw": ...})."""
    raw = base64.urlsafe_b64encode(mime_msg.as_bytes()).decode("ascii")
    return raw


def send_raw(access_token, raw):
    """POST a base64url message to the Gmail API. Returns the Gmail
    message id. Raises RuntimeError on failure."""
    resp = requests.post(
        SEND_URL,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        json={"raw": raw},
        timeout=30,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Gmail API send failed ({resp.status_code}): {resp.text[:300]}")
    return resp.json().get("id", "")


def send_via_oauth(recruiter, candidate, job_description, resume_path=None,
                   token=None):
    """Compose one outreach email (same template as the SMTP path) and
    send it through the Gmail API. Returns {"gmail_id", "message_id"}."""
    from gmail_sender import compose_email  # lazy: avoids a circular import

    token = token or load_token()
    access_token = get_access_token(token)
    msg, _subject, _body = compose_email(
        recruiter, candidate, job_description, resume_path)
    gmail_id = send_raw(access_token, build_raw_message(msg))
    return {"gmail_id": gmail_id, "message_id": msg["Message-ID"]}


# ---------------------------------------------------------------------------
# Consent flow (run by the operator, once)
# ---------------------------------------------------------------------------

def run_auth_flow():
    """Loopback consent flow: starts a temporary local server, opens
    Google's consent page, waits for the redirect with the code, and
    saves token.json. Returns the token dict."""
    client_id, client_secret = load_client_credentials()
    code_holder = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server naming
            params = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" in params:
                code_holder["code"] = params["code"][0]
                body = b"<h1>Done. You can close this tab and return to the terminal.</h1>"
            else:
                body = b"<h1>Something went wrong: no authorisation code received.</h1>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # keep the terminal quiet
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}"
    url = build_auth_url(client_id, redirect_uri)
    print("Opening Google's consent page in your browser...")
    print(url)
    print("If the browser does not open, copy the URL above into a browser.")
    webbrowser.open(url)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    deadline = time.time() + 300
    while "code" not in code_holder and time.time() < deadline:
        time.sleep(0.5)
    server.shutdown()
    server.server_close()
    if "code" not in code_holder:
        raise RuntimeError("Timed out waiting for the Google consent redirect (5 minutes).")
    token = exchange_code(code_holder["code"], client_id, client_secret, redirect_uri)
    save_token(token)
    print(f"Authorised. Token saved to {TOKEN_FILE} (refresh token included).")
    return token


def main(argv=None):
    """CLI: --auth (loopback flow), --auth-url (print URL for manual use),
    --auth-code CODE (exchange a pasted code), --test (build a test
    message without sending)."""
    import argparse

    parser = argparse.ArgumentParser(description="Gmail API OAuth setup for the C2C pipeline")
    parser.add_argument("--auth", action="store_true", help="run the loopback consent flow")
    parser.add_argument("--auth-url", action="store_true", help="print the consent URL (manual flow)")
    parser.add_argument("--auth-code", metavar="CODE", help="exchange a pasted authorisation code")
    parser.add_argument("--test", action="store_true", help="build a test message, do not send")
    args = parser.parse_args(argv)

    from client_config import load_env

    load_env()
    if args.auth:
        run_auth_flow()
        return 0
    if args.auth_url:
        client_id, _secret = load_client_credentials()
        print(build_auth_url(client_id, "http://localhost"))
        print("\nOpen that URL, sign in, allow access, then copy the code")
        print("from the address bar and run: python gmail_oauth.py --auth-code <code>")
        return 0
    if args.auth_code:
        client_id, client_secret = load_client_credentials()
        token = exchange_code(args.auth_code, client_id, client_secret, "http://localhost")
        save_token(token)
        print(f"Authorised. Token saved to {TOKEN_FILE} (refresh token included).")
        return 0
    if args.test:
        from email.mime.text import MIMEText

        test_msg = MIMEText("Gmail API OAuth test message (not sent).")
        test_msg["To"] = "test@example.com"
        test_msg["Subject"] = "C2C pipeline OAuth test"
        raw = build_raw_message(test_msg)
        print(f"Test message built OK ({len(raw)} chars base64url). Nothing was sent.")
        print("Run --auth first to save a token, then --send --live --transport oauth.")
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
