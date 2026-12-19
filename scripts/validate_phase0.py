#!/usr/bin/env python3
"""Phase 0 validator for LexGraph.

This script checks the synthetic corpus, manifest, and retrieval questions.
It does not use a database, network, or application code.
"""

from __future__ import annotations

import csv
import hashlib
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "corpus" / "manifest.csv"
QUESTIONS_PATH = ROOT / "corpus" / "retrieval-questions.csv"
SYNTHETIC_DIR = ROOT / "corpus" / "synthetic"

LABEL = "SYNTHETIC — NOT A REAL JUDGMENT"
REQUIRED_MANIFEST_COLUMNS = {
    "doc_id",
    "source_id",
    "source_type",
    "court",
    "title",
    "case_number",
    "neutral_citation",
    "decision_date",
    "bench",
    "doc_class",
    "language",
    "source_url",
    "raw_path",
    "raw_format",
    "raw_sha256",
    "permission_status",
    "permission_ref",
    "attribution_text",
    "synthetic_notice",
    "notes",
}
REQUIRED_QUESTION_COLUMNS = {
    "question_id",
    "question",
    "expected_doc_id",
    "expected_phrase",
    "question_type",
    "notes",
}
ALLOWED_PHASE0_STATUS = {"synthetic"}
FORBIDDEN_STATUS = {"pending", "restricted"}
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def normalize_for_match(value: str) -> str:
    """Collapse whitespace and case so hard-wrapped fixtures can be matched."""
    return " ".join(value.split()).casefold()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = reader.fieldnames or []
        rows = [dict(row) for row in reader]
    return fieldnames, rows


def main() -> int:
    errors: list[str] = []

    if not MANIFEST_PATH.exists():
        print(f"ERROR: manifest not found: {MANIFEST_PATH}")
        return 1
    if not QUESTIONS_PATH.exists():
        print(f"ERROR: questions file not found: {QUESTIONS_PATH}")
        return 1

    manifest_fields, manifest_rows = read_csv(MANIFEST_PATH)
    missing_manifest = REQUIRED_MANIFEST_COLUMNS - set(manifest_fields)
    if missing_manifest:
        errors.append(f"manifest missing columns: {sorted(missing_manifest)}")
    if len(manifest_rows) != 8:
        errors.append(f"expected 8 manifest rows, found {len(manifest_rows)}")

    documents: dict[str, str] = {}
    seen_ids: set[str] = set()

    for index, row in enumerate(manifest_rows, start=2):
        doc_id = (row.get("doc_id") or "").strip()
        label = f"manifest row {index} ({doc_id or 'missing doc_id'})"
        if not doc_id:
            errors.append(f"{label}: doc_id is required")
            continue
        if doc_id in seen_ids:
            errors.append(f"{label}: duplicate doc_id")
            continue
        seen_ids.add(doc_id)

        status = (row.get("permission_status") or "").strip().lower()
        if status in FORBIDDEN_STATUS:
            errors.append(f"{label}: rejected permission_status={status!r}")
        if status not in ALLOWED_PHASE0_STATUS:
            errors.append(
                f"{label}: Phase 0 accepts only synthetic rows, got {status!r}"
            )

        if (row.get("source_type") or "").strip() != "synthetic":
            errors.append(f"{label}: source_type must be 'synthetic' in Phase 0")
        if (row.get("synthetic_notice") or "").strip() != LABEL:
            errors.append(f"{label}: synthetic_notice must equal the required label")
        if (row.get("permission_ref") or "").strip():
            errors.append(f"{label}: synthetic rows must have an empty permission_ref")

        source_url = (row.get("source_url") or "").strip()
        if not source_url.startswith("synthetic://"):
            errors.append(f"{label}: synthetic source_url must start with synthetic://")

        raw_path_value = (row.get("raw_path") or "").strip()
        if not raw_path_value:
            errors.append(f"{label}: raw_path is required")
            continue
        raw_path = (ROOT / raw_path_value).resolve()
        try:
            raw_path.relative_to(ROOT.resolve())
        except ValueError:
            errors.append(f"{label}: raw_path escapes the repository")
            continue
        if not raw_path.exists():
            errors.append(f"{label}: raw file not found: {raw_path_value}")
            continue
        if raw_path.suffix.lower() != ".txt":
            errors.append(f"{label}: Phase 0 expects .txt fixtures")
        if raw_path.parent.resolve() != SYNTHETIC_DIR.resolve():
            errors.append(f"{label}: fixture must live in corpus/synthetic/")

        text = raw_path.read_text(encoding="utf-8-sig")
        first_line = text.splitlines()[0].strip() if text.splitlines() else ""
        if first_line != LABEL:
            errors.append(f"{label}: first line must be {LABEL!r}")

        expected_hash = (row.get("raw_sha256") or "").strip().lower()
        if not HEX64.match(expected_hash):
            errors.append(f"{label}: raw_sha256 must be 64 lowercase hex characters")
        elif sha256_file(raw_path) != expected_hash:
            errors.append(f"{label}: raw_sha256 does not match the file")

        try:
            date.fromisoformat((row.get("decision_date") or "").strip())
        except ValueError:
            errors.append(f"{label}: decision_date must be ISO YYYY-MM-DD")

        if (row.get("doc_class") or "").strip() != "final_judgment":
            errors.append(f"{label}: doc_class must be final_judgment")
        if (row.get("language") or "").strip() != "en":
            errors.append(f"{label}: language must be en")

        documents[doc_id] = text

    question_fields, question_rows = read_csv(QUESTIONS_PATH)
    missing_question = REQUIRED_QUESTION_COLUMNS - set(question_fields)
    if missing_question:
        errors.append(f"questions missing columns: {sorted(missing_question)}")
    if len(question_rows) != 15:
        errors.append(f"expected 15 questions, found {len(question_rows)}")

    seen_questions: set[str] = set()
    referenced_docs: set[str] = set()

    for index, row in enumerate(question_rows, start=2):
        question_id = (row.get("question_id") or "").strip()
        label = f"question row {index} ({question_id or 'missing question_id'})"
        if not question_id:
            errors.append(f"{label}: question_id is required")
            continue
        if question_id in seen_questions:
            errors.append(f"{label}: duplicate question_id")
            continue
        seen_questions.add(question_id)

        expected_doc = (row.get("expected_doc_id") or "").strip()
        if expected_doc not in documents:
            errors.append(f"{label}: expected_doc_id {expected_doc!r} does not exist")
            continue
        referenced_docs.add(expected_doc)

        phrase = (row.get("expected_phrase") or "").strip()
        if len(phrase) < 20:
            errors.append(f"{label}: expected_phrase is too short")
            continue
        if normalize_for_match(phrase) not in normalize_for_match(documents[expected_doc]):
            errors.append(
                f"{label}: expected_phrase not found in {expected_doc}"
            )

    unreferenced = sorted(set(documents) - referenced_docs)
    if unreferenced:
        errors.append(f"documents without a retrieval question: {unreferenced}")

    if errors:
        print("Phase 0 validation FAILED")
        for error in errors:
            print(f"- {error}")
        return 1

    print(
        f"OK: {len(documents)} documents, {len(question_rows)} questions, "
        f"{len(seen_ids)} unique doc IDs"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
