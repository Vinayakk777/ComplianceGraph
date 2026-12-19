from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

try:
    from neo4j import Driver, GraphDatabase, Session
    from neo4j.exceptions import Neo4jError, ServiceUnavailable
except Exception:  # pragma: no cover - neo4j optional at import time  # noqa: BLE001
    GraphDatabase = None  # type: ignore[assignment]
    Driver = None  # type: ignore[assignment]
    Session = None  # type: ignore[assignment]
    Neo4jError = Exception  # type: ignore[assignment, misc]
    ServiceUnavailable = Exception  # type: ignore[assignment, misc]

from app.config import (
    NEO4J_CONNECT_TIMEOUT,
    NEO4J_DATABASE,
    NEO4J_PASSWORD,
    NEO4J_URI,
    NEO4J_USERNAME,
)

# Traversal bounds to prevent runaway graph expansion.
MAX_TRAVERSAL_DEPTH = 3
MAX_FAN_OUT = 25


class GraphUnavailable(RuntimeError):
    """Raised when Neo4j cannot be reached or is not configured."""


class GraphError(RuntimeError):
    """Raised for graph operation failures."""


@dataclass(frozen=True)
class GraphNode:
    """A graph node traceable to a PostgreSQL record."""

    label: str
    pg_table: str
    pg_id: int
    properties: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GraphRelationship:
    """A graph relationship traceable to supporting evidence."""

    type: str
    source_label: str
    source_pg_id: int
    target_label: str
    target_pg_id: int
    evidence_chunk_id: int | None = None
    evidence_char_start: int | None = None
    evidence_char_end: int | None = None
    evidence_text: str | None = None
    properties: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TraversalResult:
    """A bounded traversal result with full evidence traceability."""

    nodes: list[GraphNode]
    relationships: list[GraphRelationship]
    depth: int
    fan_out: int
    truncated: bool


class GraphClient:
    """Neo4j client for the LexGraph evidence graph.

    PostgreSQL remains the canonical source for documents and passages. Neo4j
    is a read-optimized projection. Every node and edge links to stable
    PostgreSQL IDs and, where applicable, supporting chunk IDs and exact text
    spans.

    If Neo4j is unavailable, operations raise GraphUnavailable rather than
    failing the application.
    """

    def __init__(
        self,
        uri: str = NEO4J_URI,
        username: str = NEO4J_USERNAME,
        password: str = NEO4J_PASSWORD,
        database: str = NEO4J_DATABASE,
        connect_timeout: float = NEO4J_CONNECT_TIMEOUT,
    ) -> None:
        if GraphDatabase is None:  # pragma: no cover - import guard
            raise GraphUnavailable("neo4j driver is not installed")
        self._uri = uri
        self._username = username
        self._password = password
        self._database = database
        self._connect_timeout = connect_timeout
        self._driver: Driver | None = None

    def _connect(self) -> Driver:
        if self._driver is None:
            self._driver = GraphDatabase.driver(
                self._uri,
                auth=(self._username, self._password),
                connection_timeout=self._connect_timeout,
            )
        return self._driver

    def close(self) -> None:
        if self._driver is not None:
            self._driver.close()
            self._driver = None

    @contextmanager
    def session(self) -> Iterator[Session]:
        driver = self._connect()
        # Neo4j Community's default database is "neo4j", but Aura names the
        # database after the instance id. Passing None uses the server's home
        # database, so the default value also works on Aura.
        database = None if self._database in ("", "neo4j") else self._database
        with driver.session(database=database) as session:
            yield session

    def is_reachable(self) -> bool:
        """Return True if Neo4j is reachable, False otherwise."""

        try:
            with self.session() as session:
                session.run("RETURN 1 AS ok")
            return True
        except Exception:  # noqa: BLE001 - reachability probe
            return False

    def ensure_constraints(self) -> list[str]:
        """Create idempotent uniqueness constraints for projected entities.

        Returns the list of constraint creation statements executed.
        """

        statements = [
            "CREATE CONSTRAINT case_pg_id IF NOT EXISTS FOR (c:Case) REQUIRE c.pg_document_id IS UNIQUE",
            "CREATE CONSTRAINT provision_pg_id IF NOT EXISTS FOR (p:Provision) REQUIRE p.pg_chunk_id IS UNIQUE",
            "CREATE CONSTRAINT court_name IF NOT EXISTS FOR (c:Court) REQUIRE c.name IS UNIQUE",
            "CREATE CONSTRAINT judge_name IF NOT EXISTS FOR (j:Judge) REQUIRE j.name IS UNIQUE",
        ]
        applied: list[str] = []
        with self.session() as session:
            for statement in statements:
                try:
                    session.run(statement)
                    applied.append(statement)
                except Neo4jError as exc:  # type: ignore[attr-defined]
                    # Constraint already exists (Neo4j 5.x idempotency varies).
                    if "already exists" in str(exc) or "EquivalentSchemaRuleAlreadyExists" in str(
                        exc
                    ):
                        continue
                    raise GraphError(f"constraint creation failed: {exc}") from exc
        return applied

    def project_case(
        self,
        document_id: int,
        doc_id: str,
        title: str,
        court: str | None,
        neutral_citation: str | None,
        decision_date: str | None,
        source_url: str | None,
        synthetic_notice: str | None,
        judges: list[str] | None = None,
    ) -> None:
        """Idempotently project a Case node and its Court/Judge links."""

        with self.session() as session:
            session.run(
                """
                MERGE (c:Case {pg_document_id: $pg_document_id})
                ON CREATE SET
                    c.pg_table = 'documents',
                    c.doc_id = $doc_id,
                    c.title = $title,
                    c.created_at = timestamp()
                ON MATCH SET
                    c.pg_table = 'documents',
                    c.doc_id = $doc_id,
                    c.title = $title,
                    c.updated_at = timestamp()
                """,
                pg_document_id=document_id,
                doc_id=doc_id,
                title=title,
            )
            if court:
                session.run(
                    """
                    MERGE (cr:Court {name: $court})
                    ON CREATE SET cr.created_at = timestamp()
                    WITH cr
                    MATCH (c:Case {pg_document_id: $pg_document_id})
                    MERGE (c)-[:IN_COURT]->(cr)
                    """,
                    court=court,
                    pg_document_id=document_id,
                )
            if neutral_citation:
                session.run(
                    """
                    MATCH (c:Case {pg_document_id: $pg_document_id})
                    SET c.neutral_citation = $neutral_citation
                    """,
                    pg_document_id=document_id,
                    neutral_citation=neutral_citation,
                )
            if decision_date:
                session.run(
                    """
                    MATCH (c:Case {pg_document_id: $pg_document_id})
                    SET c.decision_date = $decision_date
                    """,
                    pg_document_id=document_id,
                    decision_date=decision_date,
                )
            if source_url:
                session.run(
                    """
                    MATCH (c:Case {pg_document_id: $pg_document_id})
                    SET c.source_url = $source_url
                    """,
                    pg_document_id=document_id,
                    source_url=source_url,
                )
            if synthetic_notice:
                session.run(
                    """
                    MATCH (c:Case {pg_document_id: $pg_document_id})
                    SET c.synthetic_notice = $synthetic_notice
                    """,
                    pg_document_id=document_id,
                    synthetic_notice=synthetic_notice,
                )
            for judge_name in judges or []:
                session.run(
                    """
                    MERGE (j:Judge {name: $judge_name})
                    ON CREATE SET j.created_at = timestamp()
                    WITH j
                    MATCH (c:Case {pg_document_id: $pg_document_id})
                    MERGE (c)-[:BEFORE_JUDGE]->(j)
                    """,
                    judge_name=judge_name,
                    pg_document_id=document_id,
                )

    def project_provision(
        self,
        chunk_id: int,
        document_id: int,
        ordinal: int,
        char_start: int,
        char_end: int,
        text: str,
    ) -> None:
        """Idempotently project a Provision node linked to its Case."""

        with self.session() as session:
            session.run(
                """
                MERGE (p:Provision {pg_chunk_id: $pg_chunk_id})
                ON CREATE SET
                    p.pg_table = 'chunks',
                    p.text = $text,
                    p.char_start = $char_start,
                    p.char_end = $char_end,
                    p.ordinal = $ordinal,
                    p.created_at = timestamp()
                ON MATCH SET
                    p.pg_table = 'chunks',
                    p.text = $text,
                    p.char_start = $char_start,
                    p.char_end = $char_end,
                    p.ordinal = $ordinal,
                    p.updated_at = timestamp()
                """,
                pg_chunk_id=chunk_id,
                text=text,
                char_start=char_start,
                char_end=char_end,
                ordinal=ordinal,
            )
            session.run(
                """
                MATCH (p:Provision {pg_chunk_id: $pg_chunk_id})
                MATCH (c:Case {pg_document_id: $document_id})
                MERGE (p)-[:IN_CASE]->(c)
                """,
                pg_chunk_id=chunk_id,
                document_id=document_id,
            )

    def project_cites(
        self,
        source_document_id: int,
        target_document_id: int,
        source_chunk_id: int | None,
        char_start: int | None,
        char_end: int | None,
        evidence_text: str | None,
    ) -> None:
        """Idempotently project a CITES relationship between two cases."""

        with self.session() as session:
            session.run(
                """
                MATCH (a:Case {pg_document_id: $source_document_id})
                MATCH (b:Case {pg_document_id: $target_document_id})
                MERGE (a)-[r:CITES]->(b)
                ON CREATE SET
                    r.source_chunk_id = $source_chunk_id,
                    r.evidence_char_start = $char_start,
                    r.evidence_char_end = $char_end,
                    r.evidence_text = $evidence_text,
                    r.created_at = timestamp()
                ON MATCH SET
                    r.source_chunk_id = $source_chunk_id,
                    r.evidence_char_start = $char_start,
                    r.evidence_char_end = $char_end,
                    r.evidence_text = $evidence_text,
                    r.updated_at = timestamp()
                """,
                source_document_id=source_document_id,
                target_document_id=target_document_id,
                source_chunk_id=source_chunk_id,
                char_start=char_start,
                char_end=char_end,
                evidence_text=evidence_text,
            )

    def project_interprets(
        self,
        document_id: int,
        chunk_id: int,
        char_start: int,
        char_end: int,
        provision_text: str,
    ) -> None:
        """Idempotently project an INTERPRETS relationship Case->Provision."""

        with self.session() as session:
            self.project_provision(
                chunk_id=chunk_id,
                document_id=document_id,
                ordinal=0,
                char_start=char_start,
                char_end=char_end,
                text=provision_text,
            )
            session.run(
                """
                MATCH (c:Case {pg_document_id: $document_id})
                MATCH (p:Provision {pg_chunk_id: $chunk_id})
                MERGE (c)-[r:INTERPRETS]->(p)
                ON CREATE SET
                    r.evidence_char_start = $char_start,
                    r.evidence_char_end = $char_end,
                    r.created_at = timestamp()
                ON MATCH SET
                    r.evidence_char_start = $char_start,
                    r.evidence_char_end = $char_end,
                    r.updated_at = timestamp()
                """,
                document_id=document_id,
                chunk_id=chunk_id,
                char_start=char_start,
                char_end=char_end,
            )

    def ensure_graphrag_constraints(self) -> list[str]:
        """Create uniqueness constraints for GraphRAG entity nodes."""

        statements = [
            (
                "CREATE CONSTRAINT graphrag_entity_pg_id IF NOT EXISTS "
                "FOR (e:Entity) REQUIRE e.pg_entity_id IS UNIQUE"
            ),
            (
                "CREATE CONSTRAINT graphrag_concept_pg_id IF NOT EXISTS "
                "FOR (c:Concept) REQUIRE c.pg_entity_id IS UNIQUE"
            ),
        ]
        applied: list[str] = []
        with self.session() as session:
            for statement in statements:
                try:
                    session.run(statement)
                    applied.append(statement)
                except Neo4jError as exc:  # type: ignore[attr-defined]
                    if "already exists" in str(exc) or "EquivalentSchemaRuleAlreadyExists" in str(
                        exc
                    ):
                        continue
                    raise GraphError(f"constraint creation failed: {exc}") from exc
        return applied

    def project_graphrag_entity(
        self,
        *,
        entity_id: int,
        name: str,
        entity_type: str,
        doc_ids: list[str],
        chunk_ids: list[int],
        mention_count: int,
        alias_count: int,
        community_id: int | None = None,
    ) -> None:
        """Idempotently project one resolved entity into Neo4j.

        GraphRAG nodes use distinct ``:Entity`` / ``:Concept`` labels and a
        ``pg_entity_id`` key, so they never overwrite the citation projection.
        ``community_id`` is a plain node property; community summaries and
        their embeddings stay canonical in PostgreSQL.
        """

        label = (
            "Concept"
            if entity_type in {"legal_concept", "contract_clause"}
            else "Entity"
        )
        with self.session() as session:
            session.run(
                f"""
                MERGE (e:{label} {{pg_entity_id: $entity_id}})
                ON CREATE SET
                    e.pg_table = 'graphrag_entities',
                    e.pg_id = $entity_id,
                    e.created_at = timestamp()
                ON MATCH SET e.updated_at = timestamp()
                SET e.name = $name,
                    e.entity_type = $entity_type,
                    e.doc_ids = $doc_ids,
                    e.chunk_ids = $chunk_ids,
                    e.mention_count = $mention_count,
                    e.alias_count = $alias_count,
                    e.community_id = $community_id
                """,
                entity_id=entity_id,
                name=name,
                entity_type=entity_type,
                doc_ids=doc_ids,
                chunk_ids=chunk_ids,
                mention_count=mention_count,
                alias_count=alias_count,
                community_id=community_id,
            )

    def project_graphrag_relationship(
        self,
        *,
        source_entity_id: int,
        target_entity_id: int,
        relationship_type: str,
        source_chunk_id: int | None,
        char_start: int | None,
        char_end: int | None,
        evidence_text: str | None,
        mention_count: int = 1,
    ) -> None:
        """Idempotently project one resolved RELATES_TO edge."""

        with self.session() as session:
            session.run(
                """
                MATCH (a {pg_entity_id: $source_entity_id})
                MATCH (b {pg_entity_id: $target_entity_id})
                MERGE (a)-[r:RELATES_TO {relationship_type: $relationship_type}]->(b)
                SET r.pg_table = 'graphrag_relationships',
                    r.source_chunk_id = $source_chunk_id,
                    r.evidence_char_start = $char_start,
                    r.evidence_char_end = $char_end,
                    r.evidence_text = $evidence_text,
                    r.mention_count = $mention_count,
                    r.updated_at = timestamp()
                """,
                source_entity_id=source_entity_id,
                target_entity_id=target_entity_id,
                relationship_type=relationship_type,
                source_chunk_id=source_chunk_id,
                char_start=char_start,
                char_end=char_end,
                evidence_text=evidence_text,
                mention_count=mention_count,
            )

    def graphrag_entity_count(self) -> int:
        with self.session() as session:
            record = session.run(
                """
                MATCH (e)
                WHERE e:Entity OR e:Concept
                RETURN count(e) AS c
                """
            ).single()
            return int(record["c"]) if record else 0

    def graphrag_relationship_count(self) -> int:
        with self.session() as session:
            record = session.run(
                "MATCH ()-[r:RELATES_TO]->() RETURN count(r) AS c"
            ).single()
            return int(record["c"]) if record else 0

    def graphrag_community_count(self) -> int:
        with self.session() as session:
            record = session.run(
                """
                MATCH (e)
                WHERE (e:Entity OR e:Concept) AND e.community_id IS NOT NULL
                RETURN count(DISTINCT e.community_id) AS c
                """
            ).single()
            return int(record["c"]) if record else 0

    def traverse_from_case(
        self,
        document_id: int,
        *,
        depth: int = MAX_TRAVERSAL_DEPTH,
        fan_out: int = MAX_FAN_OUT,
    ) -> TraversalResult:
        """Bounded traversal from a Case node, returning evidence-traceable results.

        Traverses CITES, INTERPRETS, BEFORE_JUDGE, IN_COURT outgoing
        relationships up to `depth` hops, expanding at most `fan_out`
        relationships per hop. Every node and relationship carries PostgreSQL
        IDs and supporting evidence spans so a result can be traced back to
        its exact source passage.
        """

        depth = max(1, min(depth, MAX_TRAVERSAL_DEPTH))
        fan_out = max(1, min(fan_out, MAX_FAN_OUT))

        nodes: dict[tuple[str, int, str], GraphNode] = {}
        relationships: dict[tuple[Any, ...], GraphRelationship] = {}
        truncated = False

        with self.session() as session:
            # The variable-length upper bound must be a literal, so ``depth`` is
            # interpolated only after clamping it to a small integer above.
            result = session.run(
                f"""
                MATCH path = (start:Case {{pg_document_id: $document_id}})
                             -[*1..{depth}]-(n)
                RETURN path
                LIMIT $fan_out
                """,
                document_id=document_id,
                fan_out=fan_out,
            )
            records = list(result)
            truncated = len(records) >= fan_out
            for record in records:
                path = record["path"]
                for node in path.nodes:
                    graph_node = self._neo4j_node_to_graph_node(node)
                    key = (
                        graph_node.label,
                        graph_node.pg_id,
                        str(
                            graph_node.properties.get("name")
                            or graph_node.properties.get("doc_id")
                            or ""
                        ),
                    )
                    nodes[key] = graph_node
                for rel in path.relationships:
                    edge = self._neo4j_rel_to_graph_relationship(rel)
                    edge_key = (
                        edge.type,
                        edge.source_label,
                        edge.source_pg_id,
                        edge.target_label,
                        edge.target_pg_id,
                        edge.evidence_chunk_id,
                    )
                    relationships[edge_key] = edge

        return TraversalResult(
            nodes=list(nodes.values()),
            relationships=list(relationships.values()),
            depth=depth,
            fan_out=fan_out,
            truncated=truncated,
        )

    def _neo4j_node_to_graph_node(self, node: Any) -> GraphNode:
        labels = list(node.labels)
        label = labels[0] if labels else "Unknown"
        props = dict(node)
        pg_table = props.pop("pg_table", "unknown")
        pg_id = props.pop("pg_id", None)
        if pg_id is None:
            pg_id = props.pop("pg_document_id", None)
            if pg_id is None:
                pg_id = props.pop("pg_chunk_id", None)
        return GraphNode(
            label=label,
            pg_table=pg_table,
            pg_id=int(pg_id) if pg_id is not None else -1,
            properties=props,
        )

    def _neo4j_rel_to_graph_relationship(
        self, rel: Any
    ) -> GraphRelationship:
        props = dict(rel)
        source = self._neo4j_node_to_graph_node(rel.start_node)
        target = self._neo4j_node_to_graph_node(rel.end_node)
        return GraphRelationship(
            type=rel.type,
            source_label=source.label,
            source_pg_id=source.pg_id,
            target_label=target.label,
            target_pg_id=target.pg_id,
            evidence_chunk_id=props.pop("source_chunk_id", None),
            evidence_char_start=props.pop("evidence_char_start", None),
            evidence_char_end=props.pop("evidence_char_end", None),
            evidence_text=props.pop("evidence_text", None),
            properties=props,
        )

    def node_count(self) -> int:
        with self.session() as session:
            record = session.run("MATCH (n) RETURN count(n) AS c").single()
            return int(record["c"]) if record else 0

    def relationship_count(self) -> int:
        with self.session() as session:
            record = session.run("MATCH ()-[r]->() RETURN count(r) AS c").single()
            return int(record["c"]) if record else 0
