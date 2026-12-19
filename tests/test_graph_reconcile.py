from __future__ import annotations

from unittest import mock

from app.graph_reconcile import ReconcileReport, reconcile


class FakeConn:
    def __init__(self, doc_ids: list[int], documents=None) -> None:
        self.doc_ids = doc_ids
        self.documents = documents or []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, statement: str, params=None):
        doc_ids = self.doc_ids
        if "SELECT id FROM documents" in statement:
            class FakeResult:
                def fetchall(self):
                    return [{"id": did} for did in doc_ids]

            return FakeResult()
        if "SELECT id, doc_id, title" in statement:
            class FakeResult2:
                def fetchone(self):
                    return {
                        "id": doc_ids[0],
                        "doc_id": "lexg-001",
                        "title": "T",
                        "court": "C",
                        "neutral_citation": None,
                        "decision_date": None,
                        "source_url": None,
                        "synthetic_notice": "SYNTHETIC — NOT A REAL JUDGMENT",
                    }

            return FakeResult2()
        if "neutral_citation, text" in statement:
            class FakeResult3:
                def fetchall(self):
                    return self._rows

            result = FakeResult3()
            result._rows = self.documents
            return result
        if "FROM chunks" in statement:
            class FakeChunkResult:
                def fetchone(self):
                    return None

            return FakeChunkResult()
        raise AssertionError(f"unexpected statement: {statement}")


class FakeClient:
    def __init__(self, neo4j_ids: set[int], reachable: bool = True) -> None:
        self.neo4j_ids = neo4j_ids
        self.reachable = reachable
        self.projected: list[int] = []
        self.cites: list[tuple[int, int]] = []
        self.constraints_applied: list[str] = []

    def is_reachable(self):
        return self.reachable

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def run(self, statement, **params):
        class FakeResult:
            def __init__(self, ids):
                self._rows = [
                    {"pg_document_id": i, "updated_at": None} for i in ids
                ]

            def __iter__(self):
                return iter(self._rows)

        return FakeResult(sorted(self.neo4j_ids))

    def project_case(self, **kwargs):
        self.projected.append(int(kwargs["document_id"]))

    def project_provision(self, **kwargs):
        pass

    def project_cites(self, **kwargs):
        self.cites.append(
            (int(kwargs["source_document_id"]), int(kwargs["target_document_id"]))
        )

    def close(self):
        pass


def test_reconcile_identifies_missing_in_neo4j() -> None:
    pg_ids = {1, 2, 3}
    neo4j_ids = {2, 3}
    client = FakeClient(neo4j_ids)
    with mock.patch("app.graph_reconcile.connect", return_value=FakeConn(sorted(pg_ids))):
        report = reconcile(client)
    assert report.documents_in_postgres == 3
    assert report.cases_in_neo4j == 2
    assert report.missing_in_neo4j == [1]
    assert report.orphaned_in_neo4j == []
    assert not report.is_consistent


def test_reconcile_identifies_orphaned_in_neo4j() -> None:
    pg_ids = {1, 2}
    neo4j_ids = {1, 5}
    client = FakeClient(neo4j_ids)
    with mock.patch("app.graph_reconcile.connect", return_value=FakeConn(sorted(pg_ids))):
        report = reconcile(client)
    assert report.orphaned_in_neo4j == [5]
    assert not report.is_consistent


def test_reconcile_consistent_when_ids_match() -> None:
    pg_ids = {1, 2, 3}
    client = FakeClient(pg_ids)
    with mock.patch("app.graph_reconcile.connect", return_value=FakeConn(sorted(pg_ids))):
        report = reconcile(client)
    assert report.missing_in_neo4j == []
    assert report.orphaned_in_neo4j == []
    assert report.is_consistent


def test_reconcile_auto_remediate_projects_missing() -> None:
    pg_ids = {1, 2}
    neo4j_ids = {2}
    client = FakeClient(neo4j_ids)
    with mock.patch(
        "app.graph_reconcile.connect", return_value=FakeConn(sorted(pg_ids))
    ), mock.patch("app.search.get_chunks", return_value=[]):
        report = reconcile(client, auto_remediate=True)
    assert 1 in client.projected
    assert any("projected document 1" in a for a in report.actions_taken)


def test_reconcile_auto_remediate_projects_citation_edges() -> None:
    documents = [
        {
            "id": 1,
            "doc_id": "lexg-001",
            "neutral_citation": "[2024] LEXG 01",
            "text": "The court considered [2024] LEXG 02 and disagreed.",
        },
        {
            "id": 2,
            "doc_id": "lexg-002",
            "neutral_citation": "[2024] LEXG 02",
            "text": "No citations here.",
        },
    ]
    client = FakeClient({1, 2})
    conn = FakeConn([1, 2], documents=documents)
    with mock.patch("app.graph_reconcile.connect", return_value=conn):
        report = reconcile(client, auto_remediate=True)
    assert client.cites == [(1, 2)]
    assert any("projected citation lexg-001 -> lexg-002" in a for a in report.actions_taken)
    assert report.is_consistent


def test_reconcile_neo4j_unreachable() -> None:
    client = FakeClient(set(), reachable=False)
    with mock.patch("app.graph_reconcile.connect", return_value=FakeConn([1, 2])):
        report = reconcile(client)
    assert report.cases_in_neo4j == 0
    assert report.missing_in_neo4j == [1, 2]
    assert any("neo4j unreachable" in e for e in report.errors)
    assert not report.is_consistent


def test_reconcile_report_is_consistent_property() -> None:
    assert ReconcileReport(0, 0).is_consistent
    assert not ReconcileReport(1, 0, missing_in_neo4j=[1]).is_consistent
    assert not ReconcileReport(1, 1, orphaned_in_neo4j=[1]).is_consistent
