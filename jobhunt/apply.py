"""Local, human-supervised application assistant.

Opens a tracked job in a visible browser, fills only unambiguous profile fields,
optionally uploads the user's resume, and NEVER clicks Submit.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


FIELD_PATTERNS = {
    "name": re.compile(r"\b(full\s*name|your\s*name|first\s*and\s*last\s*name)\b", re.I),
    "email": re.compile(r"\b(email|e-mail)\b", re.I),
    "phone": re.compile(r"\b(phone|mobile|telephone)\b", re.I),
    "linkedin": re.compile(r"\blinkedin\b", re.I),
    "github": re.compile(r"\bgithub\b", re.I),
    "website": re.compile(r"\b(portfolio|website|personal\s*site)\b", re.I),
    "location": re.compile(r"\b(current\s*location|city|location)\b", re.I),
}

PROFILE_KEYS = {
    "name": ("name", "full_name"),
    "email": ("email", "email_address"),
    "phone": ("phone", "mobile", "phone_number"),
    "linkedin": ("linkedin", "linkedin_url"),
    "github": ("github", "github_url"),
    "website": ("website", "portfolio", "portfolio_url"),
    "location": ("location", "city", "current_location"),
}


def profile_values(profile: dict[str, Any]) -> dict[str, str]:
    """Return only explicit, non-empty contact values from the profile."""
    values: dict[str, str] = {}
    for field, keys in PROFILE_KEYS.items():
        for key in keys:
            value = profile.get(key)
            if isinstance(value, str) and value.strip():
                values[field] = value.strip()
                break
    return values


def validate_job_url(url: str) -> str:
    parsed = urlparse(url or "")
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("The tracked job has no valid http(s) application URL.")
    return url


def run_assisted_application(job: dict, profile: dict, resume: str | None = None) -> None:
    """Open a job and fill known fields. The user reviews and submits manually."""
    url = validate_job_url(str(job.get("url") or ""))
    resume_path = Path(resume).expanduser().resolve() if resume else None
    if resume_path and not resume_path.is_file():
        raise FileNotFoundError(f"Resume not found: {resume_path}")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Browser support is optional. Install it with: "
            "pip install -r requirements-apply.txt && python -m playwright install chromium"
        ) from exc

    values = profile_values(profile)
    print("Opening official job page. Review every field before submitting.")
    print("This assistant will NOT click Submit, agree to declarations, or bypass CAPTCHA.")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        page = browser.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1500)

        filled = []
        for field, pattern in FIELD_PATTERNS.items():
            value = values.get(field)
            if not value:
                continue
            try:
                locator = page.get_by_label(pattern).first
                if locator.count() and locator.is_visible() and not locator.get_attribute("value"):
                    locator.fill(value)
                    filled.append(field)
                    continue
            except Exception:
                pass
            # Placeholder fallback only; avoid guessing based on positional selectors.
            try:
                locator = page.get_by_placeholder(pattern).first
                if locator.count() and locator.is_visible() and not locator.get_attribute("value"):
                    locator.fill(value)
                    filled.append(field)
            except Exception:
                pass

        uploaded = False
        if resume_path:
            try:
                file_input = page.locator('input[type="file"]').first
                if file_input.count():
                    file_input.set_input_files(str(resume_path))
                    uploaded = True
            except Exception as exc:
                print(f"Resume upload needs manual attention: {type(exc).__name__}")

        print(f"Profile fields filled: {', '.join(filled) if filled else 'none (complete manually)'}")
        print(f"Resume upload: {'attached' if uploaded else 'not attached'}")
        print("Review the page, complete any missing fields and declarations yourself.")
        print("The Submit button is intentionally untouched. Close the browser when finished.")
        try:
            input("Press Enter here after you have reviewed the application to close the browser...")
        except EOFError:
            pass
        browser.close()
