# LexGraph — Phase 4 (Neo4j Evidence Graph)

Status: Phase 4 implementation. Adds Neo4j as a graph projection of the existing
PostgreSQL records. PostgreSQL remains the canonical source for documents and
passages. Neo4j is a read-optimized evidence graph and is optional — the
application runs without it and degrades gracefully when unreachable.

It is **not** a legal research product. The corpus is fictional engineering
data and cannot establish legal accuracy or real-world retrieval quality.

## Graph schema

Nodes:

| Label | PostgreSQL key | Purpose |
|---|---|---|
| `Case` | `documents.id` (pg_document_id) | A case/document, projected idempotently |
| `Court` | `name` | Court name |
| `Judge` | `name` | Judge name |
| `Provision` | `chunks.id` (pg_chunk_id) | A passage treated as a legal provision |

Relationships:

| Type | Source | Target | Evidence |
|---|---|---|---|
| `IN_COURT` | Case | Court | pg_document_id |
| `BEFORE_JUDGE` | Case | Judge | pg_document_id |
| `IN_CASE` | Provision | Case | pg_chunk_id + char span |
| `CITES` | Case | Case | source_chunk_id + char span |
| `INTERPRETS` | Case | Provision | evidence char span |
| `APPLIES` | Case | Case | source_chunk_id + char span |

Every node carries `pg_table` and `pg_id` (the stable PostgreSQL primary key).
Every relationship carries `source_chunk_id`, `evidence_char_start`,
`evidence_char_end`, and `evidence_text` so any graph result can be traced back
to its exact source passage in PostgreSQL.

## Uniqueness constraints

Created idempotently via `app/graph.py`:

- `Case.pg_document_id IS UNIQUE`
- `Provision.pg_chunk_id IS UNIQUE`
- `Court.name IS UNIQUE`
- `Judge.name IS UNIQUE`

## Idempotent writes

All graph writes use `MERGE` with parameterized Cypher (no string
interpolation of user data). Re-projecting the same document is a no-op for
unchanged data and updates properties for changed data. Writes are performed
per document in a single Neo4j session.

## Bounded traversal

`GET /api/graph/traverse/{doc_id}` traverses from a Case node with:

- `depth` (default 2, max 3) — maximum relationship hops
- `fan_out` (default 10, max 25) — maximum relationships expanded per hop

Results include nodes and relationships with PostgreSQL IDs and supporting
evidence spans, plus a `truncated` flag. Traversal never expands beyond the
configured bounds.

## Evidence traceability

Every graph node and relationship links to stable PostgreSQL IDs:

- Nodes: `pg_table` + `pg_id` (e.g. `documents` / `5`)
- Relationships: `source_chunk_id`, `evidence_char_start`, `evidence_char_end`,
  `evidence_text`

A graph result can be traced back to its exact source passage by looking up
`pg_table`/`pg_id` in PostgreSQL and reading `text[char_start:char_end]`.

## Reconciliation

`POST /api/graph/reconcile` compares the Neo4j projection against the
PostgreSQL source of truth and reports:

- `documents_in_postgres` — document count in PostgreSQL
- `cases_in_neo4j` — Case node count in Neo4j
- `missing_in_neo4j` — PostgreSQL document IDs absent from Neo4j
- `orphaned_in_neo4j` — Neo4j Case IDs with no PostgreSQL document
- `stale_in_neo4j` — nodes whose PostgreSQL source changed after projection
- `actions_taken` — remediation performed (when auto_remediate=true)
- `errors` — any errors encountered
- `is_consistent` — true when no discrepancies

With `auto_remediate=true`, missing documents are re-projected idempotently.
Orphaned and stale nodes are reported but not removed automatically (graph
deletion is a manual decision).

## Partial-write reconciliation

Neo4j writes happen after PostgreSQL ingestion. If a PostgreSQL write succeeds
but the Neo4j projection fails (or vice versa), the graph becomes inconsistent.
The reconciliation endpoint detects this divergence and can re-project missing
documents. Because graph writes are idempotent (`MERGE`), re-projection is safe
to repeat.

## API endpoints

| Endpoint | Purpose |
|---|---|
| `GET /api/graph/status` | Neo4j reachability and node/relationship counts |
| `GET /api/graph/traverse/{doc_id}?depth=&fan_out=` | Bounded traversal from a case |
| `POST /api/graph/reconcile?auto_remediate=` | Reconcile graph with PostgreSQL |

## Configuration

| Env var | Default | Purpose |
|---|---|---|
| `NEO4J_URI` | `bolt://localhost:7687` | Neo4j Bolt endpoint |
| `NEO4J_USERNAME` | `neo4j` | Neo4j username |
| `NEO4J_PASSWORD` | `lexgraph` | Neo4j password |
| `NEO4J_DATABASE` | `neo4j` | Neo4j database name (`neo4j:5` Community only supports the default database) |

No Neo4j service is required. `GraphClient.is_reachable()` returns False when
Neo4j is unreachable, and graph endpoints return 503 with a clear message.

## Deliberately not built

- Graph visualization UI.
- Real judgments or corpus expansion.
- Neo4j as the canonical source (PostgreSQL remains canonical).
- Entity/relationship extraction from untrusted model output (all graph content
  is projected from PostgreSQL records only).

## Known limitations

- Graph projection is manual (via `/api/graph/reconcile` with auto_remediate)
  or triggered externally; it is not automatically coupled to every ingestion.
  Auto-remediation also projects literal neutral-citation `CITES` edges found in
  PostgreSQL document text, idempotently.
- Traversal bounds are fixed (depth ≤ 3, fan-out ≤ 25).
- Evidence traceability is structural (IDs and offsets), not a semantic claim
  that the graph relationship is legally valid.
- Synthetic performance does not establish legal accuracy or real-world graph
  quality.
- Neo4j-dependent checks require a running Neo4j service (see `compose.yaml`).
