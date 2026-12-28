"""Candidate profiles, search roles, exclusion lists and JD keywords.

This is the configuration file for the C2C pipeline (see spec section 8.1).
Add a new candidate by adding one entry under CLIENTS and one under
CANDIDATE_ROLES. No secrets live here -- credentials come from a .env
file (see .env.example) and are never committed.
"""

import os

# ---------------------------------------------------------------------------
# Candidates
# ---------------------------------------------------------------------------
# This sample runs the pipeline for one fictional candidate. Work-authorisation
# fields that only make sense for US-based C2C consultants are marked N/A.
CLIENTS = {
    "jordan": {
        "name": "Jordan Avery",
        "email": "jordan.avery@example.com",
        "phone": "+1 555 0100",
        "linkedin": "https://www.linkedin.com/in/example-candidate",
        "location": "Bengaluru, India",
        "relocation": "No",
        "work_auth": "N/A - applying as candidate from India (remote)",
        "availability": "Immediate",
        "experience": "2nd-year B.Tech Computer Science, Scaler School of Technology",
        # Path to the candidate's resume, relative to the project root.
        # Drop the real file here; the demo ships a small sample instead.
        "resume_candidates": ["clients/ankush_resume.docx"],
    },
}

CANDIDATE_ROLES = {
    "jordan": {
        "primary_role": "Java Developer",
        "search_roles": ["Java Developer", "Full Stack Developer"],
        # Posts containing any of these phrases are excluded (spec 5.1).
        "exclusion_keywords": [
            "hotlist",
            "fulltime",
            "full-time",
            "available consultants",
            "bench",
            "on my bench",
            "candidate available",
            "marketing my consultant",
        ],
    },
}

# ---------------------------------------------------------------------------
# Search / filter constants (spec 5.1)
# ---------------------------------------------------------------------------
# LinkedIn geo URN for the United States (spec 5.1, step 2).
GEO_URN_USA = "103644278"

# Words that mark a post as non-USA. Any match rejects the post.
NON_USA_INDICATORS = [
    "pune", "noida", "india", "canada", "toronto", "vancouver",
    "london", "uk", "pakistan", "bangladesh", "nepal", "sri lanka",
    "australia", "singapore", "dubai", "uae", "germany", "france",
    "hyderabad", "bengaluru", "bangalore", "mumbai", "delhi", "chennai",
    "kolkata", "ahmedabad", "gurgaon", "gurugram",
]

# Major US cities / state abbreviations that count as USA evidence.
USA_INDICATORS = [
    "dallas", "austin", "houston", "san antonio", "plano", "irving",
    "new york", "nyc", "san francisco", "san jose", "los angeles",
    "seattle", "chicago", "atlanta", "boston", "denver", "phoenix",
    "jersey city", "tampa", "charlotte", "columbus", "detroit",
    "tx", "ca", "ny", "nj", "wa", "il", "ga", "ma", "co", "az",
    "fl", "nc", "oh", "mi", "pa", "va", "md", "tn", "mn", "or",
    "usa", "united states", "u.s.", "us based", "us-based",
]

# Job domains that do NOT match a Java / Full Stack developer profile.
# A post whose title is in one of these domains is rejected (spec 5.1).
MISMATCHED_DOMAINS = [
    "devops", "qa", "quality assurance", "salesforce", "data analyst",
    "data scientist", "data science", "network engineer", "support engineer",
    "manual tester", "automation tester", "business analyst",
]

# Roles the candidate actually targets (used by the domain check).
TARGET_ROLE_KEYWORDS = ["java", "full stack", "fullstack", "backend", "software developer", "software engineer"]

# Bench-marketer phrases (spec 5.1, step 5).
BENCH_PHRASES = [
    "on my bench",
    "candidate available",
    "marketing my consultant",
    "my consultant is available",
    "bench sales",
]

# ---------------------------------------------------------------------------
# JD keywords for the email hook (spec 5.2) -- 60+ technologies.
# The sender scans the job description, picks the top 3 matches, and builds
# the hook sentence from them.
# ---------------------------------------------------------------------------
JD_KEYWORDS = [
    "java", "spring boot", "spring", "hibernate", "microservices",
    "rest api", "restful", "kafka", "rabbitmq", "aws", "azure", "gcp",
    "docker", "kubernetes", "jenkins", "ci/cd", "git", "maven", "gradle",
    "postgresql", "postgres", "mysql", "mongodb", "oracle", "sql",
    "react", "angular", "vue", "javascript", "typescript", "node.js",
    "nodejs", "python", "fastapi", "django", "flask", "next.js",
    "html", "css", "tailwind", "graphql", "redis", "elasticsearch",
    "terraform", "ansible", "linux", "unix", "agile", "scrum", "jira",
    "oauth", "jwt", "oauth2", "saml", "sso", "api", "soap", "json",
    "xml", "junit", "mockito", "selenium", "cucumber", "testng",
    "azure devops", "bitbucket", "gitlab", "github", "devops",
    "machine learning", "ai", "llm", "rag", "langchain",
]

# How to display a keyword in an email or resume (acronyms stay
# uppercase, everything else is title-cased: "spring boot" -> "Spring Boot").
_DISPLAY_KEYWORDS = {
    "aws": "AWS", "gcp": "GCP", "api": "API", "rest api": "REST API",
    "restful": "REST", "sql": "SQL", "ci/cd": "CI/CD", "jwt": "JWT",
    "oauth": "OAuth", "oauth2": "OAuth2", "saml": "SAML", "sso": "SSO",
    "soap": "SOAP", "json": "JSON", "xml": "XML", "llm": "LLM",
    "rag": "RAG", "ai": "AI", "html": "HTML", "css": "CSS",
}


def display_keyword(keyword):
    """'spring boot' -> 'Spring Boot', 'aws' -> 'AWS'."""
    return _DISPLAY_KEYWORDS.get(keyword, keyword.title())


# ---------------------------------------------------------------------------
# Pipeline defaults
# ---------------------------------------------------------------------------
DEFAULTS = {
    "search_hours": 24,          # only posts from the last 24 hours
    "scroll_times": 6,           # LinkedIn scroll passes (spec 5.1)
    "send_delay_seconds": 3,     # pause between emails (spec 5.2)
    "followup_after_days": 7,    # follow up X days after a sent email
    "imap_since_days": 30,       # default IMAP window if no pending mail
    "daily_send_limit": 50,      # safety cap per run
    "min_match_score": 0,        # reject posts scoring below this (0 = off)
    "sender_name": "Ankush Singh",
}


def load_env(env_path=".env"):
    """Load KEY=VALUE pairs from a .env file into os.environ (no overwrite).

    A tiny loader so the project works without python-dotenv installed.
    If python-dotenv IS installed it is used instead.
    """
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(env_path)
        return
    except ImportError:
        pass
    if not os.path.exists(env_path):
        return
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)


def get_env(key, default=""):
    return os.environ.get(key, default)


def get_client(candidate_key):
    """Return (client_dict, roles_dict) for a candidate key."""
    if candidate_key not in CLIENTS:
        raise KeyError(f"Unknown candidate '{candidate_key}'. Known: {list(CLIENTS)}")
    return CLIENTS[candidate_key], CANDIDATE_ROLES.get(candidate_key, {})
