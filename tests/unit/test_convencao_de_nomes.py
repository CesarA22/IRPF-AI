"""Convenção de nomes dos CHECK (#89): nome curto e nome completo chegam ao mesmo resultado."""

import re

from sqlalchemy import CheckConstraint, Column, Integer, MetaData, Table
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from irpf_ai.db.models import metadata


def _checks(tabela: Table) -> list[str]:
    ddl = str(CreateTable(tabela).compile(dialect=postgresql.dialect()))
    return re.findall(r"CONSTRAINT (\w+) CHECK", ddl)


def test_nome_curto_e_completo_convergem_sem_prefixo_dobrado() -> None:
    tabela = Table(
        "pedido",
        MetaData(naming_convention=metadata.naming_convention),
        Column("x", Integer),
        CheckConstraint("x > 0", name="positivo"),  # como nos modelos
        CheckConstraint("x < 9", name="ck_pedido_pequeno"),  # como na 0001 e na 0002
    )

    assert sorted(_checks(tabela)) == ["ck_pedido_pequeno", "ck_pedido_positivo"]


def test_todos_os_checks_dos_modelos_tem_um_prefixo_so() -> None:
    nomes = [(t.name, nome) for t in metadata.sorted_tables for nome in _checks(t)]

    assert len(nomes) == 14
    for tabela, nome in nomes:
        assert nome.startswith(f"ck_{tabela}_")
        assert not nome.startswith(f"ck_{tabela}_ck_{tabela}_")
