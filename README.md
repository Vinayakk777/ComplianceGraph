# GST & PF Compliance Engine — GraphRAG with Deterministic Calculation

A source-linked Indian GST and Employees' Provident Fund compliance prototype. It separates two kinds of work: deterministic compliance questions route to pure-Python calculator functions, while research questions use PostgreSQL/pgvector retrieval and a GraphRAG projection in Neo4j/Aura. Answers and graph claims are tied to corpus documents and measured limitations.

**Status:** engineering prototype over a curated 180-document public-domain corpus (cutoff `2025-12-31`), with 8 synthetic fixtures retained as the CI regression set. It is not legal advice and the evaluation gates are not a legal-accuracy benchmark.

## 1. Why deterministic routing

Questions with a numeric or rule-based answer must not depend on an LLM producing arithmetic. `scripts/evaluate_gst_pf.py` contains a deterministic text router (`route_question`) that sends each question to one of three routes before any model call:

- **`calculator`** — calls one of the five functions in `app/tools/gst_calculator.py` with explicit arguments.
- **`graph_traverse`** — amendment/supersession research questions. See [section 3](#3-amendment-chains--honest-current-graph-limitations) for the current extraction limitation.
- **`abstain`** — out-of-corpus topics where no answer should be fabricated.

The acceptance harness compares the calculator's exact `Decimal` result and rendered answer string-for-string, validates return structure, and rejects unexpected calculator calls on non-calculator questions. No LLM is called (`llm_used=false`) and no arithmetic is performed outside `app.tools.gst_calculator`.

The 30-sample-question set splits into 23 `calculator` questions (8 HSN rate, 6 ITC, 6 PF calculation, 3 PF ceiling/GST threshold), 4 `graph_traverse` questions, and 3 `abstain` questions.

## 2. Deterministic calculator — five functions and guarantees

All five public functions live in `app/tools/gst_calculator.py`.

| Function | Contract and source-linked behaviour |
|---|---|
| `lookup_gst_rate(hsn_code: str) -> dict` | Accepts an exact digit string only. Returns `{"rate", "effective_date", "source_doc_id"}` using the latest entry on or before the corpus cutoff (`2025-12-31`). Unknown, empty, or malformed input returns `{"error": "hsn_not_found"}`. Backed by the 25 selected HSN codes in `corpus/gst_pf/hsn_rates.json`. |
| `check_itc_eligibility(transaction_type: str) -> dict` | Returns `{"eligible", "reason", "source_doc_id"}`. Covers two canonical transaction types: `motor_vehicle_personal_use` (blocked, `gst-circ-1003230`) and `raw_material_business` (eligible, `gst-circ-1003255`). Unknown or empty input returns `eligible=False`, a non-empty reason, and `source_doc_id=None`. |
| `calculate_pf(basic_wage: Decimal, da: Decimal = Decimal("0")) -> dict` | Returns `{"employee_share", "employer_share", "epf_share", "eps_share", "capped_wage", "total_pf"}`, all `Decimal`. Negative inputs raise `ValueError`. |
| `lookup_pf_ceiling() -> dict` | Returns `{"ceiling", "effective_date", "source"}`: wage ceiling `15000` from `1952-11-02`, source `pf-rule-epf-scheme-1952`. |
| `lookup_gst_threshold(category: str) -> dict` | Returns `{"threshold", "effective_date", "source_doc_id"}` for `goods` (`4000000` from `2019-04-01`, `gstcouncil-minute-38`) and `services` (`2000000` from `2017-07-01`, `gst-notif-1000996`). Unknown or empty input returns `{"error": "threshold_not_found"}`. |

Guarantees:

- **Pure and deterministic:** no database, network, LLM, randomness, or mutable global state is used at call time. The only import-time data read is `corpus/gst_pf/hsn_rates.json`.
- **Exact money arithmetic:** rates, ceilings, thresholds, wages, and outputs use `decimal.Decimal`. PF monetary values are quantized to two decimal places with `ROUND_HALF_UP` (for example `4.165 -> 4.17`), not banker's rounding.
- **PF assumptions:** `capped_wage = min(basic_wage + da, 15000)`; employee share is 12% of capped wage; employer share is 12% of capped wage; EPS share is 8.33% of capped wage; EPF share is the employer 12% contribution minus the 8.33% EPS portion (`0.1567 * capped_wage` before field rounding); `total_pf = employee_share + employer_share`. This covers the agreed EPF calculation assumptions, not every payroll charge or pension rule.
- **Provenance:** every successful result returns a `source_doc_id`/`source` that exists in `corpus/gst_pf/manifest.csv` and has the expected corpus category. Tests cover all five functions (44 calculator tests in `tests/test_gst_calculator.py`).
- **Narrow GST scope:** the calculator performs HSN rate lookup, two ITC eligibility rules, and GST turnover threshold lookup. GST calculations do not cover every exemption, classification rule, valuation rule, or tax-liability computation.

## 3. Amendment chains — honest current graph limitations

The current implementation is **not** a fully functioning amendment-chain graph. The following are measured results from the existing heuristic extractor and must be read as extraction limits, not as proof that no amendment or supersession exists in the corpus:

- **`CITES`: extracted and reconciled graph relationships.** Heuristic extraction produced 776 `CITES` relationship rows. After deterministic resolution and projection, Aura contains 633 `RELATES_TO` edges with `relationship_type='CITES'` (plus 3 pre-existing synthetic `Case`-to-`Case` `CITES` edges from the fixture projection).
- **`AMENDS` / `SUPERSEDES`: zero extracted relationships.** Heuristic extraction produced **0 `AMENDS`**, **0 `SUPERSEDES`**, and **0 `EFFECTIVE_FROM`** relationship rows; there are correspondingly 0 projected edges of those types. No edges were fabricated to populate them.
- **Amendment evaluation: raw-corpus evidence scanning.** The four `graph_traverse` sample questions (`q21`–`q24`) pass because `scripts/evaluate_gst_pf.py` (and `scripts/validate_sample_questions.py`) scan raw corpus text/manifest metadata for explicit amendment/supersession wording and produce a `relationship` record with evidence offsets. Those four records are **not** backed by extracted `AMENDS`/`SUPERSEDES` graph rows or Aura edges. Passing those questions does not demonstrate a working GraphRAG amendment-chain traversal.

Other relationship types are heuristic structural links (`RELATED_TO`, `CO_OCCURS_WITH`, `PARTY_TO`, `APPLIES_TO_HSN`, `APPLIES_CONCEPT`, `ARBITRATOR_IN`) rather than manually validated legal holdings.

## 4. Corpus counts, sourcing and license table

**Corpus cutoff:** `CORPUS_CUTOFF_DATE = "2025-12-31"` (`app/config.py`), enforced by `scripts/validate_manifest.py`. The manifest is immutable for this run and all 180 rows pass validation. Dates range from `1952-03-04` to `2025-12-31`.

### Counts by category and source

| Category | Source institution | Source domain in manifest | Documents | Chunks | Raw format |
|---|---|---|---:|---:|---|
| `gst_notification` | CBIC | `taxinformation.cbic.gov.in` | 40 | 696 | `txt` |
| `gst_circular` | CBIC | `taxinformation.cbic.gov.in` | 40 | 388 | `txt` |
| `gst_council_minute` | GST Council | `gstcouncil.gov.in` | 15 | 2,984 | `txt` |
| `epfo_circular` | EPFO | `epfindia.gov.in` | 40 | 389 | `txt` |
| `pf_rule` | EPFO / EPF statutory rules | `epfindia.gov.in` | 20 | 608 | `txt` |
| `hsn_table` | CBIC structured HSN extract | `taxinformation.cbic.gov.in` | 25 | 55 | `json` |
| **GST/PF total** | | | **180** | **5,120** | 155 `txt` + 25 `json` |

Source totals: CBIC 105 documents, EPFO 60 documents, GST Council 15 documents. All 180 manifest rows have unique checksums and doc IDs. The shared local database also holds 8 synthetic fixtures (17 chunks), giving 188 documents / 5,137 chunks when the two sets are combined.

### License and public-domain basis

No document uses a separate open license or third-party copyrighted database. Permission status is `public_domain` with one of the two exact bases below, both accepted by the permission gate in `app/permissions.py`:

| Material | Manifest license string | `public_domain_basis` | Documents |
|---|---|---|---:|
| GST notifications and circulars | Government of India official publication; no separate open licence | Indian Copyright Act 1957 s.52(1)(q) — government notification | 80 |
| EPFO circulars | Government of India official publication; no separate open licence | Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work | 40 |
| HSN table extracts | Government of India work; no separate open licence | Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work | 25 |
| PF rules | Statutory rules / Government of India work; no separate open licence | Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work | 20 |
| GST Council minutes | Government minutes/public record; no separate open licence | Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work | 15 |

**HSN subset warning:** the 25 HSN codes in `corpus/gst_pf/hsn/` and the 50 effective-dated entries in `hsn_rates.json` are a deliberately limited subset selected for the sample questions and neighbouring codes. They are **not** the complete CBIC HSN/rate schedule. Two effective dates are represented: `2017-07-01` and `2025-09-22`; later changes after the cutoff are excluded.

**Synthetic fixtures:** the 8 fictional arbitration documents in `corpus/synthetic/` (17 chunks, 15 retrieval questions) remain the CI regression set and are clearly labelled synthetic. They are not part of the GST/PF corpus counts above.

## 5. Evaluation results

### 30-question GST/PF acceptance gates

Command: `python scripts/evaluate_gst_pf.py --negative-tests --output reports/gst-pf-evaluation.json` — exit `0`, `overall_passed=true`, `llm_used=false`.

| Gate | Result | Measured detail |
|---|---|---|
| Calculator accuracy | passed | 23/23 calculator questions; function, arguments, return structure, exact `Decimal` result, and final answer all correct; 0 unexpected calculator calls |
| Routing accuracy | passed | 30/30 expected routes and abstention flags correct (23 calculator, 4 graph_traverse, 3 abstain) |
| Citation validity | passed | 30/30 questions valid; 25 citations; 0 validation errors, 0 manifest errors, 0 missing expected sources, 0 minimum-citation failures |
| Negative self-tests | passed | 4/4 injected faults (routing, calculator result, final answer, citation source) failed the expected gate and exited non-zero |

#### GraphRAG pipeline measurements

| Stage | Measured result |
|---|---|
| Ingestion | 180 inserted, 0 errors |
| Extraction (`--extractor heuristic`) | 5,120/5,120 chunks extracted, 3,956 entity mentions, 2,058 relationship rows, `llm_used=false` |
| Entity resolution (`--no-llm`) | 3,956 mentions -> 923 canonical entities; 3,033 aliases merged (2,001 exact, 1,032 normalized), 1 ambiguous candidate, 0 errors |
| Canonical entities by type | `Section` 450, `Rule` 172, `Notification` 132, `Circular` 80, `HSN` 38, `party` 25, `case_citation` 14, `legal_concept` 10, `arbitrator` 1, `contract_clause` 1 |
| Relationships (extracted / Aura `RELATES_TO`) | `CITES` 776 / 633, `RELATED_TO` 1,214 / 999, `PARTY_TO` 31 / 29, `CO_OCCURS_WITH` 30 / 9, `APPLIES_CONCEPT` 4 / 4, `APPLIES_TO_HSN` 2 / 2, `ARBITRATOR_IN` 1 / 1, `AMENDS` 0 / 0, `SUPERSEDES` 0 / 0, `EFFECTIVE_FROM` 0 / 0 |
| Communities (`scripts/detect_communities.py`, seed 42) | 160 single-level `leidenalg.leiden` communities over 923 entities and 1,593 unique undirected edges; modularity `0.618264385657748`; 118 singletons; largest community 92; `trivial=false` |
| Aura reconciliation | Consistent: 923 entities (`Entity` 912, `Concept` 11, all with `community_id`) and 1,677 `RELATES_TO` edges in both stores; 0 missing/orphaned entities or relationships; 0 errors |
| Summaries (`--limit 0`) | 160 rows: 42 `summarized_extractive` with embeddings, 118 `too_small_to_summarize`, 0 LLM summaries, 0 citation-validation errors |

#### Retrieval evaluation

Command: `python scripts/evaluate_retrieval.py` — exit `0`, `exit_reason=ok`, PostgreSQL and Neo4j available. The 15 synthetic fixture questions run against the shared database (which also contains the 5,120 GST/PF chunks), so these numbers are engineering diagnostics and are not directly comparable to earlier synthetic-only runs.

| Method | Questions | Mean Recall@5 | Mean Precision@5 | Mean MRR | Non-empty results |
|---|---:|---:|---:|---:|---:|
| `keyword` | 15 | 0.6000 | 0.1333 | 0.6000 | 9/15 |
| `vector` | 15 | 0.8667 | 0.2400 | 0.8167 | 15/15 |
| `hybrid` | 15 | 0.8667 | 0.2533 | 0.8167 | 15/15 |
| `graph_assisted` | 15 | 0.8667 | 0.1733 | 0.8167 | 15/15 |

`graph_assisted` is non-empty and non-zero: it hybrid-seeds from canonical PostgreSQL passages, expands up to two bounded `CITES` hops across Aura `Case` nodes, and returns canonical PostgreSQL chunks for seed and graph-reached documents.

### Tests and validation

| Check | Result |
|---|---|
| `python -m pytest -q` | **227 passed, 1 warning** (warning: `fitz` deprecation in PDF test) |
| `python scripts/validate_manifest.py corpus/gst_pf/manifest.csv` | `OK: header valid, 180 row(s), 0 violations (CORPUS_CUTOFF_DATE=2025-12-31)` |
| `python scripts/validate_sample_questions.py` | `OK: 30 sample questions validated (8 GST rate/HSN, 6 ITC, 6 PF calc, 3 PF ceiling/GST threshold, 4 graph amendment/supersession, 3 abstain)` |
| `python scripts/evaluate_gst_pf.py --negative-tests` | exit `0`, all gates and 4/4 negative checks passed |

Full structural evidence and reproducible queries are in [`reports/gst_pf_structure.md`](reports/gst_pf_structure.md); command outputs are preserved under `reports/subprompt8/` and `reports/subprompt9/`. The implementation evidence log is [`docs/RECON.md`](docs/RECON.md).

## 6. Honest limitations

- **Heuristic extraction only in this run.** `GROQ_API_KEY` was unset, so extraction, resolution, and summarization ran deterministic/heuristic with `llm_used=false`. No LLM summaries were generated (42 extractive summaries + 118 too-small records).
- **Zero amendment/supersession edges.** `AMENDS=0`, `SUPERSEDES=0`, and `EFFECTIVE_FROM=0` are measured zeros from the current heuristic extractor. The amendment questions pass via raw-corpus evidence scanning, not graph traversal. Do not describe the current graph as a complete amendment-chain engine.
- **Heuristic graph quality.** `RELATED_TO`, `CO_OCCURS_WITH`, and legacy party/concept/co-occurrence edges are structural heuristics, not legal findings. `CITES` edges are heuristic extraction results, not a manually validated citator. Modularity and community counts describe this graph and seed; they are not proof of legal-topic correctness. 118 of 160 communities are singletons and receive no summary.
- **Shared database.** The local PostgreSQL database contains both the 180 GST/PF documents and the 8 synthetic fixtures; GST/PF figures are reported separately where needed. Retrieval evaluation uses the synthetic questions against the combined store.
- **Corpus is a bounded snapshot.** Corpus cutoff is `2025-12-31`; documents after that are excluded. HSN data is a 25-code subset, not the complete CBIC schedule. The corpus is curated, not the full body of GST or provident-fund law.
- **Calculator scope is narrow.** PF calculations cover the agreed EPF assumptions described in section 2 (basic + DA capped at Rs 15,000, employee/employer/EPS/EPF shares with HALF_UP rounding); they do not model every payroll code, administrative charge, or pension rule. GST calculations do not cover every exemption, classification, valuation, or liability case; ITC eligibility covers two canonical transaction types only.
- **No OCR.** PDF extraction reads embedded text only. Image-only scanned PDFs were excluded during corpus sourcing; no OCR path exists.
- **No multi-user authentication.** There are no user accounts or role-based access controls. Optional shared HTTP basic auth (`APP_BASIC_AUTH_USER` / `APP_BASIC_AUTH_PASSWORD`, off by default) can gate the app as a single shared credential; `/health` remains public. The ingestion permission gate is a corpus-admission control, not runtime authorization.
- **Synthetic fixtures remain in CI.** The 8 synthetic arbitration fixtures and their 17 chunks are the regression set; they are not real judgments and not part of GST/PF metrics.
- **Engineering evaluation only.** The 30-question gates, retrieval metrics, graph metrics, and tests are reproducible engineering checks, not a legal-accuracy benchmark or legal advice.

## How to run

Prerequisites: Python 3.11+, PostgreSQL with pgvector, and optionally Neo4j/Aura for graph projection and graph-assisted retrieval.

```powershell
# Environment (see .env.example); local PostgreSQL is on 5433 in this workspace
$env:DATABASE_URL = "postgresql://lexgraph:lexgraph@localhost:5433/lexgraph"
python -m pip install -r requirements.txt
python scripts/migrate.py

# Curated GST/PF corpus
python -m app.ingest --manifest corpus/gst_pf/manifest.csv
python -m app.graphrag.extraction --manifest corpus/gst_pf/manifest.csv --extractor heuristic --skip-resolve
python -m app.graphrag.resolution --no-llm
python scripts/detect_communities.py
python scripts/reconcile_graphrag.py --auto-remediate
python -m app.graphrag.summarize --limit 0

# Verification
python scripts/validate_manifest.py corpus/gst_pf/manifest.csv
python scripts/validate_sample_questions.py
python scripts/evaluate_gst_pf.py --negative-tests --output reports/gst-pf-evaluation.json
python scripts/evaluate_retrieval.py
python -m pytest -q
```

Web app (22 routes: 7 HTML pages + 15 API/health routes):

```powershell
uvicorn app.main:app --port 8000
```

Deployment options are documented in [`docs/deploy.md`](docs/deploy.md). Docker Compose starts PostgreSQL/pgvector + Neo4j + the app; optional shared basic auth can be configured via environment variables. Production `compose.prod.yaml` terminates TLS and authenticates at Caddy. Without `GROQ_API_KEY`, agent and GraphRAG paths use deterministic/heuristic behavior.
