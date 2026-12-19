from __future__ import annotations

from pathlib import Path

import pytest

from app.pdf_extraction import (
    PdfExtractionError,
    extract_pdf_pages,
    full_text_from_pages,
    passages_from_pages,
)

PDF_PATH = Path(__file__).resolve().parents[1] / "corpus" / "synthetic" / "lexg-pdf-001.pdf"


def test_extract_pdf_pages_returns_pages_with_provenance() -> None:
    pages = extract_pdf_pages(PDF_PATH)

    assert len(pages) == 2
    assert pages[0].page_number == 1
    assert pages[1].page_number == 2
    assert pages[0].char_start == 0
    assert pages[0].char_end == len(pages[0].text)
    assert pages[1].char_start == pages[0].char_end
    assert pages[1].char_end == pages[1].char_start + len(pages[1].text)
    assert "arbitration" in pages[0].text.lower()
    assert "jurisdiction" in pages[1].text.lower()


def test_full_text_concatenates_pages() -> None:
    pages = extract_pdf_pages(PDF_PATH)
    text = full_text_from_pages(pages)

    assert text == "".join(page.text for page in pages)
    assert pages[0].text in text
    assert pages[1].text in text


def test_passages_trace_to_source_page() -> None:
    pages = extract_pdf_pages(PDF_PATH)
    passages = passages_from_pages("lexg-pdf-001", str(PDF_PATH), pages)

    assert len(passages) == 2
    for passage, page in zip(passages, pages):
        assert passage.doc_id == "lexg-pdf-001"
        assert passage.source_path == str(PDF_PATH)
        assert passage.page_number == page.page_number
        assert passage.char_start == page.char_start
        assert passage.char_end == page.char_end
        assert passage.text == page.text


def test_passage_text_matches_document_slice() -> None:
    pages = extract_pdf_pages(PDF_PATH)
    text = full_text_from_pages(pages)
    passages = passages_from_pages("lexg-pdf-001", str(PDF_PATH), pages)

    for passage in passages:
        assert text[passage.char_start : passage.char_end] == passage.text


def test_missing_pdf_raises() -> None:
    with pytest.raises(PdfExtractionError, match="PDF not found"):
        extract_pdf_pages(Path(__file__).resolve().parents[1] / "corpus" / "synthetic" / "does-not-exist.pdf")


def test_blank_pdf_produces_no_passages() -> None:
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "   \n   ", fontsize=12)
    path = Path(__file__).resolve().parents[1] / "corpus" / "synthetic" / "lexg-blank.pdf"
    doc.save(str(path))
    doc.close()
    try:
        pages = extract_pdf_pages(path)
        assert len(pages) == 1
        passages = passages_from_pages("lexg-blank", str(path), pages)
        assert passages == []
    finally:
        path.unlink(missing_ok=True)
