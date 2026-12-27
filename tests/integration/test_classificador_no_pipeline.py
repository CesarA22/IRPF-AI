"""Fila da ingestão → Extrator → Classificador → :Documento (#92 com o #91), com Postgres e
Neo4j reais e o seed versionado no Grafo 1."""

from __future__ import annotations

import asyncio
import copy
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.agents.classificador.classificador import CONFIANCA
from irpf_ai.agents.classificador.gravacao import gancho
from irpf_ai.agents.extrator import ata_lucros
from irpf_ai.agents.extrator.grafo import _valor_grafo
from irpf_ai.checks.verificador.regras.v14 import MOTIVO_ATA_SEM_EMPRESA, V14
from irpf_ai.core.config import Settings
from irpf_ai.db import migrate
from irpf_ai.db.engine import create_db_engine
from irpf_ai.graph.client import GraphClient
from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.documentos_sinteticos import DocSintetico, lote
from irpf_ai.pipelines.extrator_processar import executor_local, processar
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed, plano_seed
from irpf_ai.pipelines.sinteticos import cnpj_sintetico, cpf_sintetico
from tests.integration.conftest import Neo4jConn
from tests.integration.test_extrator_processar import _membro, _registrar
from tests.integration.test_regras_lucros_ingestao import _pelo_motor
from tests.unit.agents.test_extrator_ata_frases import A_DISTRIBUICAO, OUTRO_OBJETO, REPRODUCOES

pytestmark = pytest.mark.integration


@pytest.fixture
def settings(postgres_isolado: Settings, neo4j_exclusivo: Neo4jConn) -> Settings:
    migrate.upgrade(postgres_isolado)
    return postgres_isolado.model_copy(update={
        "neo4j_uri": neo4j_exclusivo.uri, "neo4j_username": neo4j_exclusivo.username,
        "neo4j_password": SecretStr(neo4j_exclusivo.password),
    })  # fmt: skip


@pytest.fixture
def driver(neo4j_exclusivo: Neo4jConn) -> Iterator[Driver]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")  # banco exclusivo deste módulo
        executar(
            copy.deepcopy(plano_seed(carregar_seed(DIR_PADRAO), "development")),
            uri=neo4j_exclusivo.uri,
            usuario=neo4j_exclusivo.username,
            senha=neo4j_exclusivo.password,
            banco="neo4j",
        )
        yield d
        d.execute_query("MATCH (n) DETACH DELETE n")


def _processar(settings: Settings) -> dict[str, Any]:
    async def rodar() -> dict[str, Any]:
        engine = create_db_engine(settings)
        graph = GraphClient.from_settings(settings)
        try:
            return await processar(engine, graph, ambiente="test",
                                   executar_plano=executor_local(settings), limite=10,
                                   classificar=gancho(engine, graph))  # fmt: skip
        finally:
            await graph.close()
            await engine.dispose()

    return asyncio.run(rodar())


def test_documento_extraido_sai_com_a_proposta_do_classificador(
    settings: Settings, driver: Driver
) -> None:
    dossie = f"SINT-CT-T{uuid.uuid4().hex[:8]}"
    doc = next(d for d in lote(2, semente=11) if d.tipo == "TD-INFORME-RENDIMENTOS-PJ")
    assert doc.secoes is not None
    _membro(driver, settings, dossie, doc.cpfs["beneficiario"], str(doc.gabarito["fonte_cnpj"]))
    _registrar(settings, driver, doc, dossie)
    assert _processar(settings)["ok"] == 1
    registros, _, _ = driver.execute_query(
        "MATCH (n:Documento {teste_extrator: $d}) RETURN n", {"d": dossie}
    )
    n = registros[0]["n"]
    assert (n["extracao_status"], n["tipo_extraido"]) == ("ok", "TD-INFORME-RENDIMENTOS-PJ")
    assert n["classificacao_status"] == "proposto"
    assert n["tipo_codigo"] == "TD-INFORME-RENDIMENTOS-PJ"
    assert tuple(n["secoes"]) == doc.secoes
    assert n["classificacao_camada"] == "extrator"
    assert n["classificacao_fontes"][0] == "TipoDocumento:TD-INFORME-RENDIMENTOS-PJ"
    # nada da ingestão se perdeu (SET += do Extrator e do Classificador)
    assert n["recebido_via"] == "ingestao"


def test_a_ata_mal_entendida_vai_para_revisao_sem_o_campo_em_duvida(
    settings: Settings, driver: Driver
) -> None:
    """As reproduções da revisão da #222, do PDF ao nó, com a proposta do Classificador."""
    dossie = f"SINT-CT-T{uuid.uuid4().hex[:8]}"
    _membro(driver, settings, dossie, cpf_sintetico("titular-da-ata"), None)
    nomes = {}
    for nome, caso in REPRODUCOES.items():
        paginas = [p.texto.split("\n") for p in caso.do_pdf(nome).paginas]
        doc = DocSintetico(nome, ata_lucros.TIPO, paginas, {})
        nomes[_registrar(settings, driver, doc, dossie)] = nome
    lotes = [_processar(settings) for _ in range(0, len(REPRODUCOES), 10)]
    em_revisao = sum(bool(c.motivos) for c in REPRODUCOES.values())
    assert sum(r["revisao"] for r in lotes) == em_revisao
    assert sum(r["ok"] for r in lotes) == len(REPRODUCOES) - em_revisao

    registros, _, _ = driver.execute_query(
        "MATCH (n:Documento {teste_extrator: $d}) RETURN n", {"d": dossie}
    )
    for n in (r["n"] for r in registros):
        caso = REPRODUCOES[nomes.pop(n["id"])]
        assert (n["extracao_status"] == "ok", n["extracao_motivos"]) == (
            not caso.motivos,
            list(caso.motivos),
        )
        assert n.get("tipo_extraido") == caso.tipo
        assert {c: n[c] for c in ata_lucros.Esquema.model_fields if c in n} == {
            c: _valor_grafo(v) for c, v in caso.campos.items()
        }
        # sem o tipo na leitura, o Classificador ainda pode propô-lo pelo título, sem campo nenhum
        assert (n.get("classificacao_camada") == "extrator") == (caso.tipo is not None)
        com_leitura_ok = n.get("classificacao_confianca") == CONFIANCA["extrator_ok"]
        assert com_leitura_ok == (not caso.motivos)
    assert nomes == {}


def test_v14_so_a_ata_que_aprova_a_distribuicao_muda_a_pendencia(
    settings: Settings, driver: Driver
) -> None:
    """R$ 60 mil de lucros em abril de 2026, sem retenção. A ata que aprova outro objeto não conta
    como ata de lucros, e a pendência continua. A que aprova a distribuição conta; sem o emissor
    ligado, a V14 não tem como conferir se é da empresa que pagou."""
    decisoes = {**OUTRO_OBJETO, **A_DISTRIBUICAO}
    dossies = {}
    for n, nome in enumerate(decisoes):
        dossies[nome] = dossie = f"SINT-CT-T{uuid.uuid4().hex[:8]}"
        _membro(driver, settings, dossie, cpf_sintetico(f"titular-da-ata-{n}"), None, ano=2026)
        driver.execute_query(
            "MATCH (p:PessoaFisica)-[:TITULAR_DE]->(d:Dossie {id: $d}) "
            "CREATE (d)-[:CONTEM]->(f:FatoFiscal:Contribuinte {id: $d + '/fato/lucros', "
            "natureza: 'lucros_dividendos', valor: 60000.0, imposto: 0.0, "
            "data_pagamento: date('2026-04-15'), contraparte_cnpj: $cnpj})-[:BENEFICIARIO]->(p)",
            {"d": dossie, "cnpj": cnpj_sintetico("teste-v14-pagadora")},
        )
        # dez presenças tiram a decisão do alcance da regra de título do Classificador
        paginas = [p.texto.split("\n") for p in REPRODUCOES[f"aprova {nome}"].do_pdf(nome).paginas]
        doc = DocSintetico(nome, ata_lucros.TIPO, paginas, {})
        _registrar(settings, driver, doc, dossie)
    assert _processar(settings)["ok"] == len(A_DISTRIBUICAO)

    for nome, dossie in dossies.items():
        r = _pelo_motor(settings, dossie, V14())
        if nome in OUTRO_OBJETO:
            assert [x.achado.situacao for x in r.apontamentos] == ["pendente"], nome
            assert r.inconclusivos == ()
        else:
            assert [x.achado.motivo for x in r.inconclusivos] == [MOTIVO_ATA_SEM_EMPRESA], nome
            assert r.apontamentos == ()
