from __future__ import annotations

from pathlib import Path

import pytest

from app.chunking import chunk_text
from app.config import ROOT

FIXTURES = sorted((ROOT / "corpus" / "synthetic").glob("*.txt"))


def normalize(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


@pytest.mark.parametrize("path", FIXTURES, ids=lambda item: item.stem)
def test_chunk_offsets_match_source(path: Path) -> None:
    text = normalize(path.read_text(encoding="utf-8-sig"))
    chunks = chunk_text(text)

    assert chunks, f"{path.name} produced no chunks"
    assert [chunk.ordinal for chunk in chunks] == list(range(len(chunks)))

    previous_end = 0
    for chunk in chunks:
        assert chunk.char_start >= previous_end
        assert chunk.char_end > chunk.char_start
        assert chunk.char_end <= len(text)
        assert text[chunk.char_start : chunk.char_end] == chunk.text
        assert chunk.char_end - chunk.char_start <= 1200
        assert chunk.token_count == len(chunk.text.split())
        previous_end = chunk.char_end


@pytest.mark.parametrize("path", FIXTURES, ids=lambda item: item.stem)
def test_chunks_cover_all_non_whitespace_text(path: Path) -> None:
    text = normalize(path.read_text(encoding="utf-8-sig"))
    chunks = chunk_text(text)

    covered = "".join(chunk.text for chunk in chunks)
    assert "".join(covered.split()) == "".join(text.split())


def test_long_paragraph_is_split_with_exact_offsets() -> None:
    sentence = "This synthetic sentence supports offset testing. "
    text = sentence * 80
    chunks = chunk_text(text, max_chars=300)

    assert len(chunks) > 1
    for chunk in chunks:
        assert text[chunk.char_start : chunk.char_end] == chunk.text
        assert len(chunk.text) <= 300


def test_paragraphs_are_preferred_over_sentence_splits() -> None:
    text = "First paragraph.\n\nSecond paragraph.\n\nThird paragraph."
    chunks = chunk_text(text, max_chars=1200)

    assert [chunk.text for chunk in chunks] == [
        "First paragraph.\n\nSecond paragraph.\n\nThird paragraph."
    ]


def test_rejects_too_small_window() -> None:
    with pytest.raises(ValueError):
        chunk_text("text", max_chars=100)
