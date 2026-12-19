from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.agent_log import TraceStore, load_trace
from app.agent_planner import build_planner
from app.agent_tools import ToolContext, ToolResult, execute_tool
from app.answer import AnswerEngine, DraftAnswer
from app.citations import (
    CASE_NUMBER_RE,
    DOC_ID_RE,
    NEUTRAL_CITATION_RE,
    TITLE_RE,
    citation_keys,
    normalize_citation,
)
from app.config import (
    AGENT_HIGH_CONFIDENCE_SCORE,
    AGENT_MAX_RESULTS_PER_TOOL,
    AGENT_MAX_STEPS,
    AGENT_MIN_TERM_COVERAGE,
    AGENT_SEND_PASSAGE_TEXT,
    AGENT_TRACE_TEXT_CHARS,
    ANSWER_MAX_CITATIONS,
    ANSWER_MIN_PASSAGES,
    ANSWER_MIN_SUPPORT_SCORE,
    SYNTHETIC_NOTICE,
)
from app.db import connect


def make_question_id(question: str, provided: str | None = None) -> str:
    if provided:
        cleaned = " ".join(str(provided).split()).strip()
        if cleaned:
            return cleaned[:120]
    digest = hashlib.sha256(question.strip().encode("utf-8")).hexdigest()[:12]
    return f"q_{digest}"


def _safe_error(exc: Exception) -> str:
    message = str(exc).strip() or exc.__class__.__name__
    return message[:500]


def _call_key(name: str, arguments: dict[str, Any]) -> tuple[str, str]:
    return (
        name,
        json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str),
    )


@dataclass
class AgentStep:
    step_number: int
    tool_called: str | None
    arguments: dict[str, Any]
    reasoning: str
    result_summary: str
    result_status: str
    timestamp: datetime
    tool_call_id: str | None = None
    result: ToolResult | None = None
    observation: dict[str, Any] = field(default_factory=dict)

    def history_entry(self) -> dict[str, Any]:
        return {
            "step_number": self.step_number,
            "tool": self.tool_called,
            "arguments": self.arguments,
            "reasoning": self.reasoning,
            "tool_call_id": self.tool_call_id,
            "observation": self.observation,
        }

    def to_dict(self, *, max_text_chars: int = AGENT_TRACE_TEXT_CHARS) -> dict:
        return {
            "step_number": self.step_number,
            "tool_called": self.tool_called,
            "arguments": self.arguments,
            "reasoning": self.reasoning,
            "result_summary": self.result_summary,
            "result_status": self.result_status,
            "timestamp": self.timestamp.isoformat(),
            "result": (
                self.result.as_trace(max_text_chars)
                if self.result is not None
                else self.observation
            ),
        }


@dataclass
class AgentRun:
    run_id: int | None
    question_id: str
    question: str
    planner_name: str
    planner_model: str | None
    llm_used: bool
    max_steps: int
    status: str
    reason: str | None
    steps: list[AgentStep]
    evidence: list[dict[str, Any]]
    draft: DraftAnswer
    warnings: list[str] = field(default_factory=list)
    diagnostics: dict[str, Any] = field(default_factory=dict)

    @property
    def abstained(self) -> bool:
        return self.draft.abstained

    def to_payload(self) -> dict[str, Any]:
        engine = AnswerEngine()
        citation_errors = engine.validate_citations(self.draft.citations)
        evidence_count = len(self.evidence)
        return {
            "run_id": self.run_id,
            "question_id": self.question_id,
            "question": self.question,
            "planner": {
                "name": self.planner_name,
                "model": self.planner_model,
                "llm_used": self.llm_used,
            },
            "status": self.status,
            "abstained": self.abstained,
            "reason": self.reason,
            "max_steps": self.max_steps,
            "steps_used": len(self.steps),
            "evidence_count": evidence_count,
            "trace": [
                step.to_dict(max_text_chars=AGENT_TRACE_TEXT_CHARS)
                for step in self.steps
            ],
            "answer": self.draft.answer,
            "citations": [
                {
                    "chunk_id": citation.chunk_id,
                    "document_id": citation.document_id,
                    "doc_id": citation.doc_id,
                    "ordinal": citation.ordinal,
                    "char_start": citation.char_start,
                    "char_end": citation.char_end,
                    "text": citation.text,
                    "url": citation.url,
                    "score": citation.score,
                }
                for citation in self.draft.citations
            ],
            "citation_validation_errors": citation_errors,
            "supporting_passages": self.draft.passages,
            "diagnostics": self.diagnostics,
            "warnings": self.warnings,
            "synthetic_notice": SYNTHETIC_NOTICE,
            "disclaimer": "Research aid. Verify against the official record.",
        }


def _merge_evidence(
    existing: list[dict[str, Any]], new: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    by_chunk: dict[int, dict[str, Any]] = {
        int(item["chunk_id"]): dict(item) for item in existing
    }
    for item in new:
        chunk_id = int(item["chunk_id"])
        candidate = dict(item)
        source = candidate.get("source_tool")
        candidate_sources = set(candidate.get("source_tools") or [])
        if source:
            candidate_sources.add(str(source))
        candidate["source_tools"] = sorted(candidate_sources)

        if chunk_id not in by_chunk:
            by_chunk[chunk_id] = candidate
            continue

        prior = by_chunk[chunk_id]
        combined_sources = set(prior.get("source_tools") or [])
        combined_sources.update(candidate_sources)
        candidate["source_tools"] = sorted(combined_sources)
        prior["source_tools"] = sorted(combined_sources)

        candidate_score = float(candidate.get("agent_score") or 0.0)
        prior_score = float(prior.get("agent_score") or 0.0)
        if candidate_score >= prior_score:
            by_chunk[chunk_id] = candidate

    merged = list(by_chunk.values())
    for item in merged:
        score = float(item.get("agent_score") or item.get("score") or 0.0)
        item["agent_score"] = score
        item["score"] = score

    # Prefer non-header passages when other evidence exists. The first chunk
    # of each fixture contains the synthetic banner and case metadata; it is
    # useful provenance but a poor answer sentence.
    non_headers = [
        item
        for item in merged
        if not (
            int(item.get("ordinal") or 0) == 0
            and str(item.get("text") or "").strip().lower().startswith("synthetic")
        )
    ]
    if non_headers:
        merged = non_headers

    return sorted(
        merged,
        key=lambda item: (
            -float(item.get("agent_score") or 0.0),
            0 if item.get("source_tool") == "citation_lookup" else 1,
            int(item.get("rank") or 0),
            str(item.get("doc_id") or ""),
            int(item.get("ordinal") or 0),
        ),
    )


_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
        "but",
        "by",
        "can",
        "case",
        "cases",
        "could",
        "court",
        "courts",
        "describe",
        "did",
        "do",
        "does",
        "explain",
        "find",
        "for",
        "from",
        "give",
        "had",
        "has",
        "have",
        "held",
        "hold",
        "how",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "may",
        "might",
        "must",
        "not",
        "of",
        "on",
        "or",
        "search",
        "should",
        "show",
        "so",
        "summarise",
        "summarize",
        "tell",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "would",
    }
)
_WORD_RE = re.compile(r"[a-z0-9]+")


def _content_terms(text: str) -> set[str]:
    return {
        token
        for token in _WORD_RE.findall(text.lower())
        if len(token) > 2 and token not in _STOPWORDS
    }


def _clean_reference(value: str) -> str:
    return " ".join(value.split()).strip().rstrip(".,;:")


def _question_references(question: str) -> list[str]:
    """Return citation-like values that the question explicitly names."""

    references: list[str] = []
    for pattern in (NEUTRAL_CITATION_RE, CASE_NUMBER_RE, DOC_ID_RE):
        references.extend(
            _clean_reference(match.group(0)) for match in pattern.finditer(question)
        )
    references.extend(
        _clean_reference(f"{match.group('left')} v. {match.group('right')}")
        for match in TITLE_RE.finditer(question)
    )
    seen: set[str] = set()
    unique: list[str] = []
    for reference in references:
        key = normalize_citation(reference)
        if key and key not in seen:
            seen.add(key)
            unique.append(reference)
    return unique


def _resolved_references(steps: list[AgentStep]) -> tuple[set[str], set[str]]:
    """Collect document identifiers surfaced by any successful tool call."""

    values: set[str] = set()
    keys: set[str] = set()
    for step in steps:
        result = step.result
        if result is None:
            continue
        for item in result.results:
            if item.get("doc_id"):
                values.add(normalize_citation(str(item["doc_id"])))
        details = result.details or {}
        for document in details.get("documents") or []:
            for key in ("doc_id", "case_number", "neutral_citation", "title"):
                value = document.get(key)
                if value:
                    values.add(normalize_citation(str(value)))
                    keys.update(citation_keys(str(value)))
        for node in details.get("nodes") or []:
            if node.get("doc_id"):
                values.add(normalize_citation(str(node["doc_id"])))
        for relationship in details.get("relationships") or []:
            for key in ("source_doc_id", "target_doc_id"):
                if relationship.get(key):
                    values.add(normalize_citation(str(relationship[key])))
    return values, keys


def assess_evidence(
    question: str,
    steps: list[AgentStep],
    evidence: list[dict[str, Any]],
) -> tuple[bool, str | None, dict[str, Any]]:
    """Apply deterministic sufficiency guardrails before drafting an answer.

    These guardrails do not judge legal correctness. They prevent two concrete
    failure modes: answering about a citation that no tool could resolve, and
    treating a generic semantic neighbour as support for an unrelated question.
    """

    if not evidence:
        return True, None, {"checked": False, "reason": "no_evidence_to_assess"}

    resolved_values, resolved_keys = _resolved_references(steps)
    unresolved: list[str] = []
    for reference in _question_references(question):
        key = normalize_citation(reference)
        if key in resolved_values:
            continue
        if citation_keys(reference) & resolved_keys:
            continue
        unresolved.append(reference)

    top_score = max(
        float(item.get("agent_score") or item.get("score") or 0.0)
        for item in evidence
    )
    question_terms = _content_terms(question)
    evidence_terms = _content_terms(
        " ".join(str(item.get("text") or "") for item in evidence)
    )
    matched = question_terms & evidence_terms
    coverage = len(matched) / len(question_terms) if question_terms else 1.0

    diagnostics: dict[str, Any] = {
        "checked": True,
        "top_score": round(top_score, 4),
        "high_confidence_score": AGENT_HIGH_CONFIDENCE_SCORE,
        "term_coverage": round(coverage, 4),
        "minimum_term_coverage": AGENT_MIN_TERM_COVERAGE,
        "question_terms": sorted(question_terms),
        "matched_terms": sorted(matched),
        "unresolved_references": unresolved,
    }

    if unresolved:
        return False, "unresolved_citation", diagnostics
    if (
        top_score < AGENT_HIGH_CONFIDENCE_SCORE
        and coverage < AGENT_MIN_TERM_COVERAGE
    ):
        return False, "low_evidence_coverage", diagnostics
    return True, None, diagnostics


class AgentRunner:
    """Run the plan → tool → observe loop with guardrails and a decision trace."""

    def __init__(
        self,
        *,
        planner=None,
        embedder=None,
        conn=None,
        graph_client=None,
        trace_store: TraceStore | None = None,
        answer_engine: AnswerEngine | None = None,
        max_steps: int = AGENT_MAX_STEPS,
    ) -> None:
        self.planner = planner or build_planner()
        self.embedder = embedder
        self._conn = conn
        self._graph_client = graph_client
        self._trace_store = trace_store
        self._owns_trace = trace_store is None
        self.max_steps = max(1, min(int(max_steps), 4))
        self.answer_engine = answer_engine or AnswerEngine(
            min_support_score=ANSWER_MIN_SUPPORT_SCORE,
            min_passages=ANSWER_MIN_PASSAGES,
            max_citations=ANSWER_MAX_CITATIONS,
            detect_conflicts=False,
        )

    def _make_trace_store(self) -> TraceStore:
        if self._trace_store is None:
            self._trace_store = TraceStore()
        return self._trace_store

    def run(
        self,
        question: str,
        *,
        question_id: str | None = None,
        max_steps: int | None = None,
    ) -> AgentRun:
        question = " ".join(question.split()).strip()
        if not question:
            raise ValueError("question must not be empty")
        steps_limit = self.max_steps if max_steps is None else max(
            1, min(int(max_steps), 4)
        )
        qid = make_question_id(question, question_id)
        store = self._make_trace_store()
        run_id = store.start_run(
            question_id=qid,
            question=question,
            planner=self.planner.name,
            model=getattr(self.planner, "model", None),
            llm_used=bool(getattr(self.planner, "llm_used", False)),
            max_steps=steps_limit,
            metadata={"tool_names": sorted(_tool_names())},
        )

        owns_conn = self._conn is None
        conn = self._conn or connect()
        context = ToolContext(
            conn=conn,
            embedder=self.embedder,
            graph_client=self._graph_client,
            max_results=AGENT_MAX_RESULTS_PER_TOOL,
        )
        steps: list[AgentStep] = []
        evidence: list[dict[str, Any]] = []
        history: list[dict[str, Any]] = []
        seen_calls: set[tuple[str, str]] = set()
        duplicate_calls = 0
        planner_error: str | None = None
        final_planner_message: str | None = None
        max_steps_reached = False

        try:
            for step_number in range(1, steps_limit + 1):
                try:
                    decision = self.planner.decide(
                        question, history, max_steps=steps_limit
                    )
                except Exception as exc:  # noqa: BLE001 - planner boundary
                    planner_error = _safe_error(exc)
                    step = AgentStep(
                        step_number=step_number,
                        tool_called=None,
                        arguments={},
                        reasoning="The planner failed before selecting another tool.",
                        result_summary=f"Planner error: {planner_error}",
                        result_status="planner_error",
                        timestamp=datetime.now(UTC),
                        observation={"status": "error", "error": planner_error},
                    )
                    steps.append(step)
                    store.record_step(
                        run_id=run_id,
                        question_id=qid,
                        step_number=step_number,
                        tool_called=None,
                        arguments={},
                        reasoning=step.reasoning,
                        result_summary=step.result_summary,
                        result_status="planner_error",
                        result_payload=step.observation,
                    )
                    break

                if decision.kind == "final":
                    final_planner_message = decision.final_message or decision.reasoning
                    step = AgentStep(
                        step_number=step_number,
                        tool_called=None,
                        arguments={},
                        reasoning=decision.reasoning,
                        result_summary=(
                            final_planner_message
                            or "Planner finalized without a tool call."
                        ),
                        result_status="final",
                        timestamp=datetime.now(UTC),
                        observation={
                            "status": "final",
                            "message": final_planner_message or "",
                        },
                    )
                    steps.append(step)
                    store.record_step(
                        run_id=run_id,
                        question_id=qid,
                        step_number=step_number,
                        tool_called=None,
                        arguments={},
                        reasoning=step.reasoning,
                        result_summary=step.result_summary,
                        result_status="final",
                        result_payload=step.observation,
                    )
                    break

                name = decision.tool_name or "unknown"
                arguments = decision.arguments or {}
                key = _call_key(name, arguments)
                if key in seen_calls:
                    duplicate_calls += 1
                    result = ToolResult(
                        tool=name,
                        arguments=arguments,
                        status="error",
                        summary=(
                            f"Duplicate tool call blocked: {name} was already "
                            "called with the same arguments."
                        ),
                        error="duplicate_call",
                    )
                else:
                    seen_calls.add(key)
                    result = execute_tool(name, arguments, ctx=context)

                if result.status in {"ok", "partial"} and result.results:
                    evidence = _merge_evidence(evidence, result.results)

                step = AgentStep(
                    step_number=step_number,
                    tool_called=name,
                    arguments=arguments,
                    reasoning=decision.reasoning,
                    result_summary=result.summary,
                    result_status=result.status,
                    timestamp=datetime.now(UTC),
                    tool_call_id=decision.tool_call_id,
                    result=result,
                    observation=result.as_observation(
                        include_text=AGENT_SEND_PASSAGE_TEXT
                    ),
                )
                steps.append(step)
                history.append(step.history_entry())
                store.record_step(
                    run_id=run_id,
                    question_id=qid,
                    step_number=step_number,
                    tool_called=name,
                    arguments=arguments,
                    reasoning=step.reasoning,
                    result_summary=step.result_summary,
                    result_status=result.status,
                    result_payload=result.as_trace(max_text_chars=AGENT_TRACE_TEXT_CHARS),
                )
            else:
                max_steps_reached = True

            evidence_sufficient, guardrail_reason, evidence_assessment = (
                assess_evidence(question, steps, evidence)
            )
            if evidence_sufficient:
                draft = self.answer_engine.draft(question, evidence)
            else:
                draft = DraftAnswer(
                    answer="",
                    abstained=True,
                    reason=guardrail_reason,
                    citations=[],
                    passages=evidence,
                )
        finally:
            context.close()
            if owns_conn:
                conn.close()

        status = "answered" if not draft.abstained else "abstained"
        reason: str | None = None
        if draft.abstained:
            if planner_error and not evidence:
                reason = "planner_error"
            elif not evidence:
                reason = "no_evidence"
            elif guardrail_reason:
                reason = guardrail_reason
            elif max_steps_reached:
                reason = "max_steps_without_sufficient_evidence"
            else:
                reason = draft.reason or "insufficient_support"

        warnings: list[str] = []
        if planner_error:
            warnings.append(f"planner_error: {planner_error}")
        if store.warning:
            warnings.append(store.warning)
        if duplicate_calls:
            warnings.append(f"blocked {duplicate_calls} duplicate tool call(s)")

        diagnostics = {
            "tool_sequence": [
                step.tool_called for step in steps if step.tool_called
            ],
            "tools_used": sorted(
                {step.tool_called for step in steps if step.tool_called}
            ),
            "duplicate_calls": duplicate_calls,
            "planner_error": planner_error,
            "max_steps_reached": max_steps_reached,
            "final_planner_message": final_planner_message,
            "evidence_assessment": evidence_assessment,
            "trace_run_id": run_id,
        }

        run = AgentRun(
            run_id=run_id,
            question_id=qid,
            question=question,
            planner_name=self.planner.name,
            planner_model=getattr(self.planner, "model", None),
            llm_used=bool(getattr(self.planner, "llm_used", False)),
            max_steps=steps_limit,
            status=status,
            reason=reason,
            steps=steps,
            evidence=evidence,
            draft=draft,
            warnings=warnings,
            diagnostics=diagnostics,
        )
        store.finish_run(
            run_id=run_id,
            status=status,
            reason=reason,
            steps_used=len(steps),
            evidence_count=len(evidence),
            answer=draft.answer,
            metadata=diagnostics,
        )
        if self._owns_trace:
            store.close()
            self._trace_store = None
        return run


def _tool_names() -> set[str]:
    from app.agent_tools import TOOL_NAMES

    return TOOL_NAMES


def get_agent_trace(run_id: int) -> dict[str, Any] | None:
    return load_trace(run_id)
