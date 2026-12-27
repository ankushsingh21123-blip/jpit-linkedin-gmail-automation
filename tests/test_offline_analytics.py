"""Offline analytics checks. Every CSV is created in a fresh test directory."""
import csv
import tempfile
import unittest
from pathlib import Path

from analytics import compute_stats, export_html_report


class TestOfflineAnalytics(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.records = self.root / "records.csv"
        self.history = self.root / "history.csv"

    def write(self, path, *rows):
        with path.open("w", encoding="utf-8", newline="") as stream:
            csv.writer(stream).writerows(rows)

    def stats(self):
        return compute_stats(self.records, self.history)

    def test_failed_records_cannot_inflate_reply_rate_or_daily_sends(self):
        self.write(self.history,
                   ["email_sent_status", "replied", "timestamp"],
                   ["sent", "1", "2026-03-01 08:00:00"],
                   ["failed", "1", "2026-03-02 08:00:00"])
        stats = self.stats()
        self.assertEqual(stats["reply_rate_pct"], 100.0)
        self.assertEqual(stats["by_day"], {"2026-03-01": 1})
        self.assertEqual(stats["failed"], 1)

    def test_duplicate_snapshots_merge_replies_and_cumulative_followups(self):
        self.write(self.history,
                   ["email_sent_status", "message_id", "replied", "followup_count", "timestamp"],
                   ["sent", "row-1", "0", "1", "2026-01-01"],
                   [" SENT ", "row-1", "1", "2", "2026-01-02"],
                   ["sent", "", "0", "0", "2026-01-02"],
                   ["sent", "", "0", "0", "2026-01-02"])
        before = self.history.read_bytes()
        stats = self.stats()
        self.assertEqual(stats["sent"], 3)
        self.assertEqual(stats["replied"], 1)
        self.assertEqual(stats["reply_rate_pct"], 33.3)
        self.assertEqual(stats["followups_sent"], 2)
        self.assertEqual(stats["by_day"], {"2026-01-01": 1, "2026-01-02": 2})
        self.assertEqual(stats["duplicates"], 1)
        self.assertEqual(before, self.history.read_bytes())

    def test_unusable_fields_are_counted_without_disclosing_raw_data(self):
        self.write(self.history,
                   ["email_sent_status", "replied", "followup_count", "timestamp"],
                   ["sent", "unknown", "-1", "2026-02-30"],
                   ["sent", "0", "1.2", ""],
                   ["ignored", "0", "", ""])
        stats = self.stats()
        self.assertEqual(stats["by_day"], {"Unknown date": 2})
        self.assertEqual(stats["followups_sent"], 0)
        self.assertEqual(stats["review_rows"], 3)
        self.assertEqual(stats["unclassified"], 1)

    def test_export_escapes_labels_and_does_not_include_source_fields(self):
        self.write(self.records,
                   ["role", "email_sent_status", "job_description"],
                   ["<b>Group A</b>", " Pending ", "Fictional private detail"])
        html = self.root / "report.html"
        export_html_report(self.stats(), html)
        text = html.read_text(encoding="utf-8")
        self.assertIn("&lt;b&gt;Group A&lt;/b&gt;", text)
        self.assertNotIn("<b>Group A</b>", text)
        self.assertNotIn("Fictional private detail", text)
        self.assertEqual(self.stats()["pending"], 1)

    def test_missing_files_are_not_created(self):
        self.assertEqual(self.stats()["sent"], 0)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_published_demo_uses_only_fixed_fictional_records(self):
        from offline_example import example_stats

        stats = example_stats()
        self.assertEqual((stats["sent"], stats["replied"], stats["reply_rate_pct"]), (6, 3, 50.0))
        self.assertEqual(sum(stats["by_day"].values()), 6)
        self.assertEqual(stats["duplicates"], 1)
        self.assertEqual(stats["review_rows"], 2)
        doc = self.root / "sample.html"
        export_html_report(stats, doc, example=True)
        text = doc.read_text(encoding="utf-8")
        self.assertEqual(text, (Path(__file__).resolve().parents[1] / "docs/index.html").read_text(encoding="utf-8"))
        self.assertNotIn("sample-a", text)
        self.assertNotIn("<script", text)
        self.assertNotIn("<form", text)
        self.assertNotIn("http://", text)
        self.assertNotIn("https://", text)
