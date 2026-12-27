"""Render a fictional, contact-free example. Run from the repository root."""
from pathlib import Path

from analytics import export_html_report, summarize


def example_stats():
    records = [
        {"role": role, "email_sent_status": "pending" if i >= 6 else "sent"}
        for i, role in enumerate(["Engineering", "Design", "Design", "Operations",
                                  "Engineering", "Operations", "Engineering", "Design"])
    ]
    history = [
        {"message_id": key, "email_sent_status": state, "timestamp": day,
         "replied": reply, "followup_count": followups}
        for key, state, day, reply, followups in [
            ("sample-a", "sent", "2026-03-03", "0", "0"),
            ("sample-b", "sent", "2026-03-03", "0", "1"),
            ("sample-c", "sent", "2026-03-04", "1", "0"),
            ("sample-d", "sent", "2026-03-04", "0", "0"),
            ("sample-a", "sent", "2026-03-05", "1", "2"),
            ("sample-e", "sent", "2026-03-05", "0", "0"),
            ("sample-f", "sent", "", "1", "0"),
            ("sample-g", "failed", "2026-03-05", "0", "0"),
            ("sample-h", "unknown", "2026-03-05", "0", "0"),
        ]
    ]
    return summarize(records, history)


if __name__ == "__main__":
    target = Path(__file__).parent / "docs" / "index.html"
    export_html_report(example_stats(), target, example=True)
