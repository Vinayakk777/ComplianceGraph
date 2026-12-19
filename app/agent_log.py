from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from psycopg.types.json import Jsonb

from app.db import connect


def _json_safe(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    try:
        json.dumps(value)
        return value
    except TypeError:
        return str(value)


class TraceStore:
    """Persist agent runs and per-step decisions.

    Trace writes use a dedicated autocommit connection. A logging failure is
    recorded as a warning and never prevents the agent from answering.
    """

    def __init__(self, conn=None) -> None:
        self._conn = conn
        self._owns_conn = conn is None
        self.warning: str | None = None
        if self._conn is None:
            try:
                self._conn = connect()
                self._conn.autocommit = True
            except Exception as exc:  # noqa: BLE001 - logging boundary
                self._conn = None
                self.warning = f"trace database unavailable: {exc}"

    def close(self) -> None:
        if self._owns_conn and self._conn is not None:
            self._conn.close()
            self._conn = None

    def start_run(
        self,
        *,
        question_id: str,
        question: str,
        planner: str,
        model: str | None,
        llm_used: bool,
        max_steps: int,
        metadata: dict[str, Any] | None = None,
    ) -> int | None:
        if self._conn is None:
            return None
        try:
            row = self._conn.execute(
                """
                INSERT INTO agent_runs (
                    question_id, question, planner, model, llm_used,
                    status, max_steps, metadata
                )
                VALUES (%s, %s, %s, %s, %s, 'running', %s, %s)
                RETURNING id
                """,
                (
                    question_id,
                    question,
                    planner,
                    model,
                    llm_used,
                    max_steps,
                    Jsonb(_json_safe(metadata or {})),
                ),
            ).fetchone()
            return int(row["id"])
        except Exception as exc:  # noqa: BLE001 - logging boundary
            self.warning = f"could not write agent run: {exc}"
            return None

    def record_step(
        self,
        *,
        run_id: int | None,
        question_id: str,
        step_number: int,
        tool_called: str | None,
        arguments: dict[str, Any],
        reasoning: str,
        result_summary: str,
        result_status: str,
        result_payload: dict[str, Any],
    ) -> None:
        if self._conn is None or run_id is None:
            return
        try:
            self._conn.execute(
                """
                INSERT INTO agent_steps (
                    run_id, question_id, step_number, tool_called, arguments,
                    reasoning, result_summary, result_status, result_payload
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    run_id,
                    question_id,
                    step_number,
                    tool_called,
                    Jsonb(_json_safe(arguments)),
                    reasoning,
                    result_summary,
                    result_status,
                    Jsonb(_json_safe(result_payload)),
                ),
            )
        except Exception as exc:  # noqa: BLE001 - logging boundary
            self.warning = f"could not write agent step {step_number}: {exc}"

    def finish_run(
        self,
        *,
        run_id: int | None,
        status: str,
        reason: str | None,
        steps_used: int,
        evidence_count: int,
        answer: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if self._conn is None or run_id is None:
            return
        try:
            self._conn.execute(
                """
                UPDATE agent_runs SET
                    status = %s,
                    reason = %s,
                    steps_used = %s,
                    evidence_count = %s,
                    answer = %s,
                    metadata = metadata || %s,
                    finished_at = now()
                WHERE id = %s
                """,
                (
                    status,
                    reason,
                    steps_used,
                    evidence_count,
                    answer,
                    Jsonb(_json_safe(metadata or {})),
                    run_id,
                ),
            )
        except Exception as exc:  # noqa: BLE001 - logging boundary
            self.warning = f"could not finish agent run: {exc}"


def load_trace(run_id: int, *, conn=None) -> dict[str, Any] | None:
    owns_conn = conn is None
    conn = conn or connect()
    try:
        run = conn.execute(
            "SELECT * FROM agent_runs WHERE id = %s", (run_id,)
        ).fetchone()
        if run is None:
            return None
        steps = conn.execute(
            """
            SELECT *
            FROM agent_steps
            WHERE run_id = %s
            ORDER BY step_number
            """,
            (run_id,),
        ).fetchall()
        payload = dict(run)
        payload["steps"] = [dict(step) for step in steps]
        return payload
    finally:
        if owns_conn:
            conn.close()


def list_recent_runs(*, limit: int = 20, conn=None) -> list[dict[str, Any]]:
    owns_conn = conn is None
    conn = conn or connect()
    try:
        rows = conn.execute(
            """
            SELECT id, question_id, question, planner, llm_used, status,
                   reason, steps_used, evidence_count, created_at, finished_at
            FROM agent_runs
            ORDER BY id DESC
            LIMIT %s
            """,
            (max(1, min(int(limit), 100)),),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        if owns_conn:
            conn.close()
