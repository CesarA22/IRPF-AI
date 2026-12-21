import pytest

from irpf_ai.graph.migrations import (
    MIGRATIONS,
    Migration,
    MigrationContext,
    Statement,
    _validate,
)

CTX = MigrationContext(embedding_dimensions=1536)


def test_versoes_unicas_e_crescentes() -> None:
    _validate(MIGRATIONS)
    dummy = Migration(1, "x", lambda _ctx: [])
    with pytest.raises(ValueError, match="únicas e crescentes"):
        _validate([dummy, dummy])
    with pytest.raises(ValueError, match="únicas e crescentes"):
        _validate([Migration(2, "b", lambda _ctx: []), Migration(1, "a", lambda _ctx: [])])


def test_checksum_estavel_e_sensivel_aos_parametros() -> None:
    migration = MIGRATIONS[0]
    assert migration.checksum(CTX) == migration.checksum(CTX)
    assert migration.checksum(CTX) != migration.checksum(MigrationContext(768))


def test_comandos_sao_idempotentes_e_parametrizados() -> None:
    for migration in MIGRATIONS:
        for statement in migration.statements(CTX):
            assert isinstance(statement, Statement)
            assert "IF NOT EXISTS" in statement.cypher
            assert "1536" not in statement.cypher  # dimensão vai por parâmetro


def test_dimensao_vem_do_contexto() -> None:
    vetoriais = [s for s in MIGRATIONS[0].statements(CTX) if "VECTOR INDEX" in s.cypher]
    assert len(vetoriais) == 3
    for statement in vetoriais:
        assert statement.params["options"]["indexConfig"]["vector.dimensions"] == 1536
