#!/usr/bin/env python3
"""Verify connectivity to the configured Neo4j Aura instance.

Loads the repository-local .env (if present), connects with the four NEO4J_*
variables, verifies driver connectivity, and runs RETURN 1 on the configured
database. Prints the URI and database name only; never prints credentials.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def main() -> int:
    load_env(ROOT / ".env")

    uri = os.getenv("NEO4J_URI", "").strip()
    username = os.getenv("NEO4J_USERNAME", "").strip()
    password = os.getenv("NEO4J_PASSWORD", "")
    database = os.getenv("NEO4J_DATABASE", "").strip()

    missing = [
        name
        for name, value in (
            ("NEO4J_URI", uri),
            ("NEO4J_USERNAME", username),
            ("NEO4J_PASSWORD", password),
            ("NEO4J_DATABASE", database),
        )
        if not value
    ]
    if missing:
        print(f"Aura FAIL: missing environment variables: {', '.join(missing)}")
        return 2
    if not (uri.startswith("neo4j+s://") or uri.startswith("neo4j+ssc://")):
        print(
            "Aura FAIL: NEO4J_URI must use the TLS scheme neo4j+s:// "
            f"(got {uri.split('://', 1)[0]}://)"
        )
        return 2

    try:
        from neo4j import GraphDatabase
    except Exception as exc:  # noqa: BLE001 - dependency boundary
        print(f"Aura FAIL: neo4j driver unavailable: {exc}")
        return 2

    timeout = float(os.getenv("NEO4J_CONNECT_TIMEOUT", "10"))
    driver = GraphDatabase.driver(
        uri,
        auth=(username, password),
        connection_timeout=timeout,
    )
    try:
        driver.verify_connectivity()
        with driver.session(database=database) as session:
            record = session.run("RETURN 1 AS ok").single()
            ok = record["ok"] if record is not None else None
        if ok != 1:
            print(f"Aura FAIL: RETURN 1 on db={database} returned {ok!r}")
            return 1
        print(f"Aura OK: {uri} db={database}")
        return 0
    except Exception as exc:  # noqa: BLE001 - connectivity boundary
        print(f"Aura FAIL: {type(exc).__name__}: {str(exc).splitlines()[0][:300]}")
        return 1
    finally:
        driver.close()


if __name__ == "__main__":
    raise SystemExit(main())
