"""Regression tests for India-wide job-platform adapters; no network or secrets."""
from __future__ import annotations

from jobhunt import platforms
from jobhunt.fetch import HEALTH, Job
from jobhunt.prefilter import prefilter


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
        "enabled": True, "queries": [f"query-{i}" for i in range(10)],
        "locations": [f"city-{i}" for i in range(10)], "max_requests": 500,
    }
    jobs = platforms.fetch_jooble(config, session=session)
    assert jobs == []
    assert len(session.calls) == 80
    assert all("in.jooble.org/api/test-key" in url for url, _ in session.calls)

def test_platform_search_budget_and_queries_are_configured_for_india():
    import yaml
    from pathlib import Path
    cfg = yaml.safe_load((Path(__file__).resolve().parents[1] / "config.yaml").read_text())
    for name in ("adzuna", "jooble"):
        source = cfg["sources"][name]
        assert source["max_requests"] <= 60
        assert "Ahmedabad" in source["locations"]
        assert "Gandhinagar" in source["locations"]
        assert "India" in source["locations"]
        assert "Java Developer" in source["queries"]
        assert "Spring Boot" in source["queries"]

def test_adzuna_request_budget_is_bounded(monkeypatch):
    monkeypatch.setenv("ADZUNA_APP_ID", "test-id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "test-key")
    HEALTH.clear()

    class Response:
        status_code = 200
        def json(self):
            return {"results": []}

    class Session:
        def __init__(self):
            self.calls = []
        def get(self, url, **kwargs):
            self.calls.append((url, kwargs))
            return Response()

    session = Session()
    config = {
        "enabled": True, "queries": [f"query-{i}" for i in range(10)],
        "locations": [f"city-{i}" for i in range(10)], "max_requests": 500,
    }
    assert platforms.fetch_adzuna(config, session=session) == []
    assert len(session.calls) == 60


def test_aggregator_listings_keep_unverified_employers_manual_review_only():
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    foreign = Job(
        "adzuna:1", "adzuna", "Acme Global", "Java Developer", "Ahmedabad",
        "https://example.com/1", "Java Spring Boot REST APIs", now,
        review_flags=["Aggregator snippet only; verify full employer posting and requirements"],
    )
    indian = Job(
        "jooble:2", "jooble", "Tata Consultancy Services", "Java Developer", "Ahmedabad",
        "https://example.com/2", "Java Spring Boot REST APIs", now,
        review_flags=["Aggregator snippet only; verify full employer posting and requirements"],
    )
    cfg = {
        "include_titles": [r"\bjava\b.*\bdeveloper\b"],
        "exclude_titles": [], "locations": ["ahmedabad"],
        "india_employers": ["Tata Consultancy Services"],
        "require_java_backend_relevance": True, "max_age_days": 7,
    }
    kept = prefilter([foreign, indian], cfg)
    assert [job.job_id for job in kept] == ["adzuna:1", "jooble:2"]
    assert any("not verified on the India-headquartered allowlist" in flag for flag in kept[0].review_flags)
    assert any("Aggregator snippet only" in flag for flag in kept[0].review_flags)
    assert any("Aggregator snippet only" in flag for flag in kept[1].review_flags)

def test_adzuna_stops_searching_after_rate_limit(monkeypatch):
    monkeypatch.setenv("ADZUNA_APP_ID", "test-id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "test-key")
    HEALTH.clear()

    class Response:
        status_code = 429

    class Session:
        calls = 0
        def get(self, *args, **kwargs):
            self.calls += 1
            return Response()

    session = Session()
    config = {"enabled": True, "queries": ["Java", "Spring Boot"],
              "locations": ["Ahmedabad", "Pune"]}
    assert platforms.fetch_adzuna(config, session=session) == []
    assert session.calls == 1
    assert HEALTH["adzuna"][0] == "rate_limited"


def test_jooble_stops_searching_after_quota_error(monkeypatch):
    monkeypatch.setenv("JOOBLE_IN_API_KEY", "test-key")
    HEALTH.clear()

    class Response:
        status_code = 429

    class Session:
        calls = 0
        def post(self, *args, **kwargs):
            self.calls += 1
            return Response()

    session = Session()
    config = {"enabled": True, "queries": ["Java", "Spring Boot"],
              "locations": ["Ahmedabad", "Pune"]}
    assert platforms.fetch_jooble(config, session=session) == []
    assert session.calls == 1
    assert HEALTH["jooble"][0] == "rate_limited"

def test_source_health_can_recover_from_disabled_state():
    from jobhunt.fetch import record_health
    HEALTH.clear()
    HEALTH["adzuna"] = ("disabled", "missing credentials")
    record_health("adzuna", "ok", "connected")
    assert HEALTH["adzuna"] == ("ok", "connected")


def test_youth4work_searches_are_bounded_paced_and_request_fresher_filter(monkeypatch):
    from jobhunt import fetch as fetch_mod

    monkeypatch.setattr(fetch_mod.time, "sleep", lambda _seconds: None)
    calls = []

    class Response:
        status_code = 200
        def json(self):
            return {"results": []}

    class Session:
        def post(self, url, **kwargs):
            calls.append((url, kwargs))
            return Response()

    jobs = fetch_mod.fetch_youth4work(
        cities=["Ahmedabad", "Gandhinagar"],
        queries=["Java Developer", "Spring Boot"],
        include_remote=True,
        session=Session(),
        max_requests=2,
        request_interval=1.05,
        experience=0,
    )
    assert jobs == []
    assert len(calls) == 2
    assert [call[1]["json"]["city"] for call in calls] == [
        "Ahmedabad", "Ahmedabad"
    ]
    assert [call[1]["json"]["query"] for call in calls] == [
        "Java Developer", "Spring Boot"
    ]
    assert all(call[1]["json"]["experience"] == 0 for call in calls)
    assert all(call[1]["json"]["type"] == "full-time" for call in calls)


def test_youth4work_query_provenance_is_preserved_on_fetched_jobs(monkeypatch):
    from jobhunt import fetch as fetch_mod

    monkeypatch.setattr(fetch_mod.time, "sleep", lambda _seconds: None)

    class Response:
        status_code = 200
        def json(self):
            return {"results": [{
                "id": 765432, "title": "Java Backend Developer",
                "company": "Example India", "city": "Ahmedabad",
                "experienceYears": 0, "skills": ["Java", "Spring Boot"],
                "posted": "2027-01-01", "url": "https://example.in/jobs/765432",
                "description": "Build Java Spring Boot REST APIs",
            }]}

    class Session:
        def post(self, url, **kwargs):
            return Response()

    jobs = fetch_mod.fetch_youth4work(
        cities=["Ahmedabad"], queries=["Java Developer"],
        include_remote=False, session=Session(), max_requests=1,
    )
    assert len(jobs) == 1
    assert jobs[0].source_query == "Java Developer"


def test_youth4work_searches_are_bounded_and_request_fresher_filter(monkeypatch):
    from jobhunt import fetch as fetch_mod

    monkeypatch.setattr(fetch_mod.time, "sleep", lambda _seconds: None)
    calls = []

    class Response:
        status_code = 200
        def json(self):
            return {"results": []}

    class Session:
        def post(self, url, **kwargs):
            calls.append((url, kwargs))
            return Response()

    jobs = fetch_mod.fetch_youth4work(
        cities=["Ahmedabad", "Gandhinagar"],
        queries=["Java Developer", "Spring Boot"],
        include_remote=True,
        session=Session(),
        max_requests=2,
        request_interval=1.05,
        experience=0,
    )
    assert jobs == []
    assert len(calls) == 2
    assert [call[1]["json"]["city"] for call in calls] == [
        "Ahmedabad", "Ahmedabad"
    ]
    assert [call[1]["json"]["query"] for call in calls] == [
        "Java Developer", "Spring Boot"
    ]
    assert all(call[1]["json"]["experience"] == 0 for call in calls)
    assert all(call[1]["json"]["type"] == "full-time" for call in calls)


def test_youth4work_query_provenance_is_preserved_on_fetched_jobs(monkeypatch):
    from jobhunt import fetch as fetch_mod

    monkeypatch.setattr(fetch_mod.time, "sleep", lambda _seconds: None)

    class Response:
        status_code = 200
        def json(self):
            return {"results": [{
                "id": 765432, "title": "Java Backend Developer",
                "company": "Example India", "city": "Ahmedabad",
                "experienceYears": 0, "skills": ["Java", "Spring Boot"],
                "posted": "2027-01-01", "url": "https://example.in/jobs/765432",
                "description": "Build Java Spring Boot REST APIs",
            }]}

    class Session:
        def post(self, url, **kwargs):
            return Response()

    jobs = fetch_mod.fetch_youth4work(
        cities=["Ahmedabad"], queries=["Java Developer"],
        include_remote=False, session=Session(), max_requests=1,
    )
    assert len(jobs) == 1
    assert jobs[0].source_query == "Java Developer"
