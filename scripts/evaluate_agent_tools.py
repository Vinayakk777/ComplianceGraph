#!/usr/bin/env python3
"""Evaluate agent tool-selection accuracy over the synthetic corpus.

This measures whether the planner chooses the right retrieval tool for a
question. It is an engineering check over fictional fixtures, not a measure of
legal accuracy. When no GROQ_API_KEY is configured the script evaluates the
deterministic heuristic fallback, and the report says so explicitly.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agent import AgentRunner
from app.agent_planner import PlannerError, build_planner
from app.config import AGENT_MAX_STEPS

QUESTIONS_PATH = ROOT / "corpus" / "agent-tool-questions.csv"
REPORT_PATH = ROOT / "reports" / "agent-tool-evaluation.json"


def load_questions(path: Path = QUESTIONS_PATH) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def _split_tools(value: str | None) -> set[str]:
    return {
        item.strip()
        for item in (value or "").split("|")
        if item.strip()
    }


def summarize_selection(
    rows: list[dict[str, Any]],
    *,
    planner_name: str,
    planner_model: str | None,
    llm_used: bool,
) -> dict[str, Any]:
    total = len(rows)
    first_correct = sum(1 for row in rows if row["first_tool_correct"])
    recalled = sum(1 for row in rows if row["expected_tool_recalled"])
    unsupported = [row for row in rows if row["expect_abstain"]]
    abstention_correct = sum(
        1 for row in unsupported if row["abstained"] == row["expect_abstain"]
    )
    confusion: dict[str, dict[str, int]] = {}
    for row in rows:
        expected = row["expected_first_tool"] or "none"
        actual = row["first_tool"] or "none"
        confusion.setdefault(expected, {})
        confusion[expected][actual] = confusion[expected].get(actual, 0) + 1

    return {
        "evaluation": "agent tool-selection over synthetic fixtures",
        "note": (
            "Engineering check only. Synthetic performance does not establish "
            "legal accuracy or real-world retrieval quality."
            + (
                ""
                if llm_used
                else " This run used the deterministic heuristic fallback, not "
                "an LLM planner; it is a baseline, not an LLM result."
            )
        ),
        "planner": {
            "name": planner_name,
            "model": planner_model,
            "llm_used": llm_used,
        },
        "questions": total,
        "first_tool_accuracy": round(first_correct / total, 4) if total else 0.0,
        "acceptable_tool_recall": round(recalled / total, 4) if total else 0.0,
        "abstention_accuracy": (
            round(abstention_correct / len(unsupported), 4) if unsupported else None
        ),
        "unsupported_questions": len(unsupported),
        "mean_steps": round(
            sum(int(row["steps_used"]) for row in rows) / total, 4
        )
        if total
        else 0.0,
        "tool_usage_counts": dict(
            Counter(tool for row in rows for tool in row["selected_tools"])
        ),
        "first_tool_confusion": confusion,
        "per_question": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--questions",
        default=str(QUESTIONS_PATH),
        help="Path to the tool-selection questions CSV",
    )
    parser.add_argument(
        "--planner",
        choices=["auto", "groq", "heuristic"],
        default="auto",
    )
    parser.add_argument("--max-steps", type=int, default=AGENT_MAX_STEPS)
    parser.add_argument("--min-first-tool-accuracy", type=float, default=0.6)
    parser.add_argument("--require-llm", action="store_true")
    parser.add_argument(
        "--output",
        default=str(REPORT_PATH),
        help="Path for the JSON report",
    )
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
            runner = AgentRunner(planner=planner, max_steps=args.max_steps)
            try:
                run = runner.run(
                    question["question"],
                    question_id=question["question_id"],
                    max_steps=args.max_steps,
                )
            except Exception as exc:  # noqa: BLE001 - per-question boundary
                rows.append(
                    {
                        "question_id": question["question_id"],
                        "question": question["question"],
                        "expected_first_tool": question["expected_first_tool"],
                        "expected_tools": sorted(
                            _split_tools(question["expected_tools"])
                        ),
                        "selected_tools": [],
                        "first_tool": None,
                        "first_tool_correct": False,
                        "expected_tool_recalled": False,
                        "expect_abstain": question["expect_abstain"].lower()
                        == "true",
                        "abstained": None,
                        "steps_used": 0,
                        "error": str(exc),
                    }
                )
                continue

            selected = [
                step.tool_called for step in run.steps if step.tool_called
            ]
            expected_tools = _split_tools(question["expected_tools"])
            first_tool = selected[0] if selected else None
            rows.append(
                {
                    "question_id": question["question_id"],
                    "question": question["question"],
                    "expected_first_tool": question["expected_first_tool"],
                    "expected_tools": sorted(expected_tools),
                    "selected_tools": selected,
                    "first_tool": first_tool,
                    "first_tool_correct": first_tool
                    == question["expected_first_tool"],
                    "expected_tool_recalled": bool(
                        set(selected) & expected_tools
                    ),
                    "expect_abstain": question["expect_abstain"].lower()
                    == "true",
                    "abstained": run.abstained,
                    "reason": run.reason,
                    "steps_used": len(run.steps),
                    "run_id": run.run_id,
                }
            )
    finally:
        close = getattr(planner, "close", None)
        if callable(close):
            close()

    report = summarize_selection(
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

    if report["first_tool_accuracy"] < args.min_first_tool_accuracy:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
