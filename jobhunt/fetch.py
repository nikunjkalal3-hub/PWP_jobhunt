"""Fetch jobs from public ATS APIs. No auth, no scraping, no ToS risk."""
from __future__ import annotations

import html
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, asdict, field
from typing import Any, Iterable

import requests

UA = {"User-Agent": "jobhunt/1.0 (personal job search agent)"}
TIMEOUT = 20

# source -> (status, detail). Lets the digest tell "no jobs" from "request failed".
HEALTH: dict[str, tuple[str, str]] = {}
_RANK = {"disabled": -1, "ok": 0, "empty": 0, "failed": 1, "rate_limited": 2}


def record_health(source: str, status: str, detail: str = "") -> None:
    """Keep the worst status seen for a source during a run."""
    old = HEALTH.get(source)
    if old is None or _RANK[status] > _RANK[old[0]] or (old[0] == "empty" and status == "ok"):
        HEALTH[source] = (status, detail)


def record_response(source: str, code: int) -> None:
    record_health(source, "rate_limited" if code == 429 else "failed", f"HTTP {code}")


def join_locations(*values: Any) -> str:
    out: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text.lower() not in (x.lower() for x in out):
            out.append(text)
    return "; ".join(out)


_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")
_NL = re.compile(r"\n{3,}")


def strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = re.sub(r"<\s*(br|/p|/div|/li|/h[1-6])\s*/?>", "\n", text, flags=re.I)
    text = _TAG.sub(" ", text)
    text = html.unescape(text)
    text = _WS.sub(" ", text)
    text = _NL.sub("\n\n", text)
    return text.strip()


@dataclass
class Job:
    job_id: str          # stable global id for dedupe: "<ats>:<slug>:<id>"
    ats: str
    company: str
    title: str
    location: str
    url: str
    description: str
    posted_at: str | None = None
    salary: str | None = None
    # filled in later by the pipeline
    score: float | None = None
    reason: str | None = None
    match_score: float | None = None
    match_breakdown: dict[str, Any] = field(default_factory=dict)
    match_flags: list[str] = field(default_factory=list)
    freshness_bucket: str | None = None  # last_24_hours | last_7_days
    draft: dict[str, Any] = field(default_factory=dict)
    review_flags: list[str] = field(default_factory=list)
    # Original search term used by an aggregator/platform; supports query-level yield audits.
    source_query: str | None = None
    description_enriched: bool = False
    description_source_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# --------------------------------------------------------------------------
# Adapters. Each takes the raw JSON body and returns list[Job].
# Keeping parse separate from HTTP is what makes offline testing possible.
# --------------------------------------------------------------------------

def _lever_location(j: dict, cats: dict) -> str:
    every = cats.get("allLocations") or []
    location = join_locations(cats.get("location"), *every)
    if j.get("workplaceType") == "remote" and "remote" not in location.lower():
        location = f"Remote - {location or j.get('country') or ''}".strip(" -")
    if j.get("country") == "IN" and "remote" in location.lower() and "india" not in location.lower():
        location += ", India"
    return location


def _lever_salary(j: dict) -> str | None:
    pay = j.get("salaryRange") or {}
    if pay.get("min") is None:
        return None
    return f"{pay.get('currency', '')} {pay.get('min')}-{pay.get('max')} {pay.get('interval', '')}".strip()


def _ashby_location(j: dict) -> str:
    secondary = [s.get("location") for s in (j.get("secondaryLocations") or []) if isinstance(s, dict)]
    location = join_locations(j.get("location"), *secondary)
    country = str(((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or "")
    if j.get("isRemote") and "remote" not in location.lower():
        location = f"Remote - {location}".strip(" -")
    if country.lower() in {"in", "india"} and "remote" in location.lower() and "india" not in location.lower():
        location += ", India"
    return location


def parse_greenhouse(slug: str, company: str, body: Any) -> list[Job]:
    out = []
    for j in (body or {}).get("jobs", []):
        loc = (j.get("location") or {}).get("name") or ""
        if re.search(r"multiple|\d+ locations", loc, re.I):
            loc = join_locations(*[o.get("name") for o in (j.get("offices") or [])]) or loc
        out.append(Job(
            job_id=f"greenhouse:{slug}:{j.get('id')}",
            ats="greenhouse",
            company=company,
            title=(j.get("title") or "").strip(),
            location=loc.strip(),
            url=j.get("absolute_url") or "",
            description=strip_html(j.get("content")),
            # first_published is the true publication timestamp; updated_at can
            # change when an old requisition is edited and must only be fallback.
            posted_at=j.get("first_published") or j.get("updated_at"),
        ))
    return out


def parse_lever(slug: str, company: str, body: Any) -> list[Job]:
    out = []
    for j in (body or []):
        cats = j.get("categories") or {}
        # Lever splits the JD across descriptionPlain + a `lists` array.
        chunks = [j.get("descriptionPlain") or strip_html(j.get("description"))]
        for lst in (j.get("lists") or []):
            chunks.append(str(lst.get("text") or ""))
            chunks.append(strip_html(lst.get("content")))
        chunks.append(j.get("additionalPlain") or strip_html(j.get("additional")))
        ts = j.get("createdAt")
        posted = None
        if isinstance(ts, (int, float)):
            # Keep the full UTC timestamp. Date-only values turn a fresh
            # posting into midnight UTC and can falsely fail a strict 24h gate.
            from datetime import datetime, timezone
            posted = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).isoformat()
        out.append(Job(
            job_id=f"lever:{slug}:{j.get('id')}",
            ats="lever",
            company=company,
            title=(j.get("text") or "").strip(),
            location=_lever_location(j, cats),
            url=j.get("hostedUrl") or j.get("applyUrl") or "",
            description="\n\n".join(c for c in chunks if c).strip(),
            posted_at=posted,
            salary=_lever_salary(j),
        ))
    return out


def parse_ashby(slug: str, company: str, body: Any) -> list[Job]:
    out = []
    for j in (body or {}).get("jobs", []):
        if j.get("isListed") is False:
            continue
        comp = j.get("compensation") or {}
        salary = None
        summary = comp.get("compensationTierSummary") or comp.get("summaryComponents")
        if isinstance(summary, str):
            salary = summary
        out.append(Job(
            job_id=f"ashby:{slug}:{j.get('id')}",
            ats="ashby",
            company=company,
            title=(j.get("title") or "").strip(),
            location=_ashby_location(j),
            url=j.get("jobUrl") or j.get("applyUrl") or "",
            description=(j.get("descriptionPlain") or strip_html(j.get("descriptionHtml")) or "").strip(),
            posted_at=j.get("publishedAt"),
            salary=salary,
        ))
    return out


def parse_youth4work(body: Any) -> list[Job]:
    """Parse Youth4work's public India jobs API response."""
    if isinstance(body, dict):
        rows = body.get("results") or body.get("jobs") or body.get("data") or []
        if isinstance(rows, dict):
            rows = rows.get("results") or rows.get("jobs") or []
    else:
        rows = body or []
    out = []
    for j in rows:
        if not isinstance(j, dict):
            continue
        jid = j.get("id") or j.get("job_id")
        if jid is None:
            continue
        title = (j.get("title") or "").strip()
        kind = str(j.get("type") or j.get("job_type") or "").lower()
        if "intern" in kind and "intern" not in title.lower():
            title = f"Internship: {title}"
        city = (j.get("city") or j.get("location") or "").strip()
        if "work-from-home" in kind or "remote" in kind:
            city = f"Remote India {city}".strip()
        skills = j.get("skills") or []
        skills_text = ", ".join(str(x) for x in skills) if isinstance(skills, list) else str(skills)
        exp = j.get("experienceYears")
        extra = ([f"Experience: {exp} years"] if exp is not None else [])
        if skills_text:
            extra.append(f"Skills: {skills_text}")
        description = str(j.get("description") or j.get("summary") or "")
        if extra:
            description = (description + "\n" + "\n".join(extra)).strip()
        out.append(Job(
            job_id=f"youth4work:{jid}", ats="youth4work",
            company=str(j.get("company") or j.get("company_name") or "Youth4work listing").strip(),
            title=title, location=city,
            url=j.get("url") or j.get("apply_url") or "",
            description=description,
            posted_at=j.get("posted") or j.get("postedAt") or j.get("created_at"),
            salary=(str(j.get("salaryLakhsPerYear")) + " LPA"
                    if j.get("salaryLakhsPerYear") is not None else j.get("salary")),
        ))
    return out


def _request_with_backoff(request, url: str, **kwargs):
    """Retry transient provider throttling/server errors with bounded backoff."""
    response = None
    for attempt in range(3):
        response = request(url, **kwargs)
        if response.status_code not in {429, 500, 502, 503, 504} or attempt == 2:
            return response
        retry_after = (getattr(response, "headers", {}) or {}).get("Retry-After")
        try:
            delay = float(retry_after) if retry_after else 2 ** (attempt + 1)
        except (TypeError, ValueError):
            delay = 2 ** (attempt + 1)
        delay = min(max(delay, 1.0), 20.0)
        print(f"  ! provider HTTP {response.status_code}; retrying in {delay:g}s "
              f"(attempt {attempt + 2}/3)")
        time.sleep(delay)
    return response


def fetch_youth4work(cities: list[str], query: str = "Java",
                     include_remote: bool = True,
                     internship_cities: list[str] | None = None,
                     session: requests.Session | None = None,
                     queries: list[str] | None = None,
                     internship_queries: list[str] | None = None,
                     max_requests: int = 60,
                     request_interval: float = 1.05,
                     experience: int = 0) -> list[Job]:
    """Fetch public India listings within Youth4work's 60-requests/minute limit.

    Search is deliberately sequential and paced. A fresher experience filter
    reduces irrelevant results at the source; deterministic screening remains
    authoritative because the API can still return ambiguous experience text.
    """
    sess = session or requests
    endpoint = "https://mcp.youth4work.com/api/v1/public/tools/search_jobs"
    query_list = queries or [query]
    # Location-major ordering gives each target city coverage before spending
    # the remaining budget on remote and internship searches.
    searches = [(term, city, "full-time") for city in cities for term in query_list]
    if include_remote:
        searches.extend((term, "", "work-from-home") for term in query_list)
    intern_terms = internship_queries or query_list[:2]
    searches.extend((term, city, "internship")
                    for city in (internship_cities or []) for term in intern_terms)

    budget = min(60, max(1, int(max_requests)))
    interval = max(1.05, float(request_interval))
    selected = searches[:budget]
    jobs: list[Job] = []
    for index, (term, city, kind) in enumerate(selected):
        payload = {"query": term, "type": kind, "page": 1, "experience": int(experience)}
        if city:
            payload["city"] = city
        try:
            response = _request_with_backoff(
                sess.post, endpoint, json=payload, headers=UA, timeout=8
            )
            if index < len(selected) - 1:
                time.sleep(interval)
            if response.status_code != 200:
                record_response("youth4work", response.status_code)
                print(f"  ! youth4work/{city or 'remote'}/{kind} -> HTTP {response.status_code}")
                if response.status_code == 429:
                    break
                continue
            parsed = parse_youth4work(response.json())
            for job in parsed:
                job.source_query = term
            jobs.extend(parsed)
            record_health("youth4work", "ok" if parsed else "empty")
            if parsed:
                print(f"  Youth4work {city or 'Remote India':<20} {len(parsed):>4} jobs ({kind}; {term})")
        except Exception as e:
            record_health("youth4work", "failed", type(e).__name__)
            print(f"  ! youth4work/{city or 'remote'}/{kind} -> {type(e).__name__}: {e}")

    unique = {job.job_id: job for job in jobs}
    print(
        f"  Youth4work total: {len(unique)} unique jobs from "
        f"{len(selected)} searches (budget={budget}, interval>={interval:g}s)"
    )
    if not unique and "youth4work" not in HEALTH:
        record_health("youth4work", "empty")
    return list(unique.values())

def parse_jobsforceindia(body: Any) -> list[Job]:
    """Parse JobsForce India's documented SearchResult / JobSummary schema."""
    rows = []
    if isinstance(body, dict):
        rows = body.get("results") or body.get("jobs") or body.get("data") or []
        if isinstance(rows, dict):
            rows = rows.get("results") or rows.get("jobs") or []
    out = []
    for j in rows:
        if not isinstance(j, dict):
            continue
        jid = j.get("id") or j.get("job_id")
        if jid is None:
            continue
        hiring = j.get("hiring") or {}
        if isinstance(hiring, dict) and hiring.get("type") == "agency":
            company = "Confidential client via JobsForce India"
        elif isinstance(hiring, dict):
            company = str(hiring.get("display") or hiring.get("name")
                          or j.get("company") or "JobsForce India listing")
        else:
            company = str(j.get("company") or j.get("company_name") or "JobsForce India listing")
        title = str(j.get("title") or "").strip()
        loc = j.get("location") or j.get("city") or {}
        if isinstance(loc, dict):
            city = loc.get("city") or ""
            state = loc.get("state") or ""
            remote = bool(loc.get("remote"))
            location = ", ".join(str(x) for x in (city, state) if x)
        else:
            location = str(loc)
            remote = False
        work_mode = str(j.get("work_mode") or j.get("workMode") or "").lower()
        if remote or "remote" in work_mode:
            location = f"Remote India {location}".strip()
        exp = j.get("experience") or {}
        exp_label = exp.get("label") if isinstance(exp, dict) else None
        if exp_label is None and isinstance(j.get("experience_years"), (int, float)):
            exp_label = f"{j['experience_years']} years"
        skills = j.get("skills") or []
        skills_text = ", ".join(str(x) for x in skills) if isinstance(skills, list) else str(skills)
        extra = ([f"Experience: {exp_label}"] if exp_label else [])
        if skills_text:
            extra.append(f"Skills: {skills_text}")
        description = str(j.get("description") or j.get("summary") or "")
        if extra:
            description = (description + "\n" + "\n".join(extra)).strip()
        salary = j.get("salary")
        if isinstance(salary, dict):
            salary = salary.get("label")
        out.append(Job(
            job_id=f"jobsforceindia:{jid}", ats="jobsforceindia",
            company=company, title=title, location=location,
            url=j.get("url") or j.get("apply_url") or "",
            description=description,
            posted_at=j.get("posted_date") or j.get("posted_at") or j.get("posted") or j.get("created_at"),
            salary=salary or j.get("salary_range") or j.get("pay_range"),
        ))
    return out


def fetch_jobsforceindia(cities: list[str], query: str = "Java",
                         include_remote: bool = True,
                         session: requests.Session | None = None,
                         queries: list[str] | None = None) -> list[Job]:
    """Fetch fresh fresher listings from JobsForce India's public API."""
    sess = session or requests
    endpoint = "https://jobsforceindia.com/api/public/v1/jobs"
    query_list = queries or [query]
    searches = [(term, city, False) for term in query_list for city in cities]
    if include_remote:
        searches.extend((term, "", True) for term in query_list)

    def one(search: tuple[str, str, bool]) -> list[Job]:
        term, city, remote = search
        found: list[Job] = []
        for page in (1, 2, 3):
            batch = one_page(term, city, remote, page)
            found.extend(batch)
            if len(batch) < 20:
                break
        return found

    def one_page(term: str, city: str, remote: bool, page: int) -> list[Job]:
        params = {
            "q": term, "fresher": "true", "experience_years": 0,
            "posted_within_days": 7, "page": page, "per_page": 20,
        }
        if city:
            params["city"] = city
        if remote:
            params["work_mode"] = "remote"
        try:
            response = _request_with_backoff(sess.get, endpoint, params=params, headers=UA, timeout=8)
            time.sleep(0.75)
            if response.status_code != 200:
                record_response("jobsforceindia", response.status_code)
                print(f"  ! jobsforceindia/{city or 'remote'} -> HTTP {response.status_code}")
                return []
            parsed = parse_jobsforceindia(response.json())
            record_health("jobsforceindia", "ok" if parsed else "empty")
            if parsed:
                print(f"  JobsForce India {city or 'Remote India':<20} {len(parsed):>4} jobs")
            return parsed
        except Exception as e:
            record_health("jobsforceindia", "failed", type(e).__name__)
            print(f"  ! jobsforceindia/{city or 'remote'} -> {type(e).__name__}: {e}")
            return []

    jobs: list[Job] = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(one, search) for search in searches]
        for future in as_completed(futures):
            jobs.extend(future.result())
    unique = {job.job_id: job for job in jobs}
    print(f"  JobsForce India total: {len(unique)} unique jobs from {len(searches)} searches")
    return list(unique.values())

ENDPOINTS = {
    "greenhouse": ("https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", parse_greenhouse),
    "lever":      ("https://api.lever.co/v0/postings/{slug}?mode=json", parse_lever),
    "ashby":      ("https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true", parse_ashby),
}


def fetch_board(ats: str, slug: str, company: str | None = None,
                session: requests.Session | None = None) -> list[Job]:
    """Hit one company's public board. Returns [] on any failure (never raises)."""
    if ats not in ENDPOINTS:
        raise ValueError(f"unknown ATS: {ats}")
    url_tpl, parser = ENDPOINTS[ats]
    sess = session or requests
    try:
        r = sess.get(url_tpl.format(slug=slug), headers=UA, timeout=TIMEOUT)
        if r.status_code != 200:
            record_response(f"{ats}/{slug}", r.status_code)
            print(f"  ! {ats}/{slug} -> HTTP {r.status_code}")
            return []
        parsed = parser(slug, company or slug, r.json())
        record_health(f"{ats}/{slug}", "ok" if parsed else "empty")
        return parsed
    except Exception as e:  # dead slug, rate limit, network blip
        record_health(f"{ats}/{slug}", "failed", type(e).__name__)
        print(f"  ! {ats}/{slug} -> {type(e).__name__}: {e}")
        return []


def fetch_all(companies: Iterable[dict], sources: dict | None = None,
              sleep: float = 0.25) -> list[Job]:
    jobs: list[Job] = []
    session = requests.Session()
    for c in companies:
        got = fetch_board(c["ats"], c["slug"], c.get("name"), session=session)
        if got:
            print(f"  {c.get('name') or c['slug']:<28} {len(got):>4} jobs  ({c['ats']})")
        jobs.extend(got)
        time.sleep(sleep)
    youth = (sources or {}).get("youth4work") or {}
    if youth.get("enabled", False):
        jobs.extend(fetch_youth4work(
            cities=list(youth.get("cities") or []),
            query=str(youth.get("query") or "Java"),
            include_remote=bool(youth.get("include_remote", True)),
            internship_cities=list(youth.get("internship_cities") or []),
            session=session,
            queries=list(youth.get("queries") or []),
            internship_queries=list(youth.get("internship_queries") or []),
            max_requests=int(youth.get("max_requests", 60)),
            request_interval=float(youth.get("request_interval_seconds", 1.05)),
            experience=int(youth.get("experience", 0)),
        ))
    jobsforce = (sources or {}).get("jobsforceindia") or {}
    if jobsforce.get("enabled", False):
        jobs.extend(fetch_jobsforceindia(
            cities=list(jobsforce.get("cities") or []),
            query=str(jobsforce.get("query") or "Java"),
            include_remote=bool(jobsforce.get("include_remote", True)),
            session=session,
            queries=list(jobsforce.get("queries") or []),
        ))
    unique = {job.job_id: job for job in jobs}
    return list(unique.values())
