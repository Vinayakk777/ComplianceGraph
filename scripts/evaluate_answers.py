#!/usr/bin/env python3
"""Evaluate answer generation over the synthetic answer-evaluation set.

This measures citation resolution and abstention behavior over synthetic
fixtures only. It is an engineering check, not a measure of legal correctness.
Automatic checks (citation resolution, abstention, answer presence) are
distinguished from human judgments of claim support, which are not performed
here and must not be inferred from these results.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.answer import AnswerEngine
from app.embeddings import get_embedding_model
from app.search import search_passages


def load_questions(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--questions",
        default="corpus/answer-evaluation-questions.csv",
        help="Path to the answer evaluation questions CSV",
    )
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()

    path = Path(args.questions)
    if not path.is_absolute():
        path = ROOT / path
    questions = load_questions(path)
    embedder = get_embedding_model()
    engine = AnswerEngine()

    total = len(questions)
    answered = 0
    abstained = 0
    citation_errors = 0
    citations_total = 0
    supported_answered = 0
    unsupported_answered = 0
    unsupported_abstained = 0
    rows = []

    for question in questions:
        qid = question["question_id"]
        q = question["question"]
        expected_answerable = question["expected_answerable"].strip().lower() == "true"

        results = search_passages(q, limit=args.limit, embedder=embedder)
        draft = engine.draft(q, results)
        errors = engine.validate_citations(draft.citations)

        citations_total += len(draft.citations)
        citation_errors += len(errors)

        if draft.abstained:
            abstained += 1
            if not expected_answerable:
                unsupported_abstained += 1
        else:
            answered += 1
            if expected_answerable:
                supported_answered += 1
            else:
                unsupported_answered += 1

        rows.append(
            {
                "question_id": qid,
                "question": q,
                "expected_answerable": expected_answerable,
                "abstained": draft.abstained,
                "reason": draft.reason,
                "answer_length": len(draft.answer),
                "citation_count": len(draft.citations),
                "citation_errors": errors,
                "expected_doc_id": question.get("expected_doc_id") or "",
                "cited_doc_ids": [c.doc_id for c in draft.citations],
                "question_type": question.get("question_type", ""),
            }
        )

    summary = {
        "questions": total,
        "note": (
            "Synthetic fixture evaluation only; automatic checks are engineering "
            "checks. Human judgments of claim support are not performed here and "
            "must not be inferred. Passing synthetic checks does not prove legal "
            "correctness."
        ),
        "automatic_checks": {
            "answered": answered,
            "abstained": abstained,
            "citations_total": citations_total,
            "citation_errors": citation_errors,
            "citation_resolution_rate": round(
                1 - (citation_errors / citations_total), 4
            )
            if citations_total
            else 1.0,
            "supported_answered": supported_answered,
            "unsupported_answered": unsupported_answered,
            "unsupported_abstained": unsupported_abstained,
        },
        "human_judgments": {
            "note": "Not performed. Claim-support judgments require human review.",
            "claim_support_verified": False,
        },
        "results": rows,
    }
    print(json.dumps(summary, indent=2))

    # Fail only on citation resolution errors, which indicate a bug.
    return 0 if citation_errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
