# Agentic retrieval

LexGraph's agent wraps the existing retrieval primitives as tools and adds a
planner, an observe/decide loop, and a persisted decision trace. The approach is
deliberately narrow: the planner selects retrieval actions, while the existing
extractive answer engine remains responsible for the grounded answer and its
citation offsets.

All fixtures are synthetic. This is an engineering demonstration, not a legal
research product and not evidence of legal accuracy.

## Design goals

- Make tool choice explicit and inspectable instead of hiding retrieval behind
  one fixed fusion formula.
- Support exact citation, keyword, semantic, relationship, and thematic
  questions with the tool that fits each question.
- Keep PostgreSQL as the canonical store.
- Keep answers extractive and citation-linked.
- Never present a heuristic run as an LLM run.
- Degrade gracefully when a tool is empty, a dependency is down, or the step
  budget is exhausted.
- Abstain rather than answer from weak or unresolved evidence.

## Tools

Tool specifications live in `app/agent_tools.py` and are also sent to Groq using
its OpenAI-compatible `tools` parameter.

### `vector_search(query, limit?)`

Semantic similarity over passage embeddings. Returns passages with chunk IDs,
document IDs, ordinal, character offsets, scores, and source metadata. Best for
conceptual or paraphrased questions.

### `fulltext_search(query, limit?)`

PostgreSQL full-text search over `chunks.tsv`. Returns the same passage shape
with the raw `ts_rank` preserved as `raw_score`. Best for exact phrases,
distinctive wording, defined terms, and keyword presence.

### `graph_traverse(doc_id, depth?, fan_out?)`

Traverses citation relationships starting from a known `doc_id`.

- Neo4j is attempted first when configured and reachable.
- If Neo4j is unavailable, or has no `CITES` relationships for the start case,
  the tool derives a citation network from neutral citations found verbatim in
  PostgreSQL document text.
- The result reports `backend` and `fallback_reason` so the trace shows which
  path ran.
- Depth is bounded to 1–3 and fan-out to 1–25.

`/api/graph/reconcile?auto_remediate=true` also projects literal neutral-citation
`CITES` edges from PostgreSQL chunk text into Neo4j, so a reconciled graph has
the same citation network the PostgreSQL fallback derives. The fallback remains
important for deployments that have not reconciled yet or run without Neo4j.

### `citation_lookup(citation_string)`

Resolves a neutral citation, case number, `doc_id`, or exact/substring case
title. It returns matched documents, their best answer-bearing passages, and
passages in other documents that cite the resolved citation. This is evidence
only; it does not invent a graph relationship.

Passage selection skips the fixture header chunk containing the synthetic
banner and case metadata when a body chunk is available.

### `global_search(query, limit?)`

Thematic retrieval over GraphRAG community summaries. It embeds the question,
ranks summary embeddings by cosine similarity, and returns the matching
summaries in `details` with exact source passages in `results`. The answer engine
cites only the source passages, so summary text never becomes an uncited
authority.

Use it for common grounds, recurring themes, overall patterns, and comparisons
across multiple cases. Do not use it for one case's holding, one passage, an
exact citation, or an exact phrase. See `docs/graphrag.md` for the extraction,
resolution, Python Leiden, and summarization pipeline.

## Planner

`app/agent_planner.py` defines a small `PlanDecision` contract: either call one
tool with arguments, or finalize.

### Groq planner

`GroqPlanner` posts directly to the Groq chat-completions endpoint with native
tool definitions. Using `httpx` avoids adding an SDK dependency. It sends the
system instructions, the question, the remaining budget, and a reconstructed
assistant/tool-call history. It parses the first tool call, validates the JSON
arguments, and raises a safe `PlannerError` on malformed or failed responses.
HTTP 429 rate-limit responses are retried up to four times with a bounded
backoff taken from `Retry-After` or the error message.

Configuration:

```text
GROQ_API_KEY=...
GROQ_MODEL=openai/gpt-oss-120b
GROQ_BASE_URL=https://api.groq.com/openai/v1
LLM_TIMEOUT_SECONDS=30
AGENT_PLANNER=auto
```

`auto` uses Groq when a key exists and the heuristic planner otherwise. An
explicit `groq` mode without a key fails rather than silently downgrading.

### Heuristic planner

`HeuristicPlanner` is deterministic and runs offline. It handles:

- citation, case number, doc ID, and case-title questions with
  `citation_lookup`;
- graph intent plus a known `doc_id` with `graph_traverse`;
- quoted phrases and explicit keyword intent with `fulltext_search`;
- thematic, cross-case, or aggregate intent with `global_search`;
- broad questions with `vector_search`;
- fallback to another retrieval strategy after an empty or errored call;
- finalization after a usable observation or when distinct strategies are
  exhausted.

Every response reports the planner name and `llm_used`. The evaluation report
also states explicitly when the heuristic baseline, rather than an LLM, was
measured.

## Loop and guardrails

`app/agent.py` implements the loop:

1. Ask the planner for the next decision.
2. Execute exactly one tool call.
3. Log the reasoning, call, status, summary, and bounded payload.
4. Merge new passages into the evidence set, deduplicating by chunk ID.
5. Feed a compact observation back to the planner.
6. Repeat until the planner finalizes, the step budget is exhausted, or the
   planner fails.

Guardrails:

- **Maximum steps.** Default and hard maximum four, bounded to 1–4. Exhaustion becomes
  `max_steps_without_sufficient_evidence` when evidence is still insufficient.
- **Duplicate calls.** An identical tool name and argument object is blocked and
  logged as an error observation.
- **Empty results and errors.** Tools return an `empty` or `error` status
  instead of raising; the planner sees it and may try another tool.
- **Planner failure.** Logged as a `planner_error` step. The run continues to
  answer only if earlier evidence is sufficient; otherwise it abstains.
- **Unresolved named citation.** If the question names a citation-like value
  and no successful tool surfaced a matching document, the run abstains even if
  semantic search returned generic neighbours.
- **Weak evidence coverage.** A passage with a high confidence score is accepted
  directly. A moderate score must also share enough content terms with the
  question. This prevents a generic semantic neighbour from supporting an
  unrelated question.
- **No evidence.** Abstain with `no_evidence`.
- **Header suppression.** Fixture banner chunks are excluded from the answer
  when body evidence exists.

Thresholds are configurable:

```text
AGENT_HIGH_CONFIDENCE_SCORE=0.70
AGENT_MIN_TERM_COVERAGE=0.50
```

These are synthetic-corpus engineering settings, not calibrated legal
thresholds.

## Decision trace

Migration `006_agent_trace.sql` adds two tables.

### `agent_runs`

One row per question:

- `question_id`, `question`
- `planner`, `model`, `llm_used`
- `status` (`running`, `answered`, `abstained`, `error`)
- `reason`, `max_steps`, `steps_used`, `evidence_count`
- `answer`
- `metadata` JSONB (tool sequence, guardrail assessment, warnings)
- `created_at`, `finished_at`

### `agent_steps`

One row per loop turn:

- `run_id`, `question_id`, `step_number`
- `tool_called`, `arguments`
- `reasoning` (the planner's stated rationale)
- `result_summary`, `result_status`, `result_payload`
- `created_at`

`result_payload` includes bounded passage snippets and graph relationships.
Trace writes use a dedicated autocommit connection. A logging failure becomes a
warning and never prevents the answer.

Endpoints:

- `GET /agent?q=...` — HTML page with answer and trace.
- `GET /api/agent?q=...&max_steps=4&planner=auto` — full JSON response.
- `GET /api/agent/runs?limit=20` — recent runs.
- `GET /api/agent/runs/{run_id}` — persisted run and steps.

## Evaluation

`corpus/agent-tool-questions.csv` contains 16 questions covering:

- exact neutral citation, case number, title, and doc ID;
- quoted phrase and distinctive keyword;
- conceptual paraphrase;
- graph traversal from a doc ID;
- citation resolution followed by graph traversal;
- two unsupported questions that should abstain.

`scripts/evaluate_agent_tools.py` runs each question and reports:

- first-tool accuracy;
- acceptable-tool recall;
- abstention accuracy;
- mean steps;
- tool-usage counts;
- first-tool confusion matrix;
- per-question selected tools, status, and trace run ID.

Run the deterministic baseline:

```powershell
python scripts/evaluate_agent_tools.py --planner heuristic
```

Run the configured planner and require a real LLM:

```powershell
$env:GROQ_API_KEY = "your-key"
python scripts/evaluate_agent_tools.py --planner groq --require-llm
```

The report is written to `reports/agent-tool-evaluation.json`. The metric checks
tool selection over fictional fixtures. It does not measure legal accuracy,
real-world retrieval quality, or whether the final answer is correct.

A live Groq run on 2026-12-04 with `openai/gpt-oss-120b` produced:

| Metric | Live Groq result |
|---|---|
| First-tool accuracy | `15/16` |
| Acceptable-tool recall | `16/16` |
| Abstention accuracy | `2/2` |
| Mean steps | `3.06` |

The only first-tool miss was the unsupported tax question: the planner chose
`fulltext_search` before `vector_search`. Both were acceptable tools, and the
run still abstained with `low_evidence_coverage`. The live report is
`reports/agent-tool-evaluation-groq.json`.

### Live Groq verification

On 2026-12-04 the Groq planner was exercised live with
`openai/gpt-oss-120b`. Two representative questions were run:

| Question | Observed sequence | Result |
|---|---|---|
| `What did the court hold in [2024] LEXG 04?` | `citation_lookup` → `fulltext_search` → `fulltext_search` (step budget) | `answered`, `llm_used=true`, citation `lexg-004` |
| `Which cases cite [2024] LEXG 01?` | `citation_lookup` → `graph_traverse` | `answered`, `llm_used=true`, citations `lexg-001`, `lexg-002`, `lexg-007` |

Both runs completed without `planner_error`; the citation run used its full
step budget before finalizing. The graph run used the PostgreSQL citation-index
fallback because the question resolved to `lexg-001`; the final planner message
named the two citing cases, and the trace persisted both steps. This is a live
plumbing and tool-routing check, not a legal-accuracy benchmark.

## Privacy and data flow

By default the planner receives short passage snippets so it can judge whether
the evidence is sufficient. With Groq enabled, those snippets leave the
application. Set:

```text
AGENT_SEND_PASSAGE_TEXT=false
```

to send only metadata: document IDs, chunk IDs, offsets, scores, status, and
relationship information. The trace can still contain snippets because it stays
in PostgreSQL.

The answer engine itself remains local and extractive. The LLM does not receive
the final answer-drafting task and is not allowed to generate legal conclusions
from memory.

## Limitations

- The corpus is eight fictional arbitration fixtures.
- The heuristic planner is a baseline, not semantic reasoning.
- Evidence-sufficiency thresholds are simple deterministic rules.
- Citation-graph fallback uses literal neutral citations in fixture text.
- No real judgments, OCR, authentication, or public deployment.
- A passing evaluation only shows that the plumbing and tool-routing work.
