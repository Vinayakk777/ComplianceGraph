from __future__ import annotations

import csv

import pytest

from app.config import ROOT
from app.embeddings import get_embedding_model
from app.ingest import ingest_manifest
from app.search import search_passages

QUESTIONS = ROOT / "corpus" / "retrieval-questions.csv"


def load_questions() -> list[dict[str, str]]:
    with QUESTIONS.open("r", encoding="utf-8-sig", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def normalize_whitespace(text: str) -> str:
    return " ".join(text.split()).lower()


@pytest.mark.db
@pytest.mark.model
def test_search_against_synthetic_questions(clean_db) -> None:
    """Retrieval smoke test with the pinned local model.

    This is a synthetic-fixture check. It does not establish legal accuracy or
    real-world retrieval quality.
    """

    embedder = get_embedding_model()
    stats = ingest_manifest("corpus/manifest.csv", embedder=embedder)
    assert stats["errors"] == []

    questions = load_questions()
    assert len(questions) == 15

    top1 = 0
    top3 = 0
    phrase_in_top5 = 0

    for row in questions:
        results = search_passages(row["question"], limit=5, embedder=embedder)
        docs = [result["doc_id"] for result in results]
        if docs[:1] == [row["expected_doc_id"]]:
            top1 += 1
        if row["expected_doc_id"] in docs[:3]:
            top3 += 1
        if any(
            normalize_whitespace(row["expected_phrase"])
            in normalize_whitespace(result["text"])
            for result in results
        ):
            phrase_in_top5 += 1

    total = len(questions)
    print(
        f"\nretrieval: top1={top1}/{total} top3={top3}/{total} "
        f"phrase_in_top5={phrase_in_top5}/{total}"
    )

    assert top3 / total >= 0.8
    assert phrase_in_top5 / total >= 0.8
