"""CLI entry point (spec section 2, main.py).

Interactive menu + scriptable flags:

    python main.py                 interactive menu
    python main.py --demo          full dry-run with sample data (no
                                   LinkedIn, no Gmail, no credentials)
    python main.py --scrape        scrape LinkedIn (needs session.json)
    python main.py --send --dry-run  compose + save emails, send nothing
    python main.py --send --live     LIVE send (asks you to type SEND)
    python main.py --followups     send due follow-ups (dry-run by default)
    python main.py --replies       sync replies from Gmail IMAP
    python main.py --report        print stats + export HTML dashboard

Live sending is deliberately hard to do by accident: it needs --live AND
typing SEND at the prompt. Everything else defaults to dry-run.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timedelta

from analytics import compute_stats, export_html_report, print_stats
from client_config import DEFAULTS, get_client, load_env
from followup_sender import send_followups
from gmail_sender import get_pending_recruiters, send_outreach
from imap_reply_detector import check_replies
from linkedin_scraper import load_sample_posts, process_posts, scrape
from resume_customizer import customize_resume
from runlog import export_recruiters_csv, new_run_dir, write_run_log
from store import (
    HISTORY_FILE, HISTORY_HEADERS, RECRUITERS_FILE, RECRUITERS_HEADERS,
    append_row, ensure_file, read_all,
)

CANDIDATE_KEY = "jordan"
SESSION_FILE = "session.json"


def _ensure_demo_history():
    """Seed one sent row dated exactly 7 days ago so the demo always has
    one due follow-up (follow-ups are due exactly 7 days after sending).
    Only seeds when no sent row exists yet -- on a real history it does
    nothing. This keeps the demo identical on a fresh clone, where the
    runtime CSVs start empty."""
    ensure_file(HISTORY_FILE, HISTORY_HEADERS)
    if any(r.get("email_sent_status") == "sent" for r in read_all(HISTORY_FILE)):
        return
    sent_at = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d 10:00:00")
    append_row(HISTORY_FILE, HISTORY_HEADERS, {
        "recruiter_name": "Neha Patel",
        "recruiter_email": "neha.patel.recruit@example.com",
        "role": "Java Developer",
        "post_url": "https://www.linkedin.com/posts/neha-patel_java-developer-seed-activity-1",
        "candidate": "Ankush Singh",
        "email_sent_status": "sent",
        "timestamp": sent_at,
        "subject": "Java Developer (C2C) - Java Developer | Available Immediately",
        "message_id": "<seed-msg-1@example.com>",
        "followup_count": "0",
        "last_followup_at": "",
        "replied": "0",
    })


def _demo():
    """End-to-end dry-run with sample data. Touches nothing real."""
    print("=== DEMO RUN (dry-run, sample data, no LinkedIn / no Gmail) ===")
    run_dir = new_run_dir()
    client, roles = get_client(CANDIDATE_KEY)
    ensure_file(RECRUITERS_FILE, RECRUITERS_HEADERS)
    ensure_file(HISTORY_FILE, HISTORY_HEADERS)

    # 1. Scrape (sample posts) -> recruiters.csv
    posts = load_sample_posts()
    accepted, rejected = process_posts(posts, roles["primary_role"])
    print(f"\n[1] Scrape: {len(posts)} sample posts -> {len(accepted)} accepted, "
          f"{len(rejected)} rejected")
    for url, reason in rejected:
        print(f"    rejected ({reason}): {url}")

    # 2. Tailor one resume per recruiter (spec flow: customize per JD).
    resume_path = client["resume_candidates"][0]
    if not os.path.exists(resume_path):
        resume_path = "data/sample_resume.docx"
    pending = get_pending_recruiters(client["name"])
    resume_map = {}
    for recruiter in pending:
        tailored, method = customize_resume(resume_path, recruiter["job_description"])
        resume_map[recruiter["recruiter_email"]] = tailored
    print(f"\n[2] Resumes tailored ({method}) for {len(resume_map)} recruiter(s)")
    for email, path in resume_map.items():
        print(f"    {email}: {path}")

    # 3. Dry-run send.
    results = send_outreach(pending, client, resume_map=resume_map, dry_run=True,
                            delay_seconds=0)
    print(f"\n[3] Dry-run send: {len(results)} emails composed")
    for r in results:
        print(f"    {r['status']}: {r['email']} | {r['subject']}")

    # 4. Follow-ups due (sample history has one due row).
    _ensure_demo_history()
    followups = send_followups(client, dry_run=True)
    print(f"\n[4] Follow-ups due: {len(followups)}")
    for r in followups:
        print(f"    {r['status']}: {r['email']} | {r['subject']}")

    # 5. Reply sync (sample inbox).
    with open("data/sample_inbox.json", encoding="utf-8") as f:
        sample_inbox = json.load(f)
    matched, since = check_replies(sample_messages=sample_inbox)
    print(f"\n[5] Reply sync (sample inbox, since {since}): "
          f"{len(matched)} matched: {matched}")

    # 6. Analytics.
    stats = compute_stats()
    print_stats(stats)
    report = export_html_report(stats)
    print(f"\n[6] HTML report: {report}")

    # 7. Run log (logs/<timestamp>/run.json + recruiters.csv).
    write_run_log(run_dir, {
        "run": "demo",
        "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "posts_seen": len(posts),
        "accepted": len(accepted),
        "rejected": [{"post_url": url, "reason": reason} for url, reason in rejected],
        "resumes_tailored": len(resume_map),
        "emails_composed_dryrun": len(results),
        "followups_due": len(followups),
        "replies_matched": matched,
    })
    export_recruiters_csv(run_dir, accepted)
    print(f"\n[7] Run log: {run_dir} (run.json + recruiters.csv)")
    print("\nDemo complete. No LinkedIn, Gmail, or real credentials were used.")


def _live_send(transport="auto"):
    """Live send with an explicit approval gate."""
    client, roles = get_client(CANDIDATE_KEY)
    pending = get_pending_recruiters(client["name"], limit=DEFAULTS["daily_send_limit"])
    if not pending:
        print("No pending recruiters. Run --scrape first.")
        return
    print(f"{len(pending)} pending recruiter(s). This will SEND REAL EMAILS.")
    confirm = input('Type SEND to continue, anything else to abort: ').strip()
    if confirm != "SEND":
        print("Aborted. Nothing was sent.")
        return
    resume_path = client["resume_candidates"][0]
    resume_map = {}
    for recruiter in pending:
        tailored, method = customize_resume(resume_path, recruiter["job_description"])
        resume_map[recruiter["recruiter_email"]] = tailored
        print(f"  tailored ({method}) for {recruiter['recruiter_email']}: {tailored}")
    results = send_outreach(pending, client, resume_map=resume_map, dry_run=False,
                            transport=transport)
    for r in results:
        print(f"  {r['status']}: {r['email']}")


def _menu():
    print("""
C2C Recruitment & Outreach Automation
  1. Setup / test LinkedIn login session (opens a browser window)
  2. Scrape LinkedIn (needs session.json)
  3. Send outreach -- DRY RUN (nothing is sent)
  4. Send outreach -- LIVE (asks you to type SEND)
  5. Send due follow-ups (dry-run)
  6. Check replies (Gmail IMAP)
  7. Analytics report
  8. Full demo run (sample data, nothing real)
  0. Exit
""")
    choice = input("Choose an option: ").strip()
    client, roles = get_client(CANDIDATE_KEY)
    if choice == "1":
        from linkedin_login import login_and_save_session
        login_and_save_session()
    elif choice == "2":
        posts = scrape(SESSION_FILE, roles["search_roles"])
        accepted, rejected = process_posts(posts, roles["primary_role"])
        print(f"Accepted {len(accepted)}, rejected {len(rejected)}.")
    elif choice == "3":
        pending = get_pending_recruiters(client["name"])
        results = send_outreach(pending, client, dry_run=True, delay_seconds=0)
        for r in results:
            print(f"  {r['status']}: {r['email']}")
    elif choice == "4":
        _live_send()
    elif choice == "5":
        for r in send_followups(client, dry_run=True):
            print(f"  {r['status']}: {r['email']}")
    elif choice == "6":
        matched, since = check_replies()
        print(f"Matched {len(matched)} replies since {since}: {matched}")
    elif choice == "7":
        stats = compute_stats()
        print_stats(stats)
        print("Report:", export_html_report(stats))
    elif choice == "8":
        _demo()
    elif choice == "0":
        print("Bye.")
    else:
        print("Unknown option.")


def main(argv=None):
    load_env()
    parser = argparse.ArgumentParser(description="C2C LinkedIn + Gmail automation pipeline")
    parser.add_argument("--demo", action="store_true", help="full dry-run with sample data")
    parser.add_argument("--scrape", action="store_true", help="scrape LinkedIn (needs session.json)")
    parser.add_argument("--send", action="store_true", help="send outreach")
    parser.add_argument("--live", action="store_true", help="live send (asks for SEND confirmation)")
    parser.add_argument("--transport", choices=["auto", "oauth", "smtp"], default="auto",
                        help="Gmail transport for live sends (default: auto = OAuth when token.json exists, else SMTP)")
    parser.add_argument("--dry-run", action="store_true", help="dry-run send (default)")
    parser.add_argument("--followups", action="store_true", help="send due follow-ups")
    parser.add_argument("--replies", action="store_true", help="sync replies from Gmail IMAP")
    parser.add_argument("--report", action="store_true", help="analytics report")
    args = parser.parse_args(argv)

    if not any(vars(args).values()):
        _menu()
        return 0
    client, roles = get_client(CANDIDATE_KEY)
    if args.demo:
        _demo()
    if args.scrape:
        run_dir = new_run_dir()
        posts = scrape(SESSION_FILE, roles["search_roles"])
        accepted, rejected = process_posts(posts, roles["primary_role"])
        print(f"Scrape: {len(accepted)} accepted, {len(rejected)} rejected.")
        write_run_log(run_dir, {
            "run": "scrape",
            "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "posts_seen": len(posts),
            "accepted": len(accepted),
            "rejected": [{"post_url": url, "reason": reason} for url, reason in rejected],
        })
        export_recruiters_csv(run_dir, accepted)
        print(f"Run log: {run_dir} (run.json + recruiters.csv)")
    if args.send:
        pending = get_pending_recruiters(client["name"], limit=DEFAULTS["daily_send_limit"])
        if args.live:
            _live_send(transport=args.transport)
        else:
            results = send_outreach(pending, client, dry_run=True, delay_seconds=0)
            for r in results:
                print(f"  {r['status']}: {r['email']}")
    if args.followups:
        for r in send_followups(client, dry_run=not args.live):
            print(f"  {r['status']}: {r['email']}")
    if args.replies:
        matched, since = check_replies()
        print(f"Matched {len(matched)} replies since {since}: {matched}")
    if args.report:
        stats = compute_stats()
        print_stats(stats)
        print("Report:", export_html_report(stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
