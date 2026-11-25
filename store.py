"""Flat CSV database helpers (spec section 4).

The pipeline stores all state in two CSV files so nothing needs a server:

    recruiters.csv          scraped recruiter records (spec 4.1)
    email_sent_history.csv  outreach history, follow-ups, replies (spec 4.2)

Headers are checked and migrated at runtime (spec section 4): if a file is
missing a column, the column is added; if the file does not exist, it is
created with the full header row.
"""

import csv
import os

RECRUITERS_FILE = "recruiters.csv"
HISTORY_FILE = "email_sent_history.csv"

RECRUITERS_HEADERS = [
    "recruiter_name",
    "recruiter_email",
    "role",
    "post_url",
    "job_description",
    "email_sent_status",  # pending | sent | failed | mismatched_role
    "timestamp",          # YYYY-MM-DD HH:MM:SS
    "match_score",        # 0-100 keyword relevance score (see linkedin_scraper)
]

HISTORY_HEADERS = [
    "recruiter_name",
    "recruiter_email",  # primary key for de-duplication
    "role",
    "post_url",
    "candidate",
    "email_sent_status",  # sent | failed
    "timestamp",
    "subject",
    "message_id",       # SMTP Message-ID, used for follow-up threading
    "followup_count",   # default 0
    "last_followup_at",
    "replied",          # 0 = no reply, 1 = reply detected
]


def ensure_file(path, headers):
    """Create the CSV with headers if missing; add missing columns if needed."""
    if not os.path.exists(path):
        with open(path, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(headers)
        return
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        existing = next(reader, [])
    missing = [h for h in headers if h not in existing]
    if not missing:
        return
    rows = read_all(path)
    new_headers = existing + missing
    for row in rows:
        for h in missing:
            row.setdefault(h, "")
    write_all(path, new_headers, rows)


def read_all(path):
    """Read a CSV file into a list of dicts. Returns [] if the file is empty."""
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return [dict(r) for r in reader if any((v or "").strip() for v in r.values())]


def write_all(path, headers, rows):
    """Overwrite a CSV file with the given headers and rows."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for row in rows:
            writer.writerow({h: row.get(h, "") for h in headers})


def append_row(path, headers, row):
    """Append one row, creating/migrating the file first."""
    ensure_file(path, headers)
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writerow({h: row.get(h, "") for h in headers})


def update_row(path, headers, key_field, key_value, updates):
    """Update the first row where key_field == key_value. Returns True if found."""
    rows = read_all(path)
    found = False
    for row in rows:
        if row.get(key_field) == key_value:
            row.update(updates)
            found = True
    if found:
        write_all(path, headers, rows)
    return found


def find_row(path, key_field, key_value):
    """Return the first row where key_field == key_value, or None."""
    for row in read_all(path):
        if row.get(key_field) == key_value:
            return row
    return None
