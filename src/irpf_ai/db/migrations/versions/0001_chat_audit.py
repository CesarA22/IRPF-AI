"""Tabela chat_audit: transcrição e auditoria de cada pergunta do chat (#6).

Revision ID: 0001
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_audit",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("evento_id", sa.Text(), nullable=False),
        sa.Column("request_id", sa.Text(), nullable=False),
        sa.Column("conversation_id", sa.Text(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("abstained", sa.Boolean(), nullable=True),
        sa.Column("abstention_reason", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column(
            "route", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("cost_usd", sa.Float(), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=False),
        sa.Column("agent_version", sa.Text(), nullable=True),
        sa.Column("versao_carga", sa.Text(), nullable=True),
        sa.Column("prompt_versions", postgresql.JSONB(), nullable=True),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.CheckConstraint(
            "status IN ('done', 'error', 'timeout', 'disconnected')",
            name="ck_chat_audit_status_valido",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_chat_audit"),
        sa.UniqueConstraint("evento_id", name="uq_chat_audit_evento_id"),
    )
    op.create_index("ix_chat_audit_request_id", "chat_audit", ["request_id"])
    op.create_index("ix_chat_audit_conversation_id", "chat_audit", ["conversation_id"])
    op.create_index("ix_chat_audit_created_at", "chat_audit", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_chat_audit_created_at", table_name="chat_audit")
    op.drop_index("ix_chat_audit_request_id", table_name="chat_audit")
    op.drop_index("ix_chat_audit_conversation_id", table_name="chat_audit")
    op.drop_table("chat_audit")
