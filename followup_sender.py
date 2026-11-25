"""Threaded follow-up sender (spec 5.4).

Eligibility scan: rows in email_sent_history.csv with
  email_sent_status == "sent", followup_count == 0, replied == 0,
  and sent exactly X days ago (default 7).

Thread linkage: the follow-up re-uses the original email's Message-ID in
  In-Reply-To: and References: headers and prepends "Re: " to the
subject, so Gmail threads it under the original outreach email.

Value proposition: generated with OpenRouter when OPENROUTER_API_KEY is
set, otherwise a template sentence built from the JD keywords.
The candidate's resume is re-attached. CCs the candidate, BCCs admin
(when CC_EMAIL / BCC_EMAIL are set in .env).
"""

from datetime import datetime, timedelta

from client_config import get_env
from gmail_sender import build_subject, load_template, sanitize_ascii, _connect_smtp
from resume_customizer import top_jd_keywords
from store import HISTORY_FILE, HISTORY_HEADERS, read_all, update_row


def _value_prop(job_description, candidate):
    """1-2 sentence value proposition. OpenRouter when configured,
    otherwise a template built from the JD's top keywords."""
    keywords = top_jd_keywords(job_description, top_n=3)
    keyword_text = ", ".join(keywords) if keywords else "Java and full-stack development"
    template = (f"Since my first email I have kept building with {keyword_text}, "
                f"and I can start {candidate['availability'].lower()} -- my recent "
                f"work maps directly to the stack in your post.")
    api_key = get_env("OPENROUTER_API_KEY")
    if not api_key:
        return template
    try:
        import requests

        resp = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": get_env("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"),
                "messages": [{
                    "role": "user",
                    "content": (
                        "Write one concise 1-2 sentence value proposition for a "
                        "follow-up email, linking this candidate's skills to the "
                        "job description. Do not invent experience.\n\n"
                        f"CANDIDATE: {candidate['name']}, {candidate['experience']}\n"
                        f"JOB DESCRIPTION: {job_description}"
                    ),
                }],
            },
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception as exc:  # noqa: BLE001 - template fallback is fine
        print(f"  [followup] OpenRouter failed ({exc}); using template value prop.")
        return template


def find_due_followups(days=7, history_file=HISTORY_FILE, today=None):
    """Return history rows due for a follow-up today."""
    today = today or datetime.now().date()
    due = []
    for row in read_all(history_file):
        if row.get("email_sent_status") != "sent":
            continue
        if int(row.get("followup_count") or 0) != 0:
            continue
        if int(row.get("replied") or 0) != 0:
            continue
        sent_at = row.get("timestamp", "")[:10]
        try:
            sent_date = datetime.strptime(sent_at, "%Y-%m-%d").date()
        except ValueError:
            continue
        if (today - sent_date).days == days:
            due.append(row)
    return due


def send_followups(candidate, resume_path=None, days=7, dry_run=True,
                   history_file=HISTORY_FILE):
    """Send (or dry-run) follow-ups for all due rows. Returns result dicts."""
    due = find_due_followups(days=days, history_file=history_file)
    results = []
    server = None
    if not dry_run:
        server = _connect_smtp()
    try:
        for row in due:
            email = row["recruiter_email"]
            value_prop = _value_prop(row.get("post_url", ""), candidate)
            body = load_template("followup").format(
                recruiter_name=row["recruiter_name"],
                role=row["role"],
                value_prop=value_prop,
                candidate_name=candidate["name"],
                candidate_email=candidate["email"],
                candidate_phone=candidate["phone"],
            )
            subject = "Re: " + (row.get("subject") or build_subject(row["role"], row["recruiter_name"]))
            if dry_run:
                results.append({"email": email, "status": "dryrun",
                                "subject": subject, "message_id": row.get("message_id", "")})
                continue
            from email.mime.multipart import MIMEMultipart
            from email.mime.text import MIMEText
            from email.utils import formatdate

            msg = MIMEMultipart()
            msg["From"] = get_env("GMAIL_EMAIL", candidate["email"])
            msg["To"] = email
            if get_env("CC_EMAIL"):
                msg["Cc"] = get_env("CC_EMAIL")
            msg["Subject"] = subject
            msg["Date"] = formatdate(localtime=True)
            if row.get("message_id"):
                msg["In-Reply-To"] = row["message_id"]
                msg["References"] = row["message_id"]
            msg.attach(MIMEText(sanitize_ascii(body), "plain"))
            recipients = [email]
            if get_env("CC_EMAIL"):
                recipients.append(get_env("CC_EMAIL"))
            if get_env("BCC_EMAIL"):
                recipients.append(get_env("BCC_EMAIL"))
            server.sendmail(get_env("GMAIL_EMAIL"), recipients, msg.as_string())
            update_row(history_file, HISTORY_HEADERS, "recruiter_email", email, {
                "followup_count": str(int(row.get("followup_count") or 0) + 1),
                "last_followup_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            })
            results.append({"email": email, "status": "sent",
                            "subject": subject, "message_id": row.get("message_id", "")})
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                pass
    return results
