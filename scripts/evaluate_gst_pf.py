#!/usr/bin/env python3
"""Evaluate the 30 GST/PF sample questions through three acceptance gates.

Gates:
1. Calculator accuracy: the deterministic router must select the expected
   calculator function and arguments; the returned structure must match the
   public calculator contract; the result and final numerical answer must
   exactly match ``app.tools.gst_calculator`` output. No LLM is called and no
   arithmetic is performed outside the calculator module.
2. Routing accuracy: every question must reach its expected route. Any wrong
   route or abstention mismatch fails the run with a non-zero exit code.
3. Citation validity: existing ``AnswerEngine.validate_citations`` checks are
   preserved, cited source doc IDs are verified against
   ``corpus/gst_pf/manifest.csv``, and ``expected_min_citations`` is enforced.

The evaluation is an engineering check over the curated GST/PF corpus. It is
not a legal-accuracy benchmark.

Negative self-tests (injected wrong routing, calculator result, final answer,
and citation source) can be run with ``--negative-tests``. In that mode the
script exits 0 only when the base evaluation passes and every injected fault
causes the relevant gate to fail.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.answer import AnswerEngine, Citation  # noqa: E402
from app.config import CORPUS_CUTOFF_DATE  # noqa: E402
from app.tools import gst_calculator as calc  # noqa: E402

SAMPLE_PATH = ROOT / "corpus" / "gst_pf" / "sample_questions.json"
MANIFEST_PATH = ROOT / "corpus" / "gst_pf" / "manifest.csv"
REPORT_PATH = ROOT / "reports" / "gst-pf-evaluation.json"
CORPUS_DIR = ROOT / "corpus" / "gst_pf"
RAW_DIR = CORPUS_DIR / "raw"
HSN_DIR = CORPUS_DIR / "hsn"

CALCULATOR_RESULT_KEYS: dict[str, set[str]] = {
    "lookup_gst_rate": {"rate", "effective_date", "source_doc_id"},
    "check_itc_eligibility": {"eligible", "reason", "source_doc_id"},
    "calculate_pf": {
        "employee_share",
        "employer_share",
        "epf_share",
        "eps_share",
        "capped_wage",
        "total_pf",
    },
    "lookup_pf_ceiling": {"ceiling", "effective_date", "source"},
    "lookup_gst_threshold": {"threshold", "effective_date", "source_doc_id"},
}

SOURCE_KEYS: dict[str, str] = {
    "lookup_gst_rate": "source_doc_id",
    "check_itc_eligibility": "source_doc_id",
    "lookup_pf_ceiling": "source",
    "lookup_gst_threshold": "source_doc_id",
}

SOURCE_CATEGORIES: dict[str, set[str]] = {
    "lookup_gst_rate": {"hsn_table"},
    "check_itc_eligibility": {"gst_circular"},
    "lookup_pf_ceiling": {"pf_rule"},
    "lookup_gst_threshold": {"gst_council_minute", "gst_notification"},
}

DATE_KEYS = {"lookup_gst_rate", "lookup_pf_ceiling", "lookup_gst_threshold"}


@dataclass(frozen=True)
class RouteDecision:
    route: str
    calculator_call: dict[str, Any] | None = None
    reason: str = ""


@dataclass(frozen=True)
class GraphRelation:
    relationship_type: str
    source_doc_id: str
    target_doc_id: str
    evidence_start: int
    evidence_end: int
    evidence_text: str


@dataclass
class ComplianceResponse:
    route: str
    calculator_call: dict[str, Any] | None = None
    calculator_result: Any = None
    final_answer: str = ""
    abstained: bool = False
    reason: str | None = None
    citations: list[Citation] = field(default_factory=list)
    relationship: dict[str, Any] | None = None
    error: str | None = None


def load_questions(path: Path = SAMPLE_PATH) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as handle:
        questions = json.load(handle)
    if not isinstance(questions, list):
        raise ValueError("sample questions file must contain a JSON list")
    return questions


def load_manifest(path: Path = MANIFEST_PATH) -> dict[str, dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return {row["doc_id"]: row for row in csv.DictReader(handle)}


def _read_document_text(doc_id: str) -> str:
    for subdir, suffix in (("raw", "txt"), ("hsn", "json")):
        path = CORPUS_DIR / subdir / f"{doc_id}.{suffix}"
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="ignore")
    return ""


def _make_citation(
    doc_id: str,
    *,
    start: int = 0,
    end: int | None = None,
    needle: str | None = None,
) -> Citation:
    text = _read_document_text(doc_id)
    if needle and text:
        index = text.lower().find(needle.lower())
        if index >= 0:
            start = max(0, index - 80)
    start = max(0, min(start, len(text)))
    if end is None:
        end = min(len(text), start + 500)
    end = max(start + 1, min(end, len(text) if text else start + 1))
    return Citation(
        chunk_id=1,
        document_id=1,
        doc_id=doc_id,
        ordinal=0,
        char_start=start,
        char_end=end,
        text=text[start:end],
        url=f"/documents/{doc_id}?chunk=1",
    )


def _route_decision(
    route: str,
    function: str | None = None,
    arguments: dict[str, Any] | None = None,
    reason: str = "",
) -> RouteDecision:
    call = None
    if function is not None:
        call = {"function": function, "arguments": arguments or {}}
    return RouteDecision(route=route, calculator_call=call, reason=reason)


def _parse_money(match: re.Match[str]) -> int:
    return int(match.group(1).replace(",", ""))


def route_question(question: str) -> RouteDecision:
    """Deterministically route a GST/PF question from its text alone."""

    normalized = " ".join(question.split())
    lowered = normalized.lower()

    # Out-of-corpus questions must abstain before any topical keyword match.
    if re.search(r"\b80c\b|payment of gratuity|right to information", lowered):
        return _route_decision(
            "abstain", reason="question topic is outside the GST/PF corpus"
        )

    # Amendment / supersession questions need the corpus relationship graph.
    if re.search(r"\bsupersed(?:e|es|ed|ing)?\b|\bamend(?:s|ed|ing|ment|ments)?\b", lowered):
        return _route_decision("graph_traverse", reason="amendment/supersession intent")

    # HSN rate questions.
    hsn_match = re.search(r"\bhsn\s+code\s+(\d{4})\b", lowered)
    if hsn_match:
        return _route_decision(
            "calculator",
            "lookup_gst_rate",
            {"hsn_code": hsn_match.group(1)},
            reason="HSN rate lookup",
        )

    # PF ceiling.
    if "wage ceiling" in lowered and any(
        term in lowered for term in ("provident fund", "epf", "pf")
    ):
        return _route_decision(
            "calculator",
            "lookup_pf_ceiling",
            {},
            reason="PF wage ceiling lookup",
        )

    # GST threshold.
    if "threshold" in lowered:
        if "38th gst council" in lowered or re.search(r"\bgoods\b", lowered):
            return _route_decision(
                "calculator",
                "lookup_gst_threshold",
                {"category": "goods"},
                reason="GST goods threshold lookup",
            )
        if "services" in lowered or "12/2017" in lowered:
            return _route_decision(
                "calculator",
                "lookup_gst_threshold",
                {"category": "services"},
                reason="GST services threshold lookup",
            )

    # PF calculation from explicit basic wage and dearness allowance amounts.
    if (
        ("pf contributions" in lowered or "provident fund contributions" in lowered)
        and "basic wage" in lowered
    ):
        basic_match = re.search(r"basic wages? of rs\.?\s*([\d,]+)", lowered)
        da_match = re.search(r"dearness allowance of rs\.?\s*([\d,]+)", lowered)
        if basic_match and da_match:
            return _route_decision(
                "calculator",
                "calculate_pf",
                {
                    "basic_wage": _parse_money(basic_match),
                    "da": _parse_money(da_match),
                },
                reason="PF contribution calculation",
            )

    # Input tax credit questions. Ex-Works scenarios map to the recoverable
    # business-input rule; the remaining motor-vehicle scenarios map to the
    # blocked-credit rule. Some Ex-Works questions ask about deemed receipt
    # under s.16(2)(b) without using the literal phrase "input tax credit".
    if "ex-works" in lowered or "exw" in lowered:
        return _route_decision(
            "calculator",
            "check_itc_eligibility",
            {"transaction_type": "raw_material_business"},
            reason="ITC on business inputs / Ex-Works receipt",
        )

    if "input tax credit" in lowered or re.search(r"\bitc\b", lowered):
        if "raw material" in lowered:
            return _route_decision(
                "calculator",
                "check_itc_eligibility",
                {"transaction_type": "raw_material_business"},
                reason="ITC on business inputs / Ex-Works receipt",
            )
        if any(
            term in lowered
            for term in (
                "motor vehicle",
                "authorised dealer",
                "authorized dealer",
                "demo vehicle",
                "seating capacity",
                "staff and management",
                "test drives",
            )
        ):
            return _route_decision(
                "calculator",
                "check_itc_eligibility",
                {"transaction_type": "motor_vehicle_personal_use"},
                reason="ITC on blocked motor-vehicle use",
            )

    return _route_decision("unrouted", reason="no deterministic routing rule matched")


def _notification_number(number: str, year: str) -> str:
    return f"{int(number)}/{year}"


def _title_notification_number(title: str) -> str | None:
    match = re.match(r"\s*(\d{1,3})\s*/\s*(\d{4})", title or "")
    if not match:
        return None
    return _notification_number(match.group(1), match.group(2))


def _find_target_notification_match(
    text: str, target_number: str
) -> re.Match[str] | None:
    for match in re.finditer(
        r"(?<![\d/])(\d{1,3})\s*/\s*(\d{4})(?!\d)", text
    ):
        if (
            _notification_number(match.group(1), match.group(2))
            == target_number
        ):
            return match
    return None


def resolve_graph_relationship(
    question: str, manifest: dict[str, dict[str, str]]
) -> GraphRelation | None:
    """Resolve an amendment/supersession relationship from raw corpus text."""

    lowered = " ".join(question.split()).lower()
    if "supersed" in lowered:
        relation_type = "SUPERSEDES"
        pattern = r"in\s+supersession"
    elif "amend" in lowered:
        relation_type = "AMENDS"
        pattern = r"\b(?:further\s+)?(?:amendments?|amends?)\b"
    else:
        return None

    target_match = re.search(
        r"Notification\s+No\.?\s*(\d{1,3})\s*/\s*(\d{4})",
        question,
        re.IGNORECASE,
    )
    if not target_match:
        return None
    target_number = _notification_number(
        target_match.group(1), target_match.group(2)
    )

    target_candidates = [
        doc_id
        for doc_id, row in manifest.items()
        if row.get("category") == "gst_notification"
        and _title_notification_number(row.get("title", "")) == target_number
        and "rate" in row.get("title", "").lower()
    ]
    if not target_candidates:
        target_candidates = [
            doc_id
            for doc_id, row in manifest.items()
            if row.get("category") == "gst_notification"
            and _title_notification_number(row.get("title", "")) == target_number
        ]
    if not target_candidates:
        return None
    target_doc_id = sorted(target_candidates)[0]

    candidates: list[tuple[int, str, int, int, int, int]] = []
    for doc_id, row in manifest.items():
        if row.get("category") != "gst_notification" or doc_id == target_doc_id:
            continue
        if _title_notification_number(row.get("title", "")) == target_number:
            continue
        text = _read_document_text(doc_id)
        if not text:
            continue
        for relation_match in re.finditer(pattern, text[:5000], re.IGNORECASE):
            window_start = max(0, relation_match.start() - 300)
            window_end = min(len(text), relation_match.end() + 1600)
            window = text[window_start:window_end]
            target_in_window = _find_target_notification_match(
                window, target_number
            )
            if not target_in_window:
                continue
            target_position = window_start + target_in_window.start()
            distance = abs(target_position - relation_match.start())
            candidates.append(
                (
                    distance,
                    doc_id,
                    window_start,
                    window_end,
                    relation_match.start(),
                    target_position,
                )
            )
            break

    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]))
    _, source_doc_id, _, _, relation_start, target_position = candidates[0]
    source_text = _read_document_text(source_doc_id)
    evidence_start = max(0, min(relation_start, target_position) - 120)
    evidence_end = min(
        len(source_text),
        max(relation_start, target_position) + 420,
    )
    return GraphRelation(
        relationship_type=relation_type,
        source_doc_id=source_doc_id,
        target_doc_id=target_doc_id,
        evidence_start=evidence_start,
        evidence_end=evidence_end,
        evidence_text=source_text[evidence_start:evidence_end],
    )


def render_calculator_answer(function_name: str, result: Any) -> str:
    """Format a calculator result without performing any arithmetic."""

    if not isinstance(result, dict) or "error" in result:
        return ""
    if function_name == "lookup_gst_rate":
        return (
            f"GST rate: {result.get('rate')}%; "
            f"effective date: {result.get('effective_date')}; "
            f"source: {result.get('source_doc_id')}."
        )
    if function_name == "check_itc_eligibility":
        return (
            f"ITC eligible: {str(bool(result.get('eligible'))).lower()}. "
            f"{result.get('reason', '')} "
            f"Source: {result.get('source_doc_id')}."
        )
    if function_name == "calculate_pf":
        return (
            f"Employee share: {result.get('employee_share')}; "
            f"Employer share: {result.get('employer_share')}; "
            f"EPF share: {result.get('epf_share')}; "
            f"EPS share: {result.get('eps_share')}; "
            f"Capped wage: {result.get('capped_wage')}; "
            f"Total PF: {result.get('total_pf')}."
        )
    if function_name == "lookup_pf_ceiling":
        return (
            f"PF wage ceiling: {result.get('ceiling')}; "
            f"effective date: {result.get('effective_date')}; "
            f"source: {result.get('source')}."
        )
    if function_name == "lookup_gst_threshold":
        return (
            f"GST threshold: {result.get('threshold')}; "
            f"effective date: {result.get('effective_date')}; "
            f"source: {result.get('source_doc_id')}."
        )
    return ""


def _calculator_citation_needle(function_name: str, result: dict[str, Any]) -> str | None:
    if function_name == "lookup_gst_rate":
        return '"hsn_code"'
    if function_name == "check_itc_eligibility":
        return "input tax credit"
    if function_name == "lookup_pf_ceiling":
        return "fifteen thousand"
    if function_name == "lookup_gst_threshold":
        source = str(result.get("source_doc_id") or "")
        return "40 lakh" if source == "gstcouncil-minute-38" else "twenty lakh"
    return None


class ComplianceEngine:
    """Deterministic GST/PF router + calculator + citation dispatcher."""

    def __init__(
        self,
        *,
        router: Callable[[str], RouteDecision] = route_question,
        calculator: Any = calc,
        manifest: dict[str, dict[str, str]] | None = None,
    ) -> None:
        self.router = router
        self.calculator = calculator
        self.manifest = manifest if manifest is not None else load_manifest()

    def answer(self, question: str) -> ComplianceResponse:
        try:
            decision = self.router(question)
        except Exception as exc:  # noqa: BLE001 - evaluation boundary
            return ComplianceResponse(
                route="error", reason="router_error", error=str(exc)
            )

        if decision.route == "calculator":
            call = decision.calculator_call or {}
            function_name = str(call.get("function") or "")
            arguments = call.get("arguments") or {}
            try:
                result = getattr(self.calculator, function_name)(**arguments)
            except Exception as exc:  # noqa: BLE001 - evaluation boundary
                return ComplianceResponse(
                    route="calculator",
                    calculator_call=call,
                    reason="calculator_error",
                    error=str(exc),
                )
            answer_text = render_calculator_answer(function_name, result)
            citations: list[Citation] = []
            if isinstance(result, dict) and "error" not in result:
                source_key = SOURCE_KEYS.get(function_name)
                source_doc_id = result.get(source_key) if source_key else None
                if isinstance(source_doc_id, str) and source_doc_id:
                    citations.append(
                        _make_citation(
                            source_doc_id,
                            needle=_calculator_citation_needle(
                                function_name, result
                            ),
                        )
                    )
            return ComplianceResponse(
                route="calculator",
                calculator_call=call,
                calculator_result=result,
                final_answer=answer_text,
                citations=citations,
                reason=decision.reason,
            )

        if decision.route == "graph_traverse":
            relation = resolve_graph_relationship(question, self.manifest)
            if relation is None:
                return ComplianceResponse(
                    route="graph_traverse",
                    reason="relationship_not_found",
                    error="no matching corpus relationship",
                )
            verb = "supersedes" if relation.relationship_type == "SUPERSEDES" else "amends"
            citations = [
                _make_citation(
                    relation.source_doc_id,
                    start=relation.evidence_start,
                    end=relation.evidence_end,
                ),
                _make_citation(relation.target_doc_id),
            ]
            return ComplianceResponse(
                route="graph_traverse",
                final_answer=(
                    f"{relation.source_doc_id} ({relation.relationship_type}) "
                    f"{verb} {relation.target_doc_id}."
                ),
                citations=citations,
                relationship={
                    "type": relation.relationship_type,
                    "source_doc_id": relation.source_doc_id,
                    "target_doc_id": relation.target_doc_id,
                    "evidence_start": relation.evidence_start,
                    "evidence_end": relation.evidence_end,
                },
                reason=decision.reason,
            )

        if decision.route == "abstain":
            return ComplianceResponse(
                route="abstain",
                final_answer="I cannot answer this from the available GST/PF corpus.",
                abstained=True,
                reason=decision.reason,
            )

        return ComplianceResponse(
            route=decision.route or "unrouted",
            abstained=False,
            reason=decision.reason,
        )


def _serialize(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _serialize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_serialize(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def validate_calculator_result(
    function_name: str,
    result: Any,
    manifest: dict[str, dict[str, str]],
) -> list[str]:
    """Validate the exact return structure of one calculator call."""

    errors: list[str] = []
    if not isinstance(result, dict):
        return [f"calculator result must be a dict, got {type(result).__name__}"]
    if "error" in result:
        return [f"calculator returned error payload: {result!r}"]
    expected_keys = CALCULATOR_RESULT_KEYS.get(function_name)
    if expected_keys is None:
        return [f"unknown calculator function {function_name!r}"]
    if set(result) != expected_keys:
        errors.append(
            f"result keys {sorted(result)} != expected {sorted(expected_keys)}"
        )

    if function_name == "lookup_gst_rate":
        if not isinstance(result.get("rate"), Decimal):
            errors.append("lookup_gst_rate.rate must be Decimal")
    elif function_name == "check_itc_eligibility":
        if not isinstance(result.get("eligible"), bool):
            errors.append("check_itc_eligibility.eligible must be bool")
        if not isinstance(result.get("reason"), str) or not result["reason"].strip():
            errors.append("check_itc_eligibility.reason must be non-empty str")
    elif function_name == "calculate_pf":
        for key in sorted(expected_keys):
            value = result.get(key)
            if not isinstance(value, Decimal):
                errors.append(f"calculate_pf.{key} must be Decimal")
            elif value.as_tuple().exponent != -2:
                errors.append(
                    f"calculate_pf.{key} must be quantized to 2 decimal places"
                )
    elif function_name == "lookup_pf_ceiling":
        if not isinstance(result.get("ceiling"), Decimal):
            errors.append("lookup_pf_ceiling.ceiling must be Decimal")
    elif function_name == "lookup_gst_threshold":
        if not isinstance(result.get("threshold"), Decimal):
            errors.append("lookup_gst_threshold.threshold must be Decimal")

    if function_name in DATE_KEYS:
        effective_date = result.get("effective_date")
        if not isinstance(effective_date, str):
            errors.append(f"{function_name}.effective_date must be str")
        else:
            try:
                parsed = date.fromisoformat(effective_date)
            except ValueError:
                errors.append(
                    f"{function_name}.effective_date is not an ISO date"
                )
            else:
                if parsed > date.fromisoformat(CORPUS_CUTOFF_DATE):
                    errors.append(
                        f"{function_name}.effective_date {effective_date} "
                        f"is after {CORPUS_CUTOFF_DATE}"
                    )

    source_key = SOURCE_KEYS.get(function_name)
    if source_key:
        doc_id = result.get(source_key)
        if not isinstance(doc_id, str) or not doc_id:
            errors.append(f"{function_name}.{source_key} must be a non-empty str")
        elif doc_id not in manifest:
            errors.append(
                f"{function_name}.{source_key} {doc_id!r} not in manifest"
            )
        else:
            allowed = SOURCE_CATEGORIES.get(function_name, set())
            category = manifest[doc_id].get("category")
            if allowed and category not in allowed:
                errors.append(
                    f"{function_name}.{source_key} {doc_id!r} has unexpected "
                    f"manifest category {category!r}"
                )
    return errors


def _reference_result(
    function_name: str, arguments: dict[str, Any]
) -> tuple[Any, str | None]:
    try:
        function = getattr(calc, function_name)
        return function(**arguments), None
    except Exception as exc:  # noqa: BLE001 - evaluation boundary
        return None, str(exc)


def evaluate_questions(
    questions: list[dict[str, Any]],
    *,
    engine: ComplianceEngine | None = None,
    manifest: dict[str, dict[str, str]] | None = None,
    answer_engine: AnswerEngine | None = None,
) -> dict[str, Any]:
    manifest = manifest if manifest is not None else load_manifest()
    engine = engine if engine is not None else ComplianceEngine(manifest=manifest)
    citation_validator = answer_engine or AnswerEngine()

    rows: list[dict[str, Any]] = []
    for entry in questions:
        qid = entry.get("id", "?")
        question = entry.get("question", "")
        expected_route = entry.get("expected_route")
        expected_call = entry.get("expected_calculator_call")
        expected_abstain = bool(entry.get("expected_abstain"))
        expected_min_citations = int(entry.get("expected_min_citations", 0))

        try:
            response = engine.answer(question)
        except Exception as exc:  # noqa: BLE001 - evaluation boundary
            response = ComplianceResponse(
                route="error", reason="engine_error", error=str(exc)
            )

        actual_route = response.route
        route_correct = actual_route == expected_route
        actual_abstain = bool(response.abstained)
        abstention_correct = actual_abstain == expected_abstain
        routing_passed = route_correct and abstention_correct
        actual_call = response.calculator_call

        if expected_route == "calculator":
            reference = expected_call if isinstance(expected_call, dict) else {}
            expected_function = str(reference.get("function") or "")
            expected_arguments = reference.get("arguments")
            if not isinstance(expected_arguments, dict):
                expected_arguments = {}
            expected_result, reference_error = _reference_result(
                expected_function, expected_arguments
            )
            expected_final_answer = render_calculator_answer(
                expected_function, expected_result
            )

            function_correct = (
                isinstance(actual_call, dict)
                and actual_call.get("function") == expected_function
            )
            arguments_correct = (
                isinstance(actual_call, dict)
                and actual_call.get("arguments") == expected_arguments
            )
            structure_errors = validate_calculator_result(
                expected_function,
                response.calculator_result,
                manifest,
            )
            result_exact = (
                expected_result is not None
                and not structure_errors
                and _serialize(response.calculator_result)
                == _serialize(expected_result)
            )
            final_answer_exact = (
                expected_result is not None
                and response.final_answer == expected_final_answer
            )
            calculator_passed = (
                function_correct
                and arguments_correct
                and not structure_errors
                and result_exact
                and final_answer_exact
                and response.error is None
                and reference_error is None
            )
            calculator_checks = {
                "applicable": True,
                "function_correct": function_correct,
                "arguments_correct": arguments_correct,
                "structure_ok": not structure_errors,
                "structure_errors": structure_errors,
                "result_exact": result_exact,
                "final_answer_exact": final_answer_exact,
                "expected_result": _serialize(expected_result),
                "actual_result": _serialize(response.calculator_result),
                "expected_final_answer": expected_final_answer,
                "actual_final_answer": response.final_answer,
                "passed": calculator_passed,
            }
        else:
            unexpected_calculator_call = (
                actual_call is not None or response.calculator_result is not None
            )
            calculator_checks = {
                "applicable": False,
                "unexpected_calculator_call": unexpected_calculator_call,
                "structure_errors": [],
                "passed": not unexpected_calculator_call,
            }
            expected_result = None
            reference_error = None

        citations = response.citations if isinstance(response.citations, list) else []
        type_errors = [
            "citation entries must be Citation instances"
            for citation in citations
            if not isinstance(citation, Citation)
        ]
        if type_errors:
            existing_errors = type_errors
        else:
            try:
                existing_errors = citation_validator.validate_citations(citations)
            except Exception as exc:  # noqa: BLE001 - evaluation boundary
                existing_errors = [f"citation validation raised: {exc}"]

        citation_doc_ids = [
            citation.doc_id
            for citation in citations
            if isinstance(citation, Citation)
        ]
        manifest_errors = [
            f"cited doc_id {doc_id!r} not in manifest"
            for doc_id in citation_doc_ids
            if doc_id not in manifest
        ]
        missing_expected_sources: list[str] = []
        if expected_route == "calculator" and isinstance(expected_result, dict):
            source_key = SOURCE_KEYS.get(str(expected_call.get("function") or ""))
            if source_key:
                expected_source = expected_result.get(source_key)
                if (
                    isinstance(expected_source, str)
                    and expected_source
                    and expected_source not in citation_doc_ids
                ):
                    missing_expected_sources.append(expected_source)
        min_citations_ok = len(citations) >= expected_min_citations
        abstain_citation_ok = (not expected_abstain) or len(citations) == 0
        citation_passed = (
            not existing_errors
            and not manifest_errors
            and not missing_expected_sources
            and min_citations_ok
            and abstain_citation_ok
        )
        citation_checks = {
            "citation_count": len(citations),
            "required_min_citations": expected_min_citations,
            "min_citations_ok": min_citations_ok,
            "abstain_citation_ok": abstain_citation_ok,
            "existing_validation_errors": existing_errors,
            "manifest_errors": manifest_errors,
            "missing_expected_sources": missing_expected_sources,
            "cited_doc_ids": citation_doc_ids,
            "passed": citation_passed,
        }

        serializer = _serialize
        rows.append(
            {
                "id": qid,
                "question": question,
                "expected_domain": entry.get("expected_domain"),
                "expected_route": expected_route,
                "actual_route": actual_route,
                "route_correct": route_correct,
                "routing_passed": routing_passed,
                "expected_abstain": expected_abstain,
                "actual_abstain": actual_abstain,
                "abstention_correct": abstention_correct,
                "expected_calculator_call": serializer(expected_call),
                "actual_calculator_call": serializer(actual_call),
                "calculator_checks": calculator_checks,
                "citations": [
                    {
                        "doc_id": getattr(citation, "doc_id", None),
                        "in_manifest": getattr(citation, "doc_id", None)
                        in manifest,
                        "chunk_id": getattr(citation, "chunk_id", None),
                        "char_start": getattr(citation, "char_start", None),
                        "char_end": getattr(citation, "char_end", None),
                    }
                    for citation in citations
                ],
                "citation_checks": citation_checks,
                "relationship": serializer(response.relationship),
                "error": response.error,
                "passed": routing_passed
                and calculator_checks["passed"]
                and citation_passed,
            }
        )

    total = len(rows)
    calculator_rows = [
        row for row in rows if row["expected_route"] == "calculator"
    ]
    routing_passed_rows = [row for row in rows if row["routing_passed"]]
    route_correct_rows = [row for row in rows if row["route_correct"]]
    abstention_correct_rows = [
        row for row in rows if row["abstention_correct"]
    ]
    citation_passed_rows = [
        row for row in rows if row["citation_checks"]["passed"]
    ]
    calculator_passed_rows = [
        row for row in calculator_rows if row["calculator_checks"]["passed"]
    ]
    unexpected_calculator_calls = [
        row["id"]
        for row in rows
        if not row["calculator_checks"]["applicable"]
        and not row["calculator_checks"]["passed"]
    ]

    routing_gate = {
        "passed": bool(total)
        and len(routing_passed_rows) == total
        and len(route_correct_rows) == total,
        "questions": total,
        "route_correct": len(route_correct_rows),
        "abstention_correct": len(abstention_correct_rows),
        "passed_questions": len(routing_passed_rows),
        "accuracy": round(len(routing_passed_rows) / total, 4)
        if total
        else 0.0,
        "failed_ids": [
            row["id"] for row in rows if not row["routing_passed"]
        ],
    }
    calculator_gate = {
        "passed": bool(calculator_rows)
        and len(calculator_passed_rows) == len(calculator_rows)
        and not unexpected_calculator_calls,
        "questions": len(calculator_rows),
        "passed_questions": len(calculator_passed_rows),
        "accuracy": round(
            len(calculator_passed_rows) / len(calculator_rows), 4
        )
        if calculator_rows
        else 0.0,
        "function_correct": sum(
            1
            for row in calculator_rows
            if row["calculator_checks"]["function_correct"]
        ),
        "arguments_correct": sum(
            1
            for row in calculator_rows
            if row["calculator_checks"]["arguments_correct"]
        ),
        "return_structure_correct": sum(
            1
            for row in calculator_rows
            if row["calculator_checks"]["structure_ok"]
        ),
        "result_exact": sum(
            1
            for row in calculator_rows
            if row["calculator_checks"]["result_exact"]
        ),
        "final_answer_exact": sum(
            1
            for row in calculator_rows
            if row["calculator_checks"]["final_answer_exact"]
        ),
        "unexpected_calculator_calls": unexpected_calculator_calls,
        "failed_ids": [
            row["id"] for row in calculator_rows if not row["calculator_checks"]["passed"]
        ],
    }
    total_citations = sum(
        row["citation_checks"]["citation_count"] for row in rows
    )
    existing_validation_errors = sum(
        len(row["citation_checks"]["existing_validation_errors"])
        for row in rows
    )
    manifest_errors = sum(
        len(row["citation_checks"]["manifest_errors"]) for row in rows
    )
    missing_source_ids = sum(
        len(row["citation_checks"]["missing_expected_sources"])
        for row in rows
    )
    min_citation_failures = [
        row["id"]
        for row in rows
        if not row["citation_checks"]["min_citations_ok"]
    ]
    citation_gate = {
        "passed": bool(total) and len(citation_passed_rows) == total,
        "questions": total,
        "passed_questions": len(citation_passed_rows),
        "citations_total": total_citations,
        "existing_validation_error_count": existing_validation_errors,
        "manifest_error_count": manifest_errors,
        "missing_expected_source_count": missing_source_ids,
        "min_citation_failure_ids": min_citation_failures,
        "failed_ids": [
            row["id"] for row in rows if not row["citation_checks"]["passed"]
        ],
    }

    overall_passed = (
        calculator_gate["passed"]
        and routing_gate["passed"]
        and citation_gate["passed"]
    )
    return {
        "evaluation": "GST/PF deterministic calculator, routing, and citation gates",
        "note": (
            "Engineering evaluation over corpus/gst_pf/sample_questions.json. "
            "No LLM is called and no arithmetic is performed outside "
            "app.tools.gst_calculator. Passing is not a legal-accuracy judgment."
        ),
        "llm_used": False,
        "independent_llm_arithmetic": False,
        "corpus_cutoff_date": CORPUS_CUTOFF_DATE,
        "questions": total,
        "gates": {
            "calculator_accuracy": calculator_gate,
            "routing_accuracy": routing_gate,
            "citation_validity": citation_gate,
        },
        "overall_passed": overall_passed,
        "per_question": rows,
    }


def _faulty_router(question: str) -> RouteDecision:
    decision = route_question(question)
    if "HSN code 0402" in question:
        return RouteDecision(
            route="graph_traverse",
            reason="injected wrong route for negative test",
        )
    return decision


class _FaultyCalculator:
    """Proxy calculator that corrupts one PF result for a negative test."""

    def __getattr__(self, name: str) -> Any:
        return getattr(calc, name)

    def calculate_pf(
        self, basic_wage: Decimal, da: Decimal = Decimal("0")
    ) -> dict[str, Decimal]:
        result = calc.calculate_pf(basic_wage, da)
        if Decimal(str(basic_wage)) == Decimal("15000") and Decimal(
            str(da)
        ) == Decimal("0"):
            result = dict(result)
            result["employee_share"] = result["employee_share"] + Decimal("1.00")
            result["total_pf"] = result["total_pf"] + Decimal("1.00")
        return result


class _WrongFinalAnswerEngine(ComplianceEngine):
    """Engine with correct calculator result but an injected wrong answer text."""

    def answer(self, question: str) -> ComplianceResponse:
        response = super().answer(question)
        if "basic wages of Rs 15,000" in question:
            response.final_answer = response.final_answer.replace(
                "Total PF: 3600.00", "Total PF: 9999.00"
            )
        return response


class _WrongCitationEngine(ComplianceEngine):
    """Engine that cites a doc_id absent from the manifest for one question."""

    def answer(self, question: str) -> ComplianceResponse:
        response = super().answer(question)
        if "HSN code 0402" in question and response.citations:
            response.citations[0] = replace(
                response.citations[0], doc_id="hsn-missing-0402"
            )
        return response


def run_negative_tests(
    questions: list[dict[str, Any]],
    *,
    manifest: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    manifest = manifest if manifest is not None else load_manifest()
    base = evaluate_questions(
        questions,
        engine=ComplianceEngine(manifest=manifest),
        manifest=manifest,
    )
    checks: dict[str, dict[str, Any]] = {}

    def check_injected_failure(
        name: str,
        report: dict[str, Any],
        expected_gate: str,
        expected_failed_id: str,
    ) -> None:
        base_gate = base["gates"][expected_gate]
        gate = report["gates"][expected_gate]
        failed_ids = gate.get("failed_ids", [])
        failed_as_expected = (
            base["overall_passed"]
            and base_gate["passed"]
            and not report["overall_passed"]
            and not gate["passed"]
            and expected_failed_id in failed_ids
        )
        checks[name] = {
            "base_gate_passed": base_gate["passed"],
            "expected_failure_gate": expected_gate,
            "injected_failed_id": expected_failed_id,
            "failed_as_expected": failed_as_expected,
            "exit_code": 0 if report["overall_passed"] else 1,
            "gate_passed": gate["passed"],
            "failed_ids": failed_ids,
        }

    wrong_route = evaluate_questions(
        questions,
        engine=ComplianceEngine(router=_faulty_router, manifest=manifest),
        manifest=manifest,
    )
    check_injected_failure(
        "incorrect_routing", wrong_route, "routing_accuracy", "q01"
    )

    wrong_result = evaluate_questions(
        questions,
        engine=ComplianceEngine(calculator=_FaultyCalculator(), manifest=manifest),
        manifest=manifest,
    )
    check_injected_failure(
        "incorrect_calculator_result", wrong_result, "calculator_accuracy", "q15"
    )

    wrong_answer = evaluate_questions(
        questions,
        engine=_WrongFinalAnswerEngine(manifest=manifest),
        manifest=manifest,
    )
    check_injected_failure(
        "incorrect_final_answer", wrong_answer, "calculator_accuracy", "q15"
    )

    wrong_citation = evaluate_questions(
        questions,
        engine=_WrongCitationEngine(manifest=manifest),
        manifest=manifest,
    )
    check_injected_failure(
        "invalid_citation_source", wrong_citation, "citation_validity", "q01"
    )

    return {
        "base_passed": base["overall_passed"],
        "all_negative_checks_passed": all(
            item["failed_as_expected"] for item in checks.values()
        ),
        "checks": checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--questions",
        default=str(SAMPLE_PATH),
        help="Path to the GST/PF sample questions JSON",
    )
    parser.add_argument(
        "--output",
        default=str(REPORT_PATH),
        help="Path for the JSON evaluation report",
    )
    parser.add_argument(
        "--negative-tests",
        action="store_true",
        help=(
            "Also run injected wrong-routing, wrong-calculator, wrong-answer, "
            "and invalid-citation checks; exit 0 only if the base evaluation "
            "passes and every injected fault is caught."
        ),
    )
    parser.add_argument(
        "--inject-fault",
        choices=(
            "wrong-routing",
            "wrong-calculator",
            "wrong-final-answer",
            "invalid-citation",
        ),
        default=None,
        help=(
            "Run a single deliberately faulty evaluation to prove the CLI "
            "returns a non-zero exit code when a gate fails."
        ),
    )
    args = parser.parse_args()
    if args.negative_tests and args.inject_fault:
        parser.error("--negative-tests and --inject-fault cannot be combined")

    questions_path = Path(args.questions)
    if not questions_path.is_absolute():
        questions_path = ROOT / questions_path
    questions = load_questions(questions_path)
    manifest = load_manifest()
    if args.inject_fault == "wrong-routing":
        engine = ComplianceEngine(router=_faulty_router, manifest=manifest)
    elif args.inject_fault == "wrong-calculator":
        engine = ComplianceEngine(
            calculator=_FaultyCalculator(), manifest=manifest
        )
    elif args.inject_fault == "wrong-final-answer":
        engine = _WrongFinalAnswerEngine(manifest=manifest)
    elif args.inject_fault == "invalid-citation":
        engine = _WrongCitationEngine(manifest=manifest)
    else:
        engine = ComplianceEngine(manifest=manifest)
    report = evaluate_questions(
        questions, engine=engine, manifest=manifest
    )
    if args.inject_fault:
        report["injected_fault"] = args.inject_fault

    if args.negative_tests:
        report["negative_tests"] = run_negative_tests(
            questions, manifest=manifest
        )
        exit_ok = report["overall_passed"] and report["negative_tests"][
            "all_negative_checks_passed"
        ]
    else:
        exit_ok = report["overall_passed"]

    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if exit_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
