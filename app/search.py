from __future__ import annotations

from typing import Any

from app.db import connect
from app.embeddings import EmbeddingModel, get_embedding_model


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{value:.8f}" for value in vector) + "]"


def search_passages(
    query: str,
    *,
    limit: int = 10,
    conn=None,
    embedder: EmbeddingModel | None = None,
) -> list[dict[str, Any]]:
    query = query.strip()
    if not query:
        return []
    if limit < 1 or limit > 50:
        raise ValueError("limit must be between 1 and 50")

    embedder = embedder or get_embedding_model()
    owns_conn = conn is None
    conn = conn or connect()
    try:
        vector = _vector_literal(embedder.embed_query(query))
        rows = conn.execute(
            """
            SELECT
                c.id AS chunk_id,
                c.document_id,
                c.ordinal,
                c.char_start,
                c.char_end,
                c.text,
                1 - (c.embedding <=> %s::vector) AS score,
                d.doc_id,
                d.title,
                d.court,
                d.neutral_citation,
                d.decision_date,
                d.source_url,
                d.synthetic_notice,
                d.permission_status,
                d.attribution_text
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            ORDER BY c.embedding <=> %s::vector
            LIMIT %s
            """,
            (vector, vector, limit),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        if owns_conn:
            conn.close()


def fulltext_search(
    query: str,
    *,
    limit: int = 10,
    conn=None,
) -> list[dict[str, Any]]:
    """PostgreSQL full-text search over passage tsvectors.

    This is the standalone keyword tool. It returns the same passage shape as
    vector search, with ``score`` set to the raw ``ts_rank`` value.
    """

    query = query.strip()
    if not query:
        return []
    if limit < 1 or limit > 50:
        raise ValueError("limit must be between 1 and 50")

    owns_conn = conn is None
    conn = conn or connect()
    try:
        rows = conn.execute(
            """
            SELECT
                c.id AS chunk_id,
                c.document_id,
                c.ordinal,
                c.char_start,
                c.char_end,
                c.text,
                ts_rank(c.tsv, plainto_tsquery('english', %s)) AS score,
                d.doc_id,
                d.title,
                d.court,
                d.neutral_citation,
                d.decision_date,
                d.source_url,
                d.synthetic_notice,
                d.permission_status,
                d.attribution_text
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE c.tsv @@ plainto_tsquery('english', %s)
            ORDER BY score DESC, c.ordinal
            LIMIT %s
            """,
            (query, query, limit),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        if owns_conn:
            conn.close()


def list_documents(*, conn=None) -> list[dict[str, Any]]:
    owns_conn = conn is None
    conn = conn or connect()
    try:
        rows = conn.execute(
            """
            SELECT
                d.doc_id,
                d.title,
                d.court,
                d.neutral_citation,
                d.decision_date,
                d.source_url,
                d.permission_status,
                d.synthetic_notice,
                COUNT(c.id) AS chunk_count
            FROM documents d
            LEFT JOIN chunks c ON c.document_id = d.id
            GROUP BY d.id
            ORDER BY d.decision_date DESC NULLS LAST, d.doc_id
            """
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        if owns_conn:
            conn.close()


def get_document(doc_id: str, *, conn=None) -> dict[str, Any] | None:
    owns_conn = conn is None
    conn = conn or connect()
    try:
        row = conn.execute(
            """
            SELECT *
            FROM documents
            WHERE doc_id = %s
            """,
            (doc_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        if owns_conn:
            conn.close()


def get_chunks(document_id: int, *, conn=None) -> list[dict[str, Any]]:
    owns_conn = conn is None
    conn = conn or connect()
    try:
        rows = conn.execute(
            """
            SELECT id, ordinal, char_start, char_end, text, token_count
            FROM chunks
            WHERE document_id = %s
            ORDER BY ordinal
            """,
            (document_id,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        if owns_conn:
            conn.close()
