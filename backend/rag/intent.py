"""Query intent classification — runs BEFORE retrieval.

Short queries ("CL", "VL", "total leaves") embed poorly and retrieve near-random
chunks. We first classify the query into an intent so retrieval knows *what* the
user wants:

* ``category``  – a specific leave type (Casual, Vacation, ...). Filter/boost to it.
* ``summary``  – an aggregate ("total leaves", "leaves in a year"). Gather one
  chunk per leave category and consolidate.
* ``general``  – anything else. Plain hybrid retrieval.

The query is also *expanded* with category names/keywords so the dense and sparse
retrievers get a much stronger signal than a 1–2 token query alone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from backend.rag.categories import ENTITLEMENT_CATEGORIES, LEAVE_CATEGORIES, LEAVE_SUMMARY


@dataclass(slots=True)
class Intent:
    name: str  # "category" | "summary" | "general"
    categories: list[str] = field(default_factory=list)
    expanded_query: str = ""

    @property
    def is_summary(self) -> bool:
        return self.name == "summary"


# Phrases that signal the user wants the *whole* leave picture, not one type.
_SUMMARY_PHRASES = [
    "total leave",
    "total leaves",
    "all leave",
    "all leaves",
    "leaves in a year",
    "leave in a year",
    "leaves in year",
    "leaves per year",
    "annual leave",
    "leave entitlement",
    "leave entitlements",
    "leave balance",
    "leave quota",
    "leave summary",
    "types of leave",
    "type of leave",
    "list of leaves",
    "available leave",
    "available leaves",
    "how many leave",
    "how many leaves",
    "number of leaves",
    "leaves do i get",
    "leave do i get",
    "leaves am i entitled",
]

# Regex catch-all: (total|all|how many|number of|list) ... leave(s)
_SUMMARY_RE = re.compile(
    r"\b(total|all|how\s+many|number\s+of|list\s+of|available|annual)\b.*\bleave", re.IGNORECASE
)


# Domain-specific single-word hints (in this policy "summer"/"winter" leave = VL).
_TOKEN_HINTS = {
    "summer": "Vacation Leave",
    "winter": "Vacation Leave",
    "vacation": "Vacation Leave",
    "sick": "Medical Leave",
    "maternity": "Maternity Leave",
    "paternity": "Paternity Leave",
}


def _match_categories(query: str) -> list[str]:
    """Return leave categories explicitly referenced by the query."""
    q = query.lower()
    tokens = set(re.findall(r"[a-z][a-z-]*", q))
    found: list[str] = []
    for category, spec in LEAVE_CATEGORIES.items():
        hit = any(phrase in q for phrase in spec["phrases"])
        if not hit:
            for acronym in spec["acronyms"]:
                if re.search(rf"\b{re.escape(acronym)}\b", q) or acronym in tokens:
                    hit = True
                    break
        if hit and category not in found:
            found.append(category)
    for token, category in _TOKEN_HINTS.items():
        if token in tokens and category not in found:
            found.append(category)
    return found


# Keywords appended to every leave query so retrieval has a strong lexical anchor.
_LEAVE_ANCHORS = "leave entitlement policy days eligibility"


def _expand_for_categories(query: str, categories: list[str]) -> str:
    extra: list[str] = []
    for category in categories:
        extra.append(category)
        spec = LEAVE_CATEGORIES.get(category, {})
        extra.extend(spec.get("phrases", []))
        extra.extend(spec.get("acronyms", []))
    return f"{query} {' '.join(extra)} {_LEAVE_ANCHORS}".strip()


def _expand_for_summary(query: str) -> str:
    names = " ".join(ENTITLEMENT_CATEGORIES)
    return f"{query} leave entitlement summary annual leaves {names}".strip()


def classify_intent(query: str) -> Intent:
    q = (query or "").strip()
    low = q.lower()

    # 1) Summary / aggregate intent.
    if any(phrase in low for phrase in _SUMMARY_PHRASES) or _SUMMARY_RE.search(low):
        return Intent(
            name="summary",
            categories=list(ENTITLEMENT_CATEGORIES),
            expanded_query=_expand_for_summary(q),
        )

    # 2) Specific leave category intent.
    categories = _match_categories(low)
    if categories:
        # A bare/short leave mention with no other qualifier and multiple
        # categories also reads as a summary ("leaves?"). Single category -> category intent.
        return Intent(
            name="category",
            categories=categories,
            expanded_query=_expand_for_categories(q, categories),
        )

    # 3) Generic leave question with no specific type -> treat as summary so the
    # user gets the full entitlement picture rather than one arbitrary chunk.
    if re.search(r"\bleaves?\b", low):
        return Intent(
            name="summary",
            categories=list(ENTITLEMENT_CATEGORIES),
            expanded_query=_expand_for_summary(q),
        )

    # 4) Not about leave at all.
    return Intent(name="general", categories=[], expanded_query=q)


__all__ = ["Intent", "classify_intent", "LEAVE_SUMMARY"]
