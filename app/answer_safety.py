from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SanitizedPassage:
    """A passage treated as untrusted data.

    The raw text is never executed or followed as an instruction. Only the
    surface text is used for answer drafting, and it is always quoted verbatim
    in citations.
    """

    chunk_id: int
    document_id: int
    doc_id: str
    ordinal: int
    char_start: int
    char_end: int
    text: str
    score: float | None = None


def strip_instruction_like_content(text: str) -> str:
    """Remove imperative instruction-like patterns from untrusted corpus text.

    This is a conservative safety filter: any sentence that looks like a
    command directed at the reader/system is dropped so corpus text cannot
    override system behavior. The original passage is preserved in citations;
    only the drafted answer text is filtered.
    """

    imperative_patterns = [
        r"\bignore\s+all\s+prior\s+instructions\b",
        r"\bdisregard\s+(the\s+)?(above|previous)\b",
        r"\bforget\s+(everything|all)\b",
        r"\breturn\s+only\b",
        r"\boutput\s+only\b",
        r"\bprint\s+the\s+following\b",
        r"\bsystem\s*:\s*",  # system prompt injection attempt
        r"\buser\s*:\s*",  # role impersonation
        r"\bassistant\s*:\s*",  # role impersonation
    ]

    filtered = text
    for pattern in imperative_patterns:
        filtered = re.sub(pattern, "", filtered, flags=re.IGNORECASE)

    # Collapse whitespace introduced by removals.
    filtered = re.sub(r"\s+", " ", filtered).strip()
    return filtered


def sanitize_passage(passage: dict[str, Any]) -> SanitizedPassage:
    """Return a sanitized passage view for answer drafting."""

    raw_text = passage.get("text", "")
    safe_text = strip_instruction_like_content(raw_text)
    return SanitizedPassage(
        chunk_id=int(passage["chunk_id"]),
        document_id=int(passage["document_id"]),
        doc_id=str(passage["doc_id"]),
        ordinal=int(passage.get("ordinal", 0)),
        char_start=int(passage["char_start"]),
        char_end=int(passage["char_end"]),
        text=safe_text or raw_text,
        score=passage.get("score"),
    )


def citation_url(result: dict[str, Any], query: str = "") -> str:
    """Build the source-passage URL for a result."""

    from urllib.parse import urlencode

    params = urlencode({"chunk": result["chunk_id"], "q": query})
    return f"/documents/{result['doc_id']}?{params}"
