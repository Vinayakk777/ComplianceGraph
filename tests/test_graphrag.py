from __future__ import annotations

from contextlib import contextmanager
from typing import Any

import pytest
from pydantic import ValidationError

from app.agent_tools import ToolContext, execute_tool
from app.db import connect
from app.graphrag.communities import _build_graph, _trivial_note, detect_communities
from app.graphrag.extraction import (
    HeuristicExtractor,
    extract_corpus,
    provenance_from_payload,
)
from app.graphrag.global_search import search_community_summaries
from app.graphrag.reconcile import reconcile_graphrag
from app.graphrag.resolution import resolve_entities
from app.graphrag.schemas import (
    ExtractedEntity,
    ExtractedRelationship,
    ExtractionPayload,
    _name_key,
)
from app.graphrag.summarize import (
    summarize_communities,
    validate_summary_citations,
)
from app.ingest import ingest_manifest


def _seed_corpus(fake_embedder) -> dict[str, Any]:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []
    return stats


def _vector_literal(values: list[float]) -> str:
    return "[" + ",".join(f"{value:.8f}" for value in values) + "]"


def test_provenance_offsets_exactly_slice_the_chunk() -> None:
    text = "The tribunal applied the patent illegality standard to the award."
    payload = ExtractionPayload(
        entities=[
            ExtractedEntity(
                name="tribunal", type="arbitrator", evidence="tribunal"
            ),
            ExtractedEntity(
                name="patent illegality",
                type="legal_concept",
                evidence="patent illegality",
            ),
        ],
        relationships=[
            ExtractedRelationship(
                source="tribunal",
                target="patent illegality",
                type="APPLIES_CONCEPT",
                evidence="applied the patent illegality standard",
            )
        ],
    )

    result = provenance_from_payload(payload, text)

    assert len(result.entities) == 2
    assert len(result.relationships) == 1
    for entity in result.entities:
        assert text[entity.char_start : entity.char_end] == entity.evidence_text
    relationship = result.relationships[0]
    assert (
        text[relationship.char_start : relationship.char_end]
        == relationship.evidence_text
    )


def test_unlocatable_entity_is_dropped_instead_of_inventing_offsets() -> None:
    text = "The tribunal considered the award."
    payload = ExtractionPayload(
        entities=[
            ExtractedEntity(
                name="invented authority",
                type="legal_concept",
                evidence="this text is not in the passage",
            )
        ],
        relationships=[],
    )

    result = provenance_from_payload(payload, text)

    assert result.entities == []
    assert result.errors
    assert "not found" in result.errors[0]


def test_heuristic_extractor_finds_known_terms_and_co_occurrence() -> None:
    payload = HeuristicExtractor().extract(
        "The tribunal considered patent illegality and public policy in the award."
    )
    names = {entity.name for entity in payload.entities}
    assert {"tribunal", "patent illegality", "public policy"} <= names
    assert any(
        relationship.type == "CO_OCCURS_WITH"
        for relationship in payload.relationships
    )


def test_extraction_persists_provenance_and_is_idempotent(
    clean_db, fake_embedder
) -> None:
    _seed_corpus(fake_embedder)
    conn = connect()
    try:
        first = extract_corpus(
            conn=conn,
            extractor=HeuristicExtractor(),
            manifest_path="corpus/manifest.csv",
            resolve=False,
        )
        assert first["chunks_seen"] == 17
        assert first["chunks_extracted"] == 17
        assert first["llm_used"] is False
        assert first["entities_created"] > 0
        assert first["relationships_created"] > 0

        entity_count = int(
            conn.execute("SELECT count(*) AS c FROM graphrag_entities").fetchone()[
                "c"
            ]
        )
        relationship_count = int(
            conn.execute(
                "SELECT count(*) AS c FROM graphrag_relationships"
            ).fetchone()["c"]
        )
        assert entity_count == first["entities_created"]
        assert relationship_count == first["relationships_created"]

        rows = conn.execute(
            """
            SELECT e.char_start, e.char_end, e.evidence_text,
                   e.document_char_start, e.document_char_end,
                   c.char_start AS chunk_offset, c.text
            FROM graphrag_entities e
            JOIN chunks c ON c.id = e.chunk_id
            """
        ).fetchall()
        assert rows
        for row in rows:
            assert (
                row["text"][row["char_start"] : row["char_end"]]
                == row["evidence_text"]
            )
            assert row["document_char_start"] == row["chunk_offset"] + row["char_start"]
            assert row["document_char_end"] == row["chunk_offset"] + row["char_end"]

        second = extract_corpus(
            conn=conn,
            extractor=HeuristicExtractor(),
            manifest_path="corpus/manifest.csv",
            resolve=False,
        )
        assert second["chunks_skipped"] == 17
        assert second["chunks_extracted"] == 0
        assert second["entities_created"] == 0
        assert (
            int(
                conn.execute(
                    "SELECT count(*) AS c FROM graphrag_entities"
                ).fetchone()["c"]
            )
            == entity_count
        )
    finally:
        conn.close()


def test_resolution_merges_normalized_aliases_and_keeps_offsets(
    clean_db, fake_embedder
) -> None:
    _seed_corpus(fake_embedder)
    conn = connect()
    try:
        chunk = conn.execute(
            """
            SELECT c.id, c.document_id, d.doc_id, c.char_start, c.text
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            ORDER BY c.id
            LIMIT 1
            """
        ).fetchone()
        text = str(chunk["text"])
        mentions = [
            ("A. Rao", "party", "A. Rao"),
            ("RAO", "party", "RAO"),
            ("Meridian Arbitration LLP", "party", "Meridian Arbitration LLP"),
        ]
        inserted: dict[str, int] = {}
        for name, entity_type, evidence in mentions:
            start = text.find(evidence)
            assert start >= 0
            row = conn.execute(
                """
                INSERT INTO graphrag_entities (
                    entity_key, name, entity_type, doc_id, document_id,
                    chunk_id, char_start, char_end, document_char_start,
                    document_char_end, evidence_text, extraction_method,
                    llm_used
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'heuristic', false)
                RETURNING id
                """,
                (
                    _name_key(name),
                    name,
                    entity_type,
                    chunk["doc_id"],
                    int(chunk["document_id"]),
                    int(chunk["id"]),
                    start,
                    start + len(evidence),
                    int(chunk["char_start"]) + start,
                    int(chunk["char_start"]) + start + len(evidence),
                    evidence,
                ),
            ).fetchone()
            inserted[name] = int(row["id"])
        conn.commit()

        stats = resolve_entities(conn=conn, use_llm=False)

        assert stats["entities_seen"] == 3
        assert stats["canonical_entities"] == 2
        assert stats["normalized_merges"] == 1
        assert stats["llm_used"] is False

        rows = conn.execute(
            """
            SELECT a.alias_name, a.match_type, a.canonical_entity_id,
                   e.chunk_id, e.char_start, e.char_end
            FROM graphrag_entity_aliases a
            JOIN graphrag_entities e ON e.id = a.alias_entity_id
            ORDER BY a.alias_name
            """
        ).fetchall()
        assert len(rows) == 3
        assert {row["alias_name"] for row in rows} == {
            "A. Rao",
            "RAO",
            "Meridian Arbitration LLP",
        }
        rao_alias = next(row for row in rows if row["alias_name"] == "RAO")
        assert rao_alias["match_type"] == "normalized"
        assert rao_alias["canonical_entity_id"] == inserted["A. Rao"]
        assert rao_alias["chunk_id"] == int(chunk["id"])
        assert rao_alias["char_start"] == text.find("RAO")
    finally:
        conn.close()


def test_global_search_returns_exact_source_passages(
    clean_db, fake_embedder
) -> None:
    _seed_corpus(fake_embedder)
    conn = connect()
    try:
        chunk = conn.execute(
            """
            SELECT c.id, c.document_id, c.ordinal, c.char_start, c.char_end,
                   c.text, d.doc_id
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            ORDER BY c.id
            LIMIT 1
            """
        ).fetchone()
        summary_text = (
            "Recurring challenges concern tribunal jurisdiction and public "
            f"policy [chunk:{int(chunk['id'])}]."
        )
        run = conn.execute(
            """
            INSERT INTO graphrag_community_runs (
                algorithm, graph_name, community_count, modularity,
                singleton_count, largest_community_size, size_distribution,
                trivial, note
            )
            VALUES ('leidenalg.leiden', 'test-graph', 1, 0.1, 0, 1, '{}'::jsonb, false, 'test')
            RETURNING id
            """
        ).fetchone()
        run_id = int(run["id"])
        conn.execute(
            """
            INSERT INTO graphrag_community_summaries (
                detection_run_id, community_id, status, summary, reason,
                member_count, member_entity_ids, source_chunk_ids,
                source_doc_ids, citations, llm_used, model, summary_embedding
            )
            VALUES (
                %s, 0, 'summarized_llm', %s, NULL, 2, ARRAY[1, 2],
                ARRAY[%s]::bigint[], ARRAY[%s]::text[], '[]'::jsonb,
                true, 'test-model', %s::vector
            )
            """,
            (
                run_id,
                summary_text,
                int(chunk["id"]),
                str(chunk["doc_id"]),
                _vector_literal(fake_embedder.embed_passages([summary_text])[0]),
            ),
        )
        conn.commit()

        result = search_community_summaries(
            "What themes connect jurisdiction and public policy?",
            conn=conn,
            embedder=fake_embedder,
            limit=1,
        )
        assert result["status"] == "ok"
        assert len(result["summaries"]) == 1
        assert len(result["passages"]) == 1
        passage = result["passages"][0]
        assert passage["chunk_id"] == int(chunk["id"])
        assert passage["doc_id"] == str(chunk["doc_id"])
        assert passage["char_start"] == int(chunk["char_start"])
        assert passage["char_end"] == int(chunk["char_end"])

        ctx = ToolContext(conn=conn, embedder=fake_embedder)
        try:
            tool_result = execute_tool(
                "global_search",
                {"query": "What themes connect jurisdiction?", "limit": 3},
                ctx=ctx,
            )
        finally:
            ctx.close()
        assert tool_result.status == "ok"
        assert tool_result.results
        assert tool_result.results[0]["source_tool"] == "global_search"
        assert tool_result.details["backend"] == "postgres_community_summaries"
    finally:
        conn.close()


class _FailingSummarizer:
    name = "failing"
    model = None
    llm_used = True

    def summarize(self, **kwargs):
        raise AssertionError("singleton communities must not be summarized")

    def close(self) -> None:
        pass


def test_singleton_communities_are_recorded_as_too_small(
    clean_db, fake_embedder
) -> None:
    _seed_corpus(fake_embedder)
    conn = connect()
    try:
        run = conn.execute(
            """
            INSERT INTO graphrag_community_runs (
                algorithm, graph_name, community_count, modularity,
                singleton_count, largest_community_size, size_distribution,
                trivial, note
            )
            VALUES ('leidenalg.leiden', 'test-graph', 1, NULL, 1, 1, '{"0": 1}', true, 'test')
            RETURNING id
            """
        ).fetchone()
        run_id = int(run["id"])
        conn.execute(
            """
            INSERT INTO graphrag_communities (
                detection_run_id, community_id, member_count,
                member_entity_ids, sample_entity_names
            )
            VALUES (%s, 0, 1, ARRAY[999]::bigint[], ARRAY['only']::text[])
            """,
            (run_id,),
        )
        conn.commit()

        stats = summarize_communities(
            conn=conn,
            detection_run_id=run_id,
            summarizer=_FailingSummarizer(),
            embedder=fake_embedder,
            min_size=2,
        )
        assert stats["too_small_to_summarize"] == 1
        assert stats["summarized_llm"] == 0
        row = conn.execute(
            """
            SELECT status, summary, reason
            FROM graphrag_community_summaries
            WHERE detection_run_id = %s AND community_id = 0
            """,
            (run_id,),
        ).fetchone()
        assert row["status"] == "too_small_to_summarize"
        assert row["summary"] == ""
        assert "minimum" in row["reason"]
    finally:
        conn.close()


def test_summary_citation_validation() -> None:
    assert validate_summary_citations("Theme [chunk:1].", {1}) == (True, [])
    valid, errors = validate_summary_citations("Theme [chunk:2].", {1})
    assert valid is False
    assert errors


def test_community_graph_is_unweighted_and_collapses_parallel_edges() -> None:
    canonical = [(1, "Alpha"), (2, "Beta"), (3, "Gamma")]
    edges = [
        (1, 2, "RELATED_TO", 3),
        (2, 1, "CITES", 1),
        (2, 2, "RELATED_TO", 1),
        (2, 3, "RELATED_TO", 1),
    ]

    graph, edge_count = _build_graph(canonical, edges)

    assert graph.vcount() == 3
    assert graph.is_directed() is False
    assert graph.is_simple() is True
    assert edge_count == 2
    assert sorted(graph.get_edgelist()) == [(0, 1), (1, 2)]
    assert "weight" not in graph.es.attributes()


def test_python_leiden_is_deterministic_and_persists_single_level_partition(
    clean_db, fake_embedder
) -> None:
    _seed_corpus(fake_embedder)
    conn = connect()
    try:
        extract_corpus(
            conn=conn,
            extractor=HeuristicExtractor(),
            manifest_path="corpus/manifest.csv",
            resolve=True,
        )

        first = detect_communities(conn=conn, random_seed=42)

        assert first["status"] == "measured"
        assert first["algorithm"] == "leidenalg.leiden"
        assert first["levels"] == 1
        assert first["hierarchy"] == "single-level"
        assert first["weighting"] == "unweighted"
        assert first["node_count"] > 0
        assert first["community_count"] >= 1
        assert first["detection_run_id"] is not None
        run_row = conn.execute(
            "SELECT algorithm FROM graphrag_community_runs WHERE id = %s",
            (first["detection_run_id"],),
        ).fetchone()
        assert run_row["algorithm"] == "leidenalg.leiden"
        assigned_count = int(
            conn.execute(
                """
                SELECT count(*) AS c FROM graphrag_entities
                WHERE community_id IS NOT NULL
                """
            ).fetchone()["c"]
        )
        assert assigned_count > 0

        second = detect_communities(conn=conn, random_seed=42)
        assert second["status"] == "measured"
        assert second["community_count"] == first["community_count"]
        assert second["size_distribution"] == first["size_distribution"]
        assert second["modularity"] == first["modularity"]

        def memberships(run_id: int) -> list[list[int]]:
            rows = conn.execute(
                """
                SELECT member_entity_ids
                FROM graphrag_communities
                WHERE detection_run_id = %s
                ORDER BY community_id
                """,
                (run_id,),
            ).fetchall()
            return [sorted(int(v) for v in row["member_entity_ids"]) for row in rows]

        assert memberships(int(first["detection_run_id"])) == memberships(
            int(second["detection_run_id"])
        )
    finally:
        conn.close()


class _EmptyNeo4jResult:
    def __iter__(self):
        return iter(())

    def single(self):
        return None


class _FakeNeo4jSession:
    def run(self, *_args, **_kwargs):
        return _EmptyNeo4jResult()


class _RecordingGraphClient:
    def __init__(self) -> None:
        self.entities: list[dict[str, Any]] = []
        self.relationships: list[dict[str, Any]] = []
        self.constraints_created = False

    def is_reachable(self) -> bool:
        return True

    @contextmanager
    def session(self):
        yield _FakeNeo4jSession()

    def ensure_graphrag_constraints(self) -> list[str]:
        self.constraints_created = True
        return []

    def project_graphrag_entity(self, **kwargs) -> None:
        self.entities.append(kwargs)

    def project_graphrag_relationship(self, **kwargs) -> None:
        self.relationships.append(kwargs)

    def close(self) -> None:
        pass


def test_reconcile_projects_community_id_as_node_property(
    clean_db, fake_embedder
) -> None:
    _seed_corpus(fake_embedder)
    conn = connect()
    try:
        extract_corpus(
            conn=conn,
            extractor=HeuristicExtractor(),
            manifest_path="corpus/manifest.csv",
            resolve=True,
        )
        detect_communities(conn=conn, random_seed=42)

        expected = {
            int(row["id"]): row["community_id"]
            for row in conn.execute(
                """
                SELECT id, community_id
                FROM graphrag_entities
                WHERE COALESCE(canonical_entity_id, id) = id
                """
            ).fetchall()
        }

        client = _RecordingGraphClient()
        report = reconcile_graphrag(client, conn=conn, auto_remediate=True)

        assert report.errors == []
        assert client.constraints_created is True
        assert client.entities
        projected = {call["entity_id"]: call for call in client.entities}
        assert set(projected) == set(expected)
        for entity_id, community_id in expected.items():
            assert projected[entity_id]["community_id"] == community_id
            assert projected[entity_id]["community_id"] is not None
    finally:
        conn.close()


def test_extraction_uses_cheaper_model_and_summaries_keep_strong_model() -> None:
    from app.config import GRAPHRAG_EXTRACTION_MODEL, GROQ_MODEL
    from app.graphrag.extraction import GroqExtractor
    from app.graphrag.summarize import GroqSummarizer

    extractor = GroqExtractor(api_key="test-key")
    summarizer = GroqSummarizer(api_key="test-key")
    try:
        assert extractor.model == GRAPHRAG_EXTRACTION_MODEL
        assert summarizer.model == GROQ_MODEL
    finally:
        extractor.close()
        summarizer.close()


def test_extraction_max_docs_caps_documents_and_resolution(
    clean_db, fake_embedder
) -> None:
    _seed_corpus(fake_embedder)
    conn = connect()
    try:
        stats = extract_corpus(
            conn=conn,
            extractor=HeuristicExtractor(),
            manifest_path="corpus/manifest.csv",
            resolve=True,
            max_docs=2,
        )

        selected = sorted(
            str(row["doc_id"])
            for row in conn.execute(
                "SELECT doc_id FROM documents ORDER BY doc_id LIMIT 2"
            ).fetchall()
        )
        expected_chunks = int(
            conn.execute(
                """
                SELECT count(*) AS c
                FROM chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE d.doc_id = ANY(%s)
                """,
                (selected,),
            ).fetchone()["c"]
        )

        assert stats["errors"] == []
        assert stats["max_docs"] == 2
        assert stats["documents_seen"] == 2
        assert stats["chunks_seen"] == expected_chunks
        assert stats["chunks_extracted"] == expected_chunks
        assert stats["resolution"]["scoped_documents"] == 2
        docs_with_entities = {
            str(row["doc_id"])
            for row in conn.execute(
                "SELECT DISTINCT doc_id FROM graphrag_entities"
            ).fetchall()
        }
        assert docs_with_entities
        assert docs_with_entities <= set(selected)
    finally:
        conn.close()


def test_summary_limit_offset_and_over_cap_reporting(
    clean_db, fake_embedder
) -> None:
    _seed_corpus(fake_embedder)
    conn = connect()
    try:
        run = conn.execute(
            """
            INSERT INTO graphrag_community_runs (
                algorithm, graph_name, community_count, modularity,
                singleton_count, largest_community_size, size_distribution,
                trivial, note
            )
            VALUES (
                'leidenalg.leiden', 'test-graph', 3, NULL, 3, 1,
                '{"0": 1, "1": 1, "2": 1}', true, 'test'
            )
            RETURNING id
            """
        ).fetchone()
        run_id = int(run["id"])
        for community_id in range(3):
            conn.execute(
                """
                INSERT INTO graphrag_communities (
                    detection_run_id, community_id, member_count,
                    member_entity_ids, sample_entity_names
                )
                VALUES (%s, %s, 1, ARRAY[%s]::bigint[], ARRAY['only']::text[])
                """,
                (run_id, community_id, 900 + community_id),
            )
        conn.commit()

        first = summarize_communities(
            conn=conn,
            detection_run_id=run_id,
            summarizer=_FailingSummarizer(),
            embedder=fake_embedder,
            min_size=2,
            limit=1,
            offset=0,
        )
        assert first["communities_total"] == 3
        assert first["communities_seen"] == 1
        assert first["communities_over_cap"] == 2
        assert first["communities_skipped_outside_window"] == 2
        assert first["summary_limit"] == 1

        second = summarize_communities(
            conn=conn,
            detection_run_id=run_id,
            summarizer=_FailingSummarizer(),
            embedder=fake_embedder,
            min_size=2,
            limit=1,
            offset=1,
        )
        assert second["communities_seen"] == 1
        assert second["communities_over_cap"] == 1
        assert second["summary_offset"] == 1
        assert second["skipped_existing"] == 0
    finally:
        conn.close()


def test_trivial_community_note_is_explicit() -> None:
    trivial, note = _trivial_note(
        community_count=1,
        node_count=10,
        singleton_count=0,
        largest_size=10,
    )
    assert trivial is True
    assert "TRIVIAL STRUCTURE" in note


def test_unknown_entity_type_is_rejected_by_schema() -> None:
    with pytest.raises(ValidationError):
        ExtractedEntity(name="chunking", type="not_a_type")  # type: ignore[arg-type]
