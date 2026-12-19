from __future__ import annotations

from unittest import mock

from app.graph import GraphClient, GraphNode, GraphRelationship, TraversalResult


class FakeNode:
    def __init__(self, labels, props) -> None:
        self._labels = labels
        self._props = dict(props)

    @property
    def labels(self):
        return self._labels

    def __getitem__(self, key):
        return self._props[key]

    def __iter__(self):
        return iter(self._props.items())


class FakeRel:
    def __init__(self, rel_type, props, start_node=None, end_node=None) -> None:
        self.type = rel_type
        self._props = dict(props)
        self.start_node = start_node
        self.end_node = end_node

    def __getitem__(self, key):
        return self._props[key]

    def __iter__(self):
        return iter(self._props.items())


class FakePath:
    def __init__(self, nodes, relationships) -> None:
        self.nodes = nodes
        self.relationships = relationships


class FakeResult:
    def __init__(self, records) -> None:
        self._records = records

    def __iter__(self):
        return iter(self._records)


class FakeSession:
    def __init__(self, records) -> None:
        self._records = records

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def run(self, statement, **params):
        return FakeResult(self._records)


class FakeDriver:
    def __init__(self, records) -> None:
        self._records = records

    def session(self, database=None):
        return FakeSession(self._records)

    def close(self):
        pass


def make_traverse_client(records):
    with mock.patch("app.graph.GraphDatabase") as fake_gdb:
        driver = FakeDriver(records)
        fake_gdb.driver.return_value = driver
        client = GraphClient(
            uri="bolt://localhost:7687",
            username="neo4j",
            password="pass",
            database="lexgraph",
        )
        client._connect()
    return client


def test_traverse_returns_evidence_traced_nodes() -> None:
    start_node = FakeNode(["Case"], {
        "pg_document_id": 1,
        "pg_table": "documents",
        "doc_id": "lexg-001",
        "title": "Rao v. Meridian",
    })
    target_node = FakeNode(["Case"], {
        "pg_document_id": 2,
        "pg_table": "documents",
        "doc_id": "lexg-002",
        "title": "Kestrel v. Ardent",
    })
    rel = FakeRel(
        "CITES",
        {
            "source_chunk_id": 5,
            "evidence_char_start": 100,
            "evidence_char_end": 140,
            "evidence_text": "See lexg-002",
        },
        start_node=start_node,
        end_node=target_node,
    )
    path = FakePath([start_node, target_node], [rel])
    records = [{"path": path}, {"path": path}]

    client = make_traverse_client(records)
    result = client.traverse_from_case(1, depth=2, fan_out=10)

    assert len(result.nodes) == 2
    by_id = {node.pg_id: node for node in result.nodes}
    assert by_id[2].pg_table == "documents"
    assert by_id[1].properties["doc_id"] == "lexg-001"
    assert len(result.relationships) == 1
    edge = result.relationships[0]
    assert edge.type == "CITES"
    assert edge.source_label == "Case"
    assert edge.source_pg_id == 1
    assert edge.target_label == "Case"
    assert edge.target_pg_id == 2
    assert edge.evidence_chunk_id == 5
    assert edge.evidence_char_start == 100
    assert edge.evidence_char_end == 140
    assert edge.evidence_text == "See lexg-002"


def test_traverse_clamps_depth() -> None:
    client = make_traverse_client([])
    result = client.traverse_from_case(1, depth=100, fan_out=10)
    assert result.depth == 3  # clamped to MAX_TRAVERSAL_DEPTH


def test_traverse_clamps_fan_out() -> None:
    client = make_traverse_client([])
    result = client.traverse_from_case(1, depth=2, fan_out=1000)
    assert result.fan_out == 25  # clamped to MAX_FAN_OUT


def test_traverse_empty_result() -> None:
    client = make_traverse_client([])
    result = client.traverse_from_case(1)
    assert result.nodes == []
    assert result.relationships == []
    assert result.depth == 3
    assert result.fan_out == 25
    assert not result.truncated


def test_traversal_result_traceability() -> None:
    result = TraversalResult(
        nodes=[
            GraphNode(label="Case", pg_table="documents", pg_id=1, properties={"doc_id": "lexg-001"})
        ],
        relationships=[
            GraphRelationship(
                type="INTERPRETS",
                source_label="Case",
                source_pg_id=1,
                target_label="Provision",
                target_pg_id=7,
                evidence_chunk_id=7,
                evidence_char_start=200,
                evidence_char_end=250,
                evidence_text="provision text",
            )
        ],
        depth=1,
        fan_out=5,
        truncated=False,
    )
    # Every relationship carries evidence span to trace back to passage.
    for edge in result.relationships:
        assert edge.evidence_chunk_id is not None
        assert edge.evidence_char_start is not None
        assert edge.evidence_char_end is not None
        assert edge.evidence_char_end > edge.evidence_char_start
    # Every node carries PostgreSQL table + id.
    for node in result.nodes:
        assert node.pg_table
        assert node.pg_id >= 0
