"""jobhunt CLI: profile -> fetch -> prefilter -> screen -> draft -> digest -> mail.

The browser helper pre-fills known fields but leaves final review and submission
to the candidate.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import io
import json
import os
import re
import sys
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from pathlib import Path

import yaml

from . import digest as digest_mod
from .apply import run_assisted_application
from . import llm, mailer
from .fetch import HEALTH, fetch_all, fetch_board
from .platforms import fetch_platforms
from .smartrecruiters import fetch_smartrecruiters
from .workday import fetch_workday
from .oracle import fetch_oracle
from .mock import fetch_all_mock
from .prefilter import prefilter
from .matching import match_jobs
from .enrichment import enrich_job_descriptions
from .providers import LLMError, resolve
from .store import Store

ROOT = Path(__file__).resolve().parent.parent


def _load_env(path: str = ".env") -> None:
    """Minimal .env reader so there is no python-dotenv dependency."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _cfg(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"config not found: {p}  (run from the project root)")
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def _load_profile(cfg: dict, allow_sample: bool) -> dict | None:
    path = Path(cfg.get("profile_file", "profile.json"))
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))

    sample = ROOT / "profile.example.json"
    if allow_sample and sample.exists():
        print(f"  ! {path} missing — using {sample.name} for this dry run.")
        print("    Build the real one: python -m jobhunt profile --resume resume.pdf")
        return json.loads(sample.read_text(encoding="utf-8"))

    print(f"missing {path} — run `python -m jobhunt profile --resume <file>` first")
    return None


# ---------------------------------------------------------------- email test --
def cmd_email_test(args) -> int:
    """Send one harmless test message without running the job-search pipeline."""
    try:
        mailer.send(
            "PWP_jobhunt SMTP test",
            "<html><body><h2>SMTP test successful</h2>"
            "<p>Your PWP_jobhunt Gmail delivery settings are working.</p>"
            "<p>This is a test message; no job applications were submitted.</p>"
            "</body></html>",
        )
    except Exception as exc:
        print(f"SMTP test failed ({type(exc).__name__}: {exc})")
        return 1
    print("SMTP test email sent successfully.")
    return 0


# ------------------------------------------------------------------ profile --
def cmd_profile(args) -> int:
    src = Path(args.resume)
    if not src.exists():
        print(f"resume not found: {src}")
        return 1
    is_pdf = src.suffix.lower() == ".pdf"

    try:
        provider, model = resolve("draft")
        print(f"reading {src.name} via {provider.name}/{model} ...")
        profile = llm.build_profile(
            resume_bytes=src.read_bytes() if is_pdf else None,
            resume_text=None if is_pdf else src.read_text(encoding="utf-8", errors="replace"),
            is_pdf=is_pdf, provider=provider, model=model,
        )
    except (LLMError, ValueError) as e:
        print(f"profile extraction failed: {e}")
        return 1

    Path(args.out).write_text(json.dumps(profile, indent=2, ensure_ascii=False),
                              encoding="utf-8")
    print(f"wrote {args.out}\n")
    print(json.dumps(profile, indent=2, ensure_ascii=False)[:900])
    return 0


def dedupe(jobs: list) -> list:
    """Deduplicate listings by canonical application URL or source job ID."""
    unique = {}
    for j in jobs:
        raw_url = (j.url or "").strip()
        if raw_url:
            parts = urlsplit(raw_url)
            query = sorted(
                (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                if not (
                    k.lower().startswith("utm_")
                    or k.lower() in {"ref", "gh_src"}
                )
            )
            canonical = urlunsplit((
                parts.scheme.lower(),
                parts.netloc.lower(),
                parts.path.rstrip("/"),
                urlencode(query),
                "",
            ))
            key = ("url", canonical)
        else:
            key = ("job_id", j.job_id)
        unique.setdefault(key, j)
    return list(unique.values())

def _record(store: Store, jobs: list, emailed: bool) -> None:
    for j in jobs:
        if j.score is None:
            j.score = round((j.match_score or 0) / 10, 1)
    store.record(jobs, emailed=emailed)


def cmd_verify_sources(args) -> int:
    """Probe company boards and report per-board rejection reasons."""
    cfg = _cfg(args.config)
    data = _cfg(cfg.get("companies_file", "companies.yaml"))
    if args.candidates_only:
        boards = data.get("candidate_companies") or []
    else:
        boards = (data.get("companies") or []) + (data.get("candidate_companies") or [])
    if not boards:
        print("no boards configured for this source audit")
        return 0

    cities = [c.lower() for c in cfg["filters"]["locations"]]
    reason_keys = [
        "company", "title", "relevance", "experience", "location",
        "internship", "unpaid", "stale", "unknown_date",
    ]
    sample_keys = ["title", "relevance", "experience", "location", "age"]
    fields = [
        "source", "status", "total", "india_target_city", "passing_filters",
        "dropped_company", "dropped_title", "dropped_relevance", "dropped_experience",
        "dropped_location", "dropped_internship", "dropped_unpaid",
        "dropped_stale", "dropped_unknown_date", "last_24h", "days_2_7",
        "sample_title", "sample_relevance", "sample_experience",
        "sample_location", "sample_age",
    ]
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(fields)

    for c in boards:
        key = f"{c['ats']}/{c['slug']}"
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            jobs = fetch_board(c["ats"], c["slug"], c.get("name"))
            india = [
                j for j in jobs
                if any(x in (j.location or "").lower() for x in cities + ["india"])
            ]
            passing = prefilter(india, dict(cfg["filters"], audit_file=None))

        output = captured.getvalue()
        summary = next(
            (line for line in output.splitlines() if "prefilter:" in line),
            "",
        )
        breakdown = re.search(
            r"dropped company=(\d+) title=(\d+) relevance=(\d+) experience=(\d+) "
            r"location=(\d+) internship=(\d+) unpaid=(\d+) "
            r"stale=(\d+) unknown_date=(\d+)",
            summary,
        )
        counts = list(breakdown.groups()) if breakdown else [""] * len(reason_keys)

        freshness = re.search(
            r"freshness tiers: last 24h=(\d+), 2-7 days=(\d+)", output
        )
        fresh_counts = list(freshness.groups()) if freshness else ["", ""]

        samples = {name: "" for name in sample_keys}
        for line in output.splitlines():
            match = re.search(r"filter sample \[([^]]+)\]: (.*)", line)
            if match and match.group(1) in samples:
                samples[match.group(1)] = match.group(2)

        status, detail = HEALTH.get(key, ("failed", ""))
        writer.writerow([
            key, f"{status} {detail}".strip(), len(jobs), len(india), len(passing),
            *counts, *fresh_counts, *(samples[name] for name in sample_keys),
        ])
    return 0


# ---------------------------------------------------------------------- run --
def cmd_run(args) -> int:
    cfg = _cfg(args.config)
    profile = _load_profile(cfg, allow_sample=args.mock)
    if profile is None:
        return 1
    store = Store(cfg.get("seen_file", "seen.json"))
    filters = cfg.get("filters", {}) or {}

    # ---- 1. fetch
    print("\n[1/5] fetching boards")
    if args.mock:
        jobs = fetch_all_mock()
    else:
        companies = _cfg(cfg.get("companies_file", "companies.yaml")).get("companies") or []
        # Direct employer ATS boards are supplemental; platform APIs and
        # authorised portal feeds must work even with an empty company list.
        jobs = fetch_all(companies, sources=cfg.get("sources", {}))
        sr_cfg = (cfg.get("sources", {}) or {}).get("smartrecruiters") or {}
        if sr_cfg.get("enabled", False):
            jobs.extend(fetch_smartrecruiters(list(sr_cfg.get("companies") or [])))
            jobs = list({job.job_id: job for job in jobs}.values())
        wd_cfg = (cfg.get("sources", {}) or {}).get("workday") or {}
        if wd_cfg.get("enabled", False):
            jobs.extend(fetch_workday(list(wd_cfg.get("boards") or [])))
            jobs = list({job.job_id: job for job in jobs}.values())
        oracle_cfg = (cfg.get("sources", {}) or {}).get("oracle") or {}
        if oracle_cfg.get("enabled", False):
            jobs.extend(fetch_oracle(list(oracle_cfg.get("boards") or [])))
            jobs = list({job.job_id: job for job in jobs}.values())
        # Search India-wide job aggregators after direct ATS feeds. Each result
        # retains platform attribution, employer and original application URL.
        jobs.extend(fetch_platforms(cfg.get("sources", {})))
        jobs = list({job.job_id: job for job in jobs}.values())
    if not args.mock:
        jobs = enrich_job_descriptions(
            jobs, filters, cfg.get('description_enrichment', {}) or {}
        )

    scanned = len(jobs)
    if not scanned:
        print("no postings fetched — continuing so configured source health is still reported")

    fetched_jobs = list(jobs)

    # ---- 2. prefilter + dedupe (deterministic, free, no LLM)
    print("\n[2/5] filtering")
    jobs = prefilter(jobs, filters)
    passed_filters = len(jobs)
    # Score the complete filtered sample before deduplication so every daily
    # run validates ranking against live postings, including already-seen ones.
    jobs = match_jobs(jobs, profile, filters)
    filtered_jobs = list(jobs)
    print("  deterministic matcher: ranked filtered live postings by role, skills, backend work, experience, location and project evidence")
    for job in jobs[:10]:
        details = job.match_breakdown
        matched = ", ".join(details.get("matched_skills", [])[:5]) or "no listed skills matched"
        warnings = "; ".join(details.get("warnings", [])[:2])
        print(f"  live match: {job.match_score:5.1f}/100 | {job.company} | {job.title} | skills: {matched}"
              + (f" | flags: {warnings}" if warnings else ""))
    everything = dedupe(jobs)
    jobs = store.unseen(everything)
    new_ids = {j.job_id for j in jobs}
    seen_before = [j for j in everything if j.job_id not in new_ids]

    # Full-funnel audit: one row per fetched posting, including early rejects.
    audit_path = Path(filters.get("audit_file", "out/filter_audit.csv"))
    pipeline_path = Path(cfg.get("pipeline_audit_file", "out/pipeline_audit.csv"))
    try:
        with audit_path.open(encoding="utf-8", newline="") as handle:
            audit_rows = list(csv.DictReader(handle))
    except FileNotFoundError:
        audit_rows = []
    filtered_by_id = {j.job_id: j for j in filtered_jobs}
    unique_ids = {j.job_id for j in everything}
    seen_ids = {j.job_id for j in seen_before}
    for row in audit_rows:
        job = filtered_by_id.get(row.get("job_id", ""))
        row["match_score"] = ""
        row["eligibility_status"] = ""
        row["experience_status"] = ""
        row["hard_disqualifier"] = ""
        row["matched_skills"] = ""
        row["pipeline_status"] = row.get("decision", "rejected")
        if job is not None:
            breakdown = job.match_breakdown or {}
            row["match_score"] = breakdown.get("total", "")
            row["eligibility_status"] = breakdown.get("eligibility_status", "")
            row["experience_status"] = breakdown.get("experience_status", "")
            row["hard_disqualifier"] = breakdown.get("hard_disqualifier", False)
            row["matched_skills"] = "; ".join(breakdown.get("matched_skills", []))
            if job.job_id not in unique_ids:
                row["pipeline_status"] = "duplicate"
            elif job.job_id in seen_ids:
                row["pipeline_status"] = "already_seen"
            elif breakdown.get("eligibility_status") == "eligible":
                row["pipeline_status"] = "eligible"
            elif breakdown.get("hard_disqualifier"):
                row["pipeline_status"] = "ineligible"
            else:
                row["pipeline_status"] = "manual_review"
        row["review_reasons"] = "; ".join(
            (job.match_breakdown or {}).get("warnings", []) if job else []
        )
    pipeline_path.parent.mkdir(parents=True, exist_ok=True)
    audit_fields = list(dict.fromkeys(
        [key for row in audit_rows for key in row]
        + ["match_score", "eligibility_status", "experience_status", "hard_disqualifier",
           "matched_skills", "pipeline_status", "review_reasons"]
    ))
    with pipeline_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=audit_fields)
        writer.writeheader()
        writer.writerows(audit_rows)
    duplicate_count = len(filtered_jobs) - len(everything)
    eligibility_counts = {
        status: sum(1 for j in filtered_jobs
                    if (j.match_breakdown or {}).get("eligibility_status") == status)
        for status in ("eligible", "needs_review", "ineligible")
    }

    # Source contribution report: distinguish volume from genuinely new,
    # filter-passing opportunities. Aggregators are grouped by platform; other feeds by employer + ATS.
    source_metrics: dict[str, dict[str, int]] = {}
    unique_by_source: dict[str, set[str]] = {}
    for job in fetched_jobs:
        source_key = (
            job.ats if job.ats in {"adzuna", "jooble", "youth4work"}
            else f"{job.ats}/{job.company}"
        )
        metrics = source_metrics.setdefault(source_key, {
            "fetched": 0, "unique": 0, "passed_filters": 0,
            "new": 0, "manual_review": 0, "eligible": 0,
        })
        metrics["fetched"] += 1
        unique_by_source.setdefault(source_key, set()).add(job.job_id)
    for source_key, ids in unique_by_source.items():
        source_metrics[source_key]["unique"] = len(ids)
    for job in filtered_jobs:
        source_key = (
            job.ats if job.ats in {"adzuna", "jooble", "youth4work"}
            else f"{job.ats}/{job.company}"
        )
        metrics = source_metrics.setdefault(source_key, {
            "fetched": 0, "unique": 0, "passed_filters": 0,
            "new": 0, "manual_review": 0, "eligible": 0,
        })
        metrics["passed_filters"] += 1
        if job.job_id in new_ids:
            metrics["new"] += 1
        status = (job.match_breakdown or {}).get("eligibility_status")
        if status == "needs_review":
            metrics["manual_review"] += 1
        elif status == "eligible":
            metrics["eligible"] += 1
    # Query-level Youth4work yield: these rows expose which exact search terms
    # generate unique, filter-passing and genuinely new postings.
    for job in fetched_jobs:
        if job.ats != "youth4work" or not job.source_query:
            continue
        source_key = f"youth4work/query:{job.source_query}"
        metrics = source_metrics.setdefault(source_key, {
            "fetched": 0, "unique": 0, "passed_filters": 0,
            "new": 0, "manual_review": 0, "eligible": 0,
        })
        metrics["fetched"] += 1
        unique_by_source.setdefault(source_key, set()).add(job.job_id)
    for source_key, ids in unique_by_source.items():
        if source_key.startswith("youth4work/query:"):
            source_metrics[source_key]["unique"] = len(ids)
    for job in filtered_jobs:
        if job.ats != "youth4work" or not job.source_query:
            continue
        source_key = f"youth4work/query:{job.source_query}"
        metrics = source_metrics[source_key]
        metrics["passed_filters"] += 1
        if job.job_id in new_ids:
            metrics["new"] += 1
        status = (job.match_breakdown or {}).get("eligibility_status")
        if status == "needs_review":
            metrics["manual_review"] += 1
        elif status == "eligible":
            metrics["eligible"] += 1

    # Include configured boards even when they returned zero postings. Without
    # these rows, an absent source (e.g. PhonePe returning no candidates) is
    # invisible in the report and can be mistaken for a source that was never run.
    configured_companies = _cfg(cfg.get("companies_file", "companies.yaml"))
    health_by_source: dict[str, str] = {}
    for board in configured_companies.get("companies") or []:
        source_key = f"{board['ats']}/{board.get('name') or board['slug']}"
        health_by_source[source_key] = f"{board['ats']}/{board['slug']}"
        source_metrics.setdefault(source_key, {
            "fetched": 0, "unique": 0, "passed_filters": 0,
            "new": 0, "manual_review": 0, "eligible": 0,
        })

    sr_cfg = (cfg.get("sources", {}) or {}).get("smartrecruiters") or {}
    for board in sr_cfg.get("companies") or []:
        source_key = f"smartrecruiters/{board.get('name') or board['slug']}"
        health_by_source[source_key] = f"smartrecruiters/{board['slug']}"
        source_metrics.setdefault(source_key, {
            "fetched": 0, "unique": 0, "passed_filters": 0,
            "new": 0, "manual_review": 0, "eligible": 0,
        })

    for platform in ("adzuna", "jooble"):
        if platform in (cfg.get("sources", {}) or {}):
            source_key = platform
            health_by_source[source_key] = platform
            source_metrics.setdefault(source_key, {
                "fetched": 0, "unique": 0, "passed_filters": 0,
                "new": 0, "manual_review": 0, "eligible": 0,
            })

    for source_key, metrics in source_metrics.items():
        ats = source_key.split("/", 1)[0]
        health_key = health_by_source.get(
            source_key,
            ats if ats in {"youth4work", "jobsforceindia", "adzuna", "jooble"} else source_key,
        )
        status, detail = HEALTH.get(health_key, ("not_reported", ""))
        metrics["source_status"] = status
        metrics["source_detail"] = detail

    contribution_path = Path(cfg.get("source_contributions_file", "out/source_contributions.csv"))
    contribution_path.parent.mkdir(parents=True, exist_ok=True)
    with contribution_path.open("w", encoding="utf-8", newline="") as handle:
        fields = ["source", "source_status", "source_detail", "fetched", "unique",
                  "passed_filters", "new", "manual_review", "eligible"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for source_key, metrics in sorted(
            source_metrics.items(), key=lambda item: (-item[1]["new"], -item[1]["passed_filters"], item[0])
        ):
            writer.writerow({"source": source_key, **metrics})
    print(f"  source contribution report: {contribution_path} ({len(source_metrics)} sources)")
    print(
        f"  eligibility breakdown: eligible={eligibility_counts['eligible']}, "
        f"manual_review={eligibility_counts['needs_review']}, "
        f"ineligible={eligibility_counts['ineligible']}"
    )
    print(
        f"  full funnel: fetched={scanned}, prefilter_passed={len(filtered_jobs)}, "
        f"duplicates={duplicate_count}, previously_seen={len(seen_before)}, "
        f"new={len(jobs)}; audit={pipeline_path}"
    )
    print(f"  not yet emailed: {len(jobs)}")
    candidates = len(jobs)
    # Uncertain listings never compete with eligible ones for a score cut-off.
    review = [j for j in jobs if j.match_breakdown.get("eligibility_status") != "eligible"
              and not j.match_breakdown.get("hard_disqualifier")]
    jobs = [j for j in jobs if j.match_breakdown.get("eligibility_status") == "eligible"]
    print(f"  eligible: {len(jobs)}, manual review: {len(review)}")
    if args.limit:
        jobs = jobs[:args.limit]
        print(f"  --limit {args.limit} applied")

    if not jobs:
        subject, doc = digest_mod.build([], scanned, candidates, store.stats(),
                                        review=review, seen=seen_before, health=HEALTH)
        path = digest_mod.write(doc, cfg.get("digest_file", "out/digest.html"))
        sent = False
        if args.send:
            try:
                mailer.send(subject, doc)
                sent = True
            except Exception as e:
                print(f"  ! email failed ({type(e).__name__}: {e}) — digest still on disk")
                return 1
        _record(store, review, sent)
        csv_path = store.export_csv(cfg.get("tracker_csv", "out/tracker.csv"))
        print(f"\nno new eligible jobs. preview: {path}")
        print(f"tracker: {csv_path}")
        return 0

    # ---- 3. screen
    scorer = "keyword" if args.scorer == "keyword" else "llm"
    if scorer == "keyword":
        print(f"\n[3/5] screening {len(jobs)} jobs (deterministic matcher)")
        llm.keyword_screen(jobs, profile)
        screened_jobs = jobs
    else:
        try:
            provider, model = resolve("screen")
            print(f"\n[3/5] screening {len(jobs)} jobs via {provider.name}/{model}")
            screened_jobs = llm.screen(jobs, profile,
                                       batch_size=int(cfg.get("screen_batch_size", 8)),
                                       jd_chars=int(cfg.get("screen_jd_chars", 1400)),
                                       provider=provider, model=model)
        except LLMError as e:
            print(f"  ! LLM screening unavailable: {e}")
            screened_jobs = []

    # Jobs the model did not score are shown for review, never dropped.
    scored = {j.job_id for j in screened_jobs}
    unscored = [j for j in jobs if j.job_id not in scored]
    for j in unscored:
        j.match_flags = j.match_flags + ["AI screening unavailable"]

    threshold = float(cfg.get("score_threshold", 7.0))
    for job in screened_jobs:
        print(f"  screen result: {job.score:.1f}/10 | {job.company} | "
              f"{job.title} | {job.reason or 'no reason returned'}")
    top_n = int(cfg.get("max_per_digest", 5))
    ranked = sorted(
        [j for j in screened_jobs if (j.score or 0) >= threshold],
        key=lambda j: (j.freshness_bucket == "last_7_days", -(j.score or 0)),
    )
    shortlist = ranked[:top_n]
    # Eligible jobs below the threshold or over the cap stay visible.
    picked = {j.job_id for j in shortlist}
    others = [j for j in screened_jobs if j.job_id not in picked]
    for j in others:
        j.match_flags = j.match_flags + [f"Eligible; score {j.score:.1f}/10, not in top picks"]
    review = others + unscored + review
    print(f"  {len(shortlist)} scored >= {threshold}")

    # ---- 4. draft
    print(f"\n[4/5] drafting kits for {len(shortlist)}")
    if not shortlist:
        print("  nothing cleared the threshold")
    elif scorer == "keyword" or args.no_draft:
        print("  skipped (keyword scorer / --no-draft)")
    else:
        try:
            provider, model = resolve("draft")
            print(f"  via {provider.name}/{model}")
            llm.draft(shortlist, profile,
                      jd_chars=int(cfg.get("draft_jd_chars", 6000)),
                      provider=provider, model=model)
        except LLMError as e:
            print(f"  ! drafting unavailable: {e}")

    # ---- 5. digest
    print("\n[5/5] digest")
    subject, doc = digest_mod.build(shortlist, scanned, candidates, store.stats(),
                                    review=review, seen=seen_before, health=HEALTH)
    path = digest_mod.write(doc, cfg.get("digest_file", "out/digest.html"))
    print(f"  wrote {path}")

    sent = False
    if args.send:
        try:
            mailer.send(subject, doc)
            sent = True
        except Exception as e:  # bad app password, blocked port, offline
            print(f"  ! email failed ({type(e).__name__}: {e}) — digest still on disk")
            # Keep these jobs retryable; the next run must try delivery again.
            return 1
    else:
        print("  --send not passed, email skipped")

    _record(store, shortlist + review, sent)
    csv_path = store.export_csv(cfg.get("tracker_csv", "out/tracker.csv"))

    print(f"\nfunnel: {scanned} scanned -> {passed_filters} passed filters "
          f"-> {candidates} new -> {len(shortlist)} in digest")
    print(f"subject: {subject}")
    print(f"tracker: {store.stats()}  ({csv_path})")
    return 0


# ------------------------------------------------------------------- misc --
def cmd_applied(args) -> int:
    store = Store(_cfg(args.config).get("seen_file", "seen.json"))
    ok = store.mark_applied(args.job_id)
    print("marked applied" if ok else f"unknown job_id: {args.job_id}")
    return 0 if ok else 1


def cmd_apply(args) -> int:
    cfg = _cfg(args.config)
    store = Store(cfg.get("seen_file", "seen.json"))
    row = store.data.get(args.job_id)
    if row is None:
        # GitHub Actions keeps seen.json in its cache; the downloadable
        # tracker CSV is the portable hand-off to the user's local machine.
        tracker = Path(cfg.get("tracker_csv", "out/tracker.csv"))
        if tracker.exists():
            with tracker.open(newline="", encoding="utf-8") as handle:
                row = next((dict(item) for item in csv.DictReader(handle)
                            if item.get("job_id") == args.job_id), None)
    if row is None:
        print(f"unknown job_id: {args.job_id}")
        print("If this job came from GitHub Actions, download and extract the latest workflow artifact first.")
        return 1
    profile_path = Path(cfg.get("profile_file", "profile.json"))
    if not profile_path.exists():
        print(f"missing {profile_path}; create it from your resume first")
        return 1
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    try:
        run_assisted_application(row, profile, resume=args.resume)
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        print(f"application assistant: {exc}")
        return 1
    return 0


def cmd_stats(args) -> int:
    cfg = _cfg(args.config)
    store = Store(cfg.get("seen_file", "seen.json"))
    print(json.dumps(store.stats(), indent=2))
    print(f"csv: {store.export_csv(cfg.get('tracker_csv', 'out/tracker.csv'))}")
    return 0


def main(argv=None) -> int:
    _load_env()
    p = argparse.ArgumentParser(
        prog="jobhunt",
        description="Personal job-search agent. Finds, drafts and safely assists applications.")
    p.add_argument("--config", default="config.yaml")
    sub = p.add_subparsers(dest="cmd", required=True)

    st = sub.add_parser("email-test", help="send a standalone SMTP test email")
    st.set_defaults(func=cmd_email_test)

    sp = sub.add_parser("profile", help="turn a resume into profile.json")
    sp.add_argument("--resume", required=True, help="path to a .pdf, .txt or .md resume")
    sp.add_argument("--out", default="profile.json")
    sp.set_defaults(func=cmd_profile)

    sr = sub.add_parser("run", help="run the daily pipeline")
    sr.add_argument("--mock", action="store_true", help="bundled fixtures, no network")
    sr.add_argument("--scorer", choices=["llm", "keyword", "claude"], default="llm",
                    help="keyword = offline stub, needs no API key ('claude' is an "
                         "alias for 'llm', kept for older docs)")
    sr.add_argument("--no-draft", action="store_true", help="skip the expensive stage")
    sr.add_argument("--send", action="store_true", help="actually email the digest")
    sr.add_argument("--limit", type=int, help="cap jobs sent to the LLM (cost guard)")
    sr.set_defaults(func=cmd_run)

    sa = sub.add_parser("applied", help="mark a job_id as applied")
    sa.add_argument("job_id")
    sa.set_defaults(func=cmd_applied)

    sap = sub.add_parser("apply", help="open a tracked job and safely prefill its application")
    sap.add_argument("job_id", help="job_id shown in the digest or tracker.csv")
    sap.add_argument("--resume", help="local PDF/DOCX resume path to upload")
    sap.set_defaults(func=cmd_apply)

    sv = sub.add_parser("verify-sources", help="check each company board (needs network)")
    sv.add_argument("--candidates-only", action="store_true",
                    help="probe only unverified candidate boards in companies.yaml")
    sv.set_defaults(func=cmd_verify_sources)

    ss = sub.add_parser("stats", help="tracker summary + CSV export")
    ss.set_defaults(func=cmd_stats)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
