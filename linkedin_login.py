"""LinkedIn login helper (spec 7.1).

Opens a HEADFUL Chromium window so the operator logs in manually once
(including any CAPTCHA / 2FA), waits until the LinkedIn home feed is
visible, then saves the browser state (cookies + local storage) to
session.json. Later runs reuse session.json and never ask for the
password again.

Run:  python linkedin_login.py
DO NOT run this in an automated / unattended way, and never put the
password in a file -- type it into the browser window yourself.
"""

import os

SESSION_FILE = "session.json"


def login_and_save_session(session_file=SESSION_FILE, headless=False):
    """Manual headful login; returns the session file path."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Run: pip install -r requirements.txt "
            "&& playwright install chromium"
        ) from exc

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context()
        page = context.new_page()
        page.goto("https://www.linkedin.com/login")
        print("A browser window is open. Log in to LinkedIn manually,")
        print("complete any CAPTCHA / 2FA, and wait for the home feed.")
        # Wait until the global nav (home feed) appears, up to 10 minutes.
        page.wait_for_selector("nav.global-nav", timeout=600_000)
        print("Login detected. Saving session...")
        context.storage_state(path=session_file)
        browser.close()
    print(f"Session saved to {session_file}. Keep this file private -- "
          "it contains your LinkedIn login cookies.")
    return session_file


if __name__ == "__main__":
    login_and_save_session()
    print("Done. You can now run: python main.py --scrape")
