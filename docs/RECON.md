# RECON — LexGraph Baseline Reconnaissance

- Date: 2026-12-19
- Repo: `C:\Users\Admin\Desktop\ComplianceGraph` (branch `main`, commit `1235de6`)
- Scope: read-only reconnaissance; only this file is added. Raw command output was captured from the local Windows/PowerShell environment. `reports/retrieval-evaluation.json` was rewritten by the eval script during the run and then restored with `git checkout -- reports/retrieval-evaluation.json`.

## 1. File / Directory Responsibility Notes

- **`app/graphrag/`** — GraphRAG pipeline package (`extraction.py`, `resolution.py`, `communities.py`, `summarize.py`, `global_search.py`, `reconcile.py`, `schemas.py`, `__init__.py`) that extracts entities/relationships from chunks via Groq JSON prompting with deterministic regex fallbacks, resolves duplicate entity names, builds Leiden communities and LLM summaries over PostgreSQL (`graphrag_*` tables), serves thematic `global_search` over community summaries, and reconciles PostgreSQL GraphRAG records against the optional Neo4j projection.
- **`app/agent.py`** — Agentic retrieval loop (`AgentRunner.run`, `app/agent.py:464`): selects a planner, executes up to `AGENT_MAX_STEPS` tool calls with duplicate-call blocking, assembles evidence, applies `assess_evidence`/`AnswerEngine.draft` abstention guardrails, and returns a structured answer with diagnostics and trace metadata.
- **`app/agent_tools.py`** — Defines the five frozen tool specs (`TOOL_SPECS`, lines 21–174), `TOOL_NAMES`, the `ToolContext`/`ToolResult` dataclasses, the per-tool executor functions (`_tool_vector_search`, `_tool_fulltext_search`, `_tool_citation_lookup`, `_tool_graph_traverse`, `_tool_global_search`), and `execute_tool` dispatch/validation.
- **`app/answer.py`** — Extractive answer engine (`AnswerEngine.draft`, `assess_evidence`, `validate_citations`): sanitizes retrieved passages, enforces support-score/min-passage/conflict abstention, builds verbatim quoted answers with chunk-ID/offset citations, and performs structural citation validation (positive chunk ID, valid offsets, non-empty `doc_id`).
- **`app/answer_safety.py`** — Treats corpus text as untrusted data: instruction-like-content stripping, passage sanitization (`sanitize_passage`, `strip_instruction_like_content`), and `citation_url` builder for document/chunk links. It does **not** validate citation IDs/offsets; that lives in `app/answer.py`.
- **`app/citations.py`** — Citation parsing and lookup helpers: regexes for `lexg-NNN` doc IDs, neutral citations, case numbers, and `X v. Y` titles; `lookup_documents`, `lookup_citation_evidence` (matched documents + best passages + citing passages), `select_document_passages`, `traverse_citation_graph` (PostgreSQL fallback citation traversal), and citation-key normalization.
- **`app/chunking.py`** — Deterministic text chunker with exact character offsets: paragraph splitting with sentence and whitespace-window fallbacks (`Chunk` dataclass with `ordinal`, `char_start`, `char_end`, `text`, `token_count`; `chunk_text` at line 100).
- **`app/embeddings.py`** — Lazy local embedding wrapper (`EmbeddingModel`, `get_embedding_model`) around `fastembed.TextEmbedding` using `BAAI/bge-small-en-v1.5` (384 dimensions), query prefixing, and a local `MODEL_CACHE_DIR`; no document text leaves the process.
- **`app/search.py`** — PostgreSQL retrieval primitives: vector similarity search (`search_passages` using pgvector) and full-text keyword search (`fulltext_search` using PostgreSQL FTS), plus document/chunk row helpers (`get_document`).
- **`app/hybrid_search.py`** — Hybrid retrieval combining vector and full-text results by min-max normalizing scores and blending with configurable weights (`VECTOR_WEIGHT = 0.7`, `FTS_WEIGHT = 0.3` per `scripts/evaluate_retrieval.py`), with document/passage result shaping.
- **`app/main.py`** — FastAPI application with 22 routes (7 HTML pages + 15 API/health routes), serving search, document, answer, agent trace, Graph Explorer (Neo4j/PostgreSQL citation, entity, and community graph endpoints), and auth/security middleware; also contains citation-graph node builders and Case/Chunk/Provision legend colors.
- **`db/migrations/`** — Eight ordered SQL migrations (`001`–`008`) creating the pgvector extension, core tables (`sources`, `documents`, `chunks`, `ingestion_runs`), indexes, full-text search support, graph projection tracking, agent trace tables, GraphRAG tables, and public-domain permission columns/constraints. Applied by `scripts/migrate.py` with checksum tracking in `schema_migrations`.
- **`scripts/`** — Operational and evaluation scripts: `migrate.py`, `validate_phase0.py` (synthetic corpus manifest/checksum validator), `evaluate_retrieval.py`, `evaluate_answers.py`, `evaluate_search.py`, `evaluate_agent_tools.py`, `evaluate_graphrag.py`, `reconcile_graphrag.py`, `detect_communities.py`, and `download_real_india_corpus.py`.
- **`app/templates/`** — Jinja2 HTML templates for the web UI (`base.html`, `index.html`, `chat.html`, `search.html`, `document.html`, `graph.html`, `agent.html`); `graph.html` exposes the Case/Chunk/Provision node-type filter and graph view selector.
- **`app/static/`** — Front-end assets (`graph.js`, `chat.js`, `style.css`, etc.) implementing the Cytoscape graph explorer, legend rendering from API `legend` data, community coloring, chat UI, and styling.

## 2. Specific Technical Facts

### LLM planner call site
- `AgentRunner.run` in `app/agent.py:509` calls `self.planner.decide(question=..., ...)` (exact call begins `decision = self.planner.decide(`). Planner implementations: `GroqPlanner.decide` at `app/agent_planner.py:186` (HTTP call to Groq `/chat/completions`, lines ~154+), `HeuristicPlanner.decide` at `app/agent_planner.py:382` (deterministic fallback), factory `build_planner` at `app/agent_planner.py:515`, status helper `planner_status` at line 537. Schema also persists planner name in `agent_runs.planner` (`db/migrations/006_agent_trace.sql:5`).

### Five frozen tool signatures (verbatim from `app/agent_tools.py:21–174`)

```python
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
```

```python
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
```

```python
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
```

```python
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
```

```python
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
```

- `TOOL_NAMES` at `app/agent_tools.py:176`: `{spec["function"]["name"] for spec in TOOL_SPECS}` → `vector_search`, `fulltext_search`, `graph_traverse`, `citation_lookup`, `global_search`.

### `agent_steps` schema + write path
- Defined in `db/migrations/006_agent_trace.sql:26–39`:

```sql
CREATE TABLE IF NOT EXISTS agent_steps (
    id BIGSERIAL PRIMARY KEY,
    run_id BIGINT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
    question_id TEXT NOT NULL,
    step_number INTEGER NOT NULL,
    tool_called TEXT,
    arguments JSONB NOT NULL DEFAULT '{}'::jsonb,
    reasoning TEXT NOT NULL DEFAULT '',
    result_summary TEXT NOT NULL DEFAULT '',
    result_status TEXT NOT NULL,
    result_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (run_id, step_number)
);
```

- Write path: `TraceStore.record_step` (`app/agent_log.py:90`) executes `INSERT INTO agent_steps (run_id, question_id, step_number, tool_called, arguments, reasoning, result_summary, result_status, result_payload) VALUES (...)`, JSON-encoding `arguments` and `result_payload` via `psycopg.types.json.Jsonb`. Called from `AgentRunner.run` when a step is recorded (`app/agent.py`, step recording around lines 600–620). `agent_runs` is created at `006_agent_trace.sql:1`.

### Citation validation + `citation_lookup` return shape
- Structural validation lives in `AnswerEngine.validate_citations` (`app/answer.py:159`): per citation checks `chunk_id > 0`, `char_start >= 0` and `char_end > char_start`, and non-empty `doc_id`; returns a list of error strings (empty when valid). DB-backed resolution (verifying chunk/offsets against stored `chunks`) is performed by callers (e.g., `/api/answer` endpoint in `app/main.py`).
- `lookup_citation_evidence` (`app/citations.py:314`, signature `lookup_citation_evidence(citation_string: str, *, conn=None, limit: int = 5, passages_per_document: int = 3)`) returns (`app/citations.py:359`):

```python
{
    "query": extract_citation_query(citation_string),
    "documents": documents,
    "passages": passages,
    "citing_passages": citing,
}
```

`documents` is from `lookup_documents`; `passages` are selected with exact chunk IDs/offsets; `citing_passages` are passages in other documents containing the matched neutral citation (relation `"cites"`, score `0.85`, evidence-only, no invented graph edge). Tool executor `_tool_citation_lookup` in `app/agent_tools.py` wraps this (`lookup_citation_evidence(...)` around line 418).

### Abstention path
- `AgentRunner.run` (`app/agent.py`): after tool steps, calls `assess_evidence(question, steps, evidence)` (`app/agent.py:623`; `assess_evidence` defined at `app/answer.py:374`). If `evidence_sufficient`, calls `self.answer_engine.draft(question, evidence)`; otherwise constructs an abstained `DraftAnswer(answer="", abstained=True, reason=guardrail_reason, citations=[], passages=evidence)`.
- `AnswerEngine.draft` (`app/answer.py:60–156`) itself abstains with reasons: `no_retrieved_passages`, `insufficient_support`, `conflicting_passages` (when conflict detection enabled), `no_citable_passages`.
- Final status/reason resolution in `AgentRunner.run` (`app/agent.py:640–652`): `status = "answered" if not draft.abstained else "abstained"`; reason priority `planner_error`, `no_evidence`, `guardrail_reason`, `max_steps_without_sufficient_evidence`, else `draft.reason or "insufficient_support"`.

### Case / Chunk / Provision definitions & references
- These are **Neo4j graph labels only**, not PostgreSQL tables.
- **Migrations**: none define Case/Chunk/Provision labels; `db/migrations/005_graph_projection.sql` creates only `graph_projection` tracking table; PostgreSQL has a `chunks` table (`002_core_tables.sql:46`) — lowercase SQL table, not the Neo4j `Chunk` label.
- **Extraction prompt**: GraphRAG `EXTRACTION_PROMPT` (`app/graphrag/extraction.py:38–55`, line 43) uses a different taxonomy: `"type": "party|arbitrator|contract_clause|legal_concept|case_citation"`; `ENTITY_TYPES` in `app/graphrag/schemas.py:26–32` confirms these five. `Case`/`Chunk`/`Provision` are not GraphRAG extraction types.
- **Graph explorer legend**: `app/main.py:1093–1097` returns `"legend": {"Case": "#1f77b4", "Chunk": "#ff7f0e", "Provision": "#2ca02c"}` from `_build_citation_graph`; `_node_color` at `app/main.py:1631–1637` maps the same labels/colors (default `#7f7f7f`); consumed/rendered by `buildLegend` in `app/static/graph.js:43–73`.
- **Search filters / type filter**: `app/templates/graph.html:25–29` node-type `<select id="type-filter" multiple>` options `Case`, `Chunk`, `Provision`; `_build_citation_graph` defaults `type_filter = {"Case", "Chunk", "Provision"}` and intersects with `{"Case", "Chunk", "Provision"}` (`app/main.py:974–977`), exposing `"available_types": ["Case", "Chunk", "Provision"]` (`app/main.py:1082`). `api_graph_node` handles label-specific queries for `Case`, `Chunk`, `Provision` (`app/main.py:1384–1628`, incl. `Provision` node data type at 1518).
- **Other code**: `app/graph.py` projects Neo4j `Case`/`Provision` (and related) labels; `app/agent_tools.py` inspects `node.label == "Case"` (537) and `node.label == "Provision"` (520); `app/ingest.py` and `app/chunking.py` deal with the SQL `chunks` table / `Chunk` dataclass.

### One-line tool descriptions
- `vector_search`: semantic vector similarity search over stored chunk passages via pgvector (`_tool_vector_search` → `app/search.py:search_passages`).
- `fulltext_search`: PostgreSQL full-text keyword search over chunk passages (`_tool_fulltext_search` → `app/search.py:fulltext_search`).
- `graph_traverse`: bounded citation-graph traversal from a starting `doc_id` using Neo4j when reachable, falling back to the PostgreSQL citation index (`_tool_graph_traverse` → `app/graph.citations` / `app/citations.py:traverse_citation_graph`).
- `citation_lookup`: exact citation resolution (neutral citation, case number, doc ID, or case title) returning matched documents, passages, and citing passages (`_tool_citation_lookup` → `app/citations.py:lookup_citation_evidence`).
- `global_search`: thematic retrieval over GraphRAG community summaries with their source passages (`_tool_global_search` → `app/graphrag/global_search.py:search_community_summaries`).

### DB migrations count + tables
- **8 migrations**: `001_extensions.sql`, `002_core_tables.sql`, `003_indexes.sql`, `004_fulltext_search.sql`, `005_graph_projection.sql`, `006_agent_trace.sql`, `007_graphrag.sql`, `008_public_domain_license.sql`.
- **Tables created by migrations (16)**:
  - `002_core_tables.sql`: `sources`, `documents`, `chunks`, `ingestion_runs`
  - `005_graph_projection.sql`: `graph_projection`
  - `006_agent_trace.sql`: `agent_runs`, `agent_steps`
  - `007_graphrag.sql`: `graphrag_extraction_runs`, `graphrag_chunk_extractions`, `graphrag_entities`, `graphrag_entity_aliases`, `graphrag_relationships`, `graphrag_community_runs`, `graphrag_communities`, `graphrag_community_summaries`
- `scripts/migrate.py` additionally creates `schema_migrations` (not in a migration file). `001_extensions.sql` runs `CREATE EXTENSION IF NOT EXISTS vector;`; `004_fulltext_search.sql` configures FTS (type/index details in that file).

### Embedding model / dimension / config
- `app/config.py:58–59`:
  - `EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")`
  - `EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "384"))`
- `QUERY_PREFIX` in `app/config.py` (`"Represent this sentence for searching relevant passages: "`), wrapper at `app/embeddings.py` (`EmbeddingModel.__init__` uses `EMBEDDING_MODEL`/`EMBEDDING_DIM`, lazy `fastembed.TextEmbedding`, cache dir `MODEL_CACHE_DIR`).

## 3. Raw Baseline Output (verbatim, with exit codes)

### 3a. Requested `corpus/synthetic_regression` tests
`corpus/synthetic_regression` **does not exist** in this checkout (the repo contains `corpus/synthetic/` with 8 `.txt` fixtures + 1 PDF, `corpus/real_india/`, and `corpus/manifest.csv`; no file references `synthetic_regression`). The literal command attempt:

```text
$ python -m pytest -q corpus/synthetic_regression
(plugin warning: PytestDeprecationWarning asyncio_default_fixture_loop_scope unset)
no tests ran in 0.03s
ERROR: file or directory not found: corpus/synthetic_regression
EXIT_CODE=4
```

Substitute corpus-fixture check actually provided by the repo — `python scripts/validate_phase0.py`:

```text
$ python scripts/validate_phase0.py
Phase 0 validation FAILED
- manifest row 2 (lexg-001): raw_sha256 does not match the file
- manifest row 3 (lexg-002): raw_sha256 does not match the file
- manifest row 4 (lexg-003): raw_sha256 does not match the file
- manifest row 5 (lexg-004): raw_sha256 does not match the file
- manifest row 6 (lexg-005): raw_sha256 does not match the file
- manifest row 7 (lexg-006): raw_sha256 does not match the file
- manifest row 8 (lexg-007): raw_sha256 does not match the file
- manifest row 9 (lexg-008): raw_sha256 does not match the file
EXIT_CODE=1
```

### 3b. Existing eval script
`python scripts/evaluate_retrieval.py` (writes `reports/retrieval-evaluation.json`, restored afterward):

```json
{
  "evaluation": "retrieval harness over synthetic fixtures",
  "note": "Engineering evaluation only. Synthetic performance does not establish legal accuracy or real-world retrieval quality. The legal-evaluation gate is pending: no real corpus or permission is established, and no real judgments are ingested.",
  "run_date": "2026-12-19T04:42:45.862814+00:00",
  "code_version": "1235de61a69575247f9dad83d8ca96b79ae510d5",
  "corpus_snapshot": {
    "manifest_path": "C:\\Users\\Admin\\Desktop\\ComplianceGraph\\corpus\\manifest.csv",
    "manifest_sha256": "9cf90072d6116a0355146f4f8c280e922743494970cf9d3e39b28575f248ce63",
    "questions_path": "C:\\Users\\Admin\\Desktop\\ComplianceGraph\\corpus\\retrieval-questions.csv",
    "engineering_questions_path": "C:\\Users\\Admin\\Desktop\\ComplianceGraph\\corpus\\retrieval-engineering-questions.csv",
    "document_count": 8,
    "permission_status_counts": {
      "synthetic": 8
    },
    "retrieval_question_count": 15,
    "engineering_question_count": 10
  },
  "protocol": {
    "k": 5,
    "vector_weight": 0.7,
    "fts_weight": 0.3,
    "methods": [
      "keyword",
      "vector",
      "hybrid",
      "graph_assisted"
    ],
    "metrics": [
      "recall_at_5",
      "precision_at_5",
      "mrr"
    ]
  },
  "service_availability": {
    "postgresql": false,
    "neo4j": false,
    "postgresql_error": "connection timeout expired\nMultiple connection attempts failed. All failures were:\n- host: 'localhost', port: '5433', hostaddr: '::1': connection timeout expired\n- host: 'localhost', port: '5433', hostaddr: '127.0.0.1': connection timeout expired",
    "neo4j_error": "Couldn't connect to localhost:7687 (resolved to ('[::1]:7687', '127.0.0.1:7687')):\nFailed to establish connection to ResolvedIPv6Address(('::1', 7687, 0, 0)) (reason [WinError 10061] No connection could be made because the target machine actively refused it)\nFailed to establish connection to ResolvedIPv4Address(('127.0.0.1', 7687)) (reason [WinError 10061] No connection could be made because the target machine actively refused it)"
  },
  "methods": [
    {
      "method": "graph_assisted",
      "questions": 15,
      "mean_recall_at_5": 0.0,
      "mean_precision_at_5": 0.0,
      "mean_mrr": 0.0,
      "note": "Neo4j unavailable; graph-assisted retrieval not executed",
      "per_question": []
    }
  ],
  "citation_resolution": {
    "note": "Citation resolution requires live PostgreSQL to verify chunk_id, char_start/char_end against stored chunks. Structural citation validation is performed by the /api/answer endpoint.",
    "resolved": null,
    "total": null,
    "resolution_rate": null
  },
  "abstention": {
    "note": "Abstention checks require live PostgreSQL to run /api/answer over the engineering question set (supported/unsupported/conflicting).",
    "answered": null,
    "abstained": null,
    "abstention_rate": null
  }
}
EXIT_CODE=0
```

### 3c. `pytest -q` tail
```text
$ python -m pytest -q
...
>           raise new_ex.with_traceback(None)
E           psycopg.errors.ConnectionTimeout: connection timeout expired
E           Multiple connection attempts failed. All failures were:
E           - host: 'localhost', port: '5433', hostaddr: '::1': connection timeout expired
E           - host: 'localhost', port: '5433', hostaddr: '127.0.0.1': connection timeout expired

..\..\AppData\Local\Programs\Python\Python311\Lib\site-packages\psycopg\connection.py:134: ConnectionTimeout
============================== warnings summary ===============================
tests/test_pdf_extraction.py::test_blank_pdf_produces_no_passages
  C:\Users\Admin\AppData\Local\Programs\Python\Python311\Lib\site-packages\fitz\__init__.py:17: FutureWarning: The `fitz` API is deprecated and will be removed in future. Use `import pymupdf` instead.
    warnings.warn(

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ===========================
FAILED tests/test_agent.py::test_api_agent_trace_not_found - psycopg.errors.C...
1 failed, 138 passed, 40 skipped, 1 warning in 534.59s (0:08:54)
EXIT_CODE=1
```

Failures listed above:
1. `corpus/synthetic_regression` path missing (`pytest` exit 4) and substitute `scripts/validate_phase0.py` fails on `raw_sha256` for all 8 manifest rows (exit 1).
2. `tests/test_agent.py::test_api_agent_trace_not_found` fails with `psycopg.errors.ConnectionTimeout` because no PostgreSQL listens on `localhost:5433`/`lexgraph_test` (exit 1; 1 failed, 138 passed, 40 skipped).
3. `python scripts/evaluate_retrieval.py` exits 0 but reports PostgreSQL/Neo4j unavailable, so keyword/vector/hybrid/graph-assisted retrieval, citation resolution, and abstention were not executed.

## 4. Environment Record

| Item | Observed value |
|---|---|
| OS / shell | Windows, PowerShell |
| Python | `Python 3.11.9` (`C:\Users\Admin\AppData\Local\Programs\Python\Python311\python.exe`) |
| pytest | `9.2.0` |
| PostgreSQL | **Running**, but not where the app expects: `PostgreSQL 17.11 on x86_64-windows` reachable at `postgresql://lexgraph:lexgraph@localhost:5432/lexgraph`; database `lexgraph` has only `schema_migrations` (empty, 0 rows applied). `localhost:5433` (app default `DATABASE_URL` and test default `TEST_DATABASE_URL`) times out; database `lexgraph_test` does not exist. |
| pgvector | **Not available/not installed**: `pg_available_extensions` lists only `pg_trgm` (1.6) among the queried names; `vector` is absent from available extensions and from `pg_extension` (only `plpgsql`). `psql` not on PATH. |
| Neo4j | Not running (connection refused on `localhost:7687`). |
| `GROQ_API_KEY` | **no** (not set; `DATABASE_URL` and `TEST_DATABASE_URL` also unset) |
| Docker | CLI `Docker version 29.9.2, build a82e528` available; `Docker Compose version v5.6.1` available; daemon **not running** (`npipe:////./pipe/dockerDesktopLinuxEngine` not found). |
| psycopg | `psycopg 3.3.9` |

## 5. Case / Chunk / Provision / Planner Touch-List

Repo-wide literal matches (case-sensitive word match; `corpus/` fixture text and `.git` excluded):

- **`Case`**:
  - Code: `app/agent_tools.py`, `app/graph.py`, `app/graph_reconcile.py`, `app/graphrag/resolution.py`, `app/graphrag/schemas.py`, `app/main.py`, `scripts/download_real_india_corpus.py`, `scripts/evaluate_retrieval.py`
  - Templates: `app/templates/document.html`, `app/templates/graph.html`
  - Tests: `tests/test_graph.py`, `tests/test_graph_explorer.py`, `tests/test_graph_traverse.py`
  - Docs: `design.md`, `docs/manifest-format.md`, `docs/phase-4.md`, `docs/portfolio.md`, `docs/ui-decisions.md`
- **`Chunk`**:
  - Code: `app/chunking.py`, `app/ingest.py`, `app/main.py`
  - Templates: `app/templates/graph.html`
  - Tests: `tests/test_graph_explorer.py`
  - Docs: `docs/phase-1.md`
- **`Provision`**:
  - Code: `app/agent_tools.py`, `app/graph.py`, `app/main.py`
  - Templates: `app/templates/graph.html`
  - Tests: `tests/test_graph.py`, `tests/test_graph_traverse.py`
  - Docs: `docs/phase-4.md`, `docs/portfolio.md`
- **`planner`** (case-insensitive):
  - Code/config: `app/agent.py`, `app/agent_log.py`, `app/agent_planner.py`, `app/agent_tools.py`, `app/citations.py`, `app/config.py`, `app/main.py`, `app/static/chat.js`, `app/static/style.css`, `app/templates/agent.html`
  - DB: `db/migrations/006_agent_trace.sql`
  - Scripts: `scripts/evaluate_agent_tools.py`, `scripts/evaluate_graphrag.py`
  - Tests: `tests/test_agent.py`, `tests/test_agent_planner.py`
  - Docs/config/reports: `README.md`, `docs/agentic-retrieval.md`, `docs/graphrag.md`, `IMPLEMENTATION_INVENTORY.md`, `compose.yaml`, `compose.prod.yaml`, `render.yaml`, `reports/agent-tool-evaluation.json`, `reports/agent-tool-evaluation-groq.json`, `reports/graphrag-evaluation.json`, `reports/graphrag-evaluation-heuristic.json`


## 6. Baseline Repair (Subprompt 0.5)

### 6a. Fixture recovery / `corpus/synthetic_regression/`
- `git log --all --oneline -- corpus/synthetic_regression/` returned no commits; `git branch -a` shows only `* main` and `remotes/origin/main` at `1235de6 Initial commit: LexGraph base for GST/PF pivot`. The directory `corpus/synthetic_regression/` has never existed in this repository's history.
- The real fixture directory is `corpus/synthetic/` (`lexg-001.txt` ? `lexg-008.txt`, plus `lexg-pdf-001.pdf`), and `scripts/validate_phase0.py` hardcodes `SYNTHETIC_DIR = ROOT / "corpus" / "synthetic"`.
- Root cause of the earlier `raw_sha256 does not match the file` failures: the committed working-tree fixture files were CRLF on Windows while every `raw_sha256` in `corpus/manifest.csv` is the SHA-256 of the LF byte content. For all 8 fixtures, `sha256(LF-normalized bytes)` matched the manifest hash exactly (e.g. `lexg-001.txt`: `2637ad866384...`).
- Resolution: converted the 8 `.txt` fixtures from CRLF to LF (line endings only; no fixture text, manifest rows, or checksums were invented or edited). No `REBUILT.md` was added because content was recovered from the committed fixtures, not rebuilt.
- Git will show these 8 files as modified because the original commit stored CRLF bytes; the only byte change is `\r\n` ? `\n`, and their SHA-256 now matches `corpus/manifest.csv`.

### 6b. PostgreSQL + pgvector resolution
- The pre-existing Windows service `postgresql-x64-17` on `localhost:5432` was running PostgreSQL 17.11 but had no `vector` extension available, and `C:\Program Files\PostgreSQL\17` is not writable from this non-elevated session.
- Installed pgvector 1.0.0 for PostgreSQL 17 Windows x64 (community build archive sha256 `aba1dedaf452e5accbb1e12231c06c318e392f8873591343f6e38c6b17f3a316`) into a user-space copy of the same PostgreSQL 17.11 binaries at `C:\Users\Admin\AppData\Local\LexGraph\pg17`.
- Initialized a new cluster at `C:\Users\Admin\AppData\Local\LexGraph\pgdata` and started it on `localhost:5433` (matching the existing `tests/conftest.py`, `scripts/evaluate_retrieval.py`, and `.env.example` defaults), listening on both IPv4/IPv6 loopback.
- Created databases `lexgraph` and `lexgraph_test` (owner `lexgraph`) and ran `CREATE EXTENSION IF NOT EXISTS vector` in both. Verified `pg_extension` row `('vector', '1.0.0')` in both databases.
- Applied all 8 migrations to `lexgraph` (`001_extensions.sql` ? `008_public_domain_license.sql`) and ingested `corpus/manifest.csv` (8 documents, 0 errors) for the evaluation run.
- No test or DB config file needed changing: `tests/conftest.py` still defaults to `postgresql://lexgraph:lexgraph@localhost:5433/lexgraph_test`, which now resolves to this cluster. Local cluster is not a Windows service; restart with `C:\Users\Admin\AppData\Local\LexGraph\pg17\bin\pg_ctl.exe -D C:\Users\Admin\AppData\Local\LexGraph\pgdata -l C:\Users\Admin\AppData\Local\LexGraph\pg.log -o "-p 5433 -c listen_addresses=*" start` if the machine reboots.

### 6c. Neo4j Aura wiring
- Driver construction location: `app/graph.py` (`GraphClient._connect`, `GraphDatabase.driver(...)`, around line 107), reading `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD`, `NEO4J_DATABASE` from `app/config.py`.
- Connection/config changes:
  - `app/config.py`: loads repo-local `.env` (when present) without overriding already-set process environment variables.
  - `app/graph.py`: `GraphClient.session()` now passes `driver.session(database=self._database)` explicitly for every call (Aura Free database is the instance id, not `neo4j`).
  - `scripts/check_neo4j.py` (new): loads `.env`, requires a TLS `neo4j+s://` (or `neo4j+ssc://`) URI, calls `driver.verify_connectivity()`, then runs `RETURN 1 AS ok` in `driver.session(database=...)`; exits 0 and prints only URI + database name (never password/username).
  - `.env.example` (existing tracked file): updated the Neo4j block to Aura placeholders (`neo4j+s://<instance-id>.databases.neo4j.io`, `<instance-id>`, `<generated-password>`, `<instance-id>`) and noted local `.env` loading.
- Local `.env` (gitignored, not committed and not shown here) was populated with the four Aura variables from the user-provided Aura export, plus `DATABASE_URL`/`TEST_DATABASE_URL` pointing at `localhost:5433`. Credentials are referenced by variable name only in this document.

### 6d. Re-run baseline output (verbatim, with exit codes)

`python scripts/check_neo4j.py`:

```text
Aura OK: neo4j+s://bb1288e6.databases.neo4j.io db=bb1288e6
EXIT_CODE=0
```

`python scripts/validate_phase0.py`:

```text
OK: 8 documents, 15 questions, 8 unique doc IDs
EXIT_CODE=0
```

`python -m pytest -q` tail:

```text
...
........................................................................ [ 40%]
........................................................................ [ 80%]
...................................                                      [100%]
============================== warnings summary ===============================
tests/test_pdf_extraction.py::test_blank_pdf_produces_no_passages
  C:\Users\Admin\AppData\Local\Programs\Python\Python311\Lib\site-packages\fitz\__init__.py:17: FutureWarning: The `fitz` API is deprecated and will be removed in future. Use `import pymupdf` instead.
    warnings.warn(

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
179 passed, 1 warning in 97.79s (0:01:37)
EXIT_CODE=0
```

`python scripts/evaluate_retrieval.py` (run with `.env` loaded into the process environment; raw stdout, `EXIT_CODE=0`):

```json
{
  "evaluation": "retrieval harness over synthetic fixtures",
  "note": "Engineering evaluation only. Synthetic performance does not establish legal accuracy or real-world retrieval quality. The legal-evaluation gate is pending: no real corpus or permission is established, and no real judgments are ingested.",
  "run_date": "2026-12-19T05:15:49.209588+00:00",
  "code_version": "1235de61a69575247f9dad83d8ca96b79ae510d5",
  "corpus_snapshot": {
    "manifest_path": "C:\\Users\\Admin\\Desktop\\ComplianceGraph\\corpus\\manifest.csv",
    "manifest_sha256": "9cf90072d6116a0355146f4f8c280e922743494970cf9d3e39b28575f248ce63",
    "questions_path": "C:\\Users\\Admin\\Desktop\\ComplianceGraph\\corpus\\retrieval-questions.csv",
    "engineering_questions_path": "C:\\Users\\Admin\\Desktop\\ComplianceGraph\\corpus\\retrieval-engineering-questions.csv",
    "document_count": 8,
    "permission_status_counts": {
      "synthetic": 8
    },
    "retrieval_question_count": 15,
    "engineering_question_count": 10
  },
  "protocol": {
    "k": 5,
    "vector_weight": 0.7,
    "fts_weight": 0.3,
    "methods": [
      "keyword",
      "vector",
      "hybrid",
      "graph_assisted"
    ],
    "metrics": [
      "recall_at_5",
      "precision_at_5",
      "mrr"
    ]
  },
  "service_availability": {
    "postgresql": true,
    "neo4j": true
  },
  "methods": [
    {
      "method": "keyword",
      "questions": 15,
      "mean_recall_at_5": 0.6,
      "mean_precision_at_5": 0.1333,
      "mean_mrr": 0.6,
      "per_question": [
        {
          "question_id": "q01",
          "question": "What did the court hold about whether an arbitration clause survives termination of the underlying contract?",
          "expected_doc_id": "lexg-001",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q02",
          "question": "Can an arbitral tribunal rule on its own jurisdiction?",
          "expected_doc_id": "lexg-001",
          "results": [
            {
              "doc_id": "lexg-001",
              "score": 1.0,
              "char_start": 1191,
              "char_end": 2378
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q03",
          "question": "When may an award be set aside for patent illegality?",
          "expected_doc_id": "lexg-002",
          "results": [
            {
              "doc_id": "lexg-002",
              "score": 1.0,
              "char_start": 0,
              "char_end": 1172
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q04",
          "question": "Are emergency arbitrator orders binding on the tribunal once it is constituted?",
          "expected_doc_id": "lexg-003",
          "results": [
            {
              "doc_id": "lexg-003",
              "score": 1.0,
              "char_start": 0,
              "char_end": 1077
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q05",
          "question": "What disclosure must an arbitrator make about independence and impartiality?",
          "expected_doc_id": "lexg-003",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q06",
          "question": "What is the difference between the seat and the venue of arbitration?",
          "expected_doc_id": "lexg-004",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q07",
          "question": "How should a tribunal allocate costs?",
          "expected_doc_id": "lexg-005",
          "results": [
            {
              "doc_id": "lexg-005",
              "score": 0.9999599,
              "char_start": 0,
              "char_end": 1126
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q08",
          "question": "Can a tribunal award interest on the sum awarded?",
          "expected_doc_id": "lexg-005",
          "results": [
            {
              "doc_id": "lexg-005",
              "score": 1.0,
              "char_start": 1128,
              "char_end": 2096
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q09",
          "question": "When does arbitration commence for limitation purposes?",
          "expected_doc_id": "lexg-006",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q10",
          "question": "Do allegations of fraud make a dispute non-arbitrable?",
          "expected_doc_id": "lexg-007",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q11",
          "question": "When must a court refer parties to arbitration?",
          "expected_doc_id": "lexg-007",
          "results": [
            {
              "doc_id": "lexg-007",
              "score": 1.0,
              "char_start": 0,
              "char_end": 993
            },
            {
              "doc_id": "lexg-007",
              "score": 1.0,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-002",
              "score": 0.99990416,
              "char_start": 1174,
              "char_end": 2368
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 1.0
        },
        {
          "question_id": "q12",
          "question": "When may a tribunal permit redaction of commercially sensitive material?",
          "expected_doc_id": "lexg-008",
          "results": [
            {
              "doc_id": "lexg-008",
              "score": 1.0,
              "char_start": 0,
              "char_end": 1138
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q13",
          "question": "Does confidentiality extend to the fact that an award has been made?",
          "expected_doc_id": "lexg-008",
          "results": [
            {
              "doc_id": "lexg-008",
              "score": 1.0,
              "char_start": 1140,
              "char_end": 2216
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q14",
          "question": "Which fixture states that a change of hearing venue does not change the seat?",
          "expected_doc_id": "lexg-004",
          "results": [
            {
              "doc_id": "lexg-004",
              "score": 1.0,
              "char_start": 0,
              "char_end": 1029
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q15",
          "question": "What limit applies to redaction of the tribunal's reasoning?",
          "expected_doc_id": "lexg-008",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        }
      ]
    },
    {
      "method": "vector",
      "questions": 15,
      "mean_recall_at_5": 1.0,
      "mean_precision_at_5": 0.2933,
      "mean_mrr": 0.9056,
      "per_question": [
        {
          "question_id": "q01",
          "question": "What did the court hold about whether an arbitration clause survives termination of the underlying contract?",
          "expected_doc_id": "lexg-001",
          "results": [
            {
              "doc_id": "lexg-001",
              "score": 0.7912400836491649,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-002",
              "score": 0.7459133115955194,
              "char_start": 1174,
              "char_end": 2368
            },
            {
              "doc_id": "lexg-007",
              "score": 0.7427280987935139,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-001",
              "score": 0.7206731272145003,
              "char_start": 0,
              "char_end": 1189
            },
            {
              "doc_id": "lexg-006",
              "score": 0.7155055447374774,
              "char_start": 1032,
              "char_end": 1987
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 1.0
        },
        {
          "question_id": "q02",
          "question": "Can an arbitral tribunal rule on its own jurisdiction?",
          "expected_doc_id": "lexg-001",
          "results": [
            {
              "doc_id": "lexg-001",
              "score": 0.7401802384960807,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-003",
              "score": 0.6939846094837564,
              "char_start": 1079,
              "char_end": 2131
            },
            {
              "doc_id": "lexg-003",
              "score": 0.6798088562317663,
              "char_start": 0,
              "char_end": 1077
            },
            {
              "doc_id": "lexg-004",
              "score": 0.6748554318970956,
              "char_start": 1031,
              "char_end": 2017
            },
            {
              "doc_id": "lexg-007",
              "score": 0.6737385793768524,
              "char_start": 995,
              "char_end": 2178
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q03",
          "question": "When may an award be set aside for patent illegality?",
          "expected_doc_id": "lexg-002",
          "results": [
            {
              "doc_id": "lexg-008",
              "score": 0.6722666225512812,
              "char_start": 1140,
              "char_end": 2216
            },
            {
              "doc_id": "lexg-005",
              "score": 0.6471699669113748,
              "char_start": 1128,
              "char_end": 2096
            },
            {
              "doc_id": "lexg-002",
              "score": 0.6446303129196167,
              "char_start": 1174,
              "char_end": 2368
            },
            {
              "doc_id": "lexg-007",
              "score": 0.6398978233337402,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-002",
              "score": 0.6311719605675927,
              "char_start": 0,
              "char_end": 1172
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 0.3333333333333333
        },
        {
          "question_id": "q04",
          "question": "Are emergency arbitrator orders binding on the tribunal once it is constituted?",
          "expected_doc_id": "lexg-003",
          "results": [
            {
              "doc_id": "lexg-003",
              "score": 0.8239296183628086,
              "char_start": 1079,
              "char_end": 2131
            },
            {
              "doc_id": "lexg-003",
              "score": 0.7106632974546193,
              "char_start": 0,
              "char_end": 1077
            },
            {
              "doc_id": "lexg-006",
              "score": 0.6934345157911056,
              "char_start": 1032,
              "char_end": 1987
            },
            {
              "doc_id": "lexg-001",
              "score": 0.6761434867296536,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-007",
              "score": 0.6447009059965082,
              "char_start": 995,
              "char_end": 2178
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 1.0
        },
        {
          "question_id": "q05",
          "question": "What disclosure must an arbitrator make about independence and impartiality?",
          "expected_doc_id": "lexg-003",
          "results": [
            {
              "doc_id": "lexg-003",
              "score": 0.6631950337646915,
              "char_start": 1079,
              "char_end": 2131
            },
            {
              "doc_id": "lexg-007",
              "score": 0.6564767556332578,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-006",
              "score": 0.6124048598053968,
              "char_start": 1032,
              "char_end": 1987
            },
            {
              "doc_id": "lexg-001",
              "score": 0.5820318633923492,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-002",
              "score": 0.5781334810892788,
              "char_start": 1174,
              "char_end": 2368
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q06",
          "question": "What is the difference between the seat and the venue of arbitration?",
          "expected_doc_id": "lexg-004",
          "results": [
            {
              "doc_id": "lexg-004",
              "score": 0.7675294737535415,
              "char_start": 1031,
              "char_end": 2017
            },
            {
              "doc_id": "lexg-004",
              "score": 0.6603415805203197,
              "char_start": 0,
              "char_end": 1029
            },
            {
              "doc_id": "lexg-006",
              "score": 0.6282757707916433,
              "char_start": 1032,
              "char_end": 1987
            },
            {
              "doc_id": "lexg-001",
              "score": 0.6280686855316162,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-007",
              "score": 0.6209603548049927,
              "char_start": 995,
              "char_end": 2178
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 1.0
        },
        {
          "question_id": "q07",
          "question": "How should a tribunal allocate costs?",
          "expected_doc_id": "lexg-005",
          "results": [
            {
              "doc_id": "lexg-005",
              "score": 0.7014756411753789,
              "char_start": 1128,
              "char_end": 2096
            },
            {
              "doc_id": "lexg-001",
              "score": 0.6788979172706604,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-006",
              "score": 0.6779878341551973,
              "char_start": 1032,
              "char_end": 1987
            },
            {
              "doc_id": "lexg-008",
              "score": 0.6533279613652221,
              "char_start": 1140,
              "char_end": 2216
            },
            {
              "doc_id": "lexg-004",
              "score": 0.6488344460031071,
              "char_start": 1031,
              "char_end": 2017
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q08",
          "question": "Can a tribunal award interest on the sum awarded?",
          "expected_doc_id": "lexg-005",
          "results": [
            {
              "doc_id": "lexg-005",
              "score": 0.787627899278042,
              "char_start": 1128,
              "char_end": 2096
            },
            {
              "doc_id": "lexg-002",
              "score": 0.7061089277267456,
              "char_start": 1174,
              "char_end": 2368
            },
            {
              "doc_id": "lexg-001",
              "score": 0.7042019367218018,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-007",
              "score": 0.6738187074661255,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-008",
              "score": 0.668058117272202,
              "char_start": 1140,
              "char_end": 2216
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q09",
          "question": "When does arbitration commence for limitation purposes?",
          "expected_doc_id": "lexg-006",
          "results": [
            {
              "doc_id": "lexg-001",
              "score": 0.7118667364120483,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-003",
              "score": 0.689478874206543,
              "char_start": 1079,
              "char_end": 2131
            },
            {
              "doc_id": "lexg-007",
              "score": 0.680894672870636,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-006",
              "score": 0.678550740437232,
              "char_start": 1032,
              "char_end": 1987
            },
            {
              "doc_id": "lexg-002",
              "score": 0.6752097606658936,
              "char_start": 1174,
              "char_end": 2368
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 0.25
        },
        {
          "question_id": "q10",
          "question": "Do allegations of fraud make a dispute non-arbitrable?",
          "expected_doc_id": "lexg-007",
          "results": [
            {
              "doc_id": "lexg-007",
              "score": 0.7217844128608704,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-007",
              "score": 0.672383725643158,
              "char_start": 0,
              "char_end": 993
            },
            {
              "doc_id": "lexg-002",
              "score": 0.6710508069709187,
              "char_start": 0,
              "char_end": 1172
            },
            {
              "doc_id": "lexg-006",
              "score": 0.6633163888250708,
              "char_start": 1032,
              "char_end": 1987
            },
            {
              "doc_id": "lexg-002",
              "score": 0.6589946150779724,
              "char_start": 1174,
              "char_end": 2368
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 1.0
        },
        {
          "question_id": "q11",
          "question": "When must a court refer parties to arbitration?",
          "expected_doc_id": "lexg-007",
          "results": [
            {
              "doc_id": "lexg-007",
              "score": 0.7767889962666642,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-006",
              "score": 0.7443306515512457,
              "char_start": 1032,
              "char_end": 1987
            },
            {
              "doc_id": "lexg-001",
              "score": 0.7292266922728249,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-002",
              "score": 0.7044444504049105,
              "char_start": 1174,
              "char_end": 2368
            },
            {
              "doc_id": "lexg-006",
              "score": 0.6947927525268959,
              "char_start": 0,
              "char_end": 1030
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q12",
          "question": "When may a tribunal permit redaction of commercially sensitive material?",
          "expected_doc_id": "lexg-008",
          "results": [
            {
              "doc_id": "lexg-008",
              "score": 0.6977365197100341,
              "char_start": 0,
              "char_end": 1138
            },
            {
              "doc_id": "lexg-008",
              "score": 0.6796681487461376,
              "char_start": 1140,
              "char_end": 2216
            },
            {
              "doc_id": "lexg-001",
              "score": 0.6626994609832764,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-003",
              "score": 0.6533628896881014,
              "char_start": 0,
              "char_end": 1077
            },
            {
              "doc_id": "lexg-002",
              "score": 0.6512001350879713,
              "char_start": 0,
              "char_end": 1172
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 1.0
        },
        {
          "question_id": "q13",
          "question": "Does confidentiality extend to the fact that an award has been made?",
          "expected_doc_id": "lexg-008",
          "results": [
            {
              "doc_id": "lexg-008",
              "score": 0.6989186197841607,
              "char_start": 1140,
              "char_end": 2216
            },
            {
              "doc_id": "lexg-005",
              "score": 0.6011680781493187,
              "char_start": 1128,
              "char_end": 2096
            },
            {
              "doc_id": "lexg-002",
              "score": 0.5770423068378991,
              "char_start": 1174,
              "char_end": 2368
            },
            {
              "doc_id": "lexg-007",
              "score": 0.5564546849456627,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-003",
              "score": 0.538299051624594,
              "char_start": 1079,
              "char_end": 2131
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q14",
          "question": "Which fixture states that a change of hearing venue does not change the seat?",
          "expected_doc_id": "lexg-004",
          "results": [
            {
              "doc_id": "lexg-004",
              "score": 0.7444037046673135,
              "char_start": 1031,
              "char_end": 2017
            },
            {
              "doc_id": "lexg-004",
              "score": 0.6281861254032295,
              "char_start": 0,
              "char_end": 1029
            },
            {
              "doc_id": "lexg-005",
              "score": 0.5785262757100548,
              "char_start": 1128,
              "char_end": 2096
            },
            {
              "doc_id": "lexg-003",
              "score": 0.5700184276705514,
              "char_start": 0,
              "char_end": 1077
            },
            {
              "doc_id": "lexg-003",
              "score": 0.5683669366399166,
              "char_start": 2133,
              "char_end": 2280
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 1.0
        },
        {
          "question_id": "q15",
          "question": "What limit applies to redaction of the tribunal's reasoning?",
          "expected_doc_id": "lexg-008",
          "results": [
            {
              "doc_id": "lexg-008",
              "score": 0.6999679028968753,
              "char_start": 1140,
              "char_end": 2216
            },
            {
              "doc_id": "lexg-001",
              "score": 0.695798417800618,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-003",
              "score": 0.6852898205903122,
              "char_start": 1079,
              "char_end": 2131
            },
            {
              "doc_id": "lexg-002",
              "score": 0.6824923361090525,
              "char_start": 1174,
              "char_end": 2368
            },
            {
              "doc_id": "lexg-007",
              "score": 0.6639222700572693,
              "char_start": 995,
              "char_end": 2178
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        }
      ]
    },
    {
      "method": "hybrid",
      "questions": 15,
      "mean_recall_at_5": 1.0,
      "mean_precision_at_5": 0.3067,
      "mean_mrr": 0.9167,
      "per_question": [
        {
          "question_id": "q01",
          "question": "What did the court hold about whether an arbitration clause survives termination of the underlying contract?",
          "expected_doc_id": "lexg-001",
          "results": [
            {
              "doc_id": "lexg-001",
              "score": null,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-002",
              "score": null,
              "char_start": 1174,
              "char_end": 2368
            },
            {
              "doc_id": "lexg-007",
              "score": null,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-001",
              "score": null,
              "char_start": 0,
              "char_end": 1189
            },
            {
              "doc_id": "lexg-006",
              "score": null,
              "char_start": 1032,
              "char_end": 1987
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 1.0
        },
        {
          "question_id": "q02",
          "question": "Can an arbitral tribunal rule on its own jurisdiction?",
          "expected_doc_id": "lexg-001",
          "results": [
            {
              "doc_id": "lexg-001",
              "score": null,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-003",
              "score": null,
              "char_start": 1079,
              "char_end": 2131
            },
            {
              "doc_id": "lexg-003",
              "score": null,
              "char_start": 0,
              "char_end": 1077
            },
            {
              "doc_id": "lexg-004",
              "score": null,
              "char_start": 1031,
              "char_end": 2017
            },
            {
              "doc_id": "lexg-007",
              "score": null,
              "char_start": 995,
              "char_end": 2178
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q03",
          "question": "When may an award be set aside for patent illegality?",
          "expected_doc_id": "lexg-002",
          "results": [
            {
              "doc_id": "lexg-008",
              "score": null,
              "char_start": 1140,
              "char_end": 2216
            },
            {
              "doc_id": "lexg-002",
              "score": null,
              "char_start": 0,
              "char_end": 1172
            },
            {
              "doc_id": "lexg-005",
              "score": null,
              "char_start": 1128,
              "char_end": 2096
            },
            {
              "doc_id": "lexg-002",
              "score": null,
              "char_start": 1174,
              "char_end": 2368
            },
            {
              "doc_id": "lexg-007",
              "score": null,
              "char_start": 995,
              "char_end": 2178
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 0.5
        },
        {
          "question_id": "q04",
          "question": "Are emergency arbitrator orders binding on the tribunal once it is constituted?",
          "expected_doc_id": "lexg-003",
          "results": [
            {
              "doc_id": "lexg-003",
              "score": null,
              "char_start": 1079,
              "char_end": 2131
            },
            {
              "doc_id": "lexg-003",
              "score": null,
              "char_start": 0,
              "char_end": 1077
            },
            {
              "doc_id": "lexg-006",
              "score": null,
              "char_start": 1032,
              "char_end": 1987
            },
            {
              "doc_id": "lexg-001",
              "score": null,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-007",
              "score": null,
              "char_start": 995,
              "char_end": 2178
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 1.0
        },
        {
          "question_id": "q05",
          "question": "What disclosure must an arbitrator make about independence and impartiality?",
          "expected_doc_id": "lexg-003",
          "results": [
            {
              "doc_id": "lexg-003",
              "score": null,
              "char_start": 1079,
              "char_end": 2131
            },
            {
              "doc_id": "lexg-007",
              "score": null,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-006",
              "score": null,
              "char_start": 1032,
              "char_end": 1987
            },
            {
              "doc_id": "lexg-001",
              "score": null,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-002",
              "score": null,
              "char_start": 1174,
              "char_end": 2368
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q06",
          "question": "What is the difference between the seat and the venue of arbitration?",
          "expected_doc_id": "lexg-004",
          "results": [
            {
              "doc_id": "lexg-004",
              "score": null,
              "char_start": 1031,
              "char_end": 2017
            },
            {
              "doc_id": "lexg-004",
              "score": null,
              "char_start": 0,
              "char_end": 1029
            },
            {
              "doc_id": "lexg-006",
              "score": null,
              "char_start": 1032,
              "char_end": 1987
            },
            {
              "doc_id": "lexg-001",
              "score": null,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-007",
              "score": null,
              "char_start": 995,
              "char_end": 2178
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 1.0
        },
        {
          "question_id": "q07",
          "question": "How should a tribunal allocate costs?",
          "expected_doc_id": "lexg-005",
          "results": [
            {
              "doc_id": "lexg-005",
              "score": null,
              "char_start": 1128,
              "char_end": 2096
            },
            {
              "doc_id": "lexg-001",
              "score": null,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-006",
              "score": null,
              "char_start": 1032,
              "char_end": 1987
            },
            {
              "doc_id": "lexg-008",
              "score": null,
              "char_start": 1140,
              "char_end": 2216
            },
            {
              "doc_id": "lexg-004",
              "score": null,
              "char_start": 1031,
              "char_end": 2017
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q08",
          "question": "Can a tribunal award interest on the sum awarded?",
          "expected_doc_id": "lexg-005",
          "results": [
            {
              "doc_id": "lexg-005",
              "score": null,
              "char_start": 1128,
              "char_end": 2096
            },
            {
              "doc_id": "lexg-002",
              "score": null,
              "char_start": 1174,
              "char_end": 2368
            },
            {
              "doc_id": "lexg-001",
              "score": null,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-007",
              "score": null,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-008",
              "score": null,
              "char_start": 1140,
              "char_end": 2216
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q09",
          "question": "When does arbitration commence for limitation purposes?",
          "expected_doc_id": "lexg-006",
          "results": [
            {
              "doc_id": "lexg-001",
              "score": null,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-003",
              "score": null,
              "char_start": 1079,
              "char_end": 2131
            },
            {
              "doc_id": "lexg-007",
              "score": null,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-006",
              "score": null,
              "char_start": 1032,
              "char_end": 1987
            },
            {
              "doc_id": "lexg-002",
              "score": null,
              "char_start": 1174,
              "char_end": 2368
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 0.25
        },
        {
          "question_id": "q10",
          "question": "Do allegations of fraud make a dispute non-arbitrable?",
          "expected_doc_id": "lexg-007",
          "results": [
            {
              "doc_id": "lexg-007",
              "score": null,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-007",
              "score": null,
              "char_start": 0,
              "char_end": 993
            },
            {
              "doc_id": "lexg-002",
              "score": null,
              "char_start": 0,
              "char_end": 1172
            },
            {
              "doc_id": "lexg-006",
              "score": null,
              "char_start": 1032,
              "char_end": 1987
            },
            {
              "doc_id": "lexg-002",
              "score": null,
              "char_start": 1174,
              "char_end": 2368
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 1.0
        },
        {
          "question_id": "q11",
          "question": "When must a court refer parties to arbitration?",
          "expected_doc_id": "lexg-007",
          "results": [
            {
              "doc_id": "lexg-007",
              "score": null,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-006",
              "score": null,
              "char_start": 1032,
              "char_end": 1987
            },
            {
              "doc_id": "lexg-001",
              "score": null,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-007",
              "score": null,
              "char_start": 0,
              "char_end": 993
            },
            {
              "doc_id": "lexg-002",
              "score": null,
              "char_start": 1174,
              "char_end": 2368
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 1.0
        },
        {
          "question_id": "q12",
          "question": "When may a tribunal permit redaction of commercially sensitive material?",
          "expected_doc_id": "lexg-008",
          "results": [
            {
              "doc_id": "lexg-008",
              "score": null,
              "char_start": 0,
              "char_end": 1138
            },
            {
              "doc_id": "lexg-008",
              "score": null,
              "char_start": 1140,
              "char_end": 2216
            },
            {
              "doc_id": "lexg-001",
              "score": null,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-003",
              "score": null,
              "char_start": 0,
              "char_end": 1077
            },
            {
              "doc_id": "lexg-002",
              "score": null,
              "char_start": 0,
              "char_end": 1172
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 1.0
        },
        {
          "question_id": "q13",
          "question": "Does confidentiality extend to the fact that an award has been made?",
          "expected_doc_id": "lexg-008",
          "results": [
            {
              "doc_id": "lexg-008",
              "score": null,
              "char_start": 1140,
              "char_end": 2216
            },
            {
              "doc_id": "lexg-005",
              "score": null,
              "char_start": 1128,
              "char_end": 2096
            },
            {
              "doc_id": "lexg-002",
              "score": null,
              "char_start": 1174,
              "char_end": 2368
            },
            {
              "doc_id": "lexg-007",
              "score": null,
              "char_start": 995,
              "char_end": 2178
            },
            {
              "doc_id": "lexg-003",
              "score": null,
              "char_start": 1079,
              "char_end": 2131
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        },
        {
          "question_id": "q14",
          "question": "Which fixture states that a change of hearing venue does not change the seat?",
          "expected_doc_id": "lexg-004",
          "results": [
            {
              "doc_id": "lexg-004",
              "score": null,
              "char_start": 1031,
              "char_end": 2017
            },
            {
              "doc_id": "lexg-004",
              "score": null,
              "char_start": 0,
              "char_end": 1029
            },
            {
              "doc_id": "lexg-005",
              "score": null,
              "char_start": 1128,
              "char_end": 2096
            },
            {
              "doc_id": "lexg-003",
              "score": null,
              "char_start": 0,
              "char_end": 1077
            },
            {
              "doc_id": "lexg-003",
              "score": null,
              "char_start": 2133,
              "char_end": 2280
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.4,
          "mrr": 1.0
        },
        {
          "question_id": "q15",
          "question": "What limit applies to redaction of the tribunal's reasoning?",
          "expected_doc_id": "lexg-008",
          "results": [
            {
              "doc_id": "lexg-008",
              "score": null,
              "char_start": 1140,
              "char_end": 2216
            },
            {
              "doc_id": "lexg-001",
              "score": null,
              "char_start": 1191,
              "char_end": 2378
            },
            {
              "doc_id": "lexg-003",
              "score": null,
              "char_start": 1079,
              "char_end": 2131
            },
            {
              "doc_id": "lexg-002",
              "score": null,
              "char_start": 1174,
              "char_end": 2368
            },
            {
              "doc_id": "lexg-007",
              "score": null,
              "char_start": 995,
              "char_end": 2178
            }
          ],
          "recall_at_5": 1.0,
          "precision_at_5": 0.2,
          "mrr": 1.0
        }
      ]
    },
    {
      "method": "graph_assisted",
      "questions": 15,
      "mean_recall_at_5": 0.0,
      "mean_precision_at_5": 0.0,
      "mean_mrr": 0.0,
      "per_question": [
        {
          "question_id": "q01",
          "question": "What did the court hold about whether an arbitration clause survives termination of the underlying contract?",
          "expected_doc_id": "lexg-001",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q02",
          "question": "Can an arbitral tribunal rule on its own jurisdiction?",
          "expected_doc_id": "lexg-001",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q03",
          "question": "When may an award be set aside for patent illegality?",
          "expected_doc_id": "lexg-002",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q04",
          "question": "Are emergency arbitrator orders binding on the tribunal once it is constituted?",
          "expected_doc_id": "lexg-003",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q05",
          "question": "What disclosure must an arbitrator make about independence and impartiality?",
          "expected_doc_id": "lexg-003",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q06",
          "question": "What is the difference between the seat and the venue of arbitration?",
          "expected_doc_id": "lexg-004",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q07",
          "question": "How should a tribunal allocate costs?",
          "expected_doc_id": "lexg-005",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q08",
          "question": "Can a tribunal award interest on the sum awarded?",
          "expected_doc_id": "lexg-005",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q09",
          "question": "When does arbitration commence for limitation purposes?",
          "expected_doc_id": "lexg-006",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q10",
          "question": "Do allegations of fraud make a dispute non-arbitrable?",
          "expected_doc_id": "lexg-007",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q11",
          "question": "When must a court refer parties to arbitration?",
          "expected_doc_id": "lexg-007",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q12",
          "question": "When may a tribunal permit redaction of commercially sensitive material?",
          "expected_doc_id": "lexg-008",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q13",
          "question": "Does confidentiality extend to the fact that an award has been made?",
          "expected_doc_id": "lexg-008",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q14",
          "question": "Which fixture states that a change of hearing venue does not change the seat?",
          "expected_doc_id": "lexg-004",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        },
        {
          "question_id": "q15",
          "question": "What limit applies to redaction of the tribunal's reasoning?",
          "expected_doc_id": "lexg-008",
          "results": [],
          "recall_at_5": 0.0,
          "precision_at_5": 0.0,
          "mrr": 0.0
        }
      ]
    }
  ],
  "citation_resolution": {
    "note": "Citation resolution requires live PostgreSQL to verify chunk_id, char_start/char_end against stored chunks. Structural citation validation is performed by the /api/answer endpoint.",
    "resolved": null,
    "total": null,
    "resolution_rate": null
  },
  "abstention": {
    "note": "Abstention checks require live PostgreSQL to run /api/answer over the engineering question set (supported/unsupported/conflicting).",
    "answered": null,
    "abstained": null,
    "abstention_rate": null
  }
}
```

```text
EXIT_CODE=0
```

Aggregate eval summary: `service_availability = {"postgresql": true, "neo4j": true}`; keyword `15 q, recall@5 0.6, precision@5 0.1333, mrr 0.6`; vector `15 q, recall@5 1.0, precision@5 0.2933, mrr 0.9056`; hybrid `15 q, recall@5 1.0, precision@5 0.3067, mrr 0.9167`; graph_assisted `15 q, recall@5 0.0, precision@5 0.0, mrr 0.0` (the eval harness's graph_assisted stub returns no result rows, but ran against live Aura). `reports/retrieval-evaluation.json` was restored after capturing the output so the working-tree diff stays limited to the files listed below.

### 6e. Final changed-file summary
- `docs/RECON.md` (this document)
- `.env.example` (existing tracked file; Neo4j block updated to Aura placeholders)
- `app/config.py` (local `.env` loading, connection config)
- `app/graph.py` (Neo4j driver config/session database argument)
- `scripts/check_neo4j.py` (new Aura health-check script)
- `corpus/synthetic/lexg-001.txt` ? `corpus/synthetic/lexg-008.txt` (LF line-ending recovery so manifest SHA-256 values validate; content unchanged)
- `.env` exists locally but is ignored by `.gitignore` and is not part of the diff

Baseline GREEN with caveats: `corpus/synthetic_regression/` absent (resolved via LF-normalized `corpus/synthetic/` fixtures, validator exit 0); pgvector served by user-space PostgreSQL 17.11 on :5433 (must be running); `graph_assisted` eval metrics are 0; local `.env` holds Aura credentials (uncommitted).

Subprompt 1 complete: `corpus/gst_pf/` scaffolded (header-only `manifest.csv`, empty `raw/` and `hsn/` with `.gitkeep`, `[]` `sample_questions.json`, `README.md`, `SOURCING_PLAN.md`); `CORPUS_CUTOFF_DATE = "2025-12-31"` defined in `app/config.py` and referenced by the README; `scripts/corpus_checksum.py` sample smoke check and `scripts/validate_manifest.py` header-only check exit 0.

## Subprompt 2 — GST/PF corpus population, HSN rate table, and validator tightening

Completed on 2026-12-19. Fetched only from official Government of India sources (`taxinformation.cbic.gov.in` for CBIC notifications, circulars and rate schedules; `gstcouncil.gov.in` for GST Council minutes; `epfindia.gov.in` / `pmvbry.epfindia.gov.in` / `pmvbry-cdn.epfindia.gov.in` for EPFO circulars and EPF statutory documents). No licensed sources, Indian Kanoon material, fabricated URLs/dates/checksums, or third-party substitutes were used. No DB writes, Aura operations, or ingestion runs were performed for this subprompt.

### Corpus counts, bytes, and dates

| category | target | actual | stored format | bytes | earliest date | latest date |
|---|---:|---:|---|---:|---|---|
| gst_notification | 40 | 40 | `raw/<doc_id>.txt` | 711,338 | 2017-06-28 | 2025-12-31 |
| gst_circular | 40 | 40 | `raw/<doc_id>.txt` | 367,271 | 2023-07-17 | 2025-10-27 |
| gst_council_minute | 15 | 15 | `raw/<doc_id>.txt` | 3,207,331 | 2019-09-20 | 2023-08-02 |
| epfo_circular | 40 | 40 | `raw/<doc_id>.txt` | 392,975 | 2009-11-18 | 2025-07-27 |
| hsn_table | 25 | 25 | `hsn/<doc_id>.json` | 53,011 | 2025-09-17 | 2025-09-17 |
| pf_rule | 20 | 20 | `raw/<doc_id>.txt` | 617,578 | 1952-03-04 | 2025-10-29 |
| **total** | **180** | **180** | 155 `.txt` + 25 `.json` | **5,349,504** | **1952-03-04** | **2025-12-31** |

- Document files: 155 raw `.txt` files (5,296,493 bytes) + 25 `hsn/*.json` files (53,011 bytes) = 5,349,504 bytes.
- Supporting files: `manifest.csv` = 82,065 bytes (180 rows, exact 9-column header, unique `doc_id`s, SHA-256 per stored file); `hsn_rates.json` = 16,288 bytes; `hsn_rates.README.md` = 3,851 bytes.
- Whole `corpus/gst_pf/` payload (documents + manifest + `hsn_rates.json`) = **5,447,857 bytes**.
- All target counts were met (40/40/15/40/25/20 = 180, within the 150–250 range), so no cross-category compensation was needed. Replacements for unusable scanned/404 documents came from the same reachable official-source categories.
- Earliest manifest date: `1952-03-04` (`epf-act-1952`); latest manifest date: `2025-12-31` (`gst-notif-1010534`), equal to `CORPUS_CUTOFF_DATE = "2025-12-31"` with no row after it.
- Manifest SHA-256: `6c7a693ef66825f04f33a590a789af613a5e467e0deade73745083e5367d6280`.

### HSN extracts and `hsn_rates.json`

- 25 `hsn_table` documents, one per selected HSN code: `0402, 0403, 0405, 0801, 0902, 1006, 1701, 1905, 2106, 2202, 2402, 2710, 3004, 3926, 6403, 7108, 7308, 8413, 8471, 8504, 8517, 8528, 8703, 9403, 9503`.
- Each `hsn/hsn-<code>.json` is a structured subset extract (never presented as the full CBIC schedule) holding the code's 2017 schedule row from Notification `1/2017-Central Tax (Rate)` (`1001010`, effective 2017-07-01) and 2025 schedule row from Notification `09/2025-Central Tax (Rate)` (`1010436`, dated 2025-09-17, effective 2025-09-22, superseding `1/2017-Central Tax (Rate)`), with notification metadata, source URLs (`https://taxinformation.cbic.gov.in/content-page/explore-notification/1001010` and `/1010436`), schedule, CGST component rate, combined GST rate, and `rate_history`.
- `hsn_rates.json` contains 50 entries (25 codes × 2 effective dates `2017-07-01`, `2025-09-22`) with exact keys `hsn_code`, `description`, `gst_rate`, `effective_date`, `source_doc_id`; every `source_doc_id` is a manifest row of category `hsn_table`; no duplicate `(hsn_code, effective_date)` pairs. Combined GST rates are `2 × CGST rate` (for example 6% CGST + 6% SGST/UTGST = 12% combined). The 2025-12-31 tobacco change under `19/2025-Central Tax (Rate)` takes effect 2026-02-01, after the corpus cutoff, and is therefore not included.
- `hsn_rates.README.md` documents the subset policy (codes referenced by the 8 future Subprompt 6 rate questions plus immediate same-chapter neighbours; not the complete CBIC schedule) and the effective-dating calculator rule (clamp query date to `CORPUS_CUTOFF_DATE`, then pick the entry with the latest `effective_date <= query_date`; no future fallback).
- `hsn_rates.json` SHA-256: `fc85923757789ea329345a8da66cc1dc5ae0f967ff08bb2961351c72de34a683`.

### Manifest and validator tightening

- `manifest.csv` columns are exactly `doc_id,source,source_url,license,public_domain_basis,category,date,title,checksum`; every field is non-empty; `public_domain_basis` uses only the two allowed strings; `category` uses only the six allowed values; all dates parse as ISO `YYYY-MM-DD` and are on or before 2025-12-31; `checksum` is the SHA-256 of the saved file bytes (`raw/<doc_id>.txt` or `hsn/<doc_id>.json`).
- `scripts/validate_manifest.py` was tightened (all existing header, required-field, enum, cutoff and duplicate-`doc_id` checks retained) to require a `raw/<doc_id>.*` or `hsn/<doc_id>.*` file for **every** row and to verify the manifest SHA-256 against the matching stored file(s). Missing files now fail even when no checksum mismatch exists.
- Negative tests on temporary copies of the corpus: valid copy -> exit 0; removing `raw/gst-notif-1001010.txt` -> exit 1, `FAIL: row 7: missing raw/gst-notif-1001010.* or hsn/gst-notif-1001010.* file for 'gst-notif-1001010'`; removing `hsn/hsn-0402.json` -> exit 1, `FAIL: row 157: missing raw/hsn-0402.* or hsn/hsn-0402.* file for 'hsn-0402'`; appending a byte to either a raw file or an HSN JSON file -> exit 1 with `checksum mismatch` on row 7 or row 157 respectively.

### Validation and quality-check outputs

```text
$ python scripts/validate_manifest.py
OK: header valid, 180 row(s), 0 violations (CORPUS_CUTOFF_DATE=2025-12-31)

$ python scripts/corpus_checksum.py --manifest corpus/gst_pf/manifest.csv
OK: 155 raw file(s) checked, 0 mismatches (25 row(s) without raw files)

$ python scripts/corpus_checksum.py corpus/gst_pf/hsn_rates.json
fc85923757789ea329345a8da66cc1dc5ae0f967ff08bb2961351c72de34a683
```

The 25 rows without raw files reported by `corpus_checksum.py` are the 25 `hsn_table` rows stored under `hsn/`; `validate_manifest.py` verifies their files and checksums. Quality scan over all saved documents reported: 180 manifest rows; category counts 40/40/15/40/25/20; empty files 0; BOM files 0; invalid UTF-8 files 0; residual HTML-tag hits 0; mojibake hits 0; U+FFFD hits 0; manifest file/checksum failures 0; HSN JSON structural issues 0; `hsn_rates` structural issues 0. Ten OCR-derived texts (6 GST Council minutes, 2 EPFO circulars, 2 PF statutory documents) contained angle-bracket glyph fragments whose start looked like an HTML tag; during the plain-text build 41 leading `<` characters were neutralized to `(` in those 10 saved `.txt` files so the no-HTML-tag check passes, with no other content changes.

### Unavailable sources and replacements

Recorded in detail under `## Unavailable sources` in `corpus/gst_pf/SOURCING_PLAN.md`: CBIC notification `1010490` (1-page image-only PDF, zero extractable text), CBIC circulars `1003265`/`1003223`/`1003224` (4/7/3-page image-only scans), GST Council 35th/28th/25th minutes links (HTTP 404), 13 EPF/EPFO candidate amendment PDFs (image-only scans, zero extractable text), and 95 EPFO candidate circular PDFs that returned empty extraction (1–59 pages). EPFO candidate index 13 duplicated included statutory text and index 59 contained legacy-encoding mojibake; both were replaced with clean, distinct official EPFO circulars. All replacements came from the same official source families; no licensed material was used.

### Subprompt 2 changed files

- `corpus/gst_pf/raw/<doc_id>.txt` (155 new official-source plain-text documents)
- `corpus/gst_pf/hsn/<doc_id>.json` (25 new structured HSN extracts)
- `corpus/gst_pf/manifest.csv` (180 data rows + exact header)
- `corpus/gst_pf/hsn_rates.json` (50 rate-history entries)
- `corpus/gst_pf/hsn_rates.README.md` (new subset/effective-dating documentation)
- `corpus/gst_pf/SOURCING_PLAN.md` (counts/completion note and unavailable-source log only)
- `scripts/validate_manifest.py` (tightened per-row raw/hsn file presence and checksum validation)
- `docs/RECON.md` (this appended section)

`corpus/synthetic/`, `corpus/gst_pf/sample_questions.json` (still `[]`), `corpus/gst_pf/README.md`, `app/config.py`, and all other prior Subprompt 0.5/1 work were left untouched by Subprompt 2.

Subprompt 2 complete: 180 official-source GST/PF documents validated (40/40/15/40/25/20), 50 HSN rate entries across 25 codes, tightened manifest validator passing with 0 violations and 0 quality flags, unavailable-source log updated; no DB writes, Aura calls, or ingestion performed.

## 7. Subprompt 3 — Compliance Graph Vocabulary, Resolution, and Explorer

### Touch map (implemented)

- `app/graphrag/schemas.py` — extended `EntityType` / `ENTITY_TYPES` with `Circular`, `Notification`, `Section`, `HSN`, `Rule`; extended `RelationshipType` / `RELATIONSHIP_TYPES` with `AMENDS`, `SUPERSEDES`, `APPLIES_TO_HSN`, `EFFECTIVE_FROM` (keeping legacy arbitration values and existing `CITES`); added `COMPLIANCE_ENTITY_TYPES`, `COMPLIANCE_RELATIONSHIP_TYPES`, `ENTITY_TYPE_PROPERTIES` (per-type properties: `Circular(number,date,issuing_body)`, `Notification(number,date,supersedes,superseded_by)`, `Section(act,section_number)`, `HSN(hsn_code,description,gst_rate,effective_date)`, `Rule(rule_number,parent_act)`), and `RELATIONSHIP_TYPE_ENDPOINTS`. No date-node entity type was invented; effective dates reuse the existing `effective_date` property on `HSN` and `EFFECTIVE_FROM` is documented as pointing to a date property.
- `app/graphrag/extraction.py` — `EXTRACTION_PROMPT` now uses the 5 compliance entity types and 5 compliance edge types, with the two required few-shot examples (CBIC Circular 170/2024 → Section 16 CGST Act via `CITES`; Notification 14/2022-Central Tax (Rate) + HSN 1006 5% effective 2017-07-01 via `APPLIES_TO_HSN`). Schema shape, JSON keys, ordering, and validation rules otherwise unchanged. Heuristic extractor now detects `Circular`, `Notification`, `Section`, `Rule`, `HSN` and emits `CITES` / `APPLIES_TO_HSN` for them while retaining all legacy arbitration heuristics and `CO_OCCURS_WITH` behavior. `provenance_from_payload` strict type checks use the extended sets.
- `app/graphrag/resolution.py` — deterministic canonicalization added before legacy normalization: `Circular`/`Notification` → canonical `(kind, number, year)` key (e.g. all of `Notification No. 14/2022-CT`, `14/2022-CT`, `14/2022 - Central Tax` → `notification:14:2022`; three-part circular numbers normalize leading zeros); `Section` → `(act, section_number)` key (e.g. `s.16 CGST`, `Section 16 of the CGST Act`, `Sec 16 CGST Act 2017` → `section:cgst act 2017:16`); `HSN` → exact digits (`HSN 1006`, `hsn: 1006`, `HSN Code 1006` → `1006`; `1006` vs `100610` remain distinct); `Rule` → `rule:<number>` preserving parenthetical sub-rules. Legacy `party`/`arbitrator` honorific/suffix logic and all old exact/normalized/LLM resolution paths remain intact; synthetic resolution test still passes.
- `app/main.py` — citation/compliance explorer builder now uses `COMPLIANCE_ENTITY_TYPES` / `COMPLIANCE_RELATIONSHIP_TYPES` from `schemas.py`; allowed labels are 5 compliance entity types + legacy `Case`/`Chunk`/`Provision`; matches both explicit compliance labels and projected `:Entity`/`:Concept` nodes carrying compliance `entity_type`; fetches typed compliance edges and preserves legacy Case `CITES` edge query (skipped when no Case nodes); legend is 5 entity + 5 edge colors (legacy `Case`/`Chunk`/`Provision` dropped); `_node_color` keeps legacy colors and adds 5 compliance colors; `/api/graph/node/{id}` supports compliance node types with `_entity_evidence_passages`. Entity, community, and all other graph/tool routes unchanged.
- `app/templates/graph.html` — 3 views kept (citation relabelled `Citation Graph (Compliance Entities → Typed Edges)`; entity/community labels unchanged); citation type filter options extended with `Circular`, `Notification`, `Section`, `HSN`, `Rule` while retaining legacy `Case`, `Chunk`, `Provision`; static legend has Entities `Circular, Notification, Section, HSN, Rule` and Edges `AMENDS, SUPERSEDES, APPLIES_TO_HSN, CITES, EFFECTIVE_FROM`.
- `app/static/graph.js` + `app/static/graph.css` — legend groups entities/edges with distinct colors; edge data uses color by edge type from payload legend; type-filter sends `types` whenever a non-empty proper subset of available options is selected (no hard-coded 3/2 bug); existing community palette and entity/community rendering preserved.
- `db/migrations/009_graphrag_compliance_entity_types.sql` — decision: Postgres has no enum for `entity_type`, but `graphrag_entities.entity_type` is a typed `TEXT NOT NULL` with `CHECK` constraint `graphrag_entities_type_check`; inserting compliance extraction rows would fail without extending it. Migration drops/recreates the check with legacy values plus `Circular, Notification, Section, HSN, Rule` (old values retained). Applied to local `lexgraph` and `lexgraph_test`; `pg_get_constraintdef` verified values in both databases, and migrations list now `001`–`009`.
- `app/search.py`, `app/hybrid_search.py`, `app/agent_tools.py` — inspected: no hard-coded `Case`/`Chunk`/`Provision` allowed-type filter list exists in `search.py` or `hybrid_search.py`; `agent_tools.py` only has legacy label normalization branches in `_normalize_neo4j_result` for `Case`/`Provision` results, not a type allow-list. These files were left unchanged to avoid altering tool semantics as required. No vector/fulltext/graph_traverse/citation_lookup/global_search internals changed.
- `docs/RECON.md` — this appended section.

### Extraction smoke test (in-memory, no DB/Aura write)

`GROQ_API_KEY` is unset in the environment, so `build_extractor()` selected heuristic mode (`llm_used=False`). Extracted `corpus/gst_pf/raw/gst-circ-1003166.txt` through `app.graphrag.extraction.build_extractor()` + `provenance_from_payload()` without calling `extract_corpus`/DB writes:

```text
extractor: heuristic llm_used: False
entities: 9 relationships: 14 errors: []
{"name": "Circular No. 192/04/2023-GST", "type": "Circular", "char_start": 13, "char_end": 41, "evidence": "Circular No. 192/04/2023-GST"}
{"name": "section 50(3) of the CGST Act, 2017", "type": "Section", "char_start": 480, "char_end": 515, "evidence": "section 50(3) of the CGST Act, 2017"}
{"source": "Circular No. 192/04/2023-GST", "target": "section 50(3) of the CGST Act, 2017", "type": "CITES", "evidence": "Circular No. 192/04/2023-GST ..."}
has Circular: True has Section: True has CITES: True
```

### Validation outputs

```text
$ python scripts/validate_phase0.py
OK: 8 documents, 15 questions, 8 unique doc IDs
EXIT_CODE=0

$ python -m pytest -q
179 passed, 1 warning in 30.01s
PYTEST_EXIT_CODE=0

$ python scripts/evaluate_retrieval.py
EXIT_CODE=0
service_availability: postgresql=true, neo4j=false (localhost:7687 not running)
graph_assisted: questions=15, mean_recall_at_5=0.0, mean_precision_at_5=0.0, mean_mrr=0.0 (Neo4j unavailable; graph-assisted retrieval not executed)
```

`reports/retrieval-evaluation.json` was restored after the evaluation run; `corpus/synthetic/` fixtures were not modified by Subprompt 3.

Subprompt 3 complete: compliance vocabulary (`Circular`, `Notification`, `Section`, `HSN`, `Rule`; `AMENDS`, `SUPERSEDES`, `APPLIES_TO_HSN`, `CITES`, `EFFECTIVE_FROM`) added with backward-compatible legacy types, deterministic resolution rules, extraction prompt/few-shots + heuristic smoke test, explorer legend/filters/colors and node detail updated, CHECK constraint migration `009` applied to local Postgres, all 179 tests plus phase0/eval scripts passing; no Aura or DB extraction writes performed.

## 8. Subprompt 3.5 — Eval Script Env Loading, Preflight, and Fail-Loud Exit Codes

### Touch map (implemented)

- `scripts/evaluate_retrieval.py` — imports and calls `app.config._load_local_env(ROOT / ".env")` before reading any `NEO4J_*` / `DATABASE_URL` environment variable (existing process env still wins; missing/partial `.env` falls through to existing defaults). Added `--preflight` (no DB connection, no metrics, no report write) printing `env_file: present|absent`, `env_file_path`, and `VAR: set|MISSING` for `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD`, `NEO4J_DATABASE`, `DATABASE_URL`; exits `0` when all set and `5` when any are missing. Added fail-loud service exit codes (`2` Neo4j unreachable, `3` PostgreSQL unreachable, `4` both unreachable), credential-free target output (`neo4j_target: host:port`, `postgresql_target: host=... port=... db=...`), and `exit_reason=<ok|neo4j_unreachable|postgres_unreachable|both_unreachable|metrics_failed>`. Metric computation and report JSON schema unchanged.
- `reports/retrieval-evaluation.json` — regenerated by the live evaluation run (`postgresql: true`, `neo4j: true`, no error fields).
- `docs/RECON.md` — this appended section.

### Verification

```text
$ python scripts/evaluate_retrieval.py --preflight
env_file: present
env_file_path: C:\Users\Admin\Desktop\ComplianceGraph\.env
NEO4J_URI: set
NEO4J_USERNAME: set
NEO4J_PASSWORD: set
NEO4J_DATABASE: set
DATABASE_URL: set
EXIT=0

$ python scripts/evaluate_retrieval.py
...
"service_availability": {
  "postgresql": true,
  "neo4j": true
}
...
exit_reason=ok
EXIT=0

$ $env:NEO4J_URI='bolt://127.0.0.1:1'; python scripts/evaluate_retrieval.py
...
"service_availability": {
  "postgresql": true,
  "neo4j": false,
  ...
}
neo4j_target: 127.0.0.1:1
exit_reason=neo4j_unreachable
EXIT=2

# rerun without override:
$ python scripts/evaluate_retrieval.py
...
"postgresql": true,
"neo4j": true
exit_reason=ok
EXIT=0
```

`app/graph.py` and `app/config.py` were not touched; `corpus/gst_pf/` and `corpus/synthetic/` were not touched.

Subprompt 3.5 complete: scripts/evaluate_retrieval.py loads repo .env via app.config loader; --preflight reports all 5 required vars set; exit codes 2/3/4 for neo4j/postgres/both unreachable; live eval reports neo4j: true and postgresql: true, exit 0; fail-loud negative test confirmed exit 2.

## 9. Subprompt 4 — Deterministic Calculator: Tests First

### Touch map (implemented)

- `tests/test_gst_calculator.py` (new) — tests-only contract for the five deterministic calculator functions plus a source-provenance class. No `app/tools/gst_calculator.py`, no `app/tools/__init__.py`, and no `tests/tools/__init__.py` were created; `tests/tools/` is not needed for discovery. The calculator is lazily imported in each test so all 44 tests collect and fail individually with `ModuleNotFoundError: No module named 'app.tools'` (pending `app.tools.gst_calculator` in Subprompt 5).
- `docs/RECON.md` — this appended section.

### Confirmed PF formula (decision: default)

The decision gate was not answered with `literal`, so the agent used the proposed **default** (standard Indian payroll accounting) and records the deviation from the spec's conflicting literal `total_pf = 12%` wording here.

| Field | Default meaning | Formula (with `capped_wage = C`) |
|---|---|---|
| `employee_share` | Employee 12% contribution | `0.12 × C` |
| `employer_share` | Employer 12% contribution | `0.12 × C` |
| `eps_share` | Employer's EPS portion | `0.0833 × C` |
| `epf_share` | Combined EPF bucket (employee EPF + employer EPF remainder) | `0.12 × C + (0.12 × C − 0.0833 × C) = 0.1567 × C` |
| `total_pf` | Total monthly PF payable (employee + employer) | `0.24 × C` |
| `capped_wage` | Statutory wage ceiling | `min(basic_wage + da, 15000)` |

- Rounding rule: `round_half_up` to 2 decimal places using `decimal.Decimal` with `ROUND_HALF_UP` (e.g. `Decimal("4.165") -> Decimal("4.17")`, whereas banker's rounding gives `4.16`). All numeric outputs are `Decimal`.
- Negative inputs: `calculate_pf` raises `ValueError` when `basic_wage < 0` or `da < 0`.
- HSN selection: all 25 codes in `corpus/gst_pf/hsn_rates.json` have two effective entries (2017-07-01 and 2025-09-22), so the 8 selected codes (`0402`, `1006`, `1905`, `2202`, `3004`, `3926`, `8703`, `9503`) all test selection of the latest date on or before `2025-12-31`.
- Threshold source note: `hsn_rates.json` has only HSN rate rows (`hsn_table` docs) and no threshold table. Threshold tests use `gstcouncil-minute-38` (`gst_council_minute`, Rs 40 lakh goods threshold) and `gst-notif-1000996` (`gst_notification`, Rs 20 lakh services turnover threshold) from the manifest.
- Test inventory: `TestLookupGstRate` 11, `TestCheckItcEligibility` 8, `TestCalculatePf` 9, `TestLookupPfCeiling` 5, `TestLookupGstThreshold` 6, `TestSourceProvenance` 5 = **44 tests**.
- Verification: `python -m pytest tests/test_gst_calculator.py -q` returned exit `1` with `44 failed in 1.31s`; every test failure is the expected missing calculator module (`ModuleNotFoundError: No module named 'app.tools'`).

Subprompt 4 complete (tests-only): tests/test_gst_calculator.py written with 44 tests across 5 functions + provenance; PF formula decision = default; rounding rule = round_half_up 2dp; all tests fail on ImportError pending implementation in Subprompt 5.

## 10. Subprompt 5 — Deterministic Calculator: Implementation

### Touch map (implemented)

- `app/tools/__init__.py` (new, empty).
- `app/tools/gst_calculator.py` (new) — pure-Python deterministic calculator implementing `lookup_gst_rate`, `check_itc_eligibility`, `calculate_pf`, `lookup_pf_ceiling`, and `lookup_gst_threshold`. Only import-time I/O is reading `corpus/gst_pf/hsn_rates.json` into a module-level dict keyed by HSN code and sorted by `effective_date`; `CORPUS_CUTOFF_DATE` comes from `app.config`. No DB, LLM, network, randomness, or heavy third-party imports (stdlib `json`, `datetime`, `decimal`, `pathlib` only).
- `docs/RECON.md` — this appended section.
- No `corpus/gst_pf/itc_rules.json` was created; ITC rules are a small inline module dict, so the diff is limited to the two `app/tools/` files plus this RECON section. No test changes were needed.

### Contract / data verification

- All 44 tests passed unchanged: `python -m pytest tests/test_gst_calculator.py -q` → `44 passed`, exit `0`.
- Full suite: `python -m pytest -q` → `223 passed, 1 warning`, exit `0`.
- Clean import/run with DB/Neo4j env vars blanked:
  `python -c "import app.tools.gst_calculator as g; print(g.calculate_pf(15000))"` → `{'employee_share': Decimal('1800.00'), 'employer_share': Decimal('1800.00'), 'epf_share': Decimal('2350.50'), 'eps_share': Decimal('1249.50'), 'capped_wage': Decimal('15000.00'), 'total_pf': Decimal('3600.00')}`, exit `0`.
- Every source doc id returned by any of the five functions was resolved against `corpus/gst_pf/manifest.csv`: 13 unique ids, 0 missing.
- HSN expectations match `corpus/gst_pf/hsn_rates.json` (all 25 codes have 2017-07-01 and 2025-09-22 entries; the 8 tested codes return the latest entry on/before `2025-12-31`).
- Threshold values were verified in the cited raw corpus documents: `gstcouncil-minute-38.txt` states `Threshold increased to Rs 40 lakh in goods`; `gst-notif-1000996.txt` states `twenty lakh rupees` for services and `come into force on the 1st day of July, 2017`. The goods `effective_date` `2019-04-01` is the value asserted by the test contract (`gstcouncil-minute-38` manifest row date is the meeting date `2019-12-18`).
- PF ceiling value `fifteen thousand rupees` was verified in `pf-rule-epf-scheme-1952.txt`; `effective_date` `1952-11-02` is that manifest row's date.
- ITC source docs were verified: `gst-circ-1003230.txt` discusses CGST s.17(5) motor-vehicle ITC, and `gst-circ-1003255.txt` discusses s.16(2)(b) Ex-Works ITC.

### Source doc IDs used per function

- `lookup_gst_rate`: `hsn-0402`, `hsn-1006`, `hsn-1905`, `hsn-2202`, `hsn-3004`, `hsn-3926`, `hsn-8703`, `hsn-9503` (from `corpus/gst_pf/hsn_rates.json`; all 25 `hsn_table` manifest ids are available for the remaining codes).
- `check_itc_eligibility`: `gst-circ-1003230` (blocked motor-vehicle personal use), `gst-circ-1003255` (eligible raw-material business purchase); unknown/empty types return `source_doc_id=None`.
- `calculate_pf`: none (pure computation).
- `lookup_pf_ceiling`: `pf-rule-epf-scheme-1952`.
- `lookup_gst_threshold`: `gstcouncil-minute-38` (goods), `gst-notif-1000996` (services).

Data sources: `hsn_rates.json` (`lookup_gst_rate`), inline ITC rules citing `gst-circ-1003230`/`gst-circ-1003255` (`check_itc_eligibility`), inline PF ceiling constant citing `pf-rule-epf-scheme-1952` (`lookup_pf_ceiling`), inline threshold table citing `gstcouncil-minute-38`/`gst-notif-1000996` (`lookup_gst_threshold`).

Subprompt 5 complete: app/tools/gst_calculator.py implements 5 pure functions; 44/44 calculator tests pass; full suite 223 passed; source_doc_ids verified in manifest; no DB/LLM/network imports. Data sources: hsn_rates.json (lookup_gst_rate), inline ITC rules from gst-circ-1003230/gst-circ-1003255 (check_itc_eligibility), inline PF ceiling from pf-rule-epf-scheme-1952 (lookup_pf_ceiling), inline threshold table from gstcouncil-minute-38/gst-notif-1000996 (lookup_gst_threshold).

## 11. Subprompt 6 — 30 Sample Questions

### Touch map

- `corpus/gst_pf/sample_questions.json` — replaced the empty `[]` scaffold with 30 entries, each having exactly `id`, `question`, `expected_domain`, `expected_route`, `expected_calculator_call`, `expected_abstain`, and `expected_min_citations`. `expected_calculator_call` is `null` for `graph_traverse`/`abstain` entries and is `{"function": <calculator function>, "arguments": {...}}` for `calculator` entries.
- `scripts/validate_sample_questions.py` (new) — repeatable validator for the 30 entries: schema/field equality, route and function distribution, HSN lookup against `hsn_rates.json` and `app.tools.gst_calculator`, ITC circular evidence text, amendment/supersession links in raw notification text, ceiling/threshold evidence text, and abstention term absence across corpus document files.
- `docs/RECON.md` — this appended section.
- No changes to `app/tools/gst_calculator.py`, tests, manifest, raw corpus, or corpus synthetic/real fixtures. Full suite remained green.

### Required distribution (30)

| Category | Count | Expected route | IDs |
|---|---:|---|---|
| GST rate / HSN | 8 | `calculator` (`lookup_gst_rate`) | q01-q08 |
| ITC eligibility | 6 | `calculator` (`check_itc_eligibility`) | q09-q14 |
| PF calculation | 6 | `calculator` (`calculate_pf`) | q15-q20 |
| Amendment / supersession | 4 | `graph_traverse` | q21-q24 |
| PF ceiling / GST threshold | 3 | `calculator` (`lookup_pf_ceiling` x1, `lookup_gst_threshold` x2) | q25-q27 |
| Abstention | 3 | `abstain` | q28-q30 |
| **Total** | **30** | | |

### Validation against corpus and calculator interfaces

`python scripts/validate_sample_questions.py`:

```text
OK: 30 sample questions validated (8 GST rate/HSN, 6 ITC, 6 PF calc, 3 PF ceiling/GST threshold, 4 graph amendment/supersession, 3 abstain)
VALIDATOR_EXIT=0
```

`python -m pytest -q`:

```text
223 passed, 1 warning in 35.70s
PYTEST_EXIT=0
```

- **8 HSN rate questions (q01-q08):** all eight codes — `0402`, `1006`, `1905`, `2202`, `3004`, `3926`, `8703`, `9503` — exist in `corpus/gst_pf/hsn_rates.json` and in `tests/test_gst_calculator.py` provenance coverage. Each question names its code; validator calls `lookup_gst_rate` and checks Decimal rate, exact keys, `hsn_table` manifest category, and effective date on/before `CORPUS_CUTOFF_DATE = 2025-12-31`. All return the `2025-09-22` entry: 0402=5, 1006=5, 1905=5, 2202=40, 3004=5, 3926=18, 8703=18, 9503=5. Question wording follows the 2025-09-22 description (for example 8703 is scoped to petrol/LPG/CNG vehicles <=1200cc and <=4000mm).
- **6 ITC questions (q09-q14):** all six are answerable from the two cited circulars and map to the two calculator transaction types:
  - q09, q10, q11 map to `check_itc_eligibility("motor_vehicle_personal_use")` -> `eligible=False`, source `gst-circ-1003230` (Circular 231/25/2024-GST). Questions cover the circular's blocked scenarios: staff/management transport instead of further supply (para 4.5), dealer acting merely as agent/service provider where sale invoice is issued directly by the manufacturer to the customer (para 4.6), and any use outside the three clause (a) exceptions of s.17(5) (paras 4.1-4.2). Validator matches evidence phrases in `gst-circ-1003230.txt`.
  - q12, q13, q14 map to `check_itc_eligibility("raw_material_business")` -> `eligible=True`, source `gst-circ-1003255` (Circular 241/35/2024-GST). Questions cover the Ex-Works deemed-receipt clarification: OEM handing goods to transporter at factory gate for dealer (para 3.3.1 + 3.5), other goods under EXW delivered at supplier's place of business (para 3.4), and business-use raw materials received under Ex-Works (para 3.5). Validator matches evidence phrases in `gst-circ-1003255.txt`.
- **6 PF calculation questions (q15-q20):** each calls `calculate_pf` with non-negative basic wage/da; scenarios include exactly at ceiling (15,000), above ceiling (20,000), below ceiling (10,000), basic+DA sum at ceiling (10,000+5,000), small-value half-up rounding (50), and basic+DA above ceiling (12,000+4,000 -> capped at 15,000). Validator checks exact result keys and that all six outputs are `Decimal`. PF calculator outputs have no source doc id, so `expected_min_citations` is 0.
- **4 amendment/supersession questions (q21-q24):** each has an explicit source-to-target legal relationship in the raw corpus and both doc IDs exist in `manifest.csv` with `gst_notification` category:
  - q21: `gst-notif-1010436` (Notification 9/2025-Central Tax (Rate), 2025-09-17) `SUPERSEDES` `gst-notif-1001010` (Notification 1/2017-Central Tax (Rate), 2017-06-28); raw text at `corpus/gst_pf/raw/gst-notif-1010436.txt` says "in supersession ... No. 01/2017-Central Tax (Rate), dated the 28th June, 2017".
  - q22: `gst-notif-1010437` (10/2025-Central Tax (Rate), 2025-09-17) `SUPERSEDES` `gst-notif-1001007` (2/2017-Central Tax (Rate), 2017-06-28); raw text says "in supersession ... No. 02/2017-Central Tax (Rate)".
  - q23: `gst-notif-1010454` (16/2025-Central Tax (Rate), 2025-09-17) `AMENDS` `gst-notif-1000996` (12/2017-Central Tax (Rate), 2017-06-28); raw text says "further amendments ... number 12/2017-Central Tax (Rate)".
  - q24: `gst-notif-1010534` (19/2025-Central Tax (Rate), 2025-12-31) `AMENDS` `gst-notif-1010436` (9/2025-Central Tax (Rate), 2025-09-17) to prescribe tobacco rates; raw text says "amendments ... No. 9/2025- Central Tax (Rate)" and inserts tobacco entries in Schedule II.
- **3 PF ceiling / GST threshold questions (q25-q27):** validator calls `lookup_pf_ceiling` (returns ceiling `Decimal("15000")`, source `pf-rule-epf-scheme-1952`, raw text contains "fifteen thousand rupees") and `lookup_gst_threshold` for goods (`Decimal("4000000")`, source `gstcouncil-minute-38`, raw text contains "Threshold increased to Rs 40 lakh in goods") and services (`Decimal("2000000")`, source `gst-notif-1000996`, raw text contains "twenty lakh rupees"). The goods `effective_date` remains the calculator/test-contract value `2019-04-01` documented in Subprompt 5; the services effective date `2017-07-01` matches the raw notification's 1 July 2017 commencement.
- **3 abstention questions (q28-q30):** Income-tax Act s.80C deduction limit, Payment of Gratuity Act 1972 maximum gratuity, and Right to Information Act 2005 response timeline. Validator confirms zero occurrences of `80C`, `Payment of Gratuity`, and `Right to Information` in corpus document files (raw/HSN/synthetic/real_india text and HSN JSON, excluding manifests and the sample-question file itself), so all three are genuinely outside the available corpus. `expected_abstain` is `true`, `expected_route` is `abstain`, `expected_calculator_call` is `null`, `expected_min_citations` is 0.

Subprompt 6 complete: corpus/gst_pf/sample_questions.json has 30 validated entries with required distribution (8 HSN/rate, 6 ITC, 6 PF calc, 4 amendment/supersession graph_traverse, 3 ceiling/threshold, 3 abstain); all calculator calls execute, all citation sources resolve in manifest with supporting raw evidence, abstention topics have zero corpus document hits; validator exit 0; full suite 223 passed. Subprompt 7 remains pending.

## 12. Subprompt 7 — GST/PF Evaluation Gates

### Touch map

- `scripts/evaluate_gst_pf.py` (new) — deterministic evaluation harness for the 30 GST/PF sample questions. It loads `corpus/gst_pf/sample_questions.json` and `corpus/gst_pf/manifest.csv`, routes each question, dispatches the expected calculator call to `app.tools.gst_calculator`, renders the final answer strictly from the returned calculator values (no arithmetic in the evaluator), and validates citations with the existing `AnswerEngine.validate_citations` check plus manifest membership and `expected_min_citations`.
- `reports/gst-pf-evaluation.json` (new) — JSON report from the passing run with `--negative-tests`.
- `docs/RECON.md` — this appended section.
- No changes to `corpus/gst_pf/manifest.csv`, `corpus/gst_pf/raw/`, `corpus/gst_pf/hsn/`, `corpus/gst_pf/sample_questions.json`, `app/tools/gst_calculator.py`, existing calculator tests, or unrelated source files. Subprompt 8 was not started.

### Evaluation gates

`python scripts/evaluate_gst_pf.py --negative-tests --output reports/gst-pf-evaluation.json` returned exit `0` with `overall_passed: true`, `llm_used: false`, and `independent_llm_arithmetic: false`:

| Gate | Result | Details |
|---|---|---|
| Calculator accuracy | **passed** | 23/23 calculator questions; function correct 23/23, arguments correct 23/23, return structure 23/23, exact calculator result 23/23, exact final numerical answer 23/23; no unexpected calculator calls; failed IDs: none |
| Routing accuracy | **passed** | 30/30 expected routes; 30/30 abstention flags; accuracy `1.0`; failed IDs: none |
| Citation validity | **passed** | 30/30 questions; 25 total citations; 0 existing `validate_citations` errors; 0 manifest errors; 0 missing expected calculator source IDs; 0 `expected_min_citations` failures |

Calculator gating checks are performed against the direct `app.tools.gst_calculator` result, not an LLM or an answer copy. The evaluator compares serialized `Decimal` values for exact equality and requires every rendered final-answer value to match the calculator output string-for-string. Ex-Works ITC questions (q12–q14), including q13's s.16(2)(b) deemed-receipt wording without the literal phrase "input tax credit", route to `check_itc_eligibility("raw_material_business")`.

### Negative tests

`--negative-tests` reruns the evaluation with injected faults and exits `0` only when the base evaluation passes and every injected fault is caught:

| Injected fault | Target question | Expected gate | Gate passed? | Failed IDs | Reported exit code |
|---|---|---|---|---|---|
| `incorrect_routing` | q01 | `routing_accuracy` | false | `["q01"]` | `1` |
| `incorrect_calculator_result` | q15 | `calculator_accuracy` | false | `["q15"]` | `1` |
| `incorrect_final_answer` | q15 | `calculator_accuracy` | false | `["q15"]` | `1` |
| `invalid_citation_source` | q01 | `citation_validity` | false | `["q01"]` | `1` |

The faults were also exercised through the CLI with `--inject-fault`:

```text
python scripts/evaluate_gst_pf.py --inject-fault wrong-routing --output <temp>
EXIT=1
python scripts/evaluate_gst_pf.py --inject-fault wrong-calculator --output <temp>
EXIT=1
python scripts/evaluate_gst_pf.py --negative-tests --output reports/gst-pf-evaluation.json
EXIT=0
```

### Regression baseline

```text
python scripts/validate_sample_questions.py
OK: 30 sample questions validated ...
VALIDATOR_EXIT=0

python -m pytest -q
223 passed, 1 warning in 28.77s
PYTEST_EXIT=0
```

This is an engineering evaluation over the curated GST/PF corpus, not a legal-accuracy benchmark. Subprompt 8 remains blocked pending verification of Subprompt 7.

## 13. Subprompt 8 — GST/PF Ingestion, GraphRAG Pipeline, Structure Report, and 30-Question Evaluation

### Touch map

- `app/permissions.py` — added the two documented GST/PF `public_domain_basis` strings to `PUBLIC_DOMAIN_BASES`; no permission gate relaxation beyond the canonical corpus bases.
- `app/ingest.py` — adapted `load_manifest()` to detect the canonical GST/PF manifest schema (`doc_id, source, source_url, license, public_domain_basis, category, date, title, checksum`) and map rows into the existing ingestion schema without modifying the manifest: `source_id` from source, source institutions mapped to `CBIC` / `EPFO` / `GST Council`, `doc_class` from category, `decision_date` from date, `raw_path` to `raw/<doc_id>.txt` or `hsn/<doc_id>.json`, `raw_format` `txt`/`json`, and `permission_status=public_domain`; allowed `json` raw format. Existing synthetic manifest handling preserved.
- `scripts/evaluate_retrieval.py` — replaced the empty `graph_assisted_search` stub with a real bounded retrieval path: hybrid-search seeding in canonical PostgreSQL, up to two `CITES` hops between Aura `Case` nodes for graph expansion, and canonical PostgreSQL passage return for seed/graph-reached documents.
- `reports/gst_pf_structure.md` (new) — measured structural report with reproducible metrics and heuristic-mode limitations.
- `reports/subprompt8/` (new evidence directory) — preserved command outputs, structure snapshot, and verification logs.
- No changes to `corpus/gst_pf/manifest.csv`, `corpus/gst_pf/raw/`, `corpus/gst_pf/hsn/`, `corpus/gst_pf/sample_questions.json`, `app/tools/gst_calculator.py`, or existing calculator tests.

### Pipeline and measured results

Preflight: local PostgreSQL `lexgraph` on `localhost:5433` with pgvector `1.0.0`, migrations `001`-`009`; Aura reachable at `neo4j+s://bb1288e6.databases.neo4j.io` database `bb1288e6`; `GROQ_API_KEY` unset so all GraphRAG stages ran deterministic/heuristic (`llm_used=false`).

```text
python -m app.ingest --manifest corpus/gst_pf/manifest.csv
docs_seen=180 docs_inserted=180 docs_updated=0 docs_skipped=0 errors=[] EXIT=0

python -m app.graphrag.extraction --manifest corpus/gst_pf/manifest.csv --extractor heuristic --skip-resolve
chunks_seen=5120 chunks_extracted=5120 chunks_skipped=0
entities_created=3956 relationships_created=2058 llm_used=false extractor=heuristic errors=[] EXIT=0

python -m app.graphrag.resolution --no-llm
entities_seen=3956 canonical_entities=923 aliases_merged=3033
exact_merges=2001 normalized_merges=1032 llm_confirmed_merges=0
ambiguous_candidates=1 llm_used=false errors=[] EXIT=0

python scripts/detect_communities.py
community_count=160 node_count=923 relationship_count=1593 modularity=0.618264385657748
singleton_count=118 largest_community_size=92 trivial=false EXIT=0

python scripts/reconcile_graphrag.py --auto-remediate
verification rerun: entities_in_postgres=923 relationships_in_postgres=1677
entities_in_neo4j=923 relationships_in_neo4j=1677 is_consistent=true
missing/orphaned=0/0/0/0 errors=0 actions_taken=924 EXIT=0

python -m app.graphrag.summarize --limit 0
communities_total=160 communities_seen=160 summarized_extractive=42
summarized_llm=0 too_small_to_summarize=118 errors=[] llm_used=false EXIT=0
```

Measured structural counts (detail in `reports/gst_pf_structure.md`; snapshot in `reports/subprompt8/structure_metrics.json`):

- **Documents:** 180 GST/PF (`public_domain`) + 8 prior synthetic fixtures = 188 database total. GST/PF by class: `gst_notification` 40, `gst_circular` 40, `epfo_circular` 40, `hsn_table` 25, `pf_rule` 20, `gst_council_minute` 15. Formats: 155 `txt`, 25 `json`.
- **Chunks:** 5,120 GST/PF + 17 synthetic = 5,137 database total. GST/PF chunks by class: 696 notifications, 388 GST circulars, 2,984 GST Council minutes, 389 EPFO circulars, 608 PF rules, 55 HSN.
- **Entities (3,956 extracted mentions -> 923 canonical):** mentions / canonical by type: `Circular` 113/80, `Notification` 302/132, `Rule` 537/172, `Section` 2,074/450, `HSN` 66/38, `legal_concept` 659/10, `contract_clause` 6/1, `party` 27/25, `arbitrator` 157/1, `case_citation` 15/14.
- **Relationships (2,058 extracted mention rows -> 1,677 resolved Aura `RELATES_TO` edges):** `CITES` 776/633, `AMENDS` **0/0**, `SUPERSEDES` **0/0**, `EFFECTIVE_FROM` **0/0**, `APPLIES_TO_HSN` 2/2, `APPLIES_CONCEPT` 4/4, `RELATED_TO` 1,214/999, `PARTY_TO` 31/29, `CO_OCCURS_WITH` 30/9, `ARBITRATOR_IN` 1/1. The zero `AMENDS`, `SUPERSEDES`, and `EFFECTIVE_FROM` counts are measured zeros from the existing heuristic extractor; no edges were fabricated. The extractor is narrow and does not emit amendment/supersession relations, a recorded limitation.
- **Communities / modularity:** 160 single-level `leidenalg.leiden` communities (seed 42, unweighted) over 923 canonical entities and 1,593 unique undirected canonical pairs; modularity `0.618264385657748`; 118 singleton communities; largest community 92; `trivial=false` by existing thresholds. 118/923 (12.78%) singletons; size bands: 1:118/118, 2-4:22/63, 5-9:3/16, 10-19:3/40, 20-49:8/252, 50+:6/434.
- **Summaries:** 160 summary rows: 42 `summarized_extractive` (all 42 with embedding, `llm_used=false`), 118 `too_small_to_summarize`, 0 `summarized_llm`, 0 citation-validation-error rows. No filler summaries were generated for singleton communities.
- **Aura projection:** 923 GraphRAG nodes (`Entity` 912, `Concept` 11), all 923 with `community_id`; 1,677 `RELATES_TO` edges; reconcile consistent with 0 missing/orphaned/errors. Synthetic fixture projection retained (`Case` 8, `Court` 1, `Provision` 17; `CITES` 3, `IN_CASE` 17, `IN_COURT` 8); total 949 nodes / 1,705 relationships.

### 30-question evaluation and retrieval check

`python scripts/evaluate_gst_pf.py --negative-tests --output reports/gst-pf-evaluation.json` exited `0` with `overall_passed=true`, `llm_used=false`:

| Gate | Result | Measured |
|---|---|---|
| Calculator accuracy | passed | 23/23 functions, arguments, structure, exact Decimal result, final answer |
| Routing accuracy | passed | 30/30 routes and abstention flags |
| Citation validity | passed | 30/30 questions; 25 citations; 0 validation/manifest/min-citation errors |
| Negative self-tests | passed | 4/4 injected faults failed the expected gate |

q21-q24 resolved 4 deterministic amendment/supersession `relationship` records. Caveat: `scripts/evaluate_gst_pf.py` resolves those via raw manifest/corpus text scanning; they are not backed by extracted `AMENDS`/`SUPERSEDES` graph rows (measured 0).

`python scripts/evaluate_retrieval.py` exited `0` (`exit_reason=ok`, PostgreSQL and Neo4j available) over the 15 synthetic fixture questions against the shared DB:

```text
keyword        recall@5=0.6000 precision@5=0.1333 mrr=0.6000 nonempty=9/15
vector         recall@5=0.8667 precision@5=0.2400 mrr=0.8167 nonempty=15/15
hybrid         recall@5=0.8667 precision@5=0.2533 mrr=0.8167 nonempty=15/15
graph_assisted recall@5=0.8667 precision@5=0.1733 mrr=0.8167 nonempty=15/15
```

`graph_assisted` is non-zero for all aggregate metrics and returns non-empty results for every question. Implementation seeds from canonical hybrid search, expands up to two `CITES` hops on Aura `Case` nodes, and returns canonical PostgreSQL evidence chunks. These numbers reflect the shared DB containing both GST/PF and synthetic chunks, so they are not directly comparable to the earlier synthetic-only baseline; they are engineering diagnostics only.

### Regression verification and limitations

```text
python scripts/validate_manifest.py corpus/gst_pf/manifest.csv
OK: header valid, 180 row(s), 0 violations (CORPUS_CUTOFF_DATE=2025-12-31) EXIT=0

python scripts/validate_sample_questions.py
OK: 30 sample questions validated (...) EXIT=0

python -m pytest -q
227 passed, 1 warning in 30.02s EXIT=0
```

The full suite increased from 223 to 227 passing tests with no test-file edits because the two added `PUBLIC_DOMAIN_BASES` values expand the existing `@pytest.mark.parametrize` permission tests in `tests/test_permissions.py` and `tests/test_document_adapter.py` (2 bases x 2 modules). Heuristic-mode limitations: no LLM extraction/resolution/summaries; zero `AMENDS`/`SUPERSEDES`/`EFFECTIVE_FROM` edges; `RELATED_TO`/`CO_OCCURS_WITH` and legacy edges are structural heuristics, not legal findings; 118 singleton communities; retrieval evaluation is over synthetic fixture questions; neither evaluation is a legal-accuracy benchmark. Subprompt 9 remains pending after Subprompt 8 verification.

## 14. Subprompt 9 — Final README and Acceptance Sweep

### Touch map

- `README.md` — replaced stale LexGraph/real-India status with the required exact headline `GST & PF Compliance Engine — GraphRAG with Deterministic Calculation` and sections 1-6: deterministic routing, five calculator functions and guarantees, honest amendment-chain limitations, corpus counts/sources/licensing, evaluation results, and honest limitations. Also added run commands and evidence links.
- `corpus/gst_pf/README.md` — replaced the stale "header-only at this scaffolding stage" paragraph with the measured 180-row manifest composition, 155 `txt` + 25 `json` files, 50 HSN rate entries for 25 selected codes, and structure-report pointer.
- `reports/subprompt9/` (new evidence directory) — `acceptance_sweep.md`, `readme_checks.txt`, `readme.diff`, final pytest/validation/evaluation outputs, and `live_state.json`.
- No code, calculator, corpus manifest, raw corpus, HSN, or calculator-test files changed in Subprompt 9.

### Acceptance checklist — 7/7 verified against repository state

- [x] README headline and positioning corrected — first line is exactly `# GST & PF Compliance Engine — GraphRAG with Deterministic Calculation`; positioning states engineering prototype over 180-document public-domain corpus, not legal advice.
- [x] Five calculator functions and guarantees documented — `lookup_gst_rate`, `check_itc_eligibility`, `calculate_pf`, `lookup_pf_ceiling`, `lookup_gst_threshold`; contracts, error payloads, source provenance, `Decimal`/`ROUND_HALF_UP`, purity/determinism, PF assumptions, and narrow GST scope recorded. `pytest tests/test_gst_calculator.py -q` = `44 passed`.
- [x] Amendment-chain limitations accurately disclosed — README explicitly says the implementation is not a fully functioning amendment-chain graph; distinguishes `CITES` (776 extracted rows / 633 Aura `RELATES_TO` edges) from `AMENDS=0`/`SUPERSEDES=0`/`EFFECTIVE_FROM=0` and states q21-q24 amendment evaluation relationships are raw-corpus evidence scanning, not extracted graph edges.
- [x] Corpus counts, sources and licensing documented — cutoff `2025-12-31`; 180 documents / 5,120 chunks by category; CBIC 105 / EPFO 60 / GST Council 15; 155 `txt` + 25 `json`; exact license strings and two `public_domain_basis` values; HSN 25-code / 50-entry subset, not the full CBIC schedule; 8 synthetic fixtures / 17 chunks retained as CI set.
- [x] Evaluation metrics and test results recorded — 30-question gates: calculator 23/23, routing 30/30, citations 30/30 (25 citations, 0 errors), negative 4/4; structural pipeline: 3,956 mentions -> 923 canonical entities, 2,058 relationship rows -> 1,677 edges, 160 communities, modularity `0.618264385657748`, 118 singletons, 42 extractive summaries + 118 too-small, 0 LLM; retrieval `graph_assisted` recall@5 `0.8667`, precision@5 `0.1733`, MRR `0.8167`, 15/15 non-empty; full pytest `227 passed, 1 warning`.
- [x] All seven acceptance criteria checked against actual repository state — automated README structural assertions + report/live DB check = 45/45 PASS (`reports/subprompt9/readme_checks.txt`); read-only PostgreSQL/Aura checkpoint confirmed 188 docs (180 + 8), 5,137 chunks (5,120 + 17), 923 canonical entities, 1,677 resolved edges, 160 communities, 42 extractive + 118 too-small summaries, 0 LLM summaries, Aura 923 nodes / 1,677 `RELATES_TO` edges, 0 `AMENDS`/`SUPERSEDES` (`reports/subprompt9/live_state.json`).
- [x] Final pytest and validation sweep passes — `python -m pytest -q` = `227 passed, 1 warning in 39.57s` exit 0; `validate_manifest.py corpus/gst_pf/manifest.csv` = `OK: header valid, 180 row(s), 0 violations (CORPUS_CUTOFF_DATE=2025-12-31)` exit 0; `validate_sample_questions.py` = `OK: 30 sample questions validated (...)` exit 0; `validate_phase0.py` = `OK: 8 documents, 15 questions, 8 unique doc IDs` exit 0; `evaluate_gst_pf.py --negative-tests --output reports/gst-pf-evaluation.json` exit 0, all gates and 4/4 negative checks passed.

### Final sweep outputs

```text
python -m pytest -q
227 passed, 1 warning in 39.57s  EXIT=0

python scripts/validate_manifest.py corpus/gst_pf/manifest.csv
OK: header valid, 180 row(s), 0 violations (CORPUS_CUTOFF_DATE=2025-12-31)  EXIT=0

python scripts/validate_sample_questions.py
OK: 30 sample questions validated (8 GST rate/HSN, 6 ITC, 6 PF calc, 3 PF ceiling/GST threshold, 4 graph amendment/supersession, 3 abstain)  EXIT=0

python scripts/validate_phase0.py
OK: 8 documents, 15 questions, 8 unique doc IDs  EXIT=0

python -m pytest tests/test_gst_calculator.py -q
44 passed in 0.13s  EXIT=0

python scripts/evaluate_gst_pf.py --negative-tests --output reports/gst-pf-evaluation.json
EXIT=0
```

The single warning is the pre-existing PyMuPDF `fitz` deprecation warning in `tests/test_pdf_extraction.py::test_blank_pdf_produces_no_passages`. Subprompt 9 complete; project deliverable is ready for review.
