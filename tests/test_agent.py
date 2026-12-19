from __future__ import annotations

from fastapi.testclient import TestClient

import app.main as main_module
from app.agent import AgentRunner
from app.agent_log import load_trace
from app.agent_planner import PlanDecision
from app.ingest import ingest_manifest
from app.main import app

client = TestClient(app)


class FakeUnreachableGraph:
    def is_reachable(self) -> bool:
        return False

    def close(self) -> None:
        pass


class ScriptedPlanner:
    name = "scripted"
    model = "test-script"
    llm_used = False

    def __init__(self, decisions, *, error_at: int | None = None) -> None:
        self._decisions = list(decisions)
        self._error_at = error_at
        self.calls = 0

    def decide(self, question, history, *, max_steps):
        self.calls += 1
        if self._error_at == self.calls:
            raise RuntimeError("scripted planner failure")
        if self._decisions:
            return self._decisions.pop(0)
        return PlanDecision.final("The evidence is sufficient.")


def test_agent_citation_loop_answers_and_persists_trace(
    clean_db, fake_embedder
) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    planner = ScriptedPlanner(
        [
            PlanDecision.call_tool(
                "citation_lookup",
                {"citation_string": "[2024] LEXG 01"},
                reasoning="Exact citation in the question.",
            )
        ]
    )
    run = AgentRunner(planner=planner, embedder=fake_embedder).run(
        "What did [2024] LEXG 01 hold?", question_id="test-citation"
    )

    assert run.status == "answered"
    assert not run.abstained
    assert run.draft.citations
    assert run.draft.citations[0].doc_id == "lexg-001"
    assert [step.tool_called for step in run.steps] == ["citation_lookup", None]
    assert run.run_id is not None

    trace = load_trace(run.run_id)
    assert trace is not None
    assert trace["question_id"] == "test-citation"
    assert trace["status"] == "answered"
    assert len(trace["steps"]) == 2
    assert trace["steps"][0]["tool_called"] == "citation_lookup"
    assert trace["steps"][0]["result_summary"]
    assert trace["steps"][1]["result_status"] == "final"


def test_agent_graph_loop_collects_citation_evidence(clean_db, fake_embedder) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    planner = ScriptedPlanner(
        [
            PlanDecision.call_tool(
                "graph_traverse",
                {"doc_id": "lexg-001", "depth": 1},
                reasoning="The question asks about a citation relationship.",
            )
        ]
    )
    run = AgentRunner(
        planner=planner,
        embedder=fake_embedder,
        graph_client=FakeUnreachableGraph(),
    ).run("Which case cites lexg-001?")

    assert run.status == "answered"
    assert any(citation.doc_id == "lexg-002" for citation in run.draft.citations)
    assert run.steps[0].result is not None
    assert run.steps[0].result.details["backend"] == "postgres_citation_index"


def test_agent_abstains_when_tools_find_nothing(clean_db, fake_embedder) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    planner = ScriptedPlanner(
        [
            PlanDecision.call_tool(
                "citation_lookup",
                {"citation_string": "[2024] LEXG 99"},
                reasoning="The question names a citation.",
            )
        ]
    )
    run = AgentRunner(planner=planner, embedder=fake_embedder).run(
        "What did [2024] LEXG 99 hold?"
    )

    assert run.status == "abstained"
    assert run.abstained
    assert run.reason == "no_evidence"
    assert run.draft.citations == []


def test_agent_abstains_when_named_citation_is_unresolved(
    clean_db, fake_embedder
) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    planner = ScriptedPlanner(
        [
            PlanDecision.call_tool(
                "citation_lookup",
                {"citation_string": "[2024] LEXG 99"},
                reasoning="Resolve the named citation.",
            ),
            PlanDecision.call_tool(
                "vector_search",
                {"query": "What did [2024] LEXG 99 hold?"},
                reasoning="Try semantic retrieval after the lookup missed.",
            ),
        ]
    )
    run = AgentRunner(planner=planner, embedder=fake_embedder).run(
        "What did [2024] LEXG 99 hold?"
    )

    assert run.status == "abstained"
    assert run.reason == "unresolved_citation"
    assert run.draft.citations == []
    assert run.diagnostics["evidence_assessment"]["unresolved_references"] == [
        "[2024] LEXG 99"
    ]


def test_agent_resolves_case_title_with_trailing_punctuation(
    clean_db, fake_embedder
) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    planner = ScriptedPlanner(
        [
            PlanDecision.call_tool(
                "citation_lookup",
                {"citation_string": "Kestrel Logistics v. Ardent Metals."},
                reasoning="Resolve the named case title.",
            )
        ]
    )
    run = AgentRunner(planner=planner, embedder=fake_embedder).run(
        "Summarise the holding in Kestrel Logistics v. Ardent Metals."
    )

    assert run.status == "answered"
    assert run.reason is None
    assert run.draft.citations[0].doc_id == "lexg-002"


def test_agent_abstains_when_semantic_neighbour_lacks_query_terms(
    clean_db, fake_embedder
) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    planner = ScriptedPlanner(
        [
            PlanDecision.call_tool(
                "vector_search",
                {"query": "tax rate on arbitration awards"},
                reasoning="Try semantic retrieval.",
            )
        ]
    )
    run = AgentRunner(planner=planner, embedder=fake_embedder).run(
        "What is the tax rate on arbitration awards?"
    )

    assert run.status == "abstained"
    assert run.reason == "low_evidence_coverage"
    assert run.draft.citations == []
    assessment = run.diagnostics["evidence_assessment"]
    assert assessment["term_coverage"] < assessment["minimum_term_coverage"]


def test_agent_blocks_duplicate_calls(clean_db, fake_embedder) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    call = PlanDecision.call_tool(
        "fulltext_search",
        {"query": "patent illegality"},
        reasoning="Keyword search.",
    )
    planner = ScriptedPlanner([call, call])
    run = AgentRunner(planner=planner, embedder=fake_embedder).run(
        "Find patent illegality."
    )

    assert run.diagnostics["duplicate_calls"] == 1
    assert any("duplicate" in warning for warning in run.warnings)
    assert run.steps[1].result_status == "error"


def test_agent_enforces_max_steps(clean_db, fake_embedder) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    planner = ScriptedPlanner(
        [
            PlanDecision.call_tool(
                "citation_lookup",
                {"citation_string": "[2024] LEXG 98"},
                reasoning="First missing citation.",
            ),
            PlanDecision.call_tool(
                "citation_lookup",
                {"citation_string": "[2024] LEXG 97"},
                reasoning="Second missing citation.",
            ),
        ]
    )
    run = AgentRunner(planner=planner, embedder=fake_embedder).run(
        "Two missing citations.", max_steps=2
    )

    assert run.diagnostics["max_steps_reached"] is True
    assert len([step for step in run.steps if step.tool_called]) == 2
    assert run.abstained


def test_agent_handles_planner_error(clean_db, fake_embedder) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    planner = ScriptedPlanner([], error_at=1)
    run = AgentRunner(planner=planner, embedder=fake_embedder).run(
        "A question with a failing planner."
    )

    assert run.status == "abstained"
    assert run.reason == "planner_error"
    assert run.steps[0].result_status == "planner_error"
    assert any("planner_error" in warning for warning in run.warnings)


def test_api_agent_endpoint_returns_trace(clean_db, fake_embedder, monkeypatch) -> None:
    stats = ingest_manifest("corpus/manifest.csv", embedder=fake_embedder)
    assert stats["errors"] == []

    planner = ScriptedPlanner(
        [
            PlanDecision.call_tool(
                "citation_lookup",
                {"citation_string": "[2024] LEXG 04"},
                reasoning="Exact citation.",
            )
        ]
    )
    monkeypatch.setattr(main_module, "build_planner", lambda mode=None: planner)

    response = client.get(
        "/api/agent",
        params={"q": "What did [2024] LEXG 04 hold?", "max_steps": 2},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["planner"]["name"] == "scripted"
    assert body["status"] == "answered"
    assert body["trace"]
    assert body["citations"]
    assert body["run_id"]


def test_api_agent_trace_not_found() -> None:
    response = client.get("/api/agent/runs/999999")
    assert response.status_code == 404
