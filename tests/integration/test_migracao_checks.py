"""CHECK constraints sem o prefixo dobrado (#89), contra Postgres real em schema exclusivo."""

import re

import pytest
from alembic import command
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from irpf_ai.core.config import Settings
from irpf_ai.db import migrate
from irpf_ai.db.models import metadata
from tests.integration.conftest import postgres_sql

pytestmark = pytest.mark.integration

CERTOS = {
    ("chat_audit", "ck_chat_audit_status_valido"),
    ("eval_run", "ck_eval_run_alvo_valido"),
    ("chat_feedback", "ck_chat_feedback_avaliacao_valida"),
}
DOBRADO = re.compile(r"^(ck|uq|pk|fk|ix)_(\w+?)_\1_\2_")


def _nomes(settings: Settings) -> set[tuple[str, str]]:
    constraints = postgres_sql(
        settings,
        "SELECT t.relname, c.conname FROM pg_constraint c "
        "JOIN pg_class t ON t.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema()",
    )
    indices = postgres_sql(
        settings,
        "SELECT tablename, indexname FROM pg_indexes WHERE schemaname = current_schema()",
    )
    return {(tabela, nome) for tabela, nome in [*constraints, *indices]}


def test_banco_novo_nasce_sem_prefixo_dobrado(postgres_isolado: Settings) -> None:
    migrate.upgrade(postgres_isolado)

    nomes = _nomes(postgres_isolado)

    assert [n for _, n in nomes if DOBRADO.match(n)] == []
    assert nomes >= CERTOS


def test_banco_antigo_e_renomeado_e_a_revisao_e_idempotente(postgres_isolado: Settings) -> None:
    config = migrate.alembic_config(postgres_isolado)
    migrate.upgrade(postgres_isolado)  # até a última: a volta exercita também as mais novas
    command.downgrade(config, "0004")  # volta aos nomes dobrados, como nos bancos já criados
    dobrados = {(t, n) for t, n in _nomes(postgres_isolado) if DOBRADO.match(n)}
    assert {t for t, _ in dobrados} == {"chat_audit", "eval_run", "chat_feedback"}

    command.upgrade(config, "0005")
    command.stamp(config, "0004")  # roda o SQL da 0005 de novo, sobre os nomes já certos
    migrate.upgrade(postgres_isolado)  # nada muda nos nomes

    nomes = _nomes(postgres_isolado)
    assert [n for _, n in nomes if DOBRADO.match(n)] == []
    assert nomes >= CERTOS


def test_convencao_nao_repete_o_prefixo_mesmo_antes_da_0005(postgres_isolado: Settings) -> None:
    """A 0001 e a 0002 passam o nome completo: com a convenção nova, ele não dobra mais."""
    command.upgrade(migrate.alembic_config(postgres_isolado), "0004")

    nomes = _nomes(postgres_isolado)

    assert [n for _, n in nomes if DOBRADO.match(n)] == []
    assert nomes >= CERTOS


def test_checks_dos_modelos_batem_com_os_do_banco_migrado(postgres_isolado: Settings) -> None:
    """Os modelos passam o nome curto e a 0001/0002 o completo: os dois chegam ao mesmo nome."""
    migrate.upgrade(postgres_isolado)
    banco = {
        (tabela, nome)
        for tabela, nome in postgres_sql(
            postgres_isolado,
            "SELECT t.relname, c.conname FROM pg_constraint c "
            "JOIN pg_class t ON t.oid = c.conrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace "
            "WHERE n.nspname = current_schema() AND c.contype = 'c'",
        )
    }

    modelos = set()
    for tabela in metadata.sorted_tables:
        ddl = str(CreateTable(tabela).compile(dialect=postgresql.dialect()))
        modelos |= {(tabela.name, nome) for nome in re.findall(r"CONSTRAINT (\w+) CHECK", ddl)}

    assert len(modelos) == 14
    assert modelos == banco
