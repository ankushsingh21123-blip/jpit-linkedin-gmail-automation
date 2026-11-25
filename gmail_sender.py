"""Gmail outreach sender (spec 5.2).

- Builds a personalised email per recruiter: subject + a hook sentence
  built from the top 3 JD keywords found in the job description.
- Sends via Gmail SMTP: smtp.gmail.com:587 STARTTLS, falling back to
  smtp.gmail.com:465 SSL. Authenticates with a Gmail App Password
  (GMAIL_APP_PASSWORD from .env -- never the normal account password).
- De-duplicates against email_sent_history.csv before sending.
- 3-second pause between emails (anti-throttling, spec 5.2).
- Attaches the tailored resume PDF with a randomised timestamped
  filename (CandidateName_Resume_<epoch>.pdf) and sanitises non-ASCII
  characters so Gmail does not show a "noname" attachment.
- CCs the candidate, BCCs the admin (optional, from .env).

DRY-RUN MODE (default for --demo and --dry-run): no SMTP connection is
opened. The composed email (headers + body + attachment name) is saved
under scratch/dryrun/ and the send is logged as status "dryrun" in a
separate file -- nothing is written to email_sent_history.csv as "sent".
Live sending requires --live AND typing SEND at the approval prompt.
"""

import os
import re
import smtplib
import time
from datetime import datetime
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate, make_msgid

from client_config import DEFAULTS, display_keyword, get_env
from resume_customizer import top_jd_keywords
from store import (
    HISTORY_FILE,
    HISTORY_HEADERS,
    append_row,
    ensure_file,
    find_row,
    read_all,
)

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT_TLS = 587
SMTP_PORT_SSL = 465

EMAIL_TEMPLATE = """Hi {recruiter_name},

I came across your post for a {role} position and wanted to reach out directly.

{hook}

A little about me: {candidate_summary} I am available {availability} and happy to share more details, code samples, or references on request.

My tailored resume is attached. I would love a short call to discuss how I can help your team.

Thank you for your time,
{candidate_name}
{candidate_email} | {candidate_phone}
{candidate_linkedin}
"""

FOLLOWUP_TEMPLATE = """Hi {recruiter_name},

I wanted to follow up on my email below about the {role} position.

{value_prop}

If the role is still open I would appreciate a brief call at your convenience. My resume is attached again for reference.

Thank you,
{candidate_name}
{candidate_email} | {candidate_phone}
"""

# ---------------------------------------------------------------------------
# Editable templates
# ---------------------------------------------------------------------------
# The wording of both emails lives in templates/*.txt so it can be edited
# without touching code. load_template() reads the file on every call and
# falls back to the built-in text above when the file is missing, so the
# pipeline still works on a bare checkout. Placeholders use {name} style
# and must match the .format() keys used in compose_email / followups.
TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
_BUILTIN_TEMPLATES = {"outreach": EMAIL_TEMPLATE, "followup": FOLLOWUP_TEMPLATE}


def load_template(name):
    """Load templates/<name>.txt, or the built-in text when it is missing."""
    path = os.path.join(TEMPLATES_DIR, f"{name}.txt")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read().strip("\n")
        if text:
            return text
    except OSError:
        pass
    return _BUILTIN_TEMPLATES[name]


def build_hook(job_description, candidate_name):
    """Hook sentence from the top 3 JD keywords (spec 5.2)."""
    keywords = top_jd_keywords(job_description, top_n=3)
    if not keywords:
        return (f"My background as a software developer maps directly to "
                f"what you are looking for.")
    joined = ", ".join(display_keyword(kw) for kw in keywords)
    return (f"My hands-on experience with {joined} maps directly to what "
            f"you are looking for, and I have shipped real projects using them.")


def build_subject(role, recruiter_name):
    return f"Java Developer (C2C) - {role} | Available Immediately"


def sanitize_ascii(text):
    """Strip non-ASCII characters so Gmail attachments never show 'noname'."""
    return re.sub(r"[^\x00-\x7F]+", "", text or "")


def compose_email(recruiter, candidate, job_description, resume_path=None):
    """Build the MIME message. Returns (message, subject, body)."""
    hook = build_hook(job_description, candidate["name"])
    body = load_template("outreach").format(
        recruiter_name=recruiter["recruiter_name"],
        role=recruiter["role"],
        hook=hook,
        candidate_summary=(
            f"{candidate['experience']} with hands-on projects in "
            f"React, Next.js, FastAPI and PostgreSQL."
        ),
        availability=candidate["availability"].lower(),
        candidate_name=candidate["name"],
        candidate_email=candidate["email"],
        candidate_phone=candidate["phone"],
        candidate_linkedin=candidate["linkedin"],
    )
    subject = build_subject(recruiter["role"], recruiter["recruiter_name"])
    msg = MIMEMultipart()
    msg["From"] = get_env("GMAIL_EMAIL", candidate["email"])
    msg["To"] = recruiter["recruiter_email"]
    if get_env("CC_EMAIL"):
        msg["Cc"] = get_env("CC_EMAIL")
    if get_env("BCC_EMAIL"):
        msg["Bcc"] = get_env("BCC_EMAIL")
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="gmail.com")
    msg.attach(MIMEText(sanitize_ascii(body), "plain"))

    if resume_path and os.path.exists(resume_path):
        stamp = str(int(time.time()))
        filename = f"{candidate['name'].replace(' ', '')}_Resume_{stamp}.pdf"
        filename = sanitize_ascii(filename)
        with open(resume_path, "rb") as f:
            part = MIMEBase("application", "octet-stream")
            part.set_payload(f.read())
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", f'attachment; filename="{filename}"')
        msg.attach(part)
    return msg, subject, body


def _connect_smtp():
    """STARTTLS on 587, fall back to SSL on 465 (spec 5.2)."""
    gmail = get_env("GMAIL_EMAIL")
    app_pw = get_env("GMAIL_APP_PASSWORD")
    if not gmail or not app_pw:
        raise RuntimeError(
            "GMAIL_EMAIL and GMAIL_APP_PASSWORD must be set in .env. "
            "Use a Gmail App Password (Google Account > Security > "
            "2-Step Verification > App passwords), never your normal password."
        )
    try:
        server = smtplib.SMTP(SMTP_HOST, SMTP_PORT_TLS, timeout=30)
        server.starttls()
    except Exception:
        server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT_SSL, timeout=30)
    server.login(gmail, app_pw)
    return server


def already_sent(recruiter_email, candidate_name):
    """De-duplication check against email_sent_history.csv (spec 5.2)."""
    ensure_file(HISTORY_FILE, HISTORY_HEADERS)
    for row in read_all(HISTORY_FILE):
        if (row.get("recruiter_email", "").lower() == recruiter_email.lower()
                and row.get("candidate", "") == candidate_name
                and row.get("email_sent_status") == "sent"):
            return True
    return False


def _resolve_transport(transport):
    """Pick 'oauth' or 'smtp' for a live send.

    auto:  Gmail API OAuth when a saved token.json exists, else SMTP.
    oauth: require token.json -- clear error when it is missing.
    smtp:  always SMTP (App Password).
    """
    if transport == "smtp":
        return "smtp"
    from gmail_oauth import TOKEN_FILE

    if os.path.exists(TOKEN_FILE):
        return "oauth"
    if transport == "oauth":
        raise RuntimeError(
            "Gmail OAuth token not found (token.json). Run: "
            "python gmail_oauth.py --auth"
        )
    return "smtp"


def send_outreach(recruiters, candidate, resume_map=None, dry_run=True,
                  delay_seconds=None, history_file=None,
                  transport="auto"):
    """Send (or dry-run) outreach to a list of recruiter records.

    resume_map: {recruiter_email: tailored_resume_path} (may be empty).
    history_file: history CSV path (resolved at call time from HISTORY_FILE
                  when None, so tests can point the module global elsewhere).
    transport: 'auto' (OAuth when token.json exists, else SMTP),
               'oauth' (Gmail API, requires token.json) or 'smtp'.
    Returns a list of result dicts: {email, status, subject, message_id,
    gmail_id}. In dry-run mode the composed emails are saved under
    scratch/dryrun/ and nothing is sent or logged as 'sent'.
    """
    history_file = history_file or HISTORY_FILE
    delay = DEFAULTS["send_delay_seconds"] if delay_seconds is None else delay_seconds
    ensure_file(history_file, HISTORY_HEADERS)
    results = []
    server = None
    access_token = None
    use_oauth = False
    if not dry_run:
        if _resolve_transport(transport) == "oauth":
            from gmail_oauth import get_access_token, load_token

            access_token = get_access_token(load_token())
            use_oauth = True
        else:
            server = _connect_smtp()
    try:
        for recruiter in recruiters:
            email = recruiter["recruiter_email"]
            if already_sent(email, candidate["name"]):
                results.append({"email": email, "status": "skipped-duplicate",
                                "subject": "", "message_id": "", "gmail_id": ""})
                continue
            resume_path = (resume_map or {}).get(email)
            msg, subject, _body = compose_email(
                recruiter, candidate, recruiter.get("job_description", ""), resume_path)
            message_id = msg["Message-ID"]
            if dry_run:
                out_dir = os.path.join("scratch", "dryrun")
                os.makedirs(out_dir, exist_ok=True)
                safe = re.sub(r"[^A-Za-z0-9_.-]", "_", email)
                with open(os.path.join(out_dir, f"{safe}.eml"), "w", encoding="utf-8") as f:
                    f.write(msg.as_string())
                results.append({"email": email, "status": "dryrun",
                                "subject": subject, "message_id": message_id,
                                "gmail_id": ""})
                continue
            # --- live send ---
            gmail_id = ""
            if use_oauth:
                from gmail_oauth import build_raw_message, send_raw

                gmail_id = send_raw(access_token, build_raw_message(msg))
            else:
                recipients = [email]
                if get_env("CC_EMAIL"):
                    recipients.append(get_env("CC_EMAIL"))
                if get_env("BCC_EMAIL"):
                    recipients.append(get_env("BCC_EMAIL"))
                server.sendmail(get_env("GMAIL_EMAIL"), recipients, msg.as_string())
            append_row(history_file, HISTORY_HEADERS, {
                "recruiter_name": recruiter["recruiter_name"],
                "recruiter_email": email,
                "role": recruiter["role"],
                "post_url": recruiter.get("post_url", ""),
                "candidate": candidate["name"],
                "email_sent_status": "sent",
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "subject": subject,
                "message_id": message_id,
                "followup_count": 0,
                "last_followup_at": "",
                "replied": 0,
            })
            results.append({"email": email, "status": "sent",
                            "subject": subject, "message_id": message_id,
                            "gmail_id": gmail_id})
            time.sleep(delay)
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                pass
    return results


def get_pending_recruiters(candidate_name, limit=None):
    """Pending recruiters for a candidate: status pending, not yet emailed."""
    from store import RECRUITERS_FILE, RECRUITERS_HEADERS

    ensure_file(RECRUITERS_FILE, RECRUITERS_HEADERS)
    sent = {r["recruiter_email"].lower() for r in read_all(HISTORY_FILE)
            if r.get("candidate") == candidate_name and r.get("email_sent_status") == "sent"}
    pending = [r for r in read_all(RECRUITERS_FILE)
               if r.get("email_sent_status") == "pending"
               and r.get("recruiter_email", "").lower() not in sent]
    return pending[:limit] if limit else pending
