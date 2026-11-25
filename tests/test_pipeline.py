"""Tests for the C2C pipeline. Everything here runs offline with mocks and
sample data -- no LinkedIn, no Gmail, no credentials, no network.

Run:  python -m unittest discover -s tests -v
"""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analytics import compute_stats  # noqa: E402
from client_config import load_env  # noqa: E402
from followup_sender import find_due_followups  # noqa: E402
from gmail_sender import already_sent, build_hook, build_subject, compose_email  # noqa: E402
from imap_reply_detector import match_replies  # noqa: E402
from linkedin_scraper import (  # noqa: E402
    build_search_query,
    extract_emails,
    filter_post,
    has_domain_mismatch,
    is_bench_post,
    is_usa_job,
    process_posts,
)
from resume_customizer import extract_sections, top_jd_keywords  # noqa: E402
from store import (  # noqa: E402
    HISTORY_HEADERS,
    RECRUITERS_HEADERS,
    append_row,
    ensure_file,
    read_all,
)


class TestScraperFilters(unittest.TestCase):
    def test_search_query_format(self):
        self.assertEqual(
            build_search_query("Java Developer"),
            'Java Developer + C2C -hotlist -fulltime -"available consultants" -Bench',
        )

    def test_extract_emails_mailto_first(self):
        text = "Contact me: <a href='mailto:boss@company.com'>email</a> or plain hr@company.com"
        self.assertEqual(extract_emails(text), ["boss@company.com", "hr@company.com"])

    def test_extract_emails_none(self):
        self.assertEqual(extract_emails("No email here, just a phone 555-1234"), [])

    def test_usa_job_accepts_us_city(self):
        self.assertTrue(is_usa_job("Java Developer, Dallas, TX, USA"))

    def test_usa_job_rejects_india(self):
        self.assertFalse(is_usa_job("Java Developer, Pune, India"))

    def test_usa_job_rejects_canada(self):
        self.assertFalse(is_usa_job("Java Developer, Toronto, Canada"))

    def test_usa_job_rejects_unknown_location(self):
        self.assertFalse(is_usa_job("Java Developer, great opportunity, apply now"))

    def test_bench_post_detected(self):
        self.assertTrue(is_bench_post("Java Developer available on my bench"))
        self.assertTrue(is_bench_post("I am marketing my consultant for C2C"))
        self.assertFalse(is_bench_post("Hiring Java Developer C2C in Dallas"))

    def test_domain_mismatch(self):
        self.assertTrue(has_domain_mismatch("Hiring QA Engineer, Selenium, JIRA"))
        self.assertFalse(has_domain_mismatch("Hiring Java Developer, Spring Boot"))

    def test_filter_post_accepts_valid(self):
        post = {
            "text": "Hiring Java Developer C2C Dallas, TX, USA. Spring Boot. Email me at a@b.com",
            "posted_hours_ago": 5,
        }
        ok, reason = filter_post(post)
        self.assertTrue(ok, reason)

    def test_filter_post_rejects_old(self):
        post = {"text": "Hiring Java Developer C2C Dallas, TX a@b.com", "posted_hours_ago": 30}
        ok, reason = filter_post(post)
        self.assertFalse(ok)
        self.assertEqual(reason, "older than 24h")

    def test_process_posts_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "recruiters.csv")
            posts = [
                {"author": "A", "text": "Java Developer C2C Dallas, TX a@b.com", "post_url": "u1", "posted_hours_ago": 2},
                {"author": "B", "text": "Java Developer C2C Pune, India b@c.com", "post_url": "u2", "posted_hours_ago": 2},
                {"author": "A2", "text": "Java Developer C2C Dallas, TX a@b.com", "post_url": "u3", "posted_hours_ago": 2},
            ]
            accepted, rejected = process_posts(posts, "Java Developer", recruiters_file=path)
            self.assertEqual(len(accepted), 1)
            self.assertEqual(accepted[0]["recruiter_email"], "a@b.com")
            self.assertEqual(accepted[0]["email_sent_status"], "pending")
            reasons = [r for _, r in rejected]
            self.assertIn("not a USA job", reasons)
            self.assertIn("duplicate email", reasons)
            self.assertEqual(len(read_all(path)), 1)


class TestStore(unittest.TestCase):
    def test_ensure_file_creates_headers_and_migrates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "t.csv")
            ensure_file(path, RECRUITERS_HEADERS)
            self.assertEqual(read_all(path), [])
            # Simulate an old file missing columns: it gains them.
            with open(path, "w", newline="", encoding="utf-8") as f:
                f.write("recruiter_name,recruiter_email\nA,a@b.com\n")
            ensure_file(path, RECRUITERS_HEADERS)
            rows = read_all(path)
            self.assertEqual(rows[0]["recruiter_name"], "A")
            self.assertIn("email_sent_status", rows[0])


class TestGmailSender(unittest.TestCase):
    CANDIDATE = {
        "name": "Ankush Singh",
        "email": "ankushsingh21123@gmail.com",
        "phone": "+91 8523048480",
        "linkedin": "https://www.linkedin.com/in/ankush-singh-8b43b3388/",
        "availability": "Immediate",
        "experience": "2nd-year B.Tech CS student",
    }

    def test_build_hook_uses_top_keywords(self):
        jd = "Need Java, Spring Boot and AWS experience for microservices."
        hook = build_hook(jd, "Ankush Singh")
        self.assertIn("Spring Boot", hook)
        self.assertIn("Java", hook)

    def test_build_hook_no_keywords(self):
        hook = build_hook("Great role, apply now.", "Ankush Singh")
        self.assertIn("software developer", hook)

    def test_compose_email_headers_and_attachment(self):
        recruiter = {"recruiter_name": "Priya", "recruiter_email": "p@x.com",
                     "role": "Java Developer", "job_description": "Java, AWS"}
        msg, subject, body = compose_email(recruiter, self.CANDIDATE, "Java, AWS")
        self.assertEqual(msg["To"], "p@x.com")
        self.assertIn("Java Developer", subject)
        self.assertIn("Priya", body)
        self.assertTrue(msg["Message-ID"].startswith("<"))

    def test_already_sent_dedupes(self):
        with tempfile.TemporaryDirectory() as tmp:
            import gmail_sender
            path = os.path.join(tmp, "history.csv")
            ensure_file(path, HISTORY_HEADERS)
            append_row(path, HISTORY_HEADERS, {
                "recruiter_name": "Priya", "recruiter_email": "p@x.com",
                "role": "Java Developer", "post_url": "", "candidate": "Ankush Singh",
                "email_sent_status": "sent", "timestamp": "2026-11-17 10:00:00",
                "subject": "s", "message_id": "<m>", "followup_count": "0",
                "last_followup_at": "", "replied": "0",
            })
            orig = gmail_sender.HISTORY_FILE
            gmail_sender.HISTORY_FILE = path
            try:
                self.assertTrue(already_sent("P@x.com", "Ankush Singh"))
                self.assertFalse(already_sent("other@x.com", "Ankush Singh"))
            finally:
                gmail_sender.HISTORY_FILE = orig


class TestFollowupsAndReplies(unittest.TestCase):
    def _seed_history(self, path, rows):
        ensure_file(path, HISTORY_HEADERS)
        for row in rows:
            append_row(path, HISTORY_HEADERS, row)

    def test_find_due_followups(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h.csv")
            today = datetime(2026, 11, 24).date()
            sent_7 = (today - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
            sent_3 = (today - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")
            base = {"recruiter_name": "X", "role": "Java Developer", "post_url": "",
                    "candidate": "Ankush Singh", "email_sent_status": "sent",
                    "subject": "s", "message_id": "<m>", "last_followup_at": ""}
            self._seed_history(path, [
                {**base, "recruiter_email": "due@x.com", "timestamp": sent_7,
                 "followup_count": "0", "replied": "0"},
                {**base, "recruiter_email": "recent@x.com", "timestamp": sent_3,
                 "followup_count": "0", "replied": "0"},
                {**base, "recruiter_email": "replied@x.com", "timestamp": sent_7,
                 "followup_count": "0", "replied": "1"},
                {**base, "recruiter_email": "done@x.com", "timestamp": sent_7,
                 "followup_count": "1", "replied": "0"},
            ])
            due = find_due_followups(days=7, history_file=path, today=today)
            self.assertEqual([r["recruiter_email"] for r in due], ["due@x.com"])

    def test_match_replies_marks_replied(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h.csv")
            self._seed_history(path, [{
                "recruiter_name": "Neha", "recruiter_email": "neha@x.com",
                "role": "Java Developer", "post_url": "", "candidate": "Ankush Singh",
                "email_sent_status": "sent", "timestamp": "2026-11-17 10:00:00",
                "subject": "s", "message_id": "<m>", "followup_count": "0",
                "last_followup_at": "", "replied": "0",
            }])
            matched = match_replies(
                [{"from": "Neha Patel <neha@x.com>"},
                 {"from": "Spam <spam@x.com>"}],
                history_file=path)
            self.assertEqual(matched, ["neha@x.com"])
            self.assertEqual(read_all(path)[0]["replied"], "1")


class TestResumeCustomizer(unittest.TestCase):
    def test_extract_sections(self):
        sections = extract_sections("data/sample_resume.docx")
        self.assertTrue(any("Scal" in s for s in sections["summary"]))
        self.assertTrue(len(sections["projects"]) >= 2)
        self.assertTrue(any("React" in s for s in sections["skills"]))

    def test_top_jd_keywords(self):
        jd = "We need Java, Spring Boot, AWS and Docker for microservices."
        top = top_jd_keywords(jd, top_n=3)
        self.assertIn("spring boot", top)
        self.assertLessEqual(len(top), 3)


class TestAnalytics(unittest.TestCase):
    def test_compute_stats(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = os.path.join(tmp, "r.csv")
            hist = os.path.join(tmp, "h.csv")
            ensure_file(rec, RECRUITERS_HEADERS)
            ensure_file(hist, HISTORY_HEADERS)
            append_row(rec, RECRUITERS_HEADERS, {
                "recruiter_name": "A", "recruiter_email": "a@x.com",
                "role": "Java Developer", "post_url": "", "job_description": "",
                "email_sent_status": "pending", "timestamp": "2026-11-24 10:00:00"})
            append_row(hist, HISTORY_HEADERS, {
                "recruiter_name": "B", "recruiter_email": "b@x.com",
                "role": "Java Developer", "post_url": "", "candidate": "Ankush Singh",
                "email_sent_status": "sent", "timestamp": "2026-11-24 11:00:00",
                "subject": "s", "message_id": "<m>", "followup_count": "1",
                "last_followup_at": "", "replied": "1"})
            stats = compute_stats(rec, hist)
            self.assertEqual(stats["total_scraped"], 1)
            self.assertEqual(stats["sent"], 1)
            self.assertEqual(stats["replied"], 1)
            self.assertEqual(stats["reply_rate_pct"], 100.0)
            self.assertEqual(stats["followups_sent"], 1)


if __name__ == "__main__":
    unittest.main()
