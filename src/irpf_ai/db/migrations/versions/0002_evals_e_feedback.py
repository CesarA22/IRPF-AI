"""Tabelas eval_run e eval_case (evals, #16) e chat_feedback (playground, #15).

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _criado_em() -> sa.Column[datetime]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "eval_run",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        _criado_em(),
        sa.Column("alvo", sa.Text(), nullable=False),
        sa.Column("ambiente", sa.Text(), nullable=False),
        sa.Column("golden", sa.Text(), nullable=False),
        sa.Column("agent_version", sa.Text(), nullable=True),
        sa.Column("versao_carga", sa.Text(), nullable=True),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("acertos", sa.Integer(), nullable=False),
        sa.Column("cobertura_citacao", sa.Float(), nullable=False),
        sa.Column("numeros_divergentes", sa.Integer(), nullable=False),
        sa.Column("abstencoes_corretas", sa.Integer(), nullable=False),
        sa.Column("abstencoes_esperadas", sa.Integer(), nullable=False),
        sa.Column("abstencoes_indevidas", sa.Integer(), nullable=False),
        sa.Column("p50_ms", sa.Float(), nullable=False),
        sa.Column("p95_ms", sa.Float(), nullable=False),
        sa.Column("custo_usd", sa.Float(), nullable=True),
        sa.Column("resumo", postgresql.JSONB(), nullable=False),
        sa.CheckConstraint("alvo IN ('http', 'offline')", name="ck_eval_run_alvo_valido"),
        sa.PrimaryKeyConstraint("id", name="pk_eval_run"),
    )
    op.create_index("ix_eval_run_created_at", "eval_run", ["created_at"])

    op.create_table(
        "eval_case",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("caso_id", sa.Text(), nullable=False),
        sa.Column("acerto", sa.Boolean(), nullable=False),
        sa.Column("abstencao", sa.Text(), nullable=False),
        sa.Column(
            "falhas", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("latencia_ms", sa.Float(), nullable=False),
        sa.Column("erro", sa.Text(), nullable=True),
        sa.Column("abstention_reason", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("request_id", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"], ["eval_run.id"], name="fk_eval_case_run_id_eval_run", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_eval_case"),
        sa.UniqueConstraint("run_id", "caso_id", name="uq_eval_case_run_id_caso_id"),
    )

    op.create_table(
        "chat_feedback",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        _criado_em(),
        sa.Column("request_id", sa.Text(), nullable=False),
        sa.Column("conversation_id", sa.Text(), nullable=False),
        sa.Column("avaliacao", sa.Text(), nullable=False),
        sa.Column("comentario", sa.Text(), nullable=True),
        sa.Column("autor", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "avaliacao IN ('correta', 'incorreta')", name="ck_chat_feedback_avaliacao_valida"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_chat_feedback"),
    )
    op.create_index("ix_chat_feedback_request_id", "chat_feedback", ["request_id"])


def downgrade() -> None:
    op.drop_index("ix_chat_feedback_request_id", table_name="chat_feedback")
    op.drop_table("chat_feedback")
    op.drop_table("eval_case")
    op.drop_index("ix_eval_run_created_at", table_name="eval_run")
    op.drop_table("eval_run")
