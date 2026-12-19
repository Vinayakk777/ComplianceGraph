from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.db import connect
from app.graph import GraphClient, GraphUnavailable
from app.graphrag.resolution import resolve_entities


@dataclass(frozen=True)
class GraphRAGReconcileReport:
    """Comparison of PostgreSQL GraphRAG records with the Neo4j projection."""

    entities_in_postgres: int
    relationships_in_postgres: int
    entities_in_neo4j: int
    relationships_in_neo4j: int
    missing_entities: list[int] = field(default_factory=list)
    orphaned_entities: list[int] = field(default_factory=list)
    missing_relationships: list[str] = field(default_factory=list)
    orphaned_relationships: list[str] = field(default_factory=list)
    actions_taken: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    resolution_ran: bool = False

    @property
    def is_consistent(self) -> bool:
        return (
            not self.missing_entities
            and not self.orphaned_entities
            and not self.missing_relationships
            and not self.orphaned_relationships
            and not self.errors
        )


def _load_canonical_entities(conn) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            e.id,
            e.name,
            e.entity_type,
            e.community_id,
            array_agg(DISTINCT m.doc_id) AS doc_ids,
            array_agg(DISTINCT m.chunk_id) AS chunk_ids,
            count(m.id) AS mention_count,
            count(m.id) - 1 AS alias_count
        FROM graphrag_entities e
        LEFT JOIN graphrag_entity_aliases a
            ON a.canonical_entity_id = e.id
        LEFT JOIN graphrag_entities m ON m.id = a.alias_entity_id
        WHERE COALESCE(e.canonical_entity_id, e.id) = e.id
        GROUP BY e.id, e.name, e.entity_type, e.community_id
        ORDER BY e.id
        """
    ).fetchall()
    return [dict(row) for row in rows]


def _load_resolved_relationships(conn) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            a.canonical_entity_id AS source_id,
            b.canonical_entity_id AS target_id,
            r.relationship_type,
            count(*) AS mention_count,
            (array_agg(r.chunk_id ORDER BY r.id))[1] AS chunk_id,
            (array_agg(r.char_start ORDER BY r.id))[1] AS char_start,
            (array_agg(r.char_end ORDER BY r.id))[1] AS char_end,
            (array_agg(r.evidence_text ORDER BY r.id))[1] AS evidence_text
        FROM graphrag_relationships r
        JOIN graphrag_entity_aliases a
            ON a.alias_entity_id = r.source_entity_id
        JOIN graphrag_entity_aliases b
            ON b.alias_entity_id = r.target_entity_id
        GROUP BY a.canonical_entity_id, b.canonical_entity_id, r.relationship_type
        ORDER BY a.canonical_entity_id, b.canonical_entity_id, r.relationship_type
        """
    ).fetchall()
    return [dict(row) for row in rows]


def _entity_key(entity_id: int) -> str:
    return f"entity:{entity_id}"


def _relationship_key(source_id: int, target_id: int, rel_type: str) -> str:
    return f"{source_id}:{rel_type}:{target_id}"


def reconcile_graphrag(
    client: GraphClient,
    *,
    conn=None,
    auto_remediate: bool = False,
) -> GraphRAGReconcileReport:
    """Reconcile the resolved GraphRAG projection with PostgreSQL.

    The projection is built from canonical entities and aggregated
    relationships, never from raw mentions. If resolution has not run yet, a
    deterministic resolution pass runs first so the graph is never projected
    from unresolved aliases.
    """

    owns_conn = conn is None
    conn = conn or connect()
    report = GraphRAGReconcileReport(0, 0, 0, 0)
    try:
        entity_count = int(
            conn.execute(
                "SELECT count(*) AS c FROM graphrag_entities"
            ).fetchone()["c"]
        )
        alias_count = int(
            conn.execute(
                "SELECT count(*) AS c FROM graphrag_entity_aliases"
            ).fetchone()["c"]
        )
        if entity_count and not alias_count:
            resolve_entities(conn=conn, use_llm=False)
            report.resolution_ran = True

        canonical = _load_canonical_entities(conn)
        relationships = _load_resolved_relationships(conn)
        report = GraphRAGReconcileReport(
            entities_in_postgres=len(canonical),
            relationships_in_postgres=len(relationships),
            entities_in_neo4j=0,
            relationships_in_neo4j=0,
            resolution_ran=report.resolution_ran,
        )

        neo4j_entities: set[int] = set()
        neo4j_relationships: set[str] = set()
        try:
            if not client.is_reachable():
                raise GraphUnavailable("neo4j unreachable")
            with client.session() as session:
                for record in session.run(
                    """
                    MATCH (e)
                    WHERE e:Entity OR e:Concept
                    RETURN e.pg_entity_id AS entity_id
                    """
                ):
                    value = record["entity_id"]
                    if value is not None:
                        neo4j_entities.add(int(value))
                for record in session.run(
                    """
                    MATCH (a)-[r:RELATES_TO]->(b)
                    RETURN a.pg_entity_id AS source_id,
                           b.pg_entity_id AS target_id,
                           r.relationship_type AS relationship_type
                    """
                ):
                    if record["source_id"] is None or record["target_id"] is None:
                        continue
                    neo4j_relationships.add(
                        _relationship_key(
                            int(record["source_id"]),
                            int(record["target_id"]),
                            str(record["relationship_type"]),
                        )
                    )
        except GraphUnavailable:
            report = GraphRAGReconcileReport(
                entities_in_postgres=len(canonical),
                relationships_in_postgres=len(relationships),
                entities_in_neo4j=0,
                relationships_in_neo4j=0,
                missing_entities=sorted(int(row["id"]) for row in canonical),
                missing_relationships=sorted(
                    _relationship_key(
                        int(row["source_id"]),
                        int(row["target_id"]),
                        str(row["relationship_type"]),
                    )
                    for row in relationships
                ),
                errors=["neo4j unreachable"],
                resolution_ran=report.resolution_ran,
            )
        except Exception as exc:  # noqa: BLE001 - report boundary
            report = GraphRAGReconcileReport(
                entities_in_postgres=len(canonical),
                relationships_in_postgres=len(relationships),
                entities_in_neo4j=0,
                relationships_in_neo4j=0,
                missing_entities=sorted(int(row["id"]) for row in canonical),
                errors=[f"neo4j read failed: {exc}"],
                resolution_ran=report.resolution_ran,
            )
        else:
            pg_entity_ids = {int(row["id"]) for row in canonical}
            pg_relationship_keys = {
                _relationship_key(
                    int(row["source_id"]),
                    int(row["target_id"]),
                    str(row["relationship_type"]),
                )
                for row in relationships
            }
            report = GraphRAGReconcileReport(
                entities_in_postgres=len(canonical),
                relationships_in_postgres=len(relationships),
                entities_in_neo4j=len(neo4j_entities),
                relationships_in_neo4j=len(neo4j_relationships),
                missing_entities=sorted(pg_entity_ids - neo4j_entities),
                orphaned_entities=sorted(neo4j_entities - pg_entity_ids),
                missing_relationships=sorted(
                    pg_relationship_keys - neo4j_relationships
                ),
                orphaned_relationships=sorted(
                    neo4j_relationships - pg_relationship_keys
                ),
                resolution_ran=report.resolution_ran,
            )

        if auto_remediate:
            try:
                client.ensure_graphrag_constraints()
            except Exception as exc:  # noqa: BLE001 - remediation boundary
                report.errors.append(f"failed to create GraphRAG constraints: {exc}")

            for entity in canonical:
                try:
                    client.project_graphrag_entity(
                        entity_id=int(entity["id"]),
                        name=str(entity["name"]),
                        entity_type=str(entity["entity_type"]),
                        doc_ids=[str(value) for value in entity["doc_ids"] or []],
                        chunk_ids=[int(value) for value in entity["chunk_ids"] or []],
                        mention_count=max(1, int(entity["mention_count"] or 1)),
                        alias_count=max(0, int(entity["alias_count"] or 0)),
                        community_id=(
                            int(entity["community_id"])
                            if entity["community_id"] is not None
                            else None
                        ),
                    )
                    report.actions_taken.append(
                        f"projected entity {entity['id']}"
                    )
                except Exception as exc:  # noqa: BLE001 - per entity
                    report.errors.append(
                        f"failed to project entity {entity['id']}: {exc}"
                    )

            for relationship in relationships:
                try:
                    client.project_graphrag_relationship(
                        source_entity_id=int(relationship["source_id"]),
                        target_entity_id=int(relationship["target_id"]),
                        relationship_type=str(relationship["relationship_type"]),
                        source_chunk_id=relationship["chunk_id"],
                        char_start=relationship["char_start"],
                        char_end=relationship["char_end"],
                        evidence_text=relationship["evidence_text"],
                        mention_count=max(1, int(relationship["mention_count"] or 1)),
                    )
                except Exception as exc:  # noqa: BLE001 - per relationship
                    report.errors.append(
                        "failed to project relationship "
                        f"{relationship['source_id']}:{relationship['relationship_type']}:"
                        f"{relationship['target_id']}: {exc}"
                    )
            if canonical or relationships:
                report.actions_taken.append(
                    f"projection attempted: {len(canonical)} entities, "
                    f"{len(relationships)} relationships"
                )
        return report
    finally:
        if owns_conn:
            conn.close()
