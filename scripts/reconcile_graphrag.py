#!/usr/bin/env python3
"""Reconcile the GraphRAG entity projection with PostgreSQL.

This is separate from the citation-graph reconciler. It only touches
``:Entity`` / ``:Concept`` nodes and ``:RELATES_TO`` edges.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.graph import GraphClient
from app.graphrag.reconcile import reconcile_graphrag


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--auto-remediate",
        action="store_true",
        help="Project missing entities and relationships after reporting",
    )
    args = parser.parse_args()

    client = GraphClient()
    try:
        report = reconcile_graphrag(
            client, auto_remediate=args.auto_remediate
        )
    finally:
        client.close()

    payload = {
        "entities_in_postgres": report.entities_in_postgres,
        "relationships_in_postgres": report.relationships_in_postgres,
        "entities_in_neo4j": report.entities_in_neo4j,
        "relationships_in_neo4j": report.relationships_in_neo4j,
        "missing_entities": report.missing_entities,
        "orphaned_entities": report.orphaned_entities,
        "missing_relationships": report.missing_relationships,
        "orphaned_relationships": report.orphaned_relationships,
        "actions_taken": report.actions_taken,
        "errors": report.errors,
        "is_consistent": report.is_consistent,
        "resolution_ran": report.resolution_ran,
    }
    print(json.dumps(payload, indent=2, default=str))
    return 0 if report.is_consistent else 1


if __name__ == "__main__":
    raise SystemExit(main())
