-- Initial schema for userservice: sessions + audit_log tables.
CREATE TABLE IF NOT EXISTS sessions (
    session_id UUID PRIMARY KEY,
    employee_id TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id BIGSERIAL PRIMARY KEY,
    user_id TEXT NOT NULL,
    employee_id_queried TEXT,
    correlation_id TEXT NOT NULL,
    prompt TEXT,
    authorization_result TEXT NOT NULL,
    source_system TEXT,
    response TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Immutable: no UPDATE/DELETE grants should ever be issued on audit_log.
