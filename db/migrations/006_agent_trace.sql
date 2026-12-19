CREATE TABLE IF NOT EXISTS agent_runs (
    id BIGSERIAL PRIMARY KEY,
    question_id TEXT NOT NULL,
    question TEXT NOT NULL,
    planner TEXT NOT NULL,
    model TEXT,
    llm_used BOOLEAN NOT NULL DEFAULT FALSE,
    status TEXT NOT NULL DEFAULT 'running',
    reason TEXT,
    max_steps INTEGER NOT NULL DEFAULT 4,
    steps_used INTEGER NOT NULL DEFAULT 0,
    evidence_count INTEGER NOT NULL DEFAULT 0,
    answer TEXT NOT NULL DEFAULT '',
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    CONSTRAINT agent_runs_status_check
        CHECK (status IN ('running', 'answered', 'abstained', 'error'))
);

CREATE INDEX IF NOT EXISTS agent_runs_question_id_idx
    ON agent_runs (question_id);
CREATE INDEX IF NOT EXISTS agent_runs_created_at_idx
    ON agent_runs (created_at DESC);

CREATE TABLE IF NOT EXISTS agent_steps (
    id BIGSERIAL PRIMARY KEY,
    run_id BIGINT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
    question_id TEXT NOT NULL,
    step_number INTEGER NOT NULL,
    tool_called TEXT,
    arguments JSONB NOT NULL DEFAULT '{}'::jsonb,
    reasoning TEXT NOT NULL DEFAULT '',
    result_summary TEXT NOT NULL DEFAULT '',
    result_status TEXT NOT NULL,
    result_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (run_id, step_number)
);

CREATE INDEX IF NOT EXISTS agent_steps_question_id_idx
    ON agent_steps (question_id, step_number);
CREATE INDEX IF NOT EXISTS agent_steps_tool_called_idx
    ON agent_steps (tool_called);
