from __future__ import annotations

import json
from typing import Any

from app.db import connect


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []
    if isinstance(value, list):
        return value
    return []


def search_community_summaries(
    query: str,
    *,
    conn=None,
    embedder,
    limit: int = 5,
    passages_per_community: int = 2,
    max_passages: int = 5,
) -> dict[str, Any]:
    """Embed a query and retrieve the most similar community summaries.

    Returns the summary rows plus exact source passages. The source passages
    are what the agent can cite; the summaries are retrieval context.
    """

    owns_conn = conn is None
    conn = conn or connect()
    try:
        latest = conn.execute(
            "SELECT id FROM graphrag_community_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if latest is None:
            return {
                "status": "not_measured",
                "message": (
                    "NOT MEASURED — no GraphRAG community run exists. Run "
                    "extraction, reconciliation, community detection, and "
                    "summarization first."
                ),
                "summaries": [],
                "passages": [],
                "latest_detection_run_id": None,
            }
        run_id = int(latest["id"])
        vector = embedder.embed_query(query)
        vector_literal = "[" + ",".join(f"{value:.8f}" for value in vector) + "]"
        rows = conn.execute(
            """
            SELECT
                id, community_id, summary, status, member_count,
                source_chunk_ids, source_doc_ids, citations,
                1 - (summary_embedding <=> %s::vector) AS similarity
            FROM graphrag_community_summaries
            WHERE detection_run_id = %s
              AND summary_embedding IS NOT NULL
              AND status IN ('summarized_llm', 'summarized_extractive')
            ORDER BY summary_embedding <=> %s::vector
            LIMIT %s
            """,
            (vector_literal, run_id, vector_literal, max(1, min(limit, 10))),
        ).fetchall()
        if not rows:
            return {
                "status": "not_measured",
                "message": (
                    "NOT MEASURED — the latest community run has no summarized "
                    "communities. Run `python -m app.graphrag.summarize` first."
                ),
                "summaries": [],
                "passages": [],
                "latest_detection_run_id": run_id,
            }

        summaries: list[dict[str, Any]] = []
        chunk_order: list[int] = []
        chunk_to_summary: dict[int, dict[str, Any]] = {}
        for row in rows:
            source_chunk_ids = [
                int(value) for value in _as_list(row["source_chunk_ids"])
            ]
            similarity = max(0.0, min(1.0, float(row["similarity"] or 0.0)))
            summary = {
                "summary_id": int(row["id"]),
                "community_id": int(row["community_id"]),
                "summary": str(row["summary"]),
                "status": str(row["status"]),
                "member_count": int(row["member_count"] or 0),
                "source_chunk_ids": source_chunk_ids,
                "source_doc_ids": [
                    str(value) for value in _as_list(row["source_doc_ids"])
                ],
                "citations": _as_list(row["citations"]),
                "score": round(similarity, 4),
            }
            summaries.append(summary)
            for chunk_id in source_chunk_ids[:passages_per_community]:
                if chunk_id in chunk_to_summary:
                    continue
                chunk_order.append(chunk_id)
                chunk_to_summary[chunk_id] = {
                    "summary_id": int(row["id"]),
                    "community_id": int(row["community_id"]),
                    "similarity": round(similarity, 4),
                }

        passage_rows: list[dict[str, Any]] = []
        if chunk_order:
            records = conn.execute(
                """
                SELECT
                    c.id AS chunk_id, c.document_id, c.ordinal,
                    c.char_start, c.char_end, c.text,
                    d.doc_id, d.title, d.court, d.neutral_citation,
                    d.decision_date, d.source_url, d.synthetic_notice,
                    d.permission_status, d.attribution_text
                FROM chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE c.id = ANY(%s)
                """,
                (chunk_order,),
            ).fetchall()
            by_id = {int(row["chunk_id"]): dict(row) for row in records}
            for chunk_id in chunk_order:
                row = by_id.get(chunk_id)
                if row is None:
                    continue
                row.update(chunk_to_summary[chunk_id])
                passage_rows.append(row)

        return {
            "status": "ok" if summaries else "empty",
            "message": (
                f"global_search matched {len(summaries)} community summary "
                f"(summaries) and {len(passage_rows)} source passage(s)."
            ),
            "summaries": summaries,
            "passages": passage_rows[:max(1, max_passages)],
            "latest_detection_run_id": run_id,
        }
    finally:
        if owns_conn:
            conn.close()
