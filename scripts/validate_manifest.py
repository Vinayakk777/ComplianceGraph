#!/usr/bin/env python3
"""Validate a GST/PF corpus manifest.

Checks required fields, allowed public_domain_basis/category values, the
CORPUS_CUTOFF_DATE from app/config.py, duplicate doc_ids, the presence of a
raw/<doc_id>.* or hsn/<doc_id>.* file for every row, and checksum agreement
with those stored files.

Usage:
    python scripts/validate_manifest.py
    python scripts/validate_manifest.py <manifest.csv>
"""

from __future__ import annotations

import csv
import hashlib
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import CORPUS_CUTOFF_DATE  # noqa: E402

MANIFEST_PATH = ROOT / "corpus" / "gst_pf" / "manifest.csv"
EXPECTED_HEADER = [
    "doc_id",
    "source",
    "source_url",
    "license",
    "public_domain_basis",
    "category",
    "date",
    "title",
    "checksum",
]
ALLOWED_BASIS = {
    "Indian Copyright Act 1957 s.52(1)(q) — government notification",
    "Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work",
}
ALLOWED_CATEGORIES = {
    "gst_notification",
    "gst_circular",
    "gst_council_minute",
    "epfo_circular",
    "hsn_table",
    "pf_rule",
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _source_files_for(source_dirs: tuple[Path, ...], doc_id: str) -> list[Path]:
    if not doc_id:
        return []
    prefix = doc_id + "."
    files: list[Path] = []
    for source_dir in source_dirs:
        if not source_dir.is_dir():
            continue
        files.extend(
            sorted(
                path
                for path in source_dir.iterdir()
                if path.is_file() and path.name.startswith(prefix)
            )
        )
    return files


def validate_manifest(manifest_path: Path) -> tuple[int, list[str]]:
    if not manifest_path.is_file():
        return 0, [f"manifest not found: {manifest_path}"]
    try:
        cutoff = date.fromisoformat(CORPUS_CUTOFF_DATE)
    except ValueError:
        return 0, [f"invalid CORPUS_CUTOFF_DATE in app/config.py: {CORPUS_CUTOFF_DATE!r}"]

    errors: list[str] = []
    rows = 0
    raw_dir = manifest_path.parent / "raw"
    hsn_dir = manifest_path.parent / "hsn"
    source_dirs = (raw_dir, hsn_dir)
    seen_doc_ids: dict[str, int] = {}

    with manifest_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            return 0, [f"{manifest_path}: missing header row"]
        fieldnames = [name.strip() for name in reader.fieldnames]
        if fieldnames != EXPECTED_HEADER:
            errors.append(
                f"{manifest_path}: header {fieldnames!r} does not match expected "
                f"{EXPECTED_HEADER!r}"
            )
            return 0, errors

        for row_number, row in enumerate(reader, start=2):
            rows += 1
            if None in row:
                errors.append(f"row {row_number}: unexpected extra columns")
            values = {
                column: (row.get(column) or "").strip() for column in EXPECTED_HEADER
            }

            for column in EXPECTED_HEADER:
                if not values[column]:
                    errors.append(f"row {row_number}: empty {column}")

            doc_id = values["doc_id"]
            if doc_id:
                if doc_id in seen_doc_ids:
                    errors.append(
                        f"row {row_number}: duplicate doc_id {doc_id!r} "
                        f"(first seen on row {seen_doc_ids[doc_id]})"
                    )
                else:
                    seen_doc_ids[doc_id] = row_number

            basis = values["public_domain_basis"]
            if basis and basis not in ALLOWED_BASIS:
                errors.append(
                    f"row {row_number}: public_domain_basis not allowed: {basis!r}"
                )

            category = values["category"]
            if category and category not in ALLOWED_CATEGORIES:
                errors.append(f"row {row_number}: category not allowed: {category!r}")

            raw_date = values["date"]
            if raw_date:
                try:
                    parsed_date = date.fromisoformat(raw_date)
                except ValueError:
                    errors.append(
                        f"row {row_number}: invalid date {raw_date!r} "
                        "(expected YYYY-MM-DD)"
                    )
                else:
                    if parsed_date > cutoff:
                        errors.append(
                            f"row {row_number}: date {raw_date} is after "
                            f"CORPUS_CUTOFF_DATE {CORPUS_CUTOFF_DATE}"
                        )

            checksum = values["checksum"].lower()
            source_files = _source_files_for(source_dirs, doc_id)
            if not source_files:
                errors.append(
                    f"row {row_number}: missing raw/{doc_id}.* or hsn/{doc_id}.* "
                    f"file for {doc_id!r}"
                )
            elif checksum:
                actual_checksums = [sha256_file(path) for path in source_files]
                if checksum not in actual_checksums:
                    errors.append(
                        f"row {row_number}: checksum mismatch for {doc_id!r} "
                        f"(manifest {values['checksum']}, "
                        f"stored {', '.join(actual_checksums)})"
                    )

    return rows, errors


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    manifest_path = MANIFEST_PATH
    if args:
        if len(args) == 1 and not args[0].startswith("-"):
            manifest_path = Path(args[0])
        elif len(args) == 2 and args[0] == "--manifest":
            manifest_path = Path(args[1])
        else:
            print(
                "Usage: python scripts/validate_manifest.py [manifest.csv] "
                "| --manifest <path>",
                file=sys.stderr,
            )
            return 2

    rows, errors = validate_manifest(manifest_path)
    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        print(
            f"FAILED: {len(errors)} violation(s) across {rows} row(s) "
            f"in {manifest_path}",
            file=sys.stderr,
        )
        return 1

    print(
        f"OK: header valid, {rows} row(s), 0 violations "
        f"(CORPUS_CUTOFF_DATE={CORPUS_CUTOFF_DATE})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
