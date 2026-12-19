from __future__ import annotations

import base64
import contextlib
import secrets
from pathlib import Path

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.agent import AgentRunner, get_agent_trace
from app.agent_log import list_recent_runs
from app.agent_planner import PlannerError, build_planner, planner_status
from app.answer import AnswerEngine
from app.config import (
    AGENT_MAX_STEPS,
    ANSWER_MAX_CITATIONS,
    ANSWER_MIN_PASSAGES,
    ANSWER_MIN_SUPPORT_SCORE,
    APP_BASIC_AUTH_PASSWORD,
    APP_BASIC_AUTH_USER,
    EMBEDDING_DIM,
    EMBEDDING_MODEL,
    SYNTHETIC_NOTICE,
)
from app.db import connection
from app.graph import GraphClient, GraphUnavailable
from app.graph_reconcile import reconcile
from app.graphrag.reconcile import reconcile_graphrag
from app.graphrag.schemas import (
    COMPLIANCE_ENTITY_TYPES,
    COMPLIANCE_RELATIONSHIP_TYPES,
)
from app.highlight import highlight_segments, query_terms
from app.hybrid_search import hybrid_search
from app.search import (
    get_chunks,
    get_document,
    list_documents,
    search_passages,
)

APP_DIR = Path(__file__).resolve().parent

LEGACY_CITATION_LABELS: tuple[str, ...] = ("Case", "Chunk", "Provision")
CITATION_GRAPH_LABELS: tuple[str, ...] = (
    COMPLIANCE_ENTITY_TYPES + LEGACY_CITATION_LABELS
)
GRAPH_ENTITY_COLORS: dict[str, str] = {
    "Circular": "#1f77b4",
    "Notification": "#ff7f0e",
    "Section": "#2ca02c",
    "HSN": "#d62728",
    "Rule": "#9467bd",
}
GRAPH_EDGE_COLORS: dict[str, str] = {
    "AMENDS": "#8c564b",
    "SUPERSEDES": "#e377c2",
    "APPLIES_TO_HSN": "#bcbd22",
    "CITES": "#17becf",
    "EFFECTIVE_FROM": "#aec7e8",
}
CITATION_GRAPH_LEGEND: dict[str, str] = {
    **GRAPH_ENTITY_COLORS,
    **GRAPH_EDGE_COLORS,
}

app = FastAPI(
    title="LexGraph",
    description="Source-linked passage search over a synthetic legal corpus.",
    version="0.1.0",
)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")

templates = Jinja2Templates(directory=APP_DIR / "templates")
templates.env.globals["synthetic_notice"] = SYNTHETIC_NOTICE
templates.env.globals["disclaimer"] = (
    "Research aid. Verify against the official record."
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    if (
        APP_BASIC_AUTH_USER
        and APP_BASIC_AUTH_PASSWORD
        and request.url.path != "/health"
        and not _basic_auth_ok(request)
    ):
        return JSONResponse(
            {"detail": "Authentication required"},
            status_code=401,
            headers={
                "WWW-Authenticate": 'Basic realm="LexGraph"',
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
            },
        )
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def _basic_auth_ok(request: Request) -> bool:
    header = request.headers.get("authorization", "")
    if header[:6].lower() != "basic ":
        return False
    try:
        decoded = base64.b64decode(header[6:].strip()).decode("utf-8")
    except Exception:  # noqa: BLE001 - malformed credentials boundary
        return False
    user, sep, password = decoded.partition(":")
    if not sep:
        return False
    # Constant-time comparison on both fields.
    user_ok = secrets.compare_digest(user, APP_BASIC_AUTH_USER)
    password_ok = secrets.compare_digest(password, APP_BASIC_AUTH_PASSWORD)
    return user_ok and password_ok

EXAMPLE_QUERY = "Does an arbitration clause survive termination of the contract?"


def _document_url(result: dict, query: str) -> str:
    from urllib.parse import urlencode

    params = urlencode({"chunk": result["chunk_id"], "q": query})
    return f"/documents/{result['doc_id']}?{params}"


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "search.html",
        {
            "query": "",
            "searched": False,
            "results": [],
            "error": None,
            "example_query": EXAMPLE_QUERY,
        },
    )


@app.get("/chat", response_class=HTMLResponse)
def chat_page(request: Request) -> HTMLResponse:
    """Render the chat UI; answers are fetched client-side from /api/agent."""

    return templates.TemplateResponse(
        request,
        "chat.html",
        {
            "example_query": EXAMPLE_QUERY,
            "max_steps": AGENT_MAX_STEPS,
            "planner_status": planner_status(),
        },
    )


@app.get("/search", response_class=HTMLResponse)
def search_page(
    request: Request,
    q: str = Query(default="", max_length=500),
    limit: int = Query(default=10, ge=1, le=50),
) -> HTMLResponse:
    query = q.strip()
    context = {
        "query": query,
        "searched": bool(query),
        "results": [],
        "error": None,
        "example_query": EXAMPLE_QUERY,
    }
    if not query:
        return templates.TemplateResponse(request, "search.html", context)

    try:
        results = search_passages(query, limit=limit)
    except Exception as exc:  # noqa: BLE001 - rendered as a plain error state
        context["error"] = f"Search failed: {exc}"
        return templates.TemplateResponse(
            request, "search.html", context, status_code=500
        )

    terms = query_terms(query)
    for result in results:
        result["segments"] = highlight_segments(result["text"], terms)
        result["url"] = _document_url(result, query)

    context["results"] = results
    return templates.TemplateResponse(request, "search.html", context)


def _close_planner(planner) -> None:
    close = getattr(planner, "close", None)
    if callable(close):
        with contextlib.suppress(Exception):
            close()


def _agent_page_context(request: Request, **overrides) -> dict:
    context = {
        "query": "",
        "run": None,
        "error": None,
        "max_steps": AGENT_MAX_STEPS,
        "recent_runs": [],
        "example_query": "What did the court hold in [2024] LEXG 01?",
        "planner_status": planner_status(),
    }
    context.update(overrides)
    try:
        context["recent_runs"] = list_recent_runs(limit=10)
    except Exception:  # noqa: BLE001 - page can render without history
        context["recent_runs"] = []
    return context


@app.get("/agent", response_class=HTMLResponse)
def agent_page(
    request: Request,
    q: str = Query(default="", max_length=500),
    question_id: str | None = Query(default=None, max_length=120),
    max_steps: int = Query(default=AGENT_MAX_STEPS, ge=1, le=4),
) -> HTMLResponse:
    query = q.strip()
    if not query:
        return templates.TemplateResponse(
            request, "agent.html", _agent_page_context(request, max_steps=max_steps)
        )

    planner = None
    try:
        planner = build_planner()
        runner = AgentRunner(planner=planner, max_steps=max_steps)
        run = runner.run(query, question_id=question_id, max_steps=max_steps)
        return templates.TemplateResponse(
            request,
            "agent.html",
            _agent_page_context(
                request,
                query=query,
                run=run.to_payload(),
                max_steps=max_steps,
            ),
        )
    except Exception as exc:  # noqa: BLE001 - rendered as a plain error state
        return templates.TemplateResponse(
            request,
            "agent.html",
            _agent_page_context(
                request,
                query=query,
                max_steps=max_steps,
                error=f"Agent run failed: {exc}",
            ),
            status_code=500,
        )
    finally:
        if planner is not None:
            _close_planner(planner)


@app.get("/api/agent")
def api_agent(
    q: str = Query(min_length=1, max_length=500),
    question_id: str | None = Query(default=None, max_length=120),
    max_steps: int = Query(default=AGENT_MAX_STEPS, ge=1, le=4),
    planner: str | None = Query(default=None, max_length=20),
) -> JSONResponse:
    """Run the agentic retrieval loop and return the decision trace.

    The response always states whether a real LLM planner ran. Without a
    configured ``GROQ_API_KEY`` the deterministic heuristic planner is used and
    ``planner.llm_used`` is false.
    """

    query = q.strip()
    if not query:
        return JSONResponse({"detail": "question must not be empty"}, status_code=400)

    selected_planner = None
    try:
        selected_planner = build_planner(planner)
        run = AgentRunner(planner=selected_planner, max_steps=max_steps).run(
            query, question_id=question_id, max_steps=max_steps
        )
    except PlannerError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=503)
    except Exception as exc:  # noqa: BLE001 - API boundary
        return JSONResponse(
            {"detail": f"agent run failed: {exc}"}, status_code=500
        )
    finally:
        if selected_planner is not None:
            _close_planner(selected_planner)

    return JSONResponse(content=_jsonable(run.to_payload()))


@app.get("/api/agent/runs")
def api_agent_runs(
    limit: int = Query(default=20, ge=1, le=100),
) -> list[dict]:
    return [_jsonable(run) for run in list_recent_runs(limit=limit)]


@app.get("/api/agent/runs/{run_id}")
def api_agent_trace(run_id: int) -> JSONResponse:
    trace = get_agent_trace(run_id)
    if trace is None:
        return JSONResponse(
            {"detail": f"agent run {run_id} not found"}, status_code=404
        )
    return JSONResponse(content=_jsonable(trace))


@app.get("/documents", response_class=HTMLResponse)
def documents_page(request: Request) -> HTMLResponse:
    try:
        documents = list_documents()
        error = None
    except Exception as exc:  # noqa: BLE001 - rendered as a plain error state
        documents = []
        error = f"Could not load documents: {exc}"

    return templates.TemplateResponse(
        request,
        "documents.html",
        {"documents": documents, "error": error},
    )


@app.get("/documents/{doc_id}", response_class=HTMLResponse)
def document_page(
    request: Request,
    doc_id: str,
    chunk: int | None = Query(default=None, ge=1),
    q: str = Query(default="", max_length=500),
) -> HTMLResponse:
    try:
        document = get_document(doc_id)
        if document is None:
            return templates.TemplateResponse(
                request,
                "error.html",
                {
                    "heading": "Document not found",
                    "message": f"No document with doc_id={doc_id!r} is in the corpus.",
                },
                status_code=404,
            )
        chunks = get_chunks(document["id"])
    except Exception as exc:  # noqa: BLE001 - rendered as a plain error state
        return templates.TemplateResponse(
            request,
            "error.html",
            {
                "heading": "Document unavailable",
                "message": f"Could not load the document: {exc}",
            },
            status_code=500,
        )

    query = q.strip()
    terms = query_terms(query)
    selected = next(
        (item for item in chunks if chunk is not None and item["id"] == chunk),
        None,
    )

    text = document["text"]
    if selected is not None:
        before = text[: selected["char_start"]]
        passage = text[selected["char_start"] : selected["char_end"]]
        after = text[selected["char_end"] :]
        body = {
            "before": before,
            "passage": highlight_segments(passage, terms),
            "after": after,
            "selected": selected,
        }
    else:
        body = {
            "before": "",
            "passage": highlight_segments(text, terms),
            "after": "",
            "selected": None,
        }

    return templates.TemplateResponse(
        request,
        "document.html",
        {
            "document": document,
            "chunks": chunks,
            "body": body,
            "query": query,
        },
    )


@app.get("/health")
def health() -> JSONResponse:
    try:
        with connection() as conn:
            conn.execute("SELECT 1")
    except Exception as exc:  # noqa: BLE001 - health endpoint reports failure
        return JSONResponse(
            {
                "status": "error",
                "database": "unavailable",
                "detail": str(exc),
            },
            status_code=503,
        )

    return JSONResponse(
        {
            "status": "ok",
            "database": "ok",
            "embedding_model": EMBEDDING_MODEL,
            "embedding_dim": EMBEDDING_DIM,
            "agent_planner": planner_status(),
        }
    )


@app.get("/api/documents")
def api_documents() -> list[dict]:
    return list_documents()


@app.get("/api/documents/{doc_id}")
def api_document(doc_id: str) -> JSONResponse:
    document = get_document(doc_id)
    if document is None:
        return JSONResponse(
            {"detail": f"document {doc_id!r} not found"}, status_code=404
        )
    document["chunks"] = get_chunks(document["id"])
    return JSONResponse(content=_jsonable(document))


@app.get("/api/search")
def api_search(
    q: str = Query(min_length=1, max_length=500),
    limit: int = Query(default=10, ge=1, le=50),
) -> list[dict]:
    query = q.strip()
    if not query:
        return []
    results = search_passages(query, limit=limit)
    return [_jsonable(result) for result in results]


@app.get("/api/search/hybrid")
def api_hybrid_search(
    q: str = Query(min_length=1, max_length=500),
    limit: int = Query(default=10, ge=1, le=50),
    fts_weight: float = Query(default=0.3, ge=0.0, le=1.0),
    vector_weight: float = Query(default=0.7, ge=0.0, le=1.0),
) -> list[dict]:
    results = hybrid_search(
        q, limit=limit, fts_weight=fts_weight, vector_weight=vector_weight
    )
    return [_jsonable(result) for result in results]


@app.get("/api/answer")
def api_answer(
    q: str = Query(min_length=1, max_length=500),
    limit: int = Query(default=5, ge=1, le=20),
) -> JSONResponse:
    """Draft a concise research answer from retrieved passages.

    Every factual claim is backed by a citation that resolves to a stored
    document and chunk with exact character offsets. The engine is extractive
    and local; it never calls an external model and never sends corpus text
    outside the application.
    """

    query = q.strip()
    engine = AnswerEngine(
        min_support_score=ANSWER_MIN_SUPPORT_SCORE,
        min_passages=ANSWER_MIN_PASSAGES,
        max_citations=ANSWER_MAX_CITATIONS,
    )
    results = search_passages(query, limit=limit)
    draft = engine.draft(query, results)

    citation_errors = engine.validate_citations(draft.citations)

    payload = {
        "query": query,
        "answer": draft.answer,
        "abstained": draft.abstained,
        "reason": draft.reason,
        "citations": [
            {
                "chunk_id": c.chunk_id,
                "document_id": c.document_id,
                "doc_id": c.doc_id,
                "ordinal": c.ordinal,
                "char_start": c.char_start,
                "char_end": c.char_end,
                "text": c.text,
                "url": c.url,
                "score": c.score,
            }
            for c in draft.citations
        ],
        "citation_validation_errors": citation_errors,
        "supporting_passages": draft.passages,
        "synthetic_notice": SYNTHETIC_NOTICE,
        "disclaimer": "Research aid. Verify against the official record.",
    }
    return JSONResponse(content=payload)


def _graphrag_status() -> dict:
    """Report GraphRAG counts without inventing measurements.

    Numeric fields stay at 0 and a status/note string says what has actually
    run. This is the same honesty pattern as the rest of the project.
    """

    payload: dict = {
        "status": "NOT MEASURED",
        "note": "Extraction has not run.",
        "entities": 0,
        "canonical_entities": 0,
        "aliases": 0,
        "relationships": 0,
        "communities": 0,
        "latest_detection_run": None,
        "community_structure": "NOT MEASURED",
        "summary_status_counts": {},
    }
    try:
        with connection() as conn:
            entities = int(
                conn.execute(
                    "SELECT count(*) AS c FROM graphrag_entities"
                ).fetchone()["c"]
            )
            aliases = int(
                conn.execute(
                    "SELECT count(*) AS c FROM graphrag_entity_aliases "
                    "WHERE match_type <> 'canonical'"
                ).fetchone()["c"]
            )
            canonical = int(
                conn.execute(
                    """
                    SELECT count(*) AS c FROM graphrag_entities
                    WHERE COALESCE(canonical_entity_id, id) = id
                    """
                ).fetchone()["c"]
            )
            relationships = int(
                conn.execute(
                    "SELECT count(*) AS c FROM graphrag_relationships"
                ).fetchone()["c"]
            )
            communities = int(
                conn.execute(
                    """
                    SELECT count(DISTINCT community_id) AS c
                    FROM graphrag_entities
                    WHERE community_id IS NOT NULL
                    """
                ).fetchone()["c"]
            )
            payload.update(
                {
                    "entities": entities,
                    "canonical_entities": canonical,
                    "aliases": aliases,
                    "relationships": relationships,
                    "communities": communities,
                }
            )
            if entities == 0:
                payload["note"] = (
                    "NOT MEASURED — no GraphRAG entities exist. Run "
                    "`python -m app.graphrag.extract` first."
                )
                return payload

            latest = conn.execute(
                """
                SELECT id, algorithm, community_count, modularity, trivial,
                       note, created_at
                FROM graphrag_community_runs
                ORDER BY id DESC LIMIT 1
                """
            ).fetchone()
            if latest is None:
                payload["status"] = "extraction_measured"
                payload["note"] = (
                    "Entity extraction was measured; community detection has "
                    "not run."
                )
                payload["community_structure"] = "NOT MEASURED"
                return payload

            latest_id = int(latest["id"])
            summary_counts = {
                str(row["status"]): int(row["c"])
                for row in conn.execute(
                    """
                    SELECT status, count(*) AS c
                    FROM graphrag_community_summaries
                    WHERE detection_run_id = %s
                    GROUP BY status
                    """,
                    (latest_id,),
                ).fetchall()
            }
            payload["status"] = "measured"
            payload["latest_detection_run"] = {
                "id": latest_id,
                "algorithm": latest["algorithm"],
                "community_count": int(latest["community_count"]),
                "modularity": latest["modularity"],
                "trivial": bool(latest["trivial"]),
                "note": latest["note"],
                "created_at": (
                    latest["created_at"].isoformat()
                    if hasattr(latest["created_at"], "isoformat")
                    else latest["created_at"]
                ),
            }
            payload["community_structure"] = (
                "TRIVIAL" if latest["trivial"] else "MEASURED"
            )
            payload["summary_status_counts"] = summary_counts
            payload["note"] = str(
                latest["note"] or "Community structure was measured."
            )
    except Exception as exc:  # noqa: BLE001 - status boundary
        payload["error"] = f"GraphRAG status unavailable: {exc}"
    return payload


@app.get("/api/graph/status")
def api_graph_status() -> JSONResponse:
    """Report Neo4j reachability and graph counts."""

    client = GraphClient()
    try:
        reachable = client.is_reachable()
    except Exception:  # noqa: BLE001 - graph status boundary
        reachable = False

    payload = {
        "neo4j_reachable": reachable,
        "graphrag": _graphrag_status(),
        "synthetic_notice": SYNTHETIC_NOTICE,
        "disclaimer": "Research aid. Verify against the official record.",
    }
    if reachable:
        try:
            payload["node_count"] = client.node_count()
            payload["relationship_count"] = client.relationship_count()
            payload["graphrag"]["neo4j_entities"] = (
                client.graphrag_entity_count()
            )
            payload["graphrag"]["neo4j_relationships"] = (
                client.graphrag_relationship_count()
            )
            payload["graphrag"]["neo4j_communities"] = (
                client.graphrag_community_count()
            )
        except Exception:  # noqa: BLE001 - graph status boundary
            payload["graph_error"] = "graph query failed"
    client.close()
    return JSONResponse(content=payload, status_code=200 if reachable else 503)


@app.get("/api/graph/traverse/{doc_id}")
def api_graph_traverse(
    doc_id: str,
    depth: int = 2,
    fan_out: int = 10,
) -> JSONResponse:
    """Bounded graph traversal from a case, traceable to source passages.

    Returns nodes and relationships with PostgreSQL IDs and supporting
    evidence spans so each graph result can be traced back to its exact
    source passage in PostgreSQL.
    """

    document = get_document(doc_id)
    if document is None:
        return JSONResponse(
            {"detail": f"document {doc_id!r} not found"}, status_code=404
        )

    client = GraphClient()
    if not client.is_reachable():
        client.close()
        return JSONResponse(
            {
                "detail": "Neo4j graph service unavailable",
                "synthetic_notice": SYNTHETIC_NOTICE,
            },
            status_code=503,
        )

    try:
        result = client.traverse_from_case(
            document["id"], depth=depth, fan_out=fan_out
        )
    except Exception as exc:  # noqa: BLE001 - graph traversal boundary
        client.close()
        return JSONResponse(
            {
                "detail": f"graph traversal failed: {exc}",
                "synthetic_notice": SYNTHETIC_NOTICE,
            },
            status_code=500,
        )

    client.close()
    return JSONResponse(
        content={
            "doc_id": doc_id,
            "depth": result.depth,
            "fan_out": result.fan_out,
            "truncated": result.truncated,
            "nodes": [
                {
                    "label": n.label,
                    "pg_table": n.pg_table,
                    "pg_id": n.pg_id,
                    "properties": n.properties,
                }
                for n in result.nodes
            ],
            "relationships": [
                {
                    "type": r.type,
                    "source_label": r.source_label,
                    "source_pg_id": r.source_pg_id,
                    "target_label": r.target_label,
                    "target_pg_id": r.target_pg_id,
                    "evidence_chunk_id": r.evidence_chunk_id,
                    "evidence_char_start": r.evidence_char_start,
                    "evidence_char_end": r.evidence_char_end,
                    "evidence_text": r.evidence_text,
                    "properties": r.properties,
                }
                for r in result.relationships
            ],
            "synthetic_notice": SYNTHETIC_NOTICE,
            "disclaimer": "Research aid. Verify against the official record.",
        }
    )


@app.post("/api/graph/reconcile")
def api_graph_reconcile(
    auto_remediate: bool = False,
) -> JSONResponse:
    """Reconcile Neo4j graph projection with PostgreSQL source of truth.

    Reports missing, orphaned, and stale graph nodes relative to PostgreSQL.
    When auto_remediate is true, missing documents are re-projected
    idempotently.
    """

    client = GraphClient()
    try:
        report = reconcile(client, auto_remediate=auto_remediate)
    except GraphUnavailable as exc:
        client.close()
        return JSONResponse(
            {
                "detail": f"Neo4j graph service unavailable: {exc}",
                "synthetic_notice": SYNTHETIC_NOTICE,
            },
            status_code=503,
        )
    except Exception as exc:  # noqa: BLE001 - graph reconcile boundary
        client.close()
        return JSONResponse(
            {
                "detail": f"graph reconciliation failed: {exc}",
                "synthetic_notice": SYNTHETIC_NOTICE,
            },
            status_code=500,
        )
    client.close()

    return JSONResponse(
        content={
            "documents_in_postgres": report.documents_in_postgres,
            "cases_in_neo4j": report.cases_in_neo4j,
            "missing_in_neo4j": report.missing_in_neo4j,
            "orphaned_in_neo4j": report.orphaned_in_neo4j,
            "stale_in_neo4j": report.stale_in_neo4j,
            "actions_taken": report.actions_taken,
            "errors": report.errors,
            "is_consistent": report.is_consistent,
            "auto_remediate": auto_remediate,
            "synthetic_notice": SYNTHETIC_NOTICE,
            "disclaimer": "Research aid. Verify against the official record.",
        }
    )


@app.post("/api/graph/graphrag/reconcile")
def api_graphrag_reconcile(auto_remediate: bool = False) -> JSONResponse:
    """Reconcile the resolved GraphRAG projection with PostgreSQL.

    This is separate from the citation-graph reconcile endpoint. GraphRAG
    nodes use ``:Entity``/``:Concept`` labels and ``:RELATES_TO`` edges, so a
    reconcile here never touches the citation projection.
    """

    client = GraphClient()
    try:
        report = reconcile_graphrag(client, auto_remediate=auto_remediate)
    except GraphUnavailable as exc:
        return JSONResponse(
            {
                "detail": f"Neo4j graph service unavailable: {exc}",
                "synthetic_notice": SYNTHETIC_NOTICE,
            },
            status_code=503,
        )
    except Exception as exc:  # noqa: BLE001 - graph reconcile boundary
        return JSONResponse(
            {
                "detail": f"GraphRAG reconciliation failed: {exc}",
                "synthetic_notice": SYNTHETIC_NOTICE,
            },
            status_code=500,
        )
    finally:
        client.close()

    return JSONResponse(
        content={
            "entities_in_postgres": report.entities_in_postgres,
            "relationships_in_postgres": report.relationships_in_postgres,
            "entities_in_neo4j": report.entities_in_neo4j,
            "relationships_in_neo4j": report.relationships_in_neo4j,
            "missing_entities": report.missing_entities,
            "orphaned_entities": report.orphaned_entities,
            "missing_relationships": report.missing_relationships,
            "orphaned_relationships": report.orphaned_relationships,
            "actions_taken": report.actions_taken,
            "errors": report.errors,
            "is_consistent": report.is_consistent,
            "resolution_ran": report.resolution_ran,
            "auto_remediate": auto_remediate,
            "synthetic_notice": SYNTHETIC_NOTICE,
            "disclaimer": "Research aid. Verify against the official record.",
        }
    )


    return JSONResponse(
        content={
            "entities_in_postgres": report.entities_in_postgres,
            "relationships_in_postgres": report.relationships_in_postgres,
            "entities_in_neo4j": report.entities_in_neo4j,
            "relationships_in_neo4j": report.relationships_in_neo4j,
            "missing_entities": report.missing_entities,
            "orphaned_entities": report.orphaned_entities,
            "missing_relationships": report.missing_relationships,
            "orphaned_relationships": report.orphaned_relationships,
            "actions_taken": report.actions_taken,
            "errors": report.errors,
            "is_consistent": report.is_consistent,
            "resolution_ran": report.resolution_ran,
            "auto_remediate": auto_remediate,
            "synthetic_notice": SYNTHETIC_NOTICE,
            "disclaimer": "Research aid. Verify against the official record.",
        }
    )


@app.get("/graph", response_class=HTMLResponse)
def graph_page(request: Request) -> HTMLResponse:
    """Graph visualization page with three views: citation, entity, community."""

    return templates.TemplateResponse(
        request,
        "graph.html",
        {
            "planner_status": planner_status(),
            "example_query": EXAMPLE_QUERY,
        },
    )


@app.get("/api/graph/full")
def api_graph_full(
    view: str = Query(default="citation", pattern="^(citation|entity|community)$"),
    limit: int = Query(default=500, ge=1, le=1000),
    types: str | None = Query(default=None, max_length=200),
    community: int | None = Query(default=None, ge=0),
    doc: str | None = Query(default=None, max_length=100),
) -> JSONResponse:
    """Return a bounded subgraph for visualization.

    Views:
    - citation: compliance/citation nodes + typed compliance and CITES edges (bounded depth 2, fan-out 10)
    - entity: Entity/Concept nodes + RELATES_TO edges
    - community: Entity nodes colored by community_id; community summaries from PostgreSQL

    Hard server-side cap of 500 nodes. If exceeded, returns top-500-by-degree with
    "truncated": true and a "suggest" object listing available filter dimensions.
    """

    client = GraphClient()
    try:
        reachable = client.is_reachable()
    except Exception:  # noqa: BLE001 - reachability boundary
        reachable = False

    if not reachable:
        client.close()
        return JSONResponse(
            content={
                "view": view,
                "degraded": True,
                "truncated": False,
                "node_count": 0,
                "edge_count": 0,
                "nodes": [],
                "edges": [],
                "legend": {},
                "warnings": ["graph unavailable"],
                "synthetic_notice": SYNTHETIC_NOTICE,
                "disclaimer": "Research aid. Verify against the official record.",
            },
            status_code=200,
        )

    try:
        if view == "citation":
            payload = _build_citation_graph(client, limit, types, doc)
        elif view == "entity":
            payload = _build_entity_graph(client, limit, types)
        else:  # community
            payload = _build_community_graph(client, limit, community)

        client.close()
        return JSONResponse(
            content={
                "view": view,
                "degraded": False,
                "truncated": payload.get("truncated", False),
                "node_count": payload.get("node_count", 0),
                "edge_count": payload.get("edge_count", 0),
                "nodes": payload.get("nodes", []),
                "edges": payload.get("edges", []),
                "legend": payload.get("legend", {}),
                "warnings": payload.get("warnings", []),
                "suggest": payload.get("suggest"),
                "synthetic_notice": SYNTHETIC_NOTICE,
                "disclaimer": "Research aid. Verify against the official record.",
            }
        )
    except Exception as exc:  # noqa: BLE001 - graph full boundary
        client.close()
        return JSONResponse(
            content={
                "view": view,
                "degraded": True,
                "truncated": False,
                "node_count": 0,
                "edge_count": 0,
                "nodes": [],
                "edges": [],
                "legend": {},
                "warnings": [f"graph query failed: {exc}"],
                "synthetic_notice": SYNTHETIC_NOTICE,
                "disclaimer": "Research aid. Verify against the official record.",
            },
            status_code=200,
        )


def _build_citation_graph(
    client: GraphClient,
    limit: int,
    types: str | None,
    doc: str | None,
) -> dict:
    """Build citation/compliance graph (legacy labels + compliance types)."""

    type_filter = set(types.split(",")) if types else set(CITATION_GRAPH_LABELS)
    allowed_labels = sorted(type_filter & set(CITATION_GRAPH_LABELS))
    doc_filter = doc.strip() if doc else None

    with client.session() as session:
        # Build query dynamically based on filters
        where_clauses = []
        params = {"limit": limit}

        label_conditions: list[str] = []
        if allowed_labels:
            label_conditions.append(
                "("
                + " OR ".join(f"n:{label}" for label in allowed_labels)
                + ")"
            )
        compliance_labels = [
            label
            for label in allowed_labels
            if label in COMPLIANCE_ENTITY_TYPES
        ]
        if compliance_labels:
            # GraphRAG projection keeps :Entity/:Concept labels and stores the
            # domain type in entity_type; match that property as well as any
            # explicit compliance labels.
            label_conditions.append(
                "(n.entity_type IN $compliance_entity_types)"
            )
            params["compliance_entity_types"] = compliance_labels
        where_clauses.append(
            "(" + " OR ".join(label_conditions) + ")"
            if label_conditions
            else "false"
        )

        if doc_filter:
            where_clauses.append(
                "(n.doc_id = $doc_filter OR "
                "(n)-[:IN_CASE]->(:Case {doc_id: $doc_filter}))"
            )
            params["doc_filter"] = doc_filter

        where_sql = " AND ".join(where_clauses)

        # Fetch nodes with degree for ranking
        node_query = f"""
        MATCH (n)
        WHERE {where_sql}
        WITH n, COUNT {{ (n)--() }} AS degree
        ORDER BY degree DESC
        LIMIT $limit
        RETURN n, labels(n) AS labels, degree
        """
        node_records = session.run(node_query, params).data()

        nodes = []
        node_ids = set()
        node_key_to_id: dict[tuple[str, int], str] = {}
        for record in node_records:
            node = record["n"]
            degree = record.get("degree", 0)
            raw_labels = record.get("labels")
            if raw_labels is None:
                raw_labels = getattr(node, "labels", ())
            labels = list(raw_labels)
            stored_label = labels[0] if labels else "Unknown"
            props = dict(node)
            entity_type_prop = str(props.get("entity_type") or "")
            label = (
                entity_type_prop
                if stored_label in {"Entity", "Concept"}
                and entity_type_prop in COMPLIANCE_ENTITY_TYPES
                else stored_label
            )
            pg_id = props.pop("pg_document_id", None)
            if pg_id is None:
                pg_id = props.pop("pg_chunk_id", None)
            if pg_id is None:
                pg_id = props.pop("pg_entity_id", None)
            if pg_id is None:
                pg_id = -1
            props.pop("pg_table", "unknown")

            node_id = f"{label.lower()}-{pg_id}"
            nodes.append({
                "id": node_id,
                "label": props.get("doc_id")
                or props.get("title")
                or props.get("name")
                or f"{label} {pg_id}",
                "type": label,
                "degree": degree,
                "community": None,
                "doc_id": props.get("doc_id"),
                "summary": None,
                "color": _node_color(label),
            })
            node_ids.add(node_id)
            node_key_to_id[(str(label).lower(), int(pg_id))] = node_id

        # Fetch edges between selected nodes
        edges = []
        if node_ids:
            edge_query = """
            MATCH (a:Case)-[r:CITES]->(b:Case)
            WHERE a.pg_document_id IN $node_case_ids
              AND b.pg_document_id IN $node_case_ids
            RETURN a.pg_document_id AS source_pg,
                   b.pg_document_id AS target_pg,
                   r.source_chunk_id AS chunk_id,
                   r.evidence_char_start AS char_start,
                   r.evidence_char_end AS char_end,
                   r.evidence_text AS evidence_text
            LIMIT $limit
            """
            node_case_ids = [
                int(n["id"].split("-", 1)[1])
                for n in nodes
                if n["type"] == "Case" and n["id"].startswith("case-")
            ]
            edge_params = {"node_case_ids": node_case_ids, "limit": limit}
            if node_case_ids:
                edge_records = session.run(edge_query, edge_params).data()

                for record in edge_records:
                    source_id = f"case-{record.get('source_pg')}"
                    target_id = f"case-{record.get('target_pg')}"
                    if source_id in node_ids and target_id in node_ids:
                        edges.append({
                            "id": f"cites-{record.get('source_pg')}-{record.get('target_pg')}",
                            "source": source_id,
                            "target": target_id,
                            "type": "CITES",
                            "weight": 1,
                            "support_count": 1,
                            "chunk_id": record.get("chunk_id"),
                            "evidence_text": record.get("evidence_text"),
                        })

            compliance_nodes = [
                n for n in nodes if n["type"] in COMPLIANCE_ENTITY_TYPES
            ]
            if compliance_nodes:
                node_pg_ids = sorted({
                    int(n["id"].rsplit("-", 1)[1]) for n in nodes
                })
                compliance_edge_query = """
                MATCH (a)-[r]->(b)
                WHERE type(r) IN $edge_types
                  AND coalesce(a.pg_document_id, a.pg_chunk_id, a.pg_entity_id) IN $node_pg_ids
                  AND coalesce(b.pg_document_id, b.pg_chunk_id, b.pg_entity_id) IN $node_pg_ids
                RETURN labels(a) AS source_labels,
                       labels(b) AS target_labels,
                       a.entity_type AS source_entity_type,
                       b.entity_type AS target_entity_type,
                       coalesce(a.pg_document_id, a.pg_chunk_id, a.pg_entity_id) AS source_pg,
                       coalesce(b.pg_document_id, b.pg_chunk_id, b.pg_entity_id) AS target_pg,
                       type(r) AS rel_type,
                       r.source_chunk_id AS chunk_id,
                       r.evidence_text AS evidence_text
                LIMIT $limit
                """
                seen_edge_ids = {edge["id"] for edge in edges}
                compliance_records = session.run(
                    compliance_edge_query,
                    {
                        "edge_types": list(COMPLIANCE_RELATIONSHIP_TYPES),
                        "node_pg_ids": node_pg_ids,
                        "limit": limit,
                    },
                ).data()
                for record in compliance_records:
                    source_labels = record.get("source_labels") or ()
                    target_labels = record.get("target_labels") or ()
                    if not source_labels or not target_labels:
                        continue
                    source_pg = record.get("source_pg")
                    target_pg = record.get("target_pg")
                    if source_pg is None or target_pg is None:
                        continue
                    source_type = (
                        record.get("source_entity_type") or source_labels[0]
                    )
                    target_type = (
                        record.get("target_entity_type") or target_labels[0]
                    )
                    source_id = node_key_to_id.get(
                        (str(source_type).lower(), int(source_pg))
                    )
                    target_id = node_key_to_id.get(
                        (str(target_type).lower(), int(target_pg))
                    )
                    if not source_id or not target_id:
                        continue
                    rel_type = str(record.get("rel_type") or "CITES")
                    edge_id = f"{rel_type.lower()}-{source_id}-{target_id}"
                    if edge_id in seen_edge_ids:
                        continue
                    seen_edge_ids.add(edge_id)
                    edges.append({
                        "id": edge_id,
                        "source": source_id,
                        "target": target_id,
                        "type": rel_type,
                        "weight": 1,
                        "support_count": 1,
                        "chunk_id": record.get("chunk_id"),
                        "evidence_text": record.get("evidence_text"),
                    })

        truncated = len(node_records) >= limit
        suggest = None
        if truncated:
            suggest = {
                "available_types": list(CITATION_GRAPH_LABELS),
                "available_communities": [],
                "doc_filter_example": "lexg-001",
            }

        return {
            "nodes": nodes,
            "edges": edges,
            "truncated": truncated,
            "node_count": len(nodes),
            "edge_count": len(edges),
            "legend": dict(CITATION_GRAPH_LEGEND),
            "warnings": ["truncated to 500 nodes"] if truncated else [],
            "suggest": suggest,
        }


def _build_entity_graph(
    client: GraphClient,
    limit: int,
    types: str | None,
) -> dict:
    """Build entity graph (Entity/Concept + RELATES_TO edges)."""

    type_filter = set(types.split(",")) if types else {"Entity", "Concept"}
    allowed_labels = sorted(type_filter & {"Entity", "Concept"})

    with client.session() as session:
        where_clauses = []
        params = {"limit": limit}

        if allowed_labels:
            label_clause = " OR ".join(f"n:{label}" for label in allowed_labels)
        else:
            label_clause = "false"
        where_clauses.append(f"({label_clause})")

        where_sql = " AND ".join(where_clauses)

        node_query = f"""
        MATCH (n)
        WHERE {where_sql}
        WITH n, COUNT {{ (n)--() }} AS degree
        ORDER BY degree DESC
        LIMIT $limit
        RETURN n, labels(n) AS labels, degree
        """
        node_records = session.run(node_query, params).data()

        nodes = []
        node_ids = set()
        for record in node_records:
            node = record["n"]
            degree = record.get("degree", 0)
            raw_labels = record.get("labels")
            if raw_labels is None:
                raw_labels = getattr(node, "labels", ())
            labels = list(raw_labels)
            label = labels[0] if labels else "Unknown"
            props = dict(node)
            pg_id = props.pop("pg_entity_id", None) or -1

            community_id = props.get("community_id")
            node_id = f"{label.lower()}-{pg_id}"
            nodes.append({
                "id": node_id,
                "label": props.get("name") or f"{label} {pg_id}",
                "type": label,
                "degree": degree,
                "community": community_id,
                "doc_id": None,
                "summary": None,
                "color": _entity_color(community_id),
            })
            node_ids.add(node_id)

        if node_ids:
            edge_query = """
            MATCH (a)-[r:RELATES_TO]->(b)
            WHERE a.pg_entity_id IN $node_pg_ids AND b.pg_entity_id IN $node_pg_ids
            RETURN a.pg_entity_id AS source, b.pg_entity_id AS target,
                   r.relationship_type AS rel_type,
                   r.mention_count AS support_count,
                   r.evidence_text AS evidence_text
            LIMIT $limit
            """
            node_pg_ids = [int(n["id"].split("-", 1)[1]) for n in nodes]
            node_id_by_pg = {
                int(n["id"].split("-", 1)[1]): n["id"] for n in nodes
            }
            edge_params = {"node_pg_ids": node_pg_ids, "limit": limit}
            edge_records = session.run(edge_query, edge_params).data()

            edges = []
            for record in edge_records:
                source_pg = record.get("source")
                target_pg = record.get("target")
                source_id = node_id_by_pg.get(source_pg)
                target_id = node_id_by_pg.get(target_pg)
                if source_id and target_id:
                    edges.append({
                        "id": f"relates-{source_pg}-{target_pg}",
                        "source": source_id,
                        "target": target_id,
                        "type": record.get("rel_type", "RELATES_TO"),
                        "weight": record.get("support_count") or 1,
                        "support_count": record.get("support_count") or 1,
                        "evidence_text": record.get("evidence_text"),
                    })
        else:
            edges = []

        truncated = len(node_records) >= limit
        suggest = None
        if truncated:
            suggest = {
                "available_types": ["Entity", "Concept"],
                "available_communities": [],
            }

        return {
            "nodes": nodes,
            "edges": edges,
            "truncated": truncated,
            "node_count": len(nodes),
            "edge_count": len(edges),
            "legend": {
                "Entity": "#1f77b4",
                "Concept": "#ff7f0e",
                "Community colors": "Auto-assigned by community_id",
            },
            "warnings": ["truncated to 500 nodes"] if truncated else [],
            "suggest": suggest,
        }


def _build_community_graph(
    client: GraphClient,
    limit: int,
    community: int | None,
) -> dict:
    """Build community graph (Entity nodes colored by community_id)."""

    with client.session() as session:
        where_clauses = []
        params = {"limit": limit}

        if community is not None:
            where_clauses.append("n.community_id = $community")
            params["community"] = community

        where_sql = " AND ".join(where_clauses) if where_clauses else "true"

        node_query = f"""
        MATCH (n)
        WHERE {where_sql} AND (n:Entity OR n:Concept)
        WITH n, COUNT {{ (n)--() }} AS degree
        ORDER BY degree DESC
        LIMIT $limit
        RETURN n, labels(n) AS labels, degree
        """
        node_records = session.run(node_query, params).data()

        nodes = []
        node_ids = set()
        communities_seen = set()
        for record in node_records:
            node = record["n"]
            degree = record.get("degree", 0)
            raw_labels = record.get("labels")
            if raw_labels is None:
                raw_labels = getattr(node, "labels", ())
            labels = list(raw_labels)
            label = labels[0] if labels else "Unknown"
            props = dict(node)
            pg_id = props.pop("pg_entity_id", None) or -1
            community_id = props.get("community_id")

            if community_id is not None:
                communities_seen.add(community_id)

            node_id = f"{label.lower()}-{pg_id}"
            nodes.append({
                "id": node_id,
                "label": props.get("name") or f"{label} {pg_id}",
                "type": label,
                "degree": degree,
                "community": community_id,
                "doc_id": None,
                "summary": None,
                "color": _entity_color(community_id),
            })
            node_ids.add(node_id)

        if node_ids:
            edge_query = """
            MATCH (a)-[r:RELATES_TO]->(b)
            WHERE a.pg_entity_id IN $node_pg_ids AND b.pg_entity_id IN $node_pg_ids
            RETURN a.pg_entity_id AS source, b.pg_entity_id AS target,
                   r.relationship_type AS rel_type,
                   r.mention_count AS support_count,
                   r.evidence_text AS evidence_text
            LIMIT $limit
            """
            node_pg_ids = [int(n["id"].split("-", 1)[1]) for n in nodes]
            node_id_by_pg = {
                int(n["id"].split("-", 1)[1]): n["id"] for n in nodes
            }
            edge_params = {"node_pg_ids": node_pg_ids, "limit": limit}
            edge_records = session.run(edge_query, edge_params).data()

            edges = []
            for record in edge_records:
                source_pg = record.get("source")
                target_pg = record.get("target")
                source_id = node_id_by_pg.get(source_pg)
                target_id = node_id_by_pg.get(target_pg)
                if source_id and target_id:
                    edges.append({
                        "id": f"relates-{source_pg}-{target_pg}",
                        "source": source_id,
                        "target": target_id,
                        "type": record.get("rel_type", "RELATES_TO"),
                        "weight": record.get("support_count") or 1,
                        "support_count": record.get("support_count") or 1,
                        "evidence_text": record.get("evidence_text"),
                    })
        else:
            edges = []

        truncated = len(node_records) >= limit

        # Build community legend from seen communities
        community_legend = {}
        for cid in sorted(communities_seen):
            community_legend[f"Community {cid}"] = _entity_color(cid)

        suggest = None
        if truncated:
            suggest = {
                "available_communities": sorted(communities_seen),
            }

        return {
            "nodes": nodes,
            "edges": edges,
            "truncated": truncated,
            "node_count": len(nodes),
            "edge_count": len(edges),
            "legend": community_legend,
            "warnings": ["truncated to 500 nodes"] if truncated else [],
            "suggest": suggest,
        }


def _entity_evidence_passages(entity_id: int) -> list[dict]:
    """Load grounded mention passages for a canonical GraphRAG entity."""

    try:
        with connection() as conn:
            rows = conn.execute(
                """
                SELECT ge.chunk_id,
                       ge.doc_id,
                       ge.evidence_text,
                       ge.document_char_start,
                       ge.document_char_end,
                       d.title,
                       d.court,
                       d.decision_date
                FROM graphrag_entities ge
                LEFT JOIN documents d ON d.id = ge.document_id
                WHERE ge.id = %s OR ge.canonical_entity_id = %s
                ORDER BY ge.chunk_id, ge.char_start
                LIMIT 10
                """,
                (entity_id, entity_id),
            ).fetchall()
    except Exception:  # noqa: BLE001 - evidence lookup boundary
        return []

    return [
        {
            "chunk_id": int(row["chunk_id"]),
            "doc_id": row["doc_id"],
            "title": row["title"],
            "court": row["court"],
            "year": str(row["decision_date"])[:4] if row["decision_date"] else None,
            "start_offset": int(row["document_char_start"]),
            "end_offset": int(row["document_char_end"]),
            "quote": row["evidence_text"],
            "source_url": f"/documents/{row['doc_id']}",
        }
        for row in rows
        if row.get("doc_id")
    ]


@app.get("/api/graph/node/{node_id}")
def api_graph_node(node_id: str) -> JSONResponse:
    """Return full node detail + supporting evidence passages.

    node_id format: "<type>-<pg_id>" e.g., "case-123", "entity-456", "chunk-789"
    """

    client = GraphClient()
    try:
        reachable = client.is_reachable()
    except Exception:  # noqa: BLE001 - reachability boundary
        reachable = False

    if not reachable:
        client.close()
        return JSONResponse(
            content={
                "detail": "Neo4j graph service unavailable",
                "synthetic_notice": SYNTHETIC_NOTICE,
                "disclaimer": "Research aid. Verify against the official record.",
            },
            status_code=503,
        )

    try:
        # Parse node_id: type-pg_id
        parts = node_id.split("-", 1)
        if len(parts) != 2:
            client.close()
            return JSONResponse(
                content={
                    "detail": f"Invalid node_id format: {node_id}. Expected '<type>-<pg_id>'",
                    "synthetic_notice": SYNTHETIC_NOTICE,
                },
                status_code=400,
            )
        node_type, pg_id_str = parts
        pg_id = int(pg_id_str)

        with client.session() as session:
            node_data = None
            passages = []

            if node_type.lower() == "case":
                # Citation graph case node
                record = session.run(
                    """
                    MATCH (n:Case {pg_document_id: $pg_id})
                    RETURN n
                    """,
                    {"pg_id": pg_id},
                ).single()
                if record:
                    node_data = dict(record["n"])
                    node_data["type"] = "Case"
                    node_data["pg_id"] = pg_id

                    # Get evidence passages from CITES edges
                    passage_records = session.run(
                        """
                        MATCH (n:Case {pg_document_id: $pg_id})-[r:CITES]->(m)
                        RETURN r.source_chunk_id AS chunk_id, r.evidence_char_start AS start,
                               r.evidence_char_end AS end, r.evidence_text AS text,
                               m.doc_id AS other_doc_id, m.title AS other_title,
                               m.court AS other_court, m.decision_date AS other_year
                        UNION
                        MATCH (m)-[r:CITES]->(n:Case {pg_document_id: $pg_id})
                        RETURN r.source_chunk_id AS chunk_id, r.evidence_char_start AS start,
                               r.evidence_char_end AS end, r.evidence_text AS text,
                               m.doc_id AS other_doc_id, m.title AS other_title,
                               m.court AS other_court, m.decision_date AS other_year
                        LIMIT 10
                        """,
                        {"pg_id": pg_id},
                    ).data()
                    passages = [
                        {
                            "chunk_id": p.get("chunk_id"),
                            "doc_id": p.get("other_doc_id"),
                            "title": p.get("other_title"),
                            "court": p.get("other_court"),
                            "year": str(p.get("other_year"))[:4] if p.get("other_year") else None,
                            "start_offset": p.get("start"),
                            "end_offset": p.get("end"),
                            "quote": p.get("text"),
                            "source_url": f"/documents/{p.get('other_doc_id')}",
                        }
                        for p in passage_records if p.get("other_doc_id")
                    ]

            elif node_type.lower() == "chunk":
                # Citation graph chunk node
                record = session.run(
                    """
                    MATCH (n)
                    WHERE (n:Chunk OR n:Provision)
                      AND n.pg_chunk_id = $pg_id
                    RETURN n
                    """,
                    {"pg_id": pg_id},
                ).single()
                if record:
                    node_data = dict(record["n"])
                    node_data["type"] = "Chunk"
                    node_data["pg_id"] = pg_id

                    # Get the chunk text itself as passage
                    chunk_text = node_data.get("text", "")
                    chunk_doc_id = node_data.get("doc_id")
                    passages = [
                        {
                            "chunk_id": pg_id,
                            "doc_id": chunk_doc_id,
                            "title": node_data.get("title"),
                            "court": node_data.get("court"),
                            "year": node_data.get("decision_date", "")[:4] if node_data.get("decision_date") else None,
                            "start_offset": node_data.get("char_start", 0),
                            "end_offset": node_data.get("char_end", len(chunk_text)),
                            "quote": chunk_text[:500] + ("..." if len(chunk_text) > 500 else ""),
                            "source_url": f"/documents/{chunk_doc_id}",
                        }
                    ] if chunk_doc_id else []

            elif node_type.lower() == "provision":
                # Citation graph provision node
                record = session.run(
                    """
                    MATCH (n:Provision {pg_chunk_id: $pg_id})
                    RETURN n
                    """,
                    {"pg_id": pg_id},
                ).single()
                if record:
                    node_data = dict(record["n"])
                    node_data["type"] = "Provision"
                    node_data["pg_id"] = pg_id

                    # Cite the provision's chunk from its owning Case
                    passage_records = session.run(
                        """
                        MATCH (n:Provision {pg_chunk_id: $pg_id})-[:IN_CASE]->(c:Case)
                        RETURN n.pg_chunk_id AS chunk_id, n.text AS text,
                               n.char_start AS start, n.char_end AS end,
                               c.doc_id AS doc_id, c.title AS title,
                               c.court AS court, c.decision_date AS year
                        LIMIT 10
                        """,
                        {"pg_id": pg_id},
                    ).data()
                    passages = [
                        {
                            "chunk_id": p.get("chunk_id"),
                            "doc_id": p.get("doc_id"),
                            "title": p.get("title"),
                            "court": p.get("court"),
                            "year": p.get("year")[:4] if p.get("year") else None,
                            "start_offset": p.get("start"),
                            "end_offset": p.get("end"),
                            "quote": p.get("text"),
                            "source_url": f"/documents/{p.get('doc_id')}",
                        }
                        for p in passage_records
                    ]

            elif node_type.lower() == "entity":
                # GraphRAG entity node
                record = session.run(
                    """
                    MATCH (n:Entity {pg_entity_id: $pg_id})
                    RETURN n
                    """,
                    {"pg_id": pg_id},
                ).single()
                if record:
                    node_data = dict(record["n"])
                    node_data["type"] = "Entity"
                    node_data["pg_id"] = pg_id

                    # Evidence passages come from the canonical PostgreSQL
                    # mentions (Neo4j only stores the resolved entity node).
                    passages = _entity_evidence_passages(pg_id)

            elif node_type.lower() == "concept":
                # GraphRAG concept node
                record = session.run(
                    """
                    MATCH (n:Concept {pg_entity_id: $pg_id})
                    RETURN n
                    """,
                    {"pg_id": pg_id},
                ).single()
                if record:
                    node_data = dict(record["n"])
                    node_data["type"] = "Concept"
                    node_data["pg_id"] = pg_id

                    passages = _entity_evidence_passages(pg_id)

            elif node_type.lower() in {
                entity_type.lower() for entity_type in COMPLIANCE_ENTITY_TYPES
            }:
                # Compliance entity projected from GraphRAG (either an explicit
                # compliance label or :Entity/:Concept with entity_type set).
                canonical_type = next(
                    entity_type
                    for entity_type in COMPLIANCE_ENTITY_TYPES
                    if entity_type.lower() == node_type.lower()
                )
                record = session.run(
                    f"""
                    MATCH (n)
                    WHERE n.pg_entity_id = $pg_id
                      AND (n:{canonical_type} OR n.entity_type = $entity_type)
                    RETURN n
                    """,
                    {"pg_id": pg_id, "entity_type": canonical_type},
                ).single()
                if record:
                    node_data = dict(record["n"])
                    node_data["type"] = canonical_type
                    node_data["pg_id"] = pg_id

                    passages = _entity_evidence_passages(pg_id)

            else:
                client.close()
                return JSONResponse(
                    content={
                        "detail": f"Unknown node type: {node_type}",
                        "synthetic_notice": SYNTHETIC_NOTICE,
                    },
                    status_code=400,
                )

        client.close()

        if not node_data:
            return JSONResponse(
                content={
                    "detail": f"Node not found: {node_id}",
                    "synthetic_notice": SYNTHETIC_NOTICE,
                },
                status_code=404,
            )

        # Build response
        response = {
            "node": {
                "id": node_id,
                "label": node_data.get("name") or node_data.get("doc_id") or node_data.get("title") or f"{node_type} {pg_id}",
                "type": node_data.get("type", node_type.capitalize()),
                "degree": node_data.get("degree", 0),
                "community": node_data.get("community_id"),
                "doc_id": node_data.get("doc_id"),
                "summary": node_data.get("summary"),
            },
            "passages": passages[:10],
            "synthetic_notice": SYNTHETIC_NOTICE,
            "disclaimer": "Research aid. Verify against the official record.",
        }
        return JSONResponse(content=response)

    except Exception as exc:  # noqa: BLE001 - graph node boundary
        client.close()
        return JSONResponse(
            content={
                "detail": f"graph node query failed: {exc}",
                "synthetic_notice": SYNTHETIC_NOTICE,
            },
            status_code=500,
        )


def _node_color(label: str) -> str:
    colors = {
        "Case": "#1f77b4",
        "Chunk": "#ff7f0e",
        "Provision": "#2ca02c",
        **GRAPH_ENTITY_COLORS,
    }
    return colors.get(label, "#7f7f7f")


def _entity_color(community_id: int | None) -> str:
    if community_id is None:
        return "#7f7f7f"
    palette = [
        "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
        "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf",
        "#aec7e8", "#ffbb78", "#98df8a", "#ff9896", "#c5b0d5",
    ]
    return palette[community_id % len(palette)]


def _jsonable(value):
    from fastapi.encoders import jsonable_encoder

    return jsonable_encoder(value)
