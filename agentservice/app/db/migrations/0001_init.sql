CREATE TABLE IF NOT EXISTS evaluation_runs (
    id BIGSERIAL PRIMARY KEY,
    agent_name TEXT NOT NULL,
    dataset TEXT NOT NULL,
    pass_count INT NOT NULL,
    fail_count INT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- LangGraph checkpoint tables are created by langgraph-checkpoint-postgres
-- at startup; not hand-defined here.
