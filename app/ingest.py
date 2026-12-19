from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

from app.chunking import Chunk, chunk_text
from app.config import (
    EMBEDDING_MODEL,
    ROOT,
    SYNTHETIC_NOTICE,
    get_database_url,
    get_manifest_path,
)
from app.db import connect
from app.document_adapter import DocumentAdapter, DocumentAdapterError
from app.embeddings import EmbeddingModel, get_embedding_model
from app.pdf_extraction import (
    PdfExtractionError,
    extract_pdf_pages,
    full_text_from_pages,
)
from app.permissions import PermissionGateError

REQUIRED_COLUMNS = {
    "doc_id",
    "source_id",
    "source_type",
    "court",
    "title",
    "decision_date",
    "doc_class",
    "language",
    "raw_path",
    "raw_format",
    "permission_status",
}

GST_PF_REQUIRED_COLUMNS = {
    "doc_id",
    "source",
    "source_url",
    "license",
    "public_domain_basis",
    "category",
    "date",
    "title",
    "checksum",
}

GST_PF_SOURCE_INSTITUTIONS = {
    "taxinformation.cbic.gov.in": "CBIC",
    "epfindia.gov.in": "EPFO",
    "gstcouncil.gov.in": "GST Council",
}


class IngestionError(RuntimeError):
    """Raised when a manifest or fixture cannot be ingested."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{value:.8f}" for value in vector) + "]"


def _adapt_gst_pf_row(
    row: dict[str, str], manifest_path: Path
) -> dict[str, str]:
    """Adapt a canonical GST/PF manifest row to the ingestion schema."""

    doc_id = (row.get("doc_id") or "").strip()
    if not doc_id:
        raise IngestionError("manifest row missing doc_id")

    required = (
        "source",
        "source_url",
        "license",
        "public_domain_basis",
        "category",
        "date",
        "title",
        "checksum",
    )
    missing = [field for field in required if not (row.get(field) or "").strip()]
    if missing:
        raise IngestionError(
            f"{doc_id}: GST/PF manifest row missing required fields: {missing}"
        )

    base_dir = manifest_path.parent
    raw_candidate = base_dir / "raw" / f"{doc_id}.txt"
    hsn_candidate = base_dir / "hsn" / f"{doc_id}.json"
    if raw_candidate.is_file():
        raw_file = raw_candidate
        raw_format = "txt"
    elif hsn_candidate.is_file():
        raw_file = hsn_candidate
        raw_format = "json"
    else:
        raise IngestionError(
            f"{doc_id}: raw file not found in raw/{doc_id}.txt "
            f"or hsn/{doc_id}.json"
        )

    try:
        raw_path = raw_file.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError as exc:
        raise IngestionError(f"{doc_id}: raw_path escapes the repository") from exc

    source = row["source"].strip()
    source_url = row["source_url"].strip()
    license_value = row["license"].strip()
    public_domain_basis = row["public_domain_basis"].strip()
    category = row["category"].strip()
    document_date = row["date"].strip()
    title = row["title"].strip()

    return {
        "doc_id": doc_id,
        "source_id": source,
        "source_type": "government_publication",
        "court": GST_PF_SOURCE_INSTITUTIONS.get(source, source),
        "title": title,
        "case_number": "",
        "neutral_citation": "",
        "decision_date": document_date,
        "bench": "",
        "doc_class": category,
        "language": "en",
        "source_url": source_url,
        "raw_path": raw_path,
        "raw_format": raw_format,
        "raw_sha256": row["checksum"].strip(),
        "permission_status": "public_domain",
        "permission_ref": "",
        "attribution_text": f"Source: {source} ({source_url}). {license_value}.",
        "synthetic_notice": "",
        "notes": f"GST/PF corpus category: {category}",
        "license": license_value,
        "public_domain_basis": public_domain_basis,
    }


def load_manifest(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = set(reader.fieldnames or [])
        if GST_PF_REQUIRED_COLUMNS <= fieldnames:
            rows = [
                _adapt_gst_pf_row(dict(row), path.resolve())
                for row in reader
            ]
        else:
            missing = REQUIRED_COLUMNS - fieldnames
            if missing:
                raise IngestionError(
                    f"manifest missing required columns: {sorted(missing)}"
                )
            rows = [dict(row) for row in reader]
    if not rows:
        raise IngestionError("manifest has no rows")
    return rows


def _require(row: dict[str, str], field: str) -> str:
    value = (row.get(field) or "").strip()
    if not value:
        raise IngestionError(f"{row.get('doc_id', '<unknown>')}: {field} is required")
    return value


def prepare_row(row: dict[str, str]) -> dict[str, Any]:
    """Validate a manifest row and load its fixture text."""

    doc_id = _require(row, "doc_id")

    adapter = DocumentAdapter.from_row(row)

    source_type = _require(row, "source_type")
    status = adapter.status

    if status == "synthetic":
        if source_type != "synthetic":
            raise IngestionError(
                f"{doc_id}: synthetic rows must use source_type=synthetic"
            )
        source_url = (row.get("source_url") or "").strip()
        if not source_url.startswith("synthetic://"):
            raise IngestionError(
                f"{doc_id}: synthetic source_url must start with synthetic://"
            )
        if (row.get("synthetic_notice") or "").strip() != SYNTHETIC_NOTICE:
            raise IngestionError(
                f"{doc_id}: synthetic_notice must equal the required label"
            )

    raw_path_value = _require(row, "raw_path")
    raw_path = (ROOT / raw_path_value).resolve()
    try:
        raw_path.relative_to(ROOT.resolve())
    except ValueError as exc:
        raise IngestionError(
            f"{doc_id}: raw_path escapes the repository"
        ) from exc

    if not raw_path.exists():
        raise IngestionError(f"{doc_id}: raw file not found: {raw_path_value}")

    raw_format = _require(row, "raw_format").lower()
    if raw_path.suffix.lower() != f".{raw_format}":
        raise IngestionError(
            f"{doc_id}: raw_format does not match {raw_path.name}"
        )
    if raw_format not in {"txt", "pdf", "json"}:
        raise IngestionError(
            f"{doc_id}: unsupported raw_format {raw_format!r}; expected txt, pdf, or json"
        )

    raw_bytes = raw_path.read_bytes()
    actual_raw_sha256 = sha256_bytes(raw_bytes)
    expected_raw_sha256 = (row.get("raw_sha256") or "").strip().lower()
    if expected_raw_sha256 and expected_raw_sha256 != actual_raw_sha256:
        raise IngestionError(f"{doc_id}: raw_sha256 does not match the file")

    if raw_format == "pdf":
        try:
            pages = extract_pdf_pages(raw_path)
        except PdfExtractionError as exc:
            raise IngestionError(f"{doc_id}: {exc}") from exc
        text = full_text_from_pages(pages)
    else:
        text = raw_bytes.decode("utf-8-sig")
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if status == "synthetic":
            first_line = text.splitlines()[0].strip() if text.splitlines() else ""
            if first_line != SYNTHETIC_NOTICE:
                raise IngestionError(
                    f"{doc_id}: synthetic fixture must begin with {SYNTHETIC_NOTICE!r}"
                )

    chunks = chunk_text(text)
    if not chunks:
        raise IngestionError(f"{doc_id}: fixture produced no chunks")

    record = adapter.to_record()
    return {
        "row": row,
        "doc_id": doc_id,
        "source_id": _require(row, "source_id"),
        "source_type": source_type,
        "court": _require(row, "court"),
        "title": _require(row, "title"),
        "case_number": (row.get("case_number") or "").strip() or None,
        "neutral_citation": (row.get("neutral_citation") or "").strip() or None,
        "decision_date": _require(row, "decision_date"),
        "bench": (row.get("bench") or "").strip() or None,
        "doc_class": _require(row, "doc_class"),
        "language": _require(row, "language"),
        "source_url": record["source_url"],
        "raw_path": raw_path_value,
        "raw_format": raw_format,
        "raw_sha256": actual_raw_sha256,
        "text": text,
        "text_sha256": sha256_bytes(text.encode("utf-8")),
        "permission_status": record["permission_status"],
        "permission_ref": record["permission_ref"],
        "attribution_text": record["attribution_text"],
        "synthetic_notice": record["synthetic_notice"],
        "notes": (row.get("notes") or "").strip() or None,
        "chunks": chunks,
    }


def _upsert_source(conn, item: dict[str, Any]) -> int:
    row = conn.execute(
        """
        INSERT INTO sources (
            source_id, name, source_type, court, permission_status,
            attribution_text, license, public_domain_basis
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (source_id) DO UPDATE SET
            name = EXCLUDED.name,
            source_type = EXCLUDED.source_type,
            court = EXCLUDED.court,
            permission_status = EXCLUDED.permission_status,
            attribution_text = EXCLUDED.attribution_text,
            license = EXCLUDED.license,
            public_domain_basis = EXCLUDED.public_domain_basis
        RETURNING id
        """,
        (
            item["source_id"],
            item["source_id"],
            item["source_type"],
            item["court"],
            item["permission_status"],
            item["attribution_text"],
            item.get("license"),
            item.get("public_domain_basis"),
        ),
    ).fetchone()
    return int(row["id"])


def _insert_document(conn, item: dict[str, Any], source_db_id: int) -> int:
    row = conn.execute(
        """
        INSERT INTO documents (
            doc_id, source_id, source_type, court, title, case_number,
            neutral_citation, decision_date, bench, doc_class, language,
            source_url, raw_path, raw_format, raw_sha256, text, text_sha256,
            permission_status, permission_ref, attribution_text,
            synthetic_notice, notes, license, public_domain_basis
        )
        VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
        )
        RETURNING id
        """,
        (
            item["doc_id"],
            source_db_id,
            item["source_type"],
            item["court"],
            item["title"],
            item["case_number"],
            item["neutral_citation"],
            item["decision_date"],
            item["bench"],
            item["doc_class"],
            item["language"],
            item["source_url"],
            item["raw_path"],
            item["raw_format"],
            item["raw_sha256"],
            item["text"],
            item["text_sha256"],
            item["permission_status"],
            item["permission_ref"],
            item["attribution_text"],
            item["synthetic_notice"],
            item["notes"],
            item.get("license"),
            item.get("public_domain_basis"),
        ),
    ).fetchone()
    return int(row["id"])


def _update_document(conn, item: dict[str, Any], source_db_id: int) -> None:
    conn.execute(
        """
        UPDATE documents SET
            source_id = %s,
            source_type = %s,
            court = %s,
            title = %s,
            case_number = %s,
            neutral_citation = %s,
            decision_date = %s,
            bench = %s,
            doc_class = %s,
            language = %s,
            source_url = %s,
            raw_path = %s,
            raw_format = %s,
            raw_sha256 = %s,
            text = %s,
            text_sha256 = %s,
            permission_status = %s,
            permission_ref = %s,
            attribution_text = %s,
            synthetic_notice = %s,
            notes = %s,
            license = %s,
            public_domain_basis = %s,
            updated_at = now()
        WHERE doc_id = %s
        """,
        (
            source_db_id,
            item["source_type"],
            item["court"],
            item["title"],
            item["case_number"],
            item["neutral_citation"],
            item["decision_date"],
            item["bench"],
            item["doc_class"],
            item["language"],
            item["source_url"],
            item["raw_path"],
            item["raw_format"],
            item["raw_sha256"],
            item["text"],
            item["text_sha256"],
            item["permission_status"],
            item["permission_ref"],
            item["attribution_text"],
            item["synthetic_notice"],
            item["notes"],
            item.get("license"),
            item.get("public_domain_basis"),
            item["doc_id"],
        ),
    )


def _insert_chunks(
    conn,
    document_db_id: int,
    chunks: list[Chunk],
    vectors: list[list[float]],
) -> None:
    if len(chunks) != len(vectors):
        raise IngestionError("chunk count does not match embedding count")
    for chunk, vector in zip(chunks, vectors):
        conn.execute(
            """
            INSERT INTO chunks (
                document_id, ordinal, char_start, char_end, text,
                token_count, embedding, embedding_model
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s::vector, %s)
            """,
            (
                document_db_id,
                chunk.ordinal,
                chunk.char_start,
                chunk.char_end,
                chunk.text,
                chunk.token_count,
                _vector_literal(vector),
                EMBEDDING_MODEL,
            ),
        )


def ingest_manifest(
    manifest_path: str | Path,
    *,
    conn=None,
    embedder: EmbeddingModel | None = None,
) -> dict[str, Any]:
    """Ingest a manifest. Returns counts and per-document errors."""

    path = Path(manifest_path)
    if not path.is_absolute():
        path = ROOT / path
    path = path.resolve()

    rows = load_manifest(path)
    prepared = [prepare_row(row) for row in rows]

    embedder = embedder or get_embedding_model()
    owns_conn = conn is None
    conn = conn or connect()

    stats: dict[str, Any] = {
        "manifest_path": str(path),
        "docs_seen": len(prepared),
        "docs_inserted": 0,
        "docs_updated": 0,
        "docs_skipped": 0,
        "errors": [],
    }

    run_id: int | None = None
    try:
        run = conn.execute(
            """
            INSERT INTO ingestion_runs (manifest_path, manifest_sha256, docs_seen)
            VALUES (%s, %s, %s)
            RETURNING id
            """,
            (str(path), sha256_bytes(path.read_bytes()), len(prepared)),
        ).fetchone()
        run_id = int(run["id"])
        conn.commit()

        for item in prepared:
            action: str | None = None
            try:
                with conn.transaction():
                    source_db_id = _upsert_source(conn, item)
                    existing = conn.execute(
                        """
                        SELECT id, raw_sha256, text_sha256
                        FROM documents
                        WHERE doc_id = %s
                        """,
                        (item["doc_id"],),
                    ).fetchone()

                    if (
                        existing
                        and existing["raw_sha256"] == item["raw_sha256"]
                        and existing["text_sha256"] == item["text_sha256"]
                    ):
                        action = "skipped"
                    else:
                        if existing:
                            document_db_id = int(existing["id"])
                            conn.execute(
                                "DELETE FROM chunks WHERE document_id = %s",
                                (document_db_id,),
                            )
                            _update_document(conn, item, source_db_id)
                            action = "updated"
                        else:
                            document_db_id = _insert_document(
                                conn, item, source_db_id
                            )
                            action = "inserted"

                        vectors = embedder.embed_passages(
                            [chunk.text for chunk in item["chunks"]]
                        )
                        _insert_chunks(
                            conn, document_db_id, item["chunks"], vectors
                        )
            except Exception as exc:  # noqa: BLE001 - recorded per document
                stats["errors"].append(
                    {"doc_id": item["doc_id"], "error": str(exc)}
                )
                conn.rollback()
            else:
                if action is not None:
                    stats[f"docs_{action}"] += 1

        if run_id is not None:
            conn.execute(
                """
                UPDATE ingestion_runs SET
                    finished_at = now(),
                    docs_seen = %s,
                    docs_inserted = %s,
                    docs_updated = %s,
                    docs_skipped = %s,
                    errors = %s
                WHERE id = %s
                """,
                (
                    stats["docs_seen"],
                    stats["docs_inserted"],
                    stats["docs_updated"],
                    stats["docs_skipped"],
                    Jsonb(stats["errors"]),
                    run_id,
                ),
            )
            conn.commit()
    finally:
        if owns_conn:
            conn.close()

    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest a LexGraph manifest")
    parser.add_argument(
        "--manifest",
        default=None,
        help="Path to the manifest CSV (default: based on LEXGRAPH_CORPUS_MODE)",
    )
    args = parser.parse_args()

    manifest_path = args.manifest or get_manifest_path()
    # Override DATABASE_URL if using real_india corpus
    import os
    if get_manifest_path().name == "manifest.csv" and "real_india" in str(get_manifest_path()):
        os.environ["DATABASE_URL"] = get_database_url()

    try:
        stats = ingest_manifest(manifest_path)
    except (PermissionGateError, DocumentAdapterError) as exc:
        print(f"PERMISSION GATE REJECTED INGESTION: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"INGESTION FAILED: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(stats, indent=2, default=str))
    return 0 if not stats["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
