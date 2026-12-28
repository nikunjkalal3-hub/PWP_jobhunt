from jobhunt.smartrecruiters import parse_smartrecruiters


def test_smartrecruiters_parses_public_posting_details():
    row = {
        "id": "12345",
        "name": "Java Backend Developer",
        "releasedDate": "2026-12-28T08:00:00.000Z",
        "location": {
            "city": "Bengaluru", "region": "Karnataka",
            "country": "IN", "remote": False,
        },
        "jobAdUrl": "https://jobs.smartrecruiters.com/continental/12345-java-backend-developer",
    }
    detail = {
        "id": "12345",
        "company": {"identifier": "continental", "name": "Continental"},
        "applyUrl": "https://jobs.smartrecruiters.com/continental/12345",
        "jobAd": {"sections": {
            "jobDescription": {"text": "<p>Build Java REST APIs.</p>"},
            "qualifications": {"text": "<p>Spring Boot and SQL.</p>"},
            "additionalInformation": {"text": "Full time"},
        }},
    }
    job = parse_smartrecruiters("continental", "Continental", row, detail)
    assert job.job_id == "smartrecruiters:continental:12345"
    assert job.ats == "smartrecruiters"
    assert job.company == "Continental"
    assert job.title == "Java Backend Developer"
    assert "Bengaluru" in job.location
    assert job.posted_at == "2026-12-28T08:00:00.000Z"
    assert "Build Java REST APIs." in job.description
    assert "Spring Boot and SQL." in job.description
    assert job.url.startswith("https://jobs.smartrecruiters.com/")
