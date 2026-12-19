#!/usr/bin/env python3
"""Evaluate vector and hybrid search against the synthetic retrieval questions.

This measures fixture retrieval only. It does not establish legal accuracy or
real-world retrieval quality. Results are clearly labelled as an engineering
check, not a measure of legal retrieval quality.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.embeddings import get_embedding_model
from app.hybrid_search import hybrid_search
from app.search import search_passages


def normalize_whitespace(text: str) -> str:
    return " ".join(text.split()).lower()


def load_questions(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def evaluate_method(name: str, search_fn, questions, limit: int, embedder) -> dict:
    top1 = 0
    top3 = 0
    phrase = 0
    rows = []

    for question in questions:
        results = search_fn(question["question"], limit=limit, embedder=embedder)
        docs = [result["doc_id"] for result in results]
        expected_doc = question["expected_doc_id"]
        expected_phrase = normalize_whitespace(question["expected_phrase"])

        rank = docs.index(expected_doc) + 1 if expected_doc in docs else None
        phrase_found = any(
            expected_phrase in normalize_whitespace(result["text"])
            for result in results
        )
        if rank == 1:
            top1 += 1
        if rank is not None and rank <= 3:
            top3 += 1
        if phrase_found:
            phrase += 1

        rows.append(
            {
                "question_id": question["question_id"],
                "expected_doc_id": expected_doc,
                "rank": rank,
                "phrase_in_top_results": phrase_found,
                "top_doc_ids": docs,
            }
        )

    total = len(questions)
    return {
        "method": name,
        "questions": total,
        "top1": top1,
        "top3": top3,
        "phrase_in_top_results": phrase,
        "top1_rate": round(top1 / total, 4) if total else 0.0,
        "top3_rate": round(top3 / total, 4) if total else 0.0,
        "phrase_rate": round(phrase / total, 4) if total else 0.0,
        "note": (
            "Synthetic fixture retrieval only; an engineering check, not "
            "legal accuracy or real-world retrieval quality."
        ),
        "results": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--questions",
        default="corpus/retrieval-questions.csv",
        help="Path to the retrieval questions CSV",
    )
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--min-recall-at-3", type=float, default=0.8)
    args = parser.parse_args()

    path = Path(args.questions)
    if not path.is_absolute():
        path = ROOT / path
    questions = load_questions(path)
    embedder = get_embedding_model()

    vector_result = evaluate_method(
        "vector", search_passages, questions, args.limit, embedder
    )
    hybrid_result = evaluate_method(
        "hybrid", hybrid_search, questions, args.limit, embedder
    )

    summary = {
        "evaluation": "engineering check over synthetic fixtures",
        "note": (
            "Synthetic performance does not establish legal accuracy or "
            "real-world retrieval quality."
        ),
        "methods": [vector_result, hybrid_result],
    }
    print(json.dumps(summary, indent=2))

    total = len(questions)
    if total == 0:
        return 1
    vector_ok = (vector_result["top3"] / total) >= args.min_recall_at_3
    hybrid_ok = (hybrid_result["top3"] / total) >= args.min_recall_at_3
    return 0 if (vector_ok and hybrid_ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
