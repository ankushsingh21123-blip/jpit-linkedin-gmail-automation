"""Per-run logs (added 25 Nov 2026).

Every run writes its own folder under logs/:

    logs/<YYYYMMDD-HHMMSS>/
        run.json        counts, accepted/rejected posts, send results
        recruiters.csv  the recruiters found in THIS run only
                        (same headers as the cumulative recruiters.csv)

Logs are git-ignored runtime output. They are what the video walkthrough
and any later audit should point at: one folder per run, no guessing
which rows came from where.
"""

import csv
import json
import os
from datetime import datetime

from store import RECRUITERS_HEADERS

LOGS_DIR = "logs"


def new_run_dir(base=LOGS_DIR, now=None):
    """Create logs/<YYYYMMDD-HHMMSS>/ and return its path."""
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    path = os.path.join(base, stamp)
    os.makedirs(path, exist_ok=True)
    return path


def write_run_log(run_dir, summary):
    """Write summary (a JSON-serialisable dict) to run.json. Returns path."""
    path = os.path.join(run_dir, "run.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    return path


def export_recruiters_csv(run_dir, records):
    """Write this run's accepted recruiter records to recruiters.csv.

    Same headers as the cumulative store, so the file can be opened
    directly in Excel / Google Sheets. Returns the file path.
    """
    path = os.path.join(run_dir, "recruiters.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=RECRUITERS_HEADERS)
        writer.writeheader()
        for record in records:
            writer.writerow({h: record.get(h, "") for h in RECRUITERS_HEADERS})
    return path
