"""Deterministic filter that runs BEFORE any LLM call."""
from __future__ import annotations

import re
import csv
from pathlib import Path
from datetime import datetime, timedelta, timezone

from .fetch import Job
from .experience import has_positive_experience_requirement

REMOTE_HINTS = ("remote", "anywhere", "work from home", "wfh", "distributed")
INDIA_REMOTE_RE = re.compile(r"\bindia\b|\bremote\s*[-(]?\s*in\b", re.I)
INTERNSHIP_HINTS = ("intern", "internship", "apprentice")
UNPAID_HINTS = ("unpaid", "without pay", "no stipend", "zero stipend", "volunteer position")
PAID_HINTS = ("paid", "stipend", "₹", "inr", "compensation", "salary", "per month", "per annum")
EARLY_CAREER_RE = re.compile(
    r"\b(fresher|freshers|graduate|trainee|intern|internship|junior|associate|"
    r"entry[- ]level|new[- ]grad|early career)\b", re.I
)
TECHNICAL_DESCRIPTION_RE = re.compile(
    r"\b(java|spring\s*boot|backend|back[- ]end|software development|"
    r"rest\s*apis?|microservices|programming|application development)\b", re.I
)


def _any_match(patterns: list[str], text: str) -> bool:
    return any(re.search(p, text, re.I) for p in patterns)


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    v = str(value).strip().replace("Z", "+00:00")
    for fmt in (None, "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.fromisoformat(v) if fmt is None else datetime.strptime(v, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def prefilter(jobs: list[Job], cfg: dict) -> list[Job]:
    # An empty config is an explicit no-op; do not apply profile-specific rules.
    if not cfg:
        return jobs

    inc = cfg.get("include_titles") or [r"."]
    exc = cfg.get("exclude_titles") or []
    locs = [str(l).lower() for l in (cfg.get("locations") or [])]
    internship_locs = [str(l).lower() for l in (cfg.get("internship_locations") or [])]
    allow_remote = bool(cfg.get("allow_remote", True))
    max_age = cfg.get("max_age_days")
    primary_age = cfg.get("primary_age_days", 1)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=float(max_age)) if max_age else None
    primary_cutoff = now - timedelta(days=float(primary_age)) if primary_age else None

    kept: list[Job] = []
    stats = {"title": 0, "location": 0, "age": 0, "unknown_date": 0, "internship": 0,
             "unpaid": 0, "early_career_fallback": 0, "experience": 0, "relevance": 0}
    samples = {key: [] for key in stats}
    # Per-ATS counts reveal which providers deliver usable India opportunities.
    source_stats: dict[str, dict[str, int]] = {}
    audit_rows: list[dict[str, str]] = []

    def reject(reason: str, job: Job) -> None:
        evidence = f"{job.title or ''}\n{job.description or ''}"
        # Early-career keywords in long ATS descriptions often come from
        # generic company boilerplate ("our associates", "graduate program").
        # Require the signal in the actual title; technical evidence may still
        # qualify a posting independently for audit.
        if EARLY_CAREER_RE.search(job.title or "") or (
            re.search(r"\b(java|spring\s*boot)\b", evidence, re.I)
            and re.search(r"\b(backend|back[- ]end|rest\s*apis?|microservices?|server[- ]side)\b", evidence, re.I)
        ):
            audit_rows.append({
                "decision": "rejected", "reason": reason,
                "job_id": job.job_id, "source": job.ats or "",
                "company": job.company or "", "title": job.title or "",
                "location": job.location or "", "posted_at": job.posted_at or "",
                "url": job.url or "",
                "description_excerpt": (job.description or "").replace("\r", " ").replace("\n", " ")[:700],
            })
        stats[reason] += 1
        source = (job.ats or "unknown").lower()
        bucket = source_stats.setdefault(source, {"scanned": 0, "passed": 0, **{k: 0 for k in stats}})
        bucket[reason] += 1
        if len(samples[reason]) < 5:
            samples[reason].append(
                f"{job.company} | {job.title} | {job.location or 'location missing'} "
                f"| posted={job.posted_at or 'date missing'}"
            )

    for j in jobs:
        source = (j.ats or "unknown").lower()
        source_stats.setdefault(source, {"scanned": 0, "passed": 0, **{k: 0 for k in stats}})["scanned"] += 1
        title = j.title or ""
        description = j.description or ""
        title_match = _any_match(inc, title)
        excluded = bool(exc and _any_match(exc, title))
        # Some genuine graduate/trainee roles have generic titles. Only admit
        # those when the job description contains a software/Java/backend signal.
        early_technical = (
            not title_match
            and bool(EARLY_CAREER_RE.search(title))
            and bool(TECHNICAL_DESCRIPTION_RE.search(description))
        )
        if excluded or not (title_match or early_technical):
            reject("title", j)
            continue
        if early_technical:
            stats["early_career_fallback"] += 1

        # The candidate has zero professional experience. Reject positive
        # years requirements, including 0-1 ranges and "preferred" experience.
        # An unstated experience level remains eligible for manual/AI review.
        if has_positive_experience_requirement(f"{title}\n{description}"):
            reject("experience", j)
            continue

        # Broad titles must prove Java plus backend work. A Java-specific title
        # is sufficient; generic, cloud and full-stack titles need both signals.
        combined = f"{title}\n{description}"
        java_signal = bool(re.search(r"\b(java|spring\s*boot)\b", combined, re.I))
        java_title = bool(re.search(r"\b(java|spring\s*boot)\b", title, re.I))
        backend_title = bool(re.search(r"\b(back[- ]?end|api)\b", title, re.I))
        backend_work = bool(re.search(
            r"\b(backend|back[- ]end|server[- ]side|rest\s*apis?|http\s*apis?|"
            r"api development|spring\s*boot|hibernate|spring\s*data\s*jpa|"
            r"\bjpa\b|microservices?|jdbc|web services?)\b",
            description, re.I
        ))
        if cfg.get("require_java_backend_relevance", True) and not (
            java_signal and (java_title or backend_title or backend_work)
        ):
            reject("relevance", j)
            continue

        location_text = (j.location or "").lower()
        pay_text = f"{title} {description} {j.salary or ''}".lower()
        # Explicitly unpaid/volunteer roles are never suitable, whether full-time
        # or internships. A missing salary on a regular job is not treated as unpaid.
        if any(h in pay_text for h in UNPAID_HINTS):
            reject("unpaid", j)
            continue

        is_internship = any(h in title.lower() for h in INTERNSHIP_HINTS)
        if is_internship:
            is_remote_india = any(h in location_text for h in REMOTE_HINTS) and bool(
                INDIA_REMOTE_RE.search(location_text)
            )
            if internship_locs and not is_remote_india and not any(
                loc in location_text for loc in internship_locs
            ):
                reject("internship", j)
                continue
            if not any(h in pay_text for h in PAID_HINTS):
                reject("internship", j)
                continue

        if locs:
            is_remote = allow_remote and any(h in location_text for h in REMOTE_HINTS)
            remote_is_india = bool(INDIA_REMOTE_RE.search(location_text))
            is_allowed_city = any(loc in location_text for loc in locs)
            # A generic "India" location is too broad for the candidate's
            # explicitly selected cities. Only configured cities or India-remote
            # postings pass; never infer a city from the company address.
            if not is_allowed_city and not (is_remote and remote_is_india):
                reject("location", j)
                continue

        if cutoff:
            posted = _parse_date(j.posted_at)
            if posted is None and cfg.get("require_posted_date", False):
                reject("unknown_date", j)
                continue
            if posted and posted < cutoff:
                reject("age", j)
                continue
            j.freshness_bucket = (
                "last_24_hours"
                if posted and primary_cutoff and posted >= primary_cutoff
                else "last_7_days"
            )
        else:
            j.freshness_bucket = "last_24_hours"

        kept.append(j)
        source_stats[source]["passed"] += 1
        if EARLY_CAREER_RE.search(f"{title}\n{description}") or (
            java_signal and (backend_title or backend_work)
        ):
            audit_rows.append({
                "decision": "passed", "reason": "",
                "job_id": j.job_id, "source": j.ats or "",
                "company": j.company or "", "title": j.title or "",
                "location": j.location or "", "posted_at": j.posted_at or "",
                "url": j.url or "",
                "description_excerpt": (j.description or "").replace("\r", " ").replace("\n", " ")[:700],
            })

    audit_path = cfg.get("audit_file")
    if audit_path:
        path = Path(audit_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        fields = ["decision", "reason", "job_id", "source", "company", "title",
                  "location", "posted_at", "url", "description_excerpt"]
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(audit_rows)
        print(f"  filter audit: {len(audit_rows)} plausible postings -> {path}")

    print(
        f"  prefilter: {len(jobs)} -> {len(kept)} "
        f"(dropped title={stats['title']} relevance={stats['relevance']} "
        f"experience={stats['experience']} location={stats['location']} "
        f"internship={stats['internship']} unpaid={stats['unpaid']} stale={stats['age']} "
        f"unknown_date={stats['unknown_date']}; "
        f"early-career description matches={stats['early_career_fallback']})"
    )
    fresh = sum(j.freshness_bucket == "last_24_hours" for j in kept)
    recent = sum(j.freshness_bucket == "last_7_days" for j in kept)
    print(f"  freshness tiers: last 24h={fresh}, 2-7 days={recent}")
    print("  source funnel (ATS: scanned -> passed; title/relevance/experience/location/internship/unpaid/stale/unknown-date):")
    for source, counts in sorted(source_stats.items(), key=lambda item: (-item[1]["scanned"], item[0])):
        print(
            f"    {source}: {counts['scanned']} -> {counts['passed']}; "
            f"title={counts['title']} relevance={counts['relevance']} "
            f"experience={counts['experience']} location={counts['location']} "
            f"internship={counts['internship']} unpaid={counts['unpaid']} stale={counts['age']} "
            f"unknown_date={counts['unknown_date']}"
        )
    for reason, examples in samples.items():
        if examples:
            print(f"  filter sample [{reason}]: " + " || ".join(examples))
    return kept
