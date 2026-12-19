# LexGraph — Phase 0 Scope Note

Status: Phase 0 draft. No application, database, or Neo4j graph is built yet.

## Problem

Legal research requires tracing a proposition back to the exact passage that
supports it. A search tool that returns plausible text without a source link is
not useful for learning or for legal work.

## Phase 0 goal

Prepare a small, runnable engineering fixture set and the contracts needed for
the first application milestone:

1. Eight synthetic, clearly labelled legal-style documents.
2. A manifest format that can later describe permitted real documents.
3. Fifteen retrieval questions with expected document IDs and phrases.
4. Resolved UI decisions based on `design.md`.
5. A validation script that checks the fixtures without using the network.

## Defaults

- Synthetic topic: commercial arbitration.
- Future backend: Python and FastAPI.
- Future UI: Jinja2 templates and plain CSS.
- Future embedding model: small local model.
- First app milestone: vector-only passage search.
- Visual direction: off-black text, hard borders, no entry animations.

## In scope for Phase 0

- Documentation of scope, manifest rules, and UI decisions.
- Fictional courts, people, cases, citations, and provisions.
- Eight synthetic fixtures in `corpus/synthetic/`.
- One manifest row per fixture.
- Fifteen retrieval questions.
- A dependency-free validation script.

## Out of scope for Phase 0

- FastAPI application code.
- PostgreSQL or pgvector schema.
- Docker or deployment configuration.
- Neo4j or entity extraction.
- Embeddings, search, or document viewer.
- Any real judgment, court PDF, or scraped content.
- Any claim of legal accuracy or real-world retrieval quality.

## Success criteria

Phase 0 is complete when:

- All eight fixtures exist and begin with
  `SYNTHETIC — NOT A REAL JUDGMENT`.
- The manifest has eight unique rows and valid checksums.
- Every fixture is referenced by at least one retrieval question.
- All fifteen expected phrases appear in their expected documents.
- The validator exits successfully.
- No real judgment or unlicensed document is present.

## Non-goals

The synthetic corpus is an engineering fixture. It does not test:

- whether the retrieval system finds correct law;
- whether a cited passage is good law;
- whether the fictional provisions resemble real statutes;
- whether the system is suitable for legal advice.

## Future switch to permitted documents

The manifest already carries `source_type`, `permission_status`,
`permission_ref`, `source_url`, `raw_format`, and attribution fields. A future
real document must be marked `cleared`, include a permission reference, and
point to an official or licensed source. Ingestion must reject any row marked
`pending` or `restricted`.
