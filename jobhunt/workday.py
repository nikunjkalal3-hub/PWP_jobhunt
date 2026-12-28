"""Public Workday career-site adapter.

Uses the same unauthenticated JSON endpoint that each public Workday career
site uses. Board URLs are explicit configuration; tenant/site identifiers are
never guessed. Detail records supply canonical location and posting date.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import requests

from .fetch import Job, strip_html

UA = {"User-Agent": "jobhunt/1.0 (personal job search agent)",
      "Accept": "application/json", "Content-Type": "application/json"}
TIMEOUT = 8
PAGE_SIZE = 20
MAX_PAGES_PER_QUERY = 1
SEARCH_TERMS = ("Java",)
TITLE_HINT = re.compile(
    r"\b(java|spring|backend|back[- ]end|software|application|programmer|"
    r"developer|sde|associate engineer|graduate engineer)\b", re.I
)
SENIOR_HINT = re.compile(
    r"\b(senior|sr\.?|staff|principal|lead|manager|director|architect|"
    r"iii|iv|v)\b", re.I
)


def _board_parts(board_url: str) -> tuple[str, str, str]:
    parsed = urlparse(board_url)
    match = re.fullmatch(r"([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com",
                         parsed.hostname or "", re.I)
    if not match:
        raise ValueError(f"not a supported Workday career URL: {board_url}")
    segments = [part for part in parsed.path.split("/") if part]
    if segments and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", segments[0]):
        segments.pop(0)
    if not segments:
        raise ValueError(f"Workday site name missing from URL: {board_url}")
    # A job-detail URL may be supplied; the first path segment is still site.
    return match.group(1), match.group(2), segments[0]


def _posted(value: Any) -> str | None:
    if not value:
        return None
    raw = str(value).strip()
    for candidate in (raw, raw.replace("Z", "+00:00")):
        try:
            dt = datetime.fromisoformat(candidate)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).isoformat()
        except ValueError:
            pass
    return None


def _location(info: dict[str, Any]) -> str:
    parts: list[str] = []
    primary = info.get("location")
    if isinstance(primary, dict):
        primary = primary.get("descriptor") or primary.get("name")
    if primary:
        parts.append(str(primary))
    additional = info.get("additionalLocations") or []
    for item in additional:
        if isinstance(item, dict):
            item = item.get("descriptor") or item.get("name")
        if item and str(item) not in parts:
            parts.append(str(item))
    country = info.get("country")
    if isinstance(country, dict):
        country = country.get("descriptor")
    if country and str(country).lower() not in " ".join(parts).lower():
        parts.append(str(country))
    return ", ".join(parts)


def parse_workday(board_url: str, company: str, row: dict[str, Any],
                  detail: dict[str, Any]) -> Job:
    tenant, shard, site = _board_parts(board_url)
    info = detail.get("jobPostingInfo") or detail
    external_path = str(row.get("externalPath") or "")
    job_url = str(info.get("externalUrl") or
                  (f"https://{tenant}.{shard}.myworkdayjobs.com/{site}{external_path}"
                   if external_path else board_url))
    description = strip_html(str(info.get("jobDescription") or ""))
    title = str(info.get("title") or row.get("title") or "").strip()
    req_id = str(info.get("jobReqId") or
                 (row.get("bulletFields") or [external_path])[-1])
    posted = _posted(info.get("startDate"))
    location = _location(info)
    if not location:
        location = str(row.get("locationsText") or "")
    return Job(
        job_id=f"workday:{tenant}:{req_id}",
        ats="workday",
        company=company,
        title=title,
        location=location,
        url=job_url,
        description=description,
        posted_at=posted,
        salary=None,
    )


def _fetch_board(board: dict[str, str],
                 session: requests.Session) -> list[Job]:
    company = str(board["name"])
    board_url = str(board["url"])
    try:
        tenant, shard, site = _board_parts(board_url)
    except (KeyError, ValueError) as exc:
        print(f"  ! workday/{company} -> {exc}")
        return []
    origin = f"https://{tenant}.{shard}.myworkdayjobs.com"
    endpoint = f"{origin}/wday/cxs/{tenant}/{site}/jobs"
    headers = {**UA, "Origin": origin, "Referer": board_url}
    rows: dict[str, dict[str, Any]] = {}
    for term in SEARCH_TERMS:
        for page in range(MAX_PAGES_PER_QUERY):
            payload = {"appliedFacets": {}, "limit": PAGE_SIZE,
                       "offset": page * PAGE_SIZE, "searchText": term}
            try:
                response = session.post(endpoint, json=payload, headers=headers,
                                         timeout=TIMEOUT)
                if response.status_code == 429:
                    retry_after = response.headers.get("Retry-After", "2")
                    try:
                        delay = min(4, max(1, int(retry_after)))
                    except ValueError:
                        delay = 2
                    time.sleep(delay)
                    response = session.post(endpoint, json=payload, headers=headers,
                                             timeout=TIMEOUT)
                if response.status_code != 200:
                    if page == 0:
                        print(f"  ! workday/{company}/{term} -> HTTP {response.status_code}")
                    break
                data = response.json()
                time.sleep(0.6)
            except Exception as exc:
                print(f"  ! workday/{company}/{term} -> {type(exc).__name__}: {exc}")
                break
            page_rows = data.get("jobPostings") or []
            for row in page_rows:
                if isinstance(row, dict) and row.get("externalPath"):
                    rows[str(row["externalPath"])] = row
            if len(page_rows) < PAGE_SIZE:
                break

    candidates = []
    for row in rows.values():
        title = str(row.get("title") or "")
        if TITLE_HINT.search(title) and not SENIOR_HINT.search(title):
            candidates.append(row)

    jobs: list[Job] = []
    for row in candidates[:30]:
        path = str(row["externalPath"])
        try:
            response = session.get(f"{origin}/wday/cxs/{tenant}/{site}{path}",
                                   headers=headers, timeout=TIMEOUT)
            time.sleep(0.6)
            if response.status_code != 200:
                continue
            job = parse_workday(board_url, company, row, response.json())
            if job.description:
                jobs.append(job)
        except Exception as exc:
            print(f"  ! workday/{company}/{path} -> {type(exc).__name__}: {exc}")
    print(f"  {company:<28} {len(jobs):>4} jobs (Workday)")
    for job in jobs[:5]:
        print(f"    Workday sample: {job.title} | {job.location or 'location missing'} "
              f"| posted={job.posted_at or 'date missing'}")
    return jobs


def fetch_workday(boards: list[dict[str, str]],
                  session: requests.Session | None = None) -> list[Job]:
    """Fetch configured Workday public career boards with bounded concurrency."""
    sess = session or requests
    jobs: list[Job] = []
    # Workday rate-limits aggressively; poll boards sequentially rather than
    # multiplying requests across tenants from one hosted runner IP.
    for board in boards:
        jobs.extend(_fetch_board(board, sess))
        time.sleep(2.0)
    unique = {job.job_id: job for job in jobs}
    return list(unique.values())
