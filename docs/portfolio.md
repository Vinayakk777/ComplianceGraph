# LexGraph — Portfolio Materials

All facts below are verified against the implemented code in this repository.
Service-dependent evaluation (anything requiring PostgreSQL or Neo4j) is
explicitly labeled pending; no metrics are claimed while those services are
unavailable, and no claim of legal research quality is made anywhere here.

## Project identity

LexGraph is a local, extractive passage-search application over a synthetic
commercial-arbitration corpus. It is a research aid, not a legal research
product. Corpus text is fictional and labeled:

```
SYNTHETIC — NOT A REAL JUDGMENT
```

Disclaimer shown on every page:

```
Research aid. Verify against the official record.
```

## Verified implementation facts

### Application
- Framework: FastAPI 0.163.1, served with uvicorn 0.55.0.
- Entry point: `app/main.py`, `uvicorn app.main:app --host 0.0.0.0 --port 8000`.
- HTML UI: Jinja2 templates in `app/templates/`, single CSS file
  `app/static/style.css` (brutalist-inspired tokens from
  `docs/ui-decisions.md`: `#111111` ink, `#F4F4F4` surface, `#0000CC` link,
  `#CC0000` error, `#E6E600` highlight with black text, Courier New stack,
  sharp borders, no entry animations).
- API endpoints:
  - `GET /` — search home (synthetic corpus intro).
  - `GET /search?q=` — HTML passage search results.
  - `GET /documents` — document index.
  - `GET /documents/{doc_id}` — document viewer with passage highlighting.
  - `GET /api/documents`, `GET /api/documents/{doc_id}` — document JSON.
  - `GET /api/search?q=` — passage search JSON.
  - `GET /api/search/hybrid?q=` — hybrid full-text + vector JSON.
  - `GET /api/answer?q=` — extractive drafted answer with citations
    (`app/answer.py`, `app/answer_safety.py`).
  - `GET /api/graph/status` — Neo4j reachability and counts.
  - `GET /api/graph/traverse/{doc_id}` — bounded graph traversal.
  - `POST /api/graph/reconcile?auto_remediate=` — PostgreSQL/Neo4j
    reconciliation (idempotent `MERGE` writes).
  - `GET /health` — database reachability probe.
- Every factual answer claim is backed by a `Citation` resolving to
  `doc_id`, `chunk_id`, `char_start`, `char_end`, with exact offsets into the
  stored passage (`app/answer.py:14`). Citations are structurally validated
  (`chunk_id > 0`, `char_start >= 0`, `char_end > char_start`, non-empty
  `doc_id`).
- Answer generation is local and extractive: no external model is called and
  no corpus text leaves the application (`docs/phase-3.md`).
- Retrieved corpus text is treated as untrusted: instruction-like patterns
  (e.g. "ignore all prior instructions", `system:`, role impersonation) are
  stripped from drafted answer text; original passage text is preserved
  verbatim only inside citations (`app/answer_safety.py`).
- Abstention paths: no retrieved passages, insufficient support (all results
  below `ANSWER_MIN_SUPPORT_SCORE`), conflicting passages heuristic,
  no citable passages (`app/answer.py`).
- Traversal bounds: graph depth ≤ 3, fan-out ≤ 25
  (`app/graph.py:26-27`).
- Graph writes are idempotent `MERGE` operations parameterized by PostgreSQL
  primary keys; every node/edge carries `pg_table`/`pg_id` and evidence spans
  traceable to PostgreSQL chunks (`docs/phase-4.md`).

### Data and corpus
- Synthetic fixtures: 8 documents (`lexg-001` … `lexg-008`) in
  `corpus/synthetic/*.txt`, one PDF fixture (`corpus/synthetic/lexg-pdf-001.pdf`).
- Manifest: `corpus/manifest.csv` (8 rows, SHA-256 checksums,
  `permission_status = synthetic`, `source_url = synthetic://…`).
- Retrieval questions: 15 in `corpus/retrieval-questions.csv` with expected
  `doc_id` and `expected_phrase`.
- Answer-evaluation set: 10 questions in
  `corpus/answer-evaluation-questions.csv` — 5 supported, 3 unsupported,
  2 conflicting (`docs/phase-3.md`).
- Engineering retrieval set: 10 questions in
  `corpus/retrieval-engineering-questions.csv`, including unsupported
  queries expected to return no relevant document.
- Validation: `scripts/validate_phase0.py` checks manifest, fixture checksums,
  labels, and phrase presence without a database or network.
- Ingestion gate: `app/permissions.py` + `app/document_adapter.py` accept
  `synthetic` rows and `cleared` rows only with non-empty `permission_ref`,
  `source_url`, and `attribution_text`; `pending`/`restricted`/unknown are
  rejected before any database write (`docs/manifest-format.md`).
- No real judgments are ingested; corpus expansion to real documents requires
  documented permission (`corpus/README.md`).

### Retrieval stack (requires PostgreSQL + pgvector at runtime)
- Documents and chunks stored in PostgreSQL; `chunks.tsv` tsvector column for
  full-text search (`plainto_tsquery('english', …)`, `ts_rank`).
- Embeddings via local `fastembed` model `BAAI/bge-small-en-v1.5`, 384 dims,
  cached under `MODEL_CACHE_DIR` (`data/models`); pgvector cosine distance
  (`<=>`) for vector search.
- Hybrid search: independent full-text and vector searches, min-max normalized
  to [0, 1], blended with `fts_weight` + `vector_weight = 1.0`
  (default 0.3 / 0.7) (`app/hybrid_search.py`).
- Neo4j 5 evidence graph projection: `Case`, `Court`, `Judge`, `Provision`
  nodes; `CITES`, `INTERPRETS`, `BEFORE_JUDGE`, `IN_COURT` relationships;
  unique constraints on `pg_document_id`, `pg_chunk_id`, court name, judge name
  (`app/graph.py`).

### Evaluation protocol (engineering only; synthetic fixtures)
- Harness: `scripts/evaluate_retrieval.py`.
- Protocol: k = 5, `VECTOR_WEIGHT = 0.7`, `FTS_WEIGHT = 0.3`.
- Methods: keyword, vector, hybrid, graph_assisted.
- Metrics: `recall_at_5`, `precision_at_5`, `mrr`.
- Output: `reports/retrieval-evaluation.json` with `run_date`,
  `code_version` (git commit when available), corpus snapshot, protocol,
  service availability, per-method metrics, citation-resolution and abstention
  placeholders.
- Separate check: `scripts/evaluate_search.py` (top-1 / top-3 / phrase rate
  over retrieval questions), `scripts/evaluate_answers.py` (citation
  resolution and abstention over the answer-evaluation set).
- Human judgments of claim support are NOT performed and must not be inferred
  from these results (`docs/phase-3.md`).
- **Status: pending.** PostgreSQL (port 5433) and Neo4j (bolt 7687) are not
  reachable in this environment; Docker Desktop is installed but its daemon is
  not running, so the compose stack cannot be started. Service-dependent
  evaluation metrics cannot be produced or verified until those services are
  available. Do not treat the last synthetic-fixture run as a verified result.

## Setup instructions (service-independent parts)

1. Install dependencies:
   ```
   pip install -r requirements.txt
   ```
   (`fastembed` downloads the embedding model into `data/models` on first use.)
2. Review environment overrides (app does not auto-load `.env`; see
   `.env.example`):
   - `DATABASE_URL` (default `postgresql://lexgraph:lexgraph@localhost:5433/lexgraph`)
   - `NEO4J_URI` (default `bolt://localhost:7687`)
   - `ANSWER_MIN_SUPPORT_SCORE` (default `0.25`)
   - `ANSWER_MIN_PASSAGES` (default `1`)
   - `ANSWER_MAX_CITATIONS` (default `5`)
3. Start PostgreSQL 16 + pgvector and Neo4j 5 (see `compose.yaml`):
   ```
   docker compose up -d
   ```
   Wait until `db` and `neo4j` report healthy.
4. Apply migrations:
   ```
   python scripts/migrate.py
   ```
5. Ingest the corpus:
   ```
   python -m app.ingest --manifest corpus/manifest.csv
   ```
6. Run the server:
   ```
   uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```
7. Open `http://localhost:8000/search` in a browser.

## Demo steps (verified UI flow; backend steps require live services)

1. Open `/search`. The page shows the synthetic notice banner and an empty
   state suggesting an example query.
2. Enter a query (e.g. "Does an arbitration clause survive termination of the
   contract?") and submit.
3. Inspect results: each row shows title, court, citation, date, similarity
   score, highlighted matched terms, and an "Open source passage" link to the
   exact `char_start`–`char_end` span.
4. Click "Open source passage" → `/documents/{doc_id}?chunk=N&q=...`. The
   document viewer shows metadata (court, citation, case number, decision
   date, bench, permission status, source), the synthetic notice, attribution,
   and the full document text with the selected passage highlighted at exact
   offsets.
5. `GET /api/answer?q=…` returns a drafted answer, abstention flag/reason,
   citations, supporting passages, and citation validation errors.

All UI states are server-rendered: empty ("Start with a question"), error
(retry link), no results ("No passage matched"), and insufficient-evidence
(abstention reason from `/api/answer`).

## Accessibility and design compliance

- Skip-to-main link, keyboard-focusable controls, `:focus-visible` 2px link
  outline with 2px offset (`app/static/style.css:71-76`).
- Landmarks: `role="banner"` header, `role="contentinfo"` footer,
  `aria-label="Main"` navigation, `role="search"` form,
  `role="alert"` error panels (`app/templates/base.html`, `search.html`).
- `prefers-reduced-motion: reduce` disables transitions/animations
  (`style.css:411-418`).
- Highlight mark uses `#E6E600` background with black text
  (`ui-decisions.md` requirement).
- Max width 1280px centered; grid collapses to single column below 768px
  (`style.css:387-409`).

## Security and operational safeguards (verified)

### Implemented
- Input validation: `q` limited to 1–500 characters on query endpoints;
  `limit` limited to 1–50; weights validated to sum to 1.0
  (`app/main.py`, `app/hybrid_search.py`, `app/search.py`).
- Structural citation validation: `chunk_id > 0`, `char_start >= 0`,
  `char_end > char_start`, non-empty `doc_id` (`app/answer.py:154-175`).
- Safe errors: exceptions in endpoints are caught and rendered as plain error
  states; no stack traces are leaked to clients (`app/main.py`).
- Prompt-injection handling: `app/answer_safety.py` strips imperative and
  role-impersonation patterns from drafted answer text; citations preserve
  original passage verbatim as evidence only.
- No secrets are configured or logged; `.env` is gitignored and `.env.example`
  contains reference values only.
- Security headers middleware: `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`
  (`app/main.py`).
- Idempotent graph writes (`MERGE`, parameterized; no string interpolation of
  user data) (`app/graph.py`).

### Documented gaps (not implemented; require live services or product decision)
- **Rate limiting:** no rate limiter on any endpoint. Addition requires a
  storage backend and product decision; not implemented without a live service
  to verify against.
- **Authentication/authorization:** no user model; all endpoints are public.
  Protected operations (graph reconciliation mutates Neo4j) have no access
  control. Addition requires identity infrastructure.
- **CSRF protection:** form submissions are GET-only; no state-changing HTML
  forms exist. Revisit if POST forms are added.
- **Conflict detection:** answer conflict heuristic is keyword-based polarity,
  not a legal contradiction check (`docs/phase-3.md` known limitation).
- **Secret redaction:** no secrets exist in the codebase to redact; no
  secret-scanning hook is configured.
- **Dependency pinning:** `requirements.txt` pins exact versions; no lockfile
  beyond pip metadata.

## Corpus limitations (verified)

- All eight fixtures are fictional: fictional court, people, cases, citations,
  statute (Synthetic Commercial Arbitration Act, 2024). Not legal authority;
  must not be cited (`corpus/README.md`, `docs/scope-note.md`).
- Fifteen retrieval questions cover separability, kompetenz-kompetenz,
  set-aside, emergency arbitrator, disclosure, seat vs venue, costs, interest,
  commencement, arbitrability, referral, redaction, confidentiality.
- Answer-evaluation set distinguishes supported (5), unsupported (3), and
  conflicting (2) questions; automatic checks only, no human claim-support
  judgments.
- Synthetic performance does not establish legal accuracy or real-world
  retrieval quality (stated in every evaluation script and doc).

## Resume bullet drafts (tied to implemented work)

- Built a local, extractive legal passage-search application (FastAPI,
  Jinja2, PostgreSQL/pgvector) with citation-linked results traceable to exact
  character offsets in stored documents.
- Implemented keyword (full-text tsvector), vector (pgvector cosine), and
  weighted hybrid retrieval, plus a bounded Neo4j evidence-graph projection
  with idempotent `MERGE` writes and evidence traceability.
- Added a safety layer treating retrieved corpus text as untrusted data:
  instruction-like prompt-injection patterns are stripped from drafted answers
  while citations preserve passages verbatim.
- Implemented extractive answer drafting with structural citation validation,
  abstention paths (no evidence, insufficient support, conflicting passages),
  and a synthetic-data disclaimer on every page.
- Built ingestion pipeline with permission gating (synthetic/cleared only;
  pending/restricted rejected), SHA-256 fixture verification, and PDF text
  extraction with page-level provenance.
- Wrote a reproducible retrieval evaluation harness (k=5, recall@5,
  precision@5, MRR) over synthetic fixtures; labeled engineering-only with
  service-dependent results pending live PostgreSQL and Neo4j.
- Hardened UI for keyboard access, visible focus, landmarks, reduced motion,
  and security headers (X-Content-Type-Options, X-Frame-Options,
  Referrer-Policy).
