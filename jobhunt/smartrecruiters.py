"""Public SmartRecruiters Posting API adapter.

Fetches public India postings from explicitly configured employer boards.
The shared prefilter owns freshness, seniority, experience and role relevance:
this adapter must not silently discard valid 8–30 day or undated postings.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

import requests

from .fetch import Job, strip_html, record_health, record_response

BASE = "https://api.smartrecruiters.com/v1/companies/{slug}/postings"
UA = {"User-Agent": "jobhunt/1.0 (personal job search agent)"}
TIMEOUT = 12
SEARCH_TERMS = (
    "Java", "Spring Boot", "Backend", "Software",
    "Developer", "Engineer", "Graduate", "Trainee", "Associate",
)
MAX_PAGES_PER_QUERY = 2
MAX_DETAIL_POSTINGS = 60
# This is deliberately a broad discovery hint. The common prefilter performs
# the actual Java/backend, title and seniority checks using the full JD.
TITLE_HINT = re.compile(
    r"\b(java|spring|backend|back[- ]end|software|application|programmer|"
    r"developer|engineer|sde|graduate|trainee|associate)\b",
    re.I,
)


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
    country = str(loc.get("country") or "").strip().lower()
    city = str(loc.get("city") or "").strip().lower()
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
    return "\\n\\n".join(p for p in parts if p).strip()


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
        company=str(company),
        title=str(row.get("name") or detail.get("name") or "").strip(),
        location=location,
        url=str(detail.get("applyUrl") or row.get("jobAdUrl") or row.get("ref") or ""),
        description=_description(detail),
        posted_at=row.get("releasedDate") or detail.get("releasedDate"),
    )


def fetch_smartrecruiters(companies: list[dict[str, str]],
                          session: requests.Session | None = None) -> list[Job]:
    """Fetch India software postings; leave all freshness decisions to prefilter."""
    sess = session or requests
    found: list[Job] = []
    for company in companies:
        slug = str(company["slug"])
        name = str(company.get("name") or slug)
        base = BASE.format(slug=slug)
        rows: dict[str, dict[str, Any]] = {}
        request_count = 0

        # Search independently for Java, backend, general software and
        # early-career wording. De-duplicate by posting ID across queries.
        for query in SEARCH_TERMS:
            for page_number in range(MAX_PAGES_PER_QUERY):
                offset = page_number * 100
                try:
                    response = sess.get(
                        base,
                        params={"q": query, "country": "IN", "limit": 100, "offset": offset},
                        headers=UA,
                        timeout=TIMEOUT,
                    )
                    request_count += 1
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
                if not page or len(page) < limit or offset + limit >= total:
                    break

        candidates = []
        for row in rows.values():
            title = str(row.get("name") or "")
            if TITLE_HINT.search(title) and _india_or_remote(row):
                candidates.append(row)

        # Prefer dated/newer roles for the bounded detail fetch; keep undated
        # rows at the end so the shared pipeline can send them to manual review.
        candidates.sort(
            key=lambda row: _date(row.get("releasedDate")) or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )

        count = 0
        for row in candidates[:MAX_DETAIL_POSTINGS]:
            try:
                detail_url = str(row.get("ref") or f"{base}/{row['id']}")
                response = sess.get(detail_url, headers=UA, timeout=TIMEOUT)
                if response.status_code != 200:
                    record_response(f"smartrecruiters/{slug}", response.status_code)
                    continue
                detail = response.json()
                found.append(parse_smartrecruiters(slug, name, row, detail))
                count += 1
            except Exception as exc:
                record_health(f"smartrecruiters/{slug}", "failed", type(exc).__name__)
                print(f"  ! smartrecruiters/{slug}/{row.get('id')} -> {type(exc).__name__}: {exc}")

        record_health(f"smartrecruiters/{slug}", "ok" if count else "empty")
        print(
            f"  {name:<28} {count:>4} detail jobs "
            f"(SmartRecruiters; board rows={len(rows)}, India software candidates={len(candidates)}, "
            f"requests={request_count})"
        )

    unique = {job.job_id: job for job in found}
    return list(unique.values())
