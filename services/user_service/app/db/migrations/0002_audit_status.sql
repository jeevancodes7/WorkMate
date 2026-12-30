-- Two-phase audit write: PENDING at request-entry -> COMPLETE exactly once.
-- "Immutable" means once a row reaches COMPLETE it is never touched again
-- (enforced by the trigger below) -- NOT that every row is written exactly
-- once. The single PENDING->COMPLETE transition is the one sanctioned mutation.

ALTER TABLE audit_log
    ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'COMPLETE')),
    ADD COLUMN IF NOT EXISTS response_category CHAR(1)
        CHECK (response_category IN ('A', 'B', 'C', 'D', 'E')),
    ADD COLUMN IF NOT EXISTS ai_confidence_status TEXT
        CHECK (ai_confidence_status IN ('VERIFIED', 'UNVERIFIED')),
    ADD COLUMN IF NOT EXISTS escalation_status TEXT,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

-- authorization_result (existing, free-text NOT NULL) captures the RBAC
-- outcome ("PENDING" placeholder at creation, "ALLOWED"/"DENIED" once known
-- at completion) -- a distinct concept from `status`, the write-lifecycle
-- state. Not renamed/merged in this migration.

CREATE OR REPLACE FUNCTION audit_log_enforce_immutability() RETURNS TRIGGER AS $$
BEGIN
    IF OLD.status = 'COMPLETE' THEN
        RAISE EXCEPTION 'audit_log record % is COMPLETE and immutable', OLD.id
            USING ERRCODE = '23514';
    END IF;
    NEW.updated_at := now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_audit_log_immutable ON audit_log;
CREATE TRIGGER trg_audit_log_immutable
    BEFORE UPDATE ON audit_log
    FOR EACH ROW
    EXECUTE FUNCTION audit_log_enforce_immutability();