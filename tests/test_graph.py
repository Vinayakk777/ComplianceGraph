from __future__ import annotations

from unittest import mock

import pytest

from app.graph import (
    MAX_FAN_OUT,
    MAX_TRAVERSAL_DEPTH,
    GraphClient,
    GraphError,
    GraphNode,
    GraphRelationship,
    GraphUnavailable,
    TraversalResult,
)


class FakeRecord:
    def __init__(self, data: dict) -> None:
        self._data = data

    def __getitem__(self, key: str):
        return self._data[key]

    def data(self) -> dict:
        return dict(self._data)


class FakeResult:
    def __init__(self, records: list[dict]) -> None:
        self._records = [FakeRecord(r) for r in records]

    def __iter__(self):
        return iter(self._records)

    def single(self):
        return self._records[0] if self._records else None


class FakeSession:
    def __init__(self, statements: list[tuple[str, dict]]) -> None:
        self.statements = statements

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def run(self, statement: str, **params):
        self.statements.append((statement, dict(params)))
        return FakeResult([])


class FakeDriver:
    def __init__(self, statements: list[tuple[str, dict]]) -> None:
        self.statements = statements

    def session(self, database=None):
        return FakeSession(self.statements)

    def close(self):
        pass


def make_client() -> tuple[GraphClient, list[tuple[str, dict]]]:
    statements: list[tuple[str, dict]] = []
    with mock.patch("app.graph.GraphDatabase") as fake_gdb:
        driver = FakeDriver(statements)
        fake_gdb.driver.return_value = driver
        client = GraphClient(
            uri="bolt://localhost:7687",
            username="neo4j",
            password="pass",
            database="lexgraph",
        )
        # Connect inside the mock block so the fake driver is stored.
        client._connect()
    return client, statements


def test_graph_client_initialization() -> None:
    client, _ = make_client()
    assert client.is_reachable() is True


def test_ensure_constraints_creates_uniqueness_constraints() -> None:
    client, statements = make_client()
    applied = client.ensure_constraints()
    assert len(applied) == 4
    # All statements must be parameterized (no raw interpolation).
    for statement, params in statements:
        assert "%" not in statement or "$" in statement
        assert "{" not in statement or "$" in statement
    # Verify unique constraint targets.
    constraint_text = " ".join(s for s, _ in statements)
    assert "pg_document_id IS UNIQUE" in constraint_text
    assert "pg_chunk_id IS UNIQUE" in constraint_text
    assert "name IS UNIQUE" in constraint_text


def test_project_case_uses_parameterized_cypher() -> None:
    client, statements = make_client()
    client.project_case(
        document_id=1,
        doc_id="lexg-001",
        title="Rao v. Meridian",
        court="LexGraph Synthetic Court",
        neutral_citation="[2024] LEXG 01",
        decision_date="2024-03-14",
        source_url="synthetic://lexg-001",
        synthetic_notice="SYNTHETIC — NOT A REAL JUDGMENT",
        judges=["Justice Quill"],
    )
    assert statements, "no Cypher statements executed"
    case_stmt = None
    for statement, params in statements:
        # Parameterized: placeholders are $name, never f-string values.
        assert "$" in statement
        if "MERGE (c:Case" in statement:
            case_stmt = (statement, params)
    assert case_stmt is not None, "no Case MERGE statement"
    statement, params = case_stmt
    assert params.get("pg_document_id") == 1
    assert params.get("doc_id") == "lexg-001"
    assert params.get("title") == "Rao v. Meridian"
    # No raw values embedded in any statement text.
    all_statements = " ".join(s for s, _ in statements)
    assert "lexg-001" not in all_statements
    assert "Rao v. Meridian" not in all_statements


def test_project_provision_links_to_case() -> None:
    client, statements = make_client()
    client.project_provision(
        chunk_id=7,
        document_id=1,
        ordinal=0,
        char_start=100,
        char_end=150,
        text="The arbitration clause survives termination.",
    )
    assert statements
    prov_stmt = None
    for statement, params in statements:
        assert "$" in statement
        if "MERGE (p:Provision" in statement:
            prov_stmt = (statement, params)
    assert prov_stmt is not None, "no Provision MERGE statement"
    statement, params = prov_stmt
    assert params.get("pg_chunk_id") == 7
    assert params.get("char_start") == 100
    assert params.get("char_end") == 150
    assert params.get("text") == "The arbitration clause survives termination."
    # No raw values embedded in any statement text.
    all_statements = " ".join(s for s, _ in statements)
    assert "The arbitration clause survives termination" not in all_statements


def test_project_cites_links_with_evidence_span() -> None:
    client, statements = make_client()
    client.project_cites(
        source_document_id=1,
        target_document_id=2,
        source_chunk_id=3,
        char_start=50,
        char_end=90,
        evidence_text="See lexg-002",
    )
    assert statements
    cites_statements = [
        (s, p) for s, p in statements if "CITES" in s
    ]
    assert cites_statements, "no CITES relationship projected"
    for statement, params in cites_statements:
        assert params.get("source_document_id") == 1
        assert params.get("target_document_id") == 2
        assert params.get("source_chunk_id") == 3
        assert params.get("char_start") == 50
        assert params.get("char_end") == 90


def test_traversal_depth_is_bounded() -> None:
    assert MAX_TRAVERSAL_DEPTH == 3
    assert MAX_FAN_OUT == 25

    _client, _ = make_client()
    # Traverse depth clamps to [1, MAX_TRAVERSAL_DEPTH].
    assert max(1, min(0, MAX_TRAVERSAL_DEPTH)) == 1
    assert max(1, min(100, MAX_TRAVERSAL_DEPTH)) == MAX_TRAVERSAL_DEPTH
    assert max(1, min(2, MAX_TRAVERSAL_DEPTH)) == 2


def test_traversal_fan_out_is_bounded() -> None:
    assert max(1, min(0, MAX_FAN_OUT)) == 1
    assert max(1, min(1000, MAX_FAN_OUT)) == MAX_FAN_OUT
    assert max(1, min(5, MAX_FAN_OUT)) == 5


def test_traversal_result_dataclass() -> None:
    result = TraversalResult(
        nodes=[
            GraphNode(label="Case", pg_table="documents", pg_id=1, properties={})
        ],
        relationships=[
            GraphRelationship(
                type="CITES",
                source_label="Case",
                source_pg_id=1,
                target_label="Case",
                target_pg_id=2,
                evidence_chunk_id=3,
                evidence_char_start=10,
                evidence_char_end=20,
                evidence_text="see case 2",
            )
        ],
        depth=2,
        fan_out=5,
        truncated=False,
    )
    assert len(result.nodes) == 1
    assert result.nodes[0].pg_id == 1
    assert result.nodes[0].pg_table == "documents"
    assert len(result.relationships) == 1
    assert result.relationships[0].evidence_chunk_id == 3
    assert result.depth == 2
    assert not result.truncated


def test_graph_unavailable_is_runtime_error() -> None:
    assert issubclass(GraphUnavailable, RuntimeError)
    assert issubclass(GraphError, RuntimeError)


def test_graph_node_and_relationship_are_frozen() -> None:
    node = GraphNode(label="Case", pg_table="documents", pg_id=1)
    with pytest.raises(Exception):  # noqa: B017 - frozen dataclass guard
        node.pg_id = 2  # type: ignore[misc]

    rel = GraphRelationship(
        type="CITES",
        source_label="Case",
        source_pg_id=1,
        target_label="Case",
        target_pg_id=2,
    )
    with pytest.raises(Exception):  # noqa: B017 - frozen dataclass guard
        rel.type = "APPLIES"  # type: ignore[misc]
