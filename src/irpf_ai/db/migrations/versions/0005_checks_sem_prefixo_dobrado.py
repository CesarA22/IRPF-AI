"""CHECK constraints da 0001 e da 0002 sem o prefixo dobrado (#89).

As duas migrações passavam o nome completo (`ck_<tabela>_<nome>`) e a naming convention punha
o prefixo de novo (`ck_chat_audit_ck_chat_audit_status_valido`). A convenção agora não repete
o prefixo (`models._nome_do_check`), então um banco novo já nasce com os nomes certos; nos
bancos que já existem, esta revisão renomeia. Idempotente: só renomeia o que existe com o nome
antigo, no schema corrente.

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (tabela, nome dobrado, nome certo): constantes daqui, nunca entrada externa.
RENOMEAR: tuple[tuple[str, str, str], ...] = (
    ("chat_audit", "ck_chat_audit_ck_chat_audit_status_valido", "ck_chat_audit_status_valido"),
    ("eval_run", "ck_eval_run_ck_eval_run_alvo_valido", "ck_eval_run_alvo_valido"),
    (
        "chat_feedback",
        "ck_chat_feedback_ck_chat_feedback_avaliacao_valida",
        "ck_chat_feedback_avaliacao_valida",
    ),
)


def _renomear_se_existir(tabela: str, de: str, para: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_constraint c
                JOIN pg_class t ON t.oid = c.conrelid
                JOIN pg_namespace n ON n.oid = t.relnamespace
                WHERE n.nspname = current_schema() AND t.relname = '{tabela}'
                  AND c.conname = '{de}'
            ) THEN
                ALTER TABLE {tabela} RENAME CONSTRAINT {de} TO {para};
            END IF;
        END $$;
        """  # noqa: S608 (identificadores das constantes acima)
    )


def upgrade() -> None:
    for tabela, dobrado, certo in RENOMEAR:
        _renomear_se_existir(tabela, dobrado, certo)


def downgrade() -> None:
    for tabela, dobrado, certo in RENOMEAR:
        _renomear_se_existir(tabela, certo, dobrado)
