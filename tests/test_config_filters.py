"""Regression tests for the personal Java-fresher job filters."""
from pathlib import Path

import yaml

from jobhunt.fetch import Job
from jobhunt.prefilter import prefilter


def _job(title: str, location: str = "Ahmedabad") -> Job:
    return Job(
        job_id=title, ats="test", company="Example", title=title,
        location=location, url="https://example.com", description="",
    )


def test_config_keeps_target_java_and_software_roles():
    cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))["filters"]
    titles = [
        "Java Developer",
        "Java Backend Developer",
        "Junior Software Engineer",
        "Associate Software Developer",
        "Spring Boot Developer",
        "Java Trainee",
    ]
    kept = prefilter([_job(title) for title in titles], cfg)
    assert [job.title for job in kept] == titles


def test_config_rejects_unrelated_and_senior_roles():
    cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))["filters"]
    titles = [
        "Senior Java Developer",
        "Site Reliability Engineer",
        "Platform Engineer",
        "Network Software Engineer",
        "C++ Systems Engineer",
    ]
    assert prefilter([_job(title) for title in titles], cfg) == []


def test_config_keeps_only_configured_gujarat_and_target_cities_or_remote():
    cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))["filters"]
    jobs = [
        _job("Java Developer", "Ahmedabad, Gujarat"),
        _job("Java Developer", "Mumbai, Maharashtra"),
        _job("Java Developer", "Bengaluru, Karnataka"),
        _job("Java Developer", "Remote - India"),
    ]
    kept = prefilter(jobs, cfg)
    assert [job.location for job in kept] == [
        "Ahmedabad, Gujarat", "Mumbai, Maharashtra", "Remote - India"
    ]
