"""Public SmartRecruiters Posting API adapter.

Fetches compact posting metadata first, then retrieves full descriptions only
for recent India/India-remote software roles. No authentication is required for
public postings.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

from .fetch import Job, strip_html, record_health, record_response

BASE = "https://api.smartrecruiters.com/v1/companies/{slug}/postings"
UA = {"User-Agent": "jobhunt/1.0 (personal job search agent)"}
TIMEOUT = 12
TITLE_HINT = re.compile(
    r"\b(java|spring|backend|back[- ]end|software|application)\b.*"
    r"\b(developer|engineer|programmer)\b|"
    r"\b(developer|engineer|programmer)\b.*"
    r"\b(java|spring|backend|back[- ]end|software|application)\b",
    re.I,
)
FRESH_CUTOFF = datetime.now(timezone.utc) - timedelta(days=7)


def _date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _india_or_remote(row: dict[str, Any]) -> bool:
    loc = row.get("location") or {}
    country = str(loc.get("country") or "").lower()
    city = str(loc.get("city") or "").lower()
    remote = bool(loc.get("remote"))
    if country in {"in", "india"}:
        return True
    return remote and ("india" in city or "india" in str(row.get("name") or "").lower())


def _description(detail: dict[str, Any]) -> str:
    job_ad = detail.get("jobAd") or {}
    sections = job_ad.get("sections") or {}
    parts = []
    for key in ("jobDescription", "qualifications", "additionalInformation"):
        section = sections.get(key) or {}
        value = section.get("text") if isinstance(section, dict) else section
        if value:
            parts.append(strip_html(str(value)))
    return "\n\n".join(p for p in parts if p).strip()


def parse_smartrecruiters(slug: str, company: str, row: dict[str, Any],
                          detail: dict[str, Any]) -> Job:
    loc = row.get("location") or detail.get("location") or {}
    city = str(loc.get("city") or "").strip()
    region = str(loc.get("region") or "").strip()
    country = str(loc.get("country") or "").strip()
    location = ", ".join(x for x in (city, region, country) if x)
    if loc.get("remote"):
        location = f"Remote India {location}".strip()
    co = detail.get("company") or row.get("company") or {}
    company_name = co.get("name") if isinstance(co, dict) else None
    return Job(
        job_id=f"smartrecruiters:{slug}:{row.get('id') or detail.get('id')}",
        ats="smartrecruiters",
        company=str(company_name or company),
        title=str(row.get("name") or detail.get("name") or "").strip(),
        location=location,
        url=str(detail.get("applyUrl") or row.get("jobAdUrl") or row.get("ref") or ""),
        description=_description(detail),
        posted_at=row.get("releasedDate") or detail.get("releasedDate"),
    )


def fetch_smartrecruiters(companies: list[dict[str, str]],
                          session: requests.Session | None = None) -> list[Job]:
    """Fetch fresh, relevant India software roles from configured public boards."""
    sess = session or requests
    found: list[Job] = []
    for company in companies:
        slug = str(company["slug"])
        name = str(company.get("name") or slug)
        base = BASE.format(slug=slug)
        rows: dict[str, dict[str, Any]] = {}
        # Search terms are title/location searches supported by the public API.
        for query in ("Java", "Backend", "Software Engineer"):
            offset = 0
            while offset < 300:
                try:
                    response = sess.get(
                        base, params={"q": query, "country": "IN",
                                     "limit": 100, "offset": offset},
                        headers=UA, timeout=TIMEOUT,
                    )
                    if response.status_code != 200:
                        record_response(f"smartrecruiters/{slug}", response.status_code)
                        print(f"  ! smartrecruiters/{slug}/{query} -> HTTP {response.status_code}")
                        break
                    payload = response.json()
                except Exception as exc:
                    record_health(f"smartrecruiters/{slug}", "failed", type(exc).__name__)
                    print(f"  ! smartrecruiters/{slug}/{query} -> {type(exc).__name__}: {exc}")
                    break
                page = payload.get("content") or []
                for row in page:
                    if isinstance(row, dict) and row.get("id"):
                        rows[str(row["id"])] = row
                total = int(payload.get("totalFound") or 0)
                limit = int(payload.get("limit") or 100)
                if not page or len(page) < limit:
                    break
                offset += limit
                if offset >= total:
                    break

        record_health(f"smartrecruiters/{slug}", "ok" if rows else "empty")
        candidates = []
        for row in rows.values():
            title = str(row.get("name") or "")
            posted = _date(row.get("releasedDate"))
            if not TITLE_HINT.search(title) or not _india_or_remote(row):
                continue
            if posted is None or posted < FRESH_CUTOFF:
                continue
            candidates.append(row)

        count = 0
        for row in candidates[:40]:
            try:
                detail_url = str(row.get("ref") or f"{base}/{row['id']}")
                response = sess.get(detail_url, headers=UA, timeout=TIMEOUT)
                if response.status_code != 200:
                    continue
                detail = response.json()
                job = parse_smartrecruiters(slug, name, row, detail)
                if job.description:
                    found.append(job)
                    count += 1
            except Exception as exc:
                print(f"  ! smartrecruiters/{slug}/{row.get('id')} -> {type(exc).__name__}: {exc}")
        print(f"  {name:<28} {count:>4} fresh India software jobs (SmartRecruiters)")
    unique = {job.job_id: job for job in found}
    return list(unique.values())
