from __future__ import annotations

import re

STOPWORDS = {
    "the",
    "and",
    "for",
    "are",
    "was",
    "were",
    "what",
    "when",
    "where",
    "which",
    "who",
    "whom",
    "whose",
    "why",
    "how",
    "does",
    "did",
    "can",
    "could",
    "may",
    "might",
    "must",
    "shall",
    "should",
    "would",
    "with",
    "from",
    "into",
    "onto",
    "upon",
    "about",
    "under",
    "over",
    "that",
    "this",
    "these",
    "those",
    "there",
    "their",
    "its",
    "his",
    "her",
    "our",
    "your",
    "not",
    "only",
    "also",
    "than",
    "then",
    "them",
    "they",
    "have",
    "has",
    "had",
    "been",
    "being",
    "any",
    "all",
    "some",
    "such",
    "own",
    "same",
    "other",
    "more",
    "most",
    "very",
}

TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9'\u2019-]*")


def query_terms(query: str) -> list[str]:
    """Return distinct, meaningful query terms for highlighting."""

    terms: list[str] = []
    for match in TOKEN_RE.finditer(query):
        term = match.group(0).strip("'\u2019-").lower()
        if len(term) >= 3 and term not in STOPWORDS and term not in terms:
            terms.append(term)
    return terms


def highlight_segments(text: str, terms: list[str]) -> list[dict[str, object]]:
    """Split text into plain and matched segments without emitting HTML."""

    if not text:
        return []
    if not terms:
        return [{"text": text, "match": False}]

    ordered = sorted(terms, key=len, reverse=True)
    pattern = re.compile(
        "(" + "|".join(re.escape(term) for term in ordered) + ")",
        re.IGNORECASE,
    )

    segments: list[dict[str, object]] = []
    cursor = 0
    for match in pattern.finditer(text):
        if match.start() > cursor:
            segments.append(
                {"text": text[cursor : match.start()], "match": False}
            )
        segments.append({"text": match.group(0), "match": True})
        cursor = match.end()

    if cursor < len(text):
        segments.append({"text": text[cursor:], "match": False})
    return segments
