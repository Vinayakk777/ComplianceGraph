from __future__ import annotations

import re
from typing import Any

from app.db import connect

DOC_ID_RE = re.compile(r"\blexg-\d{1,8}\b", re.IGNORECASE)
NEUTRAL_CITATION_RE = re.compile(
    r"\[\s*(?P<year>\d{4})\s*\]\s*(?P<code>[A-Za-z]{2,12})\s*(?P<number>\d{1,5})\b",
    re.IGNORECASE,
)
CASE_NUMBER_RE = re.compile(
    r"\b[A-Z]{2,12}/[A-Z]{2,12}/\d{1,5}/\d{4}\b", re.IGNORECASE
)
TITLE_RE = re.compile(
    r"\b(?P<left>[A-Z][A-Za-z0-9&.'-]*(?:\s+[A-Z][A-Za-z0-9&.'-]*){0,6})"
    r"\s+v\.?\s+"
    r"(?P<right>[A-Z][A-Za-z0-9&.'-]*(?:\s+[A-Z][A-Za-z0-9&.'-]*){0,6})"
)


def normalize_whitespace(text: str) -> str:
    return " ".join(text.split()).strip()


def normalize_citation(text: str) -> str:
    """Normalize a citation string for case-insensitive comparison."""

    value = normalize_whitespace(text).replace("\u2013", "-").replace("\u2014", "-")
    value = re.sub(r"\s*\[\s*", "[", value)
    value = re.sub(r"\s*\]\s*", "] ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip().lower()


def citation_keys(text: str | None) -> set[str]:
    """Return comparison keys for a citation string.

    Both zero-padded and unpadded number forms are produced so that
    ``[2024] LEXG 01`` and ``[2024] LEXG 1`` compare equal.
    """

    if not text:
        return set()
    keys = {normalize_citation(text)}
    match = NEUTRAL_CITATION_RE.search(text)
    if match:
        year = match.group("year")
        code = match.group("code").lower()
        number = int(match.group("number"))
        keys.add(f"[{year}] {code} {number}")
        keys.add(f"[{year}] {code} {number:02d}")
    return {key for key in keys if key}


def extract_citations(text: str) -> list[str]:
    """Extract neutral citations from free text, preserving source order."""

    seen: set[str] = set()
    found: list[str] = []
    for match in NEUTRAL_CITATION_RE.finditer(text):
        raw = normalize_whitespace(match.group(0))
        key = normalize_citation(raw)
        if key in seen:
            continue
        seen.add(key)
        found.append(raw)
    return found


def extract_citation_query(text: str) -> str:
    """Extract the most citation-like value from a free-form string.

    A planner may pass the full question instead of only the citation. This
    keeps the tool useful without granting it fuzzy title judgement.
    """

    match = NEUTRAL_CITATION_RE.search(text)
    if match:
        return normalize_whitespace(match.group(0))
    match = CASE_NUMBER_RE.search(text)
    if match:
        return match.group(0)
    match = DOC_ID_RE.search(text)
    if match:
        return match.group(0)
    match = TITLE_RE.search(text)
    if match:
        title = f"{match.group('left')} v. {match.group('right')}"
        return normalize_whitespace(title).rstrip(".,;:")
    return normalize_whitespace(text)


def _select_documents_exact(conn, value: str) -> list[dict[str, Any]]:
    keys = sorted(citation_keys(value))
    rows = conn.execute(
        """
        SELECT
            d.id, d.doc_id, d.title, d.court, d.neutral_citation,
            d.case_number, d.decision_date, d.source_url, d.text,
            d.synthetic_notice, d.permission_status, d.attribution_text
        FROM documents d
        WHERE lower(d.doc_id) = lower(%s)
           OR lower(coalesce(d.case_number, '')) = lower(%s)
           OR lower(d.title) = lower(%s)
           OR lower(regexp_replace(coalesce(d.neutral_citation, ''), '\\s+', ' ', 'g'))
              = ANY(%s)
        ORDER BY d.doc_id
        LIMIT 10
        """,
        (value, value, value, keys),
    ).fetchall()
    return [dict(row) for row in rows]


def _select_documents_contains(conn, value: str) -> list[dict[str, Any]]:
    bare = normalize_whitespace(value)
    if len(bare) < 3:
        return []
    pattern = f"%{bare}%"
    rows = conn.execute(
        """
        SELECT
            d.id, d.doc_id, d.title, d.court, d.neutral_citation,
            d.case_number, d.decision_date, d.source_url, d.text,
            d.synthetic_notice, d.permission_status, d.attribution_text
        FROM documents d
        WHERE d.title ILIKE %s
           OR d.neutral_citation ILIKE %s
           OR d.case_number ILIKE %s
           OR d.doc_id ILIKE %s
        ORDER BY d.doc_id
        LIMIT 10
        """,
        (pattern, pattern, pattern, pattern),
    ).fetchall()
    return [dict(row) for row in rows]


def _match_type(document: dict[str, Any], value: str) -> tuple[str, float]:
    keys = citation_keys(value)
    if normalize_citation(document.get("doc_id") or "") in keys:
        return "doc_id", 1.0
    if normalize_citation(document.get("case_number") or "") in keys:
        return "case_number", 1.0
    document_keys = citation_keys(document.get("neutral_citation"))
    if keys & document_keys:
        return "neutral_citation", 1.0
    if normalize_whitespace(document.get("title") or "").lower() == normalize_whitespace(
        value
    ).lower():
        return "title", 0.95
    return "contains", 0.75


def lookup_documents(
    citation_string: str,
    *,
    conn=None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Resolve a citation, case number, doc id, or case title to documents."""

    query = extract_citation_query(citation_string)
    if not query:
        return []

    owns_conn = conn is None
    conn = conn or connect()
    try:
        rows = _select_documents_exact(conn, query)
        if not rows:
            rows = _select_documents_contains(conn, query)
        documents: list[dict[str, Any]] = []
        for row in rows[: max(1, min(limit, 20))]:
            document = dict(row)
            match_type, quality = _match_type(document, query)
            document["match_type"] = match_type
            document["match_quality"] = quality
            document["matched_value"] = query
            documents.append(document)
        return documents
    finally:
        if owns_conn:
            conn.close()


def _chunks_for_document(conn, document_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, document_id, ordinal, char_start, char_end, text
        FROM chunks
        WHERE document_id = %s
        ORDER BY ordinal
        """,
        (document_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _is_header_chunk(chunk: dict[str, Any]) -> bool:
    text = (chunk.get("text") or "").strip().lower()
    return int(chunk.get("ordinal") or 0) == 0 and text.startswith("synthetic")


def _passage_rank(chunk: dict[str, Any]) -> float:
    text = (chunk.get("text") or "").lower()
    score = 0.0
    if "held" in text or "holds" in text:
        score += 3.0
    if "court" in text:
        score += 1.0
    if "tribunal" in text:
        score += 1.0
    if any(term in text for term in ("must", "may", "shall")):
        score += 1.0
    if len(text) >= 200:
        score += 1.0
    if text.startswith("synthetic"):
        score -= 5.0
    if text.startswith("lexgraph synthetic court"):
        score -= 1.0
    score += min(int(chunk.get("ordinal") or 0), 6) * 0.1
    return score


def select_document_passages(
    document: dict[str, Any],
    *,
    conn,
    limit: int = 3,
    relation: str = "target",
    score: float = 0.9,
) -> list[dict[str, Any]]:
    """Select the most answer-bearing passages from one document."""

    chunks = _chunks_for_document(conn, int(document["id"]))
    candidates = [chunk for chunk in chunks if not _is_header_chunk(chunk)]
    if not candidates:
        candidates = chunks
    ranked = sorted(
        candidates,
        key=lambda chunk: (_passage_rank(chunk), -int(chunk["ordinal"])),
        reverse=True,
    )
    passages: list[dict[str, Any]] = []
    for chunk in ranked[: max(1, limit)]:
        passages.append(
            {
                "chunk_id": int(chunk["id"]),
                "document_id": int(document["id"]),
                "doc_id": document["doc_id"],
                "title": document.get("title"),
                "court": document.get("court"),
                "neutral_citation": document.get("neutral_citation"),
                "decision_date": document.get("decision_date"),
                "source_url": document.get("source_url"),
                "synthetic_notice": document.get("synthetic_notice"),
                "permission_status": document.get("permission_status"),
                "attribution_text": document.get("attribution_text"),
                "ordinal": int(chunk["ordinal"]),
                "char_start": int(chunk["char_start"]),
                "char_end": int(chunk["char_end"]),
                "text": chunk["text"],
                "score": score,
                "agent_score": score,
                "relation": relation,
                "match_type": document.get("match_type"),
            }
        )
    return passages


def _find_evidence_chunk(
    conn, document: dict[str, Any], citation: str
) -> dict[str, Any] | None:
    target = normalize_whitespace(citation).lower()
    for chunk in _chunks_for_document(conn, int(document["id"])):
        if target in normalize_whitespace(chunk["text"]).lower():
            return chunk
    return None


def _passage_from_chunk(
    document: dict[str, Any],
    chunk: dict[str, Any],
    *,
    relation: str,
    score: float,
) -> dict[str, Any]:
    return {
        "chunk_id": int(chunk["id"]),
        "document_id": int(document["id"]),
        "doc_id": document["doc_id"],
        "title": document.get("title"),
        "court": document.get("court"),
        "neutral_citation": document.get("neutral_citation"),
        "decision_date": document.get("decision_date"),
        "source_url": document.get("source_url"),
        "synthetic_notice": document.get("synthetic_notice"),
        "permission_status": document.get("permission_status"),
        "attribution_text": document.get("attribution_text"),
        "ordinal": int(chunk["ordinal"]),
        "char_start": int(chunk["char_start"]),
        "char_end": int(chunk["char_end"]),
        "text": chunk["text"],
        "score": score,
        "agent_score": score,
        "relation": relation,
    }


def lookup_citation_evidence(
    citation_string: str,
    *,
    conn=None,
    limit: int = 5,
    passages_per_document: int = 3,
) -> dict[str, Any]:
    """Return matched documents, their best passages, and citing passages.

    The returned ``passages`` are ready for the answer engine: each carries
    exact chunk IDs and character offsets.
    """

    owns_conn = conn is None
    conn = conn or connect()
    try:
        documents = lookup_documents(citation_string, conn=conn, limit=limit)
        passages: list[dict[str, Any]] = []
        for document in documents:
            passages.extend(
                select_document_passages(
                    document,
                    conn=conn,
                    limit=passages_per_document,
                    relation="target",
                    score=float(document.get("match_quality") or 0.75),
                )
            )

        # Surface passages in other documents that cite this citation. This is
        # deliberately evidence-only: it does not invent a graph edge.
        citing: list[dict[str, Any]] = []
        if documents:
            matched = documents[0]
            citation = matched.get("neutral_citation")
            if citation:
                for row in _documents_containing(conn, citation, exclude_id=matched["id"]):
                    chunk = _find_evidence_chunk(conn, row, citation)
                    if chunk is None:
                        continue
                    citing.append(
                        _passage_from_chunk(
                            row, chunk, relation="cites", score=0.85
                        )
                    )
        return {
            "query": extract_citation_query(citation_string),
            "documents": documents,
            "passages": passages,
            "citing_passages": citing,
        }
    finally:
        if owns_conn:
            conn.close()


def _documents_containing(
    conn, citation: str, *, exclude_id: int | None = None
) -> list[dict[str, Any]]:
    pattern = f"%{normalize_whitespace(citation)}%"
    sql = """
        SELECT
            d.id, d.doc_id, d.title, d.court, d.neutral_citation,
            d.case_number, d.decision_date, d.source_url, d.text,
            d.synthetic_notice, d.permission_status, d.attribution_text
        FROM documents d
        WHERE d.text ILIKE %s
    """
    params: list[Any] = [pattern]
    if exclude_id is not None:
        sql += " AND d.id <> %s"
        params.append(exclude_id)
    sql += " ORDER BY d.doc_id LIMIT 10"
    return [dict(row) for row in conn.execute(sql, tuple(params)).fetchall()]


def _document_index(conn) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    rows = conn.execute(
        """
        SELECT
            d.id, d.doc_id, d.title, d.court, d.neutral_citation,
            d.case_number, d.decision_date, d.source_url, d.text,
            d.synthetic_notice, d.permission_status, d.attribution_text
        FROM documents d
        ORDER BY d.id
        """
    ).fetchall()
    by_id: dict[str, dict[str, Any]] = {}
    by_citation: dict[str, dict[str, Any]] = {}
    for row in rows:
        document = dict(row)
        by_id[str(document["doc_id"])] = document
        for key in citation_keys(document.get("neutral_citation")):
            by_citation[key] = document
    return by_id, by_citation


def traverse_citation_graph(
    doc_id: str,
    *,
    depth: int = 1,
    conn=None,
    fan_out: int = 10,
) -> dict[str, Any]:
    """Traverse the citation network using PostgreSQL text as the source.

    Neo4j is an optional projection; PostgreSQL remains canonical. This
    fallback is used when the graph service is unavailable or has no CITES
    relationships. It follows neutral citations found verbatim in documents.
    """

    depth = max(1, min(int(depth), 3))
    fan_out = max(1, min(int(fan_out), 25))

    owns_conn = conn is None
    conn = conn or connect()
    try:
        by_id, by_citation = _document_index(conn)
        start = by_id.get(doc_id)
        if start is None:
            return {
                "doc_id": doc_id,
                "depth": depth,
                "fan_out": fan_out,
                "truncated": False,
                "nodes": [],
                "relationships": [],
                "passages": [],
                "backend": "postgres_citation_index",
            }

        visited: dict[str, dict[str, Any]] = {str(start["doc_id"]): start}
        frontier: list[dict[str, Any]] = [start]
        relationships: list[dict[str, Any]] = []
        evidence: list[dict[str, Any]] = []
        edge_seen: set[tuple[str, str, str]] = set()

        for _ in range(depth):
            next_frontier: list[dict[str, Any]] = []
            for current in frontier:
                edges: list[tuple[dict[str, Any], dict[str, Any], str, str]] = []
                for citation in extract_citations(current.get("text") or ""):
                    target = by_citation.get(normalize_citation(citation))
                    if target is not None and target["doc_id"] != current["doc_id"]:
                        edges.append((current, target, "CITES", citation))

                # Incoming edges: any document whose text contains this
                # document's neutral citation. Compare normalized keys so
                # spacing and zero-padding differences do not hide an edge.
                if current.get("neutral_citation"):
                    current_keys = citation_keys(current["neutral_citation"])
                    for other in by_id.values():
                        if other["doc_id"] == current["doc_id"]:
                            continue
                        other_keys: set[str] = set()
                        for citation in extract_citations(
                            other.get("text") or ""
                        ):
                            other_keys.update(citation_keys(citation))
                        if current_keys & other_keys:
                            edges.append(
                                (other, current, "CITED_BY", current["neutral_citation"])
                            )

                for source, destination, rel_type, citation in edges[:fan_out]:
                    key = (
                        str(source["doc_id"]),
                        str(destination["doc_id"]),
                        rel_type,
                    )
                    if key in edge_seen:
                        continue
                    edge_seen.add(key)

                    source_chunk = _find_evidence_chunk(conn, source, citation)
                    relationships.append(
                        {
                            "type": rel_type,
                            "source_doc_id": source["doc_id"],
                            "target_doc_id": destination["doc_id"],
                            "source_title": source.get("title"),
                            "target_title": destination.get("title"),
                            "target_citation": destination.get("neutral_citation"),
                            "evidence_chunk_id": (
                                int(source_chunk["id"]) if source_chunk else None
                            ),
                            "evidence_char_start": (
                                int(source_chunk["char_start"]) if source_chunk else None
                            ),
                            "evidence_char_end": (
                                int(source_chunk["char_end"]) if source_chunk else None
                            ),
                            "evidence_text": source_chunk["text"] if source_chunk else None,
                        }
                    )
                    if source_chunk is not None:
                        evidence.append(
                            _passage_from_chunk(
                                source,
                                source_chunk,
                                relation=(
                                    "cites" if rel_type == "CITES" else "cited_by"
                                ),
                                score=0.9,
                            )
                        )
                    if str(destination["doc_id"]) not in visited:
                        visited[str(destination["doc_id"])] = destination
                        next_frontier.append(destination)
            frontier = next_frontier
            if not frontier:
                break

        # Add a small amount of context from each related case. The edge
        # evidence remains first so the answer engine can quote the citation.
        for document in list(visited.values())[:fan_out]:
            if document["doc_id"] == start["doc_id"] and relationships:
                continue
            evidence.extend(
                select_document_passages(
                    document,
                    conn=conn,
                    limit=2,
                    relation="start" if document["doc_id"] == start["doc_id"] else "related",
                    score=0.8,
                )
            )

        return {
            "doc_id": doc_id,
            "depth": depth,
            "fan_out": fan_out,
            "truncated": bool(frontier),
            "nodes": [
                {
                    "doc_id": document["doc_id"],
                    "title": document.get("title"),
                    "neutral_citation": document.get("neutral_citation"),
                    "decision_date": document.get("decision_date"),
                }
                for document in visited.values()
            ],
            "relationships": relationships,
            "passages": evidence,
            "backend": "postgres_citation_index",
        }
    finally:
        if owns_conn:
            conn.close()
