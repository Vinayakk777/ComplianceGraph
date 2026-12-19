#!/usr/bin/env python3
"""Reproducible retrieval evaluation harness.

Compares keyword (PostgreSQL full-text), vector (pgvector), hybrid, and
graph-assisted retrieval over the existing synthetic corpus. Records the corpus
snapshot, protocol, code version, run date, and actual results.

This is an engineering evaluation over synthetic fixtures. It does not establish
legal accuracy or real-world retrieval quality. The legal-evaluation gate
(manually reviewed question set over a permitted real corpus) is pending: no
real corpus or permission is established, and no real judgments are ingested.

Automatic checks are performed here; human judgments of citation support are
not performed and must not be inferred from these results.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import _load_local_env  # noqa: E402

_load_local_env(ROOT / ".env")

try:
    import psycopg
    from psycopg.rows import dict_row
except Exception:  # pragma: no cover - psycopg optional at import  # noqa: BLE001
    psycopg = None
    dict_row = None

try:
    from neo4j import GraphDatabase
except Exception:  # pragma: no cover - neo4j optional at import  # noqa: BLE001
    GraphDatabase = None

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

ENV_FILE_PATH = ROOT / ".env"
REQUIRED_ENV_VARS: tuple[str, ...] = (
    "NEO4J_URI",
    "NEO4J_USERNAME",
    "NEO4J_PASSWORD",
    "NEO4J_DATABASE",
    "DATABASE_URL",
)

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://lexgraph:lexgraph@localhost:5433/lexgraph",
)
TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://lexgraph:lexgraph@localhost:5433/lexgraph_test",
)
NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USERNAME = os.getenv("NEO4J_USERNAME", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "lexgraph")
NEO4J_DATABASE = os.getenv("NEO4J_DATABASE", "neo4j")

MANIFEST_PATH = ROOT / "corpus" / "manifest.csv"
QUESTIONS_PATH = ROOT / "corpus" / "retrieval-questions.csv"
ENGINEERING_QUESTIONS_PATH = ROOT / "corpus" / "retrieval-engineering-questions.csv"
REPORT_PATH = ROOT / "reports" / "retrieval-evaluation.json"

K = 5
VECTOR_WEIGHT = 0.7
FTS_WEIGHT = 0.3


# ---------------------------------------------------------------------------
# Snapshot / protocol / version recording
# ---------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def corpus_snapshot() -> dict[str, Any]:
    """Record a snapshot of the synthetic corpus used for evaluation."""

    snapshot: dict[str, Any] = {
        "manifest_path": str(MANIFEST_PATH),
        "manifest_sha256": sha256_file(MANIFEST_PATH) if MANIFEST_PATH.exists() else None,
        "questions_path": str(QUESTIONS_PATH),
        "engineering_questions_path": str(ENGINEERING_QUESTIONS_PATH),
    }

    doc_count = 0
    if MANIFEST_PATH.exists():
        with MANIFEST_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            rows = [dict(row) for row in reader]
        doc_count = len(rows)
        statuses: dict[str, int] = {}
        for row in rows:
            status = (row.get("permission_status") or "").strip().lower() or "unknown"
            statuses[status] = statuses.get(status, 0) + 1
        snapshot["document_count"] = doc_count
        snapshot["permission_status_counts"] = statuses

    question_count = 0
    if QUESTIONS_PATH.exists():
        with QUESTIONS_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
            question_count = len(list(csv.DictReader(handle)))
    snapshot["retrieval_question_count"] = question_count

    eng_question_count = 0
    if ENGINEERING_QUESTIONS_PATH.exists():
        with ENGINEERING_QUESTIONS_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
            eng_question_count = len(list(csv.DictReader(handle)))
    snapshot["engineering_question_count"] = eng_question_count

    return snapshot


def code_version() -> str:
    """Return the current code version (git commit if available)."""

    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except Exception:  # pragma: no cover - git may not be available  # noqa: BLE001, S110
        pass
    return "unknown"


def run_date() -> str:
    return datetime.now(UTC).isoformat()


# ---------------------------------------------------------------------------
# Question loading
# ---------------------------------------------------------------------------

def load_questions(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def normalize_whitespace(text: str) -> str:
    return " ".join(text.split()).lower()


# ---------------------------------------------------------------------------
# Retrieval backends
# ---------------------------------------------------------------------------

def pg_connect(url: str):
    if psycopg is None:
        raise RuntimeError("psycopg is not installed")
    return psycopg.connect(url, row_factory=dict_row, connect_timeout=5)


def keyword_search(conn, query: str, limit: int = K) -> list[dict[str, Any]]:
    """PostgreSQL full-text search over chunks.tsv."""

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
            d.title
        FROM chunks c
        JOIN documents d ON d.id = c.document_id
        WHERE c.tsv @@ plainto_tsquery('english', %s)
        ORDER BY score DESC
        LIMIT %s
        """,
        (query, query, limit),
    ).fetchall()
    return [dict(row) for row in rows]


def vector_search(conn, query: str, limit: int = K) -> list[dict[str, Any]]:
    """pgvector cosine similarity search over chunks.embedding."""

    from app.embeddings import get_embedding_model
    from app.search import _vector_literal

    embedder = get_embedding_model()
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
            d.title
        FROM chunks c
        JOIN documents d ON d.id = c.document_id
        ORDER BY c.embedding <=> %s::vector
        LIMIT %s
        """,
        (vector, vector, limit),
    ).fetchall()
    return [dict(row) for row in rows]


def hybrid_search_retrieval(conn, query: str, limit: int = K) -> list[dict[str, Any]]:
    """Hybrid full-text + vector search."""

    from app.embeddings import get_embedding_model
    from app.hybrid_search import hybrid_search

    embedder = get_embedding_model()
    return hybrid_search(
        query, limit=limit,
        fts_weight=FTS_WEIGHT, vector_weight=VECTOR_WEIGHT,
        conn=conn, embedder=embedder,
    )


def graph_assisted_search(query: str, limit: int = K) -> list[dict[str, Any]]:
    """Graph-assisted retrieval via PostgreSQL seeding and Neo4j traversal.

    Natural-language questions rarely contain a document id, so hybrid search
    over canonical PostgreSQL passages supplies seed documents. Aura then
    expands those seeds over bounded ``CITES`` paths between ``Case`` nodes.
    The final passages still come from canonical PostgreSQL chunks for the
    seed and graph-reached documents. Returns empty when either store is
    unavailable so callers can report graph-assisted retrieval as not executed
    rather than silently fabricating rows.
    """

    if GraphDatabase is None or psycopg is None:
        return []

    conn = None
    driver = None
    try:
        conn = pg_connect(DATABASE_URL)
        seed_rows = hybrid_search_retrieval(conn, query, limit=limit)
        seed_docs: list[str] = []
        for row in seed_rows:
            doc_id = row.get("doc_id")
            if doc_id and str(doc_id) not in seed_docs:
                seed_docs.append(str(doc_id))
        if not seed_docs:
            return []

        driver = GraphDatabase.driver(
            NEO4J_URI,
            auth=(NEO4J_USERNAME, NEO4J_PASSWORD),
            connection_timeout=5,
        )
        reached_docs = list(seed_docs)
        with driver.session(database=NEO4J_DATABASE) as session:
            records = session.run(
                """
                UNWIND $doc_ids AS seed_doc_id
                MATCH (seed:Case {doc_id: seed_doc_id})
                OPTIONAL MATCH (seed)-[:CITES*1..2]-(neighbor:Case)
                WITH seed_doc_id, collect(DISTINCT neighbor.doc_id) AS neighbors
                UNWIND ([seed_doc_id] + neighbors) AS doc_id
                RETURN DISTINCT doc_id
                """,
                doc_ids=seed_docs,
            )
            for record in records:
                doc_id = record.get("doc_id")
                if doc_id and str(doc_id) not in reached_docs:
                    reached_docs.append(str(doc_id))

        if not reached_docs:
            return []

        rows = conn.execute(
            """
            WITH ranked AS (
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
                    array_position(%s::text[], d.doc_id) AS seed_rank,
                    row_number() OVER (
                        PARTITION BY d.id
                        ORDER BY
                            ts_rank(c.tsv, plainto_tsquery('english', %s)) DESC,
                            c.ordinal
                    ) AS doc_chunk_rank
                FROM chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE d.doc_id = ANY(%s::text[])
            )
            SELECT chunk_id, document_id, ordinal, char_start, char_end,
                   text, score, doc_id, title
            FROM ranked
            WHERE doc_chunk_rank = 1
            ORDER BY
                CASE WHEN seed_rank IS NULL THEN 1 ELSE 0 END,
                seed_rank NULLS LAST,
                score DESC,
                doc_id
            LIMIT %s
            """,
            (query, seed_docs, query, reached_docs, limit),
        ).fetchall()
        return [dict(row) for row in rows]
    except Exception:  # noqa: BLE001 - graph retrieval degrades gracefully
        return []
    finally:
        if conn is not None:
            conn.close()
        if driver is not None:
            driver.close()


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

def expected_docs_for(question: dict[str, str]) -> set[str]:
    expected = (question.get("expected_doc_id") or "").strip()
    return {expected} if expected else set()


def recall_at_k(results: list[dict[str, Any]], expected: set[str], k: int = K) -> float:
    if not expected:
        return 0.0
    top_docs = [result.get("doc_id") for result in results[:k]]
    return 1.0 if any(doc in expected for doc in top_docs) else 0.0


def precision_at_k(results: list[dict[str, Any]], expected: set[str], k: int = K) -> float:
    if not expected:
        return 0.0
    top_docs = [result.get("doc_id") for result in results[:k]]
    relevant = sum(1 for doc in top_docs if doc in expected)
    return relevant / float(k)


def mrr(results: list[dict[str, Any]], expected: set[str], k: int = K) -> float:
    if not expected:
        return 0.0
    for rank, result in enumerate(results[:k], start=1):
        if result.get("doc_id") in expected:
            return 1.0 / float(rank)
    return 0.0


def evaluate_method(
    name: str,
    retrieve_fn,
    questions: list[dict[str, str]],
    conn=None,
) -> dict[str, Any]:
    """Run a retrieval method over all questions and compute aggregate metrics."""

    per_question: list[dict[str, Any]] = []
    total_recall = 0.0
    total_precision = 0.0
    total_mrr = 0.0

    for question in questions:
        query = question["question"]
        expected = expected_docs_for(question)
        try:
            results = retrieve_fn(conn, query, limit=K) if conn else retrieve_fn(query, limit=K)
        except Exception as exc:  # noqa: BLE001 - per-query boundary
            results = []
            per_question.append({
                "question_id": question.get("question_id"),
                "question": query,
                "expected_doc_id": question.get("expected_doc_id"),
                "error": str(exc),
                "results": [],
                "recall_at_5": 0.0,
                "precision_at_5": 0.0,
                "mrr": 0.0,
            })
            continue

        r5 = recall_at_k(results, expected)
        p5 = precision_at_k(results, expected)
        m = mrr(results, expected)
        total_recall += r5
        total_precision += p5
        total_mrr += m

        per_question.append({
            "question_id": question.get("question_id"),
            "question": query,
            "expected_doc_id": question.get("expected_doc_id"),
            "results": [
                {
                    "doc_id": r.get("doc_id"),
                    "score": r.get("score"),
                    "char_start": r.get("char_start"),
                    "char_end": r.get("char_end"),
                }
                for r in results
            ],
            "recall_at_5": r5,
            "precision_at_5": p5,
            "mrr": m,
        })

    n = len(questions)
    return {
        "method": name,
        "questions": n,
        "mean_recall_at_5": round(total_recall / n, 4) if n else 0.0,
        "mean_precision_at_5": round(total_precision / n, 4) if n else 0.0,
        "mean_mrr": round(total_mrr / n, 4) if n else 0.0,
        "per_question": per_question,
    }


# ---------------------------------------------------------------------------
# Citation resolution and abstention checks
# ---------------------------------------------------------------------------

def citation_resolution_report() -> dict[str, Any]:
    """Report on citation structural validity (no DB required for the schema).

    Actual resolution against stored chunks requires a live PostgreSQL instance.
    """

    return {
        "note": (
            "Citation resolution requires live PostgreSQL to verify chunk_id, "
            "char_start/char_end against stored chunks. Structural citation "
            "validation is performed by the /api/answer endpoint."
        ),
        "resolved": None,
        "total": None,
        "resolution_rate": None,
    }


def abstention_report() -> dict[str, Any]:
    """Placeholder for abstention checks requiring the /api/answer endpoint + DB."""

    return {
        "note": (
            "Abstention checks require live PostgreSQL to run /api/answer over "
            "the engineering question set (supported/unsupported/conflicting)."
        ),
        "answered": None,
        "abstained": None,
        "abstention_rate": None,
    }


# ---------------------------------------------------------------------------
# Preflight / diagnostics
# ---------------------------------------------------------------------------

def preflight() -> int:
    """Report env availability without connecting to any store."""

    print(f"env_file: {'present' if ENV_FILE_PATH.exists() else 'absent'}")
    print(f"env_file_path: {ENV_FILE_PATH}")
    missing: list[str] = []
    for name in REQUIRED_ENV_VARS:
        is_set = bool((os.getenv(name) or "").strip())
        print(f"{name}: {'set' if is_set else 'MISSING'}")
        if not is_set:
            missing.append(name)
    return 0 if not missing else 5


def _format_host_port(url: str, default_port: int) -> str:
    """Return host:port only; never include userinfo, path, or query."""

    try:
        parts = urlsplit(url)
        host = parts.hostname or "<unknown>"
        port = parts.port
    except ValueError:
        return "<invalid>"
    if port is None:
        port = default_port
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{host}:{port}" if port is not None else host


def _format_dsn_target(dsn: str) -> str:
    """Return DSN host, port, and database name only; never credentials."""

    try:
        parts = urlsplit(dsn)
        host = parts.hostname or "<unknown>"
        port = parts.port or 5432
        database = parts.path.lstrip("/") or "<unknown>"
    except ValueError:
        return "host=<invalid>"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"host={host} port={port} db={database}"


def _has_metric_failures(report: dict[str, Any]) -> bool:
    for method in report.get("methods", []):
        if not isinstance(method, dict):
            continue
        for result in method.get("per_question", []) or []:
            if isinstance(result, dict) and result.get("error"):
                return True
    return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    report: dict[str, Any] = {
        "evaluation": "retrieval harness over synthetic fixtures",
        "note": (
            "Engineering evaluation only. Synthetic performance does not "
            "establish legal accuracy or real-world retrieval quality. The "
            "legal-evaluation gate is pending: no real corpus or permission "
            "is established, and no real judgments are ingested."
        ),
        "run_date": run_date(),
        "code_version": code_version(),
        "corpus_snapshot": corpus_snapshot(),
        "protocol": {
            "k": K,
            "vector_weight": VECTOR_WEIGHT,
            "fts_weight": FTS_WEIGHT,
            "methods": ["keyword", "vector", "hybrid", "graph_assisted"],
            "metrics": ["recall_at_5", "precision_at_5", "mrr"],
        },
        "service_availability": {
            "postgresql": False,
            "neo4j": False,
        },
        "methods": [],
        "citation_resolution": citation_resolution_report(),
        "abstention": abstention_report(),
    }

    questions = load_questions(QUESTIONS_PATH) if QUESTIONS_PATH.exists() else []

    # Attempt PostgreSQL connection.
    conn = None
    pg_available = False
    if psycopg is not None:
        try:
            conn = pg_connect(DATABASE_URL)
            conn.execute("SELECT 1")
            pg_available = True
            report["service_availability"]["postgresql"] = True
        except Exception as exc:  # noqa: BLE001 - service boundary
            report["service_availability"]["postgresql_error"] = str(exc)
            conn = None

    # Attempt Neo4j connection.
    neo4j_available = False
    if GraphDatabase is not None:
        try:
            driver = GraphDatabase.driver(
                NEO4J_URI,
                auth=(NEO4J_USERNAME, NEO4J_PASSWORD),
                connection_timeout=5000,
            )
            with driver.session(database=NEO4J_DATABASE) as session:
                session.run("RETURN 1 AS ok")
            driver.close()
            neo4j_available = True
            report["service_availability"]["neo4j"] = True
        except Exception as exc:  # noqa: BLE001 - service boundary
            report["service_availability"]["neo4j_error"] = str(exc)

    if pg_available and conn is not None:
        try:
            report["methods"].append(
                evaluate_method("keyword", keyword_search, questions, conn)
            )
            report["methods"].append(
                evaluate_method("vector", vector_search, questions, conn)
            )
            report["methods"].append(
                evaluate_method("hybrid", hybrid_search_retrieval, questions, conn)
            )
        finally:
            conn.close()

    if neo4j_available:
        report["methods"].append(
            evaluate_method("graph_assisted", graph_assisted_search, questions)
        )
    else:
        report["methods"].append({
            "method": "graph_assisted",
            "questions": len(questions),
            "mean_recall_at_5": 0.0,
            "mean_precision_at_5": 0.0,
            "mean_mrr": 0.0,
            "note": "Neo4j unavailable; graph-assisted retrieval not executed",
            "per_question": [],
        })

    # Write report.
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with REPORT_PATH.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)

    print(json.dumps(report, indent=2))

    if not neo4j_available and not pg_available:
        exit_reason = "both_unreachable"
        exit_code = 4
    elif not neo4j_available:
        exit_reason = "neo4j_unreachable"
        exit_code = 2
    elif not pg_available:
        exit_reason = "postgres_unreachable"
        exit_code = 3
    elif _has_metric_failures(report):
        exit_reason = "metrics_failed"
        exit_code = 1
    else:
        exit_reason = "ok"
        exit_code = 0

    if not neo4j_available:
        print(f"neo4j_target: {_format_host_port(NEO4J_URI, 7687)}")
    if not pg_available:
        print(f"postgresql_target: {_format_dsn_target(DATABASE_URL)}")
    print(f"exit_reason={exit_reason}")
    return exit_code


if __name__ == "__main__":
    if "--preflight" in sys.argv[1:]:
        raise SystemExit(preflight())
    raise SystemExit(main())
