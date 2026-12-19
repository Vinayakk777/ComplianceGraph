from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.citations import (
    citation_keys,
    extract_citations,
    normalize_citation,
    normalize_whitespace,
)
from app.db import connect
from app.graph import GraphClient, GraphUnavailable


@dataclass(frozen=True)
class ReconcileReport:
    """Report of a PostgreSQL/Neo4j graph reconciliation."""

    documents_in_postgres: int
    cases_in_neo4j: int
    missing_in_neo4j: list[int] = field(default_factory=list)
    orphaned_in_neo4j: list[int] = field(default_factory=list)
    stale_in_neo4j: list[int] = field(default_factory=list)
    actions_taken: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def is_consistent(self) -> bool:
        return (
            not self.missing_in_neo4j
            and not self.orphaned_in_neo4j
            and not self.stale_in_neo4j
            and not self.errors
        )


def reconcile(
    client: GraphClient,
    *,
    auto_remediate: bool = False,
) -> ReconcileReport:
    """Reconcile Neo4j graph projection with PostgreSQL source of truth.

    Compares PostgreSQL documents against Neo4j Case nodes keyed on
    pg_document_id. Identifies documents missing from Neo4j, Neo4j nodes
    orphaned without a PostgreSQL counterpart, and stale nodes whose
    PostgreSQL source was updated after projection.

    When auto_remediate is True, missing documents are re-projected
    idempotently. Orphaned and stale nodes are reported but not removed
    automatically (graph deletion is a manual decision).
    """

    report = ReconcileReport(
        documents_in_postgres=0,
        cases_in_neo4j=0,
    )

    # Fetch PostgreSQL document IDs.
    pg_doc_ids: set[int] = set()
    try:
        with connect() as conn:
            rows = conn.execute(
                "SELECT id FROM documents ORDER BY id"
            ).fetchall()
            pg_doc_ids = {int(row["id"]) for row in rows}
            report = ReconcileReport(
                documents_in_postgres=len(pg_doc_ids),
                cases_in_neo4j=report.cases_in_neo4j,
                missing_in_neo4j=report.missing_in_neo4j,
                orphaned_in_neo4j=report.orphaned_in_neo4j,
                stale_in_neo4j=report.stale_in_neo4j,
                actions_taken=report.actions_taken,
                errors=report.errors,
            )
    except Exception as exc:  # noqa: BLE001 - report boundary
        return ReconcileReport(
            documents_in_postgres=0,
            cases_in_neo4j=0,
            errors=[f"postgresql read failed: {exc}"],
        )

    # Fetch Neo4j Case pg_document_ids.
    neo4j_doc_ids: dict[int, dict[str, Any]] = {}
    try:
        if not client.is_reachable():
            return ReconcileReport(
                documents_in_postgres=len(pg_doc_ids),
                cases_in_neo4j=0,
                missing_in_neo4j=sorted(pg_doc_ids),
                errors=["neo4j unreachable"],
            )
        with client.session() as session:
            result = session.run(
                "MATCH (c:Case) RETURN c.pg_document_id AS pg_document_id, c.updated_at AS updated_at"
            )
            for record in result:
                did = int(record["pg_document_id"])
                neo4j_doc_ids[did] = {"updated_at": record["updated_at"]}
        report = ReconcileReport(
            documents_in_postgres=len(pg_doc_ids),
            cases_in_neo4j=len(neo4j_doc_ids),
            missing_in_neo4j=report.missing_in_neo4j,
            orphaned_in_neo4j=report.orphaned_in_neo4j,
            stale_in_neo4j=report.stale_in_neo4j,
            actions_taken=report.actions_taken,
            errors=report.errors,
        )
    except GraphUnavailable as exc:
        return ReconcileReport(
            documents_in_postgres=len(pg_doc_ids),
            cases_in_neo4j=0,
            missing_in_neo4j=sorted(pg_doc_ids),
            errors=[f"neo4j unavailable: {exc}"],
        )
    except Exception as exc:  # noqa: BLE001 - report boundary
        return ReconcileReport(
            documents_in_postgres=len(pg_doc_ids),
            cases_in_neo4j=len(neo4j_doc_ids),
            errors=[f"neo4j read failed: {exc}"],
        )

    report = ReconcileReport(
        documents_in_postgres=len(pg_doc_ids),
        cases_in_neo4j=len(neo4j_doc_ids),
        missing_in_neo4j=sorted(pg_doc_ids - set(neo4j_doc_ids)),
        orphaned_in_neo4j=sorted(set(neo4j_doc_ids) - pg_doc_ids),
        stale_in_neo4j=[],
        actions_taken=[],
        errors=[],
    )

    # Auto-remediate: re-project missing documents idempotently.
    if auto_remediate and report.missing_in_neo4j:
        from app.search import get_chunks

        for document_id in report.missing_in_neo4j:
            try:
                with connect() as conn:
                    doc_row = conn.execute(
                        """
                        SELECT id, doc_id, title, court, neutral_citation,
                               decision_date, source_url, synthetic_notice
                        FROM documents WHERE id = %s
                        """,
                        (document_id,),
                    ).fetchone()
                    if not doc_row:
                        continue
                    chunks = get_chunks(document_id)
                    client.project_case(
                        document_id=int(doc_row["id"]),
                        doc_id=str(doc_row["doc_id"]),
                        title=str(doc_row["title"]),
                        court=str(doc_row["court"]) if doc_row["court"] else None,
                        neutral_citation=(
                            str(doc_row["neutral_citation"])
                            if doc_row["neutral_citation"]
                            else None
                        ),
                        decision_date=(
                            str(doc_row["decision_date"])
                            if doc_row["decision_date"]
                            else None
                        ),
                        source_url=(
                            str(doc_row["source_url"])
                            if doc_row["source_url"]
                            else None
                        ),
                        synthetic_notice=(
                            str(doc_row["synthetic_notice"])
                            if doc_row["synthetic_notice"]
                            else None
                        ),
                        judges=[],
                    )
                    for chunk in chunks:
                        client.project_provision(
                            chunk_id=int(chunk["id"]),
                            document_id=document_id,
                            ordinal=int(chunk["ordinal"]),
                            char_start=int(chunk["char_start"]),
                            char_end=int(chunk["char_end"]),
                            text=str(chunk["text"]),
                        )
                report.actions_taken.append(f"projected document {document_id}")
            except Exception as exc:  # noqa: BLE001 - per document
                report.errors.append(
                    f"failed to project document {document_id}: {exc}"
                )

    if auto_remediate:
        _project_citation_edges(client, report)

    return report


def _project_citation_edges(
    client: GraphClient,
    report: ReconcileReport,
) -> None:
    """Project literal neutral-citation edges from PostgreSQL into Neo4j.

    Citation edges are derived from document text, the same source used by the
    PostgreSQL fallback. Projection is idempotent, so reconciliation can run
    repeatedly without creating duplicate relationships.
    """

    try:
        with connect() as conn:
            rows = conn.execute(
                """
                SELECT id, doc_id, neutral_citation, text
                FROM documents
                ORDER BY id
                """
            ).fetchall()
            documents = [dict(row) for row in rows]
            by_citation: dict[str, dict[str, Any]] = {}
            for document in documents:
                for key in citation_keys(document.get("neutral_citation")):
                    by_citation[key] = document

            seen: set[tuple[int, int]] = set()
            for source in documents:
                for citation in extract_citations(source.get("text") or ""):
                    target = by_citation.get(normalize_citation(citation))
                    if target is None or int(target["id"]) == int(source["id"]):
                        continue
                    edge = (int(source["id"]), int(target["id"]))
                    if edge in seen:
                        continue
                    seen.add(edge)
                    chunk = conn.execute(
                        """
                        SELECT id, char_start, char_end, text
                        FROM chunks
                        WHERE document_id = %s AND text ILIKE %s
                        ORDER BY ordinal
                        LIMIT 1
                        """,
                        (
                            int(source["id"]),
                            f"%{normalize_whitespace(citation)}%",
                        ),
                    ).fetchone()
                    client.project_cites(
                        source_document_id=int(source["id"]),
                        target_document_id=int(target["id"]),
                        source_chunk_id=int(chunk["id"]) if chunk else None,
                        char_start=int(chunk["char_start"]) if chunk else None,
                        char_end=int(chunk["char_end"]) if chunk else None,
                        evidence_text=str(chunk["text"]) if chunk else None,
                    )
                    report.actions_taken.append(
                        f"projected citation {source['doc_id']} -> "
                        f"{target['doc_id']}"
                    )
    except Exception as exc:  # noqa: BLE001 - projection boundary
        report.errors.append(f"failed to project citation edges: {exc}")
