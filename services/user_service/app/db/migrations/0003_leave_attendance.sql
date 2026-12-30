-- Leave + Attendance schema, userservice's own read-write DB (NOT the synced
-- HR DB). Backs the mock greytHR integration layer (app/data/leave_repository.py,
-- attendance_repository.py) -- real, stateful tables standing in for a real
-- third-party HRMS until one is actually wired up. employee_no is a plain
-- validated string here, never a real FK into the separate synced HR
-- database (same convention as audit_log.employee_id_queried) -- existence
-- is checked with a live lookup at write time, not a DB constraint.
--
-- Every table is prefixed hrms_ -- confirmed via a live \dt against the
-- local dev Postgres that this same physical instance/database also hosts
-- the real synced-HR replica's OWN "attendance_records"/"holiday_calendar"
-- tables (part of the Wave app's schema, unrelated to this platform, read
-- via the separate read-only SYNCED_HR_DB_URL engine) -- an unprefixed name
-- here would collide with those. The prefix also makes the "this is the
-- mock/simulated HRMS integration layer" boundary explicit at the schema
-- level, not just in a docstring.

CREATE TABLE IF NOT EXISTS hrms_leave_types (
    name TEXT PRIMARY KEY,
    default_annual_days NUMERIC(5,1) NOT NULL,
    requires_approval BOOLEAN NOT NULL DEFAULT TRUE
);

INSERT INTO hrms_leave_types (name, default_annual_days, requires_approval) VALUES
    ('earned_leave', 18, TRUE),
    ('sick_leave', 12, TRUE),
    ('casual_leave', 6, TRUE)
ON CONFLICT (name) DO NOTHING;

CREATE TABLE IF NOT EXISTS hrms_leave_balances (
    id BIGSERIAL PRIMARY KEY,
    employee_no TEXT NOT NULL,
    leave_type TEXT NOT NULL REFERENCES hrms_leave_types(name),
    year INTEGER NOT NULL,
    granted NUMERIC(5,1) NOT NULL,
    consumed NUMERIC(5,1) NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (employee_no, leave_type, year)
);

CREATE TABLE IF NOT EXISTS hrms_leave_requests (
    id BIGSERIAL PRIMARY KEY,
    employee_no TEXT NOT NULL,
    leave_type TEXT NOT NULL REFERENCES hrms_leave_types(name),
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    session TEXT NOT NULL DEFAULT 'full_day'
        CHECK (session IN ('full_day', 'first_half', 'second_half')),
    days_count NUMERIC(5,1) NOT NULL,
    reason TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'CANCELLED', 'WITHDRAWN')),
    approver_employee_no TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_hrms_leave_requests_employee_no ON hrms_leave_requests(employee_no);

CREATE TABLE IF NOT EXISTS hrms_holidays (
    id BIGSERIAL PRIMARY KEY,
    holiday_date DATE NOT NULL,
    name TEXT NOT NULL,
    location TEXT
);

CREATE TABLE IF NOT EXISTS hrms_attendance_records (
    id BIGSERIAL PRIMARY KEY,
    employee_no TEXT NOT NULL,
    attendance_date DATE NOT NULL,
    status TEXT NOT NULL
        CHECK (status IN ('present', 'absent', 'half_day', 'on_leave', 'holiday', 'weekend')),
    check_in TIME,
    check_out TIME,
    working_hours NUMERIC(4,2),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (employee_no, attendance_date)
);
CREATE INDEX IF NOT EXISTS idx_hrms_attendance_records_employee_no ON hrms_attendance_records(employee_no);

CREATE TABLE IF NOT EXISTS hrms_regularization_requests (
    id BIGSERIAL PRIMARY KEY,
    employee_no TEXT NOT NULL,
    attendance_date DATE NOT NULL,
    requested_check_in TIME,
    requested_check_out TIME,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'WITHDRAWN')),
    approver_employee_no TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_hrms_regularization_requests_employee_no ON hrms_regularization_requests(employee_no);
