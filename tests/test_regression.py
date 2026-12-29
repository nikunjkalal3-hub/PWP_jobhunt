"""Labelled postings; `python tests/test_regression.py` prints the error rates."""
import contextlib
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from jobhunt.fetch import Job
from jobhunt.llm import keyword_screen
from jobhunt.prefilter import prefilter

ROOT = Path(__file__).resolve().parent.parent
ROWS = json.loads((ROOT / "tests/data/regression_jobs.json").read_text(encoding="utf-8"))
PROFILE = {"core_skills": ["Java", "Spring Boot", "Hibernate", "REST APIs", "PostgreSQL", "Git", "OOP"],
           "notable_projects": ["HireFlow Spring Boot REST API backend"]}
# Known gaps: wording without a number goes to review instead of being rejected.
KNOWN_GAPS = {"vague_years", "seasoned"}


def classify(row):
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))["filters"]
    cfg.pop("audit_file")
    posted = None if row["age_days"] is None else (
        datetime.now(timezone.utc) - timedelta(days=row["age_days"])).isoformat()
    job = Job(row["id"], row["ats"], "Example", row["title"], row["location"], "https://example.com",
              row["description"], posted, row["salary"])
    with contextlib.redirect_stdout(io.StringIO()):
        kept = prefilter([job], cfg)
    if not kept:
        return "rejected"
    keyword_screen(kept, PROFILE)
    status = job.match_breakdown.get("eligibility_status")
    if not hasattr(job, "review_flags"):  # baseline: only scores >= 7 were ever shown
        return "eligible" if job.score >= 7 else "rejected"
    return {"eligible": "eligible", "needs_review": "review", "ineligible": "rejected"}[status]


def measure():
    wrong = [(r["id"], r["expected"], got) for r in ROWS if (got := classify(r)) != r["expected"]]
    false_pos = [w for w in wrong if w[2] == "eligible"]
    false_neg = [w for w in wrong if w[2] == "rejected"]
    return wrong, false_pos, false_neg


def test_labelled_postings():
    wrong, _, _ = measure()
    assert [w for w in wrong if w[0] not in KNOWN_GAPS] == []


def test_no_false_positives_or_false_negatives():
    _, false_pos, false_neg = measure()
    assert false_pos == [] and false_neg == []


if __name__ == "__main__":
    wrong, fp, fn = measure()
    print(f"{len(ROWS)} cases, {len(wrong)} wrong, {len(fp)} false positives, {len(fn)} false negatives")
    for item in wrong:
        print("  %s: expected %s, got %s" % item)
