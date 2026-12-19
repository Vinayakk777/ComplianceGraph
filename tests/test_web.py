from __future__ import annotations

from fastapi.testclient import TestClient

import app.main as main_module
from app.ingest import ingest_manifest
from app.main import app

client = TestClient(app)


def fake_result() -> dict:
    return {
        "chunk_id": 1,
        "document_id": 1,
        "ordinal": 0,
        "char_start": 0,
        "char_end": 48,
        "text": "The arbitration clause survives termination.",
        "score": 0.9123,
        "doc_id": "lexg-001",
        "title": "Rao v. Meridian Arbitration LLP",
        "court": "LexGraph Synthetic Court",
        "neutral_citation": "[2024] LEXG 01",
        "decision_date": "2024-03-14",
        "source_url": "synthetic://lexg-001",
        "synthetic_notice": "SYNTHETIC — NOT A REAL JUDGMENT",
        "permission_status": "synthetic",
        "attribution_text": "Synthetic fixture.",
    }


def test_health_reports_database(clean_db) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["embedding_dim"] == 384


def test_document_pages_render_ingested_corpus(clean_db, fake_embedder) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    listing = client.get("/documents")
    assert listing.status_code == 200
    assert "Rao v. Meridian Arbitration LLP" in listing.text
    assert "SYNTHETIC — NOT A REAL JUDGMENT" in listing.text

    viewer = client.get("/documents/lexg-001")
    assert viewer.status_code == 200
    assert "Rao v. Meridian Arbitration LLP" in viewer.text
    assert "Research aid. Verify against the official record." in viewer.text
    assert "synthetic" in viewer.text

    missing = client.get("/documents/does-not-exist")
    assert missing.status_code == 404

    api = client.get("/api/documents")
    assert api.status_code == 200
    assert len(api.json()) == 8

    api_doc = client.get("/api/documents/lexg-001")
    assert api_doc.status_code == 200
    assert api_doc.json()["doc_id"] == "lexg-001"
    assert api_doc.json()["chunks"]


def test_search_page_highlights_terms(clean_db, monkeypatch) -> None:
    def fake_search(query: str, *, limit: int = 10):
        return [fake_result()]

    monkeypatch.setattr(main_module, "search_passages", fake_search)

    response = client.get("/search", params={"q": "arbitration termination"})
    assert response.status_code == 200
    assert "<mark>arbitration</mark>" in response.text
    assert "<mark>termination</mark>" in response.text
    assert "Open source passage" in response.text
    assert "/documents/lexg-001?chunk=1&amp;q=arbitration+termination" in response.text


def test_search_page_empty_and_no_results_states(clean_db, monkeypatch) -> None:
    empty = client.get("/")
    assert empty.status_code == 200
    assert "This corpus is synthetic" in empty.text

    def no_results(query: str, *, limit: int = 10):
        return []

    monkeypatch.setattr(main_module, "search_passages", no_results)
    response = client.get("/search", params={"q": "no such phrase"})
    assert response.status_code == 200
    assert "No passage matched" in response.text


def test_document_viewer_highlights_selected_passage(
    clean_db, fake_embedder
) -> None:
    ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)

    import os

    import psycopg

    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        row = conn.execute(
            """
            SELECT c.id, d.doc_id
            FROM chunks c JOIN documents d ON d.id = c.document_id
            WHERE d.doc_id = 'lexg-001'
            ORDER BY c.ordinal
            LIMIT 1
            """
        ).fetchone()

    chunk_id, doc_id = row
    response = client.get(
        f"/documents/{doc_id}", params={"chunk": chunk_id, "q": "arbitration"}
    )
    assert response.status_code == 200
    assert "passage-highlight" in response.text
    assert "characters" in response.text
