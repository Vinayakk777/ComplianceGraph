# LexGraph — Phase 0 Plan

Status: Phase 0 only. No app, database, or Neo4j is built.

## Goal

Prepare a small, runnable engineering fixture set that proves the future
pipeline can ingest documents, split them into passages, search passages, and
link results back to a source document.

The fixtures are synthetic. They are not a legal corpus and cannot establish
legal accuracy or real-world retrieval quality.

## Deliverables

| Deliverable | Path |
|---|---|
| Scope note | `docs/scope-note.md` |
| UI decisions | `docs/ui-decisions.md` |
| Manifest format | `docs/manifest-format.md` |
| Phase plan | `docs/phase-0-plan.md` |
| Corpus overview | `corpus/README.md` |
| Manifest | `corpus/manifest.csv` |
| Retrieval questions | `corpus/retrieval-questions.csv` |
| Eight synthetic fixtures | `corpus/synthetic/lexg-001.txt` … `lexg-008.txt` |
| Validator | `scripts/validate_phase0.py` |

## Synthetic corpus design

- Topic: commercial arbitration.
- Court: `LexGraph Synthetic Court`.
- Statute: `Synthetic Commercial Arbitration Act, 2024`.
- Parties, judges, case numbers, citations, and provisions are fictional.
- Each fixture begins with `SYNTHETIC — NOT A REAL JUDGMENT`.
- Eight documents cover:
  1. separability and jurisdiction;
  2. public-policy challenge to an award;
  3. emergency arbitrator and disclosure;
  4. seat versus venue;
  5. costs and interest;
  6. commencement and limitation;
  7. fraud and arbitrability;
  8. confidentiality and redaction.
- Fixtures include a long document, a short document, cross-references, and a
  redaction marker.

## Retrieval questions

`corpus/retrieval-questions.csv` contains fifteen questions. Each row has:

- `question_id`
- `question`
- `expected_doc_id`
- `expected_phrase`
- `question_type`
- `notes`

The validator checks that every expected document exists and that every
expected phrase appears verbatim in that document.

## Ingestion rule for later

The future ingestion code must reject any manifest row with
`permission_status = pending` or `permission_status = restricted`.

It must also require a non-empty `permission_ref` for `cleared` documents.
Phase 0 accepts only `synthetic` rows.

## Phase plan

### Phase 0 — Fixtures and contracts (current)

Build: this documentation, eight synthetic fixtures, manifest, retrieval
questions, and validator.

Complete when:

- `python scripts/validate_phase0.py` exits successfully.
- Eight fixtures exist and carry the synthetic label.
- The manifest has eight unique rows with valid checksums.
- Fifteen questions reference existing documents and exact phrases.
- No real judgment is present.

### Phase 1 — First application milestone

Build later: FastAPI app, PostgreSQL with pgvector, migrations, ingestion CLI,
local embeddings, vector-only passage search, and a source-linked document
viewer using Jinja2 and plain CSS.

Complete when:

- A clean checkout starts the database and applies migrations.
- The synthetic manifest ingests without duplicates.
- Every chunk offset reconstructs the stored source text.
- Search returns the expected fixture for at least 12 of 15 questions in the
  top three results, with the actual result recorded.
- Every result opens the correct document at the highlighted passage.
- The synthetic label, source link, and disclaimer are visible.
- Tests pass without network access.

### Phase 2 — Retrieval hardening and real-corpus adapter

Build later: hybrid keyword plus vector search, PDF extraction, page and
bounding-box mapping, a permission gate, and an evaluation harness.

Complete when:

- A permitted sample can be ingested.
- Retrieval has a recorded baseline.
- Results map to page or character offsets.
- No `pending` or `restricted` document can enter the database.

### Phase 3 — Grounded answers

Build later: answer generation constrained to retrieved chunks, inline
citations, and refusal when evidence is insufficient.

Complete when every generated claim has a citation and unanswerable questions
are refused.

### Phase 4 — Neo4j evidence graph

Build later: case, court, judge, statute, and provision nodes with
evidence-backed relationships.

Complete when every relationship points to an evidence chunk and the graph can
be rebuilt from PostgreSQL.

## Verification

From the repository root:

```powershell
python scripts/validate_phase0.py
```

Expected output includes:

```text
OK: 8 documents, 15 questions, 8 unique doc IDs
```

Optional checks:

```powershell
Get-ChildItem corpus\synthetic\*.txt | Select-Object Name, Length
Get-Content corpus\manifest.csv | Select-Object -First 3
Get-Content corpus\retrieval-questions.csv | Select-Object -First 3
```

Manual spot checks:

1. Open any fixture and confirm the first line is
   `SYNTHETIC — NOT A REAL JUDGMENT`.
2. Confirm the fixture uses a fictional court, people, case, citation, and
   provision.
3. Confirm the `raw_path` in the manifest points to that fixture.
4. Confirm the manifest `raw_sha256` matches the file hash.
5. Confirm each retrieval question's phrase appears in its expected document.

## What Phase 0 does not prove

- That the synthetic documents resemble real judgments closely enough for
  production.
- That a future embedding model retrieves legally relevant passages.
- That the fictional provisions reflect real Indian law.
- That the system is suitable for legal advice.
