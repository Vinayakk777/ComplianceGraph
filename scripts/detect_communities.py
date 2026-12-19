#!/usr/bin/env python3
"""Detect GraphRAG communities with a single-level Python Leiden partition.

The partition runs on canonical entities and resolved relationships stored in
PostgreSQL, so no Neo4j GDS plugin is required. It prints and persists the
actual community count, size distribution, modularity, and an explicit
trivial/non-trivial assessment. On this small synthetic corpus the expected
result may be a trivial structure; the script says so rather than calling the
run a success.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import GRAPHRAG_COMMUNITY_RANDOM_SEED
from app.graphrag.communities import detect_communities


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--graph-name",
        default="lexgraph-entities",
        help="Logical graph name recorded with the detection run",
    )
    parser.add_argument(
        "--random-seed",
        type=int,
        default=GRAPHRAG_COMMUNITY_RANDOM_SEED,
        help="Seed for reproducible Leiden partitions",
    )
    args = parser.parse_args()

    summary = detect_communities(
        graph_name=args.graph_name,
        random_seed=args.random_seed,
    )

    print(json.dumps(summary, indent=2, default=str))
    if summary["status"] not in {"measured"}:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
