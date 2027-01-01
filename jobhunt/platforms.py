"""India-wide job-platform integrations using their documented public APIs.

Adzuna permits personal job search through its API. Jooble's India REST API
requires a country-specific key and is opt-in; users must obtain access under
Jooble's API terms before enabling it.
"""
from __future__ import annotations

import os
from itertools import product
from typing import Any

import requests

from .fetch import HEALTH, Job, UA, record_health, record_response

ADZUNA_ENDPOINT = "https://api.adzuna.com/v1/api/jobs/in/search/1"
JOOBLE_ENDPOINT = "https://in.jooble.org/api/{key}"


def _salary(minimum: Any, maximum: Any, currency: str = "INR") -> str | None:
    if minimum is None and maximum is None:
        return None
    if minimum is None:
        return f"{maximum} {currency}"
    if maximum is None:
        return f"{minimum} {currency}"
    return f"{minimum:g}-{maximum:g} {currency}" if isinstance(minimum, (int, float)) and isinstance(maximum, (int, float)) else f"{minimum}-{maximum} {currency}"


def parse_adzuna(body: Any) -> list[Job]:
    """Map Adzuna's JobSearchResults response to the common Job model."""
    rows = body.get("results", []) if isinstance(body, dict) else []
    jobs: list[Job] = []
    for row in rows:
        if not isinstance(row, dict) or row.get("id") is None:
            continue
        company = row.get("company") or {}
        location = row.get("location") or {}
        salary = _salary(row.get("salary_min"), row.get("salary_max"),
                         str(row.get("salary_currency") or "INR"))
        jobs.append(Job(
            job_id=f"adzuna:{row['id']}",
            ats="adzuna",
            company=str(company.get("display_name") or "Unknown employer").strip(),
            title=str(row.get("title") or "").strip(),
            location=str(location.get("display_name") or "").strip(),
            url=str(row.get("redirect_url") or ""),
            description=str(row.get("description") or "").strip(),
            posted_at=row.get("created"),
            salary=salary,
            review_flags=["Aggregator snippet only; verify full employer posting and requirements"],
        ))
    return jobs


def parse_jooble(body: Any) -> list[Job]:
    """Map Jooble's search response to the common Job model."""
    rows = body.get("jobs", []) if isinstance(body, dict) else []
    jobs: list[Job] = []
    for row in rows:
        if not isinstance(row, dict) or row.get("id") is None:
            continue
        jobs.append(Job(
            job_id=f"jooble:{row['id']}",
            ats="jooble",
            company=str(row.get("company") or "Unknown employer").strip(),
            title=str(row.get("title") or "").strip(),
            location=str(row.get("location") or "").strip(),
            url=str(row.get("link") or ""),
            description=str(row.get("snippet") or "").strip(),
            posted_at=row.get("updated"),
            salary=str(row.get("salary") or "").strip() or None,
            review_flags=["Aggregator snippet only; verify full employer posting and requirements"],
        ))
    return jobs


def _search_pairs(config: dict) -> list[tuple[str, str]]:
    queries = [str(x).strip() for x in config.get("queries", []) if str(x).strip()]
    locations = [str(x).strip() for x in config.get("locations", []) if str(x).strip()]
    # Location-major ordering ensures the request cap covers all target cities
    # instead of exhausting the budget on the first city.
    return list(product(locations, queries))


def fetch_adzuna(config: dict, session: requests.Session | None = None) -> list[Job]:
    if not config.get("enabled", False):
        return []
    app_id = os.getenv("ADZUNA_APP_ID", "").strip()
    app_key = os.getenv("ADZUNA_APP_KEY", "").strip()
    if not app_id or not app_key:
        HEALTH["adzuna"] = ("disabled", "missing ADZUNA_APP_ID or ADZUNA_APP_KEY secret")
        return []

    sess = session or requests
    pairs = _search_pairs(config)
    limit = min(60, max(1, int(config.get("max_requests", 60))))
    jobs: list[Job] = []
    for location, query in pairs[:limit]:
        try:
            response = sess.get(
                ADZUNA_ENDPOINT,
                params={
                    "app_id": app_id, "app_key": app_key,
                    "results_per_page": int(config.get("results_per_page", 50)),
                    "what": query, "where": location,
                    "sort_by": "date", "content-type": "application/json",
                },
                headers=UA, timeout=20,
            )
            if response.status_code != 200:
                record_response("adzuna", response.status_code)
                if response.status_code in {401, 403, 404, 429}:
                    break
                continue
            batch = parse_adzuna(response.json())
            jobs.extend(batch)
            record_health("adzuna", "ok" if batch else "empty")
        except Exception as exc:
            record_health("adzuna", "failed", type(exc).__name__)
    unique = {job.job_id: job for job in jobs}
    print(f"  Adzuna India: {len(unique)} unique jobs from {min(len(pairs), limit)} searches")
    if not unique and "adzuna" not in HEALTH:
        record_health("adzuna", "empty")
    return list(unique.values())


def fetch_jooble(config: dict, session: requests.Session | None = None) -> list[Job]:
    if not config.get("enabled", False):
        HEALTH["jooble"] = ("disabled", "disabled in config; enable only after India API access is approved")
        return []
    api_key = os.getenv("JOOBLE_IN_API_KEY", "").strip()
    if not api_key:
        HEALTH["jooble"] = ("disabled", "missing JOOBLE_IN_API_KEY secret")
        return []

    sess = session or requests
    pairs = _search_pairs(config)
    # Jooble's published free tier is 100 requests/day per country key.
    # Keep a safety margin for retries/manual runs and never auto-retry 429s.
    limit = min(80, max(1, int(config.get("max_requests", 60))))
    jobs: list[Job] = []
    for location, query in pairs[:limit]:
        try:
            response = sess.post(
                JOOBLE_ENDPOINT.format(key=api_key),
                json={
                    "keywords": query, "location": location,
                    "page": 1, "ResultOnPage": int(config.get("results_per_page", 20)),
                    "companysearch": False,
                },
                headers={**UA, "Content-Type": "application/json"}, timeout=20,
            )
            if response.status_code != 200:
                # Stop immediately on invalid keys, missing endpoints or quota errors.
                record_response("jooble", response.status_code)
                if response.status_code in {401, 403, 404, 429}:
                    break
                continue
            batch = parse_jooble(response.json())
            jobs.extend(batch)
            record_health("jooble", "ok" if batch else "empty")
        except Exception as exc:
            record_health("jooble", "failed", type(exc).__name__)
    unique = {job.job_id: job for job in jobs}
    print(f"  Jooble India: {len(unique)} unique jobs from {min(len(pairs), limit)} searches")
    if not unique and "jooble" not in HEALTH:
        record_health("jooble", "empty")
    return list(unique.values())


def fetch_platforms(sources: dict | None = None) -> list[Job]:
    """Fetch enabled India-wide platforms; missing credentials are visible in HEALTH."""
    sources = sources or {}
    jobs: list[Job] = []
    jobs.extend(fetch_adzuna(sources.get("adzuna") or {}))
    jobs.extend(fetch_jooble(sources.get("jooble") or {}))
    unique = {job.job_id: job for job in jobs}
    return list(unique.values())
