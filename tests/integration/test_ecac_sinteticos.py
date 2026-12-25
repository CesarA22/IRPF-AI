"""Carga sintética das consultas do e-CAC sobre os SINT-CT, num Neo4j 5 real (#132, ADR 0010).

É o que a medição do Verificador usa offline: #11 + consultas, pelo mesmo parser e plano do
Extrator, sem worker nem OCR.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from neo4j import AsyncGraphDatabase, Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.checks.verificador.regras.v11 import V11
from irpf_ai.core.security import pseudonimizar_cpf, pseudonimizar_texto
from irpf_ai.graph.client import GraphClient
from irpf_ai.graph.documentos import INTEGRAR
from irpf_ai.pipelines import ecac_sinteticos as ecac
from irpf_ai.pipelines.carga_remota import ColisaoError, executar
from irpf_ai.pipelines.sinteticos import SPEC_PADRAO, carregar_spec, gerar, plano_sintetico
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

CHAVE = SecretStr("chave-de-teste-ecac-integracao-" + "s" * 32)
SPEC, CASOS = carregar_spec(SPEC_PADRAO), ecac.carregar_ecac()
GABARITO_11 = yaml.safe_load(Path("data/seed/sinteticos/gabarito.yaml").read_text(encoding="utf-8"))


@pytest.fixture
def conn(neo4j_exclusivo: Neo4jConn) -> Neo4jConn:
    return neo4j_exclusivo


@pytest.fixture
def driver(conn: Neo4jConn) -> Iterator[Driver]:
    with GraphDatabase.driver(conn.uri, auth=(conn.username, conn.password)) as d:
        yield d
        d.execute_query("MATCH (n:Contribuinte) DETACH DELETE n")
        d.execute_query("MATCH (c:CargaControle) DELETE c")


def _executar(conn: Neo4jConn, plano: dict[str, Any]) -> Any:
    return executar(copy.deepcopy(plano), uri=conn.uri, usuario=conn.username,
                    senha=conn.password, banco="neo4j")  # fmt: skip


def _carregar(conn: Neo4jConn) -> None:
    _executar(conn, plano_sintetico(gerar(SPEC, lambda c: pseudonimizar_cpf(c, CHAVE)), "test"))
    planos, _ = ecac.planos_ecac(
        SPEC, CASOS, "test",
        pseudonimizar_texto=lambda t: pseudonimizar_texto(t, CHAVE),
        pseudonimizar_cpf=lambda c: pseudonimizar_cpf(c, CHAVE),
    )  # fmt: skip
    for p in planos:
        _executar(conn, p)


def _retrato(driver: Driver) -> tuple[Any, ...]:
    registros, _, _ = driver.execute_query(
        "RETURN COUNT { (:Contribuinte) } AS nos, COUNT { ()-[]->() } AS rels, "
        "COUNT { (:FatoFiscal {fonte_dado: 'ecac'}) } AS ecac"
    )
    return tuple(registros[0].values())


def test_gabarito_do_ecac_existe_no_grafo_e_a_carga_e_idempotente(
    conn: Neo4jConn, driver: Driver
) -> None:
    _carregar(conn)
    g = yaml.safe_load(ecac.GABARITO_ECAC.read_text(encoding="utf-8"))
    for caso in g["casos"]:
        alvo, documento = caso["alvo"].split(":", 1)[1], caso["documento"].split(":", 1)[1]
        if "/fato/" in alvo:  # fonte ausente do relatório: o alvo é o recebido do #11
            registros, _, _ = driver.execute_query(
                "MATCH (d:Dossie {id: $dossie})-[:CONTEM]->(f:FatoFiscal {id: $alvo}) "
                "WHERE f.fonte_dado IS NULL MATCH (doc:Documento {hash: $doc})-[:INTEGRA]->(d) "
                "RETURN count(f) AS n",
                {"dossie": caso["dossie"], "alvo": alvo, "doc": documento},
            )
            assert registros[0]["n"] == 1, caso
            continue
        registros, _, _ = driver.execute_query(
            "MATCH (d:Dossie {id: $dossie})-[:CONTEM]->(f:FatoFiscal {id: $alvo, fonte_dado: 'ecac'})"
            "-[:EXTRAIDO_DE]->(doc:Documento {hash: $doc})-[:INTEGRA]->(d) RETURN count(f) AS n",
            {"dossie": caso["dossie"], "alvo": alvo, "doc": documento},
        )
        assert registros[0]["n"] == 1, caso
        if "recebido" in caso:  # o recebido é o fato do #11, sem fonte_dado
            registros, _, _ = driver.execute_query(
                "MATCH (f:FatoFiscal {id: $id}) WHERE f.fonte_dado IS NULL RETURN count(f) AS n",
                {"id": caso["recebido"].split(":", 1)[1]},
            )
            assert registros[0]["n"] == 1, caso
    registros, _, _ = driver.execute_query(
        "MATCH (doc:Documento {tipo_extraido: 'TD-INFORME-RENDIMENTOS-PJ', "
        "extracao_status: 'revisao'})-[:INTEGRA]->(:Dossie {id: 'SINT-CT-005'}) "
        "RETURN count(doc) AS n, COUNT { (:FatoFiscal)-[:EXTRAIDO_DE]->(doc) } AS fatos"
    )
    assert (registros[0]["n"], registros[0]["fatos"]) == (1, 0)  # o informe em revisão
    uma_vez = _retrato(driver)
    _carregar(conn)  # de novo: nada duplica
    assert _retrato(driver) == uma_vez
    _executar(conn, plano_sintetico(gerar(SPEC, lambda c: pseudonimizar_cpf(c, CHAVE)), "test"))
    assert _retrato(driver) == uma_vez  # a recarga do #11 não apaga o e-CAC


# ------------------------------------------------------- rodada 1 do Lince no #142


def _planos(chave: SecretStr, casos: ecac.EcacSpec = CASOS) -> list[dict[str, Any]]:
    planos, _ = ecac.planos_ecac(
        SPEC, casos, "test",
        pseudonimizar_texto=lambda t: pseudonimizar_texto(t, chave),
        pseudonimizar_cpf=lambda c: pseudonimizar_cpf(c, chave),
    )  # fmt: skip
    return planos


def _contribuinte(driver: Driver) -> int:
    registros, _, _ = driver.execute_query("MATCH (n:Contribuinte) RETURN count(n) AS n")
    return int(registros[0]["n"])


def test_sem_o_11_ou_com_outra_chave_nada_e_gravado(conn: Neo4jConn, driver: Driver) -> None:
    primeiro = _planos(CHAVE)[0]
    with pytest.raises(ColisaoError, match="dossiê sintético ou membro divergente"):
        _executar(conn, primeiro)  # banco vazio
    assert _contribuinte(driver) == 0
    outra = SecretStr("outra-chave-do-ambiente-rotacionada-" + "t" * 32)
    _executar(conn, plano_sintetico(gerar(SPEC, lambda c: pseudonimizar_cpf(c, outra)), "test"))
    antes = _retrato(driver)
    with pytest.raises(ColisaoError, match="dossiê sintético ou membro divergente"):
        _executar(conn, primeiro)  # o #11 está com outra chave: os titulares não batem
    assert _retrato(driver) == antes


def test_troca_de_pdf_preserva_ingestao_evidencia_e_vinculo_externo(
    conn: Neo4jConn, driver: Driver
) -> None:
    _carregar(conn)
    antigo = next(c for c in ecac.gerar_consultas(SPEC, CASOS)
                  if c.dossie == "SINT-CT-001" and c.doc.tipo == "TD-RELACAO-DARFS")  # fmt: skip
    driver.execute_query(INTEGRAR, {"id": "ingestao-ecac", "hash": antigo.hash,
                                    "dossie_id": "SINT-CT-001", "mime": "application/pdf",
                                    "paginas": 1, "ano_calendario": 2026})  # fmt: skip
    driver.execute_query(  # evidência de um apontamento e um vínculo externo num fato
        "MATCH (doc:Documento {hash: $h}) MATCH (f:FatoFiscal {escopo_carga: $h}) "
        "CREATE (:Apontamento:Contribuinte {id: 'ap-teste'})-[:FUNDAMENTADO_EM {carga: 'verificador'}]->(doc) "
        "CREATE (:Contribuinte:Sentinela {id: 'sentinela'})-[:REFERE_SE_A {carga: 'outra'}]->(f)",
        {"h": antigo.hash},
    )
    bruto = CASOS.model_dump(mode="json")
    bruto["darfs"]["extras"][0]["valor"] = "1999.00"  # outra guia: outro PDF e outro hash
    novos = _planos(CHAVE, ecac.EcacSpec.model_validate(bruto))
    for p in novos:
        _executar(conn, p)
    registros, _, _ = driver.execute_query(
        "MATCH (doc:Documento {hash: $h}) RETURN doc.id AS id, doc.carga AS carga, "
        "doc.retirado_de AS de, COUNT { (doc)-[:INTEGRA]->() } AS integra, "
        "COUNT { ()-[:FUNDAMENTADO_EM]->(doc) } AS evidencia",
        {"h": antigo.hash},
    )
    r = registros[0]
    assert (r["id"], r["carga"], r["de"]) == ("ingestao-ecac", None, ecac.DONO)
    assert (r["integra"], r["evidencia"]) == (1, 1)  # o INTEGRA da ingestão e a evidência ficam
    registros, _, _ = driver.execute_query(
        "MATCH (f:FatoFiscal {escopo_carga: $h}) RETURN f.carga AS carga, f.retirado_de AS de, "
        "COUNT { ()-[{carga: 'outra'}]->(f) } AS externo, COUNT { (f)-[{carga: 'extrator'}]-() } AS nossos",
        {"h": antigo.hash},
    )
    r = registros[0]
    assert (r["carga"], r["de"], r["externo"], r["nossos"]) == (None, "extrator", 1, 0)
    uma_vez = _retrato(driver)
    for p in novos:  # de novo: nada duplica
        _executar(conn, p)
    assert _retrato(driver) == uma_vez


async def test_v11_segue_nas_divergencias_do_gabarito_com_o_ecac_e_o_beneficiario(
    conn: Neo4jConn, driver: Driver
) -> None:
    """Com as consultas do e-CAC pelo Extrator, que agora liga cada fato ao beneficiário
    conferido (#132), a V11 continua exatamente nas divergências do gabarito do #11."""
    _carregar(conn)
    gabarito = GABARITO_11
    esperadas = {(d["dossie"], d["alvo"]) for d in gabarito["divergencias"]
                 if d["verificacao"] == "V11"}  # fmt: skip
    (r,) = driver.execute_query(
        "MATCH (:FatoFiscal {fonte_dado: 'ecac'})-[b:BENEFICIARIO {carga: 'extrator'}]->"
        "(:PessoaFisica) RETURN count(b) AS n"
    )[0]
    assert r["n"] > 0  # os fatos do e-CAC ficaram ligados ao beneficiário
    leitor = GraphClient(
        AsyncGraphDatabase.driver(conn.uri, auth=(conn.username, conn.password)),
        database="neo4j",
        query_timeout_s=10,
    )
    try:
        achados = {
            (d["dossie"], a.alvo)
            for d in gabarito["dossies"]
            for a in await V11().avaliar(leitor, d["dossie"])
        }
    finally:
        await leitor.close()

    assert achados == esperadas
    assert len(esperadas) == 2
