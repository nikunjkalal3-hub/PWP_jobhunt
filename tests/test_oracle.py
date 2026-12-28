from jobhunt.oracle import parse_oracle


BOARD = {"name": "ACI Worldwide", "host": "ebwg.fa.us2.oraclecloud.com", "site": "CX"}


def test_parse_oracle_maps_search_envelope_and_canonical_url():
    body = {"items": [{"TotalJobsCount": 1, "requisitionList": [{
        "Id": "20224", "Title": "Associate Software Engineer",
        "PostedDate": "2026-12-28", "PrimaryLocation": "Hyderabad, India",
        "PrimaryLocationCountry": "IN",
        "ShortDescriptionStr": "<p>Java and Spring Boot development.</p>",
        "secondaryLocations": [{"Name": "Pune, India"}],
    }]}]}
    jobs = parse_oracle(BOARD, body)
    assert len(jobs) == 1
    job = jobs[0]
    assert job.job_id == "oracle:ebwg.fa.us2.oraclecloud.com:20224"
    assert job.ats == "oracle"
    assert job.company == "ACI Worldwide"
    assert job.title == "Associate Software Engineer"
    assert "Hyderabad" in job.location and "Pune" in job.location
    assert job.posted_at == "2026-12-28"
    assert "Java and Spring Boot" in job.description
    assert job.url.endswith("/sites/CX/job/20224")


def test_parse_oracle_handles_empty_or_malformed_payload():
    assert parse_oracle(BOARD, {}) == []
    assert parse_oracle(BOARD, {"items": [{"requisitionList": [None, {}]}]}) == []
