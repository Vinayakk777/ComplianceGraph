# LexGraph

Source-linked legal research prototype over 8 synthetic arbitration fixtures and a downloaded 250-document Indian judgment corpus (not ingested).

138 passed, 40 skipped, 1 failed locally without PostgreSQL · 22 routes (7 pages, 15 API/health) · Core code paths exist, but database tests need PostgreSQL and the real-corpus pipeline has not been run.

## Implementation status

### Fully implemented

- Manifest ingestion with a permission gate for `synthetic`, `cleared`, and `public_domain` sources, SHA-256 checksums, and update/skip counts (`app/ingest.py:80,349`; `app/permissions.py:10,17`).
- Paragraph/sentence chunking with exact character offsets and ordinal positions; text-only PDF extraction with page provenance (`app/chunking.py:100`; `app/pdf_extraction.py:35`).
- Local FastEmbed embeddings (`BAAI/bge-small-en-v1.5`, 384 dimensions), pgvector vector search, PostgreSQL full-text search, and hybrid search (`app/embeddings.py:13,49`; `app/search.py:13,63`; `app/hybrid_search.py:26`; `compose.yaml:2`).
- Extractive answers from retrieved passages with citation validation, abstention, and untrusted-passage sanitization (`app/answer.py:40,60,159`; `app/answer_safety.py:27`; `app/citations.py:157`).
- Agent loop with five tools (`vector_search`, `fulltext_search`, `graph_traverse`, `citation_lookup`, `global_search`), a Groq OpenAI-compatible planner with deterministic heuristic fallback, duplicate-call blocking, and persisted traces (`app/agent.py:431,580`; `app/agent_planner.py:154,515`; `app/agent_tools.py:21,176`; `db/migrations/006_agent_trace.sql:1`).
- GraphRAG pipeline: Groq/heuristic extraction, alias resolution, single-level Python Leiden communities (`leidenalg`), community summaries, and global search (`app/graphrag/extraction.py:221,367,473`; `app/graphrag/resolution.py:329`; `app/graphrag/communities.py:128,212`; `app/graphrag/summarize.py:292`; `app/graphrag/global_search.py:23`; `db/migrations/007_graphrag.sql:4`).
- Optional Neo4j projection and reconciliation for the citation and entity graphs, with a PostgreSQL citation-index fallback when Neo4j is unavailable (`app/graph.py:76`; `app/graph_reconcile.py:38`; `app/graphrag/reconcile.py:94`; `app/citations.py:411`).
- FastAPI/Jinja app with 22 routes, including Graph Explorer at `/graph` and `/api/graph/full` + `/api/graph/node/{node_id}` returning `degraded: true` when Neo4j is down, plus optional shared HTTP basic auth via `APP_BASIC_AUTH_USER`/`APP_BASIC_AUTH_PASSWORD` with `/health` left public (`app/main.py:57,108,123,138,197,242,279,286,296,312,381,407,412,423,435,448,625,660,741,792,865,879,1384`; `app/config.py:64,65`; `app/templates/graph.html:1`).

### Partial

| Area | Current state | Evidence |
|---|---|---|
| Real Indian corpus | 250 `.txt` documents and manifest downloaded; ingestion, embeddings, and GraphRAG have not been run or measured here | `corpus/real_india/manifest.csv:1`; `scripts/download_real_india_corpus.py:1` |
| Neo4j graph | Projection, reconcile, traversal, and Graph Explorer APIs exist; no Neo4j service is running here, so graph routes only exercise degraded/503 paths | `app/graph.py:76`; `app/main.py:625,879` |
| Live Groq paths | Planner, extractor, and summarizer call Groq's `/chat/completions` API; tests use mocked `httpx.MockTransport` and no live call was verified here | `app/agent_planner.py:154`; `app/graphrag/extraction.py:367`; `tests/test_agent_planner.py:52` |
| PDF ingestion | Extracts embedded text page-by-page; no OCR | `app/pdf_extraction.py:35` |
| `both` corpus mode | Comment documents `synthetic\|real_india\|both`, but `get_manifest_path()` only branches `real_india` vs synthetic | `app/config.py:9,52` |

### Planned/stubbed

- No OCR: scanned/image-only PDFs are unsupported (`app/pdf_extraction.py:35`).
- `scripts/evaluate_retrieval.py:390` is explicitly a placeholder for abstention checks requiring `/api/answer` and the database.
- Real-India ingestion and measured GraphRAG results are pending; no `reports/real_india_structure.md` exists.

## Test status

Run from the repo root with no PostgreSQL on `localhost:5433` (override `TEST_DATABASE_URL`, `tests/conftest.py:13`). `python -m pytest --collect-only -q` reported `179 tests collected in 4.70s`. Exact tail output from `python -m pytest -q`:

```text
FAILED tests/test_agent.py::test_api_agent_trace_not_found - psycopg.errors.C...
1 failed, 138 passed, 40 skipped, 1 warning in 535.34s (0:08:55)
```

- Passing: 138; skipped: 40; failed: 1. Skips are session-level DB setup skips when PostgreSQL is unreachable (`tests/conftest.py:38`).
- Failure: `tests/test_agent.py::test_api_agent_trace_not_found` (`tests/test_agent.py:297`) raises `psycopg.errors.ConnectionTimeout` because no PostgreSQL is available for the route query.
- `python -m ruff check .` → `All checks passed!`

## What works (defendable)

- Manifest validation and chunking are implemented and `python scripts/validate_phase0.py` prints `OK: 8 documents, 15 questions, 8 unique doc IDs`; permission handling accepts `synthetic`, `cleared`, and licensed `public_domain` rows (`app/ingest.py:80,349`; `app/permissions.py:10,17`; `app/chunking.py:100`).
- The search/answer stack is wired end to end for PostgreSQL with pgvector: local embeddings feed vector, full-text, and hybrid retrieval, and answers are extractive with citation validation and abstention (`app/search.py:13,63`; `app/hybrid_search.py:26`; `app/answer.py:60,159`).
- The agent loop is bounded to at most 4 steps, blocks duplicate calls, executes 5 tools, persists `agent_runs`/`agent_steps`, and selects a deterministic heuristic planner when `GROQ_API_KEY` is absent (`app/agent.py:431,451,580`; `app/agent_planner.py:515`; `app/agent_tools.py:21`; `db/migrations/006_agent_trace.sql:1`).
- All GraphRAG stages are implemented with CLI entry points and heuristic fallbacks, using `leidenalg.find_partition` for single-level community detection in PostgreSQL (`app/graphrag/extraction.py:850`; `app/graphrag/resolution.py:588`; `app/graphrag/communities.py:128`; `app/graphrag/summarize.py:564`; `app/graphrag/global_search.py:23`).
- Graph Explorer routes have a 500-node default limit and server-side views; when Neo4j is unreachable `/api/graph/full` returns HTTP 200 with `degraded: true`, empty graph, and a warning (`app/main.py:879,882,953`; `tests/test_graph_explorer.py:193`).

## What does NOT work yet

- The full test suite is not green here: 1 test fails and 40 are skipped without PostgreSQL; DB-backed ingestion, retrieval, agent-trace, and integration paths were not executed in this environment (`tests/conftest.py:38`; `tests/test_agent.py:297`).
- The real Indian corpus has not been ingested or evaluated: only 250 `.txt` files and a manifest exist, so chunk counts, embeddings, and GraphRAG structure for it are unmeasured (`scripts/download_real_india_corpus.py:1`; `corpus/real_india/manifest.csv:1`).
- `LEXGRAPH_CORPUS_MODE=both` does not combine both manifests; it falls through to the synthetic manifest (`app/config.py:9,52`).
- No OCR for scanned PDFs and no multi-user authentication/authorization; optional shared HTTP basic auth can gate the app, but the ingestion permission gate remains the only content-permission enforcement (`app/pdf_extraction.py:35`; `app/permissions.py:17`; `app/main.py:57`).
- Neo4j and live Groq paths were not exercised here: graph APIs degrade to empty/503 responses without Neo4j, Graph Explorer loads Cytoscape.js from `unpkg.com`, and Groq tests use mock transports (`app/main.py:625,879`; `app/templates/graph.html:78`; `tests/test_agent_planner.py:52`).

## How to run

```powershell
# Docker path: starts PostgreSQL/pgvector + Neo4j + app, then migrates and ingests synthetic fixtures.
docker compose up --build   # http://localhost:8000; host Postgres 5433, Neo4j Bolt 7687 (compose.yaml:9,46)

# Local path: the app reads env vars via os.getenv and does not load .env (.env.example:1).
docker compose up -d db     # add `neo4j` if you need graph routes
$env:DATABASE_URL = "postgresql://lexgraph:lexgraph@localhost:5433/lexgraph"
python -m pip install -r requirements.txt
python scripts/migrate.py
python -m app.ingest --manifest corpus/manifest.csv
uvicorn app.main:app --port 8000
```

`DATABASE_URL` defaults to port 5432 in code (`app/config.py:15`), while Compose maps host port 5433 (`compose.yaml:9`). With no `GROQ_API_KEY`, the agent and GraphRAG use deterministic heuristic fallbacks (`app/agent_planner.py:515`; `app/graphrag/extraction.py:473`).

## Deployment

The production runbook is [`docs/deploy.md`](docs/deploy.md).

**Docker Compose (VPS or any Docker host):**

```bash
cp .env.production.example .env      # fill in DOMAIN, passwords, basic-auth hash
docker compose -f compose.prod.yaml up -d --build

# optional graph explorer (Neo4j is not required for search/answer/GraphRAG)
docker compose -f compose.prod.yaml --profile graph up -d neo4j
```

Caddy terminates TLS, enforces HTTP basic auth, and is the only service exposed
to the internet; PostgreSQL and Neo4j stay on the internal Docker network. The
app container runs migrations, ingests `INGEST_MANIFEST` (default: synthetic
fixtures), then starts uvicorn (`Dockerfile:21`).

**Free hosting (~$0):** [`render.yaml`](render.yaml) is a Render Blueprint that
uses the native Python runtime (no Docker). Startup runs migrations + uvicorn
only and intentionally skips ingestion; use a free external pgvector database
(Neon or Supabase) for `DATABASE_URL` (`render.yaml:16,20,24`). Create the
Blueprint, set `DATABASE_URL`, `APP_BASIC_AUTH_PASSWORD`, and optionally
`GROQ_API_KEY` / `NEO4J_*` (Neo4j Aura), then seed a fresh database once:

```bash
python -m app.ingest --manifest corpus/manifest.csv
```

Hugging Face Spaces + Neon, Oracle Always Free, and other free options are
documented in [`docs/deploy.md`](docs/deploy.md#8-free-hosting-options-0).
In-app basic auth is a single shared credential via `APP_BASIC_AUTH_USER` /
`APP_BASIC_AUTH_PASSWORD`, disabled when either is empty; `/health` stays
public for health checks (`app/main.py:57-96`; `app/config.py:64-65`).
`compose.prod.yaml` authenticates at Caddy instead.

## Architecture

```text
Browser: Jinja pages (/search, /chat, /agent, /documents, /graph) + static/graph.js
   |  HTTP (security headers: app/main.py:57)
FastAPI app/main.py -- 22 routes (7 HTML, 15 API/health)
   |                |                         |                    |
   v                v                         v                    v
PostgreSQL 16   Neo4j 5 (optional)      AgentRunner          GraphRAG CLI pipeline
pgvector + FTS  CITES / RELATES_TO     planner + 5 tools    extraction -> resolution
canonical store projection/reconcile   traces + guardrails  -> Leiden -> summaries
   ^                ^                         |                    |
   |                |                         v                    v
   +-- app/ingest.py <-- manifest CSV   Groq HTTP API (optional; heuristic fallback)
       permission gate, chunking, SHA-256
       FastEmbed ONNX embeddings (384-d, local)
```

## Limitations

- The synthetic corpus is 8 fictional arbitration fixtures (17 chunks) labelled `SYNTHETIC - NOT A REAL JUDGMENT`; saved GraphRAG reports are small transitional measurements, not evidence of legal or thematic quality (`app/config.py:69`; `reports/graphrag-evaluation.json`).
- Retrieval and routing checks in `reports/` cover synthetic fixtures only; they are not a legal-accuracy benchmark or LLM evaluation.
- The app has no multi-user accounts/access control, OCR, or rate limiting; optional shared HTTP basic auth is off by default and `/health` is always public, and the ingestion permission gate is not runtime authorization (`app/permissions.py:17`; `app/main.py:57`).
- PostgreSQL is required for all search, document, answer, and agent routes; Neo4j is optional and degrades graph endpoints (`app/main.py:381,625,879`; `compose.yaml:2`).
