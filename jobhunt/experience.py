"""Experience requirement parsing shared by filtering and matching.

The candidate is a zero-professional-experience fresher. Any positive years
requirement is unsuitable, even when "preferred". Anything this module cannot
decide goes to manual review rather than being accepted or rejected.
"""
from __future__ import annotations

import re

_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten".split())}
_N = r"(?:\d+(?:\.\d+)?|" + "|".join(_WORDS) + r")"
_MENTION = re.compile(
    rf"(?<![\w.])({_N})\s*(\+)?\s*(?:(?:-|–|—|to)\s*({_N})\s*(\+)?\s*)?"
    r"(?:\(\s*\d+\s*\)\s*)?(?:years?|yrs?)\b", re.I)
# Text around a number that shows it is not about the candidate's experience.
_NOT_AGE = re.compile(r"^\W*(?:old\b|of age\b)", re.I)
_DEGREE = re.compile(r"^\W*(?:full[- ]time\s+)?(?:(?:engineering|bachelor'?s?|undergraduate)\s+)?"
                     r"(?:degree|course|program(?:me)?\b|diploma)|^\W*(?:bond|service agreement|warranty)", re.I)
_HISTORY_BEFORE = re.compile(
    r"\b(?:for|in the (?:last|past|next)|last|past|next|our|company has|we have|we've|"
    r"founded|since|serving)\s+(?:(?:over|more than|nearly|almost)\s+)?$", re.I)
_HISTORY_AFTER = re.compile(r"^\W*(?:ago\b|in business\b|in the (?:industry|market)\b)", re.I)
_CUE = re.compile(r"\b(?:experience|exp|hands[- ]on|development|developing|programming|"
                  r"working|professional|industry|minimum|min|at least|required|preferred|"
                  r"desired|mandatory|software|java)\b", re.I)
UNSPECIFIED_REQUIRED = re.compile(
    r"\b(?:prior|previous|professional|industry|work)\s+experience\s+"
    r"(?:is\s+)?(?:required|mandatory|essential)\b|"
    r"\b(?:required|mandatory|essential)\s+(?:prior|previous|professional|"
    r"industry|work)\s+experience\b", re.I)
_ZERO = re.compile(
    r"\b(?:freshers?|no (?:prior |previous |work |professional )?experience (?:is )?(?:required|needed|necessary)|"
    r"(?:zero|0)\s*(?:years?|yrs?)|entry[- ]level|new[- ]grad(?:uate)?s?|"
    r"graduates? (?:candidates? )?(?:may|can) apply|(?:recent|fresh) graduates?|graduate engineer trainee)\b", re.I)


def _value(token: str) -> float:
    return float(_WORDS.get(token.lower(), token))


def _scan(text: str) -> tuple[list[float], list[str]]:
    """Return (upper bounds of requirements, unclear year mentions)."""
    required, unclear = [], []
    for m in _MENTION.finditer(text or ""):
        before = text[max(0, m.start() - 60):m.start()]
        after = text[m.end():m.end() + 90]
        if _NOT_AGE.search(after) or _DEGREE.search(after):
            continue
        cue_before = _CUE.search(re.split(r"[.\n;]", before)[-1])
        cue_after = _CUE.search(re.split(r"[.\n;]", after)[0])
        history = _HISTORY_BEFORE.search(before) or _HISTORY_AFTER.search(after)
        if history and not re.search(r"\b(?:experience|exp)\b", before[-30:] + after[:30], re.I):
            continue
        top = _value(m.group(3) or m.group(1))
        if cue_before or cue_after or m.group(2) or m.group(4) or m.group(3):
            required.append(top)
        elif top > 0:
            unclear.append(m.group(0))
    return required, unclear


def experience_year_mentions(text: str) -> list[float]:
    """Return the upper bound of each stated experience requirement."""
    return sorted(set(_scan(text)[0]))


def has_positive_experience_requirement(text: str) -> bool:
    """True when the listing states any positive years or requires prior experience."""
    return any(y > 0 for y in _scan(text)[0]) or bool(UNSPECIFIED_REQUIRED.search(text or ""))


def assess_experience(text: str) -> str:
    """'required' (reject), 'zero' (stated fresher-friendly) or 'unknown' (review)."""
    if has_positive_experience_requirement(text):
        return "required"
    if _scan(text)[1]:
        return "unknown"
    return "zero" if _ZERO.search(text or "") else "unknown"
