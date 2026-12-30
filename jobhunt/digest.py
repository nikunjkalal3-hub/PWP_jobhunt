"""Build the daily HTML digest. Inline CSS only — Gmail strips <style> blocks."""
from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path

from .fetch import Job

BG = "#0f1115"
CARD = "#171a21"
LINE = "#262b36"
TEXT = "#e6e8ec"
MUTED = "#8b93a3"
ACCENT = "#7c9cff"


def _badge(score: float | None) -> str:
    s = score or 0
    color = "#3fb950" if s >= 8.5 else "#d29922" if s >= 7 else "#8b949e"
    return (f'<span style="background:{color};color:#0f1115;font-weight:700;'
            f'padding:3px 9px;border-radius:999px;font-size:13px;">{s:.1f}</span>')


def _bullets(items: list[str]) -> str:
    if not items:
        return ""
    lis = "".join(
        f'<li style="margin:0 0 6px 0;color:{TEXT};font-size:14px;line-height:1.5;">'
        f'{html.escape(str(i))}</li>' for i in items)
    return f'<ul style="margin:8px 0 0 0;padding-left:18px;">{lis}</ul>'


def _section(label: str, body: str) -> str:
    if not body:
        return ""
    return (f'<div style="margin-top:14px;">'
            f'<div style="color:{MUTED};font-size:11px;letter-spacing:.09em;'
            f'text-transform:uppercase;font-weight:700;">{label}</div>{body}</div>')


def _card(j: Job) -> str:
    d = j.draft or {}
    meta = " · ".join(x for x in [
        j.company, j.location or "—", j.ats,
        f"published {j.posted_at[:10]}" if j.posted_at else "publication date unknown",
        f"salary: {j.salary}" if j.salary else "salary not disclosed",
    ] if x)

    para = lambda t: (f'<p style="margin:8px 0 0 0;color:{TEXT};font-size:14px;'
                      f'line-height:1.6;">{html.escape(t)}</p>') if t else ""

    breakdown = j.match_breakdown or {}
    match_rows = [
        f"Role relevance: {breakdown.get('role_relevance', 0):.0f}/20",
        f"Java/skill match: {breakdown.get('skill_match', 0):.0f}/25",
        f"Backend responsibilities: {breakdown.get('backend_responsibilities', 0):.0f}/20",
        f"Fresher suitability: {breakdown.get('fresher_suitability', 0):.0f}/20",
        f"Location: {breakdown.get('location', 0):.0f}/10",
        f"Project evidence: {breakdown.get('project_evidence', 0):.0f}/5",
    ] if breakdown else []
    matched = breakdown.get("matched_skills") or []
    if matched:
        match_rows.append("Matched skills: " + ", ".join(matched[:8]))
    experience = breakdown.get("experience_status")
    if experience:
        match_rows.append("Experience requirement: " + (
            "none / fresher stated" if experience == "verified_fresher" else str(experience)))
    if breakdown.get("total") is not None:
        match_rows.append(f"Match score: {breakdown['total']:.0f}/100")
    eligibility = breakdown.get("eligibility_status")
    if eligibility:
        match_rows.append("Eligibility: " + str(eligibility).replace("_", " "))
    match_rows.extend("Warning: " + str(flag) for flag in (breakdown.get("warnings") or []))
    match_html = _section("Match breakdown", _bullets(match_rows))

    cover = d.get("cover_note")
    cover_html = ""
    if cover:
        cover_html = _section("Cover note (edit before sending)",
            f'<div style="margin-top:8px;padding:12px;background:#0d1017;'
            f'border:1px solid {LINE};border-radius:8px;color:{TEXT};font-size:14px;'
            f'line-height:1.6;white-space:pre-wrap;">{html.escape(cover)}</div>')

    return f"""
<div style="background:{CARD};border:1px solid {LINE};border-radius:12px;padding:18px;margin-bottom:14px;">
  <div style="display:flex;justify-content:space-between;align-items:flex-start;">
    <div style="font-size:17px;font-weight:700;color:{TEXT};">{html.escape(j.title)}</div>
    <div style="padding-left:12px;">{_badge(j.score)}</div>
  </div>
  <div style="color:{MUTED};font-size:13px;margin-top:5px;">{html.escape(meta)}</div>
  <div style="display:inline-block;margin-top:8px;padding:3px 8px;border-radius:999px;background:#262b36;color:{TEXT};font-size:11px;font-weight:700;">{"Posted in last 24 hours" if j.freshness_bucket == "last_24_hours" else "Posted 2–7 days ago"}</div>
  {para(j.reason or "")}
  {match_html}
  {_section("Why it fits", para(d.get("fit_summary", "")))}
  {_section("Resume bullets for this role", _bullets(d.get("tailored_bullets", [])))}
  {_section("Honest gaps", _bullets(d.get("gaps", [])))}
  {cover_html}
  {_section("Ask them", _bullets(d.get("questions_to_ask", [])))}
  <div style="margin-top:16px;">
    <a href="{html.escape(j.url)}" style="display:inline-block;background:{ACCENT};
       color:#0f1115;font-weight:700;font-size:14px;text-decoration:none;
       padding:10px 18px;border-radius:8px;">Open &amp; apply →</a>
    <span style="color:{MUTED};font-size:11px;margin-left:10px;">{html.escape(j.job_id)}</span>
  </div>
</div>"""


def _links(label: str, jobs: list[Job]) -> str:
    if not jobs:
        return ""
    rows = "".join(
        f'<li style="margin:0 0 8px 0;color:{TEXT};font-size:13px;">'
        f'<a href="{html.escape(j.url)}" style="color:{ACCENT};">{html.escape(j.title)}</a> · '
        f'{html.escape(j.company)} · {html.escape(j.location or "location unknown")}'
        + (f' · {html.escape("; ".join(j.match_flags or j.review_flags))}'
           if (j.match_flags or j.review_flags) else "") + "</li>" for j in jobs)
    return (f'<h2 style="color:{TEXT};font-size:16px;margin:24px 0 10px;">{label} ({len(jobs)})</h2>'
            f'<ul style="padding-left:18px;">{rows}</ul>')


def build(jobs: list[Job], scanned: int, candidates: int, stats: dict,
          review: list[Job] | None = None, seen: list[Job] | None = None,
          health: dict | None = None) -> tuple[str, str]:
    review, seen = review or [], seen or []
    broken = {k: v for k, v in (health or {}).items() if v[0] in ("failed", "rate_limited")}
    today = datetime.now().strftime("%d %b %Y")
    subject = (f"{len(jobs)} job{'s' if len(jobs) != 1 else ''} worth your time — {today}"
               if jobs else f"No new eligible jobs, {len(review)} to review — {today}" if review
               else f"No new matches today — {today}")

    if jobs:
        fresh = [j for j in jobs if j.freshness_bucket != "last_7_days"]
        recent = [j for j in jobs if j.freshness_bucket == "last_7_days"]
        sections = []
        if fresh:
            sections.append(
                f'<h2 style="color:{TEXT};font-size:16px;margin:20px 0 10px;">'
                f'New in the last 24 hours ({len(fresh)})</h2>'
                + "".join(_card(j) for j in fresh)
            )
        if recent:
            sections.append(
                f'<h2 style="color:{TEXT};font-size:16px;margin:24px 0 10px;">'
                f'Recent opportunities · 2–7 days old ({len(recent)})</h2>'
                + "".join(_card(j) for j in recent)
            )
        body = "".join(sections)
    else:
        body = (f'<div style="background:{CARD};border:1px solid {LINE};border-radius:12px;'
                f'padding:24px;color:{MUTED};font-size:14px;">Scanned {scanned} postings, '
                f'no listings cleared the current role, location, date and fit filters. Check the workflow funnel for the rejection breakdown.</div>')

    body += _links("Needs your manual review", review)
    body += _links("Seen in an earlier digest, still open", seen)
    if broken:
        items = "".join(f"<li>{html.escape(k)}: {v[0].replace('_', ' ')} {html.escape(v[1])}</li>"
                        for k, v in sorted(broken.items()))
        body += (f'<div style="color:#d29922;font-size:13px;margin-top:18px;">Source problems '
                 f'(results are incomplete):<ul>{items}</ul></div>')

    html_doc = f"""<!doctype html><html><body style="margin:0;padding:20px;background:{BG};
font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
<div style="max-width:640px;margin:0 auto;">
  <div style="color:{TEXT};font-size:22px;font-weight:800;">Your job digest</div>
  <div style="color:{MUTED};font-size:13px;margin:6px 0 20px 0;">
    {today} · scanned {scanned} postings · {candidates} passed filters ·
    {len(jobs)} made the cut ({sum(j.freshness_bucket != "last_7_days" for j in jobs)} in 24h, {sum(j.freshness_bucket == "last_7_days" for j in jobs)} older)<br>
    tracker: {stats.get('tracked', 0)} seen · {stats.get('applied', 0)} applied
  </div>
  {body}
  <div style="color:{MUTED};font-size:11px;line-height:1.6;margin-top:18px;
       border-top:1px solid {LINE};padding-top:14px;">
    Drafts are starting points, not send-ready. Read the JD, edit the note,
    then submit it yourself.
  </div>
</div></body></html>"""
    return subject, html_doc


def write(html_doc: str, path: str | Path = "out/digest.html") -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html_doc, encoding="utf-8")
    return path
