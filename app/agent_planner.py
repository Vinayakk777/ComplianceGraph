from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.agent_tools import TOOL_SPECS
from app.citations import (
    CASE_NUMBER_RE,
    DOC_ID_RE,
    NEUTRAL_CITATION_RE,
    TITLE_RE,
)
from app.config import (
    AGENT_PLANNER,
    GROQ_API_KEY,
    GROQ_BASE_URL,
    GROQ_MODEL,
    LLM_TIMEOUT_SECONDS,
)


class PlannerError(RuntimeError):
    """Raised when the configured planner cannot produce a decision."""


@dataclass
class PlanDecision:
    kind: str
    reasoning: str
    tool_name: str | None = None
    arguments: dict[str, Any] = field(default_factory=dict)
    tool_call_id: str | None = None
    final_message: str | None = None
    raw: dict[str, Any] | None = None

    @classmethod
    def call_tool(
        cls,
        name: str,
        arguments: dict[str, Any],
        *,
        reasoning: str,
        tool_call_id: str | None = None,
        raw: dict[str, Any] | None = None,
    ) -> PlanDecision:
        return cls(
            kind="tool",
            reasoning=reasoning,
            tool_name=name,
            arguments=arguments,
            tool_call_id=tool_call_id,
            raw=raw,
        )

    @classmethod
    def final(
        cls,
        message: str,
        *,
        reasoning: str | None = None,
        raw: dict[str, Any] | None = None,
    ) -> PlanDecision:
        return cls(
            kind="final",
            reasoning=reasoning or message or "Planner stopped calling tools.",
            final_message=message,
            raw=raw,
        )


SYSTEM_PROMPT = """You are the retrieval planner for LexGraph, a legal-research prototype over a small synthetic corpus. You choose retrieval tools; you do not answer from memory.

Tool-selection rules:
- citation_lookup: the question contains an exact neutral citation (for example [2024] LEXG 01), case number, doc_id (lexg-001), or full case name.
- fulltext_search: the question asks for an exact phrase, distinctive wording, a defined term, or keyword presence.
- vector_search: the question is conceptual, paraphrased, or broad and does not contain exact wording.
- graph_traverse: the question asks which cases cite, are cited by, or are related to a known case, or a previous tool resolved a doc_id and the relationship matters.
- global_search: the question is global or thematic and asks for common grounds, recurring patterns, overall themes, or a comparison across multiple cases. Do not use it for one case's holding, one passage, an exact citation, or an exact phrase.

Routing examples:
- Local: "What did the court hold in [2024] LEXG 04?" -> citation_lookup.
- Local: "Which cases cite [2024] LEXG 01?" -> graph_traverse or citation_lookup.
- Local: "Find the exact phrase 'patent illegality'." -> fulltext_search.
- Global: "What common grounds for challenging awards appear across these cases?" -> global_search.
- Global: "Summarize the overall themes in the corpus." -> global_search.
- Global: "What procedural patterns recur across the tribunal decisions?" -> global_search.

Call exactly one tool per turn. Never invent a citation, doc_id, or tool result. After each result, decide whether the collected evidence is sufficient. If it is sufficient, reply with one short sentence and no tool call. If it is not sufficient, call a different tool. Never repeat an identical tool call. If no tool can find evidence, say that the evidence is insufficient and make no tool call."""


def _history_messages(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for step in history:
        tool = step.get("tool")
        if not tool:
            continue
        tool_call_id = step.get("tool_call_id") or f"call_{step.get('step_number', 0)}"
        reasoning = step.get("reasoning") or f"Selected {tool}."
        messages.append(
            {
                "role": "assistant",
                "content": reasoning,
                "tool_calls": [
                    {
                        "id": tool_call_id,
                        "type": "function",
                        "function": {
                            "name": tool,
                            "arguments": json.dumps(
                                step.get("arguments") or {},
                                ensure_ascii=False,
                                default=str,
                            ),
                        },
                    }
                ],
            }
        )
        messages.append(
            {
                "role": "tool",
                "tool_call_id": tool_call_id,
                "name": tool,
                "content": json.dumps(
                    step.get("observation") or {},
                    ensure_ascii=False,
                    default=str,
                ),
            }
        )
    return messages


def _retry_delay(response: httpx.Response) -> float:
    """Return a bounded wait for a rate-limited Groq response."""

    header = response.headers.get("retry-after")
    if header:
        try:
            return min(max(float(header), 0.25), 30.0)
        except ValueError:
            pass
    match = re.search(r"try again in ([\d.]+)s", response.text, re.IGNORECASE)
    if match:
        return min(max(float(match.group(1)), 0.25), 30.0)
    return 2.0


class GroqPlanner:
    """Native Groq tool-calling planner (OpenAI-compatible chat API)."""

    name = "groq"
    llm_used = True

    def __init__(
        self,
        *,
        api_key: str = GROQ_API_KEY,
        model: str = GROQ_MODEL,
        base_url: str = GROQ_BASE_URL,
        timeout: float = LLM_TIMEOUT_SECONDS,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise PlannerError(
                "GROQ_API_KEY is not set; configure it or use the heuristic planner"
            )
        self.model = model
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=timeout, transport=transport
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def decide(
        self,
        question: str,
        history: list[dict[str, Any]],
        *,
        max_steps: int,
    ) -> PlanDecision:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Question: {question}\n"
                    f"Tool budget: {max_steps} calls. "
                    f"Calls already used: {len(history)}. "
                    "Decide the next action."
                ),
            },
            *_history_messages(history),
        ]
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": TOOL_SPECS,
            "tool_choice": "auto",
            "temperature": 0.0,
            "max_tokens": 500,
        }
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        try:
            response = self._client.post(url, headers=headers, json=payload)
            for _ in range(4):
                if response.status_code != 429:
                    break
                time.sleep(_retry_delay(response))
                response = self._client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise PlannerError(f"planner request failed: {exc}") from exc

        if response.status_code >= 400:
            detail = response.text[:300]
            raise PlannerError(
                f"planner HTTP {response.status_code}: {detail}"
            )
        try:
            data = response.json()
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, ValueError) as exc:
            raise PlannerError("planner returned an invalid response shape") from exc

        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            content = (message.get("content") or "").strip()
            return PlanDecision.final(
                content,
                reasoning=content or "Planner returned no tool call.",
                raw=message,
            )

        call = tool_calls[0]
        function = call.get("function") or {}
        name = function.get("name")
        if not isinstance(name, str) or not name:
            raise PlannerError("planner tool call is missing a function name")
        raw_arguments = function.get("arguments", "{}")
        if isinstance(raw_arguments, str):
            try:
                arguments = json.loads(raw_arguments or "{}")
            except json.JSONDecodeError as exc:
                raise PlannerError(
                    "planner returned tool arguments that are not valid JSON"
                ) from exc
        elif isinstance(raw_arguments, dict):
            arguments = raw_arguments
        else:
            raise PlannerError("planner tool arguments have an unsupported type")
        if not isinstance(arguments, dict):
            raise PlannerError("planner tool arguments must be a JSON object")

        reasoning = (message.get("content") or "").strip()
        if not reasoning:
            reasoning = f"Selected {name} because it best matches the question."
        return PlanDecision.call_tool(
            name,
            arguments,
            reasoning=reasoning,
            tool_call_id=call.get("id"),
            raw=message,
        )


def _extract_quoted(text: str) -> str | None:
    match = re.search(r"[\"'`]([^\"'`]{3,200})[\"'`]", text)
    return match.group(1).strip() if match else None


def _extract_title(text: str) -> str | None:
    match = TITLE_RE.search(text)
    if not match:
        return None
    title = f"{match.group('left')} v. {match.group('right')}".strip()
    if len(title) > 160:
        return None
    return title


def _extract_citation(text: str) -> str | None:
    for pattern in (NEUTRAL_CITATION_RE, CASE_NUMBER_RE, DOC_ID_RE):
        match = pattern.search(text)
        if match:
            return match.group(0)
    return _extract_title(text)


def _extract_doc_id(text: str) -> str | None:
    match = DOC_ID_RE.search(text)
    return match.group(0) if match else None


def _graph_intent(text: str) -> bool:
    return bool(
        re.search(
            r"\b(cit(?:e|es|ed|ing|ation)|related|connected|traverse|graph|"
            r"linked|network|which case|other case)\b",
            text,
            re.IGNORECASE,
        )
    )


def _exact_intent(text: str) -> bool:
    return bool(
        _extract_quoted(text)
        or re.search(
            r"\b(exact phrase|exactly|verbatim|keyword|search for|wording|"
            r"find the phrase)\b",
            text,
            re.IGNORECASE,
        )
    )


_GLOBAL_INTENT_RE = re.compile(
    r"\b(across|common(?:ly)?|themes?|overall|patterns?|recurr(?:ing|ence)?|"
    r"collectively|cross-case|in general|these cases|the cases|the fixtures|"
    r"the corpus|corpus-wide|compare|comparison)\b",
    re.IGNORECASE,
)


def _global_intent(text: str) -> bool:
    """Detect an aggregate/thematic question rather than a local lookup."""

    return bool(_GLOBAL_INTENT_RE.search(text))


def _sufficient(history: list[dict[str, Any]]) -> bool:
    for step in reversed(history):
        observation = step.get("observation") or {}
        if observation.get("status") not in {"ok", "partial"}:
            continue
        results = observation.get("results") or []
        if any(float(result.get("agent_score") or 0.0) >= 0.55 for result in results):
            return True
    return False


def _resolved_doc_id(history: list[dict[str, Any]]) -> str | None:
    for step in reversed(history):
        observation = step.get("observation") or {}
        details = observation.get("details") or {}
        documents = details.get("documents") or []
        if documents and documents[0].get("doc_id"):
            return str(documents[0]["doc_id"])
        results = observation.get("results") or []
        for result in results:
            if result.get("doc_id"):
                return str(result["doc_id"])
    return None


class HeuristicPlanner:
    """Deterministic offline fallback used when no LLM key is configured.

    This is intentionally transparent: the API and trace report
    ``llm_used=false`` so a heuristic run is never presented as an LLM run.
    """

    name = "heuristic"
    model = None
    llm_used = False

    def decide(
        self,
        question: str,
        history: list[dict[str, Any]],
        *,
        max_steps: int,
    ) -> PlanDecision:
        used = [step.get("tool") for step in history if step.get("tool")]
        last = history[-1] if history else None
        citation = _extract_citation(question)
        doc_id = _extract_doc_id(question)
        graph_intent = _graph_intent(question)
        exact_intent = _exact_intent(question)
        global_intent = _global_intent(question)
        quoted = _extract_quoted(question)

        if not history:
            if graph_intent and doc_id:
                return PlanDecision.call_tool(
                    "graph_traverse",
                    {"doc_id": doc_id, "depth": 1},
                    reasoning="The question asks about relationships from a known case.",
                )
            if citation:
                return PlanDecision.call_tool(
                    "citation_lookup",
                    {"citation_string": citation},
                    reasoning="The question contains an exact citation or case name.",
                )
            if exact_intent:
                return PlanDecision.call_tool(
                    "fulltext_search",
                    {"query": quoted or question},
                    reasoning="The question asks for exact wording or a phrase.",
                )
            if global_intent:
                return PlanDecision.call_tool(
                    "global_search",
                    {"query": question, "limit": 5},
                    reasoning=(
                        "The question asks for a theme or pattern across "
                        "multiple cases, so use community summaries."
                    ),
                )
            return PlanDecision.call_tool(
                "vector_search",
                {"query": question},
                reasoning="The question is conceptual and has no exact citation.",
            )

        # Resolve a cited case before traversing its graph.
        if graph_intent and doc_id and "graph_traverse" not in used:
            return PlanDecision.call_tool(
                "graph_traverse",
                {"doc_id": doc_id, "depth": 1},
                reasoning="A graph relationship is requested from a known doc_id.",
            )
        if graph_intent and "graph_traverse" not in used:
            resolved = _resolved_doc_id(history)
            if resolved:
                return PlanDecision.call_tool(
                    "graph_traverse",
                    {"doc_id": resolved, "depth": 1},
                    reasoning="The citation resolved to a document; traverse its graph.",
                )

        if (
            global_intent
            and not citation
            and not doc_id
            and "global_search" not in used
        ):
            return PlanDecision.call_tool(
                "global_search",
                {"query": question, "limit": 5},
                reasoning=(
                    "The question is thematic; retrieve community summaries "
                    "before falling back to local passage search."
                ),
            )

        if _sufficient(history):
            return PlanDecision.final(
                "The collected passages are sufficient for a grounded answer.",
                reasoning="At least one tool returned a passage with adequate support.",
            )

        last_status = (last.get("observation") or {}).get("status") if last else None
        if last_status in {"empty", "error"}:
            if "vector_search" not in used:
                return PlanDecision.call_tool(
                    "vector_search",
                    {"query": question},
                    reasoning="The prior tool produced no usable evidence; retry semantically.",
                )
            if "fulltext_search" not in used:
                return PlanDecision.call_tool(
                    "fulltext_search",
                    {"query": quoted or question},
                    reasoning="The prior tool produced no usable evidence; retry by keyword.",
                )

        if citation and "citation_lookup" not in used:
            return PlanDecision.call_tool(
                "citation_lookup",
                {"citation_string": citation},
                reasoning="The question names a specific case or citation.",
            )
        if exact_intent and "fulltext_search" not in used:
            return PlanDecision.call_tool(
                "fulltext_search",
                {"query": quoted or question},
                reasoning="The question asks for exact wording.",
            )
        if "vector_search" not in used:
            return PlanDecision.call_tool(
                "vector_search",
                {"query": question},
                reasoning="Use semantic retrieval to broaden the evidence.",
            )
        if "fulltext_search" not in used:
            return PlanDecision.call_tool(
                "fulltext_search",
                {"query": question},
                reasoning="Use keyword retrieval as a final fallback.",
            )

        return PlanDecision.final(
            "No further tool is likely to add useful evidence.",
            reasoning="The tool budget for distinct retrieval strategies is exhausted.",
        )


def build_planner(mode: str | None = None):
    """Build the configured planner.

    ``auto`` uses Groq when a key is present and the heuristic planner
    otherwise. Explicit ``groq`` without a key is an error rather than a silent
    downgrade.
    """

    selected = (mode or AGENT_PLANNER or "auto").strip().lower()
    if selected not in {"auto", "groq", "heuristic"}:
        raise PlannerError(
            f"unknown planner {selected!r}; expected auto, groq, or heuristic"
        )
    if selected == "heuristic":
        return HeuristicPlanner()
    if selected == "groq":
        return GroqPlanner()
    if GROQ_API_KEY:
        return GroqPlanner()
    return HeuristicPlanner()


def planner_status() -> dict[str, Any]:
    mode = (AGENT_PLANNER or "auto").strip().lower()
    if mode == "heuristic":
        configured = "heuristic"
    elif mode == "groq":
        configured = "groq"
    else:
        configured = "groq" if GROQ_API_KEY else "heuristic"
    return {
        "mode": mode,
        "configured_planner": configured,
        "groq_model": GROQ_MODEL,
        "llm_available": bool(GROQ_API_KEY),
        "llm_will_run": configured == "groq" and bool(GROQ_API_KEY),
    }
