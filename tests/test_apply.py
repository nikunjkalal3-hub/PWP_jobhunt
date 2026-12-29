from __future__ import annotations

import pytest

from jobhunt.apply import profile_values, validate_job_url


def test_profile_values_only_uses_explicit_contact_data():
    assert profile_values({
        "name": "Nikunj", "email": "n@example.com", "phone": "",
        "education": "BCA", "github_url": "https://github.com/example",
    }) == {"name": "Nikunj", "email": "n@example.com",
           "github": "https://github.com/example"}


@pytest.mark.parametrize("url", ["", "javascript:alert(1)", "file:///etc/passwd", "/apply"])
def test_rejects_non_http_job_urls(url):
    with pytest.raises(ValueError):
        validate_job_url(url)


@pytest.mark.parametrize("url", ["https://jobs.example.com/apply", "http://localhost:8080/job"])
def test_accepts_http_job_urls(url):
    assert validate_job_url(url) == url
