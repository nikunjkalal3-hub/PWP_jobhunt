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


def test_smartrecruiters_keeps_14_day_postings_for_shared_manual_review_window():
    from datetime import datetime, timedelta, timezone

    from jobhunt.smartrecruiters import fetch_smartrecruiters

    released = (datetime.now(timezone.utc) - timedelta(days=14)).isoformat()
    row = {
        "id": "freshness-window-14d",
        "name": "Java Backend Developer",
        "releasedDate": released,
        "location": {
            "city": "Bengaluru", "region": "Karnataka",
            "country": "IN", "remote": False,
        },
    }
    detail = {
        "id": row["id"],
        "company": {"name": "PhonePe"},
        "applyUrl": "https://jobs.smartrecruiters.com/PHONEPELIMITED/freshness-window-14d",
        "jobAd": {"sections": {
            "jobDescription": {"text": "Build Java backend services."},
            "qualifications": {"text": "Spring Boot and SQL."},
        }},
    }

    class Response:
        status_code = 200

        def __init__(self, payload):
            self.payload = payload

        def json(self):
            return self.payload

    class Session:
        def __init__(self):
            self.urls = []

        def get(self, url, params=None, **kwargs):
            self.urls.append(url)
            if url.endswith("/postings"):
                return Response({"content": [row], "totalFound": 1, "limit": 100})
            return Response(detail)

    session = Session()
    jobs = fetch_smartrecruiters(
        [{"slug": "PhonePeLimited", "name": "PhonePe"}],
        session=session,
    )

    assert session.urls[0].endswith("/companies/PhonePeLimited/postings")
    assert len(jobs) == 1
    assert jobs[0].title == "Java Backend Developer"
    assert jobs[0].posted_at == released
