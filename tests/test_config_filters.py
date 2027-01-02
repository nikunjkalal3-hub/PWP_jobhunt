"""Regression tests for the personal Java-fresher job filters."""
from datetime import datetime, timezone
from pathlib import Path

import yaml

from jobhunt.fetch import Job
from jobhunt.prefilter import prefilter


def _job(title: str, location: str = "Ahmedabad", description: str = "",
         posted_at: str | None = None) -> Job:
    return Job(
        job_id=f"{title}:{location}", ats="test", company="Example", title=title,
        location=location, url="https://example.com", description=description,
        posted_at=posted_at or datetime.now(timezone.utc).isoformat(),
    )


def _filters():
    return yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))["filters"]


def test_unverified_employer_is_manual_review_not_auto_approved_or_silently_dropped():
    cfg = _filters()
    unknown = _job(
        "Java Backend Developer",
        description="Java Spring Boot REST APIs and backend services. Freshers welcome; 0 years experience.",
    )
    unknown.ats = "adzuna"
    unknown.company = "Acme Global"
    indian = _job(
        "Java Backend Developer",
        description="Java Spring Boot REST APIs and backend services. Freshers welcome; 0 years experience.",
    )
    indian.ats = "adzuna"
    indian.company = "Razorpay Private Limited"
    kept = prefilter([unknown, indian], cfg)
    assert kept == [unknown, indian]
    assert any("not verified on the India-headquartered allowlist" in flag for flag in unknown.review_flags)
    assert not unknown.review_flags == []
    assert indian.review_flags == []


def test_stale_unknown_employer_is_rejected_for_age_before_employer_review():
    from datetime import timedelta
    cfg = dict(_filters(), max_age_days=7, review_age_days=30)
    old = _job(
        "Java Backend Developer",
        description="Java Spring Boot REST APIs and backend services. Freshers welcome; 0 years experience.",
        posted_at=(datetime.now(timezone.utc) - timedelta(days=45)).isoformat(),
    )
    old.ats = "adzuna"
    old.company = "Unknown Employer"
    assert prefilter([old], cfg) == []


def test_every_kept_candidate_is_written_to_filter_audit(tmp_path):
    import csv
    cfg = dict(_filters(), audit_file=str(tmp_path / "filter_audit.csv"))
    jobs = [
        _job("Associate Analyst", description="Develop Java Spring Boot REST APIs and backend services."),
        _job("Java Backend Developer", description="Java Spring Boot REST APIs and backend services."),
    ]
    assert prefilter(jobs, cfg) == jobs
    with (tmp_path / "filter_audit.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert {row["job_id"] for row in rows} == {job.job_id for job in jobs}


def test_config_keeps_target_java_and_software_roles():
    cfg = _filters()
    titles = [
        "Java Developer", "Java Backend Developer", "Junior Software Engineer",
        "Associate Software Developer", "Spring Boot Developer", "Java Trainee",
        "Backend Engineer", "Junior Backend Engineer", "Back-end Engineer",
        "Software Development Engineer", "Software Development Engineer I",
        "Backend/API Engineer",
    ]
    kept = prefilter([_job(title, description="Java Spring Boot REST APIs and backend services") for title in titles], cfg)
    assert [job.title for job in kept] == titles


def test_config_rejects_unrelated_and_senior_roles():
    cfg = _filters()
    titles = [
        "Senior Java Developer", "Site Reliability Engineer", "Platform Engineer",
        "Network Software Engineer", "C++ Systems Engineer",
    ]
    assert prefilter([_job(title) for title in titles], cfg) == []


def test_config_keeps_only_configured_cities_or_remote():
    cfg = _filters()
    jobs = [
        _job("Java Developer", "Ahmedabad, Gujarat"),
        _job("Java Developer", "Mumbai, Maharashtra"),
        _job("Java Developer", "Bengaluru, Karnataka"),
        _job("Java Developer", "Noida, Uttar Pradesh"),
        _job("Java Developer", "Gurugram, Haryana"),
        _job("Java Developer", "Lucknow, Uttar Pradesh"),
        _job("Java Developer", "Jaipur, Rajasthan"),
        _job("Java Developer", "Chennai, Tamil Nadu"),
        _job("Java Developer", "Surat, Gujarat"),
        _job("Java Developer", "Rajkot, Gujarat"),
        _job("Java Developer", "Remote - India"),
    ]
    kept = prefilter(jobs, cfg)
    assert [job.location for job in kept] == [
        "Ahmedabad, Gujarat", "Mumbai, Maharashtra", "Bengaluru, Karnataka",
        "Noida, Uttar Pradesh", "Gurugram, Haryana", "Lucknow, Uttar Pradesh",
        "Jaipur, Rajasthan", "Remote - India"
    ]


def test_paid_internships_in_all_target_cities_and_remote_india_pass():
    cfg = _filters()
    jobs = [
        _job("Java Developer Intern", "Ahmedabad, Gujarat", "Paid internship with stipend"),
        _job("Java Developer Intern", "Gandhinagar, Gujarat", "₹10,000 monthly stipend"),
        _job("Java Developer Intern", "Ahmedabad, Gujarat", "Unpaid internship"),
        _job("Java Developer Intern", "Mumbai, Maharashtra", "Paid internship with stipend"),
        _job("Java Developer Intern", "Remote India", "Paid internship with stipend"),
        _job("Java Developer Intern", "Remote - US", "Paid internship with stipend"),
    ]
    kept = prefilter(jobs, cfg)
    assert [job.location for job in kept] == [
        "Ahmedabad, Gujarat", "Gandhinagar, Gujarat",
        "Mumbai, Maharashtra", "Remote India"
    ]


def test_unknown_posting_dates_are_retained_for_manual_review():
    cfg = dict(_filters(), require_posted_date=False)
    unknown = _job("Java Developer", description="Java Spring Boot backend REST APIs")
    unknown.posted_at = None
    assert prefilter([unknown], cfg) == [unknown]
    assert any("Publication date unknown" in flag for flag in unknown.review_flags)
    from jobhunt.matching import score_job
    score_job(unknown, {"core_skills": ["Java", "Spring Boot"]})
    assert unknown.match_breakdown["eligibility_status"] == "needs_review"



def test_location_is_not_inferred_from_job_title():
    job = _job("Noida Java Developer", "Remote - US")
    assert prefilter([job], _filters()) == []



def test_generic_india_location_is_not_assumed_to_be_a_target_city():
    cfg = _filters()
    india = _job("Java Developer", "India")
    remote_india = _job("Java Developer", "Remote - India")
    unrelated = _job("Java Developer", "Indianapolis, USA")
    kept = prefilter([india, remote_india, unrelated], cfg)
    assert kept == [remote_india]


def test_only_requested_indian_markets_are_configured():
    config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    expected = {
        "Ahmedabad", "Gandhinagar", "Delhi", "Gurgaon", "Noida",
        "Mumbai", "Pune", "Bengaluru", "Hyderabad", "Lucknow", "Jaipur",
    }
    assert set(config["sources"]["youth4work"]["cities"]) == expected


def test_discovery_queries_cover_java_and_broader_entry_level_titles():
    config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    queries = {q.lower() for q in config["sources"]["youth4work"]["queries"]}
    assert queries == {
        "java developer", "spring boot", "backend developer", "software developer",
    }
    youth = config["sources"]["youth4work"]
    assert youth["experience"] == 0
    assert youth["max_requests"] == 60
    assert youth["request_interval_seconds"] >= 1.0
    # Full-time (11 cities x 4 queries), remote (4), and one fresher
    # internship query per target city (11) fit within the 60-call cap.
    planned = (
        len(youth["cities"]) * len(queries)
        + len(queries)
        + len(youth["internship_cities"]) * len(youth["internship_queries"])
    )
    assert planned <= youth["max_requests"]


def test_verified_indian_employers_from_youth4work_can_reach_manual_review():
    cfg = _filters()
    names = [
        "Input Zero Technologies Pvt Ltd",
        "MAVEN TECHNOSOFT Pvt Ltd",
        "Voxvalley Technologies Pvt Ltd",
        "CODILAR",
        "Equal efforts",
        "Synoverge Technologies",
        "GoSuper Edtech",
    ]
    jobs = []
    for name in names:
        job = _job(
            "Java Backend Developer", "Ahmedabad",
            "Java Spring Boot REST APIs and backend services.",
        )
        job.ats = "youth4work"
        job.company = name
        jobs.append(job)

    kept = prefilter(jobs, cfg)
    assert kept == jobs
    assert all(any("Experience requirement not stated" in flag for flag in job.review_flags)
               for job in kept)


def test_unlisted_employers_from_mixed_portals_are_review_only():
    cfg = _filters()
    jobs = []
    for name in ("InMobi", "Glance", "Drivetrain", "Sigmoid", "Cars24", "Hevo Data"):
        job = _job(
            "Java Backend Developer",
            description="Java Spring Boot REST APIs and backend services. Freshers welcome; 0 years experience.",
        )
        job.ats = "youth4work"
        job.company = name
        jobs.append(job)
    kept = prefilter(jobs, cfg)
    assert kept == jobs
    assert all(any("not verified on the India-headquartered allowlist" in flag for flag in job.review_flags)
               for job in kept)


def test_low_quality_confidential_client_feed_is_disabled():
    config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    assert config["sources"]["jobsforceindia"]["enabled"] is False


def test_phonepe_smartrecruiters_slug_uses_public_board_identifier_and_paytm_board_is_configured():
    config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    companies = yaml.safe_load(Path("companies.yaml").read_text(encoding="utf-8"))
    assert config["sources"]["smartrecruiters"]["companies"] == [
        {"slug": "PhonePeLimited", "name": "PhonePe"}
    ]
    configured_boards = {
        (row["ats"], row["slug"], row["name"])
        for row in companies["companies"] + companies.get("candidate_companies", [])
    }
    assert {
        ("lever", "paytm", "Paytm"),
        ("lever", "cred", "CRED"),
        ("lever", "fampay", "Fam"),
        ("greenhouse", "groww", "Groww"),
    } <= configured_boards
    platforms = {row["name"] for row in companies["india_job_platforms"]}
    assert {"JobHuntt", "CareersAt.Tech"} <= platforms


def test_generic_graduate_title_requires_technical_description():
    cfg = _filters()
    technical = _job(
        "Associate Analyst", "Pune, India",
        "Develop Java and Spring Boot services, REST APIs and backend applications."
    )
    unrelated = _job("Associate Analyst", "Pune, India", "Finance operations and reporting.")
    assert prefilter([technical, unrelated], cfg) == [technical]


def test_freshness_gate_keeps_older_roles_for_manual_review_only():
    from datetime import timedelta

    cfg = dict(_filters(), primary_age_days=1, max_age_days=7, review_age_days=30)
    now = datetime.now(timezone.utc)
    fresh = _job("Java Developer", posted_at=(now - timedelta(hours=8)).isoformat())
    recent = _job("Java Developer", posted_at=(now - timedelta(days=3)).isoformat())
    stale = _job("Java Developer", description="Java Spring Boot backend REST APIs",
                 posted_at=(now - timedelta(days=8)).isoformat())
    too_old = _job("Java Developer", posted_at=(now - timedelta(days=31)).isoformat())

    kept = prefilter([fresh, recent, stale, too_old], cfg)
    assert kept == [fresh, recent, stale]
    assert fresh.freshness_bucket == "last_24_hours"
    assert recent.freshness_bucket == "last_7_days"
    assert stale.freshness_bucket == "stale_review"
    assert any("verify the vacancy is still open" in flag for flag in stale.review_flags)
    from jobhunt.matching import score_job
    score_job(stale, {"core_skills": ["Java", "Spring Boot", "REST APIs"]})
    assert stale.match_breakdown["eligibility_status"] == "needs_review"
    assert not stale.match_breakdown["hard_disqualifier"]
    assert too_old not in kept


def test_digest_separates_fresh_and_recent_sections():
    from jobhunt.digest import build

    fresh = _job("Java Developer")
    recent = _job("Backend Engineer")
    fresh.freshness_bucket = "last_24_hours"
    recent.freshness_bucket = "last_7_days"
    _, document = build([fresh, recent], scanned=10, candidates=2, stats={})

    assert "New in the last 24 hours (1)" in document
    assert "Recent opportunities" in document
    assert "Posted in last 24 hours" in document
    assert "Posted 2–7 days ago" in document



def test_positive_experience_requirements_are_rejected_even_when_preferred():
    cfg = _filters()
    jobs = [
        _job("Java Developer", description="Requires 2 years of Java experience."),
        _job("Java Developer", description="Experience: 1 year preferred."),
        _job("Java Developer", description="0-1 years of experience accepted."),
        _job("Java Developer", description="Minimum 3 years of professional experience."),
        _job("Java Developer", description="Freshers welcome; 0 years of experience."),
        _job("Java Developer", description="Build Java Spring Boot REST APIs."),
    ]
    kept = prefilter(jobs, cfg)
    assert kept == jobs[-2:]


def test_generic_cloud_and_non_java_full_stack_roles_are_rejected():
    cfg = _filters()
    jobs = [
        _job("Cloud Software Engineer", description="SQL, cloud operations and monitoring."),
        _job("Full Stack Developer", description="React, Node.js, JavaScript and MongoDB."),
        _job("Associate Technical Services Engineer, Cloud",
             description="Java and SQL troubleshooting for cloud customers."),
        _job("Associate SDE", description="Build Java services and REST APIs."),
        _job("Software Engineer", description="Develop Spring Boot microservices and REST APIs."),
        _job("Java Developer", description="Maintain Java applications."),
        _job("Backend Engineer", description="Java, SQL and application development."),
    ]
    kept = prefilter(jobs, cfg)
    assert kept == jobs[-4:]


def test_prior_experience_required_without_year_count_is_rejected():
    cfg = _filters()
    job = _job("Java Developer", description="Prior professional experience is required.")
    assert prefilter([job], cfg) == []


def test_broad_developer_and_engineer_titles_still_require_java_backend_evidence():
    cfg = _filters()
    relevant = [
        _job("Product Engineer", description="Build Java Spring Boot backend services and REST APIs."),
        _job("Developer", description="Develop Java backend applications using Hibernate and PostgreSQL."),
        _job("Software Engineer", description="Build Java Spring Boot microservices."),
    ]
    unrelated = [
        _job("Data Engineer", description="Build Python ETL pipelines and dashboards."),
        _job("QA Engineer", description="Manual testing of web applications."),
        _job("Sales Engineer", description="Customer demos, sales support and account growth."),
    ]
    assert prefilter(relevant + unrelated, cfg) == relevant


def test_filter_audit_records_rejection_reason_and_kept_jobs(tmp_path):
    cfg = dict(_filters(), audit_file=str(tmp_path / "audit.csv"))
    fresh = _job("Java Backend Developer", "Ahmedabad",
                 "Spring Boot, REST APIs and backend services.")
    exp_rejected = _job("Junior Java Developer", "Ahmedabad",
                        "Requires 2 years of Java backend experience.")
    unrelated = _job("Account Executive", "Ahmedabad", "Sales and customer growth.")
    boilerplate_only = _job(
        "Account Executive", "Ahmedabad",
        "Our associates collaborate with teams across the company."
    )
    kept = prefilter([fresh, exp_rejected, unrelated, boilerplate_only], cfg)
    assert kept == [fresh]
    import csv
    with (tmp_path / "audit.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    decisions = {(row["title"], row["decision"], row["stage"]) for row in rows}
    assert ("Java Backend Developer", "review", "prefilter") in decisions
    assert ("Junior Java Developer", "rejected", "experience") in decisions
    assert ("Account Executive", "rejected", "title") in decisions
    assert len(rows) == 4


def test_explicitly_unpaid_full_time_and_internship_roles_are_rejected():
    cfg = _filters()
    jobs = [
        _job("Java Developer", "Ahmedabad", "This is an unpaid position."),
        _job("Java Developer Intern", "Ahmedabad", "Unpaid internship opportunity."),
        _job("Java Developer", "Ahmedabad", "Build paid Java backend services."),
    ]
    assert prefilter(jobs, cfg) == [jobs[-1]]


def test_remote_india_paid_internships_are_discovered_in_source_config():
    config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    expected = {"Ahmedabad", "Gandhinagar", "Delhi", "Gurgaon", "Noida",
                "Mumbai", "Pune", "Bengaluru", "Hyderabad", "Lucknow", "Jaipur"}
    assert set(config["sources"]["youth4work"]["internship_cities"]) == expected
    assert set(config["filters"]["internship_locations"]) >= {x.lower() for x in expected}


def test_requested_junior_titles_are_discovered_without_weakening_java_backend_gate():
    cfg = _filters()
    titles = [
        "Junior Developer", "Associate Software Engineer",
        "Graduate Engineer Trainee", "Software Developer",
        "Java Developer", "Backend Developer",
    ]
    jobs = [_job(title, description="Develop Java Spring Boot backend services and REST APIs.")
            for title in titles]
    assert [job.title for job in prefilter(jobs, cfg)] == titles


def test_qa_backend_roles_are_manual_review_and_not_primary_java_recommendations():
    cfg = _filters()
    qa = _job("QA Engineer - Backend Automation",
              description="Test Java Spring Boot backend services and REST APIs.")
    kept = prefilter([qa], cfg)
    assert kept == [qa]
    assert any("Adjacent QA/testing role" in flag for flag in qa.review_flags)


def test_non_java_general_software_role_does_not_enter_java_backend_track():
    cfg = _filters()
    general = _job("Software Developer", description="Build React and Node.js web applications.")
    assert prefilter([general], cfg) == []
