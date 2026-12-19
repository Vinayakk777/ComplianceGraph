# GraphRAG over the synthetic LexGraph corpus

GraphRAG adds a global, thematic retrieval path on top of the existing local
passage tools. It is an engineering demonstration over eight fictional
commercial-arbitration fixtures. It does not establish legal accuracy and it is
not a substitute for reading the source passages.

## Pipeline

```mermaid
flowchart LR
    A[PostgreSQL chunks<br/>exact offsets] --> B[Entity and relationship<br/>extraction]
    B --> C[Entity resolution<br/>graphrag_entity_aliases]
    C --> D[Single-level Python Leiden<br/>community_id in PostgreSQL]
    D --> E[Neo4j projection<br/>:Entity / :Concept + community_id<br/>:RELATES_TO]
    E --> F[Community summaries<br/>+ 384-d embeddings]
    F --> G[global_search<br/>summary similarity]
    G --> H[Exact source passages<br/>citations to chunks]
    A --> I[Existing local tools<br/>vector / fulltext / citation / graph]
    I --> J[Planner]
    H --> J
```

PostgreSQL remains canonical. Neo4j is a read-optimized projection, and deleting
or rebuilding it never changes the source documents, chunks, or offsets.

### 1. Extraction

`app/graphrag/extraction.py` runs one extractor call per chunk and stores
mentions in `graphrag_entities` and relationships in `graphrag_relationships`.
Every mention and relationship stores:

- the source `doc_id`, `document_id`, and `chunk_id`;
- `char_start` / `char_end` inside the chunk;
- `document_char_start` / `document_char_end` inside the document;
- the exact `evidence_text` slice;
- `extraction_method` (`llm` or `heuristic`) and `llm_used`.

The extractor may propose names and evidence, but it cannot choose offsets. The
pipeline locates the evidence in the chunk and drops any proposal it cannot
find. This prevents invented provenance from entering the graph.

`GROQ_API_KEY` enables the Groq extractor. Without a key, a deterministic
heuristic extractor finds known legal terms, neutral citations, case titles, and
same-chunk co-occurrence relationships. Every run reports the real
`llm_used` value. A failed LLM call falls back to the heuristic for that chunk
and records a warning.

### 2. Entity resolution (Task 1.5)

`app/graphrag/resolution.py` runs after extraction and before projection:

1. Exact and normalized names of the same entity type are merged
   deterministically. Normalization folds case and punctuation, removes
   honorifics and leading initials for parties, and strips common corporate
   suffixes.
2. Near-matches that deterministic rules do not settle are left separate unless
   a configured Groq confirmer approves them.
3. `graphrag_entity_aliases` records the canonical entity, the alias entity, the
   match type (`canonical`, `exact`, `normalized`, `llm_confirmed`), and a score.

Aliases are links, not replacements. Every original mention keeps its own chunk
and offsets, so a source citation still resolves to the exact passage that
produced it. The resolution run reports whether an LLM actually ran; without a
key, only deterministic matching runs and `llm_used` is `false`.

### 3. Python Leiden, projection, and triviality

`app/graphrag/communities.py` loads canonical entities and aggregated resolved
relationships from PostgreSQL, builds a simple undirected `igraph` graph, and
runs a seeded single-level `leidenalg` partition. The former implementation ran
Neo4j GDS hierarchical Leiden; that dependency has been removed.

The partition matches the old projection semantics: GDS used no
`relationshipWeightProperty`, so the graph is unweighted and every connected
canonical pair is one undirected edge. `GRAPHRAG_COMMUNITY_RANDOM_SEED`
(default `42`, the value formerly passed as GDS `randomSeed`) makes the result
reproducible. Communities are relabelled by their lowest member entity id so
ids stay stable across runs.

`community_id` is written to `graphrag_entities` in PostgreSQL. It is not
written to Neo4j by the detector: `app/graphrag/reconcile.py` aggregates
canonical entities and resolved relationships and idempotently projects
`:Entity` / `:Concept` nodes and `:RELATES_TO` edges, upserting `community_id`
as a plain node property. Community summaries and their embeddings remain
canonical in PostgreSQL and are never projected as graph nodes.

The detector reports the actual number of communities, size distribution,
modularity, singleton count, and largest community. It does not call a run
"thematic" by default. If there is one community, a majority of singletons, or
one community containing every entity, the result is explicitly marked
`TRIVIAL STRUCTURE` and must be treated as a plumbing check.

### 4. Community summaries

`app/graphrag/summarize.py` summarizes communities with at least
`GRAPHRAG_MIN_COMMUNITY_SIZE` members (default `2`). Each summary must contain
`[chunk:ID]` markers for source passages in that community. Summaries with
missing or out-of-community markers are rejected and replaced by a deterministic
extractive summary. The row records `status`, `llm_used`, the citation list,
validation errors, and an embedding of the summary text.

`GRAPHRAG_MAX_SUMMARIES` (default `200`, `0` = all) caps a run. The command
accepts `--limit` and `--offset`, and the result reports
`communities_total`, `communities_over_cap`, and
`communities_skipped_outside_window`, so a capped run cannot look complete if
communities were left out.

Singleton communities are stored as `too_small_to_summarize` with an empty
summary. They are never given filler text. This keeps the output honest on a
small corpus where many entities have no meaningful neighbours.

### 5. Global retrieval and routing

`app/graphrag/global_search.py` embeds the question, ranks community summaries
by cosine similarity, and returns:

- the matching summaries and their scores in `details`;
- exact source passages in `results`, with the original chunk offsets and
  citation URLs.

The existing answer engine only cites `results`, so the answer remains grounded
in passages rather than in unverified generated prose. Raw cosine similarity is
kept as `raw_score`; the calibrated score used by the agent is separate.

Routing uses two different question shapes:

- **Local**: one case's holding, an exact citation, an exact phrase, a known
  document, or a conceptual question answerable from individual passages.
  Use `citation_lookup`, `fulltext_search`, `graph_traverse`, or
  `vector_search`.
- **Global**: common grounds, recurring themes, overall patterns, comparisons
  across cases, or "across the corpus" questions. Use `global_search`.

The Groq planner sees this rule in its system prompt. The heuristic planner
uses `_global_intent` to detect thematic wording while keeping citation and
exact-phrase questions local. `global_search` is never used for a single case's
holding merely because the question says "what did the court hold".

## Commands

With PostgreSQL running (`docker compose up -d db`), apply migrations and ingest.
Neo4j is optional and only needed for projection/traversal:

```powershell
python scripts/migrate.py
python -m app.ingest --manifest corpus/manifest.csv

# Extraction (cheaper GRAPHRAG_EXTRACTION_MODEL when GROQ_API_KEY is set)
python -m app.graphrag.extraction --manifest corpus/manifest.csv

# Cheap capped smoke test: first 2 documents by doc_id, same resolution scope
python -m app.graphrag.extraction --manifest corpus/manifest.csv --max-docs 2

# Deterministic-only resolution
python -m app.graphrag.resolution --no-llm

# Single-level Python Leiden, with an explicit triviality assessment
python scripts/detect_communities.py

# Reconcile/project entities, relationships, and community_id into Neo4j
# (or POST /api/graph/graphrag/reconcile?auto_remediate=true)
python scripts/reconcile_graphrag.py --auto-remediate

# Community summaries and embeddings (GROQ_MODEL stays the strong model)
python -m app.graphrag.summarize

# Summaries also support --limit/--offset; --limit 0 means every community
python -m app.graphrag.summarize --limit 0
```

`--force` re-extracts chunks that already have an extraction record. Without it,
extraction skips processed chunks, so re-running is idempotent. `--max-docs N`
limits extraction to the first N documents by `doc_id` and scopes resolution to
the same documents.

## Measured status on this corpus

Transitional 17-chunk numbers, superseded after Task 1. Measured locally on
2026-12-14 with `openai/gpt-oss-120b` for summaries and the Python leidenalg
partition (`igraph 1.0.0`, `leidenalg 0.12.0`):

| Stage | Actual result |
|---|---|
| Corpus | 8 documents, 17 chunks |
| Extraction | 17/17 chunks processed, `llm_used=true`, 104 mentions, 80 relationships |
| Extraction fallback | 1 chunk fell back to heuristic after an invalid LLM relationship type |
| Resolution | 104 mentions → 71 canonical entities, 33 aliases (18 exact, 1 normalized, 14 LLM-confirmed) |
| Neo4j projection | 71 entities with `community_id`, 80 `RELATES_TO` relationships, reconcile consistent |
| Leiden | 17 communities, modularity `0.7059369202226342`, 5 singletons, largest community 13 |
| Hierarchy | single-level partition — GDS hierarchical Leiden replaced by leidenalg |
| Summaries | 12 summaries (10 LLM, 2 extractive grounding fallbacks), 5 `too_small_to_summarize` |
| Global retrieval smoke test | 5 matching summaries, 5 exact source passages |
| Routing evaluation (live Groq) | 13/13 first-tool, 8/8 global-first, 5/5 local without global |
| Key-point coverage (soft) | mean `0.6125` over 8 thematic questions |

The Leiden result is not trivial by the project's fixed thresholds, but it is
still a small synthetic graph. The modularity number is a property of this
fixture set, not evidence of real legal-topic quality. The move from GDS
hierarchical Leiden to a single-level leidenalg partition changes the exact
community count and modularity; the two runs are not numerically identical.

The routing report is saved as `reports/graphrag-evaluation.json`. First-tool
accuracy and global routing are deterministic assignments; key-point coverage is
a keyword check over free-text answers and is reported separately as a softer
metric. It must not be read as a legal-accuracy benchmark.

## Known limitations

- Eight fictional documents and seventeen chunks are too few for a meaningful
  community hierarchy. Treat the graph as a pipeline demonstration.
- The partition is single-level. GDS hierarchical Leiden previously produced a
  multi-level community structure; leidenalg runs one level over the same
  unweighted graph.
- Heuristic extraction is narrow and intentionally misses many entities.
- LLM extraction can propose unsupported names or relationship types. Those
  proposals are dropped or replaced with a deterministic fallback; they are not
  silently accepted.
- Global answers are assembled by the existing extractive answer engine from
  retrieved passages. Community summaries guide retrieval; they are not treated
  as authority.
- The evaluation's key-point coverage is a soft keyword metric. It is not
  comparable to the deterministic Recall@k or first-tool numbers.
- Neo4j is optional for local search and for community detection. Without it,
  `graph_traverse` falls back to the PostgreSQL citation index, community
  detection still runs in Python from PostgreSQL, and `global_search` reports
  that community summaries are not measured.
