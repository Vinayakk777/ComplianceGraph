#!/usr/bin/env python3
"""Evaluate GraphRAG routing and thematic answer coverage.

This is a softer evaluation than the deterministic Recall@k and first-tool
numbers elsewhere in the repo. Global answers are free text assembled from
extracted passages, and key-point coverage is a keyword check over those
reference points. It is reported separately and must not be read as a legal
accuracy benchmark or as the same confidence level as the retrieval metrics.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agent import AgentRunner
from app.agent_planner import PlannerError, build_planner
from app.config import AGENT_MAX_STEPS
from app.db import connect

QUESTIONS_PATH = ROOT / "corpus" / "agent_global_questions.csv"
REPORT_PATH = ROOT / "reports" / "graphrag-evaluation.json"

STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "that",
    "the",
    "their",
    "these",
    "this",
    "to",
    "was",
    "were",
    "what",
    "which",
    "with",
}
WORD_RE = re.compile(r"[a-z0-9]+")


def _terms(text: str) -> set[str]:
    return {
        token
        for token in WORD_RE.findall(text.casefold())
        if len(token) > 2 and token not in STOPWORDS
    }


def key_point_hit(answer: str, point: str) -> bool:
    point_terms = _terms(point)
    if not point_terms:
        return False
    overlap = point_terms & _terms(answer)
    return len(overlap) / len(point_terms) >= 0.6


def key_point_coverage(answer: str, points: list[str]) -> tuple[float, list[str]]:
    if not points:
        return 0.0, []
    hits = [point for point in points if key_point_hit(answer, point)]
    return round(len(hits) / len(points), 4), hits


def load_questions(path: Path = QUESTIONS_PATH) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def _split_tools(value: str | None) -> set[str]:
    return {
        item.strip() for item in (value or "").split("|") if item.strip()
    }


def _split_points(value: str | None) -> list[str]:
    return [
        item.strip() for item in (value or "").split("|") if item.strip()
    ]


def _graphrag_context() -> dict[str, Any]:
    try:
        with connect() as conn:
            return {
                "entities": int(
                    conn.execute(
                        "SELECT count(*) AS c FROM graphrag_entities"
                    ).fetchone()["c"]
                ),
                "relationships": int(
                    conn.execute(
                        "SELECT count(*) AS c FROM graphrag_relationships"
                    ).fetchone()["c"]
                ),
                "communities": int(
                    conn.execute(
                        "SELECT count(DISTINCT community_id) AS c "
                        "FROM graphrag_entities WHERE community_id IS NOT NULL"
                    ).fetchone()["c"]
                ),
                "summaries": int(
                    conn.execute(
                        "SELECT count(*) AS c FROM graphrag_community_summaries "
                        "WHERE status IN ('summarized_llm', "
                        "'summarized_extractive')"
                    ).fetchone()["c"]
                ),
                "too_small": int(
                    conn.execute(
                        "SELECT count(*) AS c FROM graphrag_community_summaries "
                        "WHERE status = 'too_small_to_summarize'"
                    ).fetchone()["c"]
                ),
            }
    except Exception as exc:  # noqa: BLE001 - report boundary
        return {"error": str(exc)}


def summarize(
    rows: list[dict[str, Any]],
    *,
    planner_name: str,
    planner_model: str | None,
    llm_used: bool,
) -> dict[str, Any]:
    global_rows = [row for row in rows if row["question_type"] == "global"]
    local_rows = [row for row in rows if row["question_type"] == "local"]
    total = len(rows)
    first_correct = sum(1 for row in rows if row["first_tool_correct"])
    global_first = sum(
        1
        for row in global_rows
        if row["first_tool"] == "global_search"
    )
    global_any = sum(1 for row in global_rows if row["global_routed"])
    local_clean = sum(
        1 for row in local_rows if not row["global_routed"]
    )
    coverage_values = [
        row["key_point_coverage"] for row in global_rows if row["key_points"]
    ]
    return {
        "evaluation": "GraphRAG local/global routing and thematic key-point coverage",
        "metric_confidence": (
            "SOFTER METRIC. Key-point coverage is a keyword check over "
            "extractive/free-text answers. It is not comparable to the "
            "deterministic Recall@k or first-tool-accuracy numbers, and it "
            "does not establish legal accuracy."
        ),
        "note": (
            "Synthetic fixtures only. Global answers are assembled from "
            "retrieved passages and community context; a key-point hit is not "
            "a correctness judgment."
            + (
                ""
                if llm_used
                else " This run used the deterministic heuristic planner, not "
                "an LLM planner; it is a baseline."
            )
        ),
        "planner": {
            "name": planner_name,
            "model": planner_model,
            "llm_used": llm_used,
        },
        "graphrag_context": _graphrag_context(),
        "questions": total,
        "global_questions": len(global_rows),
        "local_questions": len(local_rows),
        "first_tool_accuracy": (
            round(first_correct / total, 4) if total else 0.0
        ),
        "global_first_tool_accuracy": (
            round(global_first / len(global_rows), 4) if global_rows else None
        ),
        "global_routing_accuracy": (
            round(global_any / len(global_rows), 4) if global_rows else None
        ),
        "local_global_avoidance_accuracy": (
            round(local_clean / len(local_rows), 4) if local_rows else None
        ),
        "mean_key_point_coverage": (
            round(sum(coverage_values) / len(coverage_values), 4)
            if coverage_values
            else None
        ),
        "tool_usage_counts": dict(
            Counter(tool for row in rows for tool in row["selected_tools"])
        ),
        "per_question": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--questions", default=str(QUESTIONS_PATH))
    parser.add_argument(
        "--planner", choices=["auto", "groq", "heuristic"], default="auto"
    )
    parser.add_argument("--max-steps", type=int, default=AGENT_MAX_STEPS)
    parser.add_argument("--min-global-routing", type=float, default=0.6)
    parser.add_argument("--require-llm", action="store_true")
    parser.add_argument("--output", default=str(REPORT_PATH))
    args = parser.parse_args()

    path = Path(args.questions)
    if not path.is_absolute():
        path = ROOT / path
    questions = load_questions(path)
    try:
        planner = build_planner(args.planner)
    except PlannerError as exc:
        print(f"planner unavailable: {exc}", file=sys.stderr)
        return 2
    if args.require_llm and not getattr(planner, "llm_used", False):
        print(
            "ERROR: --require-llm was set but no LLM planner is configured "
            "(set GROQ_API_KEY).",
            file=sys.stderr,
        )
        return 2

    rows: list[dict[str, Any]] = []
    try:
        for question in questions:
            question_type = (question.get("question_type") or "global").strip()
            expected_tools = _split_tools(question.get("expected_tools"))
            points = _split_points(question.get("reference_key_points"))
            runner = AgentRunner(planner=planner, max_steps=args.max_steps)
            try:
                run = runner.run(
                    question["question"],
                    question_id=question["question_id"],
                    max_steps=args.max_steps,
                )
            except Exception as exc:  # noqa: BLE001 - per question
                rows.append(
                    {
                        "question_id": question["question_id"],
                        "question": question["question"],
                        "question_type": question_type,
                        "expected_first_tool": question["expected_first_tool"],
                        "expected_tools": sorted(expected_tools),
                        "selected_tools": [],
                        "first_tool": None,
                        "first_tool_correct": False,
                        "global_routed": False,
                        "key_points": points,
                        "key_points_hit": [],
                        "key_point_coverage": 0.0,
                        "abstained": None,
                        "reason": None,
                        "steps_used": 0,
                        "error": str(exc),
                    }
                )
                continue

            selected = [
                step.tool_called for step in run.steps if step.tool_called
            ]
            first_tool = selected[0] if selected else None
            global_routed = "global_search" in selected
            coverage, hits = key_point_coverage(run.draft.answer, points)
            rows.append(
                {
                    "question_id": question["question_id"],
                    "question": question["question"],
                    "question_type": question_type,
                    "expected_first_tool": question["expected_first_tool"],
                    "expected_tools": sorted(expected_tools),
                    "selected_tools": selected,
                    "first_tool": first_tool,
                    "first_tool_correct": first_tool
                    == question["expected_first_tool"],
                    "global_routed": global_routed,
                    "key_points": points,
                    "key_points_hit": hits,
                    "key_point_coverage": coverage,
                    "abstained": run.abstained,
                    "reason": run.reason,
                    "answer": run.draft.answer,
                    "steps_used": len(run.steps),
                    "run_id": run.run_id,
                }
            )
    finally:
        close = getattr(planner, "close", None)
        if callable(close):
            close()

    report = summarize(
        rows,
        planner_name=planner.name,
        planner_model=getattr(planner, "model", None),
        llm_used=bool(getattr(planner, "llm_used", False)),
    )
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))

    routing = report["global_routing_accuracy"]
    if routing is not None and routing < args.min_global_routing:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
