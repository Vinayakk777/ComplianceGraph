# LexGraph — Phase 2

Status: Phase 2 implementation. Hardens retrieval and adds a permission-aware
document adapter, PDF text extraction with page-level provenance, and hybrid
PostgreSQL full-text + pgvector search. All measured results are over the
existing synthetic corpus only.

It is **not** a legal research product. The corpus is fictional engineering
data and cannot establish legal accuracy or real-world retrieval quality.

## What changed

- Hybrid search: PostgreSQL full-text search (`tsvector` + `gin` index)
  combined with pgvector cosine search. Each method's rank is preserved and
  exposed (`fts_rank`, `vector_rank`, `hybrid_rank`), and both raw scores are
  normalized to [0, 1] before blending.
- PDF text extraction with page-level provenance and exact passage locations.
  Every extracted passage traces to its source page and stored document.
- Permission-aware document adapter: `synthetic` accepted; `cleared` accepted
  only with a non-empty `permission_ref`, source URL, and attribution;
  `pending`, `restricted`, and unknown statuses rejected.
- No answer generation, no Neo4j, no real judgments.

## Architecture additions

| Component | File | Purpose |
|---|---|---|
| Full-text search migration | `db/migrations/004_fulltext_search.sql` | Adds `chunks.tsv` (generated tsvector) + GIN index |
| Hybrid search | `app/hybrid_search.py` | Runs FTS + vector independently, preserves per-method ranks, blends normalized scores |
| Document adapter | `app/document_adapter.py` | Permission-checked adaptation of a manifest row into an ingestion record |
| PDF extraction | `app/pdf_extraction.py` | Page-by-page PDF text extraction with page-level provenance |
| Ingestion updates | `app/ingest.py` | Uses the document adapter; supports `txt` and `pdf` raw formats |
| Search route | `app/main.py` | `GET /api/search/hybrid` returns hybrid results as JSON |

## Permission gate

Implemented in `app/document_adapter.py` and enforced in `app/ingest.py`
before any database write:

- `synthetic` is accepted (no permission reference needed).
- `cleared` is accepted only with a non-empty `permission_ref`, a source URL,
  and attribution text.
- `pending`, `restricted`, empty, and unknown statuses are rejected.

The adapter never scrapes, downloads, or ingests real judgments, and never
claims that a real source is cleared.

## Retrieval protocol

### Vector search (`GET /api/search?q=...`)

Embeds the query with the BGE query instruction and orders chunks by cosine
distance:

```sql
ORDER BY c.embedding <=> %s::vector
```

The similarity score is `1 - cosine_distance`. Each result exposes `score`.

### Full-text search

PostgreSQL `tsvector` over `chunks.text`, queried with `plainto_tsquery`
and ranked with `ts_rank`. Each result exposes `fts_rank` and `fts_score`
(normalized to [0, 1]).

### Hybrid search (`GET /api/search/hybrid?q=...`)

Runs FTS and vector search independently, then:

1. Assigns `fts_rank` (1-based within FTS results) and `vector_rank`
   (1-based within vector results).
2. Normalizes each method's raw score to [0, 1] via min-max scaling.
3. Blends: `hybrid_score = fts_weight * fts_score + vector_weight *
   vector_score` (default weights 0.3 / 0.7).
4. Orders by `hybrid_score` desc and assigns `hybrid_rank`.

Every result exposes `fts_rank`, `vector_rank`, `hybrid_rank`, `fts_score`,
`vector_score`, and `hybrid_score`.

## Document adapter format

`app/document_adapter.py` adapts a manifest row into a record:

```python
adapter = DocumentAdapter.from_row(row)
record = adapter.to_record()
```

Rules:

| Status | Required | Result |
|---|---|---|
| `synthetic` | `source_type=synthetic`, `source_url` starts with `synthetic://` | Accepted; `permission_ref` stored as NULL |
| `cleared` | non-empty `permission_ref`, `source_url`, `attribution_text` | Accepted |
| `pending` | — | Rejected |
| `restricted` | — | Rejected |
| empty / unknown | — | Rejected |

## PDF extraction

`app/pdf_extraction.py` extracts text page-by-page from a PDF:

- `extract_pdf_pages(path)` returns `PdfPage` objects with 1-based `page_number`,
  `text`, and the character span (`char_start`, `char_end`) within the
  concatenated document text.
- `full_text_from_pages(pages)` concatenates page texts.
- `passages_from_pages(doc_id, source_path, pages)` returns `PdfPassage`
  objects, each traceable to its `doc_id`, `source_path`, `page_number`, and
  exact `char_start`/`char_end` location.

Every extracted passage can be traced to its source page and stored document.

## Measured synthetic results (engineering check)

Evaluated with `python scripts/evaluate_search.py` on 15 synthetic retrieval
questions. These numbers measure retrieval over eight synthetic fixtures. They
are an engineering check only and do not demonstrate legal accuracy or
real-world retrieval quality.

Measured on 2026-11-29:

| Method | Top-1 doc | Top-3 doc | Phrase in top-5 | Top-3 rate |
|---|---|---|---|---|
| Vector | 13/15 | 14/15 | 12/15 | 0.9333 |
| Hybrid (0.3 FTS / 0.7 vector) | 13/15 | 14/15 | 12/15 | 0.9333 |

| Check | Actual result |
|---|---|
| Phase 0 validator | `OK: 8 documents, 15 questions, 8 unique doc IDs` |
| Pytest | `62 passed` |
| `GET /health` | `200`, database `ok`, model `BAAI/bge-small-en-v1.5`, dim `384` |
| `GET /api/search/hybrid` | `200`, hybrid results with per-method ranks |

## Deliberately not built

- Real judgments or any non-synthetic corpus.
- Neo4j or graph traversal.
- Generated answers, summaries, or chat.
- Accounts, access control, audit logs, or public deployment.
- OCR ingestion.

## Known limitations

- The model download is required on first use and needs network access.
- The corpus is tiny and top-k results can include several chunks from the
  same document.
- Hybrid search uses equal per-chunk treatment; no document-level
  deduplication or reranking.
- Synthetic performance does not establish legal accuracy or real-world
  retrieval quality.
- PDF extraction supports text-based PDFs only; scanned/image PDFs require OCR
  (not built).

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
