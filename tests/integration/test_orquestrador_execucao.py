"""Execução encadeada do Orquestrador (#169, parte 2) pela ROTA, com Postgres e Neo4j reais.

Documentos SINTÉTICOS registrados como a ingestão registra (os helpers do teste do Extrator) e o
seed versionado no Grafo 1, para o Classificador e o Verificador rodarem de verdade. Os bancos, o
executor e o gancho vêm da própria api: nada da cadeia é falso.
"""

from __future__ import annotations

import asyncio
import copy
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from neo4j import Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.agents.classificador import gravacao
from irpf_ai.agents.orquestrador import execucao
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.api.routers import orquestrador as rotas
from irpf_ai.checks.verificador import apontamentos
from irpf_ai.core.config import Settings
from irpf_ai.db import documentos, migrate
from irpf_ai.db.engine import create_db_engine
from irpf_ai.graph.documentos import INTEGRAR
from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed, plano_seed
from tests.conftest import liberar_sessao
from tests.integration.conftest import Neo4jConn, postgres_sql
from tests.integration.test_extrator_processar import DOCS, _membro, _primeiro, _registrar

pytestmark = pytest.mark.integration

INFORMES = [d for d in DOCS if d.tipo == "TD-INFORME-RENDIMENTOS-PJ"][:2]


@pytest.fixture(scope="module")
def grafo1(neo4j_exclusivo: Neo4jConn) -> Neo4jConn:
    """O seed uma vez por módulo: a limpeza de cada teste só tira o Grafo 2."""
    executar(
        copy.deepcopy(plano_seed(carregar_seed(DIR_PADRAO), "development")),
        uri=neo4j_exclusivo.uri,
        usuario=neo4j_exclusivo.username,
        senha=neo4j_exclusivo.password,
        banco="neo4j",
    )
    return neo4j_exclusivo


@pytest.fixture
def driver(grafo1: Neo4jConn) -> Iterator[Driver]:
    with GraphDatabase.driver(grafo1.uri, auth=(grafo1.username, grafo1.password)) as d:
        yield d
        d.execute_query("MATCH (n:Contribuinte) DETACH DELETE n")


@pytest.fixture
def settings(postgres_isolado: Settings, grafo1: Neo4jConn) -> Settings:
    migrate.upgrade(postgres_isolado)
    return postgres_isolado.model_copy(update={
        "neo4j_uri": grafo1.uri, "neo4j_username": grafo1.username,
        "neo4j_password": SecretStr(grafo1.password),
    })  # fmt: skip


@pytest.fixture
def api(settings: Settings) -> Iterator[TestClient]:
    app = liberar_sessao(create_app(settings, chat_memory=NoMemory(), chat_audit=NoAudit()))
    with TestClient(app) as c:
        yield c


@pytest.fixture
def dossie() -> str:
    return f"SINT-CT-T{uuid.uuid4().hex[:8]}"


def _chamar(api: TestClient, dossie: str, limite: int = 1) -> dict[str, Any]:
    r = api.post(f"/v1/dossies/{dossie}/orquestracao", json={"limite": limite})
    assert r.status_code == 200, r.text
    return dict(r.json())


def _estados(corpo: dict[str, Any]) -> dict[str, str]:
    return {e["nome"]: e["estado"] for e in corpo["etapas"]}


def _contagem(corpo: dict[str, Any], etapa: str) -> dict[str, int]:
    return next(dict(e["contagem"]) for e in corpo["etapas"] if e["nome"] == etapa)


def _fila(settings: Settings, dossie: str) -> dict[str, int]:
    linhas = postgres_sql(
        settings, "SELECT extracao_status FROM documentos WHERE dossie_id = :d", {"d": dossie}
    )
    return dict(Counter(status for (status,) in linhas))


def _envelhecer(settings: Settings, dossie: str, ha_s: int = execucao.ABANDONO_S + 60) -> None:
    """A reserva como se tivesse sido feita há `ha_s` segundos."""
    postgres_sql(
        settings,
        "UPDATE documentos SET extracao_atualizada_em = now() - make_interval(secs => :s) "
        "WHERE dossie_id = :d AND extracao_status = 'em_andamento'",
        {"s": ha_s, "d": dossie},
    )


class _Barreira:
    """Segura a primeira passagem até ser solta; as seguintes passam direto."""

    def __init__(self) -> None:
        self.chegou, self.solta = threading.Event(), threading.Event()
        self._primeira = threading.Lock()

    def segurar(self) -> bool:
        if not self._primeira.acquire(blocking=False):
            return False
        self.chegou.set()
        assert self.solta.wait(180), "ninguém soltou a barreira"
        return True


@contextmanager
def _presa(api: TestClient, dossie: str, barreira: _Barreira) -> Iterator[Future[dict[str, Any]]]:
    """Uma chamada parada na barreira durante o bloco. Ao sair, ela é solta e termina."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        chamada = pool.submit(_chamar, api, dossie, 10)
        try:
            assert barreira.chegou.wait(180), "a chamada não chegou à barreira"
            yield chamada
        finally:
            barreira.solta.set()


def _no_plano(monkeypatch: pytest.MonkeyPatch, antes: Callable[[], None]) -> None:
    """Roda `antes` na thread que executa o plano do Extrator, logo antes da escrita."""
    real = rotas.executor_local

    def executor(settings: Settings) -> Any:
        executar_plano = real(settings)

        def executar_depois(plano: dict[str, Any]) -> Any:
            antes()
            return executar_plano(plano)

        return executar_depois

    monkeypatch.setattr(rotas, "executor_local", executor)


def _um_informe(settings: Settings, driver: Driver, dossie: str) -> str:
    doc = INFORMES[0]
    _membro(driver, settings, dossie, doc.cpfs["beneficiario"], str(doc.gabarito["fonte_cnpj"]))
    return _registrar(settings, driver, doc, dossie)


def _com_informes(settings: Settings, driver: Driver, dossie: str) -> None:
    for doc in INFORMES:
        _membro(driver, settings, dossie, doc.cpfs["beneficiario"], str(doc.gabarito["fonte_cnpj"]))
        _registrar(settings, driver, doc, dossie)


def _apontamentos(driver: Driver, dossie: str) -> list[dict[str, Any]]:
    registros, _, _ = driver.execute_query(
        "MATCH (:Dossie {id: $d})-[:TEM_APONTAMENTO]->(a:Apontamento) RETURN a.id AS id, "
        "a.verificacao_codigo AS codigo, a.vigente AS vigente, toString(a.criado_em) AS criado_em "
        "ORDER BY a.id",
        {"d": dossie},
    )
    return [r.data() for r in registros]


def test_cadeia_em_passos_com_limite_por_chamada(
    api: TestClient, settings: Settings, driver: Driver, dossie: str
) -> None:
    _com_informes(settings, driver, dossie)
    outro = f"SINT-CT-T{uuid.uuid4().hex[:8]}"
    _membro(driver, settings, outro, INFORMES[0].cpfs["beneficiario"], None)
    _registrar(settings, driver, INFORMES[0], outro)

    primeira = _chamar(api, dossie)
    assert _estados(primeira) == {"ingestao": "concluida", "extrator": "pendente",
                                  "classificador": "pendente", "verificador": "aguardando"}  # fmt: skip
    assert _contagem(primeira, "extrator")["processados_nesta_chamada"] == 1
    assert (primeira["chamar_de_novo"], primeira["completa"], primeira["verificador"]) == (
        True,
        False,
        None,
    )

    segunda = _chamar(api, dossie)
    assert set(_estados(segunda).values()) == {"concluida"}
    assert (segunda["chamar_de_novo"], segunda["completa"]) == (False, True)
    assert _contagem(segunda, "classificador") == {"proposto": 2}  # o Classificador rodou

    assert _fila(settings, dossie) == {"concluida": 2}
    assert _fila(settings, outro) == {"pendente": 1}  # a fila de outro dossiê não foi tocada


def test_chamar_de_novo_nao_reprocessa_nem_duplica_apontamento(
    api: TestClient, settings: Settings, driver: Driver, dossie: str
) -> None:
    """O DARF é de 2025 e o dossiê, de 2026: o Extrator marca a divergência e a V11 aponta."""
    darf = _primeiro("TD-DARF")
    _membro(driver, settings, dossie, darf.cpfs["contribuinte"], None, ano=2026)
    _registrar(settings, driver, darf, dossie)

    primeira = _chamar(api, dossie, limite=10)
    assert _contagem(primeira, "extrator")["nesta_chamada_divergencia_periodo"] == 1
    gravados = _apontamentos(driver, dossie)
    assert "V11" in {a["codigo"] for a in gravados if a["vigente"]}

    segunda = _chamar(api, dossie, limite=10)
    assert _contagem(segunda, "extrator")["processados_nesta_chamada"] == 0
    assert (segunda["completa"], segunda["verificador"]["encerrados"]) == (True, 0)
    assert _apontamentos(driver, dossie) == gravados  # os mesmos nós, ainda vigentes


def test_duas_chamadas_ao_mesmo_tempo_nao_repetem_documento(
    api: TestClient, settings: Settings, driver: Driver, dossie: str
) -> None:
    _com_informes(settings, driver, dossie)
    with ThreadPoolExecutor(max_workers=2) as pool:
        respostas = list(pool.map(lambda _: _chamar(api, dossie), range(2)))
    assert [_contagem(r, "extrator")["processados_nesta_chamada"] for r in respostas] == [1, 1]
    assert _fila(settings, dossie) == {"concluida": 2}
    assert _chamar(api, dossie)["completa"]


def test_documento_abandonado_volta_a_fila_so_depois_do_prazo(
    api: TestClient, settings: Settings, driver: Driver, dossie: str
) -> None:
    _com_informes(settings, driver, dossie)

    async def reservar_e_morrer() -> None:
        engine = create_db_engine(settings)
        try:
            await documentos.reservar_pendentes(engine, 2, dossie=dossie)
        finally:
            await engine.dispose()

    asyncio.run(reservar_e_morrer())
    _envelhecer(settings, dossie, 60)  # recente: outra chamada ainda pode estar com eles
    recente = _chamar(api, dossie, limite=10)
    assert _estados(recente)["extrator"] == "em_andamento"
    assert _contagem(recente, "extrator")["retomados_nesta_chamada"] == 0
    assert (recente["chamar_de_novo"], recente["verificador"]) == (True, None)

    _envelhecer(settings, dossie)
    retomada = _chamar(api, dossie, limite=10)
    assert _contagem(retomada, "extrator")["retomados_nesta_chamada"] == 2
    assert (retomada["completa"], retomada["chamar_de_novo"]) == (True, False)


def test_dossie_fora_do_grafo_e_404_e_a_fila_fica_como_estava(
    api: TestClient, settings: Settings, driver: Driver, dossie: str
) -> None:
    _com_informes(settings, driver, dossie)
    driver.execute_query("MATCH (d:Dossie {id: $d}) DETACH DELETE d", {"d": dossie})
    r = api.post(f"/v1/dossies/{dossie}/orquestracao", json={})
    assert (r.status_code, r.json()["error"]["code"]) == (404, "dossie_nao_encontrado")
    assert _fila(settings, dossie) == {"pendente": 2}


# ------------------------------------------------- chamadas concorrentes (revisão do Coruja, #217)


@pytest.mark.parametrize("falha", [True, False])
def test_chamada_lenta_e_viva_nao_perde_o_documento_para_outra(
    api: TestClient, settings: Settings, driver: Driver, dossie: str,
    monkeypatch: pytest.MonkeyPatch, falha: bool,
) -> None:  # fmt: skip
    """Parada na escrita do plano por mais que o prazo, a chamada ainda tem a posse: a outra não
    retoma o documento e espera. A lenta termina bem ou mal, e o dossiê se completa depois."""
    _um_informe(settings, driver, dossie)
    barreira = _Barreira()

    def antes() -> None:
        if barreira.segurar() and falha:
            raise TimeoutError

    _no_plano(monkeypatch, antes)
    with _presa(api, dossie, barreira) as lenta:
        _envelhecer(settings, dossie)
        outra = _chamar(api, dossie, limite=10)
    lenta.result()

    assert _contagem(outra, "extrator")["retomados_nesta_chamada"] == 0
    assert _estados(outra)["extrator"] == "em_andamento"
    assert (outra["chamar_de_novo"], outra["verificador"]) == (True, None)
    assert _chamar(api, dossie, limite=10)["completa"]
    assert _fila(settings, dossie) == {"concluida": 1}


def test_quem_perdeu_a_posse_nao_desfaz_a_conclusao_da_nova(
    api: TestClient, settings: Settings, driver: Driver, dossie: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """A conexão da posse caiu e a reserva venceu: outra chamada retoma e conclui. A antiga,
    ao falhar depois, não troca `concluida` por `erro`."""
    documento_id = _um_informe(settings, driver, dossie)
    barreira = _Barreira()

    def antes() -> None:
        if barreira.segurar():
            raise TimeoutError

    _no_plano(monkeypatch, antes)
    with _presa(api, dossie, barreira) as antiga:
        _envelhecer(settings, dossie)
        _derrubar_posse(settings, documento_id)
        nova = _chamar(api, dossie, limite=10)
        assert _contagem(nova, "extrator")["retomados_nesta_chamada"] == 1
        assert nova["completa"]

    assert _fila(settings, dossie) == {"concluida": 1}
    contagem = _contagem(antiga.result(), "extrator")
    assert (contagem["nesta_chamada_perdidos"], contagem["nesta_chamada_erro"]) == (1, 0)
    assert _chamar(api, dossie, limite=10)["completa"]


def _derrubar_posse(settings: Settings, documento_id: str) -> None:
    """Derruba a conexão que segura a trava deste documento, e só ela."""
    postgres_sql(
        settings,
        "SELECT pg_terminate_backend(l.pid) FROM pg_locks l, "
        "(SELECT hashtextextended('extracao:' || CAST(:i AS text), 0) AS k) c "
        "WHERE l.locktype = 'advisory' AND l.classid = ((c.k >> 32) & 4294967295)::oid "
        "AND l.objid = (c.k & 4294967295)::oid",
        {"i": documento_id},
    )


def test_rajada_de_chamadas_nao_esgota_as_conexoes_da_api(
    api: TestClient, settings: Settings, driver: Driver, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mais chamadas ao mesmo tempo do que conexões no pool: a posse segura uma conexão por
    documento, e sem teto as chamadas ficariam esperando umas pelas outras."""
    dossies = [f"SINT-CT-T{uuid.uuid4().hex[:8]}" for _ in range(20)]
    assert len(dossies) > settings.postgres_pool_size + settings.postgres_max_overflow
    for dossie in dossies:
        _um_informe(settings, driver, dossie)
    _no_plano(monkeypatch, lambda: time.sleep(0.3))
    with ThreadPoolExecutor(max_workers=len(dossies)) as pool:
        respostas = list(pool.map(lambda d: _chamar(api, d), dossies))
    assert [r["completa"] for r in respostas] == [True] * len(dossies)


def test_duas_chamadas_com_so_duas_conexoes_terminam_sem_erro(
    settings: Settings, driver: Driver, dossie: str
) -> None:
    """O menor pool aceito: uma conexão para a posse e uma para todo o resto da api."""
    _com_informes(settings, driver, dossie)
    pequeno = settings.model_copy(update={"postgres_pool_size": 2, "postgres_max_overflow": 0})
    app = liberar_sessao(create_app(pequeno, chat_memory=NoMemory(), chat_audit=NoAudit()))
    with TestClient(app) as api, ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: _chamar(api, dossie), range(2)))
        assert _fila(settings, dossie) == {"concluida": 2}
        assert _chamar(api, dossie)["completa"]


def test_rodada_antiga_nao_encerra_o_apontamento_da_nova(
    api: TestClient, settings: Settings, driver: Driver, dossie: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """A antiga leu o dossiê sem o DARF e parou antes de gravar. A nova extraiu o DARF e apontou
    a V11. O relatório antigo não pode encerrá-la: a antiga pede para ser chamada de novo."""
    darf = _primeiro("TD-DARF")
    _membro(driver, settings, dossie, darf.cpfs["contribuinte"], None, ano=2026)
    barreira = _Barreira()
    real = apontamentos.gravar

    async def gravar(*args: Any, **kwargs: Any) -> apontamentos.Gravacao:
        await asyncio.to_thread(barreira.segurar)
        return await real(*args, **kwargs)

    assert execucao.orquestrar.__kwdefaults__ is not None
    monkeypatch.setitem(execucao.orquestrar.__kwdefaults__, "gravar", gravar)
    with _presa(api, dossie, barreira) as antiga:
        _registrar(settings, driver, darf, dossie)
        nova = _chamar(api, dossie, limite=10)
        assert nova["completa"]

    vigentes = [a["codigo"] for a in _apontamentos(driver, dossie) if a["vigente"]]
    assert "V11" in vigentes
    resposta = antiga.result()
    assert (resposta["completa"], resposta["chamar_de_novo"]) == (False, True)
    assert _estados(resposta)["verificador"] == "pendente"

    assert _chamar(api, dossie, limite=10)["completa"]
    assert [a["codigo"] for a in _apontamentos(driver, dossie) if a["vigente"]] == vigentes


# ------------------------------------------------- o que espera o grafo não esconde a falha


def _so_no_postgres(settings: Settings, dossie: str) -> str:
    """Um documento que a ingestão registrou e ainda não chegou ao grafo. Devolve o hash."""
    hash_sha256 = uuid.uuid4().hex * 2

    async def registrar() -> None:
        engine = create_db_engine(settings)
        try:
            await documentos.registrar(engine, documentos.NovoDocumento(
                id=uuid.uuid4().hex, hash_sha256=hash_sha256, dossie_id=dossie,
                origem="teste/sintetico", mime="application/pdf", ano_calendario=2025,
                metadados={}, paginas=[documentos.Pagina(1, "texto sintetico", None)],
            ))  # fmt: skip
        finally:
            await engine.dispose()

    asyncio.run(registrar())
    return hash_sha256


def _integrar(driver: Driver, dossie: str, hash_sha256: str) -> None:
    driver.execute_query(INTEGRAR, {"id": uuid.uuid4().hex, "hash": hash_sha256,
                                    "dossie_id": dossie, "mime": "application/pdf",
                                    "paginas": 1, "ano_calendario": 2025})  # fmt: skip


def test_documento_que_espera_o_grafo_nao_esconde_a_falha_de_outro(
    api: TestClient, settings: Settings, driver: Driver, dossie: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    _um_informe(settings, driver, dossie)
    espera = _so_no_postgres(settings, dossie)

    async def propor(*_: Any, **__: Any) -> Any:
        raise TimeoutError

    monkeypatch.setattr(gravacao.grafo, "propor", propor)
    for passo in ("sem nó", "sem nó, de novo", "no grafo, à espera da liberação"):
        if passo.startswith("no grafo"):
            _integrar(driver, dossie, espera)
        resposta = _chamar(api, dossie, limite=10)
        assert _estados(resposta)["classificador"] == "com_erro", passo
        assert (resposta["completa"], resposta["chamar_de_novo"]) == (False, False)
        assert espera not in str(resposta)


def test_documento_no_grafo_a_espera_da_liberacao_nao_e_falha(
    api: TestClient, settings: Settings, driver: Driver, dossie: str
) -> None:
    _um_informe(settings, driver, dossie)
    espera = _so_no_postgres(settings, dossie)
    assert _estados(_chamar(api, dossie, limite=10))["classificador"] == "concluida"
    _integrar(driver, dossie, espera)
    resposta = _chamar(api, dossie, limite=10)
    assert _estados(resposta) == {"ingestao": "em_andamento", "extrator": "concluida",
                                  "classificador": "aguardando", "verificador": "concluida"}  # fmt: skip
    assert _contagem(resposta, "classificador") == {"proposto": 1, "sem_classificacao": 1}
    assert not resposta["completa"]
