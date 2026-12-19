# LexGraph — Final Readiness Review

Evidence base: repository state at commits `a5efe39` (initial commit, 82 files) and
`ca92094` (second commit: citation/provenance detail, insufficient-evidence state,
security headers, `SECURITY.md`). Files inspected include `README.md`,
`docs/phase-0-plan.md` … `docs/phase-4.md`, `docs/ui-decisions.md`,
`docs/scope-note.md`, `docs/manifest-format.md`, `design.md`, `SECURITY.md`,
`compose.yaml`, `Dockerfile`, `app/*.py`, `app/templates/*`, `app/static/style.css`,
`tests/*`, `scripts/*`, `corpus/*`, and
`LexGraph_Resume_Ready_Blueprint.pdf` (extracted text). No source files were
changed during this review.

Note on metrics: `README.md` contains a "Measured on 2026-11-29 from a local
PostgreSQL 16 + pgvector container" table (top-1 13/15, top-3 14/15, phrase
12/15, etc.). Docker Desktop is **not running** in this environment
(`docker ps` fails: docker API pipe not found), so PostgreSQL (5433) and Neo4j
(7687) are unreachable and those metrics cannot be reproduced here. They are
treated as historical synthetic-fixture engineering checks, not verified
results, and not evidence of legal research quality.

## 1. Implemented and verified features (no live services required)

**Application surface**
- FastAPI app (`app/main.py`) with `/`, `/search`, `/documents`,
  `/documents/{doc_id}`, `/health`, `/api/documents`, `/api/documents/{doc_id}`,
  `/api/search`, `/api/search/hybrid`, `/api/answer`, `/api/graph/status`,
  `/api/graph/traverse/{doc_id}`, `/api/graph/reconcile`.
- Jinja2 templates (`app/templates/base.html`, `search.html`, `document.html`,
  `documents.html`, `error.html`) and `app/static/style.css`.

**Search and retrieval stack**
- PostgreSQL full-text search (`chunks.tsv`, `plainto_tsquery`, `ts_rank`) in
  `app/search.py`.
- Vector search via pgvector cosine distance (`<=>`) over 384-dim embeddings
  (`app/embeddings.py` uses local `fastembed` `BAAI/bge-small-en-v1.5`,
  cached under `MODEL_CACHE_DIR`; no third-party API calls).
- Hybrid search blending normalized full-text + vector ranks
  (`app/hybrid_search.py`, `fts_weight` + `vector_weight = 1.0`, default
  0.3 / 0.7). Note: blueprint Phase 6 proposes RRF fusion; the implementation
  uses weighted blending instead — a documented deviation.
- Paragraph-aware chunking with exact character offsets (`app/chunking.py`).
- PDF text extraction with page-level provenance (`app/pdf_extraction.py`).

**Grounded answer generation**
- `/api/answer` drafts a local extractive answer (`app/answer.py`) with
  citations carrying `doc_id`, `chunk_id`, `char_start`, `char_end`, `text`,
  `url`, `score`.
- Structural citation validation: `chunk_id > 0`, `char_start >= 0`,
  `char_end > char_start`, non-empty `doc_id` (`app/answer.py:154-175`).
- Abstention paths: `no_retrieved_passages`, `insufficient_support`,
  `conflicting_passages`, `no_citable_passages`.
- Safety layer: retrieved corpus text treated as untrusted; instruction-like
  and role-impersonation patterns stripped from drafted answer text; original
  passage preserved verbatim only inside citations
  (`app/answer_safety.py`).
- Synthetic notice and disclaimer rendered on every page.

**Ingestion and permissions**
- Manifest-driven ingestion with SHA-256 fixture verification, idempotent
  re-ingestion, and `ingestion_runs` tracking (`app/ingest.py`).
- Permission gate: `synthetic` accepted; `cleared` requires non-empty
  `permission_ref`, `source_url`, `attribution_text`; `pending`, `restricted`,
  empty, unknown rejected before any database write
  (`app/permissions.py`, `app/document_adapter.py`).

**Graph (code present, service-dependent)**
- Neo4j evidence-graph projection with idempotent `MERGE` writes, parameterized
  Cypher, unique constraints on `pg_document_id`/`pg_chunk_id`/court/judge,
  bounded traversal (depth ≤ 3, fan-out ≤ 25), and PostgreSQL/Neo4j
  reconciliation (`app/graph.py`, `app/graph_reconcile.py`).
- Not implemented: entity extraction and typed evidence-backed edges
  (blueprint Phase 5). Graph nodes are documents/provisions/court/judge, not
  normalized legal entities.

**UI / accessibility**
- Skip-to-main link, keyboard-focusable controls, `:focus-visible` 2px link
  outline with 2px offset (`style.css:71-76`).
- Landmarks: `role="banner"` header, `role="contentinfo"` footer,
  `aria-label="Main"` navigation, `role="search"` form, `role="alert"` error
  panels (`base.html`, `search.html`).
- `prefers-reduced-motion: reduce` disables transitions/animations
  (`style.css:411-418`).
- Highlight uses `#E6E600` background with black text (`ui-decisions.md`).
- Max width 1280px centered; collapses to single column below 768px
  (`style.css:387-409`).

**Security**
- Security-headers middleware:
  `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer` (`app/main.py`).
- Query length validation (1–500 chars), limit validation (1–50), weight
  validation (sum to 1.0), traversal depth/fan-out bounds.
- Safe error rendering: exceptions caught and shown as plain error states; no
  stack traces leaked.
- No secrets configured or logged; `.env` gitignored; `.env.example` reference
  values only, not auto-loaded.
- `SECURITY.md` documents implemented safeguards and gaps.

**Verification**
- `ruff check app/ tests/ scripts/` — passed.
- Service-independent pytest suites — **81 passed, 0 failed**
  (`test_answer`, `test_answer_safety`, `test_chunking`, `test_permissions`,
  `test_document_adapter`, `test_pdf_extraction`, `test_graph`,
  `test_graph_traverse`, `test_graph_reconcile`, `test_security`).
- `scripts/validate_phase0.py` checks manifest/fixtures/phrases without DB or
  network (dependency-free validator).
- `docs/portfolio.md` — verified-facts portfolio materials (setup, architecture,
  corpus limits, demo steps, eval protocol, resume bullets).
- `docs/final-readiness-review.md` — this document.

## 2. Implemented features needing live PostgreSQL / Neo4j verification

- `test_web.py`, `test_ingest.py`, `test_hybrid_search_integration.py` require
  PostgreSQL (`lexgraph_test`) and were not run in this environment.
- `test_hybrid_search.py`, `test_search.py` require the embedding-model
  download (network) and DB-backed search; not run here.
- Citation support/validation against stored chunks (live DB resolution) —
  `validate_citations` is structural only; actual resolution against PostgreSQL
  is deferred to the caller/endpoint and not executed without a live DB.
- Abstention behavior over the live engineering question set
  (`/api/answer` on supported/unsupported/conflicting questions).
- Graph traceability: `GET /api/graph/traverse/{doc_id}`, `POST
  /api/graph/reconcile?auto_remediate=`, `GET /api/graph/status` all require a
  running Neo4j; `graph_assisted` retrieval returns `[]` when Neo4j is down.
- `/health` database probe requires PostgreSQL.
- Migration application (`python scripts/migrate.py`) and ingestion
  (`python -m app.ingest`) require PostgreSQL.
- Retrieval metrics (recall@5, precision@5, MRR) from `scripts/evaluate_retrieval.py`
  and search metrics from `scripts/evaluate_search.py` require PostgreSQL and
  pgvector; the `README.md` "Measured" table claims cannot be reproduced now.

## 3. Blueprint requirements still incomplete (per `LexGraph_Resume_Ready_Blueprint.pdf`)

**Stack / architecture deviations**
- Blueprint Phase 4 proposes a pinned Node/TypeScript workspace with Express API,
  PostgreSQL + Drizzle + pgvector, and Neo4j; Python only as a separate worker
  "if a concrete extraction or evaluation need makes a separate service
  worthwhile." The actual implementation is a Python/FastAPI/psycopg app where
  Python is the main service, not a sidecar. This is an intentional but
  undocumented deviation from the blueprint's proposed stack.
- Blueprint Phase 6 proposes Reciprocal Rank Fusion (RRF) to fuse ranked lists.
  The implementation uses weighted score blending (`fts_weight`/`vector_weight`),
  not RRF.
- Blueprint Phase 5 proposes legal entity extraction and typed evidence-backed
  edges in Neo4j; no entity extraction is implemented.

**Evaluation (Phase 8)**
- Blueprint calls for a fixed, manually reviewed set of 50–100 questions over the
  chosen (permitted) corpus, comparing keyword/vector/hybrid/graph-assisted
  retrieval, reporting Recall@5/Precision@5/MRR/citation support/abstention,
  with exact dataset size, protocol, run date, code version, and actual measured
  values documented. The actual evaluation set is synthetic fixtures
  (15 retrieval + 10 engineering + 10 answer questions), not manually reviewed
  over a permitted real corpus, and no measured values are currently reproducible
  without live services.
- Blueprint warns: never invent a percentage, dataset size, accuracy, or impact
  claim; do not claim "improved Recall@5 by X%" without a baseline, fixed
  protocol, exact comparison, and repeatable run. No such claims are made.

**Resume-readiness scorecard (blueprint)**
- 7/10 tier ("Grounded answers, citation checks, tests, reproducible setup") is
  conditionally met: code exists for grounded answers, citation checks, and
  tests, but the demo is not stable/verified without live PostgreSQL/Neo4j, and
  setup cannot be fully reproduced without those services.

**Other incomplete items**
- Real judgments / permitted real corpus ingestion: explicitly out of scope;
  corpus is synthetic fixtures only (`corpus/README.md`, `docs/scope-note.md`).
- Legal research-quality claims: disclaimed everywhere; no claim of legal
  accuracy or real-world retrieval quality.
- External LLM calls / hosted inference: deliberately not built
  (`docs/phase-3.md`).
- Graph visualization UI: deliberately deferred (`docs/ui-decisions.md`).
- User accounts / public deployment: not built (`README.md`).
- OCR ingestion: text-based PDFs only (`README.md`).
- Rate limiter on endpoints: documented gap in `SECURITY.md`.
- Authentication/authorization (incl. protected graph reconciliation): documented
  gap in `SECURITY.md`.
- CSRF protection: GET-only HTML forms currently; revisit if POST forms added.
- Dependency lockfile: `requirements.txt` pins versions but no lockfile beyond
  pip metadata.

## 4. Items blocked on real-source permission or a permitted corpus

- Ingestion of real judgments: blocked. Permission gate rejects
  `pending`/`restricted`/unknown; `cleared` requires documented
  `permission_ref`, `source_url`, `attribution_text`. No real corpus or
  permission is established (`docs/manifest-format.md`, `corpus/README.md`).
- Legal-evaluation gate (human-reviewed question set over a permitted real
  corpus): pending; not established (`docs/phase-3.md`,
  `scripts/evaluate_retrieval.py`).
- All corpus provenance is synthetic: eight fictional fixtures
  (`lexg-001`…`lexg-008`) plus one synthetic PDF; fictional court, people,
  cases, citations, statute. Not legal authority; must not be cited.

## 5. Resume claims — supported vs. not yet

**Supported by current evidence**
- Built a local, extractive legal passage-search application (FastAPI, Jinja2,
  PostgreSQL/pgvector design) with citation-linked results traceable to exact
  character offsets in stored documents.
- Implemented keyword (full-text tsvector), vector (pgvector cosine), and
  weighted hybrid retrieval; bounded Neo4j evidence-graph projection with
  idempotent `MERGE` writes and evidence traceability.
- Added a safety layer treating retrieved corpus text as untrusted:
  instruction-like prompt-injection patterns stripped from drafted answers;
  citations preserve passages verbatim.
- Implemented extractive answer drafting with structural citation validation,
  abstention paths (no evidence / insufficient support / conflicting passages),
  and synthetic-data disclaimer on every page.
- Built ingestion pipeline with permission gating (synthetic/cleared only;
  pending/restricted rejected), SHA-256 fixture verification, and PDF text
  extraction with page-level provenance.
- Wrote a reproducible retrieval evaluation harness (k=5, recall@5,
  precision@5, MRR) over synthetic fixtures; labeled engineering-only with
  service-dependent results pending live PostgreSQL and Neo4j.
- Hardened UI for keyboard access, visible focus, landmarks, reduced motion,
  and security headers (X-Content-Type-Options, X-Frame-Options,
  Referrer-Policy).
- 81 service-independent tests pass; `ruff` clean.

**Claims I must not make yet**
- Any specific retrieval metric value (top-1/top-3/phrase/recall@5) as a
  verified current result — the `README.md` measured table is a historical claim
  not reproducible without PostgreSQL/pgvector and Neo4j.
- Legal research quality, legal accuracy, or suitability for legal advice —
  explicitly disclaimed in `README.md`, `docs/phase-3.md`, `docs/scope-note.md`,
  `corpus/README.md`.
- That the full demo was verified — `/api/answer`, graph traversal, reconcile,
  and `/health` require live PostgreSQL/Neo4j which are not running.
- That graph traceability or citation support against stored chunks is verified
  in this environment — both require live services.
- A dependency lockfile or production deployment readiness.
- Any blueprint resume bullet with `[N]`/`[measured result]` placeholders
  filled in — no permitted corpus or measured results exist to substitute.

## Gaps requiring live services or permission before release

| Area | Gap |
|---|---|
| Corpus provenance | Synthetic only; real-source expansion needs documented permission |
| Graph traceability | Not executed (Neo4j unreachable) |
| Citation support | Structural validation only; live-DB resolution not run |
| Abstention evaluation | Not run against live engineering question set |
| Accessibility | Implemented for server-rendered UI; not audited with live services |
| Security | Rate limiting, auth, CSRF (if POST forms), secret scanning, lockfile — gaps documented in `SECURITY.md` |
| Reproducibility | `README.md` metrics table not reproducible without Docker/PostgreSQL/Neo4j |
| Demo readiness | Blocked on Docker Desktop daemon + PostgreSQL 16 + pgvector + Neo4j 5 |

## Files and commits used as evidence

- `a5efe39` Initial commit (82 files): app source, templates, CSS, corpus,
  migrations, scripts, tests, docs, compose.yaml, Dockerfile.
- `ca92094` Add citation/provenance detail, insufficient-evidence state,
  security headers, `SECURITY.md` (4 files: `app/main.py`, `app/static/style.css`,
  `app/templates/search.html`, `SECURITY.md`).
- Key files inspected: `README.md`, `app/main.py`, `app/answer.py`,
  `app/answer_safety.py`, `app/hybrid_search.py`, `app/search.py`,
  `app/embeddings.py`, `app/chunking.py`, `app/pdf_extraction.py`,
  `app/ingest.py`, `app/permissions.py`, `app/document_adapter.py`,
  `app/graph.py`, `app/graph_reconcile.py`, `app/templates/base.html`,
  `app/templates/search.html`, `app/templates/document.html`, `app/static/style.css`,
  `tests/test_*.py` (service-independent suites), `scripts/evaluate_retrieval.py`,
  `scripts/evaluate_search.py`, `scripts/validate_phase0.py`, `scripts/migrate.py`,
  `compose.yaml`, `Dockerfile`, `docs/phase-*.md`, `docs/ui-decisions.md`,
  `docs/scope-note.md`, `docs/manifest-format.md`, `design.md`, `SECURITY.md`,
  `docs/portfolio.md`, `LexGraph_Resume_Ready_Blueprint.pdf`.
