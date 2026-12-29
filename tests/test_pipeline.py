"""Delivery, dedupe, source health and workflow behaviour."""
from pathlib import Path

from jobhunt import fetch
from jobhunt.cli import dedupe
from jobhunt.digest import build
from jobhunt.experience import assess_experience
from jobhunt.fetch import Job, parse_ashby, parse_lever
from jobhunt.oracle import fetch_oracle
from jobhunt.store import Store


def job(jid="a", company="Acme", ats="t"):
    j = Job(jid, ats, company, "Java Developer", "Pune", "https://example.com/" + jid, "")
    j.score = 6.9
    return j


def test_dry_run_does_not_consume_jobs(tmp_path):
    store = Store(tmp_path / "seen.json")
    store.record([job()], emailed=False)
    assert store.unseen([job()])
    store.record([job()], emailed=True)
    assert not store.unseen([job()])


def test_cross_source_duplicates_collapse_but_anonymous_ones_do_not():
    assert len(dedupe([job("a"), job("b", ats="u")])) == 1
    hidden = "Confidential client via JobsForce India"
    assert len(dedupe([job("a", hidden), job("b", hidden)])) == 2


def test_digest_shows_review_bucket_and_source_failures():
    _, doc = build([], 10, 1, {}, review=[job()], health={"lever/x": ("rate_limited", "HTTP 429")})
    assert "Needs your manual review (1)" in doc and "lever/x: rate limited HTTP 429" in doc


def test_failed_board_is_not_reported_as_empty():
    class Response:
        status_code = 429
    class Session:
        def get(self, *a, **k):
            return Response()
    fetch.HEALTH.clear()
    assert fetch.fetch_board("lever", "x", session=Session()) == []
    assert fetch.HEALTH["lever/x"][0] == "rate_limited"


def test_secondary_india_locations_are_kept():
    ashby = parse_ashby("s", "c", {"jobs": [{"id": 1, "location": "London",
                                            "secondaryLocations": [{"location": "Pune"}]}]})
    lever = parse_lever("s", "c", [{"id": 1, "categories": {"location": "London",
                                                            "allLocations": ["London", "Noida"]}}])
    assert "Pune" in ashby[0].location and "Noida" in lever[0].location


def test_oracle_reads_more_than_one_page():
    class Response:
        status_code = 200
        def __init__(self, n, start):
            self.rows = [{"Id": start + i, "Title": "Java Developer"} for i in range(n)]
        def json(self):
            return {"items": [{"requisitionList": self.rows}]}
    class Session:
        calls = 0
        def get(self, *a, **k):
            self.calls += 1
            return Response(50 if self.calls == 1 else 10, self.calls * 1000)
    assert len(fetch_oracle([{"name": "x", "host": "h", "site": "CX"}], session=Session())) == 60


def test_fresher_wording():
    assert assess_experience("Graduate candidates may apply.") == "zero"
    assert assess_experience("You have a graduate degree.") == "unknown"


def test_scheduled_workflow_sends_email():
    text = Path(".github/workflows/daily.yml").read_text()
    assert '"${{ github.event_name }}" = "schedule"' in text
