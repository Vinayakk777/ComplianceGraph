from __future__ import annotations

import json
from datetime import date

import httpx
import pytest

from app.agent_planner import (
    GroqPlanner,
    HeuristicPlanner,
    PlannerError,
    build_planner,
)


def _response(message: dict) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-test",
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls"}],
        },
    )


def test_groq_planner_parses_tool_call() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return _response(
            {
                "role": "assistant",
                "content": "This is an exact citation.",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "citation_lookup",
                            "arguments": json.dumps(
                                {"citation_string": "[2024] LEXG 01"}
                            ),
                        },
                    }
                ],
            }
        )

    planner = GroqPlanner(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )
    decision = planner.decide("What did [2024] LEXG 01 hold?", [], max_steps=4)

    assert decision.kind == "tool"
    assert decision.tool_name == "citation_lookup"
    assert decision.arguments == {"citation_string": "[2024] LEXG 01"}
    assert decision.tool_call_id == "call_1"
    assert "exact citation" in decision.reasoning
    assert captured["body"]["tool_choice"] == "auto"
    assert captured["body"]["tools"]
    assert captured["body"]["messages"][0]["role"] == "system"


def test_groq_planner_reconstructs_tool_history() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return _response(
            {
                "role": "assistant",
                "content": "The evidence is sufficient.",
                "tool_calls": None,
            }
        )

    planner = GroqPlanner(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )
    history = [
        {
            "step_number": 1,
            "tool": "citation_lookup",
            "arguments": {"citation_string": "[2024] LEXG 01"},
            "reasoning": "Exact citation.",
            "tool_call_id": "call_1",
            "observation": {
                "status": "ok",
                "results": [{"decision_date": date(2024, 3, 14)}],
            },
        }
    ]
    decision = planner.decide("What did it hold?", history, max_steps=4)

    assert decision.kind == "final"
    roles = [message["role"] for message in captured["body"]["messages"]]
    assert roles == ["system", "user", "assistant", "tool"]
    assistant = captured["body"]["messages"][2]
    assert assistant["tool_calls"][0]["id"] == "call_1"
    tool_message = captured["body"]["messages"][3]
    assert tool_message["tool_call_id"] == "call_1"
    assert tool_message["name"] == "citation_lookup"
    assert '"2024-03-14"' in tool_message["content"]


def test_groq_planner_retries_rate_limit() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(
                429,
                headers={"retry-after": "0.01"},
                json={"error": {"message": "try again in 0.01s"}},
            )
        return _response(
            {
                "role": "assistant",
                "content": "Use semantic retrieval.",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "vector_search",
                            "arguments": json.dumps({"query": "arbitration clause"}),
                        },
                    }
                ],
            }
        )

    planner = GroqPlanner(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )
    decision = planner.decide("question", [], max_steps=4)

    assert calls["count"] == 2
    assert decision.tool_name == "vector_search"


def test_groq_planner_http_error_is_safe() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="upstream failure")

    planner = GroqPlanner(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PlannerError, match="HTTP 500"):
        planner.decide("question", [], max_steps=4)


def test_groq_planner_rejects_invalid_argument_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _response(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "vector_search",
                            "arguments": "{not-json",
                        },
                    }
                ],
            }
        )

    planner = GroqPlanner(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PlannerError, match="not valid JSON"):
        planner.decide("question", [], max_steps=4)


def test_heuristic_selects_citation_lookup() -> None:
    decision = HeuristicPlanner().decide(
        "What did the court hold in [2024] LEXG 04?", [], max_steps=4
    )
    assert decision.kind == "tool"
    assert decision.tool_name == "citation_lookup"
    assert decision.arguments["citation_string"] == "[2024] LEXG 04"


def test_heuristic_selects_fulltext_for_quoted_phrase() -> None:
    decision = HeuristicPlanner().decide(
        'Find the exact phrase "patent illegality".', [], max_steps=4
    )
    assert decision.kind == "tool"
    assert decision.tool_name == "fulltext_search"
    assert decision.arguments["query"] == "patent illegality"


def test_heuristic_selects_vector_for_conceptual_question() -> None:
    decision = HeuristicPlanner().decide(
        "Can an arbitration clause outlive the contract it appears in?",
        [],
        max_steps=4,
    )
    assert decision.kind == "tool"
    assert decision.tool_name == "vector_search"


def test_heuristic_selects_graph_for_known_doc() -> None:
    decision = HeuristicPlanner().decide(
        "Traverse the citation graph from lexg-002.", [], max_steps=4
    )
    assert decision.kind == "tool"
    assert decision.tool_name == "graph_traverse"
    assert decision.arguments["doc_id"] == "lexg-002"


def test_heuristic_selects_global_search_for_thematic_question() -> None:
    decision = HeuristicPlanner().decide(
        "What common grounds for challenging awards appear across these cases?",
        [],
        max_steps=4,
    )
    assert decision.kind == "tool"
    assert decision.tool_name == "global_search"
    assert decision.arguments["query"]


def test_heuristic_keeps_single_case_questions_local() -> None:
    decision = HeuristicPlanner().decide(
        "What did the court hold in [2024] LEXG 04?", [], max_steps=4
    )
    assert decision.kind == "tool"
    assert decision.tool_name == "citation_lookup"

    conceptual = HeuristicPlanner().decide(
        "Can an arbitration clause outlive the contract it appears in?",
        [],
        max_steps=4,
    )
    assert conceptual.kind == "tool"
    assert conceptual.tool_name == "vector_search"


def test_build_planner_rejects_unknown_mode() -> None:
    with pytest.raises(PlannerError, match="unknown planner"):
        build_planner("something-else")


def test_build_planner_heuristic_mode() -> None:
    planner = build_planner("heuristic")
    assert planner.name == "heuristic"
    assert planner.llm_used is False
