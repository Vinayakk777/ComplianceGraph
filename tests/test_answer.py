from __future__ import annotations

from app.answer import AnswerEngine, Citation


def test_answer_engine_returns_answer_with_citations() -> None:
    engine = AnswerEngine(min_support_score=0.0, min_passages=1)
    results = [
        {
            "chunk_id": 1,
            "document_id": 1,
            "doc_id": "lexg-001",
            "ordinal": 0,
            "char_start": 0,
            "char_end": 50,
            "text": "The arbitration clause survives termination.",
            "score": 0.9,
        },
        {
            "chunk_id": 2,
            "document_id": 1,
            "doc_id": "lexg-001",
            "ordinal": 1,
            "char_start": 50,
            "char_end": 100,
            "text": "The tribunal may rule on its own jurisdiction.",
            "score": 0.8,
        },
    ]

    draft = engine.draft("Does the clause survive termination?", results)

    assert not draft.abstained
    assert draft.reason is None
    assert "arbitration clause survives termination" in draft.answer.lower()
    assert len(draft.citations) == 2
    for c in draft.citations:
        assert c.doc_id == "lexg-001"
        assert c.char_start >= 0
        assert c.char_end > c.char_start
        assert c.url.startswith(f"/documents/lexg-001?chunk={c.chunk_id}")


def test_answer_engine_abstains_on_no_results() -> None:
    engine = AnswerEngine()
    draft = engine.draft("any question", [])
    assert draft.abstained
    assert draft.reason == "no_retrieved_passages"
    assert draft.answer == ""
    assert draft.citations == []


def test_answer_engine_abstains_on_low_scores() -> None:
    engine = AnswerEngine(min_support_score=0.9, min_passages=1)
    results = [
        {
            "chunk_id": 1,
            "document_id": 1,
            "doc_id": "lexg-001",
            "ordinal": 0,
            "char_start": 0,
            "char_end": 30,
            "text": "low score passage",
            "score": 0.1,
        }
    ]
    draft = engine.draft("any question", results)
    assert draft.abstained
    assert draft.reason == "insufficient_support"


def test_validate_citations_rejects_invalid_chunk_id() -> None:
    engine = AnswerEngine()
    citations = [
        Citation(
            chunk_id=-1,
            document_id=1,
            doc_id="lexg-001",
            ordinal=0,
            char_start=0,
            char_end=10,
            text="text",
            url="/documents/lexg-001?chunk=-1",
        )
    ]
    errors = engine.validate_citations(citations)
    assert len(errors) == 1
    assert "chunk_id" in errors[0]


def test_validate_citations_rejects_bad_offsets() -> None:
    engine = AnswerEngine()
    citations = [
        Citation(
            chunk_id=1,
            document_id=1,
            doc_id="lexg-001",
            ordinal=0,
            char_start=10,
            char_end=5,
            text="text",
            url="/documents/lexg-001?chunk=1",
        )
    ]
    errors = engine.validate_citations(citations)
    assert len(errors) == 1
    assert "offsets" in errors[0]


def test_validate_citations_accepts_valid() -> None:
    engine = AnswerEngine()
    citations = [
        Citation(
            chunk_id=1,
            document_id=1,
            doc_id="lexg-001",
            ordinal=0,
            char_start=0,
            char_end=10,
            text="text",
            url="/documents/lexg-001?chunk=1",
        )
    ]
    assert engine.validate_citations(citations) == []


def test_answer_includes_disclaimer_and_notice() -> None:
    engine = AnswerEngine(min_support_score=0.0, min_passages=1)
    results = [
        {
            "chunk_id": 1,
            "document_id": 1,
            "doc_id": "lexg-001",
            "ordinal": 0,
            "char_start": 0,
            "char_end": 40,
            "text": "The arbitration clause survives termination.",
            "score": 0.9,
        }
    ]
    draft = engine.draft("Does the clause survive?", results)
    assert "Research aid. Verify against the official record." in draft.answer
    assert "SYNTHETIC — NOT A REAL JUDGMENT" in draft.answer


def test_max_citations_limits_output() -> None:
    engine = AnswerEngine(min_support_score=0.0, min_passages=1, max_citations=2)
    results = [
        {
            "chunk_id": i,
            "document_id": 1,
            "doc_id": "lexg-001",
            "ordinal": i,
            "char_start": i * 10,
            "char_end": i * 10 + 5,
            "text": f"passage {i}",
            "score": 0.9,
        }
        for i in range(5)
    ]
    draft = engine.draft("any question", results)
    assert len(draft.citations) == 2
