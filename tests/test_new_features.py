"""Tests for the 25 Nov additions: editable templates, keyword match
score, per-run logs, and Gmail API OAuth. All offline -- network calls
are mocked. No LinkedIn, no Gmail, no credentials.

Run:  python -m unittest discover -s tests -v
"""

import base64
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import gmail_oauth  # noqa: E402
import gmail_sender  # noqa: E402
import main as pipeline_main  # noqa: E402
from gmail_sender import _resolve_transport, compose_email, load_template, send_outreach  # noqa: E402
from linkedin_scraper import keyword_match_score, matched_keywords, process_posts  # noqa: E402
from runlog import export_recruiters_csv, new_run_dir, write_run_log  # noqa: E402
from store import HISTORY_HEADERS, RECRUITERS_HEADERS, ensure_file, read_all  # noqa: E402

CANDIDATE = {
    "name": "Ankush Singh",
    "email": "ankushsingh21123@gmail.com",
    "phone": "+91 8523048480",
    "linkedin": "https://www.linkedin.com/in/ankush-singh-8b43b3388/",
    "availability": "Immediate",
    "experience": "2nd-year B.Tech CS student",
}


class TestTemplates(unittest.TestCase):
    def test_load_template_reads_file(self):
        text = load_template("outreach")
        self.assertIn("{recruiter_name}", text)
        self.assertIn("My tailored resume is attached", text)

    def test_load_followup_template(self):
        text = load_template("followup")
        self.assertIn("{value_prop}", text)
        self.assertIn("follow up", text)

    def test_load_template_falls_back_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            orig = gmail_sender.TEMPLATES_DIR
            gmail_sender.TEMPLATES_DIR = tmp  # empty: no .txt files
            try:
                text = load_template("outreach")
                self.assertIn("{recruiter_name}", text)
                self.assertIn("My tailored resume is attached", text)
            finally:
                gmail_sender.TEMPLATES_DIR = orig

    def test_compose_uses_edited_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "outreach.txt"), "w", encoding="utf-8") as f:
                f.write("CUSTOM {recruiter_name} {role} {hook} {candidate_summary} "
                        "{availability} {candidate_name} {candidate_email} "
                        "{candidate_phone} {candidate_linkedin}")
            orig = gmail_sender.TEMPLATES_DIR
            gmail_sender.TEMPLATES_DIR = tmp
            try:
                recruiter = {"recruiter_name": "Priya", "recruiter_email": "p@x.com",
                             "role": "Java Developer", "job_description": "Java, AWS"}
                _msg, _subject, body = compose_email(recruiter, CANDIDATE, "Java, AWS")
                self.assertIn("CUSTOM", body)
                self.assertIn("Priya", body)
            finally:
                gmail_sender.TEMPLATES_DIR = orig


class TestMatchScore(unittest.TestCase):
    def test_score_zero_no_keywords(self):
        self.assertEqual(keyword_match_score("Great opportunity, apply now"), 0)
        self.assertEqual(keyword_match_score(""), 0)

    def test_score_counts_distinct_keywords(self):
        # java + spring boot + aws = 3 distinct -> 30 ("spring" is dropped
        # because "spring boot" already covers it).
        self.assertEqual(
            keyword_match_score("Hiring Java Developer, Spring Boot, AWS, Dallas TX"), 30)

    def test_score_dedupes_javascript(self):
        # "javascript" must not also count "java".
        self.assertEqual(matched_keywords("JavaScript developer"), ["javascript"])
        self.assertEqual(keyword_match_score("JavaScript developer"), 10)

    def test_score_caps_at_100(self):
        text = ("java spring boot microservices rest api kafka aws docker "
                "kubernetes jenkins git postgresql react")
        self.assertEqual(keyword_match_score(text), 100)

    def test_process_posts_records_match_score(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "recruiters.csv")
            posts = [{"author": "A",
                      "text": "Java Developer C2C Dallas, TX, Spring Boot, AWS. a@b.com",
                      "post_url": "u1", "posted_hours_ago": 2}]
            accepted, _rejected = process_posts(posts, "Java Developer", recruiters_file=path)
            self.assertEqual(len(accepted), 1)
            self.assertEqual(accepted[0]["match_score"], 30)
            rows = read_all(path)
            self.assertEqual(rows[0]["match_score"], "30")

    def test_min_match_score_rejects(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "recruiters.csv")
            posts = [{"author": "A",
                      "text": "Java Developer C2C Dallas, TX, Spring Boot, AWS. a@b.com",
                      "post_url": "u1", "posted_hours_ago": 2}]
            with mock.patch.dict(os.environ, {"MIN_MATCH_SCORE": "50"}):
                accepted, rejected = process_posts(posts, "Java Developer", recruiters_file=path)
            self.assertEqual(accepted, [])
            self.assertEqual([r for _, r in rejected], ["low keyword match score"])


class TestRunLog(unittest.TestCase):
    def test_new_run_dir_write_and_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = new_run_dir(base=os.path.join(tmp, "logs"))
            self.assertTrue(os.path.isdir(run_dir))
            summary = {"run": "demo", "posts_seen": 8, "accepted": 3}
            log_path = write_run_log(run_dir, summary)
            with open(log_path, encoding="utf-8") as f:
                self.assertEqual(json.load(f), summary)
            records = [{"recruiter_name": "A", "recruiter_email": "a@b.com",
                        "role": "Java Developer", "post_url": "u1",
                        "job_description": "Java", "email_sent_status": "pending",
                        "timestamp": "2026-11-25 10:00:00", "match_score": 40}]
            csv_path = export_recruiters_csv(run_dir, records)
            rows = read_all(csv_path)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["recruiter_email"], "a@b.com")
            self.assertEqual(rows[0]["match_score"], "40")


class TestGmailOAuth(unittest.TestCase):
    def test_build_auth_url(self):
        url = gmail_oauth.build_auth_url("cid123", "http://127.0.0.1:8080")
        self.assertIn("accounts.google.com", url)
        self.assertIn("client_id=cid123", url)
        self.assertIn("gmail.send", url)
        self.assertIn("access_type=offline", url)

    def test_build_raw_message_round_trip(self):
        from email.mime.text import MIMEText

        msg = MIMEText("hello")
        msg["To"] = "p@x.com"
        msg["Subject"] = "Test"
        raw = gmail_oauth.build_raw_message(msg)
        decoded = base64.urlsafe_b64decode(raw).decode("utf-8", "replace")
        self.assertIn("p@x.com", decoded)
        self.assertIn("Test", decoded)

    def test_exchange_code_success(self):
        fake = mock.Mock()
        fake.status_code = 200
        fake.json.return_value = {
            "access_token": "ya29.new", "refresh_token": "1//refresh",
            "expires_in": 3600, "token_type": "Bearer",
        }
        with mock.patch.object(gmail_oauth.requests, "post", return_value=fake):
            token = gmail_oauth.exchange_code(
                "code123", "cid", "csecret", "http://localhost")
        self.assertEqual(token["access_token"], "ya29.new")
        self.assertEqual(token["refresh_token"], "1//refresh")
        self.assertGreater(token["expires_at"], 0)

    def test_exchange_code_failure_raises(self):
        fake = mock.Mock()
        fake.status_code = 400
        fake.text = "invalid_grant"
        with mock.patch.object(gmail_oauth.requests, "post", return_value=fake):
            with self.assertRaises(RuntimeError):
                gmail_oauth.exchange_code("bad", "cid", "csecret", "http://localhost")

    def test_refresh_access_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            token_path = os.path.join(tmp, "token.json")
            token = {"access_token": "old", "refresh_token": "1//refresh",
                     "expires_at": 0, "token_type": "Bearer"}
            fake = mock.Mock()
            fake.status_code = 200
            fake.json.return_value = {"access_token": "ya29.fresh", "expires_in": 3600}
            with mock.patch.object(gmail_oauth.requests, "post", return_value=fake):
                refreshed = gmail_oauth.refresh_access_token(
                    token, "cid", "csecret", token_file=token_path)
            self.assertEqual(refreshed["access_token"], "ya29.fresh")
            with open(token_path, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["access_token"], "ya29.fresh")

    def test_get_access_token_skips_refresh_when_valid(self):
        token = {"access_token": "ya29.valid", "refresh_token": "1//refresh",
                 "expires_at": 9999999999, "token_type": "Bearer"}
        with mock.patch.object(gmail_oauth.requests, "post",
                               side_effect=AssertionError("no HTTP expected")):
            self.assertEqual(gmail_oauth.get_access_token(token), "ya29.valid")

    def test_load_token_missing_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RuntimeError):
                gmail_oauth.load_token(os.path.join(tmp, "nope.json"))

    def test_resolve_transport(self):
        with tempfile.TemporaryDirectory() as tmp:
            token_path = os.path.join(tmp, "token.json")
            orig = gmail_oauth.TOKEN_FILE
            gmail_oauth.TOKEN_FILE = token_path
            try:
                self.assertEqual(_resolve_transport("smtp"), "smtp")
                self.assertEqual(_resolve_transport("auto"), "smtp")
                with self.assertRaises(RuntimeError):
                    _resolve_transport("oauth")
                with open(token_path, "w", encoding="utf-8") as f:
                    json.dump({"access_token": "x"}, f)
                self.assertEqual(_resolve_transport("auto"), "oauth")
                self.assertEqual(_resolve_transport("oauth"), "oauth")
            finally:
                gmail_oauth.TOKEN_FILE = orig

    def test_send_outreach_oauth_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = os.path.join(tmp, "history.csv")
            token_path = os.path.join(tmp, "token.json")
            with open(token_path, "w", encoding="utf-8") as f:
                json.dump({"access_token": "ya29.valid", "refresh_token": "1//r",
                           "expires_at": 9999999999, "token_type": "Bearer"}, f)
            orig_token = gmail_oauth.TOKEN_FILE
            orig_hist = gmail_sender.HISTORY_FILE
            gmail_oauth.TOKEN_FILE = token_path
            gmail_sender.HISTORY_FILE = hist
            try:
                with mock.patch.object(gmail_oauth, "send_raw",
                                       return_value="gmail-abc") as mock_send, \
                     mock.patch.object(gmail_sender, "_connect_smtp",
                                       side_effect=AssertionError("SMTP must not be used")):
                    recruiter = {"recruiter_name": "Priya", "recruiter_email": "p@x.com",
                                 "role": "Java Developer", "job_description": "Java, AWS"}
                    results = send_outreach([recruiter], CANDIDATE, dry_run=False,
                                            delay_seconds=0, transport="oauth")
                self.assertEqual(results[0]["status"], "sent")
                self.assertEqual(results[0]["gmail_id"], "gmail-abc")
                mock_send.assert_called_once()
                args, _kwargs = mock_send.call_args
                self.assertEqual(args[0], "ya29.valid")
                rows = read_all(hist)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["email_sent_status"], "sent")
            finally:
                gmail_oauth.TOKEN_FILE = orig_token
                gmail_sender.HISTORY_FILE = orig_hist

    def test_send_outreach_oauth_missing_token_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            orig = gmail_oauth.TOKEN_FILE
            gmail_oauth.TOKEN_FILE = os.path.join(tmp, "nope.json")
            try:
                with self.assertRaises(RuntimeError):
                    send_outreach([], CANDIDATE, dry_run=False, transport="oauth")
            finally:
                gmail_oauth.TOKEN_FILE = orig


class TestDemoSeed(unittest.TestCase):
    def test_ensure_demo_history_seeds_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = os.path.join(tmp, "history.csv")
            orig = pipeline_main.HISTORY_FILE
            pipeline_main.HISTORY_FILE = hist
            try:
                pipeline_main._ensure_demo_history()
                rows = read_all(hist)
                self.assertEqual(len(rows), 1)
                sent = datetime.strptime(rows[0]["timestamp"], "%Y-%m-%d %H:%M:%S").date()
                self.assertEqual((datetime.now().date() - sent).days, 7)
                pipeline_main._ensure_demo_history()
                self.assertEqual(len(read_all(hist)), 1)
            finally:
                pipeline_main.HISTORY_FILE = orig


if __name__ == "__main__":
    unittest.main()
