"""POST /v1/documents (#5) contra Postgres (schema exclusivo) e Neo4j reais."""

import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from neo4j import GraphDatabase
from pydantic import SecretStr

from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.api.deps import get_graph
from irpf_ai.core.config import Settings
from irpf_ai.db import migrate
from tests.integration.conftest import Neo4jConn, postgres_sql

pytestmark = pytest.mark.integration

TOKEN = "token-de-ingestao-de-teste-com-32-caracteres"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
CPF = "529.982.247-25"
CPF_DIGITOS = "52998224725"


@pytest.fixture
def ids() -> dict[str, str]:
    """Dossiê e hash únicos: o Neo4j pode ser compartilhado entre testes."""
    return {"dossie": f"CT-{uuid.uuid4().hex[:8]}", "hash": uuid.uuid4().hex * 2}


@pytest.fixture
def grafo(neo4j_conn: Neo4jConn, ids: dict[str, str]) -> Iterator[Any]:
    auth = (neo4j_conn.username, neo4j_conn.password)
    with GraphDatabase.driver(neo4j_conn.uri, auth=auth) as driver:
        yield driver
        driver.execute_query(
            "MATCH (n) WHERE (n:Documento AND n.hash = $hash) OR (n:Dossie AND n.id = $dossie) "
            "DETACH DELETE n",
            ids,
        )


@pytest.fixture
def app(postgres_isolado: Settings) -> FastAPI:
    migrate.upgrade(postgres_isolado)
    settings = postgres_isolado.model_copy(update={"ingest_token": SecretStr(TOKEN)})
    return create_app(settings, chat_memory=NoMemory(), chat_audit=NoAudit())


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def _documento(ids: dict[str, str], **mudancas: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "dossie_id": ids["dossie"],
        "origem": f"drive/{ids['dossie']}/informe_{CPF_DIGITOS}.pdf",
        "hash_sha256": ids["hash"].upper(),  # maiúsculas: normalizado para minúsculas
        "mime": "application/pdf",
        "ano_calendario": 2025,
        "paginas": [
            {"numero": 2, "texto": "Rendimentos tributáveis: R$ 1.234,56", "confianca_ocr": 0.91},
            {"numero": 1, "texto": f"Titular {CPF}, recibo nº 1º\x00", "confianca_ocr": 0.97},
        ],
        "metadados": {f"cpf_{CPF_DIGITOS}": CPF, "pasta": "2025"},
    }
    return base | mudancas


def test_primeiro_envio_202_reenvio_200_com_o_mesmo_id(
    client: TestClient, postgres_isolado: Settings, grafo: Any, ids: dict[str, str]
) -> None:
    primeiro = client.post("/v1/documents", json=_documento(ids), headers=AUTH)
    segundo = client.post("/v1/documents", json=_documento(ids), headers=AUTH)

    assert primeiro.status_code == 202
    assert primeiro.json()["status"] == "recebido"
    assert segundo.status_code == 200
    assert segundo.json() == primeiro.json() | {"status": "existente"}
    assert primeiro.json()["hash_sha256"] == ids["hash"]
    assert postgres_sql(postgres_isolado, "SELECT count(*) FROM documentos") == [(1,)]
    assert postgres_sql(
        postgres_isolado,
        "SELECT numero, confianca_ocr FROM documento_paginas ORDER BY numero",
    ) == [(1, 0.97), (2, 0.91)]

    registros, _, _ = grafo.execute_query(
        "MATCH (doc:Documento:Contribuinte {hash: $hash})-[r:INTEGRA]->"
        "(d:Dossie:Contribuinte {id: $dossie}) "
        "RETURN doc.id AS id, doc.paginas AS paginas, doc.ano_calendario AS ano, "
        "d.status AS status_dossie, count(r) AS n",
        ids,
    )
    assert [dict(r) for r in registros] == [
        {
            "id": primeiro.json()["id"],
            "paginas": 2,
            "ano": 2025,
            "status_dossie": "em_analise",
            "n": 1,
        }
    ]


def test_nada_de_cpf_em_claro_no_banco_e_o_texto_fica_como_veio(
    client: TestClient, postgres_isolado: Settings, grafo: Any, ids: dict[str, str]
) -> None:
    client.post("/v1/documents", json=_documento(ids), headers=AUTH)

    [(origem, metadados)] = postgres_sql(
        postgres_isolado, "SELECT origem, metadados::text FROM documentos"
    )
    textos = postgres_sql(postgres_isolado, "SELECT texto FROM documento_paginas ORDER BY numero")
    tudo = json.dumps([origem, metadados, textos], ensure_ascii=False)
    assert CPF not in tudo
    assert CPF_DIGITOS not in tudo
    assert "<cpf:" in origem
    assert "<cpf:" in metadados  # chave e valor
    assert textos[0][0].startswith("Titular <cpf:")
    assert textos[0][0].endswith(", recibo nº 1º")  # sem NFKC e sem o U+0000


def test_mesmo_arquivo_em_outro_dossie_e_409_sem_gravar(
    client: TestClient, postgres_isolado: Settings, grafo: Any, ids: dict[str, str]
) -> None:
    client.post("/v1/documents", json=_documento(ids), headers=AUTH)
    outro = f"{ids['dossie']}-B"

    resposta = client.post("/v1/documents", json=_documento(ids, dossie_id=outro), headers=AUTH)

    assert resposta.status_code == 409
    assert resposta.json()["error"]["code"] == "documento_em_outro_dossie"
    assert postgres_sql(postgres_isolado, "SELECT dossie_id FROM documentos") == [(ids["dossie"],)]
    registros, _, _ = grafo.execute_query(
        "MATCH (d:Dossie {id: $id}) RETURN count(d) AS n", {"id": outro}
    )
    assert registros[0]["n"] == 0


class _GrafoFora:
    async def write(self, *args: Any, **kwargs: Any) -> list[Any]:
        raise ConnectionError("neo4j fora")


def test_grafo_fora_da_503_e_o_reenvio_completa_com_o_mesmo_id(
    app: FastAPI, client: TestClient, postgres_isolado: Settings, grafo: Any, ids: dict[str, str]
) -> None:
    app.dependency_overrides[get_graph] = lambda: _GrafoFora()
    falhou = client.post("/v1/documents", json=_documento(ids), headers=AUTH)
    app.dependency_overrides.clear()

    assert falhou.status_code == 503
    assert falhou.json()["error"]["code"] == "grafo_indisponivel"
    assert falhou.headers["retry-after"] == "30"
    [(documento_id,)] = postgres_sql(postgres_isolado, "SELECT id FROM documentos")

    reenvio = client.post("/v1/documents", json=_documento(ids), headers=AUTH)

    assert reenvio.status_code == 200
    assert reenvio.json()["id"] == documento_id
    registros, _, _ = grafo.execute_query(
        "MATCH (doc:Documento {hash: $hash})-[:INTEGRA]->(:Dossie {id: $dossie}) "
        "RETURN doc.id AS id",
        ids,
    )
    assert [r["id"] for r in registros] == [documento_id]


def test_extrator_le_o_documento_e_reserva_os_pendentes_sem_repetir(
    client: TestClient, postgres_isolado: Settings, grafo: Any, ids: dict[str, str]
) -> None:
    import asyncio

    from irpf_ai.db.documentos import marcar_extracao, obter, reservar_pendentes
    from irpf_ai.db.engine import create_db_engine

    documento_id = client.post("/v1/documents", json=_documento(ids), headers=AUTH).json()["id"]

    async def cenario() -> tuple[Any, list[str], list[str], bool, Any]:
        engine = create_db_engine(postgres_isolado)
        try:
            lido = await obter(engine, documento_id)
            primeira = await reservar_pendentes(engine, limite=10)
            segunda = await reservar_pendentes(engine, limite=10)  # já reservado: nada
            marcado = await marcar_extracao(engine, documento_id, "concluida")
            return lido, primeira, segunda, marcado, await obter(engine, documento_id)
        finally:
            await engine.dispose()

    lido, primeira, segunda, marcado, depois = asyncio.run(cenario())

    assert lido is not None
    assert (lido.dossie_id, lido.hash_sha256, lido.extracao_status) == (
        ids["dossie"],
        ids["hash"],
        "pendente",
    )
    assert [(p.numero, p.confianca_ocr) for p in lido.paginas] == [(1, 0.97), (2, 0.91)]
    assert lido.paginas[0].texto.startswith("Titular <cpf:")
    assert (primeira, segunda, marcado) == ([documento_id], [], True)
    assert depois is not None
    assert depois.extracao_status == "concluida"
