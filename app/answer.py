from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.answer_safety import SanitizedPassage, citation_url, sanitize_passage
from app.config import SYNTHETIC_NOTICE


class AnswerError(RuntimeError):
    """Raised when an answer cannot be generated."""


@dataclass(frozen=True)
class Citation:
    """A citation linking a claim to a stored chunk with exact location."""

    chunk_id: int
    document_id: int
    doc_id: str
    ordinal: int
    char_start: int
    char_end: int
    text: str
    url: str
    score: float | None = None


@dataclass(frozen=True)
class DraftAnswer:
    """A drafted research answer with supporting citations."""

    answer: str
    abstained: bool
    reason: str | None
    citations: list[Citation]
    passages: list[dict[str, Any]]


class AnswerEngine:
    """Drafts concise research answers from retrieved passages.

    Every factual claim is backed by a citation that resolves to a stored
    document and chunk with exact character offsets. The engine never calls an
    external model; it drafts extractive answers from retrieved text only.
    """

    def __init__(
        self,
        min_support_score: float = 0.25,
        min_passages: int = 1,
        max_citations: int = 5,
        detect_conflicts: bool = True,
    ) -> None:
        self.min_support_score = min_support_score
        self.min_passages = min_passages
        self.max_citations = max_citations
        self.detect_conflicts = detect_conflicts

    def draft(
        self,
        query: str,
        results: list[dict[str, Any]],
    ) -> DraftAnswer:
        """Draft an answer for a query given retrieved search results.

        Returns an abstained answer when there are no results, when all
        results fall below the support threshold, or when passages conflict.
        """

        if not results:
            return DraftAnswer(
                answer="",
                abstained=True,
                reason="no_retrieved_passages",
                citations=[],
                passages=[],
            )

        # Sanitize all passages: treat corpus text as untrusted data.
        sanitized = [sanitize_passage(r) for r in results]

        # Filter by minimum support score.
        supported = [
            s for s in sanitized if (s.score or 0.0) >= self.min_support_score
        ]

        if len(supported) < self.min_passages:
            return DraftAnswer(
                answer="",
                abstained=True,
                reason="insufficient_support",
                citations=[],
                passages=[self._passage_dict(s) for s in sanitized],
            )

        # Detect conflicting passages (simple heuristic: contradictory terms).
        # The agent uses a broader evidence set assembled from several tools, so
        # it disables this keyword heuristic and relies on explicit support
        # thresholds instead. The /api/answer endpoint keeps it enabled.
        if self.detect_conflicts and self._has_conflict(supported):
            return DraftAnswer(
                answer="",
                abstained=True,
                reason="conflicting_passages",
                citations=[],
                passages=[self._passage_dict(s) for s in sanitized],
            )

        # Draft extractive answer: combine top supporting passages verbatim.
        citations: list[Citation] = []
        answer_parts: list[str] = []

        for s in supported[: self.max_citations]:
            quote = s.text.strip()
            if not quote:
                continue
            answer_parts.append(quote)
            citations.append(
                Citation(
                    chunk_id=s.chunk_id,
                    document_id=s.document_id,
                    doc_id=s.doc_id,
                    ordinal=s.ordinal,
                    char_start=s.char_start,
                    char_end=s.char_end,
                    text=quote,
                    url=citation_url(
                        {
                            "chunk_id": s.chunk_id,
                            "doc_id": s.doc_id,
                        },
                        query,
                    ),
                    score=s.score,
                )
            )

        if not citations:
            return DraftAnswer(
                answer="",
                abstained=True,
                reason="no_citable_passages",
                citations=[],
                passages=[self._passage_dict(s) for s in sanitized],
            )

        answer = " ".join(answer_parts)
        answer = self._finalize_answer(answer, query)

        return DraftAnswer(
            answer=answer,
            abstained=False,
            reason=None,
            citations=citations,
            passages=[self._passage_dict(s) for s in sanitized],
        )

    def validate_citations(self, citations: list[Citation]) -> list[str]:
        """Validate that every citation resolves to a stored chunk.

        Returns a list of error messages (empty when all citations resolve).
        The actual database resolution is performed by the caller using the
        stored chunk ID and offsets.
        """

        errors: list[str] = []
        for citation in citations:
            if citation.chunk_id <= 0:
                errors.append(
                    f"invalid chunk_id {citation.chunk_id} for {citation.doc_id}"
                )
            if citation.char_start < 0 or citation.char_end <= citation.char_start:
                errors.append(
                    f"invalid offsets {citation.char_start}-{citation.char_end} "
                    f"for chunk {citation.chunk_id}"
                )
            if not citation.doc_id:
                errors.append(f"missing doc_id for chunk {citation.chunk_id}")
        return errors

    def _has_conflict(self, passages: list[SanitizedPassage]) -> bool:
        """Heuristic conflict detection: opposing polarity terms in passages.

        This is a simple engineering heuristic, not a legal contradiction
        check. It looks for explicit negation pairs around the same entity.
        """

        positive_terms = {"is", "are", "may", "can", "shall", "must", "valid"}
        negative_terms = {
            "not",
            "never",
            "cannot",
            "may not",
            "shall not",
            "must not",
            "invalid",
            "void",
        }

        texts = [p.text.lower() for p in passages]
        has_positive = any(
            any(term in text for term in positive_terms) for text in texts
        )
        has_negative = any(
            any(term in text for term in negative_terms) for text in texts
        )
        return has_positive and has_negative

    def _finalize_answer(self, answer: str, query: str) -> str:
        """Append the synthetic disclaimer and notice to the drafted answer."""

        disclaimer = (
            " Research aid. Verify against the official record. "
            + SYNTHETIC_NOTICE
        )
        return answer + disclaimer

    def _passage_dict(self, s: SanitizedPassage) -> dict[str, Any]:
        return {
            "chunk_id": s.chunk_id,
            "document_id": s.document_id,
            "doc_id": s.doc_id,
            "ordinal": s.ordinal,
            "char_start": s.char_start,
            "char_end": s.char_end,
            "text": s.text,
            "score": s.score,
        }
