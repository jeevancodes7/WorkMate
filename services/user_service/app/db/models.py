"""ORM models: Session, AuditRecord. No employee models here -- those belong to the synced HR DB (see
data/employee_repository.py), read-only, never written from this platform."""
from sqlalchemy import CHAR, BigInteger, Column, DateTime, MetaData, String, Table, Text, func

metadata = MetaData()

audit_log = Table(
    "audit_log",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("user_id", String, nullable=False),
    Column("employee_id_queried", String),
    Column("correlation_id", String, nullable=False),
    Column("prompt", Text),
    Column("authorization_result", String, nullable=False),
    Column("source_system", String),
    Column("response", Text),
    Column("status", String, nullable=False, server_default="PENDING"),
    Column("response_category", CHAR(1)),
    Column("ai_confidence_status", String),
    Column("escalation_status", String),
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), server_default=func.now()),
)