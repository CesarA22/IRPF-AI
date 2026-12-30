"""Contas (`usuarios`) e a auditoria delas (`auditoria_contas`): #201, ADR 0015.

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _agora(nome: str) -> sa.Column[object]:
    return sa.Column(
        nome, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    # CHECK com op.f(): nome final, sem o prefixo repetido pela naming convention (#89).
    op.create_table(
        "usuarios",
        sa.Column("id", sa.Text(), nullable=False),  # id_opaco()
        sa.Column("usuario", sa.Text(), nullable=False),  # o login canônico, em minúsculas
        sa.Column("nome", sa.Text(), nullable=False),
        sa.Column("papel", sa.Text(), nullable=False),
        sa.Column("ativa", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "troca_de_senha_obrigatoria",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        # argon2id da NFKC da senha (ADR 0015): nunca sai da api.
        sa.Column("senha_hash", sa.Text(), nullable=False),
        sa.Column("senha_temporaria_expira_em", sa.DateTime(timezone=True), nullable=True),
        # A versão de sessão da conta: subir invalida todas as sessões dela (decisão do Maestro
        # na #201: no Postgres, na mesma transação da mudança e da auditoria).
        sa.Column("versao_sessao", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        _agora("criada_em"),
        sa.Column("ultimo_acesso_em", sa.DateTime(timezone=True), nullable=True),
        sa.Column("senha_alterada_em", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("id ~ '^[0-9a-f]{32}$'", name=op.f("ck_usuarios_id_valido")),
        sa.CheckConstraint(
            "usuario ~ '^[a-z0-9._-]{3,64}$'", name=op.f("ck_usuarios_usuario_valido")
        ),
        sa.CheckConstraint(
            "char_length(nome) BETWEEN 1 AND 120", name=op.f("ck_usuarios_nome_valido")
        ),
        sa.CheckConstraint("papel IN ('admin', 'usuario')", name=op.f("ck_usuarios_papel_valido")),
        sa.CheckConstraint(
            "senha_temporaria_expira_em IS NULL OR troca_de_senha_obrigatoria",
            name=op.f("ck_usuarios_temporaria_exige_troca"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_usuarios"),
        sa.UniqueConstraint("usuario", name="uq_usuarios_usuario"),
    )
    # Só de inclusão (ADR 0015). Nunca a senha, o hash, o token nem o login digitado numa falha.
    op.create_table(
        "auditoria_contas",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        _agora("criado_em"),
        sa.Column("evento", sa.Text(), nullable=False),
        sa.Column("ator_id", sa.Text(), nullable=True),  # nulo: o sistema ou ninguém identificado
        sa.Column("alvo_id", sa.Text(), nullable=True),
        sa.Column("campos", postgresql.JSONB(), nullable=True),  # usuario_alterado: só os nomes
        sa.CheckConstraint(
            "evento IN ('login', 'login_falhou', 'logout', 'senha_trocada', 'senha_redefinida', "
            "'usuario_criado', 'usuario_alterado', 'sessoes_invalidadas', 'conversa_exportada')",
            name=op.f("ck_auditoria_contas_evento_valido"),
        ),
        sa.ForeignKeyConstraint(
            ["ator_id"], ["usuarios.id"], name="fk_auditoria_contas_ator_id_usuarios"
        ),
        sa.ForeignKeyConstraint(
            ["alvo_id"], ["usuarios.id"], name="fk_auditoria_contas_alvo_id_usuarios"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_auditoria_contas"),
    )
    op.create_index("ix_auditoria_contas_criado_em", "auditoria_contas", ["criado_em"])
    op.create_index("ix_auditoria_contas_alvo_id", "auditoria_contas", ["alvo_id"])


def downgrade() -> None:
    op.drop_index("ix_auditoria_contas_alvo_id", table_name="auditoria_contas")
    op.drop_index("ix_auditoria_contas_criado_em", table_name="auditoria_contas")
    op.drop_table("auditoria_contas")
    op.drop_table("usuarios")
