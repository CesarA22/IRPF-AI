"""Apontamento no Grafo 2 (#132) contra um Neo4j 5 real.

Todo nó do teste leva `:TesteApontamentos` (e os Apontamentos, o `dossie_id` do teste); só eles
são apagados, e o banco pode ser compartilhado.
"""

import json
import uuid
from collections.abc import AsyncIterator, Mapping
from typing import Any, ClassVar, LiteralString

import pytest
from neo4j import AsyncGraphDatabase, GraphDatabase

from irpf_ai.checks.verificador import consultas
from irpf_ai.checks.verificador.apontamentos import gravar
from irpf_ai.checks.verificador.contrato import Achado, LeitorGrafo, ValorComparado
from irpf_ai.checks.verificador.motor import Relatorio, id_apontamento, rodar
from irpf_ai.graph.client import GraphClient
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

HASH_DO_DOSSIE, HASH_DE_OUTRO = "a1" * 32, "b2" * 32


class _Leitor:
    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Any]:
        if cypher == consultas.DOSSIE:
            return [{"id": dict(params or {})["dossie"], "ano_calendario": 2026}]
        return [
            {"codigo": c, "nome": c, "tipo": "completude", "status": "aprovado",
             "base_legal": ["Dispositivo:lei-9250-art-25"]}
            for c in ("V02", "V03")
        ]  # fmt: skip


class _Regra:
    codigo: ClassVar[str] = "V02"
    versao: ClassVar[str] = "v02-teste.1"

    def __init__(self, achados: list[Achado]) -> None:
        self.achados = achados

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        return self.achados


def _achado(alvo: str) -> Achado:
    return Achado(
        verificacao="V02",
        alvo=alvo,
        situacao="divergente",
        explicacao="Saldo do informe difere do declarado.",
        documentos=(f"Documento:{HASH_DO_DOSSIE}", f"Documento:{HASH_DE_OUTRO}"),
        refs=("TipoDocumento:TD-INFORME-FINANCEIRO",),
        valores=(
            ValorComparado(
                campo="saldo",
                unidade="BRL",
                declarado="78150.40",
                no_documento="81234.56",
                ref_declarado="Saldo:declarado",
                ref_documento="Saldo:informe",
            ),
        ),
        status_grafo1=("aprovado",),
    )


async def _relatorio(dossie: str, *alvos: str) -> Relatorio:
    regra = _Regra([_achado(a) for a in alvos])
    return await rodar(_Leitor(), dossie, regras={"V02": regra})


@pytest.fixture
def dossie(neo4j_conn: Neo4jConn) -> Any:
    dossie, outro = f"TESTE-AP-{uuid.uuid4().hex[:8]}", f"TESTE-AP-{uuid.uuid4().hex[:8]}"
    auth = (neo4j_conn.username, neo4j_conn.password)
    with GraphDatabase.driver(neo4j_conn.uri, auth=auth) as driver:
        driver.execute_query(
            "CREATE (d:Dossie:Contribuinte:TesteApontamentos {id: $d, ano_calendario: 2026}),"
            " (o:Dossie:Contribuinte:TesteApontamentos {id: $o, ano_calendario: 2026}),"
            " (:Documento:Contribuinte:TesteApontamentos {hash: $h1})-[:INTEGRA]->(d),"
            " (:Documento:Contribuinte:TesteApontamentos {hash: $h2})-[:INTEGRA]->(o)",
            {"d": dossie, "o": outro, "h1": HASH_DO_DOSSIE, "h2": HASH_DE_OUTRO},
        )
        yield dossie
        driver.execute_query(
            "MATCH (a:Apontamento) WHERE a.dossie_id IN [$d, $o] DETACH DELETE a",
            {"d": dossie, "o": outro},
        )
        driver.execute_query("MATCH (n:TesteApontamentos) DETACH DELETE n")


@pytest.fixture
async def cliente(neo4j_conn: Neo4jConn) -> AsyncIterator[GraphClient]:
    driver = AsyncGraphDatabase.driver(
        neo4j_conn.uri, auth=(neo4j_conn.username, neo4j_conn.password)
    )
    yield GraphClient(driver, database="neo4j", query_timeout_s=10.0)
    await driver.close()


async def _apontamentos(cliente: GraphClient, dossie: str) -> list[dict[str, Any]]:
    registros = await cliente.read(
        "MATCH (:Dossie {id: $d})-[:TEM_APONTAMENTO]->(a:Apontamento) "
        "OPTIONAL MATCH (a)-[:FUNDAMENTADO_EM]->(doc:Documento) "
        "RETURN a {.*} AS a, collect(doc.hash) AS documentos ORDER BY a.alvo",
        {"d": dossie},
    )
    return [{**r["a"], "documentos": r["documentos"]} for r in registros]


async def test_gravar_de_novo_nao_duplica_e_so_liga_documento_do_dossie(
    cliente: GraphClient, dossie: str
) -> None:
    alvo = f"ItemPatrimonial:{dossie}/conta"
    relatorio = await _relatorio(dossie, alvo)

    primeira = await gravar(cliente, relatorio)
    segunda = await gravar(cliente, relatorio)

    assert (primeira.gravados, segunda.gravados, segunda.encerrados) == (1, 1, 0)
    [ap] = await _apontamentos(cliente, dossie)
    assert ap["id"] == id_apontamento(dossie, "V02", alvo)
    assert ap["documentos"] == [HASH_DO_DOSSIE]  # o documento de outro dossiê não entra
    assert ap["decisao"] == "aberto"
    assert ap["vigente"] is True
    assert (ap["verificacao_codigo"], ap["situacao"], ap["alvo"]) == ("V02", "divergente", alvo)
    assert (ap["versao_carga"], ap["versao_regra"]) == ("verificador-v0.1", "v02-teste.1")
    assert ap["base_legal"] == ["Dispositivo:lei-9250-art-25"]
    assert "TipoDocumento:TD-INFORME-FINANCEIRO" in ap["refs"]
    [valor] = json.loads(ap["valores_json"])
    assert (valor["diferenca"], valor["confere"]) == ("3084.16", False)


async def test_decisao_humana_sobrevive_a_rodada_e_a_vigencia(
    cliente: GraphClient, dossie: str
) -> None:
    alvo = f"ItemPatrimonial:{dossie}/conta"
    await gravar(cliente, await _relatorio(dossie, alvo))
    await cliente.write(
        "MATCH (a:Apontamento {id: $id}) SET a.decisao = 'confirmado', a.confirmado_por = 'x'",
        {"id": id_apontamento(dossie, "V02", alvo)},
    )

    await gravar(cliente, await _relatorio(dossie, alvo))
    assert (await _apontamentos(cliente, dossie))[0]["decisao"] == "confirmado"

    # O documento chegou: a V02 rodou e não achou mais nada. O apontamento fica, encerrado.
    sem_achado = await gravar(cliente, await _relatorio(dossie))
    [ap] = await _apontamentos(cliente, dossie)
    assert (sem_achado.encerrados, ap["vigente"], ap["decisao"]) == (1, False, "confirmado")
    assert ap["encerrado_em"] is not None

    # Voltou a faltar: o mesmo nó volta a valer, com a decisão de antes.
    await gravar(cliente, await _relatorio(dossie, alvo))
    [ap] = await _apontamentos(cliente, dossie)
    assert (ap["vigente"], ap.get("encerrado_em"), ap["decisao"]) == (True, None, "confirmado")


async def test_verificacao_que_nao_rodou_nao_encerra_os_apontamentos_dela(
    cliente: GraphClient, dossie: str
) -> None:
    alvo = f"FatoFiscal:{dossie}/darf"
    await cliente.write(
        "MATCH (d:Dossie {id: $d}) CREATE (d)-[:TEM_APONTAMENTO]->(:Apontamento:Contribuinte "
        "{id: $id, dossie_id: $d, verificacao_codigo: 'V03', alvo: $alvo, vigente: true})",
        {"d": dossie, "id": id_apontamento(dossie, "V03", alvo), "alvo": alvo},
    )

    resultado = await gravar(cliente, await _relatorio(dossie))  # V03 não tem regra

    assert resultado.encerrados == 0
    assert [a["vigente"] for a in await _apontamentos(cliente, dossie)] == [True]
