from types import SimpleNamespace

from jobhunt.cli import dedupe


def job(job_id, url):
    return SimpleNamespace(
        job_id=job_id, url=url, company="Acme",
        title="Java Developer", location="Ahmedabad"
    )


def test_different_requisition_urls_are_kept():
    first = job("greenhouse:1", "https://jobs.example.com/role/101")
    second = job("greenhouse:2", "https://jobs.example.com/role/102")
    assert dedupe([first, second]) == [first, second]


def test_tracking_parameters_are_ignored():
    first = job("greenhouse:1", "https://jobs.example.com/role/101?utm_source=board")
    second = job("lever:2", "https://JOBS.example.com/role/101/?ref=linkedin")
    assert dedupe([first, second]) == [first]


def test_listings_without_urls_remain_distinct():
    first = job("source-a:1", "")
    second = job("source-b:2", "")
    assert dedupe([first, second]) == [first, second]


def test_same_source_job_id_without_url_is_deduplicated():
    first = job("source-a:1", "")
    duplicate = job("source-a:1", "")
    assert dedupe([first, duplicate]) == [first]


def test_distinct_source_query_values_are_preserved():
    first = job("source-a:1", "https://jobs.example.com/app?source=101")
    second = job("source-b:2", "https://jobs.example.com/app?source=102")
    assert dedupe([first, second]) == [first, second]
