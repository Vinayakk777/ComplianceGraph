from __future__ import annotations

from app.agent_tools import (
    TOOL_NAMES,
    TOOL_SPECS,
    ToolContext,
    ToolResult,
    execute_tool,
)
from app.ingest import ingest_manifest
from app.search import fulltext_search


class FakeUnreachableGraph:
    def is_reachable(self) -> bool:
        return False

    def close(self) -> None:
        pass


def test_tool_specs_are_consistent() -> None:
    names = {spec["function"]["name"] for spec in TOOL_SPECS}
    assert names == TOOL_NAMES == {
        "vector_search",
        "fulltext_search",
        "graph_traverse",
        "citation_lookup",
        "global_search",
    }
    for spec in TOOL_SPECS:
        function = spec["function"]
        assert function["description"]
        assert function["parameters"]["type"] == "object"
        assert function["parameters"]["required"]


def test_fulltext_search_returns_expected_passage(clean_db, fake_embedder) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    rows = fulltext_search("patent illegality", limit=5)
    assert rows
    assert any(row["doc_id"] == "lexg-002" for row in rows)


def test_citation_lookup_by_neutral_citation(clean_db, fake_embedder) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    result = execute_tool(
        "citation_lookup", {"citation_string": "[2024] LEXG 04"}
    )
    assert result.status == "ok"
    assert result.details["documents"][0]["doc_id"] == "lexg-004"
    assert result.results
    assert all(item["doc_id"] == "lexg-004" for item in result.results)


def test_citation_lookup_by_case_number_title_and_doc_id(
    clean_db, fake_embedder
) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    for value, expected in [
        ("SYC/ARB/03/2024", "lexg-003"),
        ("Kestrel Logistics v. Ardent Metals", "lexg-002"),
        ("Kestrel Logistics v. Ardent Metals.", "lexg-002"),
        ("lexg-008", "lexg-008"),
    ]:
        result = execute_tool(
            "citation_lookup", {"citation_string": value}
        )
        assert result.status == "ok", value
        assert result.details["documents"][0]["doc_id"] == expected


def test_citation_lookup_reports_missing(clean_db, fake_embedder) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    result = execute_tool(
        "citation_lookup", {"citation_string": "[2024] LEXG 99"}
    )
    assert result.status == "empty"
    assert result.results == []


def test_graph_traverse_falls_back_to_postgres_citations(
    clean_db, fake_embedder
) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    ctx = ToolContext(graph_client=FakeUnreachableGraph())
    try:
        result = execute_tool(
            "graph_traverse", {"doc_id": "lexg-001", "depth": 1}, ctx=ctx
        )
    finally:
        ctx.close()

    assert result.status == "ok"
    assert result.details["backend"] == "postgres_citation_index"
    assert result.details["fallback_reason"] == "neo4j_unreachable"
    edges = {
        (edge["type"], edge["source_doc_id"], edge["target_doc_id"])
        for edge in result.details["relationships"]
    }
    assert ("CITES", "lexg-001", "lexg-002") in edges
    assert ("CITED_BY", "lexg-002", "lexg-001") in edges
    assert any(item["doc_id"] == "lexg-002" for item in result.results)


def test_graph_traverse_missing_doc_is_empty(clean_db, fake_embedder) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    result = execute_tool(
        "graph_traverse", {"doc_id": "does-not-exist", "depth": 1}
    )
    assert result.status == "empty"
    assert "no document" in result.summary


def test_vector_search_uses_shared_embedder(clean_db, fake_embedder) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    ctx = ToolContext(embedder=fake_embedder)
    try:
        result = execute_tool(
            "vector_search", {"query": "arbitration", "limit": 3}, ctx=ctx
        )
    finally:
        ctx.close()
    assert result.status == "ok"
    assert len(result.results) == 3
    assert all(item["source_tool"] == "vector_search" for item in result.results)


def test_metadata_only_observation_strips_nested_passage_text() -> None:
    result = ToolResult(
        tool="graph_traverse",
        arguments={"doc_id": "lexg-001"},
        status="ok",
        summary="fixture",
        details={
            "relationships": [
                {
                    "type": "CITES",
                    "source_doc_id": "lexg-001",
                    "target_doc_id": "lexg-002",
                    "evidence_text": "corpus passage text",
                }
            ]
        },
    )
    observation = result.as_observation(include_text=False)
    relationship = observation["details"]["relationships"][0]
    assert "evidence_text" not in relationship
    assert relationship["source_doc_id"] == "lexg-001"
    assert result.as_trace()["details"]["relationships"][0]["evidence_text"]


def test_observation_can_omit_passage_text(clean_db, fake_embedder) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    result = execute_tool(
        "citation_lookup", {"citation_string": "[2024] LEXG 01"}
    )
    assert result.status == "ok"
    observation = result.as_observation(include_text=False)
    assert observation["results"]
    assert all("text" not in item for item in observation["results"])
    assert all(item["text_omitted"] is True for item in observation["results"])
    assert result.as_trace()["results"][0]["text"]


def test_invalid_and_unknown_tool_calls_are_observed_not_raised(clean_db) -> None:
    unknown = execute_tool("not_a_tool", {"query": "x"})
    assert unknown.status == "error"
    assert unknown.error == "unknown_tool"

    empty = execute_tool("vector_search", {"query": "   "})
    assert empty.status == "error"
    assert "must not be empty" in empty.error

    bad_limit = execute_tool(
        "fulltext_search", {"query": "arbitration", "limit": 100}
    )
    assert bad_limit.status == "error"
    assert "between 1 and 10" in bad_limit.error
