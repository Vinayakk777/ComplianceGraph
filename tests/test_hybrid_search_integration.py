from __future__ import annotations

import csv

import pytest

from app.config import ROOT
from app.embeddings import get_embedding_model
from app.hybrid_search import hybrid_search
from app.ingest import ingest_manifest

QUESTIONS = ROOT / "corpus" / "retrieval-questions.csv"


def load_questions() -> list[dict[str, str]]:
    with QUESTIONS.open("r", encoding="utf-8-sig", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


@pytest.mark.db
@pytest.mark.model
def test_hybrid_search_preserves_per_method_ranks(clean_db, fake_embedder) -> None:
    """Hybrid search returns fts_rank and vector_rank for every result.

    This is a synthetic-fixture engineering check. It does not establish legal
    quality.
    """

    embedder = get_embedding_model()
    stats = ingest_manifest("corpus/manifest.csv", embedder=embedder)
    assert stats["errors"] == []

    questions = load_questions()
    question = questions[0]["question"]

    results = hybrid_search(question, limit=5, embedder=embedder)
    assert results, "hybrid search should return results"

    for result in results:
        assert "fts_rank" in result
        assert "vector_rank" in result
        assert "hybrid_rank" in result
        assert "fts_score" in result
        assert "vector_score" in result
        assert "hybrid_score" in result
        assert isinstance(result["fts_rank"], int)
        assert isinstance(result["vector_rank"], int)
        assert isinstance(result["hybrid_rank"], int)
        assert result["fts_rank"] >= 1
        assert result["vector_rank"] >= 1
        assert result["hybrid_rank"] >= 1
        assert 0.0 <= result["fts_score"] <= 1.0
        assert 0.0 <= result["vector_score"] <= 1.0
        assert 0.0 <= result["hybrid_score"] <= 1.0

    # Hybrid ranks are contiguous starting at 1.
    hybrid_ranks = [result["hybrid_rank"] for result in results]
    assert hybrid_ranks == list(range(1, len(results) + 1))

    # Hybrid scores are in descending order.
    scores = [result["hybrid_score"] for result in results]
    assert scores == sorted(scores, reverse=True)
