"""Declaração anterior (PDF sintético) → parser → dossiê em análise → Neo4j 5 real (#18).

Modelo do ADR 0003 seção 4: a declaração não cria Dossie. Ela é um Documento que INTEGRA o
dossiê em análise do mesmo titular (os SINT-CT do #11), com o saldo de 31/12 do ano anterior
nos itens da pessoa. As duas cargas convivem: cada uma só apaga o que é seu.
"""

from __future__ import annotations

import copy
import hashlib
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.core.security import pseudonimizar_cpf
from irpf_ai.graph.documentos import INTEGRAR
from irpf_ai.pipelines.carga_remota import ColisaoError, executar
from irpf_ai.pipelines.declaracao import parser
from irpf_ai.pipelines.declaracao.carga import (
    DONO,
    TIPO_DOCUMENTO,
    DossieAlvo,
    Mapeado,
    NaoCarregavelError,
    alvo_da_consulta,
    carregar_mapeamento,
    chave_titular,
    consulta_alvo,
    ids_sinteticos,
    mapear,
    plano_declaracao,
)
from irpf_ai.pipelines.declaracao.sintetica import DeclaracaoSintetica, de_spec
from irpf_ai.pipelines.manifesto import CONSULTA_CARGAS
from irpf_ai.pipelines.sinteticos import (
    CONTROLE,
    SPEC_PADRAO,
    carregar_spec,
    gerar,
    plano_sintetico,
)
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

CHAVE = SecretStr("chave-de-teste-a-" + "x" * 32)
SPEC = carregar_spec(SPEC_PADRAO)
IDS = ids_sinteticos(SPEC)
MAPA = carregar_mapeamento()
CONTA = "SINT-CT-001/conta-aurora"


def _pseudo(cpf: str) -> str:
    return pseudonimizar_cpf(cpf, CHAVE)


def _limpar(driver: Driver) -> None:
    """Só no Neo4j exclusivo do módulo (``neo4j_exclusivo``): o banco compartilhado nunca é
    tocado (a fixture confere uma sentinela lá)."""
    driver.execute_query("MATCH (n:Contribuinte) DETACH DELETE n")
    driver.execute_query(
        "MATCH (c:CargaControle) WHERE c.id = $c OR c.id STARTS WITH $d DELETE c",
        {"c": CONTROLE, "d": f"{DONO}:"},
    )


@pytest.fixture
def conn(neo4j_exclusivo: Neo4jConn) -> Neo4jConn:
    return neo4j_exclusivo


@pytest.fixture
def driver(conn: Neo4jConn) -> Iterator[Driver]:
    with GraphDatabase.driver(conn.uri, auth=(conn.username, conn.password)) as d:
        _limpar(d)
        yield d
        _limpar(d)


def _executar(conn: Neo4jConn, plano: dict[str, Any]) -> Any:
    return executar(
        copy.deepcopy(plano), uri=conn.uri, usuario=conn.username, senha=conn.password,
        banco="neo4j",
    )  # fmt: skip


def _um(driver: Driver, cypher: str, params: dict[str, Any] | None = None) -> Any:
    registros, _, _ = driver.execute_query(cypher, params or {})
    return registros[0]


def _sinteticos(conn: Neo4jConn) -> dict[str, Any]:
    plano = plano_sintetico(gerar(SPEC, _pseudo), "development")
    _executar(conn, plano)
    return plano


def _mapear(conn: Neo4jConn, dec: DeclaracaoSintetica, sintetico: bool = True) -> Mapeado:
    """Como a CLI: lê o dossiê em análise do grafo (só leitura) e mapeia."""
    pdf = dec.pdf()
    d = parser.extrair(pdf)
    assert d.cpf is not None
    assert d.ano_calendario is not None
    titular = chave_titular(d.cpf, _pseudo, IDS if sintetico else None)
    consulta = consulta_alvo(titular, d.ano_calendario + 1, sintetico=sintetico)
    lido = _executar(conn, {"ambiente": "development", **consulta})
    alvo = alvo_da_consulta(lido["resultados"]["alvo"])
    return mapear(d, hashlib.sha256(pdf).hexdigest(), mapeamento=MAPA, alvo=alvo,
                  titular=titular, sintetico=sintetico)  # fmt: skip


def _retrato(driver: Driver) -> tuple[Any, Any, Any]:
    nos = _um(driver, "MATCH (n:Contribuinte) RETURN count(n) AS n")["n"]
    rels = _um(driver, "MATCH (:Contribuinte)-[r]->(:Contribuinte) RETURN count(r) AS n")["n"]
    dossies = _um(driver, "MATCH (d:Dossie) RETURN count(d) AS n")["n"]
    return nos, rels, dossies


def _da_declaracao(driver: Driver) -> tuple[Any, Any]:
    nos = _um(driver, "MATCH (n:Contribuinte {carga: $d}) RETURN count(n) AS n", {"d": DONO})["n"]
    rels = _um(driver, "MATCH ()-[r {carga: $d}]->() RETURN count(r) AS n", {"d": DONO})["n"]
    return nos, rels


def _com_bem_extra(ct: str = "CT-001") -> DeclaracaoSintetica:
    dec = copy.deepcopy(de_spec(SPEC)[ct])
    dec.bens.append(("02", "01", "Veículo sintético vendido em 2026", "105 - BRASIL",
                     Decimal("40000.00"), Decimal("40000.00")))  # fmt: skip
    return dec


def test_ponta_a_ponta_no_dossie_em_analise_idempotente_e_convive_com_o_11(
    driver: Driver, conn: Neo4jConn
) -> None:
    sint = _sinteticos(conn)
    so_11 = _retrato(driver)
    saldo_11 = dict(_um(driver, "MATCH (s:Saldo {id: $s}) RETURN s",
                        {"s": f"{CONTA}/saldo/2025-12-31/declaracao"})["s"])  # fmt: skip
    planos = [plano_declaracao(_mapear(conn, de_spec(SPEC)[k]), "development")
              for k in ("CT-001", "CT-003")]  # fmt: skip
    for p in planos:
        _executar(conn, p)
    uma_vez, da_decl = _retrato(driver), _da_declaracao(driver)
    assert uma_vez[2] == so_11[2] == 8  # nenhum Dossie novo
    assert uma_vez[0] == so_11[0] + 2  # só os 2 Documentos: os saldos de 31/12/2025 já existiam
    for p in planos:  # de novo: nada duplica
        _executar(conn, p)
    assert _retrato(driver) == uma_vez
    _executar(conn, sint)  # o #11 recarregado não apaga as relações da declaração
    assert _retrato(driver) == uma_vez
    assert _da_declaracao(driver) == da_decl
    r = _um(
        driver,
        "MATCH (doc:Documento {tipo_codigo: 'TD-DECLARACAO-ANTERIOR'})-[:INTEGRA]->"
        "(d:Dossie {id: 'SINT-CT-001'}) "
        "MATCH (doc)-[:REFERE_SE_A]->(i:ItemPatrimonial {id: $i})-[:TEM_SALDO]->"
        "(s:Saldo {data: date('2025-12-31'), fonte_dado: 'declaracao'})-[e:EXTRAIDO_DE]->(doc) "
        "RETURN doc.ano_calendario AS ac, s AS s, e.pagina AS pagina, e.confianca AS c",
        {"i": CONTA},
    )
    assert (r["ac"], r["c"]) == (2025, 1.0)
    assert r["pagina"] >= 1
    assert dict(r["s"]) == saldo_11  # o saldo do #11 não foi regravado, só ganhou a origem


def test_item_so_da_declaracao_entra_sai_e_fica_se_tiver_vinculo_externo(
    driver: Driver, conn: Neo4jConn
) -> None:
    _sinteticos(conn)
    m = _mapear(conn, _com_bem_extra())
    _executar(conn, plano_declaracao(m, "development"))
    novo = next(n.chave for n in m.nos if n.label == "ItemPatrimonial")
    r = _um(
        driver,
        "MATCH (p:PessoaFisica {id_sintetico: 'SINT-PF-alfa'})-[:POSSUI]->(i:ItemPatrimonial {id: $i})"
        "<-[:REFERE_SE_A]-(:Documento)-[:INTEGRA]->(:Dossie {id: 'SINT-CT-001'}) "
        "RETURN i.carga AS carga, COUNT { (i)-[:TEM_SALDO]->() } AS saldos",
        {"i": novo},
    )
    assert (r["carga"], r["saldos"]) == (DONO, 1)
    # um mapeamento novo não pode casar o item desta carga com ele mesmo
    assert _mapear(conn, _com_bem_extra()).itens_novos == 1
    driver.execute_query(  # vínculo de outra carga (ex.: documento do cliente)
        "MATCH (i:ItemPatrimonial {id: $i}) "
        "CREATE (:Documento:Contribuinte {hash: 'externo-teste', teste_declaracao: true})"
        "-[:REFERE_SE_A]->(i)",
        {"i": novo},
    )
    _executar(conn, plano_declaracao(_mapear(conn, de_spec(SPEC)["CT-001"]),
                                           "development"))  # fmt: skip
    r = _um(
        driver,
        "MATCH (i:ItemPatrimonial {id: $i}) RETURN i.carga AS carga, i.retirado_de AS de, "
        "COUNT { (i)-[:TEM_SALDO]->() } AS saldos, COUNT { (i)--() } AS rels",
        {"i": novo},
    )
    assert (r["carga"], r["de"], r["saldos"], r["rels"]) == (None, DONO, 0, 1)
    _sinteticos(conn)  # o #11 recarregado não apaga o item retirado nem o vínculo alheio
    r = _um(driver, "MATCH (i:ItemPatrimonial {id: $i}) RETURN COUNT { (i)--() } AS rels",
            {"i": novo})  # fmt: skip
    assert r["rels"] == 1
    _executar(conn, plano_declaracao(_mapear(conn, _com_bem_extra()), "development"))
    r = _um(
        driver,
        "MATCH (i:ItemPatrimonial {id: $i}) RETURN i.carga AS carga, i.retirado_de AS de, "
        "COUNT { (i)-[:TEM_SALDO]->() } AS saldos",
        {"i": novo},
    )
    assert (r["carga"], r["de"], r["saldos"]) == (DONO, None, 1)
    driver.execute_query("MATCH (d:Documento {hash: 'externo-teste'}) DETACH DELETE d")
    _executar(conn, plano_declaracao(_mapear(conn, de_spec(SPEC)["CT-001"]),
                                           "development"))  # fmt: skip
    assert _um(driver, "MATCH (n) WHERE n.id STARTS WITH $i RETURN count(n) AS n",
               {"i": novo})["n"] == 0  # fmt: skip


def test_saldo_de_outra_carga_com_outro_valor_aborta_sem_gravar(
    driver: Driver, conn: Neo4jConn
) -> None:
    _sinteticos(conn)
    m = _mapear(conn, de_spec(SPEC)["CT-001"])
    driver.execute_query(
        "MATCH (s:Saldo {id: $s}) SET s.valor = 1.0", {"s": f"{CONTA}/saldo/2025-12-31/declaracao"}
    )
    with pytest.raises(ColisaoError, match="Saldo de outra carga com outro valor"):
        _executar(conn, plano_declaracao(m, "development"))
    assert _da_declaracao(driver) == (0, 0)


def test_documento_de_outra_origem_e_dossie_fora_de_analise_abortam(
    driver: Driver, conn: Neo4jConn
) -> None:
    _sinteticos(conn)
    m = _mapear(conn, de_spec(SPEC)["CT-001"])
    driver.execute_query(  # o mesmo PDF já entrou por outra via (ex.: ingestão)
        "CREATE (:Documento:Contribuinte {hash: $h, teste_declaracao: true, sintetico: true})",
        {"h": m.documento},
    )
    with pytest.raises(ColisaoError, match="Documento de outra origem"):
        _executar(conn, plano_declaracao(m, "development"))
    driver.execute_query("MATCH (d:Documento {hash: $h}) DETACH DELETE d", {"h": m.documento})
    driver.execute_query("MATCH (d:Dossie {id: 'SINT-CT-001'}) SET d.status = 'concluido'")
    with pytest.raises(ColisaoError, match="titular e dossiê em análise"):
        _executar(conn, plano_declaracao(m, "development"))
    assert _da_declaracao(driver) == (0, 0)


def test_troca_de_pdf_deixa_um_documento_e_apaga_o_antigo(driver: Driver, conn: Neo4jConn) -> None:
    _sinteticos(conn)
    a, b = de_spec(SPEC)["CT-001"], _com_bem_extra()
    hashes = []
    for dec in (a, b, a):
        m = _mapear(conn, dec)
        hashes.append(m.documento)
        _executar(conn, plano_declaracao(m, "development"))
    docs = _um(
        driver,
        "MATCH (d:Documento {tipo_codigo: 'TD-DECLARACAO-ANTERIOR'}) "
        "RETURN collect(d.hash) AS hashes, count(d) AS n",
    )
    assert (docs["n"], docs["hashes"]) == (1, [hashes[0]])  # o de B saiu, sem órfão
    assert hashes[0] != hashes[1]


def test_modo_real_nao_usa_pessoa_nem_dossie_sintetico(driver: Driver, conn: Neo4jConn) -> None:
    _sinteticos(conn)
    m = _mapear(conn, de_spec(SPEC)["CT-001"])
    _executar(conn, plano_declaracao(m, "development"))
    antes = _retrato(driver), _da_declaracao(driver)
    # o HMAC do titular é o mesmo da pessoa sintética: a leitura não a encontra no modo real
    with pytest.raises(NaoCarregavelError, match="nenhum dossiê"):
        _mapear(conn, _com_bem_extra(), sintetico=False)
    # e a guarda transacional recusa um plano real montado contra o dossiê sintético
    pdf = _com_bem_extra().pdf()
    d = parser.extrair(pdf)
    assert d.cpf is not None
    titular = chave_titular(d.cpf, _pseudo, None)
    alvo = DossieAlvo("SINT-CT-001", SPEC.ano_calendario, "aberto", {})
    real = mapear(d, hashlib.sha256(pdf).hexdigest(), mapeamento=MAPA, alvo=alvo,
                  titular=titular, sintetico=False)  # fmt: skip
    with pytest.raises(ColisaoError, match="titular e dossiê em análise"):
        _executar(conn, plano_declaracao(real, "development"))
    assert (_retrato(driver), _da_declaracao(driver)) == antes


# --------------------------------------- o mesmo PDF já veio pela ingestão (#5/#101, #91)


# O INTEGRAR real da ingestão (#101): MERGE pelo hash, atributos da ingestão só onde faltam,
# INTEGRA sem dono.
def _ingerir(driver: Driver, h: str, dossie: str = "SINT-CT-001") -> None:
    driver.execute_query(INTEGRAR, {"id": "ingestao-teste", "hash": h, "dossie_id": dossie,
                                    "mime": "application/pdf", "paginas": 3,
                                    "ano_calendario": 2025})  # fmt: skip


_DA_INGESTAO = {"id": "ingestao-teste", "mime": "application/pdf", "paginas": 3,
                "status": "recebido", "recebido_via": "ingestao"}  # fmt: skip


def _documento(driver: Driver, h: str) -> dict[str, Any]:
    return dict(_um(driver, "MATCH (d:Documento {hash: $h}) RETURN d", {"h": h})["d"])


def test_documento_que_veio_pela_ingestao_recebe_a_declaracao_sem_perder_nada(
    driver: Driver, conn: Neo4jConn
) -> None:
    _sinteticos(conn)
    m = _mapear(conn, de_spec(SPEC)["CT-001"])
    _ingerir(driver, m.documento, "SINT-CT-001")
    _executar(conn, plano_declaracao(m, "development"))
    doc = _documento(driver, m.documento)
    assert {k: doc[k] for k in _DA_INGESTAO} == _DA_INGESTAO  # nada da ingestão se perdeu
    assert "carga" not in doc  # o nó continua sendo da ingestão
    assert (doc["tipo_extraido"], doc["escopo_carga"]) == (TIPO_DOCUMENTO, "SINT-CT-001")
    assert doc["tipo_extraido_por"] == DONO  # o Extrator (#128) não apaga esta leitura
    assert "tipo_codigo" not in doc  # é do Classificador (#92, ADR 0008)
    r = _um(
        driver,
        "MATCH (doc:Documento {hash: $h}) RETURN COUNT { (doc)-[:INTEGRA]->() } AS integra, "
        "COUNT { (doc)-[:REFERE_SE_A {carga: $d}]->() } AS refere, "
        "COUNT { (:Saldo)-[:EXTRAIDO_DE {carga: $d}]->(doc) } AS saldos",
        {"h": m.documento, "d": DONO},
    )
    assert r["integra"] == 1  # o INTEGRA da ingestão, sem um segundo
    assert r["refere"] > 0
    assert r["refere"] == r["saldos"]
    uma_vez = _retrato(driver), _da_declaracao(driver)
    _executar(conn, plano_declaracao(m, "development"))  # de novo: nada duplica
    _ingerir(driver, m.documento, "SINT-CT-001")  # reenvio
    assert (_retrato(driver), _da_declaracao(driver)) == uma_vez
    # outro PDF da declaração: o documento da ingestão fica no dossiê, sem os vínculos da carga
    _executar(conn, plano_declaracao(_mapear(conn, _com_bem_extra()), "development"))
    r = _um(
        driver,
        "MATCH (doc:Documento {hash: $h}) RETURN COUNT { (doc)-[:INTEGRA]->() } AS integra, "
        "COUNT { (doc)-[{carga: $d}]-() } AS da_carga",
        {"h": m.documento, "d": DONO},
    )
    assert (r["integra"], r["da_carga"]) == (1, 0)


def test_o_manifesto_so_conta_a_declaracao_que_esta_na_carga(
    driver: Driver, conn: Neo4jConn
) -> None:
    _sinteticos(conn)
    a, b = _mapear(conn, de_spec(SPEC)["CT-001"]), _mapear(conn, _com_bem_extra())

    def cargas() -> dict[str, str]:
        registros, _, _ = driver.execute_query(
            CONSULTA_CARGAS, {"hashes": [a.documento, b.documento]}
        )
        return {r["sha256"]: r["versao"] for r in registros}

    _ingerir(driver, a.documento)
    driver.execute_query(
        "MATCH (d:Documento {hash: $h}) "
        "CREATE (d)-[:CITADO_EM {carga: 'outra', versao_carga: 'x-1'}]->(:Citacao)",
        {"h": a.documento},
    )
    assert cargas() == {}  # recebida, ainda não carregada; o vínculo de outra carga não conta
    _executar(conn, plano_declaracao(a, "development"))
    assert cargas() == {a.documento: a.versao_carga}  # o nó é da ingestão; a carga, os vínculos
    _executar(conn, plano_declaracao(b, "development"))  # outro PDF: a antiga fica só recebida
    assert cargas() == {b.documento: b.versao_carga}
    _ingerir(driver, b.documento)
    _executar(conn, plano_declaracao(a, "development"))
    assert cargas() == {a.documento: a.versao_carga}


def test_documento_da_carga_que_depois_veio_pela_ingestao_mantem_os_dois(
    driver: Driver, conn: Neo4jConn
) -> None:
    _sinteticos(conn)
    m = _mapear(conn, de_spec(SPEC)["CT-001"])
    _executar(conn, plano_declaracao(m, "development"))
    _ingerir(driver, m.documento, "SINT-CT-001")
    _executar(conn, plano_declaracao(m, "development"))  # recarga não apaga o que a ingestão pôs
    doc = _documento(driver, m.documento)
    assert {k: doc[k] for k in _DA_INGESTAO} == _DA_INGESTAO
    assert (doc["carga"], doc["tipo_codigo"]) == (DONO, TIPO_DOCUMENTO)


def test_documento_da_ingestao_em_outro_dossie_aborta(driver: Driver, conn: Neo4jConn) -> None:
    _sinteticos(conn)
    m = _mapear(conn, de_spec(SPEC)["CT-001"])
    _ingerir(driver, m.documento, "SINT-CT-003")
    with pytest.raises(ColisaoError, match="Documento ligado a outro dossiê"):
        _executar(conn, plano_declaracao(m, "development"))
    assert _da_declaracao(driver) == (0, 0)


def _vinculos(driver: Driver, h: str, dossie: str = "SINT-CT-001") -> tuple[Any, Any]:
    r = _um(
        driver,
        "MATCH (doc:Documento {hash: $h}) "
        "RETURN COUNT { (doc)-[:INTEGRA]->(:Dossie {id: $dossie}) } AS integra, "
        "COUNT { (doc)-[{carga: $d}]-() } AS da_carga",
        {"h": h, "d": DONO, "dossie": dossie},
    )
    return r["integra"], r["da_carga"]


def test_carga_ingestao_troca_e_volta_nao_apagam_o_documento_da_ingestao(
    driver: Driver, conn: Neo4jConn
) -> None:  # review 6466090698, item 1: A -> ingestão A -> B -> A
    _sinteticos(conn)
    a = _mapear(conn, de_spec(SPEC)["CT-001"])
    _executar(conn, plano_declaracao(a, "development"))
    _ingerir(driver, a.documento, "SINT-CT-001")
    original = _documento(driver, a.documento)
    b = _mapear(conn, _com_bem_extra())
    _executar(conn, plano_declaracao(b, "development"))
    assert _vinculos(driver, a.documento) == (1, 0)  # fica no dossiê, sem os vínculos da carga
    doc = _documento(driver, a.documento)
    assert {k: doc[k] for k in [*_DA_INGESTAO, "recebido_em"]} == {
        k: original[k] for k in [*_DA_INGESTAO, "recebido_em"]
    }
    _executar(conn, plano_declaracao(_mapear(conn, de_spec(SPEC)["CT-001"]), "development"))
    doc = _documento(driver, a.documento)
    assert {k: doc[k] for k in [*_DA_INGESTAO, "recebido_em"]} == {
        k: original[k] for k in [*_DA_INGESTAO, "recebido_em"]
    }
    assert doc["carga"] == DONO
    integra, da_carga = _vinculos(driver, a.documento)
    assert integra == 1
    assert da_carga > 0
    # o documento só da declaração (B, nunca ingerido) continua saindo na troca
    assert _um(driver, "MATCH (d:Documento {hash: $h}) RETURN count(d) AS n",
               {"h": b.documento})["n"] == 0  # fmt: skip


def test_documento_ingerido_nao_muda_de_dossie_mesmo_com_o_integra_da_carga(
    driver: Driver, conn: Neo4jConn
) -> None:  # review 6466090698, item 2: troca de titularidade do dossiê
    _sinteticos(conn)
    a = _mapear(conn, de_spec(SPEC)["CT-001"])
    _executar(conn, plano_declaracao(a, "development"))
    _ingerir(driver, a.documento, "SINT-CT-001")
    driver.execute_query(  # o titular passa a ser de outro dossiê do mesmo ano
        "MATCH (p:PessoaFisica {id_sintetico: 'SINT-PF-alfa'})-[t:TITULAR_DE]->"
        "(:Dossie {id: 'SINT-CT-001'}) DELETE t WITH p "
        "MATCH (d:Dossie {id: 'SINT-CT-001'}) "
        "CREATE (d2:Dossie:Contribuinte {id: 'SINT-CT-901', sintetico: true, status: 'em_analise', "
        "exercicio: d.exercicio, ano_calendario: d.ano_calendario}) "
        "CREATE (p)-[:TITULAR_DE]->(d2)"
    )
    antes = _retrato(driver), _da_declaracao(driver)
    with pytest.raises(ColisaoError, match="Documento ligado a outro dossiê"):
        _executar(conn, plano_declaracao(_mapear(conn, de_spec(SPEC)["CT-001"]), "development"))
    assert (_retrato(driver), _da_declaracao(driver)) == antes
    assert _vinculos(driver, a.documento)[0] == 1  # D1 intacto


def test_documento_da_ingestao_sem_vinculo_com_o_dossie_aborta(
    driver: Driver, conn: Neo4jConn
) -> None:
    _sinteticos(conn)
    m = _mapear(conn, de_spec(SPEC)["CT-001"])
    driver.execute_query(
        "CREATE (:Documento:Contribuinte {hash: $h, recebido_via: 'ingestao'})", {"h": m.documento}
    )
    with pytest.raises(ColisaoError, match="Documento da ingestão fora do dossiê"):
        _executar(conn, plano_declaracao(m, "development"))
    assert _da_declaracao(driver) == (0, 0)


def test_recarga_preserva_a_classificacao_do_documento_ingerido(
    driver: Driver, conn: Neo4jConn
) -> None:  # review 6466090698, sugestão 3 (ADR 0008)
    _sinteticos(conn)
    m = _mapear(conn, de_spec(SPEC)["CT-001"])
    _executar(conn, plano_declaracao(m, "development"))
    _ingerir(driver, m.documento, "SINT-CT-001")
    driver.execute_query(
        "MATCH (d:Documento {hash: $h}) "
        "SET d.tipo_codigo = 'TD-OUTRO-TIPO', d.classificacao_status = 'corrigido'",
        {"h": m.documento},
    )
    _executar(conn, plano_declaracao(m, "development"))
    doc = _documento(driver, m.documento)
    assert (doc["tipo_codigo"], doc["classificacao_status"]) == ("TD-OUTRO-TIPO", "corrigido")
    assert doc["tipo_extraido"] == TIPO_DOCUMENTO
    assert doc["tipo_extraido_por"] == DONO
