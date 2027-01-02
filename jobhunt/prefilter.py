"""Deterministic filter that runs BEFORE any LLM call."""
from __future__ import annotations

import re
import csv
from pathlib import Path
from datetime import datetime, timedelta, timezone

from .fetch import Job
from .experience import assess_experience

REMOTE_RE = re.compile(r"\b(remote|anywhere|work from home|wfh|distributed)\b", re.I)
# "Remote - IN" is India; "Remote in US" is not.
INDIA_REMOTE_RE = re.compile(r"\bindia\b|\bremote\s*[-(,]\s*in\b\s*\)?\s*$", re.I)
INTERNSHIP_RE = re.compile(r"\b(intern|interns|internship|apprentice|apprenticeship)\b", re.I)
UNPAID_RE = re.compile(
    r"\bunpaid\s+(?:internship|position|role|opportunity|job|trainee)|"
    r"\b(?:internship|position|role|job)\s+(?:is\s+)?unpaid\b|"
    r"\b(?:no|zero)\s+stipend\b|\bwithout pay\b|\bvolunteer (?:position|role|opportunity)\b|"
    r"^\W*(?:unpaid|volunteer)\b", re.I)
# Words like "salary" or "compensation" are boilerplate, not evidence of pay.
PAID_RE = re.compile(
    r"\bpaid internship\b|\bstipend\b|(?:₹|\binr\b|\brs\.?)\s*\d|"
    r"\d[\d,]*\s*(?:per month|/\s*month|lpa)\b", re.I)
SENIOR_RE = re.compile(
    r"\bsr\b|\b(?:sde|swe|engineer|developer)\s*[-–]?\s*[2-9]\b", re.I)
CITY_ALIASES = {"bombay": "mumbai", "bengalore": "bengaluru", "banglore": "bengaluru",
                "gurgoan": "gurgaon", "gandhi nagar": "gandhinagar", "amdavad": "ahmedabad"}
BROAD_LOCATION_RE = re.compile(r"^\W*(?:hybrid|on-?site|multiple locations|(?:delhi )?ncr)\W*$", re.I)


EARLY_CAREER_RE = re.compile(
    r"\b(fresher|freshers|graduate|trainee|intern|internship|junior|associate|"
    r"entry[- ]level|new[- ]grad|early career)\b", re.I
)
QA_TITLE_RE = re.compile(r"\b(qa|quality assurance|quality engineer|test engineer|software tester|automation tester)\b", re.I)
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
    stats = {"company": 0, "title": 0, "location": 0, "age": 0, "unknown_date": 0, "internship": 0,
             "unpaid": 0, "early_career_fallback": 0, "experience": 0, "relevance": 0}
    samples = {key: [] for key in stats}
    # Per-ATS counts reveal which providers deliver usable India opportunities.
    source_stats: dict[str, dict[str, int]] = {}
    audit_rows: list[dict[str, str]] = []
    # Mixed-employer Indian portals are constrained to an explicit India-HQ
    # employer allowlist. Unknown/confidential and foreign employers are dropped.
    def normalise_employer(value: str) -> str:
        value = re.sub(
            r"\b(private limited|pvt\.?\s*ltd\.?|limited|ltd\.?|incorporated|inc\.?)\b",
            " ", str(value), flags=re.I,
        )
        return re.sub(r"[^a-z0-9]", "", value.lower())

    allowed_employers = {
        normalise_employer(str(name)) for name in cfg.get("india_employers", [])
    }
    portal_sources = {"youth4work", "jobsforceindia", "adzuna", "jooble"}

    def reject(reason: str, job: Job) -> None:
        audit_rows.append({
            "decision": "rejected", "stage": reason, "reason": reason,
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
        if excluded or SENIOR_RE.search(title) or not (title_match or early_technical):
            reject("title", j)
            continue
        if early_technical:
            stats["early_career_fallback"] += 1

        review: list[str] = list(j.review_flags or [])
        if QA_TITLE_RE.search(title):
            review.append("Adjacent QA/testing role — review separately from Java/backend roles")
        combined = f"{title}\n{description}"
        experience = assess_experience(combined)
        if experience == "required":
            reject("experience", j)
            continue
        if experience == "unknown":
            review.append("Experience requirement not stated or unclear")
        thin = (j.ats or "") in {"oracle", "youth4work", "jobsforceindia"} and len(description) < 200
        if thin:
            review.append("Description too short to verify requirements")

        batch = re.findall(r"\b(20\d\d)(?:\s*(?:/|,|and|&)\s*(20\d\d))*\s*(?:batch|pass[- ]?outs?)\b", combined, re.I)
        if batch and not any("2026" in group for group in batch):
            review.append("Listing names a graduation batch; confirm 2026 is accepted")

        java_signal = bool(re.search(r"\b(java|spring\s*boot)\b", combined, re.I))
        java_title = bool(re.search(r"\b(java|spring\s*boot)\b", title, re.I))
        backend_title = bool(re.search(r"\b(back[- ]?end|api)\b", title, re.I))
        backend_work = bool(re.search(
            r"\b(backend|back[- ]end|server[- ]side|rest\s*apis?|http\s*apis?|"
            r"api development|spring|hibernate|jpa|enterprise java|j2ee|"
            r"microservices?|jdbc|web services?)\b", description, re.I))
        if cfg.get("require_java_backend_relevance", True) and not (
            java_signal and (java_title or backend_title or backend_work)
        ):
            # A backend title or a thin listing may still be suitable: a person decides.
            if backend_title or thin:
                review.append("Java backend relevance not confirmed by the description")
            else:
                reject("relevance", j)
                continue

        location_text = (j.location or "").lower()
        for alias, city in CITY_ALIASES.items():
            location_text = location_text.replace(alias, city)
        if UNPAID_RE.search(title) or UNPAID_RE.search(f"{description}\n{j.salary or ''}"):
            reject("unpaid", j)
            continue

        is_remote = allow_remote and bool(REMOTE_RE.search(location_text))
        is_remote_india = is_remote and bool(INDIA_REMOTE_RE.search(location_text))
        city_ok = any(re.search(rf"\b{re.escape(c)}\b", location_text) for c in locs)
        if locs and not city_ok and not is_remote_india:
            if not location_text.strip() or BROAD_LOCATION_RE.match(location_text):
                review.append("Location does not name a target city or India-remote")
            else:
                reject("location", j)
                continue

        if INTERNSHIP_RE.search(title):
            if internship_locs and not is_remote_india and location_text.strip() \
                    and not BROAD_LOCATION_RE.match(location_text) \
                    and not any(c in location_text for c in internship_locs):
                reject("internship", j)
                continue
            if not PAID_RE.search(f"{title}\n{description}\n{j.salary or ''}"):
                review.append("Internship with no evidence of pay or stipend")

        if cutoff:
            posted = _parse_date(j.posted_at)
            if posted is None and cfg.get("require_posted_date", False):
                reject("unknown_date", j)
                continue
            if posted is None:
                review.append("Publication date unknown")
            if posted and posted < cutoff:
                review_age_days = float(cfg.get("review_age_days", 0) or 0)
                review_cutoff = now - timedelta(days=review_age_days) if review_age_days else None
                if review_cutoff and posted >= review_cutoff:
                    # Keep older plausible roles visible, but force manual review.
                    # They can never enter the eligible digest shortlist.
                    review.append(
                        f"Older than {max_age:g}-day freshness window; verify the vacancy is still open"
                    )
                    j.freshness_bucket = "stale_review"
                else:
                    reject("age", j)
                    continue
            else:
                j.freshness_bucket = (
                    "last_24_hours"
                    if posted and primary_cutoff and posted >= primary_cutoff
                    else "last_7_days" if posted else "date_unknown"
                )
        else:
            j.freshness_bucket = "last_24_hours"

        # Apply the employer allowlist only after role, experience, location,
        # pay and freshness checks. This prevents an unknown employer from
        # masking the more actionable reason a posting is unsuitable.
        if source in portal_sources and allowed_employers:
            employer = normalise_employer(str(j.company or ""))
            if employer not in allowed_employers:
                # Unknown employers are never auto-approved. Keep otherwise
                # plausible listings visible for human verification instead
                # of silently treating "not allowlisted" as "foreign".
                review.append(
                    "Employer is not verified on the India-headquartered allowlist; confirm employer and hiring location"
                )

        j.review_flags = review
        kept.append(j)
        source_stats[source]["passed"] += 1
        # Record every kept candidate, including generic titles routed to review.
        audit_rows.append({
                "decision": "review" if j.review_flags else "passed",
                "stage": "prefilter",
                "reason": "; ".join(j.review_flags),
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
        fields = ["decision", "stage", "reason", "job_id", "source", "company", "title",
                  "location", "posted_at", "url", "description_excerpt"]
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(audit_rows)
        print(f"  filter audit: {len(audit_rows)} postings -> {path}")

    print(
        f"  prefilter: {len(jobs)} -> {len(kept)} "
        f"(dropped company={stats['company']} title={stats['title']} relevance={stats['relevance']} "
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
