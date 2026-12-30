"""Declaração entregue (DBK sintético pseudonimizado) → Grafo 2 num Neo4j 5 real (#343, ADR 0017).

O plano de development roda pelo executor das cargas; o de production, pela entrada oficial do
#303, que desfaz tudo se algo for apagado ou perder propriedade. Neo4j exclusivo do módulo.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.pipelines.carga_production import aplicar
from irpf_ai.pipelines.carga_remota import ColisaoError, executar
from irpf_ai.pipelines.declaracao.carga import carregar_mapeamento
from irpf_ai.pipelines.declaracao.entregue import DONO, Entrada, mapear, plano_entregue
from irpf_ai.pipelines.declaracao.pseudonimizar import pseudonimizar_dbk
from irpf_ai.pipelines.declaracao.sintetica import DeclaracaoSintetica, completa
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed, plano_seed
from irpf_ai.pipelines.sinteticos import cpf_sintetico
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

CHAVE = SecretStr("chave-de-teste-entregue-" + "x" * 32)
MAPA = carregar_mapeamento()
DEPENDENTE = "111.444.777-35"


def _dec(cpf: str = "529.982.247-25", **mudar: object) -> DeclaracaoSintetica:
    d = completa()
    d.cpf = cpf
    for k, v in mudar.items():
        setattr(d, k, v)
    return d


def _plano(ambiente: str, *decs: tuple[str, DeclaracaoSintetica]) -> dict[str, Any]:
    entradas = [Entrada(ct, pseudonimizar_dbk(d.dbk(), CHAVE, ct)) for ct, d in decs]
    return plano_entregue(mapear(entradas, MAPA), ambiente)


DOIS = (("CT-101", _dec()), ("CT-102", _dec(DEPENDENTE, dependentes=[])))


@pytest.fixture
def driver(neo4j_exclusivo: Neo4jConn) -> Iterator[Driver]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")
        _dev(neo4j_exclusivo, plano_seed(carregar_seed(DIR_PADRAO), "development"))
        yield d


def _dev(conn: Neo4jConn, plano: dict[str, Any]) -> Any:
    return executar(copy.deepcopy(plano), uri=conn.uri, usuario=conn.username,
                    senha=conn.password, banco="neo4j")  # fmt: skip


def _prod(conn: Neo4jConn, plano: dict[str, Any]) -> Any:
    return aplicar(copy.deepcopy(plano), uri=conn.uri, usuario=conn.username,
                   senha=conn.password, banco="neo4j")  # fmt: skip


def _um(driver: Driver, cypher: str) -> Any:
    registros, _, _ = driver.execute_query(cypher)
    return registros[0]


def _retrato(driver: Driver) -> tuple[Any, Any]:
    nos = _um(driver, "MATCH (n:Contribuinte) RETURN count(n) AS n")["n"]
    rels = _um(driver, "MATCH (:Contribuinte)-[r]->() RETURN count(r) AS n")["n"]
    return nos, rels


def test_development_idempotente_com_o_contrato_do_grafo2(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    plano = _plano("development", *DOIS)
    _dev(neo4j_exclusivo, plano)
    antes = _retrato(driver)
    _dev(neo4j_exclusivo, plano)
    assert _retrato(driver) == antes
    d = _um(driver, "MATCH (d:Dossie:Contribuinte {id: 'CT-101'}) RETURN d")["d"]
    assert (d["status"], d["documentos_carregados"], d["carga"]) == ("aberto", False, DONO)
    pessoas = _um(driver, "MATCH (p:PessoaFisica) RETURN count(p) AS n, "
                          "count(DISTINCT p.id_pseudonimo) AS u")  # fmt: skip
    assert pessoas["n"] == pessoas["u"] == 2  # 2 titulares; um é também dependente do outro
    # Escopo do dossiê: cada item tem saldo do ano-calendário e o documento que o cita.
    fora = _um(driver, """
        MATCH (d:Dossie {id: 'CT-101'})<-[:TITULAR_DE]-(:PessoaFisica)-[:POSSUI]->(i)
        WHERE NOT EXISTS { (i)-[:TEM_SALDO]->(s:Saldo) WHERE date(s.data).year = 2025 }
           OR NOT EXISTS { (i)<-[:REFERE_SE_A]-(:Documento)-[:INTEGRA]->(d) }
        RETURN count(i) AS n""")  # fmt: skip
    assert fora["n"] == 0
    tipos = _um(driver, """
        MATCH (i:ItemPatrimonial {carga: $d}) WHERE i.tipo_codigo IS NOT NULL
        OPTIONAL MATCH (ti:TipoItem:Normativo {codigo: i.tipo_codigo})
        RETURN count(i) AS n, count(ti) AS casados""".replace("$d", f"'{DONO}'"))  # fmt: skip
    assert tipos["n"] == tipos["casados"] > 0


def test_status_e_marca_de_outra_etapa_nao_sao_sobrescritos(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    plano = _plano("development", *DOIS)
    _dev(neo4j_exclusivo, plano)
    driver.execute_query("MATCH (d:Dossie {id: 'CT-101'}) SET d.status = 'concluido', "
                         "d.documentos_carregados = true, d.verificado_em = 'x'")  # fmt: skip
    _dev(neo4j_exclusivo, plano)
    d = _um(driver, "MATCH (d:Dossie {id: 'CT-101'}) RETURN d")["d"]
    assert (d["status"], d["documentos_carregados"], d["verificado_em"]) == (
        "concluido", True, "x")  # fmt: skip


def test_bem_que_sai_da_versao_sai_do_grafo_em_development(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    com_extra = _dec()
    com_extra.bens.append(
        ("99", "99", "Bem extra sintético", "105 - BRASIL", Decimal(1), Decimal(1))
    )
    _dev(neo4j_exclusivo, _plano("development", ("CT-101", com_extra)))
    assert _um(driver, "MATCH (i:ItemPatrimonial) RETURN count(i) AS n")["n"] == 5
    _dev(neo4j_exclusivo, _plano("development", ("CT-101", _dec())))
    assert _um(driver, "MATCH (i:ItemPatrimonial) RETURN count(i) AS n")["n"] == 4
    assert _um(driver, "MATCH (s:Saldo) RETURN count(s) AS n")["n"] == 8


def test_production_passa_pela_entrada_oficial_e_repetir_nao_muda_nada(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    plano = _plano("production", *DOIS)
    primeira = _prod(neo4j_exclusivo, plano)["contadores"]
    antes = _retrato(driver)
    segunda = _prod(neo4j_exclusivo, plano)["contadores"]
    assert primeira["nodes_created"] > 20
    assert segunda["nodes_created"] == segunda["relationships_created"] == 0
    assert _retrato(driver) == antes


def test_sem_o_seed_no_destino_a_carga_nao_entra(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    driver.execute_query(
        "MATCH (t:TipoDocumento {codigo: 'TD-DECLARACAO-ENTREGUE'}) DETACH DELETE t"
    )
    with pytest.raises(ColisaoError, match="ausente"):
        _dev(neo4j_exclusivo, _plano("development", *DOIS))
    assert _retrato(driver) == (0, 0)


def test_dossie_de_outra_origem_com_o_mesmo_id_aborta_sem_gravar(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    driver.execute_query("CREATE (:Dossie:Contribuinte {id: 'CT-101', status: 'em_analise'})")
    with pytest.raises(ColisaoError):
        _dev(neo4j_exclusivo, _plano("development", *DOIS))
    assert _retrato(driver) == (1, 0)


# ------------------------------------------------------------------- rodada 1 do #346

_C = cpf_sintetico("entregue-integracao-346")
OUTRO = f"{_C[:3]}.{_C[3:6]}.{_C[6:9]}-{_C[9:]}"


def _foto(driver: Driver) -> list[str]:
    registros, _, _ = driver.execute_query(
        "MATCH (n:Contribuinte) RETURN labels(n) AS l, properties(n) AS p "
        "UNION ALL MATCH (a:Contribuinte)-[r]->(b) RETURN [type(r)] AS l, properties(r) AS p"
    )
    return sorted(str((r["l"], sorted(r["p"].items()))) for r in registros)


@pytest.mark.parametrize("executor", ["development", "production"])
def test_outro_titular_no_mesmo_dossie_ou_o_mesmo_titular_em_outro_recusa(
    driver: Driver, neo4j_exclusivo: Neo4jConn, executor: str
) -> None:
    rodar = _dev if executor == "development" else _prod
    rodar(neo4j_exclusivo, _plano(executor, ("CT-101", _dec())))
    foto = _foto(driver)
    with pytest.raises(ColisaoError, match="outro titular"):
        rodar(neo4j_exclusivo, _plano(executor, ("CT-101", _dec(OUTRO, dependentes=[]))))
    with pytest.raises(ColisaoError, match="outro dossiê no exercício"):
        rodar(neo4j_exclusivo, _plano(executor, ("CT-102", _dec())))
    assert _foto(driver) == foto


def test_production_recusa_outra_versao_no_mesmo_dossie_e_aceita_a_mesma(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    _prod(neo4j_exclusivo, _plano("production", ("CT-101", _dec())))
    foto = _foto(driver)
    nova = _dec()
    nova.bens[0] = (*nova.bens[0][:5], Decimal("900000.00"))
    with pytest.raises(ColisaoError, match="outra versão"):
        _prod(neo4j_exclusivo, _plano("production", ("CT-101", nova)))
    assert _foto(driver) == foto
    _prod(neo4j_exclusivo, _plano("production", ("CT-101", _dec())))  # a mesma: nada muda
    assert _foto(driver) == foto


def test_development_troca_a_versao_sem_deixar_a_anterior(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    _dev(neo4j_exclusivo, _plano("development", ("CT-101", _dec())))
    nova = _dec()
    nova.bens[0] = (*nova.bens[0][:5], Decimal("900000.00"))
    _dev(neo4j_exclusivo, _plano("development", ("CT-101", nova)))
    docs = _um(
        driver, "MATCH (d:Documento)-[:INTEGRA]->(:Dossie {id: 'CT-101'}) RETURN count(d) AS n"
    )
    assert docs["n"] == 1
    fontes = _um(driver, "MATCH (s:Saldo) WHERE COUNT { (s)-[:EXTRAIDO_DE]->() } <> 1 "
                         "RETURN count(s) AS n")  # fmt: skip
    assert fontes["n"] == 0
    assert _um(driver, "MATCH (i:ItemPatrimonial) RETURN count(i) AS n")["n"] == 4
    valor = _um(driver, "MATCH (s:Saldo {data: date('2025-12-31')}) WHERE s.id CONTAINS '/bem/0111-' "
                        "RETURN s.valor AS v")  # fmt: skip
    assert valor["v"] == 900000.0


def test_dois_titulares_com_a_mesma_fonte_ficam_isolados_no_grafo(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    """Regra do Maestro: nenhum item, fonte ou pagamento de um titular se funde com o de outro."""
    _dev(neo4j_exclusivo, _plano("development", ("CT-101", _dec()),
                                 ("CT-102", _dec(OUTRO, dependentes=[]))))  # fmt: skip
    partilhados = _um(driver, """
        MATCH (n:Contribuinte) WHERE NOT n:PessoaFisica AND NOT n:Dossie
        WITH n, COLLECT { MATCH (n)-[*1..2]-(d:Dossie) RETURN DISTINCT d.id } AS dossies
        WHERE size(dossies) > 1 RETURN count(n) AS n""")  # fmt: skip
    assert partilhados["n"] == 0
    assert _um(driver, "MATCH (p:PessoaJuridica) RETURN count(p) AS n")["n"] == 0
    fontes = _um(driver, "MATCH (f:FatoFiscal {contraparte_cnpj: '11222333000181', "
                         "natureza: 'rendimento_tributavel_pj'}) "
                         "RETURN count(f) AS n, count(DISTINCT f.escopo_carga) AS d")  # fmt: skip
    assert (fontes["n"], fontes["d"]) == (2, 2)


def test_reinclusao_limpa_as_marcas_de_retirada(driver: Driver, neo4j_exclusivo: Neo4jConn) -> None:
    dois = _plano("development", *DOIS)
    _dev(neo4j_exclusivo, dois)
    driver.execute_query(
        "MATCH (d:Dossie {id: 'CT-102'}) "
        "CREATE (:Documento:Contribuinte {hash: 'externo', carga: 'outra'})-[:INTEGRA]->(d)"
    )
    _dev(neo4j_exclusivo, _plano("development", DOIS[0]))
    d = _um(driver, "MATCH (d:Dossie {id: 'CT-102'}) RETURN d")["d"]
    assert (d.get("carga"), d.get("retirado_de")) == (None, DONO)
    _dev(neo4j_exclusivo, dois)
    d = _um(driver, "MATCH (d:Dossie {id: 'CT-102'}) RETURN d")["d"]
    assert (d.get("carga"), d.get("retirado_de"), d.get("retirado_da_carga")) == (DONO, None, None)
    assert d["documentos_carregados"] is False
