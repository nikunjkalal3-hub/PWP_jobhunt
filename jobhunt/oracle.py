"""Public Oracle Recruiting career-site adapter.

Oracle-powered career pages expose a candidate-experience requisition search
endpoint. Board host and site number are explicit configuration, never guessed.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

import requests

from .fetch import Job, strip_html, record_health, record_response

UA = {"User-Agent": "jobhunt/1.0 (personal job search agent)",
      "Accept": "application/json"}
TIMEOUT = 15
PAGE_SIZE = 50
MAX_PAGES = 6


def parse_oracle(board: dict[str, str], body: Any) -> list[Job]:
    """Map the Oracle search envelope into the shared Job model."""
    company = str(board["name"])
    host = str(board["host"]).strip()
    site = str(board["site"]).strip()
    envelope = (body or {}).get("items") or []
    if not envelope or not isinstance(envelope[0], dict):
        return []
    rows = envelope[0].get("requisitionList") or []
    jobs: list[Job] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        req_id = row.get("Id") or row.get("RequisitionId")
        title = str(row.get("Title") or "").strip()
        if not req_id or not title:
            continue
        locations = []
        primary = row.get("PrimaryLocation")
        if primary:
            locations.append(str(primary))
        for item in row.get("secondaryLocations") or []:
            if isinstance(item, dict):
                name = item.get("Name") or item.get("LocationName")
                if name and str(name) not in locations:
                    locations.append(str(name))
        country = row.get("PrimaryLocationCountry")
        location = ", ".join(locations)
        if country and str(country).lower() not in location.lower():
            location = f"{location}, {country}".strip(", ")
        posted = row.get("PostedDate") or row.get("PostingDate")
        description = strip_html(
            str(row.get("ExternalDescription") or row.get("ShortDescriptionStr")
                or row.get("ShortDescription") or "")
        )
        url = (f"https://{host}/hcmUI/CandidateExperience/en/sites/"
               f"{site}/job/{req_id}")
        jobs.append(Job(
            job_id=f"oracle:{host}:{req_id}", ats="oracle",
            company=company, title=title, location=location, url=url,
            description=description,
            posted_at=str(posted) if posted else None,
            salary=None,
        ))
    return jobs


def fetch_oracle(boards: list[dict[str, str]],
                 session: requests.Session | None = None) -> list[Job]:
    """Fetch recent pages from each configured public Oracle career board."""
    sess = session or requests
    jobs: list[Job] = []
    for board in boards:
        name = str(board.get("name") or board.get("host") or "Oracle board")
        try:
            host, site = str(board["host"]), str(board["site"])
            endpoint = f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
            found: list[Job] = []
            # Newest first; cap pages so a large board cannot stall the run.
            for page in range(MAX_PAGES):
                finder = (f"findReqs;siteNumber={site},limit={PAGE_SIZE},"
                          f"offset={page * PAGE_SIZE},sortBy=POSTING_DATES_DESC")
                response = sess.get(
                    endpoint,
                    params={"onlyData": "true",
                            "expand": "requisitionList.secondaryLocations",
                            "finder": finder},
                    headers=UA, timeout=TIMEOUT,
                )
                if response.status_code != 200:
                    record_response(f"oracle/{name}", response.status_code)
                    print(f"  ! oracle/{name} -> HTTP {response.status_code}")
                    break
                parsed = parse_oracle(board, response.json())
                found.extend(parsed)
                if len(parsed) < PAGE_SIZE:
                    break
            jobs.extend(found)
            record_health(f"oracle/{name}", "ok" if found else "empty")
            print(f"  {name:<28} {len(found):>4} jobs (Oracle)")
        except Exception as exc:
            record_health(f"oracle/{name}", "failed", type(exc).__name__)
            print(f"  ! oracle/{name} -> {type(exc).__name__}: {exc}")
    unique = {job.job_id: job for job in jobs}
    return list(unique.values())
