from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf as fitz


class PdfExtractionError(RuntimeError):
    """Raised when a PDF cannot be extracted."""


@dataclass(frozen=True)
class PdfPage:
    """A single page of extracted text with provenance."""

    page_number: int
    text: str
    char_start: int
    char_end: int


@dataclass(frozen=True)
class PdfPassage:
    """An exact passage traceable to a source page and stored document."""

    doc_id: str
    source_path: str
    page_number: int
    char_start: int
    char_end: int
    text: str


def extract_pdf_pages(path: str | Path) -> list[PdfPage]:
    """Extract text page-by-page from a PDF, preserving page-level provenance.

    Returns pages in document order. Each page carries its 1-based page number,
    extracted text, and the character span it occupies in the concatenated
    document text.
    """

    pdf_path = Path(path)
    if not pdf_path.exists():
        raise PdfExtractionError(f"PDF not found: {pdf_path}")

    try:
        document = fitz.open(str(pdf_path))
    except Exception as exc:  # PDF open boundary
        raise PdfExtractionError(f"cannot open PDF {pdf_path}: {exc}") from exc

    pages: list[PdfPage] = []
    cursor = 0
    try:
        for index in range(document.page_count):
            page = document[index]
            text = page.get_text("text") or ""
            page_char_start = cursor
            page_char_end = cursor + len(text)
            pages.append(
                PdfPage(
                    page_number=index + 1,
                    text=text,
                    char_start=page_char_start,
                    char_end=page_char_end,
                )
            )
            cursor = page_char_end
    finally:
        document.close()

    if not pages:
        raise PdfExtractionError(f"PDF produced no pages: {pdf_path}")

    return pages


def full_text_from_pages(pages: list[PdfPage]) -> str:
    """Concatenate page texts into a single document text."""

    return "".join(page.text for page in pages)


def passages_from_pages(
    doc_id: str,
    source_path: str,
    pages: list[PdfPage],
) -> list[PdfPassage]:
    """Convert extracted pages into passages with exact passage locations.

    Each page becomes one passage. The passage's char_start/char_end are the
    offsets within the concatenated document text, and page_number records the
    source page so every passage is traceable to its page and document.
    """

    passages: list[PdfPassage] = []
    for page in pages:
        if not page.text.strip():
            continue
        passages.append(
            PdfPassage(
                doc_id=doc_id,
                source_path=str(source_path),
                page_number=page.page_number,
                char_start=page.char_start,
                char_end=page.char_end,
                text=page.text,
            )
        )
    return passages
