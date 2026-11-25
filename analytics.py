"""Analytics reporting (spec 2, goal 7).

Computes pipeline statistics from the two CSV stores and exports a
dark-themed HTML dashboard (analytics_report.html) -- all inline CSS,
no external assets, so the file opens anywhere.
"""

import os
from collections import Counter

from store import HISTORY_FILE, RECRUITERS_FILE, read_all


def compute_stats(recruiters_file=RECRUITERS_FILE, history_file=HISTORY_FILE):
    """Return a dict of counts. Safe on missing/empty files."""
    recruiters = read_all(recruiters_file) if os.path.exists(recruiters_file) else []
    history = read_all(history_file) if os.path.exists(history_file) else []

    status_counts = Counter(r.get("email_sent_status", "") for r in recruiters)
    sent = [r for r in history if r.get("email_sent_status") == "sent"]
    failed = [r for r in history if r.get("email_sent_status") == "failed"]
    replied = [r for r in history if int(r.get("replied") or 0) == 1]
    followups = sum(int(r.get("followup_count") or 0) for r in history)
    by_role = Counter(r.get("role", "") for r in recruiters)
    by_day = Counter(r.get("timestamp", "")[:10] for r in history if r.get("timestamp"))

    return {
        "total_scraped": len(recruiters),
        "pending": status_counts.get("pending", 0),
        "sent": len(sent),
        "failed": len(failed),
        "replied": len(replied),
        "reply_rate_pct": round(100 * len(replied) / len(sent), 1) if sent else 0.0,
        "followups_sent": followups,
        "by_role": dict(by_role),
        "by_day": dict(sorted(by_day.items())),
    }


def export_html_report(stats, out_path="analytics_report.html"):
    """Write the dark-themed HTML dashboard (spec goal 7)."""
    rows = "".join(
        f"<tr><td>{day}</td><td>{count}</td></tr>"
        for day, count in stats["by_day"].items()
    )
    role_rows = "".join(
        f"<tr><td>{role}</td><td>{count}</td></tr>"
        for role, count in stats["by_role"].items()
    )
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>C2C Outreach Analytics</title>
<style>
body{{background:#0f172a;color:#e2e8f0;font-family:system-ui,sans-serif;margin:0;padding:24px}}
h1{{color:#38bdf8}} .cards{{display:flex;gap:16px;flex-wrap:wrap}}
.card{{background:#1e293b;border-radius:12px;padding:16px 24px;min-width:140px}}
.card b{{font-size:28px;color:#facc15;display:block}}
table{{border-collapse:collapse;margin-top:16px}}
td,th{{border:1px solid #334155;padding:8px 14px;text-align:left}}
th{{background:#1e293b;color:#38bdf8}}
</style></head><body>
<h1>C2C Outreach Analytics</h1>
<div class="cards">
<div class="card">Scraped<b>{stats["total_scraped"]}</b></div>
<div class="card">Pending<b>{stats["pending"]}</b></div>
<div class="card">Sent<b>{stats["sent"]}</b></div>
<div class="card">Failed<b>{stats["failed"]}</b></div>
<div class="card">Replied<b>{stats["replied"]}</b></div>
<div class="card">Reply rate<b>{stats["reply_rate_pct"]}%</b></div>
<div class="card">Follow-ups<b>{stats["followups_sent"]}</b></div>
</div>
<h2>By role</h2><table><tr><th>Role</th><th>Recruiters</th></tr>{role_rows}</table>
<h2>Sent per day</h2><table><tr><th>Date</th><th>Sent</th></tr>{rows}</table>
</body></html>"""
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    return out_path


def print_stats(stats):
    print("\n--- Analytics ---")
    for key in ("total_scraped", "pending", "sent", "failed", "replied",
                "reply_rate_pct", "followups_sent"):
        print(f"  {key}: {stats[key]}")
    print(f"  by_role: {stats['by_role']}")
    print(f"  by_day: {stats['by_day']}")
