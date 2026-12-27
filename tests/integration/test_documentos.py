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
    """Neo4j que cai: na conferência (antes de gravar) ou só na escrita (depois)."""

    def __init__(self, *, na_leitura: bool) -> None:
        self.na_leitura = na_leitura

    async def read(self, *args: Any, **kwargs: Any) -> list[Any]:
        if self.na_leitura:
            raise ConnectionError("neo4j fora")
        return []

    async def write(self, *args: Any, **kwargs: Any) -> list[Any]:
        raise ConnectionError("neo4j fora")


def _status(settings: Settings) -> list[Any]:
    return postgres_sql(settings, "SELECT id, extracao_status FROM documentos")


def test_grafo_fora_na_conferencia_da_503_sem_gravar_nada(
    app: FastAPI, client: TestClient, postgres_isolado: Settings, grafo: Any, ids: dict[str, str]
) -> None:
    app.dependency_overrides[get_graph] = lambda: _GrafoFora(na_leitura=True)
    falhou = client.post("/v1/documents", json=_documento(ids), headers=AUTH)
    app.dependency_overrides.clear()

    assert falhou.status_code == 503
    assert falhou.json()["error"]["code"] == "grafo_indisponivel"
    assert _status(postgres_isolado) == []


def test_grafo_fora_na_escrita_espera_o_grafo_e_o_reenvio_completa(
    app: FastAPI, client: TestClient, postgres_isolado: Settings, grafo: Any, ids: dict[str, str]
) -> None:
    import asyncio

    from irpf_ai.db.documentos import marcar_extracao, reservar_pendentes
    from irpf_ai.db.engine import create_db_engine

    async def no_banco(acao: str, documento_id: str = "") -> Any:
        engine = create_db_engine(postgres_isolado)
        try:
            if acao == "reservar":
                return await reservar_pendentes(engine, limite=10)
            return await marcar_extracao(engine, documento_id, "concluida")
        finally:
            await engine.dispose()

    app.dependency_overrides[get_graph] = lambda: _GrafoFora(na_leitura=False)
    falhou = client.post("/v1/documents", json=_documento(ids), headers=AUTH)
    app.dependency_overrides.clear()

    assert falhou.status_code == 503
    assert falhou.headers["retry-after"] == "30"
    [(documento_id, status)] = _status(postgres_isolado)
    assert status == "aguardando_grafo"
    assert asyncio.run(no_banco("reservar")) == []  # o Extrator ainda não o vê

    reenvio = client.post("/v1/documents", json=_documento(ids), headers=AUTH)

    assert reenvio.status_code == 200
    assert reenvio.json()["id"] == documento_id
    assert _status(postgres_isolado) == [(documento_id, "pendente")]
    registros, _, _ = grafo.execute_query(
        "MATCH (doc:Documento {hash: $hash})-[:INTEGRA]->(:Dossie {id: $dossie}) "
        "RETURN doc.id AS id",
        ids,
    )
    assert [r["id"] for r in registros] == [documento_id]
    # Extração concluída: um reenvio não a devolve à fila.
    asyncio.run(no_banco("marcar", documento_id))
    client.post("/v1/documents", json=_documento(ids), headers=AUTH)
    assert _status(postgres_isolado) == [(documento_id, "concluida")]


@pytest.mark.parametrize("prefixo", ["SINT-CT-9", "CT-OUTRO-"], ids=["sintetico", "real"])
def test_documento_da_carga_ligado_a_outro_dossie_e_409_sem_nada_novo(
    client: TestClient,
    postgres_isolado: Settings,
    grafo: Any,
    ids: dict[str, str],
    prefixo: str,
) -> None:
    """O #80 cria Documento com INTEGRA sem linha no Postgres: a titularidade vem do grafo."""
    # O id é único por execução (o Neo4j pode ser compartilhado; rodada 1 do Lince no PR #296).
    dossie_antigo = f"{prefixo}{uuid.uuid4().hex[:8]}"
    grafo.execute_query(
        "CREATE (:Documento:Contribuinte {hash: $hash, tipo_codigo: 'TD-INFORME'})"
        "-[:INTEGRA]->(:Dossie:Contribuinte {id: $antigo})",
        {"hash": ids["hash"], "antigo": dossie_antigo},
    )
    try:
        resposta = client.post("/v1/documents", json=_documento(ids), headers=AUTH)

        assert resposta.status_code == 409
        assert resposta.json()["error"]["code"] == "documento_em_outro_dossie"
        assert _status(postgres_isolado) == []
        registros, _, _ = grafo.execute_query(
            "MATCH (doc:Documento {hash: $hash})-[r:INTEGRA]->(d:Dossie) "
            "RETURN collect(d.id) AS dossies, doc.id AS id",
            ids,
        )
        assert [(r["dossies"], r["id"]) for r in registros] == [([dossie_antigo], None)]
    finally:
        # Só o dossiê que esta execução ligou ao documento de hash único dela.
        grafo.execute_query(
            "MATCH (:Documento {hash: $hash})-[:INTEGRA]->(d:Dossie {id: $id}) DETACH DELETE d",
            {"hash": ids["hash"], "id": dossie_antigo},
        )


def test_documento_da_carga_no_mesmo_dossie_preserva_e_completa(
    client: TestClient, grafo: Any, ids: dict[str, str]
) -> None:
    grafo.execute_query(
        "CREATE (:Documento:Contribuinte {hash: $hash, tipo_codigo: 'TD-INFORME', "
        "status: 'da_carga'})-[:INTEGRA]->(:Dossie:Contribuinte {id: $dossie, status: 'aberto'})",
        ids,
    )

    resposta = client.post("/v1/documents", json=_documento(ids), headers=AUTH)

    assert resposta.status_code == 202
    registros, _, _ = grafo.execute_query(
        "MATCH (doc:Documento {hash: $hash})-[r:INTEGRA]->(d:Dossie {id: $dossie}) "
        "RETURN doc.id AS id, doc.tipo_codigo AS tipo, doc.status AS status, doc.mime AS mime, "
        "d.status AS status_dossie, count(r) AS n",
        ids,
    )
    assert [dict(r) for r in registros] == [
        {
            "id": resposta.json()["id"],  # preenchido: o #80 não grava id
            "tipo": "TD-INFORME",  # dados da carga preservados
            "status": "da_carga",
            "mime": "application/pdf",
            "status_dossie": "aberto",
            "n": 1,
        }
    ]


def test_cpf_numerico_ou_encostado_em_letras_tambem_sai(
    client: TestClient, postgres_isolado: Settings, grafo: Any, ids: dict[str, str]
) -> None:
    corpo = _documento(
        ids,
        origem=f"drive/informe{CPF_DIGITOS}.pdf",
        metadados={
            f"DOC{CPF_DIGITOS}": "chave com CPF colado",
            "linhas": [{"cpf": int(CPF_DIGITOS)}, {"cpf": float(CPF_DIGITOS)}, {"ano": 2025}],
            "medidas": {"paginas": 2, "bytes": 48213, "taxa": 0.97, "grande": 123456789012},
        },
        paginas=[{"numero": 1, "texto": "Recibo nº 1, DOC529982247-25, área 10m²"}],
    )

    assert client.post("/v1/documents", json=corpo, headers=AUTH).status_code == 202

    [(origem, metadados)] = postgres_sql(
        postgres_isolado, "SELECT origem, metadados::text FROM documentos"
    )
    [(texto,)] = postgres_sql(postgres_isolado, "SELECT texto FROM documento_paginas")
    tudo = f"{origem} {metadados} {texto}"
    assert CPF_DIGITOS not in tudo
    assert "529982247-25" not in tudo
    assert origem.startswith("drive/informe<cpf:")
    dados = json.loads(metadados)
    assert [linha["cpf"] for linha in dados["linhas"][:2]] == [dados["linhas"][0]["cpf"]] * 2
    assert dados["linhas"][0]["cpf"].startswith("<cpf:")
    assert dados["linhas"][2]["ano"] == 2025  # medida fora de campo de CPF
    assert dados["medidas"] == {"paginas": 2, "bytes": 48213, "taxa": 0.97, "grande": 123456789012}
    assert texto.startswith("Recibo nº 1, DOC<cpf:")
    assert texto.endswith(", área 10m²")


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
            primeira = [r.id for r in await reservar_pendentes(engine, limite=10)]
            segunda = [r.id for r in await reservar_pendentes(engine, limite=10)]  # nada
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


def test_cpf_com_zeros_a_esquerda_em_campo_de_cpf_nao_fica_no_jsonb(
    client: TestClient, postgres_isolado: Settings, grafo: Any, ids: dict[str, str]
) -> None:
    corpo = _documento(
        ids,
        metadados={"linhas": [{"cpf": 12345601}, {"cpf": 12345601.0}, {"cpf": "000.123.456-01"}]},
    )

    assert client.post("/v1/documents", json=corpo, headers=AUTH).status_code == 202

    [(metadados,)] = postgres_sql(postgres_isolado, "SELECT metadados::text FROM documentos")
    cpfs = [linha["cpf"] for linha in json.loads(metadados)["linhas"]]
    assert "12345601" not in metadados
    assert len(set(cpfs)) == 1  # número, float e texto: o mesmo token
    assert cpfs[0].startswith("<cpf:")


def _carga_do_80(grafo: Any, hash_sha256: str, dossie: str) -> None:
    grafo.execute_query(
        "MERGE (d:Dossie:Contribuinte {id: $dossie}) "
        "CREATE (:Documento:Contribuinte {hash: $hash, tipo_codigo: 'TD-INFORME'})-[:INTEGRA]->(d)",
        {"hash": hash_sha256, "dossie": dossie},
    )


@pytest.mark.parametrize("a_reenvia_antes", [True, False], ids=["a_reenvia", "b_direto"])
def test_reserva_presa_em_aguardando_grafo_e_reconciliada_quando_o_grafo_tem_outro_dono(
    app: FastAPI,
    client: TestClient,
    postgres_isolado: Settings,
    grafo: Any,
    ids: dict[str, str],
    a_reenvia_antes: bool,
) -> None:
    """503 na escrita para A; depois a carga do #80 liga o mesmo hash a B (rodada 2 do #101)."""
    dossie_b = f"{ids['dossie']}-B"
    app.dependency_overrides[get_graph] = lambda: _GrafoFora(na_leitura=False)
    assert client.post("/v1/documents", json=_documento(ids), headers=AUTH).status_code == 503
    app.dependency_overrides.clear()
    assert [s for _, s in _status(postgres_isolado)] == ["aguardando_grafo"]
    _carga_do_80(grafo, ids["hash"], dossie_b)
    try:
        if a_reenvia_antes:
            a = client.post("/v1/documents", json=_documento(ids), headers=AUTH)
            assert a.status_code == 409
            assert _status(postgres_isolado) == []  # a reserva de A saiu

        b = client.post("/v1/documents", json=_documento(ids, dossie_id=dossie_b), headers=AUTH)
        a_depois = client.post("/v1/documents", json=_documento(ids), headers=AUTH)

        assert b.status_code == 202
        assert a_depois.status_code == 409  # A continua recusado
        assert postgres_sql(
            postgres_isolado, "SELECT dossie_id, extracao_status FROM documentos"
        ) == [(dossie_b, "pendente")]
        assert postgres_sql(
            postgres_isolado,
            "SELECT count(*) FROM documento_paginas p JOIN documentos d ON d.id = p.documento_id "
            "WHERE d.dossie_id = :b",
            {"b": dossie_b},
        ) == [(2,)]
        registros, _, _ = grafo.execute_query(
            "MATCH (doc:Documento {hash: $hash})-[r:INTEGRA]->(d:Dossie) "
            "RETURN collect(d.id) AS dossies, doc.id AS id, doc.tipo_codigo AS tipo",
            ids,
        )
        assert [(r["dossies"], r["id"], r["tipo"]) for r in registros] == [
            ([dossie_b], b.json()["id"], "TD-INFORME")
        ]
    finally:
        grafo.execute_query("MATCH (d:Dossie {id: $id}) DETACH DELETE d", {"id": dossie_b})
