#!/usr/bin/env python3
"""Apply SQL migrations in db/migrations in filename order."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db import connect

MIGRATIONS_DIR = ROOT / "db" / "migrations"


def checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                filename TEXT PRIMARY KEY,
                checksum TEXT NOT NULL,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        conn.commit()

        applied = {
            row["filename"]: row["checksum"]
            for row in conn.execute(
                "SELECT filename, checksum FROM schema_migrations"
            ).fetchall()
        }

        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            digest = checksum(path)
            if path.name in applied:
                if applied[path.name] != digest:
                    print(
                        f"ERROR: migration {path.name} changed after it was applied",
                        file=sys.stderr,
                    )
                    return 1
                continue

            statements = [
                statement.strip()
                for statement in path.read_text(encoding="utf-8").split(";")
                if statement.strip()
            ]
            with conn.transaction():
                for statement in statements:
                    conn.execute(statement)
                conn.execute(
                    """
                    INSERT INTO schema_migrations (filename, checksum)
                    VALUES (%s, %s)
                    """,
                    (path.name, digest),
                )
            print(f"applied {path.name}")

    print("migrations complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
