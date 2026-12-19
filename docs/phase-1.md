# LexGraph — Phase 1

Status: Phase 1 implementation. This is the first runnable application
milestone: source-linked vector search over the eight synthetic fixtures.

It is **not** a legal research product. The corpus is fictional engineering
data and cannot establish legal accuracy or real-world retrieval quality.

## Goal

Prove the end-to-end path:

1. Read a permissioned manifest.
2. Verify file checksums and permission status.
3. Split each document into passages with exact character offsets.
4. Embed passages locally.
5. Search passages by vector similarity.
6. Render a result and link back to the exact passage in its document.

## Architecture

| Layer | Choice |
|---|---|
| Backend | Python 3.11, FastAPI 0.163.1 |
| Database | PostgreSQL 16 with pgvector, via `pgvector/pgvector:pg16` |
| DB driver | psycopg 3.3.9 |
| Templates | Jinja2 3.1.6 |
| CSS | Plain CSS in `app/static/style.css` |
| Embeddings | `BAAI/bge-small-en-v1.5`, 384 dimensions, local ONNX via FastEmbed 0.9.1 |
| Tests | pytest 9.2.0, httpx 0.29.0 |

No document text is sent to a hosted inference API. FastEmbed downloads the
model once into `MODEL_CACHE_DIR` and runs it locally.

## Schema

Migrations live in `db/migrations/` and are applied by `scripts/migrate.py`.

| Table | Purpose |
|---|---|
| `sources` | One row per source, including permission status and attribution |
| `documents` | Manifest metadata, raw and normalized checksums, full text |
| `chunks` | Paragraph-aware passages, exact offsets, 384-dim embeddings |
| `ingestion_runs` | Per-run counts and per-document errors |
| `schema_migrations` | Applied migration filenames and checksums |

The `chunks.embedding` column is `vector(384)`. An HNSW cosine index is created
for nearest-neighbour search.

## Ingestion

Command:

```powershell
python -m app.ingest --manifest corpus/manifest.csv
```

Flow:

1. Parse the manifest and require the expected columns.
2. Validate every row's permission status **before** any database write.
3. Verify `raw_path` stays inside the repository.
4. Verify the file exists, the format matches the extension, and the SHA-256
   checksum matches when provided.
5. Normalize line endings and require synthetic fixtures to begin with
   `SYNTHETIC — NOT A REAL JUDGMENT`.
6. Chunk by paragraph, with sentence and whitespace-window fallbacks for long
   paragraphs. Each chunk stores `char_start`, `char_end`, and its exact text.
7. Embed passages and upsert documents and chunks in one transaction per
   document.
8. Record an `ingestion_runs` row with counts and errors.

Re-running the same manifest skips unchanged documents by comparing
`raw_sha256` and `text_sha256`. Changed documents have their chunks replaced.

## Permission gate

Implemented in `app/permissions.py`:

- `synthetic` is accepted.
- `cleared` is accepted only with a non-empty `permission_ref`, a source URL,
  and attribution text.
- `pending`, `restricted`, empty, and unknown statuses are rejected.

The gate runs before the ingestion run row is created, so a rejected manifest
writes nothing. Tests assert this.

## Search

`app/search.py` embeds the query with the BGE query instruction and orders
chunks by cosine distance:

```sql
ORDER BY c.embedding <=> %s::vector
```

The similarity score is `1 - cosine_distance`. This milestone is vector-only:
there is no keyword search, reranker, graph expansion, or generated answer.

## Routes

| Route | Purpose |
|---|---|
| `GET /` | Search page with an empty state |
| `GET /search?q=...` | Vector search results with highlighted query terms |
| `GET /documents` | Ingested document list |
| `GET /documents/{doc_id}?chunk=...&q=...` | Document viewer with passage highlight |
| `GET /health` | Database and model configuration health |
| `GET /api/documents` | Document list as JSON |
| `GET /api/documents/{doc_id}` | Document metadata and chunks as JSON |
| `GET /api/search?q=...&limit=...` | Search results as JSON |

## UI

The UI follows `docs/ui-decisions.md`:

- Off-black text, white paper, 2px hard borders, no shadows, no radius.
- Courier New with a monospace fallback stack.
- 1280px maximum width and a 280px metadata rail on desktop.
- Search results show title, citation/date/court, matched passage, highlighted
  query terms, `Open source passage`, and the synthetic notice.
- The document viewer shows the metadata rail, full text, selected passage, and
  the persistent disclaimer `Research aid. Verify against the official record.`
- `SYNTHETIC — NOT A REAL JUDGMENT` appears in the site header, each result,
  each document row, and the document metadata rail.

## Verification

Run:

```powershell
python scripts/validate_phase0.py
python -m pytest -q
python scripts/evaluate_search.py
```

The pytest suite needs a reachable test database. By default it uses
`postgresql://lexgraph:lexgraph@localhost:5433/lexgraph_test`, creates that
database if needed, and applies migrations. Override with `TEST_DATABASE_URL`.

Measured on 2026-11-29:

| Check | Actual result |
|---|---|
| Phase 0 validator | `OK: 8 documents, 15 questions, 8 unique doc IDs` |
| Pytest | `40 passed, 1 warning` |
| Search evaluation top-1 document | `13/15` |
| Search evaluation top-3 document | `14/15` |
| Expected phrase in top-5 passages | `12/15` |
| `GET /health` | `200`, database `ok`, model `BAAI/bge-small-en-v1.5`, dim `384` |
| `GET /search` | `200`, query terms rendered as `<mark>` |
| `GET /documents/lexg-001` | `200`, synthetic notice and disclaimer present |
| `GET /api/search` | `200`, 10 results, first document `lexg-001`, score `0.7503` |

These numbers measure retrieval over eight synthetic fixtures. They are not a
benchmark and do not demonstrate real-world retrieval quality.

## Deliberately not built (in Phase 1)

- Real judgments or any non-synthetic corpus.
- Neo4j or graph traversal.
- Generated answers, summaries, or chat.
- Accounts, access control, audit logs, or public deployment.

Hybrid search, PDF ingestion, and the permission-aware document adapter were
added in Phase 2 (see `docs/phase-2.md`).

## Known limitations

- The model download is required on first use and needs network access.
- The corpus is tiny and top-k results can include several chunks from the same
  document.
- The first app milestone has no result deduplication by document.
- Vector-only search can miss exact-phrase or citation lookups.
- The UI was checked with HTTP assertions, not a full browser accessibility
  audit.

## Next milestone candidates

1. Deduplicate results by document and add passage navigation. (deferred)
2. Add hybrid keyword plus vector retrieval. See `docs/phase-2.md`.
3. Add PDF/HTML ingestion with the same manifest contract. See `docs/phase-2.md`.
4. Add citation and cross-reference extraction before any graph layer.
5. Only then consider Neo4j, with synthetic fixtures first.
