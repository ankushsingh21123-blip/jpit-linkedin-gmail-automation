"""LinkedIn scraper (spec 5.1).

Two layers:

1. Pure functions (no browser needed, fully testable):
   - build_search_query(role)       -- "<Role> + C2C -hotlist ..."
   - extract_emails(text)           -- strict regex, mailto: links first
   - is_usa_job(text)               -- location filter
   - is_bench_post(text)            -- bench-marketer exclusion
   - has_domain_mismatch(text)      -- role/domain mismatch check
   - filter_post(post)              -- runs all filters, returns (ok, reason)
   - process_posts(posts, role)     -- filter + extract + dedupe -> records

2. Browser layer (Playwright, only runs with a real session):
   - scrape(session_path, roles, ...) -- logs in via saved session.json,
     searches LinkedIn content (last 24h, US geo), scrolls, clicks
     "See more", copies each post link via the three-dots menu, and
     returns raw post dicts. Requires Playwright + a valid session.json
     created by linkedin_login.py. NEVER run this against LinkedIn
     without accepting the risk (see README -- automating LinkedIn
     logins/scraping violates LinkedIn's terms and can get the account
     restricted).

For verification without LinkedIn, main.py --demo feeds sample posts from
data/sample_posts.json through process_posts().
"""

import json
import os
import re
import time
from datetime import datetime

from client_config import (
    BENCH_PHRASES,
    DEFAULTS,
    GEO_URN_USA,
    MISMATCHED_DOMAINS,
    NON_USA_INDICATORS,
    TARGET_ROLE_KEYWORDS,
    USA_INDICATORS,
    get_env,
)
from store import RECRUITERS_FILE, RECRUITERS_HEADERS, append_row, ensure_file, read_all

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
MAILTO_RE = re.compile(r"mailto:([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})", re.IGNORECASE)


def build_search_query(role):
    """Spec 5.1 step 1: '<Role> + C2C -hotlist -fulltime -"available consultants" -Bench'."""
    return f'{role} + C2C -hotlist -fulltime -"available consultants" -Bench'


def extract_emails(text):
    """Email extraction (spec 5.1 step 4). mailto: links first, then regex.

    Returns a de-duplicated list, in order of appearance.
    """
    found = []
    for m in MAILTO_RE.finditer(text or ""):
        if m.group(1) not in found:
            found.append(m.group(1))
    for m in EMAIL_RE.finditer(text or ""):
        if m.group(0) not in found:
            found.append(m.group(0))
    return found


def _contains_indicator(text, indicator):
    """Match an indicator in text. Short indicators (state codes, 'uk',
    'usa') must match as whole words -- otherwise 'or' matches inside
    'opportunity' and 'usa' matches inside 'usability'."""
    if len(indicator) <= 3:
        pattern = r"(?<![A-Za-z])" + re.escape(indicator) + r"(?![A-Za-z])"
        return re.search(pattern, text) is not None
    return indicator in text


def is_usa_job(text):
    """Location filter (spec 5.1 step 5). Reject on any non-USA indicator,
    accept on any USA indicator; default reject when nothing matches."""
    low = (text or "").lower()
    if any(_contains_indicator(low, ind) for ind in NON_USA_INDICATORS):
        return False
    if any(_contains_indicator(low, ind) for ind in USA_INDICATORS):
        return True
    return False


def is_bench_post(text):
    """Bench-marketer exclusion (spec 5.1 step 5)."""
    low = (text or "").lower()
    return any(phrase in low for phrase in BENCH_PHRASES)


def has_domain_mismatch(text):
    """Domain mismatch check (spec 5.1 step 5).

    Returns True when the post's job title targets a domain that does not
    align with the candidate's target roles (e.g. QA, DevOps, Salesforce
    for a Java developer) AND no target-role keyword appears.
    """
    low = (text or "").lower()
    if any(kw in low for kw in TARGET_ROLE_KEYWORDS):
        return False
    return any(domain in low for domain in MISMATCHED_DOMAINS)


def matched_keywords(text, keywords=None):
    """Distinct JD keywords found in the text, longest-first.

    A shorter keyword is dropped when a longer selected keyword already
    contains it (same rule as resume_customizer.top_jd_keywords), so
    "javascript" does not also count "java". Short keywords (<=3 chars,
    e.g. 'sql', 'aws', 'api') must match as whole words.
    """
    from client_config import JD_KEYWORDS

    low = (text or "").lower()
    kws = JD_KEYWORDS if keywords is None else keywords
    found = [kw for kw in kws if _contains_indicator(low, kw)]
    found.sort(key=lambda kw: (-len(kw), -low.count(kw)))
    selected = []
    for kw in found:
        if any(kw in longer for longer in selected):
            continue
        selected.append(kw)
    return selected


def keyword_match_score(text, keywords=None):
    """0-100 relevance score for a post: 10 points per distinct JD
    keyword found (deduped as in matched_keywords), capped at 100.
    0 = no recognised technology mentioned; 100 = 10+ distinct keywords.
    Recorded on every accepted recruiter as `match_score` so runs can be
    ranked; posts below MIN_MATCH_SCORE (default 0 = off) are rejected."""
    return min(100, len(matched_keywords(text, keywords)) * 10)


def filter_post(post):
    """Run every filter on one post dict.

    post needs: text, posted_hours_ago (float, optional).
    Returns (accepted: bool, reason: str).
    """
    text = post.get("text", "")
    hours = post.get("posted_hours_ago")
    if hours is not None and hours > 24:
        return False, "older than 24h"
    if is_bench_post(text):
        return False, "bench marketer post"
    if not is_usa_job(text):
        return False, "not a USA job"
    if has_domain_mismatch(text):
        return False, "domain mismatch"
    if not extract_emails(text):
        return False, "no email in post"
    return True, "accepted"


def process_posts(posts, role, recruiters_file=RECRUITERS_FILE):
    """Filter raw posts, extract the first email per post, and save accepted
    records to recruiters.csv (dedupe by email). Returns (accepted, rejected)
    where rejected is a list of (post_url, reason)."""
    ensure_file(recruiters_file, RECRUITERS_HEADERS)
    existing = {r["recruiter_email"].lower() for r in read_all(recruiters_file)}
    try:
        min_score = int(get_env("MIN_MATCH_SCORE", str(DEFAULTS.get("min_match_score", 0))) or 0)
    except ValueError:
        min_score = 0
    accepted, rejected = [], []
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for post in posts:
        ok, reason = filter_post(post)
        if not ok:
            rejected.append((post.get("post_url", ""), reason))
            continue
        email = extract_emails(post.get("text", ""))[0]
        if email.lower() in existing:
            rejected.append((post.get("post_url", ""), "duplicate email"))
            continue
        score = keyword_match_score(post.get("text", ""))
        if score < min_score:
            rejected.append((post.get("post_url", ""), "low keyword match score"))
            continue
        record = {
            "recruiter_name": post.get("author", "Unknown"),
            "recruiter_email": email,
            "role": role,
            "post_url": post.get("post_url", ""),
            "job_description": post.get("text", ""),
            "email_sent_status": "pending",
            "timestamp": now,
            "match_score": score,
        }
        append_row(recruiters_file, RECRUITERS_HEADERS, record)
        existing.add(email.lower())
        accepted.append(record)
    return accepted, rejected


# ---------------------------------------------------------------------------
# Browser layer -- only used for a real LinkedIn run. Kept separate so the
# rest of the pipeline works (and is testable) without Playwright installed.
# ---------------------------------------------------------------------------

def scrape(session_path, roles, max_scrolls=6, headless=True):
    """Scrape LinkedIn content search for the given roles (spec 5.1).

    session_path: Playwright storage-state file from linkedin_login.py.
    roles:       list of role strings, e.g. ["Java Developer"].
    Returns a list of raw post dicts: author, text, post_url,
    posted_hours_ago. Raises RuntimeError if Playwright is not installed
    or the session file is missing.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Run: pip install -r requirements.txt "
            "&& playwright install chromium"
        ) from exc
    if not os.path.exists(session_path):
        raise RuntimeError(
            f"Session file not found: {session_path}. Run linkedin_login.py "
            "first (it opens a headful browser for a manual login)."
        )

    posts = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(storage_state=session_path)
        page = context.new_page()
        for role in roles:
            query = build_search_query(role)
            url = (
                "https://www.linkedin.com/search/results/content/"
                f"?keywords={query}&datePosted=past-24h&sortBy=date"
                f"&geoUrn=%5B%22{GEO_URN_USA}%22%5D"
            )
            page.goto(url)
            page.wait_for_timeout(4000)
            for _ in range(max_scrolls):
                # Expand truncated posts.
                for btn in page.query_selector_all("text=See more"):
                    try:
                        btn.click(timeout=1000)
                    except Exception:
                        pass
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(2000)
            cards = page.query_selector_all("div.feed-shared-update-v2")
            for card in cards:
                text = card.inner_text() if card else ""
                author = ""
                try:
                    el = card.query_selector("span.feed-shared-actor__name")
                    author = el.inner_text().strip() if el else ""
                except Exception:
                    pass
                post_url = _copy_post_link(page, card)
                posts.append({
                    "author": author,
                    "text": text,
                    "post_url": post_url,
                    "posted_hours_ago": None,  # date filter already limits to 24h
                })
        browser.close()
    return posts


def _copy_post_link(page, card):
    """Three-dots clipboard interceptor (spec 5.1 step 3).

    Opens the post control menu, clicks "Copy link", reads the clipboard,
    strips query parameters, and returns the clean post URL.
    """
    try:
        card.scroll_into_view_if_needed()
        menu = card.query_selector("button[aria-label*='control menu for post']")
        if not menu:
            return ""
        menu.click()
        page.wait_for_timeout(800)
        page.get_by_text("Copy link", exact=False).first.click()
        page.wait_for_timeout(500)
        page.evaluate("navigator.clipboard.writeText('')")
        url = page.evaluate("navigator.clipboard.readText()")
        return (url or "").split("?")[0]
    except Exception:
        return ""


def load_sample_posts(path="data/sample_posts.json"):
    """Load the demo/sample post set used by main.py --demo."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)
