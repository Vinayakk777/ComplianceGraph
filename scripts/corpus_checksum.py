#!/usr/bin/env python3
"""Compute SHA-256 checksums for corpus files or validate a manifest.

Usage:
    python scripts/corpus_checksum.py <file>
    python scripts/corpus_checksum.py --manifest corpus/gst_pf/manifest.csv
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _raw_files_for(raw_dir: Path, doc_id: str) -> list[Path]:
    """Return direct children named <doc_id>.* under raw_dir."""
    if not raw_dir.is_dir() or not doc_id:
        return []
    prefix = doc_id + "."
    return sorted(
        path
        for path in raw_dir.iterdir()
        if path.is_file() and path.name.startswith(prefix)
    )


def check_manifest(manifest_path: Path) -> int:
    if not manifest_path.is_file():
        print(f"ERROR: manifest not found: {manifest_path}", file=sys.stderr)
        return 2

    raw_dir = manifest_path.parent / "raw"
    checked = 0
    skipped_rows = 0
    mismatches: list[str] = []

    with manifest_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            print(f"ERROR: missing header row in {manifest_path}", file=sys.stderr)
            return 2
        missing_columns = [
            column
            for column in ("doc_id", "checksum")
            if column not in reader.fieldnames
        ]
        if missing_columns:
            print(
                f"ERROR: manifest missing columns: {', '.join(missing_columns)}",
                file=sys.stderr,
            )
            return 2

        for row_number, row in enumerate(reader, start=2):
            doc_id = (row.get("doc_id") or "").strip()
            expected = (row.get("checksum") or "").strip().lower()
            raw_files = _raw_files_for(raw_dir, doc_id)
            if not raw_files:
                skipped_rows += 1
                continue
            for raw_file in raw_files:
                checked += 1
                actual = sha256_file(raw_file)
                if actual != expected:
                    mismatches.append(
                        f"row {row_number} ({doc_id}): {raw_file.name} "
                        f"expected {expected or '<empty>'}, got {actual}"
                    )

    for message in mismatches:
        print(f"MISMATCH: {message}", file=sys.stderr)
    if mismatches:
        print(
            f"FAILED: {checked} file(s) checked, {len(mismatches)} mismatch(es), "
            f"{skipped_rows} row(s) without raw files",
            file=sys.stderr,
        )
        return 1

    print(
        f"OK: {checked} raw file(s) checked, 0 mismatches "
        f"({skipped_rows} row(s) without raw files)"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", help="path to a file to checksum")
    parser.add_argument(
        "--manifest",
        metavar="PATH",
        help="recompute and compare checksums for rows with raw files",
    )
    args = parser.parse_args(argv)

    if bool(args.file) == bool(args.manifest):
        parser.error("provide exactly one of <file> or --manifest <path>")

    if args.manifest:
        return check_manifest(Path(args.manifest))

    target = Path(args.file)
    if not target.is_file():
        print(f"ERROR: file not found: {target}", file=sys.stderr)
        return 2
    print(sha256_file(target))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
