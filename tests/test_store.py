from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jobhunt.fetch import Job
from jobhunt.store import Store


def job(job_id: str, title: str = "Java Developer") -> Job:
    return Job(job_id=job_id, ats="greenhouse", company="Example",
               title=title, location="Ahmedabad, India",
               url="https://example.com/job", description="Java Spring Boot",
               score=8.5, reason="Strong Java/Spring match")


def test_unshortlisted_jobs_are_not_marked_seen(tmp_path):
    store = Store(tmp_path / "seen.json")
    candidate = job("greenhouse:example:1")
    store.record([], emailed=False)
    assert store.unseen([candidate]) == [candidate]


def test_digest_jobs_are_tracked_and_not_duplicated(tmp_path):
    store = Store(tmp_path / "seen.json")
    candidate = job("greenhouse:example:2")
    store.record([candidate], emailed=True)
    assert store.unseen([candidate]) == []
    store.record([candidate], emailed=False)
    assert store.stats() == {"tracked": 1, "emailed": 1, "applied": 0}


def test_mark_applied_updates_existing_job(tmp_path):
    store = Store(tmp_path / "seen.json")
    candidate = job("greenhouse:example:3")
    store.record([candidate], emailed=False)
    assert store.mark_applied(candidate.job_id)
    assert store.stats()["applied"] == 1
