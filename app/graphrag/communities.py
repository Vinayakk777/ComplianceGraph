from __future__ import annotations

import json
import math
import re
from collections import Counter
from typing import Any

import igraph as ig
import leidenalg

from app.config import GRAPHRAG_COMMUNITY_RANDOM_SEED
from app.db import connect

# Algorithm identifier persisted in graphrag_community_runs. This is a
# single-level leidenalg partition, not a Neo4j GDS hierarchical Leiden run.
ALGORITHM = "leidenalg.leiden"
GRAPH_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")


def _validate_graph_name(graph_name: str) -> str:
    if not GRAPH_NAME_RE.match(graph_name):
        raise ValueError(
            "graph_name must start with a letter and contain only letters, "
            "digits, underscores, or hyphens"
        )
    return graph_name


def _load_canonical_entities(conn) -> list[tuple[int, str]]:
    """Return ``(entity_id, name)`` for canonical entities, ordered by id."""

    rows = conn.execute(
        """
        SELECT e.id, e.name
        FROM graphrag_entities e
        WHERE COALESCE(e.canonical_entity_id, e.id) = e.id
        ORDER BY e.id
        """
    ).fetchall()
    return [(int(row["id"]), str(row["name"])) for row in rows]


def _load_resolved_edges(conn) -> list[tuple[int, int, str, int]]:
    """Aggregate resolved relationships onto canonical entity ids.

    Each row is ``(source_canonical_id, target_canonical_id, type, mentions)``.
    The existing GDS projection used no ``relationshipWeightProperty``, so the
    partition itself is unweighted; these rows are only used to decide which
    node pairs are connected.
    """

    rows = conn.execute(
        """
        SELECT
            COALESCE(a.canonical_entity_id, a.id) AS source_id,
            COALESCE(b.canonical_entity_id, b.id) AS target_id,
            r.relationship_type AS relationship_type,
            count(*) AS mention_count
        FROM graphrag_relationships r
        JOIN graphrag_entities a ON a.id = r.source_entity_id
        JOIN graphrag_entities b ON b.id = r.target_entity_id
        GROUP BY
            COALESCE(a.canonical_entity_id, a.id),
            COALESCE(b.canonical_entity_id, b.id),
            r.relationship_type
        ORDER BY source_id, target_id, relationship_type
        """
    ).fetchall()
    return [
        (
            int(row["source_id"]),
            int(row["target_id"]),
            str(row["relationship_type"]),
            int(row["mention_count"] or 1),
        )
        for row in rows
    ]


def _build_graph(
    canonical: list[tuple[int, str]],
    edges: list[tuple[int, int, str, int]],
) -> tuple[ig.Graph, int]:
    """Build a simple undirected igraph graph with unit edge weights.

    GDS projected ``RELATES_TO`` as ``UNDIRECTED`` without a weight property and
    collapsed parallel relationships. To match those semantics, every connected
    canonical pair becomes exactly one unweighted undirected edge.
    """

    index = {entity_id: position for position, (entity_id, _) in enumerate(canonical)}
    pairs: set[tuple[int, int]] = set()
    for source_id, target_id, _relationship_type, _mentions in edges:
        if source_id == target_id:
            # A relationship between two aliases of the same canonical entity
            # is a self-loop and carries no community signal.
            continue
        source_pos = index.get(source_id)
        target_pos = index.get(target_id)
        if source_pos is None or target_pos is None:
            continue
        low, high = sorted((source_pos, target_pos))
        pairs.add((low, high))

    graph = ig.Graph(
        n=len(canonical),
        edges=sorted(pairs),
        directed=False,
    )
    graph.vs["pg_entity_id"] = [entity_id for entity_id, _ in canonical]
    graph.vs["name"] = [name for _, name in canonical]
    return graph, len(pairs)


def _partition(
    graph: ig.Graph, *, random_seed: int
) -> tuple[list[int], float | None]:
    """Run a deterministic single-level Leiden partition.

    Returns the membership vector and the modularity of that partition. An
    empty or edgeless graph yields all-singleton membership and undefined
    modularity, which is reported as ``None`` rather than invented.
    """

    if graph.vcount() == 0:
        return [], None
    partition = leidenalg.find_partition(
        graph,
        leidenalg.ModularityVertexPartition,
        seed=random_seed,
    )
    modularity = float(partition.modularity)
    return [int(value) for value in partition.membership], (
        None if math.isnan(modularity) else modularity
    )


def _relabel_communities(
    canonical: list[tuple[int, str]],
    membership: list[int],
) -> tuple[dict[int, int], dict[int, list[int]]]:
    """Map entity ids to stable community ids ordered by their lowest member id.

    Leiden's internal community labels are arbitrary. Relabelling by the
    smallest canonical entity id in each community keeps ids reproducible and
    makes the persisted rows easy to compare across runs.
    """

    groups: dict[int, list[int]] = {}
    for position, community_id in enumerate(membership):
        entity_id = canonical[position][0]
        groups.setdefault(int(community_id), []).append(entity_id)

    ordered = sorted(groups.values(), key=lambda members: min(members))
    assignments: dict[int, int] = {}
    grouped: dict[int, list[int]] = {}
    for community_id, members in enumerate(ordered):
        sorted_members = sorted(members)
        grouped[community_id] = sorted_members
        for entity_id in sorted_members:
            assignments[entity_id] = community_id
    return assignments, grouped


def _trivial_note(
    *,
    community_count: int,
    node_count: int,
    singleton_count: int,
    largest_size: int,
) -> tuple[bool, str]:
    if node_count == 0:
        return True, "NOT MEASURED — the canonical entity graph has no nodes"
    if community_count <= 1:
        return (
            True,
            (
                "TRIVIAL STRUCTURE — Leiden returned a single community over "
                f"{node_count} entities. This corpus is too small to demonstrate "
                "meaningful community structure."
            ),
        )
    if singleton_count / max(node_count, 1) >= 0.5:
        return (
            True,
            (
                "TRIVIAL STRUCTURE — "
                f"{singleton_count}/{node_count} entities are singletons and the "
                f"largest community has {largest_size} entities. Treat this as a "
                "plumbing check, not evidence of thematic communities."
            ),
        )
    if largest_size == node_count:
        return (
            True,
            (
                "TRIVIAL STRUCTURE — one community contains every entity. The "
                "corpus does not support a meaningful hierarchy."
            ),
        )
    return (
        False,
        (
            "Community structure was measured on this synthetic corpus. It is "
            "still a small, synthetic graph and is not evidence of real-world "
            "thematic quality."
        ),
    )


def detect_communities(
    *,
    conn=None,
    graph_name: str = "lexgraph-entities",
    random_seed: int = GRAPHRAG_COMMUNITY_RANDOM_SEED,
) -> dict[str, Any]:
    """Run single-level Python Leiden and persist membership in PostgreSQL.

    PostgreSQL is canonical. This function never contacts Neo4j; the
    ``community_id`` property is projected onto Neo4j nodes later by the entity
    projection path.
    """

    graph_name = _validate_graph_name(graph_name)
    owns_conn = conn is None
    conn = conn or connect()
    result: dict[str, Any] = {
        "status": "not_measured",
        "graph_name": graph_name,
        "algorithm": ALGORITHM,
        "leidenalg_version": str(leidenalg.version),
        "igraph_version": str(ig.__version__),
        "random_seed": random_seed,
        "levels": 1,
        "hierarchy": "single-level",
        "weighting": "unweighted",
        "community_count": 0,
        "node_count": 0,
        "relationship_count": 0,
        "modularity": None,
        "singleton_count": 0,
        "largest_community_size": 0,
        "size_distribution": {},
        "trivial": True,
        "note": "NOT MEASURED — community detection has not run.",
        "detection_run_id": None,
        "errors": [],
    }
    try:
        entity_count = int(
            conn.execute(
                "SELECT count(*) AS c FROM graphrag_entities"
            ).fetchone()["c"]
        )
        if entity_count == 0:
            result["note"] = (
                "NOT MEASURED — no GraphRAG entities exist. Run "
                "`python -m app.graphrag.extraction` first."
            )
            return result

        # Mirror reconcile: if resolution has not run, use deterministic
        # resolution so the partition is over canonical entities, not aliases.
        alias_count = int(
            conn.execute(
                "SELECT count(*) AS c FROM graphrag_entity_aliases"
            ).fetchone()["c"]
        )
        if alias_count == 0:
            from app.graphrag.resolution import resolve_entities

            resolution = resolve_entities(conn=conn, use_llm=False)
            result["resolution_ran"] = True
            if resolution.get("errors"):
                result["errors"].extend(
                    str(error) for error in resolution["errors"]
                )

        canonical = _load_canonical_entities(conn)
        if not canonical:
            result["note"] = (
                "NOT MEASURED — no canonical entities exist after resolution."
            )
            return result

        edges = _load_resolved_edges(conn)
        result["relationship_count"] = len(edges)

        graph, edge_count = _build_graph(canonical, edges)
        result["relationship_count"] = edge_count
        result["node_count"] = graph.vcount()

        membership, modularity = _partition(graph, random_seed=random_seed)
        if not membership:
            result["status"] = "error"
            result["note"] = "Community detection produced no partition."
            result["errors"].append("empty Leiden partition")
            return result

        assignments, grouped = _relabel_communities(canonical, membership)
        sizes = Counter(assignments.values())
        size_distribution = {
            str(community_id): count
            for community_id, count in sorted(sizes.items())
        }
        result["size_distribution"] = size_distribution
        result["community_count"] = len(sizes)
        result["singleton_count"] = sum(
            1 for count in sizes.values() if count == 1
        )
        result["largest_community_size"] = max(sizes.values())
        result["modularity"] = modularity

        trivial, note = _trivial_note(
            community_count=len(sizes),
            node_count=len(assignments),
            singleton_count=result["singleton_count"],
            largest_size=result["largest_community_size"],
        )
        result["trivial"] = trivial
        result["note"] = note
        result["status"] = "measured"

        names = dict(canonical)
        with conn.transaction():
            conn.execute(
                """
                UPDATE graphrag_entities
                SET community_id = NULL, community_assigned_at = NULL
                """
            )
            for entity_id, community_id in assignments.items():
                conn.execute(
                    """
                    UPDATE graphrag_entities
                    SET community_id = %s, community_assigned_at = now()
                    WHERE id = %s OR canonical_entity_id = %s
                    """,
                    (community_id, entity_id, entity_id),
                )
            run = conn.execute(
                """
                INSERT INTO graphrag_community_runs (
                    algorithm, graph_name, community_count, modularity,
                    singleton_count, largest_community_size, size_distribution,
                    trivial, note
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    ALGORITHM,
                    graph_name,
                    len(sizes),
                    result["modularity"],
                    result["singleton_count"],
                    result["largest_community_size"],
                    json.dumps(size_distribution),
                    trivial,
                    note,
                ),
            ).fetchone()
            detection_run_id = int(run["id"])
            result["detection_run_id"] = detection_run_id

            for community_id, members in sorted(grouped.items()):
                conn.execute(
                    """
                    INSERT INTO graphrag_communities (
                        detection_run_id, community_id, member_count,
                        member_entity_ids, sample_entity_names
                    )
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        detection_run_id,
                        community_id,
                        len(members),
                        members,
                        [
                            names.get(entity_id, f"entity-{entity_id}")
                            for entity_id in members[:8]
                        ],
                    ),
                )
        conn.commit()
        return result
    except Exception as exc:  # noqa: BLE001 - report boundary
        result["status"] = "error"
        result["note"] = f"Community detection failed: {exc}"
        result["errors"].append(str(exc))
        return result
    finally:
        if owns_conn:
            conn.close()
