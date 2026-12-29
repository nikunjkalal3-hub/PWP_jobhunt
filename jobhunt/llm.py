"""Two-stage LLM layer: cheap screen over everything, rich draft for the top few.

Cost lives here, so the two stages are deliberately lopsided:

  screen  batch ~8 jobs per call, JD truncated to ~1400 chars, cheapest model
  draft   one call per job, ~6000 chars of JD, best model, only for the top ~5

Both stages take an optional (provider, model) pair so tests can inject a stub
and so you can point screening at Groq while drafting stays on Claude.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .fetch import Job
from .matching import score_job
from .providers import LLMError, Provider, resolve

_FENCE_OPEN = re.compile(r"^\s*```(?:json|JSON)?\s*", re.M)
_FENCE_CLOSE = re.compile(r"\s*```\s*$", re.M)

DRAFT_KEYS = ("fit_summary", "tailored_bullets", "gaps", "cover_note", "questions_to_ask")

# Output ceilings per stage. These are deliberately generous: reasoning models
# (Gemini 2.5+, and anything with thinking on) spend output tokens before the
# answer starts, so a ceiling sized to the visible answer gets consumed and you
# get truncated JSON instead of a result.
SCREEN_MAX_TOKENS = 4000
DRAFT_MAX_TOKENS = 8000
PROFILE_MAX_TOKENS = 4000


def parse_json(raw: str) -> Any:
    """Parse a model reply that is *supposed* to be JSON.

    Models wrap JSON in ```fences```, open with "Here is the JSON:", or return
    an object where you asked for an array. All three show up in practice, so
    this is deliberately forgiving: strip fences, try straight, then fall back
    to the outermost bracketed span.
    """
    if raw is None:
        raise ValueError("empty model reply")
    cleaned = _FENCE_CLOSE.sub("", _FENCE_OPEN.sub("", raw)).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    # Preamble before the payload, or trailing commentary after it.
    candidates = []
    for opener, closer in (("[", "]"), ("{", "}")):
        i, k = cleaned.find(opener), cleaned.rfind(closer)
        if i != -1 and k > i:
            candidates.append((i, cleaned[i:k + 1]))
    for _, blob in sorted(candidates):
        try:
            return json.loads(blob)
        except json.JSONDecodeError:
            continue
    raise ValueError(f"could not parse JSON from model reply: {cleaned[:300]!r}")


def _as_list(payload: Any) -> list[dict]:
    """Accept [ {...} ], { "jobs": [...] }, or a bare { ... }."""
    if isinstance(payload, list):
        return [p for p in payload if isinstance(p, dict)]
    if isinstance(payload, dict):
        for key in ("jobs", "results", "scores", "items"):
            inner = payload.get(key)
            if isinstance(inner, list):
                return [p for p in inner if isinstance(p, dict)]
        return [payload]
    raise ValueError(f"expected a JSON array of results, got {type(payload).__name__}")


# ---------------------------------------------------------------- profile ---

PROFILE_PROMPT = """Extract a structured job-search profile from this resume.

Return ONLY a JSON object, no prose, no markdown fences:
{
  "name": str,
  "current_title": str,
  "years_experience": number,
  "core_skills": [str],        // 10-20, most load-bearing first
  "domains": [str],            // e.g. "distributed systems", "CDN", "frontend"
  "notable_projects": [str],   // one line each, with impact if stated
  "education": str,
  "target_titles": [str],      // roles this person should realistically aim at
  "seniority": str             // intern | new-grad | junior | mid | senior | staff
}"""


def build_profile(resume_bytes: bytes | None = None, resume_text: str | None = None,
                  is_pdf: bool = False, provider: Provider | None = None,
                  model: str | None = None) -> dict:
    """Resume (PDF or text) -> profile.json. Uses the draft-stage model."""
    if provider is None or model is None:
        provider, model = resolve("draft")

    if is_pdf and resume_bytes:
        try:
            raw = provider.complete_document(
                model, PROFILE_PROMPT, resume_bytes, PROFILE_MAX_TOKENS)
        except LLMError as e:
            raise LLMError(
                f"{e}\nTip: export your resume to .txt and re-run, or set "
                f"DRAFT_PROVIDER=anthropic|gemini for PDF support."
            ) from e
    else:
        raw = provider.complete(
            model, "", f"{PROFILE_PROMPT}\n\n--- RESUME ---\n{resume_text or ''}",
            PROFILE_MAX_TOKENS, json_mode=True)

    profile = parse_json(raw)
    if not isinstance(profile, dict):
        raise ValueError("profile extraction did not return a JSON object")
    return profile


# ----------------------------------------------------------------- screen ---

SCREEN_SYSTEM = """You screen job postings for one candidate. Be accurate, fair, and evaluate the actual profile supplied.

Score 0-10 on genuine fit:
  9-10  strong match; the candidate meets the core requirements
  7-8   good match; worth applying
  5-6   plausible match with trainable gaps
  0-4   wrong discipline, major stack mismatch, or a hard requirement the candidate cannot meet

Seniority must match the candidate profile's stated years_experience and seniority.
Do NOT assume the candidate has 3 years of experience. For a fresher/new-grad/junior
profile, treat 0 years of professional experience as expected, not as a defect.
Give meaningful credit for relevant projects, internships, coursework, and demonstrated
skills. For this candidate, any explicit positive experience range (including 0-1 years)
or prior-work requirement is ineligible and must never be rescued by a high skill score.
If experience is not stated, mark the role as unverified rather than assuming fresher eligibility. Penalise genuinely senior
roles (senior/staff/lead/principal/manager) for a fresher. Do not penalise junior,
associate, graduate, or entry-level roles for lacking professional years.

Prioritise software development, Java, backend, and application engineering roles
when they match the candidate's core skills and target_titles. Evaluate Java,
Spring Boot, REST APIs, SQL, and backend project experience as relevant evidence
when those skills appear in the profile. Do not invent skills absent from the profile.

Do not use formal education or degree names to increase or decrease skill-fit scores.
If a posting explicitly limits applicants to a degree, surface it as an eligibility
question for manual review; do not automatically reject BCA or assume equivalence.
Evaluate demonstrated skills, projects, role relevance, and experience separately.

Do not inflate scores, but do not apply mid-level standards to an entry-level candidate.

Return ONLY a JSON array, one object per job, no prose:
[{"job_id": str, "score": number, "reason": str}]
Echo `job_id` back exactly as given. `reason` is one sentence, max 20 words,
concrete about the deciding factor."""


def screen(jobs: list[Job], profile: dict, batch_size: int = 8, jd_chars: int = 1400,
           provider: Provider | None = None, model: str | None = None) -> list[Job]:
    """Stage 1: score surviving jobs and return only those with valid results.

    A batch that fails to parse logs a warning and is skipped — one bad reply
    must not take down the whole run. Unscored jobs remain retryable.
    """
    if provider is None or model is None:
        provider, model = resolve("screen")
    batch_size = max(1, int(batch_size))
    profile_blob = json.dumps(profile, ensure_ascii=False)

    screened: list[Job] = []
    for start in range(0, len(jobs), batch_size):
        batch = jobs[start:start + batch_size]
        payload = [{
            "job_id": j.job_id,
            "company": j.company,
            "title": j.title,
            "location": j.location,
            "description": j.description[:jd_chars],
            "eligibility_evidence": "\n".join(
                line for line in re.split(r"(?<=[.!?])\s+|\n", j.description or "")
                if re.search(r"experience|years?|fresher|graduate|degree|bachelor|b\.?tech|bca|intern|stipend|paid|unpaid|employment", line, re.I)
            )[:3000],
            "deterministic_match": j.match_breakdown,
        } for j in batch]

        n = start // batch_size + 1
        try:
            raw = provider.complete(
                model, SCREEN_SYSTEM,
                f"CANDIDATE PROFILE:\n{profile_blob}\n\n"
                f"JOBS:\n{json.dumps(payload, ensure_ascii=False)}",
                SCREEN_MAX_TOKENS, json_mode=True,
            )
            results = {}
            for r in _as_list(parse_json(raw)):
                jid = r.get("job_id")
                if jid:
                    results[str(jid)] = r
        except (LLMError, ValueError, KeyError, TypeError) as e:
            print(f"  ! screen batch {n} failed ({type(e).__name__}: {e}) — skipping")
            continue

        for j in batch:
            r = results.get(j.job_id)
            if not r:
                continue
            try:
                ai_score = max(0.0, min(10.0, float(r.get("score", 0))))
            except (TypeError, ValueError):
                ai_score = 0.0
            if j.match_score is not None:
                final_score = round((j.match_score / 10.0) * 0.65 + ai_score * 0.35, 1)
                if j.match_breakdown.get("hard_disqualifier"):
                    final_score = min(final_score, 4.9)
                elif j.match_breakdown.get("experience_status") == "unknown":
                    # Unknown experience eligibility is not proof of fresher fit.
                    final_score = min(final_score, 6.9)
                j.match_breakdown["ai_score"] = ai_score
                j.match_breakdown["final_score"] = final_score
                j.score = final_score
            else:
                j.score = ai_score
            ai_reason = str(r.get("reason", "")).strip()
            if j.match_score is not None:
                matched = ", ".join(j.match_breakdown.get("matched_skills", [])[:4])
                j.reason = (f"{ai_reason} Deterministic match: {j.match_score:.0f}/100"
                            + (f"; skills: {matched}." if matched else ".")).strip()
            else:
                j.reason = ai_reason
            screened.append(j)

        print(f"  screened {len(screened)}/{len(jobs)}")

    # Return only jobs with an actual model result. Unscored jobs must remain
    # eligible for the next run instead of being permanently deduplicated.
    return screened


# ------------------------------------------------------------------ draft ---

DRAFT_SYSTEM = """You prepare an application kit for one job.

Hard rule: never invent experience. Every claim must trace to something in the
candidate profile. If the profile does not support a claim, it goes in `gaps`,
not in a bullet.

Return ONLY a JSON object, no prose:
{
  "fit_summary": str,          // 2 sentences: why this is worth their time
  "tailored_bullets": [str],   // 3-4 resume bullets rewritten for THIS job,
                               // using only real experience from the profile,
                               // each with a concrete artefact or number
  "gaps": [str],               // 1-3 honest gaps, each with how to address it
  "cover_note": str,           // 120-160 words. Plain. No "I am writing to
                               // express my interest", no "I am excited to",
                               // no flattery about the company's mission.
                               // Open with a concrete reason they fit this role.
  "questions_to_ask": [str]    // 2 sharp questions that show they read the JD
}"""


def draft(jobs: list[Job], profile: dict, jd_chars: int = 6000,
          provider: Provider | None = None, model: str | None = None) -> list[Job]:
    """Stage 2: full kit for the shortlist. One call per job, best model."""
    if provider is None or model is None:
        provider, model = resolve("draft")
    profile_blob = json.dumps(profile, ensure_ascii=False)

    for j in jobs:
        try:
            raw = provider.complete(
                model, DRAFT_SYSTEM,
                f"CANDIDATE PROFILE:\n{profile_blob}\n\n"
                f"JOB: {j.title} at {j.company} ({j.location or 'location not stated'})\n"
                f"URL: {j.url}\n\n{j.description[:jd_chars]}",
                DRAFT_MAX_TOKENS, json_mode=True,
            )
            kit = parse_json(raw)
            if not isinstance(kit, dict):
                raise ValueError("draft did not return a JSON object")
            # Normalise so the digest template never has to guess.
            j.draft = {
                "fit_summary": str(kit.get("fit_summary") or ""),
                "tailored_bullets": [str(b) for b in (kit.get("tailored_bullets") or [])],
                "gaps": [str(g) for g in (kit.get("gaps") or [])],
                "cover_note": str(kit.get("cover_note") or ""),
                "questions_to_ask": [str(q) for q in (kit.get("questions_to_ask") or [])],
            }
            print(f"  drafted {j.title} @ {j.company}")
        except (LLMError, ValueError, KeyError, TypeError) as e:
            print(f"  ! draft failed for {j.job_id} ({type(e).__name__}: {e})")
            j.draft = {k: ("" if k in ("fit_summary", "cover_note") else []) for k in DRAFT_KEYS}

    return jobs


# ------------------------------------------------- offline scorer (no API) ---

def keyword_screen(jobs: list[Job], profile: dict, **_) -> list[Job]:
    """Offline deterministic matching mode; no API key or network required."""
    from .matching import match_jobs

    ranked = match_jobs(jobs, profile)
    for job in ranked:
        job.score = round((job.match_score or 0.0) / 10.0, 1)
        if job.match_breakdown.get("experience_status") == "unknown":
            job.score = min(job.score, 6.9)
        matched = ", ".join(job.match_breakdown.get("matched_skills", [])[:5])
        job.reason = (
            f"Deterministic match {job.match_score:.0f}/100; "
            f"matched skills: {matched or 'none'}."
        )
    return ranked
