"""Conversas, mensagens e compartilhamentos da interface de chat (#59).

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _agora(nome: str) -> sa.Column[object]:
    return sa.Column(
        nome, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    # CHECK com op.f(): nome final. Sem ele, a naming convention (ck_%(table_name)s_...)
    # repetiria o prefixo, como na 0001 e na 0002.
    op.create_table(
        "conversas",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("titulo", sa.Text(), nullable=False),
        sa.Column("titulo_origem", sa.Text(), nullable=False),
        # Turno que gerou o título automático atual: uma geração mais antiga não o substitui.
        sa.Column("titulo_turno", sa.Integer(), nullable=True),
        sa.Column("arquivada", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("excluida_em", sa.DateTime(timezone=True), nullable=True),
        _agora("criada_em"),
        _agora("atualizada_em"),
        sa.CheckConstraint(
            "titulo_origem IN ('provisorio', 'automatico', 'manual')",
            name=op.f("ck_conversas_titulo_origem_valida"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_conversas"),
    )
    op.create_index("ix_conversas_atualizada_em_id", "conversas", ["atualizada_em", "id"])

    op.create_table(
        "mensagens",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("conversa_id", sa.Text(), nullable=False),
        sa.Column("turno_id", sa.Text(), nullable=False),
        sa.Column("papel", sa.Text(), nullable=False),
        sa.Column("conteudo", sa.Text(), nullable=False),
        sa.Column("estado", sa.Text(), nullable=True),
        sa.Column("erro_codigo", sa.Text(), nullable=True),
        sa.Column("request_id", sa.Text(), nullable=True),
        # Tentativa corrente do turno (pergunta): só ela conclui; uma vencida que acorda tarde não.
        sa.Column("tentativa", sa.Text(), nullable=True),
        sa.Column("resultado", postgresql.JSONB(), nullable=True),
        _agora("criada_em"),
        sa.CheckConstraint(
            "papel IN ('user', 'assistant')", name=op.f("ck_mensagens_papel_valido")
        ),
        sa.CheckConstraint(
            "estado IS NULL OR estado IN ('pendente', 'respondida', 'erro', 'interrompida')",
            name=op.f("ck_mensagens_estado_valido"),
        ),
        sa.ForeignKeyConstraint(
            ["conversa_id"],
            ["conversas.id"],
            name="fk_mensagens_conversa_id_conversas",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_mensagens"),
        sa.UniqueConstraint("conversa_id", "turno_id", "papel", name="uq_mensagens_turno"),
    )
    op.create_index("ix_mensagens_conversa_id_id", "mensagens", ["conversa_id", "id"])

    op.create_table(
        "compartilhamentos",
        sa.Column("token", sa.Text(), nullable=False),
        sa.Column("conversa_id", sa.Text(), nullable=False),
        _agora("criado_em"),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversa_id"],
            ["conversas.id"],
            name="fk_compartilhamentos_conversa_id_conversas",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("token", name="pk_compartilhamentos"),
        sa.UniqueConstraint("conversa_id", name="uq_compartilhamentos_conversa_id"),
    )


def downgrade() -> None:
    op.drop_table("compartilhamentos")
    op.drop_index("ix_mensagens_conversa_id_id", table_name="mensagens")
    op.drop_table("mensagens")
    op.drop_index("ix_conversas_atualizada_em_id", table_name="conversas")
    op.drop_table("conversas")
