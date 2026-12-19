from __future__ import annotations

from typing import Any

from app.db import connect
from app.embeddings import EmbeddingModel, get_embedding_model


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{value:.8f}" for value in vector) + "]"


def _normalize_rank(values: list[float]) -> list[float]:
    """Min-max normalize a list of scores to [0, 1]. All-equal -> 0.5."""

    if not values:
        return []
    lo = min(values)
    hi = max(values)
    span = hi - lo
    if span == 0:
        return [0.5 for _ in values]
    return [(value - lo) / span for value in values]


def hybrid_search(
    query: str,
    *,
    limit: int = 10,
    fts_weight: float = 0.3,
    vector_weight: float = 0.7,
    conn=None,
    embedder: EmbeddingModel | None = None,
) -> list[dict[str, Any]]:
    """Hybrid PostgreSQL full-text + pgvector search.

    Runs full-text search (tsvector) and vector search (cosine distance)
    independently, preserves each method's rank (`fts_rank`, `vector_rank`),
    normalizes both scores to [0, 1], and blends them with the given weights.
    Returns the blended results ordered by `hybrid_score` desc.

    fts_weight + vector_weight must equal 1.0. All values are engineering
    measurements over synthetic fixtures; they do not establish legal quality.
    """

    if limit < 1 or limit > 50:
        raise ValueError("limit must be between 1 and 50")
    if abs((fts_weight + vector_weight) - 1.0) > 1e-9:
        raise ValueError("fts_weight + vector_weight must equal 1.0")

    query = query.strip()
    if not query:
        return []

    embedder = embedder or get_embedding_model()
    owns_conn = conn is None
    conn = conn or connect()
    try:
        vector = _vector_literal(embedder.embed_query(query))

        # Full-text search results with raw rank and ts_rank.
        fts_rows = conn.execute(
            """
            SELECT
                c.id AS chunk_id,
                c.document_id,
                c.ordinal,
                c.char_start,
                c.char_end,
                c.text,
                ts_rank(c.tsv, plainto_tsquery('english', %s)) AS fts_raw_score,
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
            ORDER BY fts_raw_score DESC
            LIMIT %s
            """,
            (query, query, limit * 5),
        ).fetchall()

        # Vector search results with raw score.
        vector_rows = conn.execute(
            """
            SELECT
                c.id AS chunk_id,
                c.document_id,
                c.ordinal,
                c.char_start,
                c.char_end,
                c.text,
                1 - (c.embedding <=> %s::vector) AS vector_raw_score,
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
            (vector, vector, limit * 5),
        ).fetchall()

        fts_list = [dict(row) for row in fts_rows]
        vector_list = [dict(row) for row in vector_rows]

        # Assign per-method ranks (1-based) within each method's own ordering.
        for rank, row in enumerate(fts_list, start=1):
            row["fts_rank"] = rank
        for rank, row in enumerate(vector_list, start=1):
            row["vector_rank"] = rank

        # Normalize raw scores to [0, 1] within each method.
        fts_scores = [row.get("fts_raw_score") or 0.0 for row in fts_list]
        vector_scores = [
            row.get("vector_raw_score") or 0.0 for row in vector_list
        ]
        fts_norm = _normalize_rank(fts_scores)
        vector_norm = _normalize_rank(vector_scores)

        for row, norm in zip(fts_list, fts_norm):
            row["fts_score"] = norm
        for row, norm in zip(vector_list, vector_norm):
            row["vector_score"] = norm

        # Merge by chunk_id, keeping document metadata.
        merged: dict[int, dict[str, Any]] = {}
        for row in fts_list:
            merged[row["chunk_id"]] = row
        for row in vector_list:
            if row["chunk_id"] in merged:
                merged[row["chunk_id"]]["vector_rank"] = row["vector_rank"]
                merged[row["chunk_id"]]["vector_score"] = row["vector_score"]
            else:
                merged[row["chunk_id"]] = row

        # Fill missing method scores/ranks with neutral defaults.
        for row in merged.values():
            row.setdefault("fts_rank", len(fts_list) + 1)
            row.setdefault("fts_score", 0.0)
            row.setdefault("vector_rank", len(vector_list) + 1)
            row.setdefault("vector_score", 0.0)

        # Blend normalized scores.
        for row in merged.values():
            row["hybrid_score"] = (
                fts_weight * row["fts_score"]
                + vector_weight * row["vector_score"]
            )

        results = sorted(
            merged.values(), key=lambda r: r["hybrid_score"], reverse=True
        )[:limit]

        # Assign final hybrid rank.
        for rank, row in enumerate(results, start=1):
            row["hybrid_rank"] = rank

        return results
    finally:
        if owns_conn:
            conn.close()
