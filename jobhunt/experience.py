"""Experience requirement parsing shared by filtering and matching.

The candidate is a zero-professional-experience fresher. Any explicit positive
years-of-experience requirement is therefore unsuitable, even when described
as preferred rather than mandatory.
"""
from __future__ import annotations

import re

_NUMBER = r"\d+(?:\.\d+)?"
_RANGE = re.compile(
    rf"\b({_NUMBER})\s*(?:-|–|—|to)\s*({_NUMBER})\s*\+?\s*(?:years?|yrs?)\b",
    re.I,
)
_SINGLE_PATTERNS = (
    re.compile(
        rf"\b({_NUMBER})\s*\+?\s*(?:years?|yrs?)\s*(?:of\s+)?"
        rf"(?:(?:professional|relevant|overall|work|hands[- ]on)\s+)?experience\b",
        re.I,
    ),
    re.compile(
        rf"\bexperience\s*(?:of|:|-)?\s*({_NUMBER})\s*\+?\s*(?:years?|yrs?)\b",
        re.I,
    ),
    re.compile(
        rf"\b({_NUMBER})\s*\+?\s*(?:years?|yrs?)\s+(?:preferred|desired|required|mandatory)\b",
        re.I,
    ),
    re.compile(
        rf"\b(?:minimum|min\.?|at least|more than|over)\s*"
        rf"({_NUMBER})\s*\+?\s*(?:years?|yrs?)\b",
        re.I,
    ),
)
UNSPECIFIED_REQUIRED = re.compile(
    r"\b(?:prior|previous|professional|industry|work)\s+experience\s+"
    r"(?:is\s+)?(?:required|mandatory|essential)\b|"
    r"\b(?:required|mandatory|essential)\s+(?:prior|previous|professional|"
    r"industry|work)\s+experience\b",
    re.I,
)


def experience_year_mentions(text: str) -> list[float]:
    """Return the upper bound of each stated experience range and single value."""
    source = text or ""
    values: set[float] = set()
    for match in _RANGE.finditer(source):
        values.add(float(match.group(2)))
    for pattern in _SINGLE_PATTERNS:
        for match in pattern.finditer(source):
            values.add(float(match.group(1)))
    return sorted(values)


def has_positive_experience_requirement(text: str) -> bool:
    """True when the listing states any positive years or requires prior experience."""
    return any(years > 0 for years in experience_year_mentions(text)) or bool(
        UNSPECIFIED_REQUIRED.search(text or "")
    )
