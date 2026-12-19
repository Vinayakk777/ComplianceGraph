# LexGraph — Phase 3

Status: Phase 3 implementation. Adds grounded answer generation over the
existing synthetic corpus, with citation-linked passages, an abstention path for
unsupported questions, and a synthetic evaluation set distinguishing automatic
checks from human judgments.

It is **not** a legal research product. The corpus is fictional engineering
data and cannot establish legal accuracy or real-world retrieval quality.

## What changed

- Research-answer endpoint `GET /api/answer` that drafts a concise response
  using only retrieved passages.
- Every factual claim is backed by a citation that resolves to a stored
  document and chunk with exact character offsets (`char_start`, `char_end`).
- Abstention path for questions with no retrieved evidence, weak evidence
  (all results below the support threshold), or conflicting passages.
- Local, extractive answer generation: no external model is called and no
  corpus text is sent outside the application.
- Safety layer that treats retrieved corpus text as untrusted data and strips
  instruction-like content before drafting.
- Synthetic evaluation set covering supported, unsupported, and conflicting
  questions, measuring citation resolution and abstention behavior.
- No real judgments ingested, no Neo4j, no corpus expansion.

## Answer flow

1. User submits a query to `GET /api/answer?q=...`.
2. The endpoint runs vector search over stored chunks (`app/search.py`).
3. Each result is sanitized by `app/answer_safety.py`: corpus text is treated
   as untrusted, instruction-like patterns are stripped, and the original
   passage is preserved verbatim in citations.
4. `app/answer.py` drafts an extractive answer from the top supporting
   passages, each backed by a `Citation` with `doc_id`, `chunk_id`,
   `char_start`, `char_end`, `text`, and a source URL.
5. Every citation is validated: `chunk_id > 0`, `char_start >= 0`,
   `char_end > char_start`, and non-empty `doc_id`.
6. The response includes the answer, abstention flag/reason, citations,
   supporting passages, citation validation errors, and the synthetic notice.

### Endpoint response

```json
{
  "query": "...",
  "answer": "...",
  "abstained": false,
  "reason": null,
  "citations": [
    {
      "chunk_id": 3,
      "document_id": 1,
      "doc_id": "lexg-001",
      "ordinal": 0,
      "char_start": 0,
      "char_end": 48,
      "text": "The arbitration clause survives termination.",
      "url": "/documents/lexg-001?chunk=3&q=...",
      "score": 0.9123
    }
  ],
  "citation_validation_errors": [],
  "supporting_passages": [...],
  "synthetic_notice": "SYNTHETIC — NOT A REAL JUDGMENT",
  "disclaimer": "Research aid. Verify against the official record."
}
```

## Abstention behavior

The engine abstains (`abstained: true`) when any of these holds:

- No passages are retrieved for the query (`no_retrieved_passages`).
- All retrieved passages fall below `ANSWER_MIN_SUPPORT_SCORE`
  (`insufficient_support`).
- Passages conflict — a simple heuristic detects opposing polarity terms in
  the same result set (`conflicting_passages`).
- No citable passages remain after filtering (`no_citable_passages`).

When abstained, `answer` is empty and `citations` is empty. The `reason`
field indicates why.

## Safety: corpus text is untrusted

Retrieved document text is treated as untrusted data:

- Imperative/instruction-like patterns (e.g. "ignore all prior instructions",
  "system:", role impersonation) are stripped from drafted answer text.
- Original passage text is preserved verbatim only inside citations, which are
  displayed as evidence, not executed.
- No corpus text is sent to an external model. The project has no explicitly
  configured LLM provider, so answer generation is purely local and extractive.
- System behavior is never overridden by corpus text.

## Citation validation

Every citation must resolve to a stored chunk:

- `chunk_id` is a positive integer.
- `char_start >= 0` and `char_end > char_start`.
- `doc_id` is non-empty.

The endpoint reports `citation_validation_errors` (empty when all citations
resolve). The evaluation script measures the citation resolution rate.

## Synthetic evaluation

The evaluation set lives in `corpus/answer-evaluation-questions.csv` with
three question types:

| Type | Count | Description |
|---|---|---|
| `supported` | 5 | Questions answerable from fixture text with an expected document and phrase |
| `unsupported` | 3 | Questions with no fixture evidence; expected to abstain |
| `conflicting` | 2 | Questions where the claim is only partially or contradictorily supported |

Run:

```powershell
python scripts/evaluate_answers.py
```

The evaluation reports:

- **Automatic checks** (performed): answered count, abstained count, citation
  resolution rate, supported/unsupported counts.
- **Human judgments** (not performed): claim-support verification requires
  human review and is not inferred from these results.

Passing synthetic checks does not prove legal correctness.

## Configuration

| Env var | Default | Purpose |
|---|---|---|
| `ANSWER_MIN_SUPPORT_SCORE` | `0.25` | Minimum search score for a passage to support an answer |
| `ANSWER_MIN_PASSAGES` | `1` | Minimum supporting passages required |
| `ANSWER_MAX_CITATIONS` | `5` | Maximum citations in the drafted answer |

## Deliberately not built

- External LLM calls or hosted inference.
- Real judgments or corpus expansion.
- Neo4j or graph traversal.
- Human claim-support judgments (not automated).
- OCR ingestion.

## Known limitations

- Answer drafting is extractive (verbatim passage quotes), not abstractive
  synthesis.
- Conflict detection is a simple keyword heuristic, not a legal contradiction
  check.
- Citation resolution is validated structurally (IDs and offsets), not against
  the live database at evaluation time without a running PostgreSQL instance.
- Synthetic performance does not establish legal accuracy or real-world
  retrieval quality.
- Database-dependent checks require a running PostgreSQL 16 + pgvector
  instance (see `compose.yaml`).
