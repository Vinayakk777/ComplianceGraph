from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_security_headers_present() -> None:
    """Security headers are applied to every response without a database."""

    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"


def test_synthetic_banner_present() -> None:
    """The synthetic notice renders on every page."""

    response = client.get("/")
    assert "SYNTHETIC — NOT A REAL JUDGMENT" in response.text
    assert 'role="banner"' in response.text


def test_empty_search_state() -> None:
    """An empty search shows the synthetic-corpus guidance, not an error."""

    response = client.get("/")
    assert "This corpus is synthetic" in response.text
    assert "Start with a question" in response.text
