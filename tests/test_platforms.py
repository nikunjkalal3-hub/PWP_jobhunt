"""Regression tests for India-wide job-platform adapters; no network or secrets."""
from __future__ import annotations

from jobhunt import platforms
from jobhunt.fetch import HEALTH


def test_parse_adzuna_preserves_employer_and_application_url():
    jobs = platforms.parse_adzuna({"results": [{
        "id": 123, "title": "Java Backend Developer",
        "company": {"display_name": "Example India Pvt Ltd"},
        "location": {"display_name": "Ahmedabad, Gujarat"},
        "redirect_url": "https://www.adzuna.in/details/123",
        "description": "Build Java and Spring Boot REST APIs.",
        "created": "2027-01-01T08:00:00Z",
        "salary_min": 300000, "salary_max": 500000,
    }]})
    assert len(jobs) == 1
    job = jobs[0]
    assert job.job_id == "adzuna:123"
    assert job.ats == "adzuna"
    assert job.company == "Example India Pvt Ltd"
    assert job.location == "Ahmedabad, Gujarat"
    assert job.url == "https://www.adzuna.in/details/123"
    assert job.posted_at == "2027-01-01T08:00:00Z"
    assert job.salary == "300000-500000 INR"


def test_parse_jooble_preserves_platform_employer_and_listing_url():
    jobs = platforms.parse_jooble({"totalCount": 1, "jobs": [{
        "id": 987, "title": "Spring Boot Developer",
        "company": "Example Technologies", "location": "Pune",
        "snippet": "Develop Java REST APIs using Spring Boot.",
        "link": "https://in.jooble.org/jdp/987",
        "updated": "2027-01-01T07:00:00Z", "salary": "₹4-6 LPA",
    }]})
    assert len(jobs) == 1
    job = jobs[0]
    assert job.job_id == "jooble:987"
    assert job.ats == "jooble"
    assert job.company == "Example Technologies"
    assert job.url == "https://in.jooble.org/jdp/987"
    assert job.posted_at == "2027-01-01T07:00:00Z"
    assert job.salary == "₹4-6 LPA"


def test_platform_parsers_ignore_malformed_rows():
    assert platforms.parse_adzuna({"results": [None, {}, {"title": "missing id"}]}) == []
    assert platforms.parse_jooble({"jobs": [None, {}, {"title": "missing id"}]}) == []


def test_adzuna_reports_missing_credentials(monkeypatch):
    monkeypatch.delenv("ADZUNA_APP_ID", raising=False)
    monkeypatch.delenv("ADZUNA_APP_KEY", raising=False)
    HEALTH.clear()
    assert platforms.fetch_adzuna({"enabled": True}) == []
    assert HEALTH["adzuna"] == (
        "disabled", "missing ADZUNA_APP_ID or ADZUNA_APP_KEY secret"
    )


def test_jooble_reports_missing_credentials(monkeypatch):
    monkeypatch.delenv("JOOBLE_IN_API_KEY", raising=False)
    HEALTH.clear()
    assert platforms.fetch_jooble({"enabled": True}) == []
    assert HEALTH["jooble"] == (
        "disabled", "missing JOOBLE_IN_API_KEY secret"
    )


def test_jooble_request_budget_never_exceeds_documented_free_tier(monkeypatch):
    monkeypatch.setenv("JOOBLE_IN_API_KEY", "test-key")
    HEALTH.clear()

    class Response:
        status_code = 200
        def json(self):
            return {"jobs": []}

    class Session:
        def __init__(self):
            self.calls = []
        def post(self, url, **kwargs):
            self.calls.append((url, kwargs))
            return Response()

    session = Session()
    monkeypatch.setattr(platforms, "requests", session)
    config = {
        "enabled": True, "queries": ["Java", "Spring Boot"],
        "locations": ["Ahmedabad", "Pune"], "max_requests": 500,
    }
    jobs = platforms.fetch_jooble(config, session=session)
    assert jobs == []
    assert len(session.calls) == 4
    assert all("in.jooble.org/api/test-key" in url for url, _ in session.calls)

def test_platform_search_budget_and_queries_are_configured_for_india():
    import yaml
    from pathlib import Path
    cfg = yaml.safe_load((Path(__file__).resolve().parents[1] / "config.yaml").read_text())
    for name in ("adzuna", "jooble"):
        source = cfg["sources"][name]
        assert source["enabled"] is True
        assert source["max_requests"] <= 60
        assert "Ahmedabad" in source["locations"]
        assert "Gandhinagar" in source["locations"]
        assert "India" in source["locations"]
        assert "Java Developer" in source["queries"]
        assert "Spring Boot" in source["queries"]
