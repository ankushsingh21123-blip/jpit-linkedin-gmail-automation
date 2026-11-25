"""IMAP reply detector (spec 5.5).

Scans the Gmail inbox for replies from recruiters already contacted:

  1. Date windowing: the oldest unreplied sent email in
     email_sent_history.csv sets the search boundary (default 30 days).
  2. Connects to imap.gmail.com:993 via SSL, selects INBOX read-only.
  3. IMAP SEARCH: SINCE DD-Mon-YYYY.
  4. Fetches headers in batches of 100, extracts the sender address.
  5. Any sender matching a pending history row marks replied = 1.

A Gmail App Password (GMAIL_APP_PASSWORD) is used, never the normal
account password. For verification without Gmail, check_replies() accepts
a `sample_messages` list of {"from": ..., "date": ...} dicts (used by
main.py --demo with data/sample_inbox.json) and performs the same
matching logic.
"""

import imaplib
import email
from datetime import datetime, timedelta
from email.utils import parseaddr

from client_config import get_env
from store import HISTORY_FILE, HISTORY_HEADERS, read_all, update_row

IMAP_HOST = "imap.gmail.com"
IMAP_PORT = 993


def oldest_pending_date(history_file=HISTORY_FILE, default_days=30):
    """Timestamp of the oldest unreplied sent email, or (today - default)
    when there is none. Returns a datetime.date."""
    rows = read_all(history_file)
    dates = []
    for row in rows:
        if row.get("email_sent_status") == "sent" and int(row.get("replied") or 0) == 0:
            try:
                dates.append(datetime.strptime(row["timestamp"][:10], "%Y-%m-%d").date())
            except ValueError:
                pass
    if dates:
        return min(dates)
    return (datetime.now() - timedelta(days=default_days)).date()


def match_replies(messages, history_file=HISTORY_FILE):
    """Match a list of {"from": email, ...} messages against pending rows.
    Marks replied = 1 for matches. Returns the list of matched emails."""
    rows = read_all(history_file)
    pending = {
        row["recruiter_email"].lower(): row
        for row in rows
        if row.get("email_sent_status") == "sent" and int(row.get("replied") or 0) == 0
    }
    matched = []
    for msg in messages:
        sender = parseaddr(msg.get("from", ""))[1].lower()
        if sender in pending:
            update_row(history_file, HISTORY_HEADERS, "recruiter_email", sender,
                       {"replied": "1"})
            matched.append(sender)
    return matched


def check_replies(sample_messages=None, history_file=HISTORY_FILE):
    """Sync replies. With sample_messages (demo mode) no IMAP connection
    is made. Otherwise connects to Gmail IMAP and scans the inbox.
    Returns (matched_emails, since_date)."""
    since = oldest_pending_date(history_file)
    if sample_messages is not None:
        matched = match_replies(sample_messages, history_file)
        return matched, since

    gmail = get_env("GMAIL_EMAIL")
    app_pw = get_env("GMAIL_APP_PASSWORD")
    if not gmail or not app_pw:
        raise RuntimeError("GMAIL_EMAIL and GMAIL_APP_PASSWORD must be set in .env.")
    since_str = since.strftime("%d-%b-%Y")
    mail = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    try:
        mail.login(gmail, app_pw)
        mail.select("INBOX", readonly=True)
        _status, data = mail.search(None, "SINCE", since_str)
        ids = data[0].split() if data and data[0] else []
        messages = []
        for i in range(0, len(ids), 100):  # batches of 100 (spec 5.5)
            batch = ids[i:i + 100]
            for msg_id in batch:
                _status, fetched = mail.fetch(msg_id, "(BODY.PEEK[HEADER])")
                raw = fetched[0][1]
                parsed = email.message_from_bytes(raw)
                messages.append({"from": parsed.get("From", "")})
        matched = match_replies(messages, history_file)
        return matched, since
    finally:
        try:
            mail.logout()
        except Exception:
            pass
