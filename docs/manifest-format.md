# LexGraph — Corpus Manifest Format

Status: Phase 0 definition. The manifest is a CSV file at
`corpus/manifest.csv`. One row describes one document.

The format is designed so synthetic fixtures can later be replaced by permitted
real documents without changing the ingestion contract.

## Columns

| Column | Required | Phase 0 value | Purpose |
|---|---|---|---|
| `doc_id` | yes | `lexg-001` … `lexg-008` | Stable document identifier |
| `source_id` | yes | `synthetic-demo` | Groups documents by source |
| `source_type` | yes | `synthetic` | Later: `court_pdf`, `licensed_api` |
| `court` | yes | `LexGraph Synthetic Court` | Court or decision-maker |
| `title` | yes | Fictional case title | Display title |
| `case_number` | no | Fictional number | Case registry number |
| `neutral_citation` | no | `[2024] LEXG 01` | Citation or report reference |
| `decision_date` | yes | ISO date | Decision date |
| `bench` | no | Fictional judges | Bench or author |
| `doc_class` | yes | `final_judgment` | Document class |
| `language` | yes | `en` | Language code |
| `source_url` | no | `synthetic://lexg-001` | Official or licensed URL later |
| `raw_path` | yes | `corpus/synthetic/lexg-001.txt` | Path to the raw document |
| `raw_format` | yes | `txt` | `txt` or `pdf` later |
| `raw_sha256` | no | Lowercase SHA-256 | Integrity check |
| `permission_status` | yes | `synthetic` | `synthetic`, `cleared`, `pending`, `restricted` |
| `permission_ref` | conditional | empty | Required when status is `cleared` |
| `attribution_text` | no | Synthetic notice | Required for real sources |
| `synthetic_notice` | yes for synthetic | `SYNTHETIC — NOT A REAL JUDGMENT` | Visible label |
| `notes` | no | Engineering note | Cross-references and fixture purpose |

## Document adapter

The ingestion path uses `app/document_adapter.py` to adapt each manifest row
into a permission-checked ingestion record before any database write:

| Status | Required | Result |
|---|---|---|
| `synthetic` | `source_type=synthetic`, `source_url` starts with `synthetic://` | Accepted; `permission_ref` stored as NULL |
| `cleared` | non-empty `permission_ref`, `source_url`, `attribution_text` | Accepted |
| `pending` | — | Rejected before any database write |
| `restricted` | — | Rejected before any database write |
| empty / unknown | — | Rejected before any database write |

The adapter never scrapes, downloads, or ingests real judgments, and never
claims that a real source is cleared.

## Permission gate

Ingestion must apply this rule before reading a document:

1. Accept `permission_status = synthetic` only in Phase 0.
2. Accept `permission_status = cleared` only when `permission_ref` is non-empty.
3. Reject `permission_status = pending` and `permission_status = restricted`.
4. Reject any row with an unknown status.
5. Reject a `cleared` row that has no recorded source URL and attribution text.

This rule is mandatory for every future ingestion path, including manual
uploads, scripts, and API imports.

## Validation rules

- `doc_id` is unique.
- `raw_path` exists and is relative to the repository root.
- `raw_format` matches the file extension.
- `raw_sha256`, when present, matches the file.
- Synthetic files begin with `SYNTHETIC — NOT A REAL JUDGMENT`.
- Synthetic rows use `source_type = synthetic` and a `synthetic://` source URL.
- Synthetic rows have an empty `permission_ref`.
- `decision_date` is a valid ISO date.
- `doc_class` is `final_judgment` for Phase 0.
- `language` is `en` for Phase 0.

## Future real-document example

A future row should look conceptually like this, but must not be added until
permission is documented:

```csv
doc_id,source_id,source_type,court,title,...,source_url,raw_path,raw_format,raw_sha256,permission_status,permission_ref,attribution_text,...
real-001,supreme-court-in,cleared,Supreme Court of India,Example v. Example,...,https://example.invalid/judgment.pdf,corpus/real/real-001.pdf,pdf,<hash>,cleared,PERM-2026-001,"Source: Supreme Court of India. Accessed 2026-11-29.",...
```

The real URL above is illustrative only. It is not a source recommendation and
does not imply permission.

## Verification

Run:

```powershell
python scripts/validate_phase0.py
```

The validator checks the manifest and fixtures without a database or network
connection.
