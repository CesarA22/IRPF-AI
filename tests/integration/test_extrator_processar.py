"""Fila da ingestão (Postgres real) → Extrator → Grafo 2 (Neo4j real), #91 parte 3 (ADR 0009).

Documentos SINTÉTICOS do gerador, registrados como a ingestão (#5) registra: texto já
pseudonimizado, nó :Documento pelo INTEGRAR do #101 e liberação para a fila.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.agents.extrator import ata_lucros
from irpf_ai.checks.verificador.regras.v11 import V11
from irpf_ai.core.config import Settings
from irpf_ai.core.security import pseudonimizar_cpf, pseudonimizar_documento
from irpf_ai.db import documentos, migrate
from irpf_ai.db.engine import create_db_engine
from irpf_ai.graph.client import GraphClient
from irpf_ai.graph.documentos import INTEGRAR
from irpf_ai.pipelines.documentos_sinteticos import DocSintetico, lote
from irpf_ai.pipelines.extrator_processar import executor_local, processar
from irpf_ai.pipelines.sinteticos import cpf_sintetico
from tests.integration.conftest import Neo4jConn, postgres_sql

pytestmark = pytest.mark.integration

DOCS = [d for d in lote(2, semente=11) if d.esperado == "ok"]
ATA = ata_lucros.TIPO


def _primeiro(tipo: str) -> DocSintetico:
    return next(d for d in DOCS if d.tipo == tipo)


@pytest.fixture
def settings(postgres_isolado: Settings, neo4j_exclusivo: Neo4jConn) -> Settings:
    """Postgres num schema exclusivo e Neo4j descartável só deste módulo."""
    migrate.upgrade(postgres_isolado)
    return postgres_isolado.model_copy(update={
        "neo4j_uri": neo4j_exclusivo.uri, "neo4j_username": neo4j_exclusivo.username,
        "neo4j_password": SecretStr(neo4j_exclusivo.password),
    })  # fmt: skip


@pytest.fixture
def dossie() -> str:
    return f"SINT-CT-T{uuid.uuid4().hex[:8]}"


@pytest.fixture
def driver(neo4j_exclusivo: Neo4jConn) -> Iterator[Driver]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as d:
        yield d
        d.execute_query("MATCH (n:Contribuinte) DETACH DELETE n")
        d.execute_query("MATCH (c:CargaControle) WHERE c.id STARTS WITH 'extrator:' DELETE c")


def _membro(
    driver: Driver, settings: Settings, dossie: str, cpf: str, cnpj: str | None, ano: int = 2025
) -> None:
    driver.execute_query(
        "MERGE (d:Dossie:Contribuinte {id: $d}) SET d.status = 'em_analise', "
        "d.ano_calendario = $ano, d.sintetico = true "
        "MERGE (p:PessoaFisica:Contribuinte {id_pseudonimo: $p}) SET p.teste_extrator = $d "
        "MERGE (p)-[:TITULAR_DE]->(d)",
        {"d": dossie, "p": pseudonimizar_cpf(cpf, settings.pseudonimo_key), "ano": ano},
    )
    if cnpj:
        driver.execute_query(
            "MERGE (j:PessoaJuridica:Contribuinte {cnpj: $c}) SET j.teste_extrator = $d",
            {"c": cnpj, "d": dossie},
        )


def _registrar(settings: Settings, driver: Driver, doc: DocSintetico, dossie: str) -> str:
    h = hashlib.sha256(f"{dossie}/{doc.nome}".encode()).hexdigest()
    paginas = [
        documentos.Pagina(n, pseudonimizar_documento("\n".join(p), settings.pseudonimo_key), None)
        for n, p in enumerate(doc.paginas, start=1)
    ]

    async def gravar() -> str:
        engine = create_db_engine(settings)
        try:
            reg = await documentos.registrar(engine, documentos.NovoDocumento(
                id=uuid.uuid4().hex, hash_sha256=h, dossie_id=dossie, origem="teste/sintetico",
                mime="application/pdf", ano_calendario=2025, metadados={}, paginas=paginas,
            ))  # fmt: skip
            driver.execute_query(INTEGRAR, {"id": reg.id, "hash": h, "dossie_id": dossie,
                                            "mime": "application/pdf", "paginas": len(paginas),
                                            "ano_calendario": 2025})  # fmt: skip
            driver.execute_query(
                "MATCH (n:Documento {hash: $h}) SET n.teste_extrator = $d", {"h": h, "d": dossie}
            )
            await documentos.liberar_para_extracao(engine, reg.id)
            return reg.id
        finally:
            await engine.dispose()

    return asyncio.run(gravar())


def _processar(settings: Settings) -> dict[str, Any]:
    async def rodar() -> dict[str, Any]:
        engine = create_db_engine(settings)
        graph = GraphClient.from_settings(settings)
        try:
            return await processar(engine, graph, ambiente="test",
                                   executar_plano=executor_local(settings), limite=10)  # fmt: skip
        finally:
            await graph.close()
            await engine.dispose()

    return asyncio.run(rodar())


def _resumo(**contagens: int) -> dict[str, Any]:
    base: dict[str, Any] = {"reservados": 0, "ok": 0, "revisao": 0, "divergencia_periodo": 0,
                            "erro": 0, "devolvidos": 0, "perdidos": 0, "a_recuperar": []}  # fmt: skip
    return {**base, **contagens}


def _um(driver: Driver, cypher: str, params: dict[str, Any]) -> Any:
    registros, _, _ = driver.execute_query(cypher, params)
    return registros[0]


def _fatos(driver: Driver, dossie: str) -> Any:
    return _um(
        driver,
        "MATCH (d:Dossie {id: $d})-[:CONTEM]->(f:FatoFiscal {fonte_dado: 'documento'}) "
        "OPTIONAL MATCH (f)-[e:EXTRAIDO_DE]->(doc:Documento) "
        "OPTIONAL MATCH (f)-[c:CONTRAPARTE]->(:PessoaJuridica) "
        "RETURN count(DISTINCT f) AS fatos, count(DISTINCT e) AS extraido, "
        "count(DISTINCT c) AS contraparte, collect(DISTINCT f.natureza) AS naturezas, "
        "[x IN collect(DISTINCT keys(e)) WHERE 'trecho' IN x] AS com_trecho",
        {"d": dossie},
    )


def test_fila_ate_o_grafo_idempotente_e_reextracao_em_revisao_retira_os_fatos(
    settings: Settings, driver: Driver, dossie: str
) -> None:
    doc = _primeiro("TD-INFORME-RENDIMENTOS-PJ")
    _membro(driver, settings, dossie, doc.cpfs["beneficiario"], str(doc.gabarito["fonte_cnpj"]))
    documento_id = _registrar(settings, driver, doc, dossie)

    assert _processar(settings) == _resumo(reservados=1, ok=1)
    r = _fatos(driver, dossie)
    esperados = 3 if doc.gabarito["lucros_dividendos"] > 0 else 2
    assert (r["fatos"], r["extraido"], r["contraparte"]) == (esperados, esperados, esperados)
    assert "rendimento_tributavel_pj" in r["naturezas"]
    assert r["com_trecho"] == []  # proveniência sem texto
    d = _um(driver, "MATCH (n:Documento {teste_extrator: $d}) RETURN n", {"d": dossie})["n"]
    assert (d["extracao_status"], d["tipo_extraido"]) == ("ok", "TD-INFORME-RENDIMENTOS-PJ")
    assert d["recebido_via"] == "ingestao"  # nada da ingestão se perdeu
    assert "tipo_codigo" not in d  # é do Classificador
    status = postgres_sql(settings, "SELECT extracao_status FROM documentos WHERE id = :i",
                          {"i": documento_id})  # fmt: skip
    assert status == [("concluida",)]

    def de_novo() -> dict[str, Any]:
        asyncio.run(_marcar(settings, documento_id, "pendente"))
        return _processar(settings)

    antes = _fatos(driver, dossie)
    assert de_novo()["ok"] == 1
    assert _fatos(driver, dossie) == antes  # nada duplica
    # o titular deixa de ser membro: a nova extração vai para revisão e retira os fatos
    driver.execute_query(
        "MATCH (:PessoaFisica {teste_extrator: $d})-[t:TITULAR_DE]->() DELETE t", {"d": dossie}
    )
    assert de_novo()["revisao"] == 1
    assert _fatos(driver, dossie)["fatos"] == 0
    d = _um(driver, "MATCH (n:Documento {teste_extrator: $d}) RETURN n", {"d": dossie})["n"]
    assert (d["extracao_status"], d["extracao_motivos"]) == ("revisao", ["pessoa fora do dossiê"])


async def _marcar(settings: Settings, documento_id: str, status: documentos.ExtracaoStatus) -> None:
    engine = create_db_engine(settings)
    try:
        await documentos.marcar_extracao(engine, documento_id, status)
    finally:
        await engine.dispose()


def test_tipos_do_lote_e_pessoa_de_fora(settings: Settings, driver: Driver, dossie: str) -> None:
    darf, recibo = _primeiro("TD-DARF"), _primeiro("TD-RECIBO-DESPESA-DEDUTIVEL")
    _membro(driver, settings, dossie, darf.cpfs["contribuinte"], None)
    _registrar(settings, driver, darf, dossie)
    _registrar(settings, driver, recibo, dossie)  # o pagador do recibo não é do dossiê
    assert _processar(settings) == _resumo(reservados=2, ok=1, revisao=1)
    r = _fatos(driver, dossie)
    assert (r["fatos"], r["naturezas"]) == (1, ["imposto_pago_darf"])


# ------------------------------------------------------- rodada 1 do Lince no #128


def _de_novo(settings: Settings, documento_id: str) -> dict[str, Any]:
    asyncio.run(_marcar(settings, documento_id, "pendente"))
    return _processar(settings)


def test_reextracao_preserva_relacao_de_outra_carga_e_retoma_o_fato(
    settings: Settings, driver: Driver, dossie: str
) -> None:  # item 4
    doc = _primeiro("TD-DARF")
    _membro(driver, settings, dossie, doc.cpfs["contribuinte"], None)
    documento_id = _registrar(settings, driver, doc, dossie)
    assert _processar(settings)["ok"] == 1
    driver.execute_query(  # vínculo de outra carga (ex.: um apontamento do Verificador)
        "MATCH (f:FatoFiscal {carga: 'extrator'}) WHERE f.id STARTS WITH $d "
        "CREATE (:Contribuinte:Sentinela {teste_extrator: $d})-[:REFERE_SE_A {carga: 'outra'}]->(f)",
        {"d": dossie},
    )
    driver.execute_query(
        "MATCH (:PessoaFisica)-[t:TITULAR_DE]->(:Dossie {id: $d}) DELETE t", {"d": dossie}
    )
    assert _de_novo(settings, documento_id)["revisao"] == 1
    r = _um(driver, "MATCH (f:FatoFiscal) WHERE f.id STARTS WITH $d RETURN f.carga AS carga, "
                    "f.retirado_de AS de, COUNT { (f)-[{carga: 'outra'}]-() } AS alheias, "
                    "COUNT { (f)-[{carga: 'extrator'}]-() } AS nossas", {"d": dossie})  # fmt: skip
    assert (r["carga"], r["de"], r["alheias"], r["nossas"]) == (None, "extrator", 1, 0)
    _membro(driver, settings, dossie, doc.cpfs["contribuinte"], None)
    assert _de_novo(settings, documento_id)["ok"] == 1  # reincluído
    r = _um(driver, "MATCH (f:FatoFiscal) WHERE f.id STARTS WITH $d RETURN f.carga AS carga, "
                    "f.retirado_de AS de, COUNT { (f)-[{carga: 'outra'}]-() } AS alheias, "
                    "COUNT { (f)-[{carga: 'extrator'}]-() } AS nossas", {"d": dossie})  # fmt: skip
    assert (r["carga"], r["de"], r["alheias"]) == ("extrator", None, 1)
    assert r["nossas"] == 2  # CONTEM e EXTRAIDO_DE


def test_tipo_extraido_da_declaracao_fica_nas_duas_ordens(
    settings: Settings, driver: Driver, dossie: str
) -> None:  # item 5: o Extrator não reconhece a declaração
    nao_reconhecido = DocSintetico(nome="declaracao-sintetica", tipo="?", gabarito={},
                                   paginas=[["DECLARAÇÃO DE AJUSTE ANUAL", "Exercício 2026"]])  # fmt: skip
    _membro(driver, settings, dossie, DOCS[0].cpfs["beneficiario"], None)
    documento_id = _registrar(settings, driver, nao_reconhecido, dossie)
    assert _processar(settings)["revisao"] == 1  # Extrator antes da declaração
    marca = "MATCH (n:Documento {teste_extrator: $d}) SET n.tipo_extraido = 'TD-DECLARACAO-ANTERIOR', n.tipo_extraido_por = 'declaracao'"
    driver.execute_query(marca, {"d": dossie})  # o que a carga da declaração (#113) grava
    assert _de_novo(settings, documento_id)["revisao"] == 1  # Extrator depois da declaração
    d = _um(driver, "MATCH (n:Documento {teste_extrator: $d}) RETURN n", {"d": dossie})["n"]
    assert (d["tipo_extraido"], d["tipo_extraido_por"]) == ("TD-DECLARACAO-ANTERIOR", "declaracao")
    # o tipo antigo do PRÓPRIO Extrator não fica por engano
    driver.execute_query(
        "MATCH (n:Documento {teste_extrator: $d}) SET n.tipo_extraido = 'TD-DARF', "
        "n.tipo_extraido_por = 'extrator'",
        {"d": dossie},
    )
    _de_novo(settings, documento_id)
    d = _um(driver, "MATCH (n:Documento {teste_extrator: $d}) RETURN n", {"d": dossie})["n"]
    assert "tipo_extraido" not in d
    assert "tipo_extraido_por" not in d


def test_documento_de_outro_ano_entra_marcado_sem_fatos(
    settings: Settings, driver: Driver, dossie: str
) -> None:  # decisão do Maestro (V11 no Marco 2)
    doc = _primeiro("TD-DARF")  # ano-calendário 2025, informado como 2025 na ingestão
    _membro(driver, settings, dossie, doc.cpfs["contribuinte"], None, ano=2026)
    _registrar(settings, driver, doc, dossie)
    assert _processar(settings) == _resumo(reservados=1, divergencia_periodo=1)
    assert _fatos(driver, dossie)["fatos"] == 0
    d = _um(driver, "MATCH (n:Documento {teste_extrator: $d}) RETURN n", {"d": dossie})["n"]
    assert (d["extracao_status"], d["divergencia_periodo"], d["ano_calendario"]) == (
        "ok",
        True,
        2025,
    )


# ------------------------------------------------------- rodada 2 do Lince no #128


@pytest.mark.parametrize("autor", ["declaracao", None])  # None: leitura antiga, sem autor
def test_declaracao_com_recibo_no_cabecalho_nao_perde_o_tipo(
    settings: Settings, driver: Driver, dossie: str, autor: str | None
) -> None:
    declaracao = DocSintetico(nome="declaracao-com-recibo", tipo="?", gabarito={}, paginas=[[
        "DECLARAÇÃO DE AJUSTE ANUAL", "Data de nascimento: 01/01/1980",
        "Nº do recibo da declaração anterior: 1234567890",
    ]])  # fmt: skip
    _membro(driver, settings, dossie, DOCS[0].cpfs["beneficiario"], None)
    documento_id = _registrar(settings, driver, declaracao, dossie)
    driver.execute_query(  # o que a carga da declaração (#113) grava
        "MATCH (n:Documento {teste_extrator: $d}) SET n.tipo_extraido = 'TD-DECLARACAO-ANTERIOR', "
        "n.tipo_extraido_por = $autor",
        {"d": dossie, "autor": autor},
    )
    _processar(settings)  # "RECIBO" no cabeçalho: o Extrator acha que é um recibo
    _de_novo(settings, documento_id)
    d = _um(driver, "MATCH (n:Documento {teste_extrator: $d}) RETURN n", {"d": dossie})["n"]
    assert d["tipo_extraido"] == "TD-DECLARACAO-ANTERIOR"
    assert d.get("tipo_extraido_por") == autor


def test_documento_da_declaracao_lido_como_recibo_ok_nao_gera_fatos(
    settings: Settings, driver: Driver, dossie: str
) -> None:
    recibo = _primeiro("TD-RECIBO-DESPESA-DEDUTIVEL")  # legível de ponta a ponta
    _membro(driver, settings, dossie, recibo.cpfs["pagador"], None)
    if recibo.cpfs["beneficiario"] != recibo.cpfs["pagador"]:
        driver.execute_query(
            "MATCH (d:Dossie {id: $d}) MERGE (p:PessoaFisica:Contribuinte {id_pseudonimo: $p}) "
            "MERGE (p)-[:DEPENDENTE_EM]->(d)",
            {
                "d": dossie,
                "p": pseudonimizar_cpf(recibo.cpfs["beneficiario"], settings.pseudonimo_key),
            },
        )
    _registrar(settings, driver, recibo, dossie)
    driver.execute_query(
        "MATCH (n:Documento {teste_extrator: $d}) SET n.tipo_extraido = 'TD-DECLARACAO-ANTERIOR', "
        "n.tipo_extraido_por = 'declaracao'",
        {"d": dossie},
    )
    assert _processar(settings) == _resumo(reservados=1, revisao=1)
    assert _fatos(driver, dossie)["fatos"] == 0
    d = _um(driver, "MATCH (n:Documento {teste_extrator: $d}) RETURN n", {"d": dossie})["n"]
    assert d["extracao_motivos"] == ["documento lido por outra carga especializada"]
    assert (d["tipo_extraido"], d["tipo_extraido_por"]) == ("TD-DECLARACAO-ANTERIOR", "declaracao")


# -------------------------------------------- e-CAC: o "esperado" do Verificador (#132)


def test_consultas_do_ecac_pela_fila_viram_fatos_esperados(
    settings: Settings, driver: Driver, dossie: str
) -> None:
    fontes = _primeiro("TD-RELATORIO-FONTES-PAGADORAS")
    darfs = _primeiro("TD-RELACAO-DARFS")
    _membro(driver, settings, dossie, fontes.cpfs["beneficiario"], None)
    driver.execute_query(
        "MATCH (d:Dossie {id: $d}) MERGE (p:PessoaFisica:Contribuinte {id_pseudonimo: $p}) "
        "MERGE (p)-[:DEPENDENTE_EM]->(d)",
        {"d": dossie, "p": pseudonimizar_cpf(darfs.cpfs["contribuinte"], settings.pseudonimo_key)},
    )
    _registrar(settings, driver, fontes, dossie)
    _registrar(settings, driver, darfs, dossie)
    assert _processar(settings) == _resumo(reservados=2, ok=2)
    r = _um(
        driver,
        "MATCH (:Dossie {id: $d})-[:CONTEM]->(f:FatoFiscal {fonte_dado: 'ecac'})"
        "-[:EXTRAIDO_DE]->(doc:Documento) RETURN count(f) AS fatos, "
        "collect(DISTINCT f.natureza) AS naturezas, collect(DISTINCT doc.tipo_extraido) AS tipos",
        {"d": dossie},
    )
    linhas_darf = len([k for k in darfs.gabarito if k.startswith("valor_total:")])
    linhas_fonte = len([k for k in fontes.gabarito if k.startswith("rendimento:")])
    decimos = len([k for k, v in fontes.gabarito.items()
                   if k.startswith("decimo_terceiro:") and v > 0])  # type: ignore[operator]  # fmt: skip
    assert r["fatos"] == linhas_darf + linhas_fonte + decimos
    assert set(r["naturezas"]) <= {"rendimento_tributavel_pj", "rendimento_exclusivo_pj",
                                   "imposto_pago_darf"}  # fmt: skip
    assert set(r["tipos"]) == {"TD-RELATORIO-FONTES-PAGADORAS", "TD-RELACAO-DARFS"}


def _item(
    driver: Driver,
    dossie: str,
    iid: str,
    identificador: str,
    grupo: str,
    codigo: str,
    dono: str | None = None,
) -> None:
    """Bem do titular, ou do membro de pseudônimo ``dono``."""
    driver.execute_query(
        "MATCH (p:PessoaFisica)-[:TITULAR_DE|DEPENDENTE_EM]->(:Dossie {id: $d}) "
        "WHERE ($dono IS NULL AND (p)-[:TITULAR_DE]->()) OR p.id_pseudonimo = $dono "
        "MERGE (i:ItemPatrimonial:Contribuinte {id: $i}) SET i.identificador = $ident, "
        "i.natureza = 'ativo', i.tipo_codigo = 'TI-CONTA-APLICACAO', i.grupo_receita = $g, "
        "i.codigo_receita = $c, i.teste_extrator = $d MERGE (p)-[:POSSUI]->(i)",
        {"d": dossie, "i": f"{dossie}/{iid}", "ident": identificador, "g": grupo, "c": codigo,
         "dono": dono},
    )  # fmt: skip


def _dependente(driver: Driver, dossie: str, pseudonimo: str) -> None:
    driver.execute_query(
        "MATCH (d:Dossie {id: $d}) MERGE (p:PessoaFisica:Contribuinte {id_pseudonimo: $p}) "
        "SET p.teste_extrator = $d MERGE (p)-[:DEPENDENTE_EM]->(d)",
        {"d": dossie, "p": pseudonimo},
    )


def _cnpj_formatado(c: str) -> str:
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"


def _saldos(driver: Driver, dossie: str) -> Any:
    return _um(
        driver,
        "MATCH (s:Saldo {fonte_dado: 'documento'}) WHERE s.id STARTS WITH $d "
        "OPTIONAL MATCH (i:ItemPatrimonial)-[t:TEM_SALDO]->(s) "
        "OPTIONAL MATCH (doc:Documento)-[r:REFERE_SE_A]->(:ItemPatrimonial) "
        "WHERE doc.teste_extrator = $d "
        "RETURN count(DISTINCT s) AS saldos, count(DISTINCT t) AS tem_saldo, "
        "collect(DISTINCT [i.id, s.produto]) AS casados, "
        "count(DISTINCT CASE WHEN r.carga = 'extrator' THEN r END) AS refere_nossa, "
        "count(DISTINCT CASE WHEN r.carga = 'curadoria' THEN r END) AS refere_alheia, "
        "collect(DISTINCT s.casamento) AS casamentos",
        {"d": dossie},
    )


def test_saldos_do_informe_casam_so_com_item_unico_e_seguem_o_casamento(
    settings: Settings, driver: Driver, dossie: str
) -> None:  # parte 3c
    doc = _primeiro("TD-INFORME-FINANCEIRO")
    g = doc.gabarito
    c = str(g["fonte_cnpj"])
    formatado = f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"
    produtos = {n.split(":")[1] for n in g if str(n).startswith("saldo:")}
    _membro(driver, settings, dossie, doc.cpfs["beneficiario"], None)
    _item(driver, dossie, "cdb", f"CDB no banco sintético, CNPJ {formatado}", "04", "02")
    _item(driver, dossie, "poup", f"Poupança, CNPJ {formatado}", "04", "01")
    _item(driver, dossie, "lci", "LCI em outro banco, CNPJ 99.888.777/0001-66", "04", "03")
    documento_id = _registrar(settings, driver, doc, dossie)
    driver.execute_query(  # vínculo de outra carga entre as mesmas pontas: não duplica
        "MATCH (doc:Documento {teste_extrator: $d}), (i:ItemPatrimonial {id: $i}) "
        "CREATE (doc)-[:REFERE_SE_A {carga: 'curadoria'}]->(i)",
        {"d": dossie, "i": f"{dossie}/poup"},
    )
    assert _processar(settings)["ok"] == 1
    r = _saldos(driver, dossie)
    casaveis = {"cdb", "poupanca"} & produtos
    assert r["saldos"] == 2 * len(produtos)  # todo produto vira Saldo, casado ou não
    assert r["tem_saldo"] == 2 * len(casaveis)
    assert {p for _, p in r["casados"] if _ is not None} == casaveis
    assert (r["refere_nossa"], r["refere_alheia"]) == (int("cdb" in casaveis), 1)
    primeira = dict(r)
    assert _de_novo(settings, documento_id)["ok"] == 1  # idempotente
    assert dict(_saldos(driver, dossie)) == primeira
    driver.execute_query(  # o CDB perde o CNPJ no identificador: o casamento sai
        "MATCH (i:ItemPatrimonial {id: $i}) SET i.identificador = 'CDB no banco sintético'",
        {"i": f"{dossie}/cdb"},
    )
    assert _de_novo(settings, documento_id)["ok"] == 1
    r = _saldos(driver, dossie)
    assert r["saldos"] == 2 * len(produtos)
    assert r["tem_saldo"] == 2 * len({"poupanca"} & produtos)
    assert (r["refere_nossa"], r["refere_alheia"]) == (0, 1)  # o alheio fica


def test_autoria_conferida_na_transacao(settings: Settings, driver: Driver, dossie: str) -> None:
    from irpf_ai.agents.extrator.grafo import mapear, plano_extracao
    from irpf_ai.graph.membros import Membros
    from irpf_ai.pipelines.carga_remota import ColisaoError

    doc = _primeiro("TD-DARF")
    _membro(driver, settings, dossie, doc.cpfs["contribuinte"], None)
    _registrar(settings, driver, doc, dossie)
    h = _um(driver, "MATCH (n:Documento {teste_extrator: $d}) RETURN n.hash AS h", {"d": dossie})[
        "h"
    ]
    from tests.unit.agents.test_extrator_grafo import _extrair  # mesmo caminho do Extrator

    pseudo = pseudonimizar_cpf(doc.cpfs["contribuinte"], settings.pseudonimo_key)
    ext = _extrair(doc)
    ext.campos["contribuinte"] = type(ext.campos["contribuinte"])(
        pseudo, 1, "trecho", 1.0
    )  # o pseudônimo do ambiente do teste
    plano_carga = plano_extracao(
        mapear(ext, documento=h, membros=Membros(dossie, 2025, True, frozenset({pseudo}))), "test"
    )
    # outra carga especializada assume o documento DEPOIS da leitura e ANTES da escrita
    driver.execute_query(
        "MATCH (n:Documento {hash: $h}) SET n.tipo_extraido = 'TD-DECLARACAO-ANTERIOR', "
        "n.tipo_extraido_por = 'declaracao'",
        {"h": h},
    )
    with pytest.raises(ColisaoError, match="outra carga especializada"):
        executor_local(settings)(plano_carga)
    assert _fatos(driver, dossie)["fatos"] == 0
    r = _um(driver, "MATCH (n:Documento {hash: $h}) RETURN n.tipo_extraido_por AS p", {"h": h})
    assert r["p"] == "declaracao"


def test_informe_do_dependente_nao_atualiza_o_bem_do_titular(
    settings: Settings, driver: Driver, dossie: str
) -> None:  # revisão do Lince no #159, item 1
    from irpf_ai.pipelines.sinteticos import cpf_sintetico

    doc = _primeiro("TD-INFORME-FINANCEIRO")
    assert any(str(n).startswith("saldo:cdb:") for n in doc.gabarito)
    banco = _cnpj_formatado(str(doc.gabarito["fonte_cnpj"]))
    _membro(driver, settings, dossie, cpf_sintetico("titular-do-teste-3c"), None)
    dependente = pseudonimizar_cpf(doc.cpfs["beneficiario"], settings.pseudonimo_key)
    _dependente(driver, dossie, dependente)  # o informe é do dependente
    _item(driver, dossie, "cdb-titular", f"CDB do titular, CNPJ {banco}", "04", "02")
    documento_id = _registrar(settings, driver, doc, dossie)
    assert _processar(settings)["ok"] == 1
    r = _saldos(driver, dossie)
    assert (r["tem_saldo"], r["refere_nossa"]) == (0, 0)  # o CDB do titular não recebe nada
    # agora cada membro tem uma conta compatível no mesmo banco: só a do dependente casa
    _item(driver, dossie, "cdb-dep", f"CDB do dependente, CNPJ {banco}", "04", "02", dependente)
    assert _de_novo(settings, documento_id)["ok"] == 1
    r = _saldos(driver, dossie)
    assert (r["tem_saldo"], r["refere_nossa"]) == (2, 1)
    assert {i for i, p in r["casados"] if p == "cdb"} == {f"{dossie}/cdb-dep"}


def test_autoria_travada_contra_gravacao_concorrente(
    settings: Settings, driver: Driver, dossie: str
) -> None:  # revisão do Lince no #159, item 2
    import threading
    import time

    from irpf_ai.agents.extrator.grafo import mapear, plano_extracao
    from irpf_ai.agents.extrator.saldos import ITENS_DO_BENEFICIARIO, itens_de
    from irpf_ai.graph.membros import Membros
    from irpf_ai.pipelines.carga_remota import ColisaoError
    from tests.unit.agents.test_extrator_grafo import _extrair

    doc = _primeiro("TD-INFORME-FINANCEIRO")
    banco = _cnpj_formatado(str(doc.gabarito["fonte_cnpj"]))
    _membro(driver, settings, dossie, doc.cpfs["beneficiario"], None)
    _item(driver, dossie, "cdb", f"CDB, CNPJ {banco}", "04", "02")
    _registrar(settings, driver, doc, dossie)
    h = _um(driver, "MATCH (n:Documento {teste_extrator: $d}) RETURN n.hash AS h", {"d": dossie})[
        "h"
    ]
    pseudo = pseudonimizar_cpf(doc.cpfs["beneficiario"], settings.pseudonimo_key)
    ext = _extrair(doc)
    ext.campos["beneficiario"] = type(ext.campos["beneficiario"])(pseudo, 1, "trecho", 1.0)
    registros, _, _ = driver.execute_query(
        ITENS_DO_BENEFICIARIO, {"hash": h, "beneficiario": pseudo}
    )
    membros = Membros(dossie, 2025, True, frozenset({pseudo}))
    m = mapear(ext, documento=h, membros=membros, itens=itens_de([dict(r) for r in registros]))
    assert any(n.label == "Saldo" for n in m.nos)
    assert m.itens
    plano_carga = plano_extracao(m, "test")
    resultado: dict[str, BaseException | bool] = {}

    def rodar() -> None:
        try:
            executor_local(settings)(plano_carga)
            resultado["gravou"] = True
        except BaseException as erro:
            resultado["erro"] = erro

    with driver.session() as sessao:
        tx = sessao.begin_transaction()  # a declaração assume o documento, ainda sem commit
        tx.run("MATCH (n:Documento {hash: $h}) SET n.tipo_extraido = 'TD-DECLARACAO-ANTERIOR', "
               "n.tipo_extraido_por = 'declaracao'", {"h": h}).consume()  # fmt: skip
        t = threading.Thread(target=rodar)
        t.start()
        for _ in range(150):  # espera o plano parar na trava do Documento
            r = _um(driver, "SHOW TRANSACTIONS YIELD status WHERE status STARTS WITH 'Blocked' "
                            "RETURN count(*) AS n", {})  # fmt: skip
            if r["n"]:
                break
            time.sleep(0.1)
        else:
            pytest.fail("o plano não esperou a trava do Documento")
        tx.commit()
    t.join(timeout=60)
    assert isinstance(resultado.get("erro"), ColisaoError), resultado
    r = _um(driver, "MATCH (n:Documento {hash: $h}) RETURN n.tipo_extraido AS t, "
                    "n.tipo_extraido_por AS p", {"h": h})  # fmt: skip
    assert (r["t"], r["p"]) == ("TD-DECLARACAO-ANTERIOR", "declaracao")
    assert _saldos(driver, dossie)["saldos"] == 0


# ------------------------------------------- beneficiário do fato (#132, V01 e V08)


def _beneficiarios(driver: Driver, dossie: str) -> Any:
    registros, _, _ = driver.execute_query(
        "MATCH (:Dossie {id: $d})-[:CONTEM]->(f:FatoFiscal)-[r:BENEFICIARIO]->(p:PessoaFisica) "
        "RETURN f.natureza AS natureza, p.id_pseudonimo AS pessoa, r.carga AS carga "
        "ORDER BY f.id",
        {"d": dossie},
    )
    return [tuple(r.values()) for r in registros]


@pytest.mark.parametrize("tipo", ["TD-INFORME-RENDIMENTOS-PJ", "TD-RELATORIO-FONTES-PAGADORAS"])
def test_fato_da_ingestao_fica_ligado_ao_beneficiario_do_dossie(
    settings: Settings, driver: Driver, dossie: str, tipo: str
) -> None:
    doc = _primeiro(tipo)
    _membro(driver, settings, dossie, doc.cpfs["beneficiario"], None)
    pseudonimo = pseudonimizar_cpf(doc.cpfs["beneficiario"], settings.pseudonimo_key)
    _registrar(settings, driver, doc, dossie)

    assert _processar(settings)["ok"] == 1

    ligados = _beneficiarios(driver, dossie)
    total = _um(driver, "MATCH (:Dossie {id: $d})-[:CONTEM]->(f:FatoFiscal) RETURN count(f) AS n",
                {"d": dossie})["n"]  # fmt: skip
    assert len(ligados) == total > 0
    assert {(p, c) for _, p, c in ligados} == {(pseudonimo, "extrator")}


def test_beneficiario_segue_o_membro_e_o_de_outra_carga_prevalece(
    settings: Settings, driver: Driver, dossie: str
) -> None:
    doc = _primeiro("TD-INFORME-RENDIMENTOS-PJ")
    _membro(driver, settings, dossie, doc.cpfs["beneficiario"], None)
    documento_id = _registrar(settings, driver, doc, dossie)
    assert _processar(settings)["ok"] == 1
    # O vínculo de um fato passa a ser de outra carga (ex.: curadoria): fica, sem duplicar.
    driver.execute_query(
        "MATCH (:Dossie {id: $d})-[:CONTEM]->(f:FatoFiscal)-[r:BENEFICIARIO]->() "
        "WITH r ORDER BY f.id LIMIT 1 SET r.carga = 'outra'",
        {"d": dossie},
    )

    assert _de_novo(settings, documento_id)["ok"] == 1

    ligados = _beneficiarios(driver, dossie)
    total = _um(driver, "MATCH (:Dossie {id: $d})-[:CONTEM]->(f:FatoFiscal) RETURN count(f) AS n",
                {"d": dossie})["n"]  # fmt: skip
    assert len(ligados) == total  # um vínculo por fato, o alheio no lugar do nosso
    assert [c for _, _, c in ligados].count("outra") == 1
    por_fato = _um(
        driver,
        "MATCH (:Dossie {id: $d})-[:CONTEM]->(f:FatoFiscal) "
        "RETURN max(COUNT { (f)-[:BENEFICIARIO]->() }) AS maximo",
        {"d": dossie},
    )
    assert por_fato["maximo"] == 1  # nunca dois vínculos do mesmo fato à mesma pessoa


# ------------------------------------------- a ata de lucros no próprio :Documento (#222)


def _documento(driver: Driver, dossie: str) -> dict[str, Any]:
    return dict(
        _um(driver, "MATCH (n:Documento {teste_extrator: $d}) RETURN n", {"d": dossie})["n"]
    )


def _v11(settings: Settings, dossie: str) -> list[Any]:
    async def rodar() -> list[Any]:
        graph = GraphClient.from_settings(settings)
        try:
            return await V11().avaliar(graph, dossie)
        finally:
            await graph.close()

    return asyncio.run(rodar())


def test_a_ata_pela_fila_grava_os_campos_no_documento_e_a_v11_nao_cobra_o_ano(
    settings: Settings, driver: Driver, dossie: str
) -> None:
    ata = _primeiro(ATA)
    _membro(driver, settings, dossie, cpf_sintetico("titular-da-ata"), None, ano=2026)
    documento_id = _registrar(settings, driver, ata, dossie)  # o ano da ingestão é 2025
    driver.execute_query(  # o que uma leitura antiga, do próprio Extrator, deixou
        "MATCH (n:Documento {teste_extrator: $d}) SET n.tipo_extraido = 'TD-ATA', "
        "n.tipo_extraido_por = 'extrator', n.cnpj_empresa = 'antigo', n.valor_aprovado = 1.0",
        {"d": dossie},
    )

    assert _processar(settings) == _resumo(reservados=1, ok=1)
    lido = _documento(driver, dossie)
    g = ata.gabarito
    assert {n: lido.get(n) for n in ata_lucros.Esquema.model_fields} == {
        "cnpj_empresa": g["cnpj_empresa"],
        "data_ata": g["data_ata"].isoformat(),  # type: ignore[union-attr]
        "periodo_apuracao": g["periodo_apuracao"],
        "valor_aprovado": float(g["valor_aprovado"]),  # type: ignore[arg-type]
        "forma_pagamento": g["forma_pagamento"],
    }
    assert lido["extracao_campos"] == list(ata_lucros.Esquema.model_fields)
    assert len(lido["extracao_paginas"]) == len(lido["extracao_trechos_sha256"]) == 5
    assert (lido["tipo_extraido"], lido["tipo_extraido_por"]) == (ATA, "extrator")
    assert _fatos(driver, dossie)["fatos"] == 0
    assert _um(driver, "MATCH (n:Documento {teste_extrator: $d})-[r:EMITIDO_POR]->() "
                       "RETURN count(r) AS n", {"d": dossie})["n"] == 0  # fmt: skip
    assert _v11(settings, dossie) == []  # ata de 2025 num dossiê de 2026
    driver.execute_query(  # e, se fosse um informe, a V11 cobraria
        "MATCH (n:Documento {teste_extrator: $d}) SET n.tipo_codigo = 'TD-INFORME-RENDIMENTOS-PJ'",
        {"d": dossie},
    )
    assert [a.situacao for a in _v11(settings, dossie)] == ["divergente"]
    driver.execute_query(
        "MATCH (n:Documento {teste_extrator: $d}) REMOVE n.tipo_codigo", {"d": dossie}
    )

    assert _de_novo(settings, documento_id)["ok"] == 1  # a mesma leitura não muda nada
    assert {**_documento(driver, dossie), "extraido_em": 0} == {**lido, "extraido_em": 0}


def _trocar_texto(settings: Settings, documento_id: str, paginas: list[list[str]]) -> None:
    """O documento com outro texto, como se o Extrator novo lesse outra coisa nele."""
    postgres_sql(settings, "DELETE FROM documento_paginas WHERE documento_id = :i",
                 {"i": documento_id})  # fmt: skip
    for n, p in enumerate(paginas, start=1):
        postgres_sql(settings, "INSERT INTO documento_paginas (documento_id, numero, texto) "
                     "VALUES (:i, :n, :t)", {"i": documento_id, "n": n, "t": "\n".join(p)})  # fmt: skip


def test_a_leitura_nova_apaga_o_campo_que_nao_le_mais(
    settings: Settings, driver: Driver, dossie: str
) -> None:
    ata = _primeiro(ATA)
    _membro(driver, settings, dossie, cpf_sintetico("titular-da-ata"), None)
    documento_id = _registrar(settings, driver, ata, dossie)
    assert _processar(settings)["ok"] == 1
    paginas = [
        [
            "ATA DE REUNIÃO DE SÓCIOS",
            "Data: 22/12/2025.",
            "Assunto: distribuição de lucros de 2025.",
        ]
    ]
    _trocar_texto(settings, documento_id, paginas)

    assert _de_novo(settings, documento_id)["revisao"] == 1  # sem o CNPJ da empresa
    lido = _documento(driver, dossie)
    assert (lido["data_ata"], lido["periodo_apuracao"]) == ("2025-12-22", 2025)
    assert lido["extracao_campos"] == ["data_ata", "periodo_apuracao"]
    assert not {"cnpj_empresa", "valor_aprovado", "forma_pagamento"} & set(lido)

    _trocar_texto(settings, documento_id, [["Texto sem layout conhecido"]])
    assert _de_novo(settings, documento_id)["revisao"] == 1
    lido = _documento(driver, dossie)
    assert not {*ata_lucros.Esquema.model_fields, "extracao_campos", "tipo_extraido"} & set(lido)


def test_a_ata_lida_por_outra_carga_nao_recebe_os_campos(
    settings: Settings, driver: Driver, dossie: str
) -> None:
    _membro(driver, settings, dossie, cpf_sintetico("titular-da-ata"), None)
    _registrar(settings, driver, _primeiro(ATA), dossie)
    driver.execute_query(
        "MATCH (n:Documento {teste_extrator: $d}) SET n.tipo_extraido = 'TD-DECLARACAO-ANTERIOR', "
        "n.tipo_extraido_por = 'declaracao', n.data_ata = 'de outra carga'",
        {"d": dossie},
    )
    assert _processar(settings) == _resumo(reservados=1, revisao=1)
    lido = _documento(driver, dossie)
    assert (lido["tipo_extraido"], lido["data_ata"]) == ("TD-DECLARACAO-ANTERIOR", "de outra carga")
    assert not {"cnpj_empresa", "periodo_apuracao", "extracao_campos"} & set(lido)
