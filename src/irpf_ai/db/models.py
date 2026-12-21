"""Tabelas do Postgres (SQLAlchemy Core). Mudança aqui exige revisão nova do Alembic."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    Index,
    MetaData,
    Table,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_name)s",
        "uq": "uq_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "pk": "pk_%(table_name)s",
    }
)

CHAT_STATUS = ("done", "error", "timeout", "disconnected")

# Uma linha por pergunta do chat: transcrição e trilha de auditoria. A pergunta já vem
# sanitizada (CPF pseudonimizado). `result` guarda o AnswerResult inteiro do `done`
# (consultas, citações, verificação, latência por etapa, consumo); as colunas soltas são as
# que se filtram e agregam.
chat_audit = Table(
    "chat_audit",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("evento_id", Text, nullable=False, unique=True),
    Column("request_id", Text, nullable=False, index=True),
    Column("conversation_id", Text, nullable=False, index=True),
    Column("question", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("error_code", Text),
    Column("answer", Text),
    Column("abstained", Boolean),
    Column("abstention_reason", Text),
    Column("confidence", Float),
    Column("route", JSONB, nullable=False, server_default="[]"),
    Column("cost_usd", Float),
    Column("latency_ms", Float, nullable=False),
    Column("agent_version", Text),
    Column("versao_carga", Text),
    Column("prompt_versions", JSONB),
    Column("result", JSONB),
    CheckConstraint("status IN ('done', 'error', 'timeout', 'disconnected')", name="status_valido"),
    Index("ix_chat_audit_created_at", "created_at"),
)
