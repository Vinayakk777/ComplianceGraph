#!/usr/bin/env python3
"""Validate the 30 GST/PF sample questions against corpus and calculator APIs.

Checks required fields, required question distribution, calculator dispatch,
manifest-backed provenance, explicit amendment/supersession links in raw corpus
documents, and that abstention topics do not occur in the corpus.

Usage:
    python scripts/validate_sample_questions.py
"""

from __future__ import annotations

import csv
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import CORPUS_CUTOFF_DATE  # noqa: E402
from app.tools import gst_calculator as calc  # noqa: E402

SAMPLE_PATH = ROOT / "corpus" / "gst_pf" / "sample_questions.json"
MANIFEST_PATH = ROOT / "corpus" / "gst_pf" / "manifest.csv"
HSN_RATES_PATH = ROOT / "corpus" / "gst_pf" / "hsn_rates.json"
RAW_DIR = ROOT / "corpus" / "gst_pf" / "raw"

REQUIRED_FIELDS = {
    "id",
    "question",
    "expected_domain",
    "expected_route",
    "expected_calculator_call",
    "expected_abstain",
    "expected_min_citations",
}

ALLOWED_ROUTES = {"calculator", "graph_traverse", "abstain"}

# Expected amendment / supersession links verified against raw corpus text.
# question id -> (source doc_id, target doc_id, required relationship word,
#                 target notification marker in source raw text)
GRAPH_RELATIONSHIPS = {
    "q21": (
        "gst-notif-1010436",
        "gst-notif-1001010",
        "supersession",
        "01/2017",
    ),
    "q22": (
        "gst-notif-1010437",
        "gst-notif-1001007",
        "supersession",
        "02/2017",
    ),
    "q23": (
        "gst-notif-1010454",
        "gst-notif-1000996",
        "amendments",
        "12/2017",
    ),
    "q24": (
        "gst-notif-1010534",
        "gst-notif-1010436",
        "amendments",
        "9/2025",
    ),
}

# Evidence phrases that must occur (case-insensitively, after whitespace
# normalization) in each ITC question's cited raw circular.
ITC_CORPUS_EVIDENCE = {
    "q09": (
        "gst-circ-1003230",
        (
            "transportation of its staff employees/ management",
            "further supply of such motor vehicles",
            "not be excluded from blockage",
        ),
    ),
    "q10": (
        "gst-circ-1003230",
        (
            "merely providing marketing and/or facilitation services",
            "directly issued by the vehicle manufacturer to the customer",
            "would not be available to the said dealer",
        ),
    ),
    "q11": (
        "gst-circ-1003230",
        (
            "approved seating capacity of not more than 13",
            "further supply of such motor vehicles",
            "transportation of passengers",
            "imparting training on driving such motor vehicles",
        ),
    ),
    "q12": (
        "gst-circ-1003255",
        (
            "factory gate",
            "onward transmission to the",
            "course or furtherance of business",
        ),
    ),
    "q13": (
        "gst-circ-1003255",
        (
            "exw contract",
            "other goods",
            "place of business",
        ),
    ),
    "q14": (
        "gst-circ-1003255",
        (
            "factory gate",
            "course or furtherance of business",
            "ex-works",
        ),
    ),
}

# Distinctive out-of-corpus terms that must have zero document occurrences.
ABSTAIN_ABSENT_TERMS = {
    "q28": "80C",
    "q29": "Payment of Gratuity",
    "q30": "Right to Information",
}


def _load_manifest() -> dict[str, dict[str, str]]:
    with MANIFEST_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
        return {row["doc_id"]: row for row in csv.DictReader(handle)}


def _normalize_ws(text: str) -> str:
    return " ".join(text.split())


def _corpus_document_paths() -> list[Path]:
    paths: list[Path] = []
    for path in (ROOT / "corpus").rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() not in {".txt", ".json"}:
            continue
        if path.resolve() == SAMPLE_PATH.resolve():
            continue
        paths.append(path)
    return paths


def _assert_calculator_result(
    function_name: str,
    result: dict,
    manifest: dict[str, dict[str, str]],
    errors: list[str],
    qid: str,
) -> None:
    if not isinstance(result, dict):
        errors.append(f"{qid}: calculator returned non-dict")
        return
    if "error" in result:
        errors.append(f"{qid}: calculator returned error {result!r}")
        return
    if function_name == "lookup_gst_rate":
        if set(result) != {"rate", "effective_date", "source_doc_id"}:
            errors.append(f"{qid}: unexpected lookup_gst_rate keys {set(result)}")
        elif not isinstance(result["rate"], Decimal):
            errors.append(f"{qid}: rate is not Decimal")
        else:
            doc_id = result["source_doc_id"]
            if manifest.get(doc_id, {}).get("category") != "hsn_table":
                errors.append(f"{qid}: {doc_id} is not an hsn_table manifest row")
    elif function_name == "check_itc_eligibility":
        if set(result) != {"eligible", "reason", "source_doc_id"}:
            errors.append(f"{qid}: unexpected check_itc_eligibility keys {set(result)}")
        elif not isinstance(result["eligible"], bool):
            errors.append(f"{qid}: eligible is not bool")
        elif not str(result["reason"]).strip():
            errors.append(f"{qid}: empty ITC reason")
        else:
            doc_id = result["source_doc_id"]
            if manifest.get(doc_id, {}).get("category") != "gst_circular":
                errors.append(f"{qid}: {doc_id} is not a gst_circular manifest row")
    elif function_name == "calculate_pf":
        expected_keys = {
            "employee_share",
            "employer_share",
            "epf_share",
            "eps_share",
            "capped_wage",
            "total_pf",
        }
        if set(result) != expected_keys:
            errors.append(f"{qid}: unexpected calculate_pf keys {set(result)}")
        elif any(not isinstance(value, Decimal) for value in result.values()):
            errors.append(f"{qid}: non-Decimal PF output")
    elif function_name == "lookup_pf_ceiling":
        if set(result) != {"ceiling", "effective_date", "source"}:
            errors.append(f"{qid}: unexpected lookup_pf_ceiling keys {set(result)}")
        elif not isinstance(result["ceiling"], Decimal):
            errors.append(f"{qid}: PF ceiling is not Decimal")
        elif result["source"] not in manifest:
            errors.append(f"{qid}: PF source {result['source']} missing from manifest")
        elif date.fromisoformat(result["effective_date"]) > date.fromisoformat(
            CORPUS_CUTOFF_DATE
        ):
            errors.append(f"{qid}: PF effective_date after cutoff")
    elif function_name == "lookup_gst_threshold":
        if set(result) != {"threshold", "effective_date", "source_doc_id"}:
            errors.append(f"{qid}: unexpected lookup_gst_threshold keys {set(result)}")
        elif not isinstance(result["threshold"], Decimal):
            errors.append(f"{qid}: threshold is not Decimal")
        elif result["source_doc_id"] not in manifest:
            errors.append(
                f"{qid}: threshold source {result['source_doc_id']} missing from manifest"
            )
        elif date.fromisoformat(result["effective_date"]) > date.fromisoformat(
            CORPUS_CUTOFF_DATE
        ):
            errors.append(f"{qid}: threshold effective_date after cutoff")
    else:
        errors.append(f"{qid}: unknown calculator function {function_name}")


def validate() -> tuple[int, list[str]]:
    errors: list[str] = []
    questions = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    manifest = _load_manifest()
    hsn_codes = {
        str(row["hsn_code"])
        for row in json.loads(HSN_RATES_PATH.read_text(encoding="utf-8"))
    }

    if not isinstance(questions, list):
        return 0, ["sample_questions.json must contain a JSON list"]
    if len(questions) != 30:
        errors.append(f"expected 30 questions, found {len(questions)}")

    seen_ids: set[str] = set()
    seen_questions: set[str] = set()
    hsn_codes_used: list[str] = []
    route_counts: dict[str, int] = {}
    function_counts: dict[str, int] = {}

    for index, entry in enumerate(questions, start=1):
        if not isinstance(entry, dict):
            errors.append(f"entry {index}: not an object")
            continue
        missing = REQUIRED_FIELDS - set(entry)
        unexpected = set(entry) - REQUIRED_FIELDS
        if missing or unexpected:
            errors.append(
                f"entry {index}: field mismatch missing={sorted(missing)} "
                f"unexpected={sorted(unexpected)}"
            )
            continue
        qid = entry["id"]
        if not isinstance(qid, str) or not qid.strip():
            errors.append(f"entry {index}: invalid id")
            continue
        if qid in seen_ids:
            errors.append(f"{qid}: duplicate id")
        seen_ids.add(qid)
        question = entry["question"]
        if not isinstance(question, str) or not question.strip():
            errors.append(f"{qid}: empty question")
        else:
            normalized_question = _normalize_ws(question).lower()
            if normalized_question in seen_questions:
                errors.append(f"{qid}: duplicate question text")
            seen_questions.add(normalized_question)
        if not isinstance(entry["expected_domain"], str) or not entry["expected_domain"].strip():
            errors.append(f"{qid}: expected_domain must be a non-empty string")
        route = entry["expected_route"]
        if route not in ALLOWED_ROUTES:
            errors.append(f"{qid}: invalid route {route!r}")
        route_counts[route] = route_counts.get(route, 0) + 1
        if not isinstance(entry["expected_abstain"], bool):
            errors.append(f"{qid}: expected_abstain must be bool")
        elif entry["expected_abstain"] != (route == "abstain"):
            errors.append(f"{qid}: expected_abstain inconsistent with route")
        min_citations = entry["expected_min_citations"]
        if not isinstance(min_citations, int) or isinstance(min_citations, bool) or min_citations < 0:
            errors.append(f"{qid}: expected_min_citations must be non-negative int")

        call = entry["expected_calculator_call"]
        if route == "calculator":
            if not isinstance(call, dict):
                errors.append(f"{qid}: calculator route requires calculator call")
                continue
            if set(call) != {"function", "arguments"}:
                errors.append(f"{qid}: calculator call keys must be function/arguments")
                continue
            fn_name = call["function"]
            args = call["arguments"]
            if fn_name not in {
                "lookup_gst_rate",
                "check_itc_eligibility",
                "calculate_pf",
                "lookup_pf_ceiling",
                "lookup_gst_threshold",
            }:
                errors.append(f"{qid}: unknown calculator function {fn_name!r}")
                continue
            if not isinstance(args, dict):
                errors.append(f"{qid}: calculator arguments must be an object")
                continue
            function_counts[fn_name] = function_counts.get(fn_name, 0) + 1
            if fn_name == "lookup_gst_rate":
                code = args.get("hsn_code")
                if code not in hsn_codes:
                    errors.append(f"{qid}: HSN code {code!r} not in hsn_rates.json")
                if not isinstance(code, str) or code not in question:
                    errors.append(f"{qid}: HSN code {code!r} not named in question")
                hsn_codes_used.append(str(code))
            try:
                result = getattr(calc, fn_name)(**args)
            except Exception as exc:  # noqa: BLE001 - validation boundary
                errors.append(f"{qid}: calculator call raised {exc!r}")
                continue
            _assert_calculator_result(fn_name, result, manifest, errors, qid)
            if isinstance(result, dict) and "error" not in result:
                if fn_name == "check_itc_eligibility":
                    expected_eligible = qid in {"q12", "q13", "q14"}
                    if result.get("eligible") is not expected_eligible:
                        errors.append(
                            f"{qid}: calculator eligible={result.get('eligible')} "
                            f"does not match question expectation {expected_eligible}"
                        )
                    evidence = ITC_CORPUS_EVIDENCE.get(qid)
                    if not evidence:
                        errors.append(f"{qid}: no ITC circular evidence check defined")
                    else:
                        source_id, phrases = evidence
                        if result.get("source_doc_id") != source_id:
                            errors.append(
                                f"{qid}: ITC source {result.get('source_doc_id')} "
                                f"!= expected {source_id}"
                            )
                        raw_path = RAW_DIR / f"{source_id}.txt"
                        if not raw_path.is_file():
                            errors.append(f"{qid}: missing raw circular {raw_path.name}")
                        else:
                            normalized_raw = _normalize_ws(
                                raw_path.read_text(
                                    encoding="utf-8", errors="ignore"
                                ).lower()
                            )
                            for phrase in phrases:
                                if _normalize_ws(phrase.lower()) not in normalized_raw:
                                    errors.append(
                                        f"{qid}: {source_id} lacks evidence {phrase!r}"
                                    )
                elif fn_name == "lookup_pf_ceiling":
                    raw_text = (
                        RAW_DIR / f"{result['source']}.txt"
                    ).read_text(encoding="utf-8", errors="ignore")
                    if "fifteen thousand" not in raw_text.lower():
                        errors.append(
                            f"{qid}: {result['source']} lacks 'fifteen thousand' ceiling text"
                        )
                elif fn_name == "lookup_gst_threshold":
                    raw_text = (
                        RAW_DIR / f"{result['source_doc_id']}.txt"
                    ).read_text(encoding="utf-8", errors="ignore").lower()
                    marker = "forty" if qid == "q26" else "twenty"
                    alt_marker = "40 lakh" if qid == "q26" else "twenty lakh"
                    if marker not in raw_text and alt_marker not in raw_text:
                        errors.append(
                            f"{qid}: {result['source_doc_id']} lacks threshold text"
                        )
        else:
            if call is not None:
                errors.append(f"{qid}: non-calculator route must have null call")
            if route == "abstain":
                if min_citations != 0:
                    errors.append(f"{qid}: abstain questions must expect 0 citations")
                term = ABSTAIN_ABSENT_TERMS.get(qid)
                if not term:
                    errors.append(f"{qid}: no abstention corpus-absence check defined")
                else:
                    hits = [
                        str(path.relative_to(ROOT))
                        for path in _corpus_document_paths()
                        if term.lower()
                        in path.read_text(encoding="utf-8", errors="ignore").lower()
                    ]
                    if hits:
                        errors.append(
                            f"{qid}: abstention term {term!r} found in corpus docs {hits}"
                        )
            elif route == "graph_traverse":
                if min_citations < 1:
                    errors.append(
                        f"{qid}: graph_traverse questions must expect >= 1 citation"
                    )
                rel = GRAPH_RELATIONSHIPS.get(qid)
                if not rel:
                    errors.append(f"{qid}: no graph relationship check defined")
                else:
                    source_id, target_id, relation_word, target_marker = rel
                    if source_id not in manifest or target_id not in manifest:
                        errors.append(
                            f"{qid}: graph doc missing from manifest "
                            f"({source_id}, {target_id})"
                        )
                    raw_path = RAW_DIR / f"{source_id}.txt"
                    if not raw_path.is_file():
                        errors.append(f"{qid}: raw source missing {raw_path.name}")
                    else:
                        text = raw_path.read_text(encoding="utf-8", errors="ignore")
                        lowered = text.lower()
                        if relation_word not in lowered:
                            errors.append(
                                f"{qid}: raw source lacks {relation_word!r}"
                            )
                        if target_marker not in text:
                            errors.append(
                                f"{qid}: raw source lacks target marker {target_marker!r}"
                            )

    if len(hsn_codes_used) != 8 or len(set(hsn_codes_used)) != 8:
        errors.append(
            f"expected 8 distinct HSN codes, got {len(hsn_codes_used)} calls / "
            f"{len(set(hsn_codes_used))} distinct"
        )

    expected_functions = {
        "lookup_gst_rate": 8,
        "check_itc_eligibility": 6,
        "calculate_pf": 6,
        "lookup_pf_ceiling": 1,
        "lookup_gst_threshold": 2,
    }
    if function_counts != expected_functions:
        errors.append(
            f"calculator distribution mismatch: {function_counts} != {expected_functions}"
        )
    if route_counts.get("graph_traverse") != 4:
        errors.append(f"expected 4 graph_traverse questions, got {route_counts.get('graph_traverse', 0)}")
    if route_counts.get("abstain") != 3:
        errors.append(f"expected 3 abstain questions, got {route_counts.get('abstain', 0)}")
    if route_counts.get("calculator") != 23:
        errors.append(f"expected 23 calculator questions, got {route_counts.get('calculator', 0)}")

    return len(questions), errors


def main() -> int:
    count, errors = validate()
    if errors:
        print("Sample-question validation FAILED")
        for error in errors:
            print(f"- {error}")
        return 1
    print(
        f"OK: {count} sample questions validated "
        "(8 GST rate/HSN, 6 ITC, 6 PF calc, 3 PF ceiling/GST threshold, "
        "4 graph amendment/supersession, 3 abstain)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
