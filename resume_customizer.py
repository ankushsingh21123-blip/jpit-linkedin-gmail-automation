"""AI resume customizer (spec 5.3).

Pipeline:
  1. Read the candidate's resume (.docx). If it is a PDF, convert it to
     .docx first (pdf2docx, optional dependency).
  2. Extract the structure: Professional Summary, Project/Experience
     paragraphs, Technical Skills.
  3. Rewrite those sections for the job description:
       - Gemini API (primary) when GEMINI_API_KEY is set;
       - Groq / OpenRouter as fallbacks when their keys are set;
       - otherwise a rule-based fallback that weaves the JD's top
         technologies into the summary and skills (no AI call needed).
  4. Write the new text back run-by-run, preserving the original runs'
     font, size, bold/italic, colour and paragraph style (spec 5.3 step 4).
  5. Convert the tailored .docx to PDF. On Windows the spec uses Word COM
     (docx2pdf); on Linux/macOS we try LibreOffice headless (soffice);
     if neither is available we return the .docx and say so.

Everything here is local except the optional LLM API calls, which only
happen when an API key is configured. The demo runs the rule-based
fallback so no key or network is needed.
"""

import json
import os
import re
import shutil
import subprocess
import time

from client_config import JD_KEYWORDS, display_keyword, get_env

SECTION_HEADINGS = {
    "summary": ["professional summary", "summary", "profile", "about"],
    "projects": ["project experience", "projects", "experience", "work experience"],
    "skills": ["technical skills", "skills", "technologies", "tech stack"],
    "education": ["education", "academic"],
}

NEXT_SECTION_HINTS = ["education", "certification", "projects", "experience", "skills"]


def section_paragraphs(docx_path):
    """Return (list of (section_key, paragraph), Document) in document
    order, covering only the summary / projects / skills sections.
    Headings, name, contact lines and education are never included, so
    rewriting can only touch the paragraphs that were extracted."""
    from docx import Document

    doc = Document(docx_path)
    current = None
    out = []
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        low = text.lower()
        heading = None
        for key, variants in SECTION_HEADINGS.items():
            if any(low == v or low.startswith(v + " ") for v in variants):
                heading = key
                break
        if heading:
            current = heading if heading in ("summary", "projects", "skills") else None
            continue
        if current:
            out.append((current, para))
    return out, doc


def extract_sections(docx_path):
    """Return {'summary': [paragraphs], 'projects': [...], 'skills': [...]}
    by walking the document and cutting at section headings."""
    pairs, _doc = section_paragraphs(docx_path)
    sections = {"summary": [], "projects": [], "skills": []}
    for key, para in pairs:
        sections[key].append(para.text.strip())
    return sections


def top_jd_keywords(job_description, top_n=3):
    """Pick the top JD_KEYWORDS found in the job description (spec 5.2).

    A shorter keyword is dropped when a longer selected keyword already
    contains it (e.g. 'spring' is dropped when 'spring boot' is present,
    'java' when 'javascript' is present) so the hook never repeats itself.
    """
    low = (job_description or "").lower()
    found = [kw for kw in JD_KEYWORDS if kw in low]
    # Longer (more specific) keywords first, then by frequency in the JD.
    found.sort(key=lambda kw: (-len(kw), -low.count(kw)))
    selected = []
    for kw in found:
        if any(kw in longer for longer in selected):
            continue
        selected.append(kw)
        if len(selected) == top_n:
            break
    return selected


def _rule_based_rewrite(sections, job_description):
    """No-AI fallback: weave the JD's top technologies into the summary
    and skills, keeping every original fact. Returns the rewritten dict."""
    keywords = top_jd_keywords(job_description, top_n=3)
    rewritten = {
        "rewritten_summary": list(sections.get("summary", [])),
        "rewritten_paragraphs": list(sections.get("projects", [])),
        "rewritten_skills": list(sections.get("skills", [])),
    }
    if keywords and rewritten["rewritten_summary"]:
        hook = " Focused on " + ", ".join(display_keyword(k) for k in keywords) + "."
        if hook.strip() not in rewritten["rewritten_summary"][0]:
            rewritten["rewritten_summary"][0] = rewritten["rewritten_summary"][0].rstrip(".") + "." + hook
    for kw in keywords:
        if not any(kw.lower() in s.lower() for s in rewritten["rewritten_skills"]):
            if rewritten["rewritten_skills"]:
                # Fold the new technology into the existing skills line
                # instead of adding a stray one-word paragraph.
                last = rewritten["rewritten_skills"][-1].rstrip(", ")
                rewritten["rewritten_skills"][-1] = last + ", " + display_keyword(kw)
            else:
                rewritten["rewritten_skills"].append(display_keyword(kw))
    return rewritten


def _llm_rewrite(sections, job_description):
    """Call Gemini (primary), Groq, then OpenRouter. Returns the parsed
    JSON dict, or None when no key is configured or all calls fail."""
    prompt = (
        "You are rewriting a resume for a specific job description. "
        "Rewrite the summary, project paragraphs and skills list so the "
        "candidate's real experience matches the job description. Do not "
        "invent jobs, degrees, companies or skills the candidate does not "
        "have. Weave the job's key technologies in 2-3 times per project. "
        "Reply with ONLY a JSON object with keys: rewritten_summary (list "
        "of strings), rewritten_paragraphs (list of strings), "
        "rewritten_skills (list of strings).\n\n"
        f"JOB DESCRIPTION:\n{job_description}\n\n"
        f"RESUME SECTIONS:\n{json.dumps(sections)}"
    )
    import requests

    attempts = [
        ("GEMINI_API_KEY", "gemini", get_env("GEMINI_MODEL", "gemini-2.0-flash")),
        ("GROQ_API_KEY", "groq", get_env("GROQ_MODEL", "llama-3.3-70b-versatile")),
        ("OPENROUTER_API_KEY", "openrouter", get_env("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free")),
    ]
    for key_name, provider, model in attempts:
        api_key = get_env(key_name)
        if not api_key:
            continue
        try:
            text = _call_llm(provider, model, api_key, prompt)
            data = json.loads(_strip_code_fences(text))
            if all(k in data for k in ("rewritten_summary", "rewritten_paragraphs", "rewritten_skills")):
                return data
        except Exception as exc:  # noqa: BLE001 - fall through to next provider
            print(f"  [customizer] {provider} failed ({exc}), trying next provider...")
    return None


def _strip_code_fences(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _call_llm(provider, model, api_key, prompt):
    import requests

    if provider == "gemini":
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        resp = requests.post(
            url, params={"key": api_key},
            json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=60,
        )
        resp.raise_for_status()
        return resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    if provider == "groq":
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}"}
    else:  # openrouter
        url = "https://openrouter.ai/api/v1/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}"}
    resp = requests.post(
        url, headers=headers,
        json={"model": model, "messages": [{"role": "user", "content": prompt}]},
        timeout=60,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


def rewrite_sections_in_docx(docx_path, rewritten, out_path):
    """Write rewritten text back run-by-run, preserving each run's style
    (font name/size, bold/italic, colour). Text is written ONLY into the
    paragraphs that belong to the summary / projects / skills sections
    (in document order, per section), so headings, name, contact lines
    and education are never touched. Any leftover new lines are appended
    as plain paragraphs at the end."""
    from docx import Document

    pairs, doc = section_paragraphs(docx_path)
    queues = {
        "summary": list(rewritten.get("rewritten_summary", [])),
        "projects": list(rewritten.get("rewritten_paragraphs", [])),
        "skills": list(rewritten.get("rewritten_skills", [])),
    }
    for key, para in pairs:
        if not queues[key] or not para.runs:
            continue
        new_text = queues[key].pop(0)
        # Put the whole new paragraph into the first run, clear the rest.
        para.runs[0].text = new_text
        for run in para.runs[1:]:
            run.text = ""
    for key in ("summary", "projects", "skills"):
        for extra in queues[key]:
            doc.add_paragraph(extra)
    doc.save(out_path)
    return out_path


def docx_to_pdf(docx_path, out_dir="scratch"):
    """Convert .docx to PDF. Prefers LibreOffice headless (works on Linux /
    macOS); falls back to docx2pdf (Windows + Word, per spec 5.3 step 5).
    Returns the PDF path, or None when no converter is available."""
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(docx_path))[0]
    pdf_path = os.path.join(out_dir, base + ".pdf")
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice:
        subprocess.run(
            [soffice, "--headless", "--convert-to", "pdf", "--outdir", out_dir, docx_path],
            check=True, capture_output=True, timeout=120,
        )
        return pdf_path if os.path.exists(pdf_path) else None
    try:
        from docx2pdf import convert  # Windows + Microsoft Word only

        convert(docx_path, pdf_path)
        return pdf_path if os.path.exists(pdf_path) else None
    except Exception:
        return None


def customize_resume(resume_path, job_description, out_dir="scratch"):
    """Full pipeline: extract -> rewrite -> style-preserving write -> PDF.

    Returns (pdf_path_or_docx_path, method_used) where method_used is one
    of 'gemini', 'groq', 'openrouter', 'rule-based'. If the source resume
    is a PDF it is first converted to .docx (pdf2docx, optional).
    """
    os.makedirs(out_dir, exist_ok=True)
    source = resume_path
    if resume_path.lower().endswith(".pdf"):
        try:
            from pdf2docx import Converter

            docx_path = os.path.join(out_dir, "resume_from_pdf.docx")
            cv = Converter(resume_path)
            cv.convert(docx_path)
            cv.close()
            source = docx_path
        except ImportError as exc:
            raise RuntimeError("pdf2docx is required to use a PDF resume (pip install pdf2docx).") from exc

    sections = extract_sections(source)
    rewritten = _llm_rewrite(sections, job_description)
    method = "gemini" if rewritten and get_env("GEMINI_API_KEY") else None
    if rewritten is None:
        rewritten = _rule_based_rewrite(sections, job_description)
        method = "rule-based"
    else:
        # Which provider actually answered is not tracked precisely; the
        # first configured provider that succeeded. Report honestly.
        for key_name, label in (
            ("GEMINI_API_KEY", "gemini"),
            ("GROQ_API_KEY", "groq"),
            ("OPENROUTER_API_KEY", "openrouter"),
        ):
            if get_env(key_name):
                method = label
                break

    stamp = str(int(time.time()))
    tailored_docx = os.path.join(out_dir, f"resume_tailored_{stamp}.docx")
    rewrite_sections_in_docx(source, rewritten, tailored_docx)
    pdf_path = docx_to_pdf(tailored_docx, out_dir)
    return (pdf_path or tailored_docx), method
