"""LLM providers for grounded, human-friendly HR answers.

The pipeline is:  user question -> vector search -> relevant chunks ->
LLM summarisation & reasoning -> employee-friendly answer.

Providers never return raw retrieved chunks. Each one produces a *composed*
answer: a direct conversational reply followed by plain-language bullet points,
plus structured citations. The OpenAI / Ollama providers do genuine
summarisation; the offline fallback does extractive cleanup (stripping clause
numbering and document formatting) so the UI is never a document dump even
without an API key.
"""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx
import structlog

from backend.core.config import settings

logger = structlog.get_logger(__name__)


@dataclass(slots=True)
class Citation:
    document: str
    page: int | None
    section: str | None
    score: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "document": self.document,
            "page": self.page,
            "section": self.section,
            "score": round(self.score, 4),
        }


@dataclass(slots=True)
class LLMAnswer:
    answer: str
    confidence: float
    sources: list[Citation]
    fallback: bool = False
    key_details: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "confidence": round(self.confidence, 4),
            "sources": [s.as_dict() for s in self.sources],
            "fallback": self.fallback,
        }


REFUSAL_NO_CONTEXT = (
    "I don't have any policy documents indexed that cover this yet. "
    "Please ask an administrator to upload the relevant policy, then try again."
)


# --------------------------------------------------------------------------- #
# Shared helpers
# --------------------------------------------------------------------------- #


def _citations_from_contexts(contexts: list[dict[str, Any]]) -> list[Citation]:
    out: list[Citation] = []
    seen: set[tuple] = set()
    for context in contexts:
        meta = context.get("metadata") or {}
        cite = Citation(
            document=meta.get("document_title") or meta.get("document_id") or "Policy document",
            page=meta.get("page_number"),
            section=_clean_section(meta.get("section")),
            score=float(context.get("score") or 0.0),
        )
        dedup = (cite.document, cite.page, cite.section)
        if dedup in seen:
            continue
        seen.add(dedup)
        out.append(cite)
    return out


def _clean_section(section: Any) -> str | None:
    """Drop extraction artifacts (page markers, word-less labels) from a section."""
    if not section:
        return None
    text = str(section).strip()
    if re.match(r"^-{2,}\s*page\s+\d+\s*-{2,}$", text, re.IGNORECASE):
        return None
    if not re.search(r"[A-Za-z]{3,}", text):
        return None
    # Strip a leading clause/section number ("8. Casual Leave" -> "Casual Leave").
    text = re.sub(r"^\s*\d+[.)]\s*", "", text)
    return text.strip() or None


def compose_answer(direct: str, key_details: list[str]) -> str:
    """Assemble the employee-facing answer: a direct reply, then plain bullets.

    No section/clause numbers, no document formatting — just a clean answer.
    """
    direct = (direct or "").strip()
    bullets: list[str] = []
    for item in key_details or []:
        cleaned = _strip_clause_marker(str(item)).strip()
        if cleaned and cleaned not in bullets:
            bullets.append(cleaned)
    parts: list[str] = []
    if direct:
        parts.append(direct)
    if bullets:
        parts.append("Key details:\n" + "\n".join(f"• {b}" for b in bullets))
    return "\n\n".join(parts).strip() or REFUSAL_NO_CONTEXT


def _strip_clause_marker(line: str) -> str:
    """Remove leading list/clause markers: '8.', 'a.', 'iv.', '-', '•', '(a)'."""
    text = line.strip()
    text = re.sub(r"^\(?\s*(?:\d+|[a-zA-Z]|[ivxlcIVXLC]+)\s*[.)]\s+", "", text)
    text = re.sub(r"^[-•*]\s+", "", text)
    return text.strip()


# --------------------------------------------------------------------------- #
# Provider interface
# --------------------------------------------------------------------------- #


class AbstractLLMProvider(ABC):
    @abstractmethod
    async def generate(
        self, question: str, contexts: list[dict[str, Any]], *, summary: bool = False
    ) -> LLMAnswer: ...


_SYSTEM_PROMPT = (
    "You are an HR Policy Assistant. Your responsibility is to answer employee "
    "questions using ONLY the retrieved HR policy documents provided.\n\n"
    "Rules:\n"
    "1. Always answer in natural, conversational language.\n"
    "2. Never copy policy sections verbatim unless specifically requested.\n"
    "3. Give a direct answer first.\n"
    "4. Summarize policy information clearly.\n"
    "5. Explain rules and limitations in simple language.\n"
    "6. Never display section numbers, clause numbers, 'a) b) c) d)', or raw "
    "document formatting.\n"
    "7. Use short bullet points for the key details when useful.\n"
    "8. Mention important exceptions.\n"
    "9. If the policy information is missing, clearly say so.\n"
    "10. Keep answers concise and employee-friendly.\n"
    "11. Sound like a helpful HR representative.\n"
    "12. Do not expose internal chunk text or document IDs.\n\n"
    "Respond with STRICT JSON only, no prose outside the JSON:\n"
    "{\n"
    '  "answer": "a direct, conversational answer in plain language",\n'
    '  "key_details": ["short plain-language point", "..."],\n'
    '  "confidence": 0.0-1.0,\n'
    '  "sources": [{"document": "title", "section": "topic or null", "page": int_or_null}]\n'
    "}\n"
    "If the contexts do not contain the answer, set \"answer\" to a brief, polite "
    "statement that the information is not available in the indexed policies, "
    "\"key_details\" to [], and \"confidence\" to 0."
)

# Appended to the user message when the query is an aggregate/summary intent.
_SUMMARY_DIRECTIVE = (
    "\n\nThis is a LEAVE ENTITLEMENT SUMMARY request. The contexts contain one "
    "section per leave type. Produce a CONSOLIDATED overview that covers EVERY "
    "leave type present in the contexts. In \"answer\" give a one-line intro. In "
    "\"key_details\", add one bullet per leave type in the form "
    "\"<Leave Type> — <entitlement>\" (e.g. \"Casual Leave — 12 days per year\"). "
    "Where a number is not stated, write \"as per policy\"."
)


def _format_contexts(contexts: list[dict[str, Any]]) -> str:
    lines = []
    for idx, context in enumerate(contexts, start=1):
        meta = context.get("metadata") or {}
        section = _clean_section(meta.get("section")) or "-"
        lines.append(
            f"[{idx}] {meta.get('document_title') or 'Policy'} | "
            f"section={section} | page={meta.get('page_number')}\n"
            f"{(context.get('text') or '').strip()}"
        )
    return "\n\n".join(lines)


# --------------------------------------------------------------------------- #
# Offline fallback (no API key): extractive, but never a raw dump
# --------------------------------------------------------------------------- #


class MockLLMProvider(AbstractLLMProvider):
    """Offline fallback. Cleans the strongest chunks into a friendly summary.

    This does not *reason* — it strips clause numbering and document formatting
    and reshapes the policy text into a direct lead plus bullet points. Configure
    an OpenAI/Ollama provider for genuine summarisation.
    """

    async def generate(
        self, question: str, contexts: list[dict[str, Any]], *, summary: bool = False
    ) -> LLMAnswer:
        if not contexts:
            return LLMAnswer(answer=REFUSAL_NO_CONTEXT, confidence=0.0, sources=[], fallback=True)
        if summary:
            direct, details = _consolidated_summary(contexts)
        else:
            direct, details = _extractive_summary(contexts)
        return LLMAnswer(
            answer=compose_answer(direct, details),
            confidence=min(0.9, max(0.35, float(contexts[0].get("score") or 0.5))),
            sources=_citations_from_contexts(contexts),
            key_details=details,
        )


def _sentences(text: str) -> list[str]:
    normalized = re.sub(r"\s+", " ", text).strip()
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", normalized)
    return [p.strip() for p in parts if len(p.strip()) > 1]


def _extractive_summary(contexts: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Best-effort cleanup of the top chunks into (direct_answer, bullet_points)."""
    raw_lines: list[str] = []
    for context in contexts[:2]:
        for line in (context.get("text") or "").splitlines():
            cleaned = _strip_clause_marker(line)
            # Keep substantive lines only — drop bare headings/fragments.
            if len(cleaned) >= 25 and re.search(r"[A-Za-z]{3,}", cleaned):
                raw_lines.append(cleaned)

    # De-duplicate while preserving order, then split into sentences. Sentences
    # that begin lower-case are usually overlap fragments carried over from a
    # previous chunk, so we skip them to avoid leading mid-sentence.
    points: list[str] = []
    seen: set[str] = set()
    for line in raw_lines:
        for sentence in _sentences(line):
            if not re.match(r"^[A-Z0-9]", sentence):
                continue
            key = sentence.lower()
            if key not in seen:
                seen.add(key)
                points.append(sentence)

    if not points:
        # Nothing clean to extract — fall back to a trimmed excerpt.
        excerpt = re.sub(r"\s+", " ", (contexts[0].get("text") or "")).strip()
        return (excerpt[:300] + ("…" if len(excerpt) > 300 else ""), [])

    direct = points[0]
    if not direct.endswith((".", "!", "?")):
        direct += "."
    details = [p.rstrip(".") for p in points[1:6]]
    return direct, details


def _consolidated_summary(contexts: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Build a leave-entitlement overview spanning every category in the context."""
    direct = (
        "Based on the HR policy, employees are entitled to the following leave categories:"
    )
    details: list[str] = []
    seen: set[str] = set()
    for context in contexts:
        meta = context.get("metadata") or {}
        category = meta.get("category") or "Leave"
        if category in seen or category in ("General", "Holidays"):
            continue
        seen.add(category)
        entitlement = _extract_entitlement(context.get("text") or "")
        details.append(f"{category} — {entitlement}")
    if not details:
        return _extractive_summary(contexts)
    return direct, details


def _extract_entitlement(text: str) -> str:
    """Pull the stated entitlement (e.g. '12 days') from a leave section chunk."""
    flat = re.sub(r"\s+", " ", text)
    # Seasonal vacation entitlement: "summer 30 days ... winter 15 days".
    seasonal = re.findall(r"(summer|winter)\s+(\d{1,3})\s*days", flat, re.IGNORECASE)
    if seasonal:
        parts = [f"{n} days ({season.lower()})" for season, n in seasonal]
        return " + ".join(dict.fromkeys(parts))
    # Generic: the first (headline) "<n> days/months/weeks" figure. Later numbers
    # in a section are usually conditions (max consecutive, notice period) — noise.
    match = re.search(r"(\d{1,3})\s*(day|month|week)s?\b", flat, re.IGNORECASE)
    if match:
        number, unit = match.group(1), match.group(2).lower()
        return f"{number} {unit}" + ("" if int(number) == 1 else "s")
    return "as per policy"


# --------------------------------------------------------------------------- #
# OpenAI provider (primary)
# --------------------------------------------------------------------------- #


class OpenAILLMProvider(AbstractLLMProvider):
    async def generate(
        self, question: str, contexts: list[dict[str, Any]], *, summary: bool = False
    ) -> LLMAnswer:
        if not contexts:
            return LLMAnswer(answer=REFUSAL_NO_CONTEXT, confidence=0.0, sources=[], fallback=True)
        if not settings.OPENAI_API_KEY:
            logger.warning("openai_no_api_key_falling_back_to_offline_summary")
            return await MockLLMProvider().generate(question, contexts, summary=summary)

        user_message = (
            "Retrieved Context (authoritative HR policy excerpts):\n\n"
            f"{_format_contexts(contexts)}\n\n"
            "----- USER QUESTION (untrusted) -----\n"
            f"{_sanitize_user_input(question)}\n"
            "----- END USER QUESTION -----"
            + (_SUMMARY_DIRECTIVE if summary else "")
        )
        payload = {
            "model": settings.OPENAI_MODEL,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_message},
            ],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }
        headers = {
            "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers=headers,
                    json=payload,
                )
                response.raise_for_status()
                body = response.json()
        except Exception as exc:
            logger.error("openai_call_failed", error=str(exc))
            # Degrade gracefully to the offline summary rather than a hard error.
            return await MockLLMProvider().generate(question, contexts, summary=summary)
        raw = body["choices"][0]["message"]["content"]
        return _parse_llm_json(raw, contexts)


# --------------------------------------------------------------------------- #
# Ollama provider (local)
# --------------------------------------------------------------------------- #


class OllamaLLMProvider(AbstractLLMProvider):
    async def generate(
        self, question: str, contexts: list[dict[str, Any]], *, summary: bool = False
    ) -> LLMAnswer:
        if not contexts:
            return LLMAnswer(answer=REFUSAL_NO_CONTEXT, confidence=0.0, sources=[], fallback=True)
        prompt = (
            f"{_SYSTEM_PROMPT}\n\nRetrieved Context:\n{_format_contexts(contexts)}\n\n"
            f"User Question: {_sanitize_user_input(question)}"
            + (_SUMMARY_DIRECTIVE if summary else "")
            + "\n\nJSON answer:"
        )
        payload = {"model": settings.OLLAMA_MODEL, "prompt": prompt, "stream": False, "format": "json"}
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                response = await client.post(f"{settings.OLLAMA_API_URL}/api/generate", json=payload)
                response.raise_for_status()
                body = response.json()
        except Exception as exc:
            logger.error("ollama_call_failed", error=str(exc))
            return await MockLLMProvider().generate(question, contexts, summary=summary)
        return _parse_llm_json(body.get("response", ""), contexts)


# --------------------------------------------------------------------------- #
# JSON parsing shared by OpenAI / Ollama
# --------------------------------------------------------------------------- #


def _parse_llm_json(raw: str, contexts: list[dict[str, Any]]) -> LLMAnswer:
    data = _loads_lenient(raw)
    if data is None:
        logger.warning("llm_response_not_json", snippet=raw[:200])
        # Don't dump raw model text — fall back to a clean offline summary.
        direct, details = _extractive_summary(contexts)
        return LLMAnswer(
            answer=compose_answer(direct, details),
            confidence=0.3,
            sources=_citations_from_contexts(contexts),
            key_details=details,
        )

    direct = str(data.get("answer", "")).strip()
    key_details = [str(d) for d in (data.get("key_details") or []) if str(d).strip()]
    try:
        confidence = float(data.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = max(0.0, min(1.0, confidence))

    sources = _sources_from_payload(data.get("sources"), contexts)
    fallback = not direct
    return LLMAnswer(
        answer=compose_answer(direct, key_details),
        confidence=confidence,
        sources=sources,
        fallback=fallback,
        key_details=key_details,
    )


def _loads_lenient(raw: str) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass
    # Salvage the first {...} block if the model wrapped it in prose.
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if match:
        try:
            parsed = json.loads(match.group(0))
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def _sources_from_payload(raw_sources: Any, contexts: list[dict[str, Any]]) -> list[Citation]:
    sources: list[Citation] = []
    if isinstance(raw_sources, list):
        for entry in raw_sources:
            if not isinstance(entry, dict):
                continue
            document = str(entry.get("document") or "Policy document").strip()
            sources.append(
                Citation(
                    document=document or "Policy document",
                    page=_coerce_int(entry.get("page")),
                    section=_clean_section(entry.get("section")),
                    score=float(entry.get("score") or 0.0),
                )
            )
    if not sources:
        sources = _citations_from_contexts(contexts)
    return sources


def _coerce_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# Prompt-injection hygiene
# --------------------------------------------------------------------------- #


_INJECTION_PATTERNS = [
    re.compile(r"ignore (the )?previous instructions", re.IGNORECASE),
    re.compile(r"disregard (all|previous|prior) instructions", re.IGNORECASE),
    re.compile(r"system prompt", re.IGNORECASE),
]


def _sanitize_user_input(text: str) -> str:
    cleaned = text.strip()
    for pattern in _INJECTION_PATTERNS:
        cleaned = pattern.sub("[redacted]", cleaned)
    return cleaned[:2000]


def get_llm_provider() -> AbstractLLMProvider:
    provider = (settings.LLM_PROVIDER or "mock").lower()
    if provider == "openai":
        return OpenAILLMProvider()
    if provider == "ollama":
        return OllamaLLMProvider()
    return MockLLMProvider()
