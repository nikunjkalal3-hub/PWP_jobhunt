"""Delivery, dedupe, source health and workflow behaviour."""
import csv
from io import StringIO
from pathlib import Path

from jobhunt import fetch
from jobhunt.cli import dedupe, main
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


def test_distinct_requisition_urls_are_not_collapsed():
    assert len(dedupe([job("a"), job("b", ats="u")])) == 2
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



def test_email_test_command_sends_one_test_message(monkeypatch):
    sent = []
    monkeypatch.setattr("jobhunt.cli.mailer.send",
                        lambda subject, body: sent.append((subject, body)))
    assert main(["email-test"]) == 0
    assert len(sent) == 1
    assert sent[0][0] == "PWP_jobhunt SMTP test"
    assert "SMTP test successful" in sent[0][1]


def test_email_test_command_reports_smtp_failure(monkeypatch):
    def fail(*args):
        raise OSError("connection refused")
    monkeypatch.setattr("jobhunt.cli.mailer.send", fail)
    assert main(["email-test"]) == 1


def test_workflow_has_standalone_smtp_test_mode():
    text = Path(".github/workflows/daily.yml").read_text()
    assert 'smtp_test:' in text
    assert 'python -m jobhunt email-test' in text
    assert "github.event_name == 'workflow_dispatch' && inputs.smtp_test" in text
    assert 'if: ${{ !inputs.smtp_test }}' in text



def test_verify_sources_can_probe_only_candidate_boards(monkeypatch, capsys):
    from jobhunt import cli

    calls = []

    def fake_cfg(path):
        if str(path) == "config.yaml":
            return {"companies_file": "companies.yaml",
                    "filters": {"locations": ["pune"]}}
        return {
            "companies": [{"ats": "greenhouse", "slug": "active", "name": "Active"}],
            "candidate_companies": [
                {"ats": "lever", "slug": "candidate", "name": "Candidate"}
            ],
        }

    def fake_fetch(ats, slug, name=None):
        calls.append(slug)
        return []

    monkeypatch.setattr(cli, "_cfg", fake_cfg)
    monkeypatch.setattr(cli, "fetch_board", fake_fetch)
    monkeypatch.setattr(cli, "prefilter", lambda jobs, cfg: [])

    assert main(["verify-sources", "--candidates-only"]) == 0
    assert calls == ["candidate"]
    output = capsys.readouterr().out
    assert "lever/candidate" in output
    assert "greenhouse/active" not in output



def test_verify_sources_reports_per_board_rejection_reasons(monkeypatch, capsys):
    from jobhunt import cli

    def fake_cfg(path):
        if str(path) == "config.yaml":
            return {"companies_file": "companies.yaml",
                    "filters": {"locations": ["pune"], "audit_file": "out/audit.csv"}}
        return {
            "companies": [],
            "candidate_companies": [
                {"ats": "lever", "slug": "paytm", "name": "Paytm"}
            ],
        }

    def fake_fetch(ats, slug, name=None):
        return [job("1", company=name, ats=ats), job("2", company=name, ats=ats)]

    def fake_prefilter(jobs, cfg):
        print("  prefilter: 2 -> 0 (dropped company=0 title=1 relevance=0 experience=1 "
              "location=0 internship=0 unpaid=0 stale=0 unknown_date=0; "
              "early-career description matches=0)")
        print("  freshness tiers: last 24h=0, 2-7 days=0")
        print("  filter sample [experience]: Paytm | Java Developer | Pune")
        return []

    monkeypatch.setattr(cli, "_cfg", fake_cfg)
    monkeypatch.setattr(cli, "fetch_board", fake_fetch)
    monkeypatch.setattr(cli, "prefilter", fake_prefilter)
    cli.HEALTH.clear()
    cli.HEALTH["lever/paytm"] = ("ok", "")

    assert main(["verify-sources", "--candidates-only"]) == 0
    rows = list(csv.DictReader(StringIO(capsys.readouterr().out)))
    assert len(rows) == 1
    row = rows[0]
    assert row["source"] == "lever/paytm"
    assert row["total"] == "2"
    assert row["dropped_title"] == "1"
    assert row["dropped_experience"] == "1"
    assert row["passing_filters"] == "0"
    assert "Java Developer" in row["sample_experience"]
