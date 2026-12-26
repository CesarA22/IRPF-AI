from typing import Any

import pytest

from irpf_ai.graph.migrations import (
    MIGRATIONS,
    VECTOR_INDEXES,
    Migration,
    MigrationContext,
    MigrationSchemaError,
    Statement,
    _validate,
    apply_migrations,
    migration_status,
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


# ------------------------------------------------- execução com cliente falso (revisão do #26)


class _FakeClient:
    """Guarda as escritas e simula o grafo só no que as migrações leem."""

    def __init__(self, *, dimensoes: int = 1536, falhas_await: int = 0) -> None:
        self.writes: list[str] = []
        self.applied: dict[int, str] = {}
        self.dimensoes = dimensoes
        self.falhas_await = falhas_await

    async def read(self, cypher: str, params: Any = None, *, timeout_s: Any = None) -> list[Any]:
        if cypher.startswith("MATCH (m:SchemaMigration)"):
            return [{"version": v, "checksum": c} for v, c in self.applied.items()]
        if cypher.startswith("SHOW INDEXES"):
            config = {"vector.dimensions": self.dimensoes, "vector.similarity_function": "COSINE"}
            return [
                {"name": name, "type": "VECTOR", "options": {"indexConfig": config}}
                for name in VECTOR_INDEXES
            ]
        raise AssertionError(cypher)

    async def write(self, cypher: str, params: Any = None, *, timeout_s: Any = None) -> list[Any]:
        self.writes.append(cypher)
        if cypher.startswith("CALL db.awaitIndexes") and self.falhas_await:
            self.falhas_await -= 1
            raise TimeoutError
        if cypher.startswith("MERGE (m:SchemaMigration"):
            self.applied[params["version"]] = params["checksum"]
        return []


def _registrou(client: _FakeClient) -> bool:
    return any(w.startswith("MERGE (m:SchemaMigration") for w in client.writes)


async def test_status_so_le_e_mostra_tudo_pendente() -> None:
    client = _FakeClient()

    status = await migration_status(client, CTX)

    assert client.writes == []
    assert [s.applied for s in status] == [False] * len(MIGRATIONS)


async def test_timeout_na_espera_dos_indices_nao_registra_e_a_retentativa_aplica() -> None:
    client = _FakeClient(falhas_await=1)

    with pytest.raises(TimeoutError):
        await apply_migrations(client, CTX)
    assert not _registrou(client)
    assert client.applied == {}

    assert await apply_migrations(client, CTX) == [1]
    assert client.applied == {1: MIGRATIONS[0].checksum(CTX)}
    espera = client.writes.index(next(w for w in client.writes[::-1] if "awaitIndexes" in w))
    registro = client.writes.index(next(w for w in client.writes if w.startswith("MERGE")))
    assert espera < registro


async def test_indice_vetorial_com_outra_dimensao_falha_sem_registrar() -> None:
    client = _FakeClient(dimensoes=768)

    with pytest.raises(MigrationSchemaError, match="768 dimensões, esperado 1536"):
        await apply_migrations(client, CTX)
    assert not _registrou(client)

    with pytest.raises(MigrationSchemaError):
        await apply_migrations(client, CTX)  # a próxima execução não "passa" em silêncio
