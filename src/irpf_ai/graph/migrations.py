"""Migrações de schema do Neo4j: idempotentes, versionadas e registradas no grafo.

Cada migração é uma lista de comandos de schema (`CREATE ... IF NOT EXISTS`). Uma migração
aplicada vira um nó `(:SchemaMigration {version, name, checksum, applied_at})`.

- Rodar de novo não faz nada (as já aplicadas são puladas, e os comandos são idempotentes).
- A versão só é registrada depois de os índices ficarem prontos (`db.awaitIndexes`) e de a
  verificação da migração conferir o schema efetivo. Uma execução interrompida (timeout,
  queda) não registra nada e é refeita por inteiro na próxima.
- `migration_status` só lê: não cria nada no schema.
- Editar uma migração já aplicada é erro (o checksum muda): crie uma nova versão.
- O checksum inclui os parâmetros (ex.: dimensão dos vetores). Mudar
  `OPENAI_EMBEDDING_DIMENSIONS` com o índice já criado exige migração nova, que derruba e
  recria o índice, e recarga dos embeddings.

Labels, chaves e índices estão documentados em `docs/adr/0001-modelo-do-grafo.md`.
"""

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, LiteralString, Protocol

from neo4j import Record

from irpf_ai.core.config import Settings
from irpf_ai.core.logging import get_logger

log = get_logger(__name__)

AWAIT_INDEXES_TIMEOUT_S = 300


class SchemaClient(Protocol):
    """O que as migrações usam do `GraphClient` (permite testar falhas com um cliente falso)."""

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Record]: ...

    async def write(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Record]: ...


@dataclass(frozen=True)
class Statement:
    cypher: LiteralString
    params: dict[str, Any]


@dataclass(frozen=True)
class MigrationContext:
    embedding_dimensions: int

    @classmethod
    def from_settings(cls, settings: Settings) -> "MigrationContext":
        return cls(embedding_dimensions=settings.openai_embedding_dimensions)


Verify = Callable[[SchemaClient, MigrationContext], Awaitable[None]]


async def _sem_verificacao(_client: SchemaClient, _ctx: MigrationContext) -> None:
    return None


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    build: Callable[[MigrationContext], Sequence[Statement]]
    # Confere o schema efetivo antes de registrar a versão (`IF NOT EXISTS` não compara opções).
    verify: Verify = _sem_verificacao

    def statements(self, ctx: MigrationContext) -> list[Statement]:
        return list(self.build(ctx))

    def checksum(self, ctx: MigrationContext) -> str:
        payload = json.dumps(
            [[s.cypher, s.params] for s in self.statements(ctx)], sort_keys=True, default=str
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class MigrationStatus:
    version: int
    name: str
    applied: bool


class MigrationChecksumError(RuntimeError):
    """Uma migração já aplicada foi alterada depois de aplicada."""


class MigrationSchemaError(RuntimeError):
    """O schema efetivo não bate com o que a migração pede (ex.: dimensão de índice vetorial)."""


def _s(cypher: LiteralString, **params: Any) -> Statement:
    return Statement(cypher, params)


# ------------------------------------------------------------------ 0001: schema inicial
# Nomes explícitos: `IF NOT EXISTS` compara pelo nome, e a migração fica idempotente.


def _m0001_schema_inicial(ctx: MigrationContext) -> list[Statement]:
    vector_options = {
        "indexConfig": {
            "vector.dimensions": ctx.embedding_dimensions,
            "vector.similarity_function": "cosine",
        }
    }
    return [
        # Grafo 1 (:Normativo): chaves estáveis
        _s(
            "CREATE CONSTRAINT secao_numero IF NOT EXISTS "
            "FOR (n:SecaoDeclaracao) REQUIRE n.numero IS UNIQUE"
        ),
        _s(
            "CREATE CONSTRAINT tipo_documento_codigo IF NOT EXISTS "
            "FOR (n:TipoDocumento) REQUIRE n.codigo IS UNIQUE"
        ),
        _s(
            "CREATE CONSTRAINT tipo_item_codigo IF NOT EXISTS "
            "FOR (n:TipoItem) REQUIRE n.codigo IS UNIQUE"
        ),
        _s(
            "CREATE CONSTRAINT verificacao_codigo IF NOT EXISTS "
            "FOR (n:Verificacao) REQUIRE n.codigo IS UNIQUE"
        ),
        _s("CREATE CONSTRAINT fonte_id IF NOT EXISTS FOR (n:Fonte) REQUIRE n.id IS UNIQUE"),
        _s(
            "CREATE CONSTRAINT dispositivo_id IF NOT EXISTS "
            "FOR (n:Dispositivo) REQUIRE n.id IS UNIQUE"
        ),
        _s(
            "CREATE CONSTRAINT interpretacao_id IF NOT EXISTS "
            "FOR (n:Interpretacao) REQUIRE n.id IS UNIQUE"
        ),
        _s("CREATE CONSTRAINT trecho_id IF NOT EXISTS FOR (n:Trecho) REQUIRE n.id IS UNIQUE"),
        # Grafo 2 (:Contribuinte): chaves estáveis
        _s("CREATE CONSTRAINT dossie_id IF NOT EXISTS FOR (n:Dossie) REQUIRE n.id IS UNIQUE"),
        _s(
            "CREATE CONSTRAINT pessoa_fisica_id_pseudonimo IF NOT EXISTS "
            "FOR (n:PessoaFisica) REQUIRE n.id_pseudonimo IS UNIQUE"
        ),
        _s(
            "CREATE CONSTRAINT pessoa_juridica_cnpj IF NOT EXISTS "
            "FOR (n:PessoaJuridica) REQUIRE n.cnpj IS UNIQUE"
        ),
        _s(
            "CREATE CONSTRAINT documento_hash IF NOT EXISTS "
            "FOR (n:Documento) REQUIRE n.hash IS UNIQUE"
        ),
        _s(
            "CREATE CONSTRAINT item_patrimonial_id IF NOT EXISTS "
            "FOR (n:ItemPatrimonial) REQUIRE n.id IS UNIQUE"
        ),
        _s("CREATE CONSTRAINT saldo_id IF NOT EXISTS FOR (n:Saldo) REQUIRE n.id IS UNIQUE"),
        _s("CREATE CONSTRAINT movimento_id IF NOT EXISTS FOR (n:Movimento) REQUIRE n.id IS UNIQUE"),
        _s(
            "CREATE CONSTRAINT fato_fiscal_id IF NOT EXISTS "
            "FOR (n:FatoFiscal) REQUIRE n.id IS UNIQUE"
        ),
        _s(
            "CREATE CONSTRAINT apontamento_id IF NOT EXISTS "
            "FOR (n:Apontamento) REQUIRE n.id IS UNIQUE"
        ),
        # Índices de busca e de junção entre os grafos (códigos estáveis, nota técnica 7.1)
        _s(
            "CREATE INDEX dispositivo_referencia IF NOT EXISTS "
            "FOR (n:Dispositivo) ON (n.referencia)"
        ),
        _s(
            "CREATE INDEX interpretacao_referencia IF NOT EXISTS "
            "FOR (n:Interpretacao) ON (n.referencia)"
        ),
        _s("CREATE INDEX normativo_status IF NOT EXISTS FOR (n:Normativo) ON (n.status)"),
        _s("CREATE INDEX documento_tipo_codigo IF NOT EXISTS FOR (n:Documento) ON (n.tipo_codigo)"),
        _s(
            "CREATE INDEX item_patrimonial_tipo_codigo IF NOT EXISTS "
            "FOR (n:ItemPatrimonial) ON (n.tipo_codigo)"
        ),
        _s(
            "CREATE INDEX apontamento_verificacao_codigo IF NOT EXISTS "
            "FOR (n:Apontamento) ON (n.verificacao_codigo)"
        ),
        # Vetoriais (cosine; dimensão de OPENAI_EMBEDDING_DIMENSIONS)
        _s(
            "CREATE VECTOR INDEX trecho_embedding IF NOT EXISTS "
            "FOR (n:Trecho) ON (n.embedding) OPTIONS $options",
            options=vector_options,
        ),
        _s(
            "CREATE VECTOR INDEX tipo_documento_embedding IF NOT EXISTS "
            "FOR (n:TipoDocumento) ON (n.embedding) OPTIONS $options",
            options=vector_options,
        ),
        _s(
            "CREATE VECTOR INDEX tipo_item_embedding IF NOT EXISTS "
            "FOR (n:TipoItem) ON (n.embedding) OPTIONS $options",
            options=vector_options,
        ),
        # Full-text para busca híbrida (códigos, números, termos exatos)
        _s(
            "CREATE FULLTEXT INDEX trecho_texto IF NOT EXISTS "
            "FOR (n:Trecho) ON EACH [n.texto] OPTIONS $options",
            options={"indexConfig": {"fulltext.analyzer": "brazilian"}},
        ),
    ]


VECTOR_INDEXES = ("trecho_embedding", "tipo_documento_embedding", "tipo_item_embedding")


async def _verificar_vetoriais(client: SchemaClient, ctx: MigrationContext) -> None:
    """Dimensão e similaridade efetivas dos índices vetoriais.

    `CREATE ... IF NOT EXISTS` compara só o nome: um índice criado antes com outra dimensão
    (execução interrompida e retomada com outro `OPENAI_EMBEDDING_DIMENSIONS`) seria mantido
    em silêncio.
    """
    records = await client.read(
        "SHOW INDEXES YIELD name, type, options WHERE name IN $names RETURN name, type, options",
        {"names": list(VECTOR_INDEXES)},
    )
    encontrados = {str(r["name"]): r for r in records}
    problemas: list[str] = []
    for name in VECTOR_INDEXES:
        record = encontrados.get(name)
        if record is None or record["type"] != "VECTOR":
            problemas.append(f"{name}: ausente ou não vetorial")
            continue
        config = (record["options"] or {}).get("indexConfig", {})
        dimensoes = config.get("vector.dimensions")
        similaridade = str(config.get("vector.similarity_function", "")).lower()
        if dimensoes != ctx.embedding_dimensions:
            problemas.append(f"{name}: {dimensoes} dimensões, esperado {ctx.embedding_dimensions}")
        if similaridade != "cosine":
            problemas.append(f"{name}: similaridade {similaridade}, esperado cosine")
    if problemas:
        msg = (
            "índices vetoriais não batem com a migração (derrube-os ou crie uma migração "
            "nova): " + "; ".join(problemas)
        )
        raise MigrationSchemaError(msg)


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "schema_inicial", _m0001_schema_inicial, verify=_verificar_vetoriais),
)


# ------------------------------------------------------------------ execução

_BOOTSTRAP: LiteralString = (
    "CREATE CONSTRAINT schema_migration_version IF NOT EXISTS "
    "FOR (n:SchemaMigration) REQUIRE n.version IS UNIQUE"
)


def _validate(migrations: Sequence[Migration]) -> None:
    versions = [m.version for m in migrations]
    if versions != sorted(set(versions)):
        msg = "versões de migração precisam ser únicas e crescentes"
        raise ValueError(msg)


async def _applied(client: SchemaClient) -> dict[int, str]:
    records = await client.read(
        "MATCH (m:SchemaMigration) RETURN m.version AS version, m.checksum AS checksum"
    )
    return {int(r["version"]): str(r["checksum"]) for r in records}


async def migration_status(
    client: SchemaClient,
    ctx: MigrationContext,
    migrations: Sequence[Migration] = MIGRATIONS,
) -> list[MigrationStatus]:
    """Só leitura: em banco vazio, tudo aparece pendente e o schema não muda."""
    applied = await _applied(client)
    return [MigrationStatus(m.version, m.name, m.version in applied) for m in migrations]


async def apply_migrations(
    client: SchemaClient,
    ctx: MigrationContext,
    migrations: Sequence[Migration] = MIGRATIONS,
) -> list[int]:
    """Aplica as pendentes, em ordem. Devolve as versões aplicadas nesta execução."""
    _validate(migrations)
    await client.write(_BOOTSTRAP)
    applied = await _applied(client)

    for migration in migrations:
        checksum = migration.checksum(ctx)
        if migration.version in applied and applied[migration.version] != checksum:
            msg = (
                f"migração {migration.version} ({migration.name}) mudou depois de aplicada; "
                "crie uma nova versão em vez de editar a antiga"
            )
            raise MigrationChecksumError(msg)

    done: list[int] = []
    for migration in migrations:
        if migration.version in applied:
            continue
        log.info("migracao_aplicando", version=migration.version, name=migration.name)
        # Comando de schema não pode dividir transação com escrita: um por transação.
        for statement in migration.statements(ctx):
            await client.write(statement.cypher, statement.params)
        # Registrar só com os índices prontos e o schema conferido: se a espera estourar ou a
        # verificação falhar, nada é registrado e a próxima execução refaz a migração.
        await client.write(
            "CALL db.awaitIndexes($timeout)",
            {"timeout": AWAIT_INDEXES_TIMEOUT_S},
            timeout_s=AWAIT_INDEXES_TIMEOUT_S + 10,
        )
        await migration.verify(client, ctx)
        await client.write(
            "MERGE (m:SchemaMigration {version: $version}) "
            "ON CREATE SET m.name = $name, m.checksum = $checksum, m.applied_at = datetime()",
            {
                "version": migration.version,
                "name": migration.name,
                "checksum": migration.checksum(ctx),
            },
        )
        done.append(migration.version)

    log.info("migracoes_ok", aplicadas=done, total=len(migrations))
    return done
