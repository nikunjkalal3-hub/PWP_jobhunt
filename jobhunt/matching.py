"""Transparent deterministic matching for Java/backend fresher roles.

This module is deliberately independent of network and LLM providers. It scores
role relevance, candidate skill overlap, backend work, experience suitability,
location, and evidence from candidate projects. It never treats a keyword hit
as proof that a candidate meets a mandatory requirement.
"""
from __future__ import annotations

import re
from typing import Any

from .fetch import Job
from .experience import experience_year_mentions, has_positive_experience_requirement

SKILL_PATTERNS = {
    "java": (r"\bjava\b", 5.0),
    "core java": (r"\bjava\b", 4.0),
    "java collections": (r"\b(collections?|arraylist|hashmap|hashset)\b", 2.0),
    "oop": (r"\b(object[- ]oriented|oop|inheritance|polymorphism|encapsulation)\b", 1.5),
    "dsa": (r"\b(data structures?|algorithms?|dsa)\b", 1.0),
    "spring boot": (r"\bspring\s*boot\b", 5.0),
    "spring": (r"\bspring\b", 2.0),
    "spring mvc": (r"\bspring\s*mvc\b|\bspring\s*boot\b", 2.5),
    "hibernate": (r"\bhibernate\b", 3.0),
    "spring data jpa": (r"\bspring\s*data\s*jpa\b|\bjpa\b", 3.0),
    "rest apis": (r"\brest(?:ful)?\s*apis?\b|\bhttp\s*apis?\b", 3.0),
    "sql": (r"\bsql\b", 2.0),
    "postgresql": (r"\bpostgres(?:ql)?\b", 2.0),
    "mysql": (r"\bmysql\b", 1.5),
    "git": (r"\bgit(?:hub)?\b", 1.0),
    "postman": (r"\bpostman\b", 0.75),
    "maven": (r"\bmaven\b", 1.0),
    "docker": (r"\bdocker\b", 1.0),
    "python": (r"\bpython\b", 1.0),
    "javascript": (r"\bjavascript\b", 1.0),
    "microservices": (r"\bmicroservices?\b", 2.0),
    "spring security": (r"\bspring\s*security\b", 2.0),
    "jwt": (r"\bjwt\b|\bjson\s*web\s*token\b", 1.5),
    "junit": (r"\bjunit\b|\bmockmvc\b", 1.0),
}
BACKEND_PATTERNS = {
    "api development": r"\b(rest|web|http|graphql)\s*apis?\b|\bapi development\b",
    "server-side services": r"\b(server[- ]side|backend|back[- ]end)\b",
    "database work": r"\b(database|postgresql|mysql|sql|persistence|jpa)\b",
    "application development": r"\b(application|software) development\b",
    "distributed services": r"\b(microservices?|distributed services?)\b",
    "testing": r"\b(unit tests?|integration tests?|junit|mockmvc)\b",
}
SENIOR_TITLE = re.compile(r"\b(senior|sr\.?|staff|principal|lead|manager|director|architect|head of)\b", re.I)
INDIA_LOCATIONS = (
    "india", "ahmedabad", "gandhinagar", "delhi", "gurgaon", "gurugram",
    "noida", "ghaziabad", "faridabad", "mumbai", "pune", "bengaluru",
    "bangalore", "hyderabad", "chennai", "kolkata", "jaipur", "lucknow",
    "indore", "chandigarh", "mohali", "kochi", "coimbatore", "nagpur",
    "bhopal", "bhubaneswar", "visakhapatnam",
)


def _contains(pattern: str, text: str) -> bool:
    return bool(re.search(pattern, text or "", re.I))


def _candidate_skills(profile: dict[str, Any]) -> list[str]:
    raw = profile.get("core_skills") or profile.get("skills") or []
    if isinstance(raw, str):
        raw = re.split(r"[,;\n]", raw)
    return [str(s).strip() for s in raw if str(s).strip()]


def _experience_requirement(text: str) -> tuple[float, list[str], bool]:
    """Return suitability points out of 20, warnings, and hard disqualifier.

    This profile is a zero-professional-experience fresher, so any explicit
    positive years requirement is a hard exclusion, whether mandatory or
    preferred. Listings with no stated experience remain eligible for review.
    """
    if SENIOR_TITLE.search(text[:180]):
        return 0.0, ["Senior/lead-level role is not suitable for a fresher"], True

    years = experience_year_mentions(text)
    if has_positive_experience_requirement(text):
        highest = max(years) if years else None
        if highest is not None:
            message = (
                f"Listing requires or mentions {highest:g}+ years of experience; "
                "zero-experience fresher filter"
            )
        else:
            message = "Prior professional experience is required; candidate is a fresher"
        return 0.0, [message], True

    if not years:
        early = re.search(
            r"\b(fresher|new[- ]grad|graduate|entry[- ]level|trainee|junior|"
            r"no prior experience|zero experience|0\s*years?)\b",
            text, re.I
        )
        return (20.0 if early else 8.0), (
            [] if early else ["Experience eligibility is unknown; verify the full job description before applying"]
        ), False

    # Explicit zero years is acceptable; positive requirements were rejected above.
    return 20.0, [], False

def score_job(job: Job, profile: dict[str, Any], cfg: dict | None = None) -> dict[str, Any]:
    """Score one posting from 0-100 and attach an explainable breakdown."""
    title = job.title or ""
    description = job.description or ""
    location = job.location or ""
    title_text = title.lower()
    text = f"{title}\n{description}"
    lower = text.lower()
    skills = _candidate_skills(profile)

    # 20 points: role family and title relevance.
    if re.search(r"\b(java|spring\s*boot)\b", title, re.I):
        role = 20.0
    elif re.search(r"\b(backend|back[- ]end|api)\b", title, re.I):
        role = 18.0
    elif re.search(r"\b(software|application|programmer)\b", title, re.I):
        role = 16.0
    elif re.search(r"\b(engineer|developer|trainee|graduate|associate)\b", title, re.I):
        role = 12.0
    else:
        role = 4.0
    targets = profile.get("target_titles") or []
    if isinstance(targets, str):
        targets = [targets]
    if any(str(t).strip().lower() in title_text for t in targets if str(t).strip()):
        role = min(20.0, role + 2.0)

    # 25 points: match candidate skills against the actual JD. Weight the core
    # Java/Spring/backend stack more heavily; do not reward absent candidate skills.
    matched: list[str] = []
    missing: list[str] = []
    total_weight = 0.0
    earned = 0.0
    for skill in skills:
        key = skill.lower().strip()
        if key not in SKILL_PATTERNS:
            # Generic profile skills still count, but at a conservative weight.
            pattern, weight = rf"\b{re.escape(key)}\b", 0.75
        else:
            pattern, weight = SKILL_PATTERNS[key]
        total_weight += weight
        if _contains(pattern, text):
            matched.append(skill)
            earned += weight
        else:
            missing.append(skill)
    skills_score = 25.0 * earned / total_weight if total_weight else 0.0

    # 20 points: real backend/software responsibilities, not title alone.
    backend_hits = [name for name, pattern in BACKEND_PATTERNS.items()
                    if _contains(pattern, description)]
    backend_score = min(20.0, len(backend_hits) * 4.0)

    # 20 points: suitability for a fresher, with mandatory experience gates.
    experience_score, flags, hard_reject = _experience_requirement(
        f"{title}\n{description}"
    )

    # 10 points: prefilter has already enforced the configured India locations.
    loc = location.lower()
    if re.search(r"\b(remote|work from home|wfh)\b", loc) and re.search(r"\bindia\b", loc):
        location_score = 10.0
    elif any(city in loc for city in INDIA_LOCATIONS):
        location_score = 10.0
    elif loc.strip():
        location_score = 5.0
        flags.append("Location should be confirmed as India-based")
    else:
        location_score = 4.0
        flags.append("Location is not specified")

    # Eligibility is separate from skill fit. Unknown experience cannot receive a
    # strong recommendation. Explicit degree restrictions trigger manual review
    # only and never change the skill-fit score or automatically reject BCA.
    experience_known = experience_score == 20.0
    degree_restriction = _contains(
        r"\b(?:b\.?\s?tech|b\.?\s?e\.?|bachelor(?:'s)?|b\.?\s?sc|m\.?\s?tech)\b"
        r".{0,80}\b(?:only|required|mandatory|must have)\b|"
        r"\b(?:only|required|mandatory|must have)\b.{0,80}"
        r"\b(?:b\.?\s?tech|b\.?\s?e\.?|bachelor(?:'s)?|b\.?\s?sc|m\.?\s?tech)\b",
        text,
    )
    eligibility_status = "ineligible" if hard_reject else (
        "needs_review" if (not experience_known or degree_restriction) else "eligible"
    )
    if degree_restriction:
        flags.append("Explicit degree restriction found; confirm whether equivalent BCA qualifications are accepted (not scored)")

    # 5 points: evidence from the candidate's actual projects only.
    # Formal degree/education is deliberately excluded from relevance scoring.
    project_evidence = " ".join(
        str(x) for x in (profile.get("notable_projects") or [])
    )
    evidence_score = 5.0 * sum(
        1 for pattern in (r"\bjava\b", r"\bspring\s*boot\b", r"\bbackend\b",
                          r"\brest\s*apis?\b", r"\bsql\b")
        if _contains(pattern, project_evidence) and _contains(pattern, text)
    ) / 5.0

    total = round(role + skills_score + backend_score + experience_score
                  + location_score + evidence_score, 1)
    if hard_reject:
        total = min(total, 49.0)

    breakdown = {
        "role_relevance": round(role, 1),
        "skill_match": round(skills_score, 1),
        "backend_responsibilities": round(backend_score, 1),
        "fresher_suitability": round(experience_score, 1),
        "location": round(location_score, 1),
        "project_evidence": round(evidence_score, 1),
        "total": total,
        "matched_skills": matched,
        "missing_candidate_skills": missing,
        "backend_signals": backend_hits,
        "warnings": list(dict.fromkeys(flags)),
        "hard_disqualifier": hard_reject,
        "experience_status": "ineligible" if hard_reject else ("verified_fresher" if experience_known else "unknown"),
        "degree_restriction_review": degree_restriction,
        "eligibility_status": eligibility_status,
    }
    job.match_score = total
    job.match_breakdown = breakdown
    job.match_flags = breakdown["warnings"]
    return breakdown


def match_jobs(jobs: list[Job], profile: dict[str, Any], cfg: dict | None = None) -> list[Job]:
    """Score jobs in place and return them sorted best-first."""
    for job in jobs:
        score_job(job, profile, cfg)
    return sorted(jobs, key=lambda j: (j.match_score or 0), reverse=True)
