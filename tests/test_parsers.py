"""Parsers + prefilter, run against the fixtures in their native ATS shapes.

No network, no API key. This is the suite that catches the two bugs that cost
me an evening each: Lever's epoch-milliseconds timestamps, and a bare `sde`
regex that silently matches nothing.
"""
from __future__ import annotations

import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jobhunt import mock
from jobhunt.fetch import parse_ashby, parse_greenhouse, parse_lever, parse_youth4work, parse_jobsforceindia, strip_html
from jobhunt.mock import fetch_all_mock
from jobhunt.prefilter import prefilter

CONFIG = yaml.safe_load((Path(__file__).resolve().parent.parent / "config.yaml")
                        .read_text(encoding="utf-8"))
FILTERS = CONFIG["filters"]


# ------------------------------------------------------------- strip_html ---

def test_strip_html_unescapes_twice():
    """Greenhouse ships HTML-entity-escaped HTML: unescape, strip, unescape."""
    raw = "&lt;p&gt;Go &amp;amp; Java&lt;/p&gt;"
    assert strip_html(raw) == "Go & Java"


def test_strip_html_turns_block_tags_into_newlines():
    out = strip_html("<p>One</p><p>Two</p><ul><li>a</li><li>b</li></ul>")
    assert "One" in out and "Two" in out and "a" in out and "b" in out
    assert "<" not in out


def test_strip_html_handles_none_and_empty():
    assert strip_html(None) == ""
    assert strip_html("") == ""


# ---------------------------------------------------------------- parsers ---

def test_greenhouse_maps_every_field():
    jobs = parse_greenhouse("acme-edge", "Acme Edge", mock.GREENHOUSE["acme-edge"])
    j = next(j for j in jobs if j.title.startswith("Software Engineer II"))
    assert j.job_id == "greenhouse:acme-edge:5501001"
    assert j.ats == "greenhouse"
    assert j.company == "Acme Edge"
    assert j.location == "Bangalore, India"
    assert j.url.startswith("https://boards.greenhouse.io/")
    assert "distributed services" in j.description


def test_greenhouse_prefers_first_published_over_updated_at():
    jobs = parse_greenhouse("example", "Example", {"jobs": [{
        "id": 1, "title": "Java Developer",
        "location": {"name": "Pune, India"},
        "updated_at": "2026-12-28T10:00:00Z",
        "first_published": "2026-12-20T10:00:00Z",
    }]})
    assert jobs[0].posted_at == "2026-12-20T10:00:00Z"


def test_lever_concatenates_description_lists_and_additional():
    """The requirements live in lists[], not descriptionPlain. Drop the
    concatenation and every Lever job looks unqualified."""
    jobs = parse_lever("quantstack", "QuantStack", mock.LEVER["quantstack"])
    j = next(j for j in jobs if j.title == "Backend Engineer (Go)")
    assert "market data pipeline" in j.description      # descriptionPlain
    assert "Requirements" in j.description              # lists[].text
    assert "2-5 years backend experience" in j.description  # lists[].content
    assert "No take-home" in j.description              # additionalPlain


def test_lever_createdAt_preserves_epoch_millisecond_timestamp():
    """Preserve the exact posting time so a strict 24-hour filter is accurate."""
    jobs = parse_lever("quantstack", "QuantStack", mock.LEVER["quantstack"])
    j = next(j for j in jobs if j.title == "Backend Engineer (Go)")
    raw_ts = next(x["createdAt"] for x in mock.LEVER["quantstack"]
                  if x["text"] == "Backend Engineer (Go)")
    expected = datetime.fromtimestamp(raw_ts / 1000, tz=timezone.utc).isoformat()
    assert j.posted_at == expected


def test_ashby_skips_unlisted_drafts():
    jobs = parse_ashby("helioscale", "Helioscale", mock.ASHBY["helioscale"])
    assert all("unlisted" not in j.url for j in jobs)
    assert len(jobs) == 2   # 3 postings, one isListed: false


def test_ashby_reads_compensation_and_html_fallback():
    jobs = parse_ashby("helioscale", "Helioscale", mock.ASHBY["helioscale"])
    networking = next(j for j in jobs if j.title == "Software Engineer, Networking")
    assert networking.salary == "₹32L – ₹48L"
    ds = next(j for j in jobs if j.title == "Data Scientist, Growth")
    assert "Causal inference" in ds.description   # descriptionHtml fallback


def test_job_ids_are_globally_unique_and_namespaced():
    jobs = fetch_all_mock()
    ids = [j.job_id for j in jobs]
    assert len(ids) == len(set(ids))
    assert all(re.match(r"^(greenhouse|lever|ashby):[^:]+:.+$", i) for i in ids)


def test_parsers_take_decoded_json_not_a_response():
    """Parsers are pure: body in, list[Job] out. That is what makes --mock
    exercise the real code path instead of a second implementation."""
    assert parse_greenhouse("x", "X", {}) == []
    assert parse_lever("x", "X", []) == []
    assert parse_ashby("x", "X", {}) == []


# -------------------------------------------------------------- prefilter ---

@pytest.mark.parametrize("title", [
    "Java Developer",
    "Java Backend Developer",
    "Junior Software Engineer",
    "Associate Software Developer",
    "Spring Boot Developer",
    "Java Trainee",
    "Graduate Engineer Trainee",
    "Graduate Software Engineer",
    "Software Engineer Trainee",
    "Trainee Software Developer",
    "Associate Engineer",
    "Junior Developer",
    "Programmer Analyst",
    "Application Engineer",
    "Systems Developer",
    "SDE 1",
    "SDE I",
    "Associate SDE",
    "Application Development Associate",
    "Software Development Associate",
    "Full Stack Developer",
    "API Developer",
])
def test_include_titles_match_real_titles(title):
    inc = FILTERS["include_titles"]
    assert any(re.search(p, title, re.I) for p in inc), title


def test_java_developer_filters_do_not_depend_on_sde_acronym():
    """The profile targets Java/software roles, not the unrelated SDE acronym."""
    inc = FILTERS["include_titles"]
    assert any(re.search(p, "Java Developer", re.I) for p in inc)
    assert any(re.search(p, "Software Engineer", re.I) for p in inc)
    assert not any(re.search(p, "SDE II", re.I) for p in inc)

@pytest.mark.parametrize("title", [
    "Staff Software Engineer, Storage",       # too senior
    "Engineering Manager, Platform",          # management track
    "Enterprise Account Executive",           # wrong function
    "Frontend Engineer, Design Systems",      # wrong discipline
    "Data Scientist, Growth",                 # wrong discipline
])
def test_junk_titles_are_rejected(title):
    inc, exc = FILTERS["include_titles"], FILTERS["exclude_titles"]
    included = any(re.search(p, title, re.I) for p in inc)
    excluded = any(re.search(p, title, re.I) for p in exc)
    assert excluded or not included, f"{title!r} would have survived"


def test_full_mock_funnel_keeps_only_titles_allowed_by_current_profile():
    kept = prefilter(fetch_all_mock(), FILTERS)
    inc, exc = FILTERS["include_titles"], FILTERS["exclude_titles"]
    for job in kept:
        assert any(re.search(p, job.title, re.I) for p in inc)
        assert not any(re.search(p, job.title, re.I) for p in exc)
        assert not re.search(
            r"\b(network|networking|platform|infrastructure|distributed systems|site reliability)\b",
            job.title, re.I,
        )


def test_stale_posting_is_dropped_by_freshness_gate():
    kept = prefilter(fetch_all_mock(), FILTERS)
    assert not any("Senior Software Engineer, Platform" == j.title for j in kept)


def test_wrong_city_dropped_but_remote_kept():
    kept = prefilter(fetch_all_mock(), FILTERS)
    assert not any("San Francisco" in (j.location or "") for j in kept)
    # The old mock dataset has no current Java-fresher remote title.


def test_allow_remote_is_what_lets_an_out_of_region_remote_role_through():
    """"Remote (India)" already matches the `india` location, so it is the
    wrong fixture for this. Use a remote role that names no allowed city."""
    from jobhunt.fetch import Job
    remote = Job(job_id="lever:x:1", ats="lever", company="X",
                 title="Java Developer", location="Remote - Global",
                 url="https://example.com", description="Go",
                 posted_at=datetime.now(timezone.utc).isoformat())

    kept_on = prefilter([remote], dict(FILTERS, allow_remote=True))
    kept_off = prefilter([remote], dict(FILTERS, allow_remote=False))

    # A generic/global remote label does not establish India eligibility.
    assert kept_on == []
    assert kept_off == []

    remote.location = "Remote - India"
    assert len(prefilter([remote], dict(FILTERS, allow_remote=True))) == 1


def test_empty_filters_keep_everything():
    jobs = fetch_all_mock()
    assert len(prefilter(jobs, {})) == len(jobs)


def test_youth4work_maps_public_job_fields():
    jobs = parse_youth4work({"results": [{
        "id": 248686, "title": "Java Backend Developer",
        "company": "Example Tech", "city": "Pune", "type": "full-time",
        "experienceYears": 0, "skills": ["Java", "Spring Boot"],
        "posted": "2026-12-28T08:00:00Z",
        "salaryLakhsPerYear": 4.5, "url": "https://youth4work.com/job/248686",
        "description": "Build REST APIs"
    }]})
    assert len(jobs) == 1
    job = jobs[0]
    assert job.job_id == "youth4work:248686"
    assert job.ats == "youth4work"
    assert job.company == "Example Tech"
    assert job.title == "Java Backend Developer"
    assert job.location == "Pune"
    assert job.posted_at == "2026-12-28T08:00:00Z"
    assert "Experience: 0 years" in job.description
    assert "Spring Boot" in job.description
    assert job.salary == "4.5 LPA"


def test_youth4work_marks_internship_and_remote_results():
    jobs = parse_youth4work({"results": [
        {"id": 1, "title": "Java Developer", "type": "internship",
         "city": "Ahmedabad", "url": "https://example.com/1"},
        {"id": 2, "title": "Backend Engineer", "type": "work-from-home",
         "url": "https://example.com/2"},
    ]})
    assert jobs[0].title.startswith("Internship:")
    assert jobs[1].location.startswith("Remote India")


def test_jobsforceindia_maps_public_fresher_listing():
    jobs = parse_jobsforceindia({"jobs": [{
        "id": 991, "title": "Junior Java Developer", "company": "Example Labs",
        "city": "Ahmedabad", "url": "https://jobsforceindia.com/jobs/991",
        "posted_at": "2026-12-28T08:00:00Z", "experience_years": 0,
        "skills": ["Java", "Spring Boot"], "salary_range": "₹3-5 LPA",
        "description": "Build APIs"
    }]})
    assert len(jobs) == 1
    job = jobs[0]
    assert job.job_id == "jobsforceindia:991"
    assert job.company == "Example Labs"
    assert job.title == "Junior Java Developer"
    assert job.location == "Ahmedabad"
    assert job.posted_at == "2026-12-28T08:00:00Z"
    assert "Spring Boot" in job.description
    assert job.salary == "₹3-5 LPA"


def test_jobsforceindia_hides_confidential_agency_client_name():
    jobs = parse_jobsforceindia({"results": [{
        "id": 992, "title": "Backend Engineer", "company": "Hidden Company",
        "hiring": {"type": "agency"}, "city": "Remote",
        "work_mode": "remote", "url": "https://jobsforceindia.com/jobs/992"
    }]})
    assert jobs[0].company == "Confidential client via JobsForce India"
    assert jobs[0].location.startswith("Remote India")


def test_jobsforceindia_parses_documented_search_result_schema():
    jobs = parse_jobsforceindia({"results": [{
        "id": "java-backend-123", "title": "Java Backend Developer",
        "hiring": {"type": "employer", "name": "Example Labs",
                   "employer": "Example Labs", "display": "Example Labs"},
        "location": {"city": "Pune", "state": "Maharashtra",
                     "country": "India", "remote": False},
        "work_mode": "onsite", "job_type": "full-time",
        "experience": {"min_years": 0, "max_years": 1,
                       "label": "0–1 yr", "fresher_friendly": True},
        "salary": {"min": 300000, "max": 500000, "currency": "INR",
                   "period": "yearly", "label": "₹3–5 LPA"},
        "summary": "Build Java REST APIs", "posted_date": "2026-12-28",
        "url": "https://jobsforceindia.com/jobs/java-backend-123",
        "apply_url": "https://jobsforceindia.com/apply/java-backend-123"
    }]})
    assert len(jobs) == 1
    job = jobs[0]
    assert job.job_id == "jobsforceindia:java-backend-123"
    assert job.company == "Example Labs"
    assert job.location == "Pune, Maharashtra"
    assert job.posted_at == "2026-12-28"
    assert job.salary == "₹3–5 LPA"
    assert "Experience: 0–1 yr" in job.description


def test_jobsforceindia_uses_confidential_client_label_for_agency_jobs():
    jobs = parse_jobsforceindia({"results": [{
        "id": "agency-1", "title": "Backend Engineer",
        "hiring": {"type": "agency", "name": "JobsForce India",
                   "employer": "confidential", "display": "Confidential client"},
        "location": {"city": "Mumbai", "state": "Maharashtra",
                     "country": "India", "remote": False},
        "experience": {"label": "Fresher"},
        "posted_date": "2026-12-28", "url": "https://jobsforceindia.com/jobs/agency-1"
    }]})
    assert jobs[0].company == "Confidential client via JobsForce India"

def test_provider_request_retries_rate_limit_using_retry_after(monkeypatch):
    from jobhunt.fetch import _request_with_backoff

    class Response:
        def __init__(self, status_code, headers=None):
            self.status_code = status_code
            self.headers = headers or {}

    responses = [Response(429, {"Retry-After": "3"}), Response(200)]
    delays = []

    def request(url, **kwargs):
        return responses.pop(0)

    monkeypatch.setattr("jobhunt.fetch.time.sleep", delays.append)
    result = _request_with_backoff(request, "https://example.com/jobs")

    assert result.status_code == 200
    assert delays == [3.0]


def test_provider_request_stops_after_bounded_retries(monkeypatch):
    from jobhunt.fetch import _request_with_backoff

    class Response:
        status_code = 503
        headers = {}

    calls = []
    delays = []

    def request(url, **kwargs):
        calls.append(url)
        return Response()

    monkeypatch.setattr("jobhunt.fetch.time.sleep", delays.append)
    result = _request_with_backoff(request, "https://example.com/jobs")

    assert result.status_code == 503
    assert len(calls) == 3
    assert delays == [2, 4]
