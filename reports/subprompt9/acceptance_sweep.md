# Subprompt 9 — Final Acceptance Sweep

Run date: 2026-12-19  
Repository: `C:\Users\Admin\Desktop\ComplianceGraph`  
Scope: final README reframe and acceptance sweep against actual repository state. No calculator, corpus manifest, raw corpus, HSN, or calculator-test files were modified in this subprompt.

## Acceptance progress

**7/7 complete**

- [x] README headline and positioning corrected
- [x] Five calculator functions and guarantees documented
- [x] Amendment-chain limitations accurately disclosed
- [x] Corpus counts, sources and licensing documented
- [x] Evaluation metrics and test results recorded
- [x] All seven acceptance criteria checked against actual repository state
- [x] Final pytest and validation sweep passes

## Acceptance criteria checked against repository state

| # | Criterion | Verified state | Evidence |
|---:|---|---|---|
| 1 | README headline and positioning corrected | `README.md` line 1 is exactly `# GST & PF Compliance Engine — GraphRAG with Deterministic Calculation`. Positioning distinguishes deterministic calculator routing, source-linked GraphRAG retrieval, and the narrow/bounded corpus. Required sections 1-6 are present in order. | `reports/subprompt9/readme_checks.txt` (45/45 checks pass), `reports/subprompt9/readme.diff` |
| 2 | Five calculator functions and guarantees documented | README section 2 documents `lookup_gst_rate`, `check_itc_eligibility`, `calculate_pf`, `lookup_pf_ceiling`, and `lookup_gst_threshold`, including exact return shapes/errors, source provenance, `Decimal`/`ROUND_HALF_UP` guarantees, no-LLM/no-network/no-DB behavior, PF assumptions, and narrow GST scope. `python -m pytest tests/test_gst_calculator.py -q` passed 44 tests. | `reports/subprompt9/pytest_gst_calculator.txt`, `tests/test_gst_calculator.py` |
| 3 | Amendment-chain limitations accurately disclosed | README section 3 states the implementation is not a fully functioning amendment-chain graph and distinguishes: `CITES` 776 extracted / 633 Aura `RELATES_TO` edges; `AMENDS=0`, `SUPERSEDES=0`, `EFFECTIVE_FROM=0` extracted/projected; q21-q24 amendment evaluation relationships come from raw-corpus evidence scanning, not extracted graph edges. | README section 3; `reports/subprompt8/structure_metrics.json`; `reports/gst-pf-evaluation.json`; `reports/subprompt9/live_state.json` |
| 4 | Corpus counts, sources and licensing documented | README section 4 records cutoff `2025-12-31`; 180 documents / 5,120 chunks by category (40 notifications, 40 GST circulars, 15 Council minutes, 40 EPFO circulars, 20 PF rules, 25 HSN tables); sources CBIC 105, EPFO 60, GST Council 15; 155 `txt` + 25 `json`; exact license/public-domain bases; HSN 25-code subset (50 rate entries, not full CBIC schedule); 8 synthetic fixtures / 17 chunks as CI regression set. `validate_manifest.py` reports 180 rows, 0 violations. | `reports/subprompt9/validate_manifest.txt`; `reports/subprompt9/live_state.json`; `corpus/gst_pf/manifest.csv` |
| 5 | Evaluation metrics and test results recorded | README section 5 records: 30-question evaluation passed — calculator 23/23, routing 30/30, citations 30/30 (25 citations, 0 errors), negative tests 4/4; graph structure 3,956 mentions -> 923 canonical entities, 2,058 relationship rows -> 1,677 edges, 160 communities, modularity `0.618264385657748`, 118 singletons, 42 extractive summaries + 118 too-small, 0 LLM summaries; retrieval `graph_assisted` recall@5 `0.8667`, precision@5 `0.1733`, MRR `0.8167`, 15/15 non-empty; pytest 227 passed / 1 warning; manifest and sample-question validators pass. | `reports/gst-pf-evaluation.json`, `reports/retrieval-evaluation.json`, `reports/subprompt8/structure_metrics.json`, `reports/subprompt9/pytest.txt`, validator outputs |
| 6 | All seven acceptance criteria checked against actual repository state | This checklist records each of the seven criteria with direct repository/command evidence. Automated README assertions and live DB/Aura snapshot confirm all claimed values and links. | `reports/subprompt9/readme_checks.txt` (45/45 PASS), `reports/subprompt9/live_state.json` |
| 7 | Final pytest and validation sweep passes | `python -m pytest -q` -> `227 passed, 1 warning in 39.57s` (exit 0); `validate_manifest.py` -> `OK: header valid, 180 row(s), 0 violations (CORPUS_CUTOFF_DATE=2025-12-31)` (exit 0); `validate_sample_questions.py` -> `OK: 30 sample questions validated (...)` (exit 0); `validate_phase0.py` -> `OK: 8 documents, 15 questions, 8 unique doc IDs` (exit 0); `evaluate_gst_pf.py --negative-tests` -> exit 0 with all gates and 4/4 negative checks passed. | `reports/subprompt9/pytest.txt`, `validate_manifest.txt`, `validate_sample_questions.txt`, `validate_phase0.txt`, `evaluate_gst_pf.stdout.txt` |

## Live checkpoint at acceptance sweep

Read-only query of PostgreSQL and Neo4j Aura (`reports/subprompt9/live_state.json`):

- Documents: 188 total = 180 `public_domain` GST/PF + 8 `synthetic`.
- Chunks: 5,137 total = 5,120 GST/PF + 17 synthetic.
- Canonical entities: 923; resolved relationship groups: 1,677; `AMENDS`/`SUPERSEDES` rows: 0.
- Communities: 160; summaries: 42 extractive + 118 `too_small_to_summarize` + 0 LLM.
- Aura: 923 GraphRAG nodes (`Entity`/`Concept`), 1,677 `RELATES_TO` edges, 0 `AMENDS`/`SUPERSEDES` edges.

## Final test excerpt

```text
python -m pytest -q
227 passed, 1 warning in 39.57s
PYTEST_EXIT=0

python scripts/validate_manifest.py corpus/gst_pf/manifest.csv
OK: header valid, 180 row(s), 0 violations (CORPUS_CUTOFF_DATE=2025-12-31)
VALIDATE_MANIFEST_EXIT=0

python scripts/validate_sample_questions.py
OK: 30 sample questions validated (8 GST rate/HSN, 6 ITC, 6 PF calc, 3 PF ceiling/GST threshold, 4 graph amendment/supersession, 3 abstain)
VALIDATE_SAMPLE_EXIT=0

python scripts/validate_phase0.py
OK: 8 documents, 15 questions, 8 unique doc IDs
VALIDATE_PHASE0_EXIT=0

python scripts/evaluate_gst_pf.py --negative-tests --output reports/gst-pf-evaluation.json
EVALUATE_GST_PF_EXIT=0
```

The single pytest warning is the pre-existing PyMuPDF `fitz` deprecation warning in `tests/test_pdf_extraction.py::test_blank_pdf_produces_no_passages`.

## Honest limitations preserved in README

- Heuristic extraction was used (`llm_used=false`); no LLM summaries were generated.
- `AMENDS`/`SUPERSEDES`/`EFFECTIVE_FROM` are measured zero extracted edges; amendment evaluation uses raw-corpus evidence scanning.
- Corpus cutoff is `2025-12-31`; HSN data is a 25-code subset, not the full CBIC schedule.
- PF calculator covers the agreed EPF calculation assumptions only.
- GST calculations do not cover every exemption/classification/valuation/liability case.
- Synthetic fixtures remain the CI regression set.
- No OCR and no multi-user authentication.
- Engineering evaluations are not a legal-accuracy benchmark or legal advice.
