"""Analytics reporting (spec 2, goal 7).

Computes pipeline statistics from the two CSV stores and exports a
dark-themed HTML dashboard (analytics_report.html) -- all inline CSS,
no external assets, so the file opens anywhere.
"""

import os
from datetime import date
from html import escape
from collections import Counter

from store import HISTORY_FILE, RECRUITERS_FILE, read_all


def compute_stats(recruiters_file=RECRUITERS_FILE, history_file=HISTORY_FILE):
    """Return a dict of counts. Safe on missing/empty files."""
    recruiters = read_all(recruiters_file) if os.path.exists(recruiters_file) else []
    history = read_all(history_file) if os.path.exists(history_file) else []

    return summarize(recruiters, history)


def summarize(recruiters, history):
    """Summarize records without retaining contact details or modifying input."""
    status_counts = Counter((r.get("email_sent_status") or "").strip().lower()
                            for r in recruiters)
    by_role = Counter((r.get("role") or "").strip() or "Unspecified" for r in recruiters)
    messages = {}
    failed = unclassified = duplicates = review_rows = 0
    for row_number, row in enumerate(history):
        status = (row.get("email_sent_status") or "").strip().lower()
        if status == "failed":
            failed += 1
            continue
        if status != "sent":
            unclassified += 1
            review_rows += 1
            continue

        # Without a stable ID we cannot reliably identify duplicate records.
        key = (row.get("message_id") or "").strip() or row_number
        reply = (row.get("replied") or "").strip()
        count = (row.get("followup_count") or "").strip() or "0"
        bad_row = reply not in ("", "0", "1")
        if not (count.isascii() and count.isdecimal() and len(count) <= 9):
            bad_row = True
            count = "0"
        try:
            day = date.fromisoformat((row.get("timestamp") or "").strip()[:10]).isoformat()
        except ValueError:
            day = None
            bad_row = True
        review_rows += int(bad_row)

        if key in messages:
            duplicates += 1
            old_day, old_reply, old_count = messages[key]
            if old_day and (not day or old_day < day):
                day = old_day
            messages[key] = (day, old_reply or reply == "1", max(old_count, int(count)))
        else:
            messages[key] = (day, reply == "1", int(count))

    sent = len(messages)
    replied = sum(reply for _, reply, _ in messages.values())
    by_day = Counter(day or "Unknown date" for day, _, _ in messages.values())
    return {
        "total_scraped": len(recruiters),
        "pending": status_counts.get("pending", 0),
        "sent": sent,
        "failed": failed,
        "replied": replied,
        "reply_rate_pct": round(100 * replied / sent, 1) if sent else 0.0,
        "followups_sent": sum(count for _, _, count in messages.values()),
        "duplicates": duplicates,
        "review_rows": review_rows,
        "unclassified": unclassified,
        "by_role": dict(by_role),
        "by_day": dict(sorted(by_day.items())),
    }


def export_html_report(stats, out_path="analytics_report.html", *, example=False):
    """Write the dark-themed HTML dashboard (spec goal 7)."""
    badge = ("Synthetic example · Read-only · No account or network connection"
             if example else "Local report · Review role labels before sharing")
    rows = "".join(
        f"<tr><td>{escape(str(day))}</td><td>{escape(str(count))}</td></tr>"
        for day, count in stats["by_day"].items()
    )
    role_rows = "".join(
        f"<tr><td>{escape(str(role))}</td><td>{escape(str(count))}</td></tr>"
        for role, count in stats["by_role"].items()
    )
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Outreach history review</title>
<style>
*{{box-sizing:border-box}}
body{{background:#101924;color:#edf2f6;font:16px/1.55 system-ui,sans-serif;margin:0;padding:clamp(16px,5vw,64px)}}
main{{max-width:960px;margin:auto;overflow-wrap:anywhere}}
small{{color:#96e8cf;font-weight:600}}
h1{{font:normal clamp(2rem,5vw,3.5rem)/1.1 Georgia,serif;letter-spacing:-.035em;margin:18px 0}}
h2{{font-size:1.15rem;margin:25px 0 10px}}
p{{max-width:74ch;color:#c7d3dd}}
.cards,.tables{{display:grid;gap:12px;grid-template-columns:repeat(4,minmax(0,1fr))}}
.card{{background:#1d2c3c;border-radius:10px;padding:16px;color:#c7d3dd;font-size:.95rem}}
.card b{{font-size:1.9rem;color:#fff;display:block;font-variant-numeric:tabular-nums}}
.card:first-child b{{color:#96e8cf}}
.tables{{grid-template-columns:repeat(2,minmax(0,1fr));gap:24px}}
table{{width:100%;border-collapse:collapse}}
td,th{{border-bottom:1px solid #3b4a5a;padding:10px 0;text-align:left}}
td:last-child,th:last-child{{text-align:right;padding-left:8px}}
th{{color:#96e8cf;font-size:.88rem}}
details{{margin-top:24px;padding:14px;border:1px solid #415569;border-radius:10px}}
summary{{cursor:pointer;font-weight:600}}
@media(max-width:650px){{.cards{{grid-template-columns:repeat(2,minmax(0,1fr))}}.tables{{grid-template-columns:1fr;gap:0}}}}
</style></head><body><main>
<small>{badge}</small>
<h1>Outreach history review</h1>
<p>Replies are counted once per successful message. Failed attempts stay outside the reply rate and daily totals.</p>
<div class="cards">
<div class="card">Reply rate<b>{stats["reply_rate_pct"]}%</b></div>
<div class="card">Sent<b>{stats["sent"]}</b></div>
<div class="card">Replied<b>{stats["replied"]}</b></div>
<div class="card">Failed attempts<b>{stats["failed"]}</b></div>
<div class="card">Source records<b>{stats["total_scraped"]}</b></div>
<div class="card">Pending<b>{stats["pending"]}</b></div>
<div class="card">Follow-ups<b>{stats["followups_sent"]}</b></div>
<div class="card">Duplicates merged<b>{stats.get("duplicates", 0)}</b></div>
</div>
<div class="tables">
<section><h2>Source records by role</h2><table><thead><tr><th>Role</th><th>Rows</th></tr></thead><tbody>{role_rows}</tbody></table></section>
<section><h2>Sent per day</h2><table><thead><tr><th>Date</th><th>Sent</th></tr></thead><tbody>{rows}</tbody></table></section>
</div>
<details open><summary>Review notes · {stats.get("review_rows", 0)} rows flagged</summary>
<p>Unclassified history rows excluded from totals: {stats.get("unclassified", 0)}.
Missing or invalid dates appear under Unknown date. Unsupported reply flags and malformed follow-up counts contribute zero.</p>
<p>Repeated sent rows with the same message ID use the earliest valid day, any recorded reply and the highest cumulative follow-up count. Rows without IDs count separately.</p>
</details></main>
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
