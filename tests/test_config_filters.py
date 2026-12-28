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


def test_config_keeps_target_java_and_software_roles():
    cfg = _filters()
    titles = [
        "Java Developer", "Java Backend Developer", "Junior Software Engineer",
        "Associate Software Developer", "Spring Boot Developer", "Java Trainee",
        "Backend Engineer", "Junior Backend Engineer", "Back-end Engineer",
        "Software Development Engineer", "Software Development Engineer I",
        "Backend/API Engineer", "Backend - Platform Engineer",
    ]
    kept = prefilter([_job(title) for title in titles], cfg)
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
        "Jaipur, Rajasthan", "Chennai, Tamil Nadu", "Remote - India"
    ]


def test_only_paid_internships_in_ahmedabad_or_gandhinagar_pass():
    cfg = _filters()
    jobs = [
        _job("Java Developer Intern", "Ahmedabad, Gujarat", "Paid internship with stipend"),
        _job("Java Developer Intern", "Gandhinagar, Gujarat", "₹10,000 monthly stipend"),
        _job("Java Developer Intern", "Ahmedabad, Gujarat", "Unpaid internship"),
        _job("Java Developer Intern", "Mumbai, Maharashtra", "Paid internship with stipend"),
    ]
    kept = prefilter(jobs, cfg)
    assert [job.location for job in kept] == [
        "Ahmedabad, Gujarat", "Gandhinagar, Gujarat"
    ]


def test_unknown_posting_dates_are_rejected():
    cfg = _filters()
    unknown = _job("Java Developer", posted_at=None)
    unknown.posted_at = None
    assert prefilter([unknown], cfg) == []



def test_location_is_not_inferred_from_job_title():
    job = _job("Noida Java Developer", "Remote - US")
    assert prefilter([job], _filters()) == []
