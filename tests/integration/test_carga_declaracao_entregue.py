"""Declaração entregue (DBK sintético pseudonimizado) → Grafo 2 num Neo4j 5 real (#343, ADR 0017).

O plano de development roda pelo executor das cargas; o de production, pela entrada oficial do
#303, que desfaz tudo se algo for apagado ou perder propriedade. Neo4j exclusivo do módulo.
"""

from __future__ import annotations

import copy
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.pipelines.carga_production import aplicar
from irpf_ai.pipelines.carga_remota import ColisaoError, _aplicar, executar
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


def _foto(driver: Driver, sem: tuple[str, ...] = ()) -> list[str]:
    registros, _, _ = driver.execute_query(
        "MATCH (n:Contribuinte) RETURN labels(n) AS l, properties(n) AS p "
        "UNION ALL MATCH (a:Contribuinte)-[r]->(b) RETURN [type(r)] AS l, properties(r) AS p"
    )
    return sorted(
        str((r["l"], sorted((k, v) for k, v in r["p"].items() if k not in sem))) for r in registros
    )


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


@pytest.mark.parametrize("executor", ["development", "production"])
def test_outra_versao_no_mesmo_dossie_recusa_e_a_mesma_nao_muda_nada(
    driver: Driver, neo4j_exclusivo: Neo4jConn, executor: str
) -> None:
    """Rodada 3 do #346: a carga é só aditiva em todo ambiente; trocar a versão é remoção."""
    rodar = _dev if executor == "development" else _prod
    rodar(neo4j_exclusivo, _plano(executor, ("CT-101", _dec())))
    foto = _foto(driver)
    nova = _dec()
    nova.bens[0] = (*nova.bens[0][:5], Decimal("900000.00"))
    nova.bens.append(("99", "99", "Bem extra sintético", "105 - BRASIL", Decimal(1), Decimal(1)))
    with pytest.raises(ColisaoError, match="outra versão"):
        rodar(neo4j_exclusivo, _plano(executor, ("CT-101", nova)))
    assert _foto(driver) == foto
    rodar(neo4j_exclusivo, _plano(executor, ("CT-101", _dec())))  # a mesma: nada muda
    assert _foto(driver) == foto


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


def _concluir_com_documento_externo(driver: Driver, ct: str) -> None:
    driver.execute_query(
        "MATCH (d:Dossie {id: $ct}) SET d.status = 'concluido', d.documentos_carregados = true "
        "CREATE (:Documento:Contribuinte {hash: 'externo', carga: 'outra'})-[:INTEGRA]->(d)",
        ct=ct,
    )


def test_dossie_fora_do_manifesto_fica_intocado(driver: Driver, neo4j_exclusivo: Neo4jConn) -> None:
    """Rodada 3 do #346: controle A+B -> A -> A+B, sem retirar nada (só muda o carimbo da carga)."""
    _dev(neo4j_exclusivo, _plano("development", *DOIS))
    _concluir_com_documento_externo(driver, "CT-102")
    foto = _foto(driver, sem=("versao_carga",))
    _dev(neo4j_exclusivo, _plano("development", DOIS[0]))
    assert _foto(driver, sem=("versao_carga",)) == foto
    _dev(neo4j_exclusivo, _plano("development", *DOIS))
    assert _foto(driver, sem=("versao_carga",)) == foto


@pytest.mark.parametrize("executor", ["development", "production"])
def test_dossie_fora_do_manifesto_nao_troca_de_titular(
    driver: Driver, neo4j_exclusivo: Neo4jConn, executor: str
) -> None:
    """Rodada 2 do #346: A+B, depois só A, depois A+C no mesmo CT-102. C não herda nada de B."""
    rodar = _dev if executor == "development" else _prod
    rodar(neo4j_exclusivo, _plano(executor, *DOIS))
    _concluir_com_documento_externo(driver, "CT-102")
    rodar(neo4j_exclusivo, _plano(executor, DOIS[0]))
    foto = _foto(driver)
    with pytest.raises(ColisaoError, match="outro titular"):
        rodar(neo4j_exclusivo, _plano(executor, DOIS[0], ("CT-102", _dec(OUTRO, dependentes=[]))))
    assert _foto(driver) == foto


@pytest.mark.parametrize("executor", ["development", "production"])
def test_a_segunda_carga_espera_a_trava_e_recusa_depois_do_commit(
    driver: Driver, neo4j_exclusivo: Neo4jConn, executor: str
) -> None:
    """Rodada 2 do #346: CT-101/A numa transação aberta; CT-101/B espera e, depois, recusa."""
    rodar = _dev if executor == "development" else _prod
    with driver.session(database="neo4j") as sessao, ThreadPoolExecutor(1) as fila:
        tx = sessao.begin_transaction()
        _aplicar(tx, copy.deepcopy(_plano(executor, ("CT-101", _dec()))))  # type: ignore[arg-type]
        segunda = fila.submit(
            rodar, neo4j_exclusivo, _plano(executor, ("CT-101", _dec(OUTRO, dependentes=[])))
        )
        time.sleep(3)
        assert not segunda.done()  # parada na trava, antes de ler as guardas
        tx.commit()
        with pytest.raises(ColisaoError, match="outro titular"):
            segunda.result(timeout=120)
    titulares = _um(driver, "MATCH (:PessoaFisica)-[:TITULAR_DE]->(:Dossie {id: 'CT-101'}) "
                            "RETURN count(*) AS n")  # fmt: skip
    assert titulares["n"] == 1
    assert _um(driver, "MATCH (d:Documento)-[:INTEGRA]->(:Dossie {id: 'CT-101'}) "
                       "RETURN count(d) AS n")["n"] == 1  # fmt: skip
    trava = _um(driver, "MATCH (t:TipoDocumento {codigo: 'TD-DECLARACAO-ENTREGUE'}) "
                        "RETURN t.trava_carga AS v")  # fmt: skip
    assert trava["v"] is None  # a trava não deixa nada no Grafo 1


@pytest.mark.parametrize("executor", ["development", "production"])
def test_marca_documentos_carregados_e_o_booleano_false(
    driver: Driver, neo4j_exclusivo: Neo4jConn, executor: str
) -> None:
    """Aviso do Farol (#345): só o BOOLEANO false aciona o aviso; o texto 'false' não."""
    rodar = _dev if executor == "development" else _prod
    rodar(neo4j_exclusivo, _plano(executor, *DOIS))
    registros, _, _ = driver.execute_query(
        "MATCH (d:Dossie) RETURN d.documentos_carregados AS m, "
        "d.documentos_carregados IS :: BOOLEAN NOT NULL AS booleano"
    )
    assert len(registros) == 2
    assert all(r["m"] is False and r["booleano"] is True for r in registros)
