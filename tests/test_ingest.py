from __future__ import annotations

import csv
import os
from pathlib import Path

import psycopg
import pytest

from app.config import ROOT
from app.ingest import IngestionError, ingest_manifest
from app.permissions import PermissionGateError

MANIFEST = ROOT / "corpus" / "manifest.csv"


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"])


def count(table: str) -> int:
    with connect() as conn:
        return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])


@pytest.mark.db
def test_ingest_is_idempotent(clean_db, fake_embedder) -> None:
    first = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert first["errors"] == []
    assert first["docs_seen"] == 8
    assert first["docs_inserted"] == 8
    assert first["docs_updated"] == 0
    assert first["docs_skipped"] == 0

    chunk_count = count("chunks")
    assert chunk_count > 0
    assert count("documents") == 8
    assert count("sources") == 1

    second = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert second["errors"] == []
    assert second["docs_inserted"] == 0
    assert second["docs_updated"] == 0
    assert second["docs_skipped"] == 8
    assert count("chunks") == chunk_count
    assert count("ingestion_runs") == 2


@pytest.mark.db
def test_stored_chunk_offsets_match_document_text(clean_db, fake_embedder) -> None:
    ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)

    with connect() as conn:
        rows = conn.execute(
            """
            SELECT d.doc_id, d.text AS document_text, c.ordinal,
                   c.char_start, c.char_end, c.text AS chunk_text
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            ORDER BY d.doc_id, c.ordinal
            """
        ).fetchall()

    assert rows
    for doc_id, document_text, _ordinal, start, end, chunk_text in rows:
        assert 0 <= start < end <= len(document_text), doc_id
        assert document_text[start:end] == chunk_text, doc_id


@pytest.mark.db
def test_synthetic_metadata_is_stored(clean_db, fake_embedder) -> None:
    ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)

    with connect() as conn:
        rows = conn.execute(
            """
            SELECT doc_id, permission_status, synthetic_notice, source_url,
                   permission_ref
            FROM documents
            ORDER BY doc_id
            """
        ).fetchall()

    assert len(rows) == 8
    for doc_id, status, notice, source_url, permission_ref in rows:
        assert status == "synthetic"
        assert notice == "SYNTHETIC — NOT A REAL JUDGMENT"
        assert source_url.startswith("synthetic://")
        assert permission_ref is None


@pytest.mark.db
def test_pending_row_is_rejected_before_any_write(clean_db, tmp_path) -> None:
    with MANIFEST.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        rows = [dict(row) for row in reader]

    rows[1]["permission_status"] = "pending"
    path = Path(tmp_path) / "manifest.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    with pytest.raises(PermissionGateError, match="pending"):
        ingest_manifest(path)

    assert count("documents") == 0
    assert count("chunks") == 0
    assert count("ingestion_runs") == 0


@pytest.mark.db
def test_cleared_row_without_reference_is_rejected(clean_db, tmp_path) -> None:
    with MANIFEST.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        rows = [dict(row) for row in reader]

    rows[0]["permission_status"] = "cleared"
    rows[0]["permission_ref"] = ""
    path = Path(tmp_path) / "manifest.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    with pytest.raises(PermissionGateError, match="permission_ref"):
        ingest_manifest(path)

    assert count("documents") == 0


@pytest.mark.db
def test_checksum_mismatch_is_rejected(clean_db, tmp_path) -> None:
    with MANIFEST.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        rows = [dict(row) for row in reader]

    rows[0]["raw_sha256"] = "0" * 64
    path = Path(tmp_path) / "manifest.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    with pytest.raises(IngestionError, match="raw_sha256"):
        ingest_manifest(path)

    assert count("documents") == 0
