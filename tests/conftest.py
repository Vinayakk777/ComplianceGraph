from __future__ import annotations

import hashlib
import math
import os
import subprocess
import sys
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://lexgraph:lexgraph@localhost:5433/lexgraph_test",
)
# app.config reads DATABASE_URL at import time. conftest is imported before the
# test modules, so point the app at the test database here.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL


def _database_name() -> str:
    return TEST_DATABASE_URL.rsplit("/", 1)[-1].split("?", 1)[0]


def _admin_url() -> str:
    return TEST_DATABASE_URL.rsplit("/", 1)[0] + "/postgres"


@pytest.fixture(scope="session")
def test_database() -> None:
    """Create the test database and apply migrations once per session."""

    try:
        admin = psycopg.connect(_admin_url(), autocommit=True)
    except Exception as exc:  # noqa: BLE001 - environment boundary
        pytest.skip(f"PostgreSQL test database unavailable: {exc}")

    name = _database_name()
    try:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (name,)
        ).fetchone()
        if not exists:
            admin.execute(f'CREATE DATABASE "{name}"')
    finally:
        admin.close()

    env = os.environ.copy()
    env["DATABASE_URL"] = TEST_DATABASE_URL
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "migrate.py")],
        cwd=ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        pytest.fail(
            "test migrations failed:\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )


@pytest.fixture
def clean_db(test_database) -> None:
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE ingestion_runs, chunks, documents, sources, "
            "agent_steps, agent_runs, graphrag_community_summaries, "
            "graphrag_communities, graphrag_community_runs, "
            "graphrag_relationships, graphrag_entity_aliases, "
            "graphrag_entities, graphrag_chunk_extractions, "
            "graphrag_extraction_runs RESTART IDENTITY CASCADE"
        )


class FakeEmbedder:
    """Deterministic 384-dimension embedder for storage tests.

    It is intentionally not semantically meaningful. Real retrieval quality is
    checked separately with the pinned model in ``test_search.py``.
    """

    model_name = "test/fake"
    dimension = 384

    def _vector(self, text: str) -> list[float]:
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        raw = [(byte / 255.0) - 0.5 for byte in digest]
        values = [raw[index % len(raw)] for index in range(self.dimension)]
        norm = math.sqrt(sum(value * value for value in values)) or 1.0
        return [value / norm for value in values]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector("query:" + text)


@pytest.fixture
def fake_embedder() -> FakeEmbedder:
    return FakeEmbedder()
