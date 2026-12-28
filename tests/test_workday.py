from __future__ import annotations

import pytest

from jobhunt.workday import _board_parts, parse_workday


BOARD = "https://shell.wd3.myworkdayjobs.com/en-US/ShellCareers"


def test_workday_board_parts_extract_tenant_shard_and_site():
    assert _board_parts(BOARD) == ("shell", "wd3", "ShellCareers")


def test_workday_board_parts_reject_non_workday_url():
    with pytest.raises(ValueError):
        _board_parts("https://careers.example.com/jobs")


def test_parse_workday_maps_detail_fields_and_canonical_url():
    row = {
        "title": "Associate Software Engineer",
        "externalPath": "/job/Bangalore-India/Associate-Software-Engineer_R211866",
        "locationsText": "Bangalore",
        "bulletFields": ["R211866"],
    }
    detail = {
        "jobPostingInfo": {
            "title": "Associate Software Engineer",
            "jobReqId": "R211866",
            "jobDescription": "<p>Build and maintain Java applications.</p>",
            "location": {"descriptor": "Bangalore RMZ-ECO WORLD"},
            "additionalLocations": [{"descriptor": "Chennai"}],
            "country": {"descriptor": "India"},
            "startDate": "2026-12-24",
            "externalUrl": "https://shell.wd3.myworkdayjobs.com/ShellCareers/job/Bangalore-India/Associate-Software-Engineer_R211866",
        }
    }

    job = parse_workday(BOARD, "Shell", row, detail)

    assert job.job_id == "workday:shell:R211866"
    assert job.ats == "workday"
    assert job.company == "Shell"
    assert job.title == "Associate Software Engineer"
    assert "Bangalore" in job.location
    assert "Chennai" in job.location
    assert "India" in job.location
    assert job.posted_at == "2026-12-24T00:00:00+00:00"
    assert job.url.endswith("Associate-Software-Engineer_R211866")
    assert "Java applications" in job.description
