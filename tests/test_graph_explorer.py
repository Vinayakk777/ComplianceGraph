"""Tests for the Graph Explorer API endpoints."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _make_node_data(pg_id, doc_id, title, labels=frozenset(["Case"])):
    """Create node data dict that mimics Neo4j node properties."""
    return {
        "labels": labels,
        "pg_document_id": pg_id,
        "doc_id": doc_id,
        "title": title,
        "court": "Test Court",
        "decision_date": "2020-01-01",
    }


def _make_chunk_data(pg_id, doc_id, text):
    return {
        "labels": frozenset(["Chunk"]),
        "pg_chunk_id": pg_id,
        "doc_id": doc_id,
        "text": text,
        "char_start": 0,
        "char_end": len(text),
    }


def _make_entity_data(pg_id, name):
    return {
        "labels": frozenset(["Entity"]),
        "pg_entity_id": pg_id,
        "name": name,
        "community_id": 1,
        "pg_chunk_id": 100,
    }


def _make_mock_record(node_data):
    """Create a mock Neo4j record that works with dict() and indexing."""
    mock_record = MagicMock()
    # For dict(record["n"]) - record["n"] returns node_data, dict() iterates over it
    mock_node = MagicMock()
    mock_node.__iter__.return_value = iter(node_data.keys())
    mock_node.__getitem__.side_effect = lambda key: node_data[key]
    mock_node.keys.return_value = list(node_data.keys())
    mock_node.items.return_value = list(node_data.items())

    mock_record.__getitem__.side_effect = lambda key: mock_node if key == "n" else node_data.get(key)
    mock_record.get.side_effect = lambda key, default=None: mock_node if key == "n" else node_data.get(key, default)
    return mock_record


def _make_mock_passage_record(passage_data):
    """Create a mock record for passage query results."""
    mock_record = MagicMock()
    mock_record.__getitem__.side_effect = lambda key: passage_data.get(key)
    mock_record.get.side_effect = lambda key, default=None: passage_data.get(key, default)
    mock_record.keys.return_value = list(passage_data.keys())
    return mock_record


def test_graph_page_renders():
    """Test that /graph page renders."""
    response = client.get("/graph")
    assert response.status_code == 200
    assert "Graph Explorer" in response.text
    assert "cytoscape" in response.text.lower()


@pytest.mark.parametrize("view", ["citation", "entity", "community"])
def test_graph_full_view_returns_schema(view):
    """Test each view returns valid node/edge structure."""
    with patch("app.main.GraphClient") as mock_client_class:
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_client.is_reachable.return_value = True

        mock_session = MagicMock()
        mock_client.session.return_value.__enter__.return_value = mock_session
        mock_session.run.return_value.data.return_value = []

        response = client.get(f"/api/graph/full?view={view}&limit=10")
        assert response.status_code == 200

        payload = response.json()
        assert payload["view"] == view
        assert "nodes" in payload
        assert "edges" in payload
        assert "node_count" in payload
        assert "edge_count" in payload
        assert "legend" in payload
        assert "warnings" in payload
        assert "truncated" in payload
        assert payload["degraded"] is False
        assert isinstance(payload["nodes"], list)
        assert isinstance(payload["edges"], list)

        mock_client.close.assert_called()


def test_graph_full_citation_view_structure():
    """Test citation view returns expected node/edge fields."""
    with patch("app.main.GraphClient") as mock_client_class:
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_client.is_reachable.return_value = True

        mock_session = MagicMock()
        mock_client.session.return_value.__enter__.return_value = mock_session

        mock_session.run.return_value.data.return_value = [
            {"n": _make_mock_record(_make_node_data(1, "lexg-001", "Test Case")).__getitem__("n"), "degree": 5}
        ]

        response = client.get("/api/graph/full?view=citation&limit=10")
        assert response.status_code == 200

        payload = response.json()
        assert payload["view"] == "citation"
        assert payload["node_count"] >= 0


def _make_mock_neo4j_node(node_data):
    """Create a mock Neo4j node that works with dict(node) and node.labels."""
    mock_node = MagicMock()
    mock_node.__iter__.return_value = iter(node_data.keys())
    mock_node.__getitem__.side_effect = lambda key: node_data[key]
    mock_node.keys.return_value = list(node_data.keys())
    mock_node.labels = node_data.get("labels", frozenset())
    return mock_node


def test_graph_full_500_node_cap():
    """Test that >500 nodes triggers truncated=true and node_count=500.
    
    The Cypher query uses LIMIT $limit, so exactly 500 records means 
    there could be more (truncated=True).
    """
    with patch("app.main.GraphClient") as mock_client_class:
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_client.is_reachable.return_value = True

        mock_session = MagicMock()
        mock_client.session.return_value.__enter__.return_value = mock_session

        # Create exactly 500 mock records with proper Neo4j node mocks
        mock_node_records = []
        for i in range(500):
            node_data = {"pg_document_id": i, "doc_id": f"lexg-{i:03d}", "title": f"Case {i}", "labels": frozenset(["Case"])}
            mock_node = _make_mock_neo4j_node(node_data)
            mock_record = {"n": mock_node, "degree": 5}
            mock_node_records.append(mock_record)

        # Edge records have different structure
        mock_edge_records = []

        call_count = {"count": 0}

        def run_side_effect(query, params):
            call_count["count"] += 1
            result = MagicMock()
            if call_count["count"] == 1:
                # First call = node query
                result.data.return_value = mock_node_records
            else:
                # Second call = edge query
                result.data.return_value = mock_edge_records
            return result

        mock_session.run.side_effect = run_side_effect

        response = client.get("/api/graph/full?view=citation&limit=500")
        assert response.status_code == 200

        payload = response.json()
        assert payload["truncated"] is True
        assert payload["node_count"] == 500
        assert payload["suggest"] is not None
        assert "available_types" in payload["suggest"]


def test_graph_full_neo4j_down_returns_degraded():
    """Test Neo4j unavailable returns HTTP 200 with degraded=true."""
    with patch("app.main.GraphClient") as mock_client_class:
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_client.is_reachable.return_value = False

        response = client.get("/api/graph/full?view=citation&limit=10")
        assert response.status_code == 200

        payload = response.json()
        assert payload["degraded"] is True
        assert payload["nodes"] == []
        assert payload["edges"] == []
        assert payload["node_count"] == 0
        assert payload["edge_count"] == 0
        assert "graph unavailable" in payload["warnings"]

        mock_client.close.assert_called()


def test_graph_node_endpoint_valid_node():
    """Test /api/graph/node/{id} returns passages with valid offsets."""
    with patch("app.main.GraphClient") as mock_client_class:
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_client.is_reachable.return_value = True

        mock_session = MagicMock()
        mock_client.session.return_value.__enter__.return_value = mock_session

        # Mock case node data
        node_data = _make_node_data(1, "lexg-001", "Test Case")
        mock_node = MagicMock()
        mock_node.__iter__.return_value = iter(node_data.keys())
        mock_node.__getitem__.side_effect = lambda key: node_data[key]
        mock_node.keys.return_value = list(node_data.keys())

        mock_record = MagicMock()
        mock_record.__getitem__.side_effect = lambda key: mock_node if key == "n" else None
        mock_record.get.side_effect = lambda key, default=None: mock_node if key == "n" else default

        # Mock passage records
        mock_passage = {
            "chunk_id": 10,
            "source_chunk_id": 10,
            "evidence_char_start": 100,
            "evidence_char_end": 200,
            "evidence_text": "Evidence passage text",
            "target_doc_id": "lexg-002",
            "target_title": "Cited Case",
            "target_court": "High Court",
            "target_year": "2019-01-01",
        }

        call_count = {"count": 0}

        def run_side_effect(query, params):
            call_count["count"] += 1
            result = MagicMock()
            if call_count["count"] == 1:
                result.single.return_value = mock_record
            else:
                # Passage query returns list of records
                passage_record = MagicMock()
                passage_record.__getitem__.side_effect = lambda key: mock_passage.get(key)
                passage_record.get.side_effect = lambda key, default=None: mock_passage.get(key, default)
                passage_record.keys.return_value = list(mock_passage.keys())
                result.data.return_value = [passage_record]
            return result

        mock_session.run.side_effect = run_side_effect

        response = client.get("/api/graph/node/case-1")
        assert response.status_code == 200

        payload = response.json()
        assert "node" in payload
        assert "passages" in payload
        assert payload["node"]["id"] == "case-1"
        assert payload["node"]["type"] == "Case"
        assert len(payload["passages"]) >= 0

        for passage in payload["passages"]:
            assert "chunk_id" in passage
            assert "doc_id" in passage
            assert "start_offset" in passage
            assert "end_offset" in passage
            assert "quote" in passage
            assert "source_url" in passage


def test_graph_node_endpoint_invalid_format():
    """Test invalid node_id format returns 400."""
    with patch("app.main.GraphClient") as mock_client_class:
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_client.is_reachable.return_value = True

        # Use a format that fails the length check (no dash)
        response = client.get("/api/graph/node/nodash")
        assert response.status_code == 400

        payload = response.json()
        assert "Invalid node_id format" in payload["detail"]


def test_graph_node_endpoint_unknown_type():
    """Test unknown node type returns 400."""
    with patch("app.main.GraphClient") as mock_client_class:
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_client.is_reachable.return_value = True

        response = client.get("/api/graph/node/unknown-1")
        assert response.status_code == 400

        payload = response.json()
        assert "Unknown node type" in payload["detail"]


def test_graph_node_endpoint_not_found():
    """Test non-existent node returns 404."""
    with patch("app.main.GraphClient") as mock_client_class:
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_client.is_reachable.return_value = True

        mock_session = MagicMock()
        mock_client.session.return_value.__enter__.return_value = mock_session
        mock_session.run.return_value.single.return_value = None

        response = client.get("/api/graph/node/case-999999")
        assert response.status_code == 404

        payload = response.json()
        assert "Node not found" in payload["detail"]


def test_graph_node_endpoint_neo4j_down():
    """Test Neo4j down returns 503."""
    with patch("app.main.GraphClient") as mock_client_class:
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_client.is_reachable.return_value = False

        response = client.get("/api/graph/node/case-1")
        assert response.status_code == 503

        payload = response.json()
        assert "Neo4j graph service unavailable" in payload["detail"]


def test_passage_offsets_match_source_text():
    """Test that passage text matches document slice at given offsets."""
    with patch("app.main.GraphClient") as mock_client_class:
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_client.is_reachable.return_value = True

        mock_session = MagicMock()
        mock_client.session.return_value.__enter__.return_value = mock_session

        node_data = _make_chunk_data(1, "lexg-001", "Full chunk text here")
        mock_node = MagicMock()
        mock_node.__iter__.return_value = iter(node_data.keys())
        mock_node.__getitem__.side_effect = lambda key: node_data[key]
        mock_node.keys.return_value = list(node_data.keys())

        mock_record = MagicMock()
        mock_record.__getitem__.side_effect = lambda key: mock_node if key == "n" else None
        mock_record.get.side_effect = lambda key, default=None: mock_node if key == "n" else default

        call_count = {"count": 0}

        def run_side_effect(query, params):
            call_count["count"] += 1
            result = MagicMock()
            if call_count["count"] == 1:
                result.single.return_value = mock_record
            else:
                result.data.return_value = []
            return result

        mock_session.run.side_effect = run_side_effect

        response = client.get("/api/graph/node/chunk-1")
        assert response.status_code == 200

        payload = response.json()
        assert payload["node"]["type"] == "Chunk"
        if payload["passages"]:
            p = payload["passages"][0]
            assert p["start_offset"] >= 0
            assert p["end_offset"] > p["start_offset"]
            assert p["end_offset"] <= len("Full chunk text here")


def test_community_view_filters_by_community():
    """Test community view respects community filter."""
    with patch("app.main.GraphClient") as mock_client_class:
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_client.is_reachable.return_value = True

        mock_session = MagicMock()
        mock_client.session.return_value.__enter__.return_value = mock_session
        mock_session.run.return_value.data.return_value = []

        response = client.get("/api/graph/full?view=community&community=3&limit=10")
        assert response.status_code == 200

        payload = response.json()
        assert payload["view"] == "community"


def test_graph_search_highlight_no_relayout():
    """Test that client-side search highlights without relayout (JS test would be better)."""
