# GST/PF Corpus GraphRAG Structure Report

**Run date:** 2026-12-19  
**Corpus manifest:** `corpus/gst_pf/manifest.csv` (180 rows, unchanged; `CORPUS_CUTOFF_DATE=2025-12-31`)  
**Mode:** deterministic heuristic extraction, deterministic entity resolution, and extractive summaries because `GROQ_API_KEY` is unset (`llm_used=false` throughout).  
**Scope:** engineering measurement of the populated GraphRAG pipeline over the curated GST/PF corpus. This is not a legal-accuracy benchmark or evidence of real-world thematic quality.

All counts below are measured from the local PostgreSQL database (`lexgraph` on `localhost:5433`, pgvector 1.0.0, migrations 001-009) and the live Neo4j Aura projection (`bb1288e6`). Raw metric snapshots are preserved in `reports/subprompt8/`.

## 1. Pipeline executed

```powershell
python -m app.ingest --manifest corpus/gst_pf/manifest.csv
python -m app.graphrag.extraction --manifest corpus/gst_pf/manifest.csv --extractor heuristic --skip-resolve
python -m app.graphrag.resolution --no-llm
python scripts/detect_communities.py
python scripts/reconcile_graphrag.py --auto-remediate
python -m app.graphrag.summarize --limit 0
python scripts/evaluate_gst_pf.py --negative-tests --output reports/gst-pf-evaluation.json
python scripts/evaluate_retrieval.py
```

Supporting checks:

```powershell
python scripts/validate_manifest.py corpus/gst_pf/manifest.csv
python scripts/validate_sample_questions.py
python -m pytest -q
```

### Ingestion schema adaptation

`corpus/gst_pf/manifest.csv` uses the canonical GST/PF columns (`doc_id, source, source_url, license, public_domain_basis, category, date, title, checksum`), while `app/ingest.py` previously required the synthetic/fixture schema. The manifest was not modified; `app/ingest.py` now detects the canonical schema and maps rows into the existing ingestion records at load time:

- `source_id` from `source`; `court` mapped to `CBIC`, `EPFO`, or `GST Council`.
- `doc_class` from `category`; `decision_date` from `date`.
- `raw_path` resolved to `raw/<doc_id>.txt` (`raw_format=txt`) or `hsn/<doc_id>.json` (`raw_format=json`).
- `permission_status=public_domain` with the manifest `license` and `public_domain_basis`.
- `app/permissions.py` accepts both documented GST/PF `public_domain_basis` values; all 180 rows pass the permission gate.

Ingestion output (`reports/subprompt8/ingest.json`):

```json
{
  "manifest_path": "C:\\Users\\Admin\\Desktop\\ComplianceGraph\\corpus\\gst_pf\\manifest.csv",
  "docs_seen": 180,
  "docs_inserted": 180,
  "docs_updated": 0,
  "docs_skipped": 0,
  "errors": []
}
```

The 8 synthetic fixture documents from earlier subprompts remain in the shared local database; therefore GST/PF-only counts and full-database counts are reported separately below.

## 2. Documents

### GST/PF corpus (this run)

| Metric | Measured count |
|---|---:|
| Documents ingested (`permission_status=public_domain`) | **180** |
| Documents with zero chunks | 0 |
| Raw format `txt` | 155 |
| Raw format `json` (HSN tables) | 25 |
| Manifest validation / public-domain basis violations | 0 |

### Documents by `doc_class` / category

| `doc_class` | Documents | Chunks |
|---|---:|---:|
| `gst_notification` | 40 | 696 |
| `gst_circular` | 40 | 388 |
| `gst_council_minute` | 15 | 2,984 |
| `epfo_circular` | 40 | 389 |
| `pf_rule` | 20 | 608 |
| `hsn_table` | 25 | 55 |
| **GST/PF total** | **180** | **5,120** |

### Documents by source institution

| Source (`source_id`) | Documents |
|---|---:|
| `taxinformation.cbic.gov.in` (CBIC) | 105 |
| `epfindia.gov.in` (EPFO) | 60 |
| `gstcouncil.gov.in` (GST Council) | 15 |
| **Total** | **180** |

### Shared database totals

| Scope | Documents | Chunks |
|---|---:|---:|
| GST/PF corpus (`public_domain`) | 180 | 5,120 |
| Synthetic fixtures (`synthetic`, prior subprompts) | 8 | 17 |
| **Database total** | **188** | **5,137** |

## 3. GraphRAG extraction

Command: `python -m app.graphrag.extraction --manifest corpus/gst_pf/manifest.csv --extractor heuristic --skip-resolve`

| Metric | Measured value |
|---|---:|
| Documents seen | 180 |
| Chunks seen | 5,120 |
| Chunks extracted | 5,120 |
| Chunks skipped | 0 |
| Extraction method | `heuristic` |
| `llm_used` | `false` |
| Model | `null` |
| Extraction errors | 0 |

### Entities by type

All extraction rows are heuristic GST/PF extraction results. Canonical counts are after deterministic resolution.

| Entity type | Extracted mentions | Canonical entities |
|---|---:|---:|
| `Circular` | 113 | 80 |
| `Notification` | 302 | 132 |
| `Rule` | 537 | 172 |
| `Section` | 2,074 | 450 |
| `HSN` | 66 | 38 |
| `legal_concept` | 659 | 10 |
| `contract_clause` | 6 | 1 |
| `party` | 27 | 25 |
| `arbitrator` | 157 | 1 |
| `case_citation` | 15 | 14 |
| **Total** | **3,956** | **923** |

### Relationships by type

| Relationship type | Extracted mention rows | Resolved Aura `RELATES_TO` edges |
|---|---:|---:|
| `CITES` | **776** | 633 |
| `AMENDS` | **0** | 0 |
| `SUPERSEDES` | **0** | 0 |
| `EFFECTIVE_FROM` | **0** | 0 |
| `APPLIES_TO_HSN` | 2 | 2 |
| `APPLIES_CONCEPT` | 4 | 4 |
| `RELATED_TO` | 1,214 | 999 |
| `PARTY_TO` | 31 | 29 |
| `CO_OCCURS_WITH` | 30 | 9 |
| `ARBITRATOR_IN` | 1 | 1 |
| `DISPUTE_BETWEEN` | 0 | 0 |
| **Total** | **2,058** | **1,677** |

**Measured zero relationships:** the existing heuristic extractor emitted `AMENDS=0`, `SUPERSEDES=0`, and `EFFECTIVE_FROM=0`. No edges were fabricated to populate those types. The extractor currently emits `CITES` and `APPLIES_TO_HSN` for compliance entities plus legacy party/concept/co-occurrence relations. This is a real heuristic-mode limitation: amendment and supersession links exist in raw corpus text (and four validation questions ask about them), but they are not represented as extracted GraphRAG relationship rows or Aura `RELATES_TO` edges in this run.

## 4. Entity resolution

Command: `python -m app.graphrag.resolution --no-llm`

| Metric | Measured value |
|---|---:|
| Entity mentions seen | 3,956 |
| Canonical entities | 923 |
| Aliases merged | 3,033 |
| Exact merges | 2,001 |
| Normalized merges | 1,032 |
| LLM-confirmed merges | 0 |
| Ambiguous candidates left unresolved | 1 |
| `llm_used` | `false` |
| Errors | 0 |

`graphrag_entity_aliases` contains 3,956 rows total: 923 canonical self-mappings plus 3,033 alias merges. The 923 canonical entity ids are the nodes used for community detection and projection.

## 5. Community structure

Command: `python scripts/detect_communities.py` (seed `42`, unweighted, single-level `leidenalg.leiden`, `igraph 1.0.0`, `leidenalg 0.12.0`).

| Metric | Measured value |
|---|---:|
| Algorithm | `leidenalg.leiden` |
| Hierarchy | single-level (not Neo4j GDS hierarchical Leiden) |
| Nodes (canonical entities) | **923** |
| Unique undirected edges used for partition | **1,593** |
| Aggregated typed relationships before dedup | 1,677 |
| Communities | **160** |
| Modularity | **0.618264385657748** |
| Singleton communities | **118** (12.78% of 923 entities) |
| Largest community size | **92** |
| `trivial` flag | **false** |

Community size bands:

| Community size | Communities | Member entities |
|---|---:|---:|
| 1 | 118 | 118 |
| 2-4 | 22 | 63 |
| 5-9 | 3 | 16 |
| 10-19 | 3 | 40 |
| 20-49 | 8 | 252 |
| 50+ | 6 | 434 |
| **Total** | **160** | **923** |

Triviality note: the pipeline's fixed thresholds mark this result non-trivial (more than one community, singletons below 50%, largest community smaller than the full graph). That flag is a plumbing check, not evidence of meaningful legal-topic communities. The 118 singleton communities receive no summaries.

## 6. Aura projection and reconciliation

Command: `python scripts/reconcile_graphrag.py --auto-remediate`, followed by a verification run.

PostgreSQL remains canonical; Aura is the read/projection layer. The verification reconciliation completed with `is_consistent=true`, exit `0`, and zero missing/orphaned entities or relationships and zero errors. (The first `--auto-remediate` pass projected the graph but exited non-zero on its pre-projection read; the verification pass after projection is the consistent result recorded in `reports/subprompt8/reconcile_verify.utf8.json`.)

| Aura item | Measured count |
|---|---:|
| GraphRAG canonical entities projected (`Entity` + `Concept`) | **923** |
| - Label `Entity` | 912 |
| - Label `Concept` (`legal_concept` and `contract_clause`) | 11 |
| GraphRAG entities with `community_id` set | **923** (all) |
| GraphRAG edges `RELATES_TO` | **1,677** |
| Reconciliation missing entities | 0 |
| Reconciliation orphaned entities | 0 |
| Reconciliation missing relationships | 0 |
| Reconciliation orphaned relationships | 0 |
| Reconciliation errors | 0 |

Existing synthetic projection retained in Aura from earlier subprompts: `Case` 8, `Court` 1, `Provision` 17; edges `CITES` 3, `IN_CASE` 17, `IN_COURT` 8. Total Aura nodes 949 and total relationships 1,705.

## 7. Community summaries

Command: `python -m app.graphrag.summarize --limit 0`

| Status | Rows | With embedding | `llm_used` rows |
|---|---:|---:|---:|
| `summarized_extractive` | **42** | 42 | 0 |
| `summarized_llm` | 0 | 0 | 0 |
| `too_small_to_summarize` | **118** | 0 | 0 |
| **Total summary rows** | **160** | **42** | **0** |

All 160 summary rows have zero citation-validation errors (42 extractive summaries are grounded in source `[chunk:ID]` citations; 118 singleton/near-singleton communities are explicitly recorded as too small with no filler summaries).

## 8. Evaluation

### 30-question GST/PF gates

Command: `python scripts/evaluate_gst_pf.py --negative-tests --output reports/gst-pf-evaluation.json` (exit `0`, `overall_passed=true`, `llm_used=false`).

| Gate | Result | Measured detail |
|---|---|---|
| Calculator accuracy | **passed** | 23/23 calculator questions; function, arguments, structure, exact Decimal result, and final answer all correct; 0 unexpected calculator calls |
| Routing accuracy | **passed** | 30/30 expected routes and abstention flags correct; accuracy `1.0` |
| Citation validity | **passed** | 30/30 questions valid; 25 citations checked; 0 existing validation errors; 0 manifest errors; 0 missing expected sources; 0 minimum-citation failures |
| Negative self-tests | **passed** | 4/4 injected faults caused the expected gate failure and non-zero exit |

The 4 `graph_traverse` questions (q21-q24) resolved deterministic amendment/supersession relationships from raw corpus text and produced 4 non-null `relationship` records in `reports/gst-pf-evaluation.json`. Important caveat: `scripts/evaluate_gst_pf.py` resolves those relations with manifest/corpus text scanning; because extracted `AMENDS` and `SUPERSEDES` counts are 0, the passing evaluation does not prove that those edges exist in the GraphRAG relationship table or Aura projection.

### Retrieval harness including `graph_assisted`

Command: `python scripts/evaluate_retrieval.py` (exit `0`, `exit_reason=ok`; PostgreSQL and Neo4j both available). The harness evaluates the 15 synthetic fixture questions against the live shared database, which now also contains the 5,120 GST/PF chunks.

| Method | Questions | Mean Recall@5 | Mean Precision@5 | Mean MRR | Non-empty result lists |
|---|---:|---:|---:|---:|---:|
| `keyword` | 15 | 0.6000 | 0.1333 | 0.6000 | 9/15 |
| `vector` | 15 | 0.8667 | 0.2400 | 0.8167 | 15/15 |
| `hybrid` | 15 | 0.8667 | 0.2533 | 0.8167 | 15/15 |
| **`graph_assisted`** | **15** | **0.8667** | **0.1733** | **0.8167** | **15/15** |

`graph_assisted` is **non-zero** across recall, precision, and MRR, and every question has a non-empty result list. The implemented path hybrid-seeds from canonical PostgreSQL passages, expands up to two bounded `CITES` hops between Aura `Case` nodes, and returns canonical PostgreSQL chunk evidence for seed and graph-reached documents. Because the evaluation database now includes the GST/PF corpus in addition to the synthetic fixtures, the vector/hybrid/graph-assisted numbers are not directly comparable to the earlier synthetic-only baseline; they are engineering diagnostics only.

## 9. Reproducible metric queries

The exact snapshot is saved as `reports/subprompt8/structure_metrics.json`. Core database queries:

```sql
-- Documents / chunks
SELECT count(*) FROM documents WHERE permission_status = 'public_domain';       -- 180
SELECT count(*) FROM chunks c JOIN documents d ON d.id = c.document_id
  WHERE d.permission_status = 'public_domain';                                  -- 5120
SELECT doc_class, count(*) FROM documents GROUP BY doc_class ORDER BY doc_class;

-- Entities / relationships
SELECT entity_type, count(*) FROM graphrag_entities
  WHERE COALESCE(canonical_entity_id, id) = id GROUP BY entity_type ORDER BY entity_type;
SELECT relationship_type, count(*) FROM graphrag_relationships
  GROUP BY relationship_type ORDER BY relationship_type;

-- Communities / summaries
SELECT community_count, modularity, singleton_count, largest_community_size, trivial
  FROM graphrag_community_runs ORDER BY id DESC LIMIT 1;
SELECT status, count(*), count(summary_embedding)
  FROM graphrag_community_summaries GROUP BY status ORDER BY status;
```

Core Aura verification query:

```cypher
MATCH (e) WHERE e:Entity OR e:Concept
RETURN labels(e)[0] AS label, count(e) AS entities,
       count(e.community_id) AS with_community_id
ORDER BY label;

MATCH ()-[r:RELATES_TO]->()
RETURN r.relationship_type AS relationship_type, count(*) AS c
ORDER BY relationship_type;
```

## 10. Preserved evidence

- `reports/subprompt8/ingest.json`, `ingest_counts.txt` - ingestion result and database counts
- `reports/subprompt8/extraction.json`, `extraction_counts.txt` - heuristic extraction output
- `reports/subprompt8/resolution.json`, `resolution_counts.txt` - deterministic resolution output
- `reports/subprompt8/communities.json` - Leiden result, size distribution, modularity
- `reports/subprompt8/reconcile.json`, `reconcile_verify.json`, `reconcile_verify.utf8.json` - reconciliation outputs (verification consistent)
- `reports/subprompt8/summarize.json` - community summarization result
- `reports/subprompt8/evaluate_gst_pf.stdout.txt` - 30-question gate output
- `reports/subprompt8/retrieval-evaluation.json`, `retrieval-evaluation.stdout.txt` - retrieval/graph-assisted evaluation
- `reports/subprompt8/structure_metrics.json` - exact measured structural snapshot
- `reports/subprompt8/pytest.txt`, `validate_manifest.txt`, `validate_sample_questions.txt` - regression checks
- `reports/gst-pf-evaluation.json`, `reports/retrieval-evaluation.json` - canonical generated reports

## 11. Limitations and honesty notes

1. **Heuristic mode only.** `GROQ_API_KEY` is unset; extraction, resolution, and summarization all report `llm_used=false`. Heuristic extraction is intentionally narrow and does not emit `AMENDS`, `SUPERSEDES`, or `EFFECTIVE_FROM`; those counts are measured zero, not missing values, and were not fabricated.
2. **Evaluation fallback.** The 4 amendment/supersession questions in `reports/gst-pf-evaluation.json` resolve their relations by scanning raw corpus text in the evaluator. They should not be cited as evidence that GraphRAG extracted those edge types.
3. **Shared database.** The local database retains 8 synthetic fixtures (17 chunks) from earlier subprompts; all GST/PF counts above are separated from those fixtures. Retrieval evaluation numbers reflect the combined chunk store.
4. **Graph relation semantics.** `RELATED_TO`, `CO_OCCURS_WITH`, and legacy party/co-occurrence edges are heuristic structural links, not legal holdings. `CITES` counts are heuristic co-occurrence-style citations, not a manually validated citator.
5. **Community and summary quality.** Leiden modularity (`0.618264385657748`) and 160 communities over 923 entities are reproducible for this graph and seed, but the graph is dominated by heuristic relations and 118 singleton communities. Modularity is not a claim of legal or thematic correctness. The summary cap was disabled (`--limit 0`) only to measure every community; singleton communities were deliberately left as `too_small_to_summarize`.
6. **Engineering evaluation only.** The 30-question gates and retrieval metrics are deterministic engineering checks; they do not establish legal accuracy.
