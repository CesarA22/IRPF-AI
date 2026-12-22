"""Documentos recebidos pela ingestão (POST /v1/documents, #5).

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "documentos",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("hash_sha256", sa.Text(), nullable=False),
        sa.Column("dossie_id", sa.Text(), nullable=False),
        sa.Column("origem", sa.Text(), nullable=False),
        sa.Column("mime", sa.Text(), nullable=False),
        sa.Column("ano_calendario", sa.Integer(), nullable=True),
        sa.Column("metadados", postgresql.JSONB(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("total_paginas", sa.Integer(), nullable=False),
        sa.Column(
            "recebido_em",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "extracao_status",
            sa.Text(),
            server_default=sa.text("'aguardando_grafo'"),
            nullable=False,
        ),
        sa.Column("extracao_atualizada_em", sa.DateTime(timezone=True), nullable=True),
        # op.f(): nome final, sem o prefixo repetido pela naming convention (#89).
        sa.CheckConstraint(
            "extracao_status IN "
            "('aguardando_grafo', 'pendente', 'em_andamento', 'concluida', 'erro')",
            name=op.f("ck_documentos_extracao_status_valido"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_documentos"),
        sa.UniqueConstraint("hash_sha256", name="uq_documentos_hash_sha256"),
    )
    op.create_index("ix_documentos_dossie_id", "documentos", ["dossie_id"])
    op.create_index(
        "ix_documentos_extracao_status_recebido_em",
        "documentos",
        ["extracao_status", "recebido_em"],
    )
    op.create_table(
        "documento_paginas",
        sa.Column("documento_id", sa.Text(), nullable=False),
        sa.Column("numero", sa.Integer(), nullable=False),
        sa.Column("texto", sa.Text(), nullable=False),
        sa.Column("confianca_ocr", sa.Float(), nullable=True),
        # op.f(): nome final, sem o prefixo repetido pela naming convention (#89).
        sa.CheckConstraint(
            "confianca_ocr IS NULL OR (confianca_ocr >= 0 AND confianca_ocr <= 1)",
            name=op.f("ck_documento_paginas_confianca_valida"),
        ),
        sa.ForeignKeyConstraint(
            ["documento_id"],
            ["documentos.id"],
            name="fk_documento_paginas_documento_id_documentos",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("documento_id", "numero", name="pk_documento_paginas"),
    )


def downgrade() -> None:
    op.drop_table("documento_paginas")
    op.drop_index("ix_documentos_extracao_status_recebido_em", table_name="documentos")
    op.drop_index("ix_documentos_dossie_id", table_name="documentos")
    op.drop_table("documentos")
