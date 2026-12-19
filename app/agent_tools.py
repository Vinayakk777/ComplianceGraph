from __future__ import annotations

import contextlib
import time
from dataclasses import dataclass, field
from typing import Any

from app.answer_safety import citation_url
from app.citations import (
    lookup_citation_evidence,
    select_document_passages,
    traverse_citation_graph,
)
from app.config import AGENT_MAX_RESULTS_PER_TOOL, AGENT_OBSERVATION_CHARS
from app.db import connect
from app.embeddings import get_embedding_model
from app.graph import GraphClient
from app.graphrag.global_search import search_community_summaries
from app.search import fulltext_search, get_document, search_passages

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "vector_search",
            "description": (
                "Semantic similarity search over case passages. Use for broad, "
                "conceptual, or paraphrased questions where exact wording is "
                "unknown. Returns passages with exact chunk IDs and offsets."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The natural-language search query.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 10,
                        "description": "Maximum passages to return.",
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fulltext_search",
            "description": (
                "PostgreSQL full-text keyword search. Use for distinctive "
                "phrases, defined terms, statutory wording, or exact language "
                "likely to appear verbatim in a case."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Keywords or an exact phrase to search for.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 10,
                        "description": "Maximum passages to return.",
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "graph_traverse",
            "description": (
                "Traverse the case citation graph from a known case. Use when "
                "the question asks which cases cite or are cited by another "
                "case, or when relationships between cases matter. Requires a "
                "doc_id such as lexg-001. Uses Neo4j when available and a "
                "PostgreSQL citation index otherwise."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "doc_id": {
                        "type": "string",
                        "description": "Starting case document ID, e.g. lexg-001.",
                    },
                    "depth": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 3,
                        "description": "Maximum citation hops (default 1).",
                    },
                    "fan_out": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 25,
                        "description": "Maximum edges expanded per hop.",
                    },
                },
                "required": ["doc_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "citation_lookup",
            "description": (
                "Exact citation lookup by neutral citation, case number, "
                "doc_id, or case title. Use when the question contains an "
                "exact citation such as [2024] LEXG 01, SYC/ARB/01/2024, "
                "lexg-001, or a full case name."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "citation_string": {
                        "type": "string",
                        "description": (
                            "The citation, case number, doc ID, or case title "
                            "to resolve."
                        ),
                    }
                },
                "required": ["citation_string"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "global_search",
            "description": (
                "Thematic retrieval over GraphRAG community summaries. Use for "
                "global or aggregate questions about common grounds, recurring "
                "themes, overall patterns, or comparisons across multiple "
                "cases. Do not use for one case's holding, an exact citation, "
                "an exact phrase, or a single-passage lookup. Returns community "
                "summaries plus their exact source passages."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": (
                            "The thematic question or topic to compare across "
                            "the corpus."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 10,
                        "description": "Maximum community summaries to return.",
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
]

TOOL_NAMES = {spec["function"]["name"] for spec in TOOL_SPECS}


class ToolError(ValueError):
    """Raised when a tool call is malformed or cannot be executed."""


@dataclass
class ToolResult:
    tool: str
    arguments: dict[str, Any]
    status: str
    summary: str
    results: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    details: dict[str, Any] = field(default_factory=dict)
    duration_ms: int = 0
    ignored_arguments: list[str] = field(default_factory=list)

    def as_observation(
        self,
        max_text_chars: int = AGENT_OBSERVATION_CHARS,
        *,
        include_text: bool = True,
    ) -> dict:
        """Compact tool result passed back to the LLM planner.

        Set ``include_text=False`` to send only metadata (document IDs, offsets,
        scores, relationships) to a third-party planner.
        """

        results = [
            _truncate_result(item, max_text_chars, include_text=include_text)
            for item in self.results
        ]
        return {
            "tool": self.tool,
            "arguments": self.arguments,
            "status": self.status,
            "summary": self.summary,
            "count": len(self.results),
            "results": results,
            "error": self.error,
            "details": _truncate_details(
                self.details, max_text_chars, include_text=include_text
            ),
        }

    def as_trace(self, max_text_chars: int = 500) -> dict:
        """Result payload persisted for the decision trace and API response."""

        return {
            "tool": self.tool,
            "arguments": self.arguments,
            "status": self.status,
            "summary": self.summary,
            "count": len(self.results),
            "results": [_truncate_result(item, max_text_chars) for item in self.results],
            "error": self.error,
            "details": _truncate_details(self.details, max_text_chars),
            "ignored_arguments": self.ignored_arguments,
            "duration_ms": self.duration_ms,
        }


class ToolContext:
    """Shared dependencies for a single agent run."""

    def __init__(
        self,
        *,
        conn: Any | None = None,
        embedder: Any | None = None,
        graph_client: Any | None = None,
        default_limit: int = AGENT_MAX_RESULTS_PER_TOOL,
        max_results: int = AGENT_MAX_RESULTS_PER_TOOL,
    ) -> None:
        self.conn = conn
        self._owns_conn = False
        self.embedder = embedder
        self.graph_client = graph_client
        self._owns_graph = False
        self.default_limit = max(1, min(int(default_limit), 10))
        self.max_results = max(1, int(max_results))
        self.graph_checked = False
        self.graph_reachable = False
        self.graph_error: str | None = None

    def connection(self):
        if self.conn is None:
            self.conn = connect()
            self._owns_conn = True
        return self.conn

    def get_embedder(self):
        if self.embedder is None:
            self.embedder = get_embedding_model()
        return self.embedder

    def close(self) -> None:
        if self._owns_conn and self.conn is not None:
            self.conn.close()
            self.conn = None
        if self._owns_graph and self.graph_client is not None:
            with contextlib.suppress(Exception):
                self.graph_client.close()
            self.graph_client = None


def _int_argument(
    arguments: dict[str, Any], name: str, default: int, minimum: int, maximum: int
) -> int:
    value = arguments.get(name, default)
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ToolError(f"{name} must be an integer") from exc
    if parsed < minimum or parsed > maximum:
        raise ToolError(f"{name} must be between {minimum} and {maximum}")
    return parsed


def _string_argument(
    arguments: dict[str, Any], name: str, *, maximum: int = 500
) -> str:
    value = arguments.get(name)
    if not isinstance(value, str):
        raise ToolError(f"{name} is required and must be a string")
    value = value.strip()
    if not value:
        raise ToolError(f"{name} must not be empty")
    if len(value) > maximum:
        raise ToolError(f"{name} must be at most {maximum} characters")
    return value


def _unknown_arguments(
    arguments: dict[str, Any], allowed: set[str]
) -> list[str]:
    return sorted(key for key in arguments if key not in allowed)


def _normalize_passage(
    row: dict[str, Any],
    *,
    tool: str,
    rank: int,
    score: float,
    query: str,
    relation: str,
) -> dict[str, Any]:
    passage = dict(row)
    passage["chunk_id"] = int(passage["chunk_id"])
    passage["document_id"] = int(passage["document_id"])
    passage["ordinal"] = int(passage.get("ordinal") or 0)
    passage["char_start"] = int(passage["char_start"])
    passage["char_end"] = int(passage["char_end"])
    passage["score"] = float(score)
    passage["agent_score"] = float(score)
    passage["source_tool"] = tool
    passage["rank"] = rank
    passage["relation"] = relation
    passage["url"] = citation_url(passage, query)
    return passage


def _tool_vector_search(arguments: dict[str, Any], ctx: ToolContext) -> ToolResult:
    query = _string_argument(arguments, "query")
    limit = _int_argument(arguments, "limit", ctx.default_limit, 1, 10)
    rows = search_passages(
        query, limit=limit, conn=ctx.connection(), embedder=ctx.get_embedder()
    )
    results = [
        _normalize_passage(
            row,
            tool="vector_search",
            rank=rank,
            score=float(row.get("score") or 0.0),
            query=query,
            relation="semantic_similarity",
        )
        for rank, row in enumerate(rows, start=1)
    ]
    status = "ok" if results else "empty"
    summary = (
        f"vector_search returned {len(results)} passage(s) for {query!r}."
        if results
        else f"vector_search found no passages for {query!r}."
    )
    return ToolResult(
        tool="vector_search",
        arguments={"query": query, "limit": limit},
        status=status,
        summary=summary,
        results=results,
    )


def _tool_fulltext_search(
    arguments: dict[str, Any], ctx: ToolContext
) -> ToolResult:
    query = _string_argument(arguments, "query")
    limit = _int_argument(arguments, "limit", ctx.default_limit, 1, 10)
    rows = fulltext_search(query, limit=limit, conn=ctx.connection())
    count = len(rows)
    results = []
    for rank, row in enumerate(rows, start=1):
        rank_norm = 1.0 - ((rank - 1) / max(count, 1))
        # Keep keyword evidence below an exact citation match, but above weak
        # vector matches. Raw ts_rank is tiny and not comparable across tools.
        score = 0.55 + (0.35 * rank_norm)
        passage = _normalize_passage(
            row,
            tool="fulltext_search",
            rank=rank,
            score=score,
            query=query,
            relation="keyword_match",
        )
        passage["raw_score"] = float(row.get("score") or 0.0)
        results.append(passage)
    status = "ok" if results else "empty"
    summary = (
        f"fulltext_search returned {len(results)} passage(s) for {query!r}."
        if results
        else f"fulltext_search found no passages for {query!r}."
    )
    return ToolResult(
        tool="fulltext_search",
        arguments={"query": query, "limit": limit},
        status=status,
        summary=summary,
        results=results,
    )


def _tool_citation_lookup(
    arguments: dict[str, Any], ctx: ToolContext
) -> ToolResult:
    citation_string = _string_argument(
        arguments, "citation_string", maximum=300
    )
    evidence = lookup_citation_evidence(
        citation_string,
        conn=ctx.connection(),
        limit=ctx.max_results,
        passages_per_document=3,
    )
    documents = evidence["documents"]
    passages = evidence["passages"] + evidence["citing_passages"]

    results: list[dict[str, Any]] = []
    seen: set[int] = set()
    for rank, row in enumerate(passages, start=1):
        chunk_id = int(row["chunk_id"])
        if chunk_id in seen:
            continue
        seen.add(chunk_id)
        results.append(
            _normalize_passage(
                row,
                tool="citation_lookup",
                rank=rank,
                score=float(row.get("agent_score") or row.get("score") or 0.75),
                query=citation_string,
                relation=str(row.get("relation") or "target"),
            )
        )

    status = "ok" if results else "empty"
    if documents:
        summary = (
            f"citation_lookup matched {len(documents)} document(s) "
            f"({', '.join(str(doc['doc_id']) for doc in documents[:3])}) "
            f"and returned {len(results)} passage(s)."
        )
    else:
        summary = f"citation_lookup found no document for {citation_string!r}."
    return ToolResult(
        tool="citation_lookup",
        arguments={"citation_string": citation_string},
        status=status,
        summary=summary,
        results=results,
        details={
            "documents": [
                {
                    "doc_id": doc.get("doc_id"),
                    "title": doc.get("title"),
                    "neutral_citation": doc.get("neutral_citation"),
                    "case_number": doc.get("case_number"),
                    "match_type": doc.get("match_type"),
                    "match_quality": doc.get("match_quality"),
                }
                for doc in documents
            ],
            "resolved_query": evidence["query"],
        },
    )


def _fetch_document_by_pg_id(ctx: ToolContext, pg_id: int) -> dict[str, Any] | None:
    row = ctx.connection().execute(
        """
        SELECT
            d.id, d.doc_id, d.title, d.court, d.neutral_citation,
            d.case_number, d.decision_date, d.source_url, d.text,
            d.synthetic_notice, d.permission_status, d.attribution_text
        FROM documents d WHERE d.id = %s
        """,
        (pg_id,),
    ).fetchone()
    return dict(row) if row else None


def _fetch_chunk_by_id(ctx: ToolContext, chunk_id: int) -> dict[str, Any] | None:
    row = ctx.connection().execute(
        """
        SELECT
            c.id AS chunk_id, c.document_id, c.ordinal, c.char_start, c.char_end,
            c.text, d.doc_id, d.title, d.court, d.neutral_citation,
            d.decision_date, d.source_url, d.synthetic_notice,
            d.permission_status, d.attribution_text
        FROM chunks c JOIN documents d ON d.id = c.document_id
        WHERE c.id = %s
        """,
        (chunk_id,),
    ).fetchone()
    return dict(row) if row else None


def _normalize_neo4j_result(
    ctx: ToolContext,
    result: Any,
    *,
    doc_id: str,
    query: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    passages: list[dict[str, Any]] = []
    seen: set[int] = set()
    documents: dict[str, dict[str, Any]] = {}
    relationships: list[dict[str, Any]] = []

    for node in result.nodes:
        if node.label == "Provision":
            chunk = _fetch_chunk_by_id(ctx, int(node.pg_id))
            if chunk is None:
                continue
            if int(chunk["chunk_id"]) in seen:
                continue
            seen.add(int(chunk["chunk_id"]))
            passages.append(
                _normalize_passage(
                    chunk,
                    tool="graph_traverse",
                    rank=len(passages) + 1,
                    score=0.85,
                    query=query,
                    relation="graph_provision",
                )
            )
        elif node.label == "Case":
            document = _fetch_document_by_pg_id(ctx, int(node.pg_id))
            if document is None:
                continue
            documents[str(document["doc_id"])] = document
            for passage in select_document_passages(
                document, conn=ctx.connection(), limit=2, score=0.8
            ):
                if int(passage["chunk_id"]) in seen:
                    continue
                seen.add(int(passage["chunk_id"]))
                passages.append(
                    _normalize_passage(
                        passage,
                        tool="graph_traverse",
                        rank=len(passages) + 1,
                        score=0.8,
                        query=query,
                        relation="graph_case",
                    )
                )

    node_doc_ids = {
        int(node.pg_id): node.properties.get("doc_id") for node in result.nodes
    }
    for relationship in result.relationships:
        relationships.append(
            {
                "type": relationship.type,
                "source_label": relationship.source_label,
                "source_pg_id": relationship.source_pg_id,
                "source_doc_id": node_doc_ids.get(int(relationship.source_pg_id)),
                "target_label": relationship.target_label,
                "target_pg_id": relationship.target_pg_id,
                "target_doc_id": node_doc_ids.get(int(relationship.target_pg_id)),
                "evidence_chunk_id": relationship.evidence_chunk_id,
                "evidence_char_start": relationship.evidence_char_start,
                "evidence_char_end": relationship.evidence_char_end,
                "evidence_text": relationship.evidence_text,
            }
        )
        if relationship.evidence_chunk_id is not None:
            chunk = _fetch_chunk_by_id(ctx, int(relationship.evidence_chunk_id))
            if chunk is None or int(chunk["chunk_id"]) in seen:
                continue
            seen.add(int(chunk["chunk_id"]))
            passages.append(
                _normalize_passage(
                    chunk,
                    tool="graph_traverse",
                    rank=len(passages) + 1,
                    score=0.9,
                    query=query,
                    relation="graph_evidence",
                )
            )

    return passages, {
        "backend": "neo4j",
        "nodes": [
            {
                "label": node.label,
                "pg_table": node.pg_table,
                "pg_id": node.pg_id,
                "doc_id": node.properties.get("doc_id"),
                "title": node.properties.get("title"),
            }
            for node in result.nodes
        ],
        "relationships": relationships,
        "documents": list(documents.values()),
        "truncated": result.truncated,
        "depth": result.depth,
        "fan_out": result.fan_out,
    }


def _tool_global_search(
    arguments: dict[str, Any], ctx: ToolContext
) -> ToolResult:
    query = _string_argument(arguments, "query")
    limit = _int_argument(arguments, "limit", ctx.default_limit, 1, 10)
    search = search_community_summaries(
        query,
        conn=ctx.connection(),
        embedder=ctx.get_embedder(),
        limit=limit,
        passages_per_community=2,
        max_passages=ctx.max_results,
    )
    results: list[dict[str, Any]] = []
    for rank, passage in enumerate(search.get("passages") or [], start=1):
        similarity = max(
            0.0, min(1.0, float(passage.get("similarity") or 0.0))
        )
        # Calibrate cosine similarity into the same 0.55-0.95 band used by
        # keyword evidence. The raw cosine value is preserved as raw_score.
        calibrated = min(0.95, 0.55 + (0.4 * similarity))
        item = _normalize_passage(
            passage,
            tool="global_search",
            rank=rank,
            score=calibrated,
            query=query,
            relation="community_summary",
        )
        item["raw_score"] = similarity
        item["community_id"] = passage.get("community_id")
        item["summary_id"] = passage.get("summary_id")
        results.append(item)

    status = "ok" if results else "empty"
    if results:
        summary = (
            f"global_search matched {len(search.get('summaries') or [])} "
            f"community summarie(s) and returned {len(results)} exact source "
            f"passage(s) for {query!r}."
        )
    else:
        summary = str(search.get("message") or (
            f"global_search found no community summaries for {query!r}."
        ))
    return ToolResult(
        tool="global_search",
        arguments={"query": query, "limit": limit},
        status=status,
        summary=summary,
        results=results,
        details={
            "backend": "postgres_community_summaries",
            "status": search.get("status"),
            "message": search.get("message"),
            "latest_detection_run_id": search.get("latest_detection_run_id"),
            "communities": search.get("summaries") or [],
        },
    )


def _tool_graph_traverse(
    arguments: dict[str, Any], ctx: ToolContext
) -> ToolResult:
    doc_id = _string_argument(arguments, "doc_id", maximum=100)
    depth = _int_argument(arguments, "depth", 1, 1, 3)
    fan_out = _int_argument(arguments, "fan_out", 10, 1, 25)

    document = get_document(doc_id, conn=ctx.connection())
    if document is None:
        return ToolResult(
            tool="graph_traverse",
            arguments={"doc_id": doc_id, "depth": depth, "fan_out": fan_out},
            status="empty",
            summary=f"graph_traverse found no document with doc_id={doc_id!r}.",
        )

    fallback_reason: str | None = None
    results: list[dict[str, Any]] = []
    details: dict[str, Any] = {}

    # Prefer Neo4j when it is configured and reachable.
    if ctx.graph_client is None and not ctx.graph_checked:
        try:
            ctx.graph_client = GraphClient()
            ctx._owns_graph = True
        except Exception as exc:  # noqa: BLE001 - optional graph dependency
            ctx.graph_checked = True
            ctx.graph_error = f"neo4j client unavailable: {exc}"

    if ctx.graph_client is not None:
        if not ctx.graph_checked:
            ctx.graph_checked = True
            try:
                ctx.graph_reachable = bool(ctx.graph_client.is_reachable())
            except Exception as exc:  # noqa: BLE001 - reachability boundary
                ctx.graph_reachable = False
                ctx.graph_error = f"neo4j reachability check failed: {exc}"
        if ctx.graph_reachable:
            try:
                traversal = ctx.graph_client.traverse_from_case(
                    int(document["id"]), depth=depth, fan_out=fan_out
                )
                results, details = _normalize_neo4j_result(
                    ctx, traversal, doc_id=doc_id, query=doc_id
                )
                if not results or not details.get("relationships"):
                    fallback_reason = "neo4j_returned_no_citation_relationships"
                    results = []
                    details = {}
            except Exception as exc:  # noqa: BLE001 - tool boundary
                fallback_reason = f"neo4j_traversal_failed: {exc}"
                results = []
                details = {}
        else:
            fallback_reason = "neo4j_unreachable"
    else:
        fallback_reason = ctx.graph_error or "neo4j_unavailable"

    if not results:
        fallback = traverse_citation_graph(
            doc_id, depth=depth, conn=ctx.connection(), fan_out=fan_out
        )
        results = [
            _normalize_passage(
                passage,
                tool="graph_traverse",
                rank=rank,
                score=float(passage.get("agent_score") or 0.8),
                query=doc_id,
                relation=str(passage.get("relation") or "related"),
            )
            for rank, passage in enumerate(fallback["passages"], start=1)
        ]
        details = {
            "backend": fallback["backend"],
            "nodes": fallback["nodes"],
            "relationships": fallback["relationships"],
            "truncated": fallback["truncated"],
            "depth": fallback["depth"],
            "fan_out": fallback["fan_out"],
            "fallback_reason": fallback_reason,
        }

    status = "ok" if results else "empty"
    backend = details.get("backend", "unknown")
    relation_count = len(details.get("relationships") or [])
    if results:
        summary = (
            f"graph_traverse from {doc_id} ({backend}) found "
            f"{relation_count} relationship(s) and {len(results)} passage(s)."
        )
    else:
        summary = (
            f"graph_traverse from {doc_id} found no related cases or passages "
            f"(backend {backend})."
        )
    return ToolResult(
        tool="graph_traverse",
        arguments={"doc_id": doc_id, "depth": depth, "fan_out": fan_out},
        status=status,
        summary=summary,
        results=results,
        details=details,
    )


def execute_tool(
    name: str,
    arguments: dict[str, Any] | None,
    *,
    ctx: ToolContext | None = None,
) -> ToolResult:
    """Validate and execute one tool call.

    Failures are returned as an ``error`` ToolResult instead of raising so the
    agent can observe the failure and continue with another tool.
    """

    arguments = arguments or {}
    if not isinstance(arguments, dict):
        return ToolResult(
            tool=str(name),
            arguments={},
            status="error",
            summary="Tool arguments must be a JSON object.",
            error="invalid_arguments",
        )
    if name not in TOOL_NAMES:
        return ToolResult(
            tool=str(name),
            arguments=arguments,
            status="error",
            summary=f"Unknown tool {name!r}. Available tools: {sorted(TOOL_NAMES)}.",
            error="unknown_tool",
        )

    owns_ctx = ctx is None
    ctx = ctx or ToolContext()
    started = time.perf_counter()
    try:
        if name == "vector_search":
            result = _tool_vector_search(arguments, ctx)
            allowed = {"query", "limit"}
        elif name == "fulltext_search":
            result = _tool_fulltext_search(arguments, ctx)
            allowed = {"query", "limit"}
        elif name == "citation_lookup":
            result = _tool_citation_lookup(arguments, ctx)
            allowed = {"citation_string"}
        elif name == "global_search":
            result = _tool_global_search(arguments, ctx)
            allowed = {"query", "limit"}
        elif name == "graph_traverse":
            result = _tool_graph_traverse(arguments, ctx)
            allowed = {"doc_id", "depth", "fan_out"}
        else:  # pragma: no cover - TOOL_NAMES guards this branch
            result = ToolResult(
                tool=str(name),
                arguments=arguments,
                status="error",
                summary=f"Unknown tool {name!r}.",
                error="unknown_tool",
            )
            allowed = set()
        result.ignored_arguments = _unknown_arguments(arguments, allowed)
        return result
    except ToolError as exc:
        return ToolResult(
            tool=str(name),
            arguments=arguments,
            status="error",
            summary=f"{name} rejected the call: {exc}",
            error=str(exc),
        )
    except Exception as exc:  # noqa: BLE001 - tool boundary, observed by agent
        return ToolResult(
            tool=str(name),
            arguments=arguments,
            status="error",
            summary=f"{name} failed: {exc}",
            error=str(exc),
        )
    finally:
        if owns_ctx:
            ctx.close()
        if "result" in locals():
            result.duration_ms = int((time.perf_counter() - started) * 1000)


def _truncate_result(
    item: dict[str, Any],
    max_text_chars: int,
    *,
    include_text: bool = True,
) -> dict[str, Any]:
    result = dict(item)
    text = result.get("text")
    if isinstance(text, str):
        if not include_text:
            result.pop("text", None)
            result["text_omitted"] = True
            return result
        if len(text) > max_text_chars:
            result["text"] = text[: max(0, max_text_chars - 1)] + "…"
            result["text_truncated"] = True
        else:
            result["text_truncated"] = False
    return result


_PASSAGE_TEXT_DETAIL_KEYS = {"text", "evidence_text"}


def _truncate_details(
    details: dict[str, Any],
    max_text_chars: int,
    *,
    include_text: bool = True,
) -> dict[str, Any]:
    """Bound free text inside nested tool details before logging or LLM use.

    When ``include_text`` is false, passage-bearing detail fields are removed so
    a metadata-only planner configuration does not leak snippets through graph
    relationship evidence.
    """

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            if len(value) > max_text_chars:
                return value[: max(0, max_text_chars - 1)] + "…"
            return value
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, dict):
            return {
                key: walk(item)
                for key, item in value.items()
                if include_text or key not in _PASSAGE_TEXT_DETAIL_KEYS
            }
        return value

    return walk(details)
