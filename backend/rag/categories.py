"""Leave-category taxonomy and classification.

A single HR leave policy document covers many distinct leave *categories*
(Casual, Earned, Medical, Vacation, ...). The retrieval pipeline tags every
chunk with its category so the system can (a) filter/boost by category for a
specific question ("CL", "VL") and (b) gather one chunk per category for a
summary question ("total leaves").

This module is schema-free: categories are *derived* from the section heading
and chunk text, so no database migration is required.
"""

from __future__ import annotations

import re

GENERAL = "General"
LEAVE_SUMMARY = "Leave Summary"

# Ordered by specificity. Each category lists the aliases/keywords that identify
# it. Acronyms (cl, vl, ...) are matched as whole tokens only; the longer phrases
# are matched as substrings.
LEAVE_CATEGORIES: dict[str, dict[str, list[str]]] = {
    "Casual Leave": {
        "acronyms": ["cl"],
        "phrases": ["casual leave"],
    },
    "Earned Leave": {
        "acronyms": ["el", "cel"],
        "phrases": ["earned leave", "converted earned leave", "privilege leave"],
    },
    "Medical Leave": {
        "acronyms": ["ml"],
        "phrases": ["medical leave", "sick leave"],
    },
    "Vacation Leave": {
        "acronyms": ["vl"],
        "phrases": ["vacation leave", "vacation holiday", "summer vacation", "winter vacation"],
    },
    "Compensatory Off": {
        "acronyms": ["c-off", "coff"],
        "phrases": ["compensatory off", "comp off", "compensatory leave"],
    },
    "Maternity Leave": {
        "acronyms": ["mal"],
        "phrases": ["maternity leave", "maternity benefit", "commissioning mother"],
    },
    "Paternity Leave": {
        "acronyms": [],
        "phrases": ["paternity leave"],
    },
    "Adoption Leave": {
        "acronyms": [],
        "phrases": ["adoption leave"],
    },
    "Duty Leave": {
        "acronyms": ["odl"],
        "phrases": ["duty leave", "on duty leave", "on-duty"],
    },
    "Study Leave": {
        "acronyms": [],
        "phrases": ["study leave"],
    },
    "Relocation Leave": {
        "acronyms": [],
        "phrases": ["relocation leave"],
    },
    "Holidays": {
        "acronyms": [],
        "phrases": ["holidays", "weekly off", "vacation holiday"],
    },
}

# Every concrete leave entitlement category (excludes the generic buckets). Used
# to build a "total leaves" summary that spans all leave types.
ENTITLEMENT_CATEGORIES = [
    "Casual Leave",
    "Earned Leave",
    "Medical Leave",
    "Vacation Leave",
    "Compensatory Off",
    "Maternity Leave",
    "Paternity Leave",
    "Adoption Leave",
    "Duty Leave",
    "Study Leave",
    "Relocation Leave",
]


def _acronym_hit(token_set: set[str], acronyms: list[str]) -> bool:
    return any(a in token_set for a in acronyms)


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z][a-z-]*", text.lower()))


def classify_category(section_title: str | None, text: str = "") -> str:
    """Classify a chunk into a leave category.

    The section heading is the strongest signal (e.g. "8. Casual Leave (CL)"),
    falling back to keyword frequency over the chunk text.
    """
    heading = (section_title or "").lower()
    # 1) Section-heading match (most reliable). When a section *has* a heading,
    # its topic IS the heading — a non-leave heading ("Definitions") stays
    # General even if the body mentions leave types, so we do not body-scan it.
    if heading:
        heading_tokens = _tokens(heading)
        # Phrases first (high precision) so "Vacation Holidays/ CEL" -> Vacation
        # Leave rather than being stolen by Earned Leave's "cel" acronym.
        for category, spec in LEAVE_CATEGORIES.items():
            if any(p in heading for p in spec["phrases"]):
                return category
        for category, spec in LEAVE_CATEGORIES.items():
            if _acronym_hit(heading_tokens, spec["acronyms"]):
                return category
        return GENERAL

    # 2) No heading (preamble) — fall back to scoring the body by keyword frequency.
    body = (text or "").lower()
    best_category = GENERAL
    best_score = 0
    for category, spec in LEAVE_CATEGORIES.items():
        score = sum(body.count(p) * 3 for p in spec["phrases"])
        # Count acronym occurrences as whole words in the body.
        for acronym in spec["acronyms"]:
            score += len(re.findall(rf"\b{re.escape(acronym)}\b", body))
        if score > best_score:
            best_score = score
            best_category = category
    return best_category


_HEADING_RE = re.compile(r"^\s*\d{1,2}[.)]\s+[A-Z].{1,70}$")
_LEAVE_WORD_RE = re.compile(r"leave|holiday|vacation|off|benefit", re.IGNORECASE)


def is_heading(line: str) -> bool:
    """A short numbered/title line that starts a policy section."""
    stripped = line.strip()
    if not (4 <= len(stripped) <= 75):
        return False
    return bool(_HEADING_RE.match(stripped))


def clean_heading(line: str) -> str:
    """'8. Casual Leave (CL)' -> 'Casual Leave (CL)'."""
    return re.sub(r"^\s*\d{1,2}[.)]\s*", "", line.strip()).strip()
