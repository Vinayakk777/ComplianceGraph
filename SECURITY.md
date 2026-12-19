# LexGraph — Security & Operational Safeguards

All items below are verified against the implemented code. Items marked
**not implemented** require live services, a product decision, or new
infrastructure and are intentionally left out until those are available.

## Implemented safeguards

### Input validation
- `q` (query) limited to 1–500 characters on all query endpoints
  (`app/main.py`).
- `limit` limited to 1–50 on search endpoints (`app/main.py`,
  `app/hybrid_search.py`).
- `fts_weight` / `vector_weight` validated to sum to 1.0
  (`app/hybrid_search.py:48`).
- `depth` (1–3) and `fan_out` (1–25) bounded on graph traversal
  (`app/graph.py:386-387`).
- Whitespace stripped from queries at the endpoint and again downstream
  (`app/main.py`, `app/search.py:20`).
- Empty query returns `[]` instead of proceeding (`app/main.py`).

### Structural citation validation
- Every citation must have `chunk_id > 0`, `char_start >= 0`,
  `char_end > char_start`, and non-empty `doc_id`
  (`app/answer.py:154-175`).
- The `/api/answer` endpoint reports `citation_validation_errors`.

### Prompt-injection handling
- Retrieved corpus text is treated as untrusted data.
- Imperative and role-impersonation patterns
  (`ignore all prior instructions`, `disregard`, `forget`, `return only`,
  `output only`, `print the following`, `system:`, `user:`, `assistant:`) are
  stripped from drafted answer text
  (`app/answer_safety.py:27-54`).
- Original passage text is preserved verbatim only inside citations, which are
  displayed as evidence, never executed.

### Safe errors
- Exceptions in HTML endpoints are caught and rendered as plain error states;
  no stack traces leak to clients (`app/main.py`).
- Graph status/traverse/reconcile degrade gracefully when Neo4j is
  unreachable, returning 503/clear messages instead of crashing
  (`app/main.py`, `app/graph.py`).
- Ingestion records per-document errors without aborting the whole run
  (`app/ingest.py:420-424`).

### No secrets
- No secrets, keys, or credentials are configured or logged.
- `.env` is gitignored; `.env.example` contains reference values only.
- `.env.example` is not loaded by the application (`app/config.py` reads
  `os.getenv` directly).

### Security headers middleware
- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: DENY`
- `Referrer-Policy: no-referrer`
  (`app/main.py`)

### Idempotent, parameterized graph writes
- All Neo4j writes use `MERGE` with parameterized Cypher; no string
  interpolation of user data (`app/graph.py`).
- Re-projecting the same document is a no-op for unchanged data
  (`docs/phase-4.md`).

## Not implemented (documented gaps)

### Rate limiting
- **Gap:** No rate limiter on any endpoint.
- **Why not implemented:** Requires a storage backend (Redis, DB, or in-memory
  with restart-reset semantics) and a product decision on limits. Cannot be
  safely verified without a running service to test against.
- **Remediation path:** Add middleware (e.g. SlowAPI) keyed by client IP once
  a deployment target is chosen.

### Authentication / authorization
- **Gap:** No user model; all endpoints are public.
- **Why not implemented:** Protected operations (graph reconciliation mutates
  Neo4j) have no access control. Addition requires identity infrastructure
  and a product decision on who may mutate the graph.
- **Remediation path:** Add auth middleware + role-based access control for
  `POST /api/graph/reconcile`.

### CSRF protection
- **Gap:** No CSRF tokens.
- **Why not implemented:** All HTML form submissions are GET-only; no
  state-changing HTML forms exist. Revisit if POST forms are added.
- **Remediation path:** Add CSRF tokens if POST state-changing forms are
  introduced.

### Secret redaction / scanning
- **Gap:** No secret-scanning hook configured.
- **Why not implemented:** No secrets exist in the codebase to redact.
- **Remediation path:** Add pre-commit secret scanning if secrets are ever
  introduced.

### Conflict detection
- **Gap:** Answer conflict heuristic is keyword-based polarity, not a legal
  contradiction check.
- **Why not implemented:** Documented known limitation
  (`docs/phase-3.md`).
- **Remediation path:** Product decision required; out of scope for this
  milestone.

### Dependency lockfile
- **Gap:** `requirements.txt` pins exact versions but there is no lockfile
  beyond pip metadata.
- **Remediation path:** Generate `requirements.lock.txt` with `pip freeze` or
  `pip-tools` before release.

## Reporting

Security concerns should be reported per the project's contribution process.
This is an engineering research aid over synthetic data; it is not a legal
research product and makes no claim of legal accuracy.
