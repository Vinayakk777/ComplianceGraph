from __future__ import annotations

import re
from dataclasses import dataclass

PARAGRAPH_SEP = re.compile(r"\n\s*\n")
SENTENCE_SEP = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    char_start: int
    char_end: int
    text: str
    token_count: int


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def split_paragraphs(text: str) -> list[tuple[int, int]]:
    """Return trimmed paragraph spans, preserving exact source offsets."""

    spans: list[tuple[int, int]] = []
    start = 0
    for match in PARAGRAPH_SEP.finditer(text):
        span_start, span_end = _trim(text, start, match.start())
        if span_start < span_end:
            spans.append((span_start, span_end))
        start = match.end()

    span_start, span_end = _trim(text, start, len(text))
    if span_start < span_end:
        spans.append((span_start, span_end))
    return spans


def _split_sentences(text: str, start: int, end: int) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    cursor = start
    for match in SENTENCE_SEP.finditer(text, start, end):
        span_start, span_end = _trim(text, cursor, match.start())
        if span_start < span_end:
            spans.append((span_start, span_end))
        cursor = match.end()

    span_start, span_end = _trim(text, cursor, end)
    if span_start < span_end:
        spans.append((span_start, span_end))
    return spans


def _split_windows(
    text: str, start: int, end: int, max_chars: int
) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    cursor = start
    while cursor < end:
        target = min(cursor + max_chars, end)
        if target < end:
            split_at = text.rfind(" ", cursor, target)
            if split_at > cursor:
                target = split_at
        span_start, span_end = _trim(text, cursor, target)
        if span_start < span_end:
            spans.append((span_start, span_end))
        cursor = target
        while cursor < end and text[cursor].isspace():
            cursor += 1
    return spans


def _units(text: str, max_chars: int) -> list[tuple[int, int]]:
    units: list[tuple[int, int]] = []
    for para_start, para_end in split_paragraphs(text):
        if para_end - para_start <= max_chars:
            units.append((para_start, para_end))
            continue

        for sentence_start, sentence_end in _split_sentences(
            text, para_start, para_end
        ):
            if sentence_end - sentence_start <= max_chars:
                units.append((sentence_start, sentence_end))
            else:
                units.extend(
                    _split_windows(
                        text, sentence_start, sentence_end, max_chars
                    )
                )
    return units


def chunk_text(text: str, max_chars: int = 1200) -> list[Chunk]:
    """Chunk text by paragraphs, with exact character offsets.

    Paragraphs are kept together where they fit. Long paragraphs are split by
    sentence, then by whitespace windows. Every chunk's text is exactly
    ``text[char_start:char_end]``.
    """

    if max_chars < 200:
        raise ValueError("max_chars must be at least 200")

    units = _units(text, max_chars)
    chunks: list[Chunk] = []
    current_start: int | None = None
    current_end: int | None = None

    def emit(start: int, end: int) -> None:
        span_start, span_end = _trim(text, start, end)
        if span_start >= span_end:
            return
        body = text[span_start:span_end]
        chunks.append(
            Chunk(
                ordinal=len(chunks),
                char_start=span_start,
                char_end=span_end,
                text=body,
                token_count=len(body.split()),
            )
        )

    for unit_start, unit_end in units:
        if current_start is None:
            current_start, current_end = unit_start, unit_end
        elif unit_end - current_start <= max_chars:
            current_end = unit_end
        else:
            emit(current_start, current_end)
            current_start, current_end = unit_start, unit_end

    if current_start is not None and current_end is not None:
        emit(current_start, current_end)

    return chunks
