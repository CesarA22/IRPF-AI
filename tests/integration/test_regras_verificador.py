"""Regras do Verificador (#132) sobre os dossiês sintéticos do #11 num Neo4j 5 real.

O Grafo 1 vem do seed versionado e o Grafo 2, do gerador dos SINT-CT; o gabarito
(``data/seed/sinteticos/gabarito.yaml``) diz o que cada verificação precisa apontar. O banco
é exclusivo do módulo, porque o seed é global.
"""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import yaml
from neo4j import AsyncGraphDatabase, Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.checks.verificador.contrato import Achado
from irpf_ai.checks.verificador.regras.v02 import CONSULTA as V02_CONSULTA
from irpf_ai.checks.verificador.regras.v02 import V02
from irpf_ai.checks.verificador.regras.v04 import V04
from irpf_ai.checks.verificador.regras.v09 import V09
from irpf_ai.checks.verificador.regras.v11 import V11
from irpf_ai.core.security import pseudonimizar_cpf
from irpf_ai.graph.client import GraphClient
from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed, plano_seed
from irpf_ai.pipelines.sinteticos import SPEC_PADRAO, carregar_spec, gerar, plano_sintetico
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

GABARITO = yaml.safe_load(Path("data/seed/sinteticos/gabarito.yaml").read_text(encoding="utf-8"))
DOSSIES = [d["dossie"] for d in GABARITO["dossies"]]
CHAVE = SecretStr("chave-de-teste-do-verificador-" + "v" * 32)


def _carregar(conn: Neo4jConn, plano: dict[str, Any]) -> None:
    executar(
        copy.deepcopy(plano),
        uri=conn.uri,
        usuario=conn.username,
        senha=conn.password,
        banco="neo4j",
    )


@pytest.fixture(scope="module")
def grafo_sintetico(neo4j_exclusivo: Neo4jConn) -> Iterator[Driver]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")
        _carregar(neo4j_exclusivo, plano_seed(carregar_seed(DIR_PADRAO), "development"))
        gerado = gerar(carregar_spec(SPEC_PADRAO), lambda cpf: pseudonimizar_cpf(cpf, CHAVE))
        _carregar(neo4j_exclusivo, plano_sintetico(gerado, "development"))
        yield d
        d.execute_query("MATCH (n) DETACH DELETE n")


@pytest.fixture
async def leitor(neo4j_exclusivo: Neo4jConn, grafo_sintetico: Driver) -> AsyncIterator[GraphClient]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    g = GraphClient(
        AsyncGraphDatabase.driver(neo4j_exclusivo.uri, auth=auth),
        database="neo4j",
        query_timeout_s=10,
    )
    yield g
    await g.close()


def _esperado(verificacao: str) -> set[tuple[str, str]]:
    return {
        (s["dossie"], s["alvo"]) for s in GABARITO["supressoes"] if s["verificacao"] == verificacao
    }


async def _todos(regra: Any, leitor: GraphClient) -> dict[tuple[str, str], Achado]:
    achados: dict[tuple[str, str], Achado] = {}
    for dossie in DOSSIES:
        for a in await regra.avaliar(leitor, dossie):
            assert (dossie, a.alvo) not in achados, "um achado por alvo"
            achados[(dossie, a.alvo)] = a
    return achados


async def test_v04_aponta_as_supressoes_do_gabarito_e_nada_mais(leitor: GraphClient) -> None:
    achados = await _todos(V04(), leitor)
    pendentes = {k for k, a in achados.items() if a.situacao == "pendente"}
    assert pendentes == _esperado("V04")
    for a in achados.values():
        assert a.verificacao == "V04"
        assert a.status_grafo1 == ("aprovado",)
        assert a.refs[0].startswith("TipoItem:")
        assert "cpf" not in a.explicacao.lower()
    beta = achados[("SINT-CT-001", "ItemPatrimonial:SINT-CT-001/quotas-beta")]
    assert "TipoDocumento:TD-ATO-SOCIETARIO" in beta.refs
    assert "alteração societária" in beta.explicacao
    assert beta.documentos  # o balanço recebido é citado (vira FUNDAMENTADO_EM)
    omega = achados[("SINT-CT-005", "ItemPatrimonial:SINT-CT-005/quotas-omega-e")]
    assert "TipoDocumento:TD-BALANCO-PARTICIPACAO" in omega.refs


async def test_v04_documento_de_outro_ano_fica_para_a_v11(leitor: GraphClient) -> None:
    achados = await _todos(V04(), leitor)
    periodo = {
        (d["dossie"], d["alvo"])
        for d in GABARITO["divergencias"]
        if d["verificacao"] == "V11" and d["tipo"] == "periodo"
    }
    for chave in periodo:
        if chave in achados:
            assert achados[chave].situacao == "inconclusivo"
            assert achados[chave].motivo is not None


async def test_particao_v02_v04_pelo_tipo_do_item(leitor: GraphClient) -> None:
    from irpf_ai.checks.verificador.particao import DECLARACAO_ANTERIOR, TIPOS_DA_V04

    (r,) = await leitor.read(
        "RETURN " + TIPOS_DA_V04 + " AS tipos", {"declaracao_anterior": DECLARACAO_ANTERIOR}
    )
    assert set(r["tipos"]) == {"TI-PARTICIPACAO-SOCIETARIA", "TI-ACOES-CUSTODIA"}


# ------------------------------------------------------- rodada 1 do Lince no #139


@contextmanager
def _status(driver: Driver, cypher: str, status: str) -> Iterator[None]:
    """Troca o status do que ``cypher`` acha (como ``alvo``) e devolve o original no fim."""
    (r,) = driver.execute_query(cypher + " RETURN alvo.status AS antes")[0]
    driver.execute_query(cypher + " SET alvo.status = $s", {"s": status})
    try:
        yield
    finally:
        driver.execute_query(cypher + " SET alvo.status = $s", {"s": r["antes"]})


V04_NO = "MATCH (alvo:Verificacao:Normativo {codigo: 'V04'})"
CUSTODIA = "MATCH (alvo:TipoDocumento:Normativo {codigo: 'TD-POSICAO-CUSTODIA'})"
CONFRONTA_DECLARACAO = (
    "MATCH (:Verificacao {codigo: 'V04'})-[alvo:CONFRONTA]->"
    "(:TipoDocumento {codigo: 'TD-DECLARACAO-ANTERIOR'})"
)
CONFRONTA_BALANCO = (
    "MATCH (:Verificacao {codigo: 'V04'})-[alvo:CONFRONTA]->"
    "(:TipoDocumento {codigo: 'TD-BALANCO-PARTICIPACAO'})"
)
BETA = ("SINT-CT-001", "ItemPatrimonial:SINT-CT-001/quotas-beta")


async def _particao(leitor: GraphClient) -> set[str]:
    from irpf_ai.checks.verificador.particao import DECLARACAO_ANTERIOR, TIPOS_DA_V04

    (r,) = await leitor.read(
        "RETURN " + TIPOS_DA_V04 + " AS tipos", {"declaracao_anterior": DECLARACAO_ANTERIOR}
    )
    return set(r["tipos"])


async def test_particao_ignora_v04_e_ancora_rejeitadas(
    leitor: GraphClient, grafo_sintetico: Driver
) -> None:
    with _status(grafo_sintetico, V04_NO, "rejeitado"):
        assert await _particao(leitor) == set()
    with _status(grafo_sintetico, CUSTODIA, "rejeitado"):
        assert await _particao(leitor) == {"TI-PARTICIPACAO-SOCIETARIA"}
        achados = await _todos(V04(), leitor)
        assert all("acoes" not in alvo for _, alvo in achados)  # custódia sai da V04


async def test_confronta_alheio_proposto_nao_sinaliza_e_o_da_ancora_sim(
    leitor: GraphClient, grafo_sintetico: Driver
) -> None:
    with _status(grafo_sintetico, CONFRONTA_DECLARACAO, "proposto"):
        achados = await _todos(V04(), leitor)
        assert achados[BETA].status_grafo1 == ("aprovado",)
    with _status(grafo_sintetico, CONFRONTA_BALANCO, "proposto"):
        achados = await _todos(V04(), leitor)
        assert achados[BETA].status_grafo1 == ("aprovado", "proposto")


async def test_v04_cita_o_movimento_que_aciona_a_exigencia(leitor: GraphClient) -> None:
    achados = await _todos(V04(), leitor)
    movimentos = [r for r in achados[BETA].refs if r.startswith("Movimento:")]
    assert movimentos == ["Movimento:SINT-CT-001/quotas-beta/movimento/1"]


# ------------------------------------------------------------------------------- V02


async def test_v02_aponta_as_supressoes_do_gabarito_e_nada_mais(leitor: GraphClient) -> None:
    """A V02 aponta itens. A supressão do gabarito com alvo em FatoFiscal (lucro da controlada
    sem demonstrações) tem a mesma causa da do item e está com o Maestro para decisão."""
    achados = await _todos(V02(), leitor)
    pendentes = {k for k, a in achados.items() if a.situacao == "pendente"}
    itens = {(d, alvo) for d, alvo in _esperado("V02") if alvo.startswith("ItemPatrimonial:")}
    assert pendentes == itens
    esperado = {s["alvo"]: s["documento_tipo"] for s in GABARITO["supressoes"]
                if s["verificacao"] == "V02"}  # fmt: skip
    for (_, alvo), a in achados.items():
        assert a.verificacao == "V02"
        assert a.status_grafo1 == ("aprovado",)
        assert a.refs[0].startswith("TipoItem:")
        assert "cpf" not in a.explicacao.lower()
        if alvo in esperado:
            assert f"TipoDocumento:{esperado[alvo]}" in a.refs


async def test_v02_e_v04_nao_apontam_o_mesmo_item(leitor: GraphClient) -> None:
    v02, v04 = await _todos(V02(), leitor), await _todos(V04(), leitor)
    assert set(v02) & set(v04) == set()
    pendentes = {k for k, a in (v02 | v04).items() if a.situacao == "pendente"}
    itens = {k for k in _esperado("V02") | _esperado("V04") if k[1].startswith("ItemPatrimonial:")}
    assert pendentes == itens


async def test_tipo_que_sai_da_v04_entra_na_v02(
    leitor: GraphClient, grafo_sintetico: Driver
) -> None:
    """Com a posição de custódia rejeitada, as ações saem da V04 e a V02 confere o que sobra
    delas (o informe financeiro). Nenhum item fica sem verificação nem com duas."""
    antes = {alvo for _, alvo in await _todos(V02(), leitor)}
    with _status(grafo_sintetico, CUSTODIA, "rejeitado"):
        assert "TI-ACOES-CUSTODIA" not in await _particao(leitor)
        v02, v04 = await _todos(V02(), leitor), await _todos(V04(), leitor)
        assert set(v02) & set(v04) == set()
        assert all("TipoDocumento:TD-POSICAO-CUSTODIA" not in a.refs for a in v02.values())
        assert all(a.refs[0] != "TipoItem:TI-ACOES-CUSTODIA" for a in v04.values())
        linhas = await leitor.read(
            V02_CONSULTA, {"dossie": "SINT-CT-008", "declaracao_anterior": "TD-DECLARACAO-ANTERIOR"}
        )
        acoes = {r["tipo_documento"] for r in linhas if r["tipo_item"] == "TI-ACOES-CUSTODIA"}
        assert acoes == {"TD-INFORME-FINANCEIRO"}
    assert {alvo for _, alvo in await _todos(V02(), leitor)} == antes


async def test_v11_aponta_as_divergencias_do_gabarito_e_nada_mais(leitor: GraphClient) -> None:
    achados = await _todos(V11(), leitor)
    esperadas = {
        (d["dossie"], d["alvo"]): d for d in GABARITO["divergencias"] if d["verificacao"] == "V11"
    }
    assert set(achados) == set(esperadas)
    for chave, d in esperadas.items():
        a = achados[chave]
        assert a.situacao == "divergente"
        assert d["documento"] in a.documentos
        if d["tipo"] == "periodo":
            (v,) = a.valores
            assert (v.declarado, v.no_documento) == (d["ano_esperado"], d["ano_no_documento"])
            assert not v.confere
        else:
            assert "dona do item" in a.explicacao
        assert "cpf" not in a.explicacao.lower()


# ------------------------------------------------------- rodada 1 do Coruja no #143

DECL = "d" * 64
POUPANCA = ("SINT-CT-003", "ItemPatrimonial:SINT-CT-003/poupanca-aurora")


@contextmanager
def _declaracao_pela_ingestao(driver: Driver, **extra: Any) -> Iterator[None]:
    """A declaração anterior do titular do SINT-CT-003, chegada pela ingestão antes da
    classificação (só o tipo da carga especializada, ADR 0006), referindo um bem da cônjuge
    (dependente do dossiê)."""
    driver.execute_query(
        """
        MATCH (d:Dossie {id: 'SINT-CT-003'})<-[:TITULAR_DE]-(t:PessoaFisica)
        MATCH (d)<-[:DEPENDENTE_EM]-(c:PessoaFisica)
        CREATE (i:ItemPatrimonial:Contribuinte {id: 'SINT-CT-003/teste-bem-da-conjuge',
                tipo_codigo: 'TI-CONTA-APLICACAO'})
        CREATE (c)-[:POSSUI]->(i)
        CREATE (doc:Documento:Contribuinte {hash: $h, recebido_via: 'ingestao',
                tipo_extraido: 'TD-DECLARACAO-ANTERIOR', tipo_extraido_por: 'declaracao',
                ano_calendario: d.ano_calendario - 1})
        SET doc += $extra
        CREATE (doc)-[:INTEGRA]->(d), (doc)-[:EM_NOME_DE]->(t), (doc)-[:REFERE_SE_A]->(i)
        """,
        {"h": DECL, "extra": extra},
    )
    try:
        yield
    finally:
        driver.execute_query(
            "MATCH (n) WHERE (n:Documento AND n.hash = $h) "
            "OR (n:ItemPatrimonial AND n.id = 'SINT-CT-003/teste-bem-da-conjuge') DETACH DELETE n",
            {"h": DECL},
        )


async def test_v11_declaracao_pela_ingestao_com_bem_da_dependente_nao_diverge(
    leitor: GraphClient, grafo_sintetico: Driver
) -> None:
    with _declaracao_pela_ingestao(grafo_sintetico):
        achados = {a.alvo: a for a in await V11().avaliar(leitor, "SINT-CT-003")}
    # só o do gabarito: o informe da poupança do titular em nome da cônjuge
    assert set(achados) == {POUPANCA[1]}


async def test_v11_declaracao_com_tipo_corrigido_pelo_consultor_compara_o_ano(
    leitor: GraphClient, grafo_sintetico: Driver
) -> None:
    with _declaracao_pela_ingestao(grafo_sintetico, tipo_codigo="TD-INFORME-FINANCEIRO"):
        achados = {a.alvo: a for a in await V11().avaliar(leitor, "SINT-CT-003")}
    corrigido = achados["ItemPatrimonial:SINT-CT-003/teste-bem-da-conjuge"]
    (v,) = corrigido.valores
    assert (v.declarado, v.no_documento) == (2026, 2025)
    assert "dona do item" in corrigido.explicacao  # informe em nome de quem não é a dona
    assert POUPANCA[1] in achados


# ------------------------------------------------------------- V03 (DARFs sem comprovante)

ECAC_REL = "e" * 64
DARF_OK = "f" * 64


@contextmanager
def _relacao_ecac(driver: Driver) -> Iterator[None]:
    """No SINT-CT-001, uma relação do e-CAC com duas linhas 0190 e um comprovante só da
    primeira (a forma da carga do Extrator, ADR 0010), mais uma linha de código fora da V03."""
    driver.execute_query(
        """
        MATCH (d:Dossie {id: 'SINT-CT-001'})
        CREATE (rel:Documento:Contribuinte {hash: $rel, tipo_codigo: 'TD-RELACAO-DARFS'})
        CREATE (rel)-[:INTEGRA]->(d)
        CREATE (doc:Documento:Contribuinte {hash: $ok, tipo_codigo: 'TD-DARF'})
        CREATE (doc)-[:INTEGRA]->(d)
        WITH d, rel, doc
        UNWIND [
          {id: 'SINT-CT-001/teste-ecac/linha-01', codigo: '0190', periodo: '2026-03',
           valor: 410.5, data: '2026-04-30'},
          {id: 'SINT-CT-001/teste-ecac/linha-02', codigo: '0190', periodo: '2026-07',
           valor: 388.0, data: '2026-08-31'},
          {id: 'SINT-CT-001/teste-ecac/linha-03', codigo: '0211', periodo: '2026-04',
           valor: 99.0, data: '2026-04-30'}
        ] AS l
        CREATE (f:FatoFiscal:Contribuinte {id: l.id, natureza: 'imposto_pago_darf',
                fonte_dado: 'ecac', codigo: l.codigo, periodo: l.periodo, valor: l.valor,
                data_pagamento: l.data})
        CREATE (d)-[:CONTEM]->(f), (f)-[:EXTRAIDO_DE]->(rel)
        WITH DISTINCT d, doc
        CREATE (c:FatoFiscal:Contribuinte {id: 'SINT-CT-001/teste-ecac/comprovante-01',
                natureza: 'imposto_pago_darf', fonte_dado: 'documento', codigo: '0190',
                periodo: '2026-03', valor: 410.5, data_pagamento: '2026-04-30'})
        CREATE (d)-[:CONTEM]->(c), (c)-[:EXTRAIDO_DE]->(doc)
        """,
        {"rel": ECAC_REL, "ok": DARF_OK},
    )
    try:
        yield
    finally:
        driver.execute_query(
            "MATCH (n) WHERE (n:Documento AND n.hash IN [$rel, $ok]) "
            "OR (n:FatoFiscal AND n.id STARTS WITH 'SINT-CT-001/teste-ecac/') DETACH DELETE n",
            {"rel": ECAC_REL, "ok": DARF_OK},
        )


async def test_v03_casa_o_comprovante_e_aponta_a_linha_sem(
    leitor: GraphClient, grafo_sintetico: Driver
) -> None:
    from irpf_ai.checks.verificador.regras.v03 import V03

    with _relacao_ecac(grafo_sintetico):
        achados = await V03().avaliar(leitor, "SINT-CT-001")
    (a,) = [x for x in achados if "teste-ecac" in x.alvo]
    assert (a.situacao, a.alvo) == ("pendente", "FatoFiscal:SINT-CT-001/teste-ecac/linha-02")
    assert a.documentos == (f"Documento:{ECAC_REL}",)
    assert a.status_grafo1 == ("aprovado",)


async def test_v09_aponta_os_casos_do_gabarito_e_base_diferente_nao_diverge(
    leitor: GraphClient,
) -> None:
    """Saldo inicial do documento contra a declaração anterior (#132): divergência e saldo ausente
    viram divergente; a custódia a mercado contra o custo declarado fica inconclusiva; o
    controle do CT-005 (confere) e todo o resto não aparecem."""
    achados = await _todos(V09(), leitor)
    esperado = {
        (c["dossie"], c["alvo"]): c["situacao"]
        for c in GABARITO["divergencias"]
        if c["verificacao"] == "V09"
    }
    assert {k: a.situacao for k, a in achados.items()} == esperado
    assert "inconclusivo" in esperado.values()  # o caso da base diferente está medido
    for chave, a in achados.items():
        assert a.status_grafo1 == ("aprovado",)
        assert any(r.startswith("TipoDocumento:") for r in a.refs)
        assert a.documentos, chave  # o documento do saldo inicial é citado
        if a.situacao == "divergente":
            caso = next(c for c in GABARITO["divergencias"]
                        if (c["dossie"], c["alvo"]) == chave and c["verificacao"] == "V09")  # fmt: skip
            (v,) = a.valores
            assert (float(v.declarado), float(v.no_documento)) == (
                caso["declarado"], caso["no_documento"]
            )  # fmt: skip
        else:
            assert a.valores == ()  # nada comparado entre bases diferentes
    assert ("SINT-CT-005", "ItemPatrimonial:SINT-CT-005/conta-aurora-e") not in achados


async def test_v09_pelo_motor_so_aponta_com_os_dois_lados_aprovados(
    leitor: GraphClient, grafo_sintetico: Driver
) -> None:
    """Review do Coruja no #176: o lado da declaração anterior (CONFRONTA e tipo) e o do
    documento decidem juntos; proposto ou sem vínculo só sinaliza, rejeitado não aponta."""
    from irpf_ai.checks.verificador.motor import rodar

    alvo = "ItemPatrimonial:SINT-CT-001/conta-aurora"

    async def destino() -> str | None:
        r = await rodar(leitor, "SINT-CT-001", regras={"V09": V09()})
        for nome in ("apontamentos", "sinalizados", "rejeitados", "inconclusivos"):
            if any(x.achado.alvo == alvo for x in getattr(r, nome)):
                return nome
        return None

    vinculo = ("MATCH (:Verificacao {codigo: 'V09'})-[c:CONFRONTA]->(:TipoDocumento {codigo: $td}) "
               "SET c.status = $s")  # fmt: skip
    tipo = "MATCH (t:TipoDocumento {codigo: $td}) SET t.status = $s"
    assert await destino() == "apontamentos"
    casos = [
        (vinculo, "TD-DECLARACAO-ANTERIOR", "proposto", "sinalizados"),
        (vinculo, "TD-DECLARACAO-ANTERIOR", "rejeitado", "rejeitados"),
        (tipo, "TD-DECLARACAO-ANTERIOR", "proposto", "sinalizados"),
        (vinculo, "TD-INFORME-FINANCEIRO", "proposto", "sinalizados"),
    ]
    for cypher, td, status, esperado in casos:
        grafo_sintetico.execute_query(cypher, {"td": td, "s": status})
        try:
            assert await destino() == esperado, (cypher, td, status)
        finally:
            grafo_sintetico.execute_query(cypher, {"td": td, "s": "aprovado"})
    # sem o vínculo da declaração anterior não há aprovação comprovada: só sinaliza
    registros, _, _ = grafo_sintetico.execute_query(
        "MATCH (:Verificacao {codigo: 'V09'})-[c:CONFRONTA]->"
        "(:TipoDocumento {codigo: 'TD-DECLARACAO-ANTERIOR'}) "
        "WITH c, properties(c) AS p DELETE c RETURN p"
    )
    try:
        assert await destino() == "sinalizados"
    finally:
        grafo_sintetico.execute_query(
            "MATCH (v:Verificacao {codigo: 'V09'}), "
            "(t:TipoDocumento {codigo: 'TD-DECLARACAO-ANTERIOR'}) "
            "CREATE (v)-[c:CONFRONTA]->(t) SET c = $p",
            {"p": registros[0]["p"]},
        )
    assert await destino() == "apontamentos"


async def test_v09_cita_so_a_declaracao_do_dossie_e_do_ano_de_abertura(
    leitor: GraphClient, grafo_sintetico: Driver
) -> None:
    """Review do Coruja no #176: declaração de 2024 ou de outro dossiê nunca é citada."""
    h25, h24, hx, d25, d24 = ("a1" * 32, "a2" * 32, "a3" * 32, "a4" * 32, "a5" * 32)
    criar = (
        "MATCH (d:Dossie {id: $dossie}) "
        "CREATE (doc:Documento:Contribuinte {hash: $h, tipo_codigo: 'TD-DECLARACAO-ANTERIOR', "
        "ano_calendario: $ano, teste_v09: true})-[:INTEGRA]->(d)"
    )
    for h, dossie, ano in ((h25, "SINT-CT-001", 2025), (h24, "SINT-CT-001", 2024),
                           (hx, "SINT-CT-002", 2025), (d25, "SINT-CT-004", 2025),
                           (d24, "SINT-CT-004", 2024)):  # fmt: skip
        grafo_sintetico.execute_query(criar, {"h": h, "dossie": dossie, "ano": ano})
    grafo_sintetico.execute_query(  # o saldo declarado aponta para as três declarações
        "MATCH (s:Saldo {id: 'SINT-CT-001/conta-aurora/saldo/2025-12-31/declaracao'}) "
        "MATCH (doc:Documento) WHERE doc.hash IN $hs CREATE (s)-[:EXTRAIDO_DE {teste_v09: true}]->(doc)",
        {"hs": [h25, h24, hx]},
    )
    try:
        achados = await _todos(V09(), leitor)
        conta = achados[("SINT-CT-001", "ItemPatrimonial:SINT-CT-001/conta-aurora")]
        assert conta.valores[0].ref_declarado == f"Documento:{h25}"
        assert f"Documento:{h25}" in conta.documentos
        assert not {f"Documento:{h24}", f"Documento:{hx}"} & set(conta.documentos)
        ausente = achados[("SINT-CT-004", "ItemPatrimonial:SINT-CT-004/conta-aurora-d")]
        assert ausente.valores[0].ref_declarado == f"Documento:{d25}"
        assert f"Documento:{d24}" not in ausente.documentos
    finally:
        grafo_sintetico.execute_query("MATCH ()-[r:EXTRAIDO_DE {teste_v09: true}]->() DELETE r")
        grafo_sintetico.execute_query("MATCH (doc:Documento {teste_v09: true}) DETACH DELETE doc")


# --------------------------------- rodada 3 do Lince no #185: a âncora da V04 com identidade

EXIGE_BALANCO = (
    "MATCH (:TipoItem {codigo: 'TI-PARTICIPACAO-SOCIETARIA'})-[alvo:EXIGE]->"
    "(:TipoDocumento {codigo: 'TD-BALANCO-PARTICIPACAO'})"
)
NO_BALANCO = "MATCH (alvo:TipoDocumento:Normativo {codigo: 'TD-BALANCO-PARTICIPACAO'})"


@pytest.mark.parametrize(
    ("cypher", "motivo"),
    [
        (EXIGE_BALANCO,
         "EXIGE TipoItem:TI-PARTICIPACAO-SOCIETARIA -> TipoDocumento:TD-BALANCO-PARTICIPACAO"
         " proposto"),
        (CONFRONTA_BALANCO, "CONFRONTA V04 -> TipoDocumento:TD-BALANCO-PARTICIPACAO proposto"),
        (NO_BALANCO, "TipoDocumento:TD-BALANCO-PARTICIPACAO proposto"),
    ],
)  # fmt: skip
async def test_motor_nomeia_o_elemento_da_ancora_da_v04(
    leitor: GraphClient, grafo_sintetico: Driver, cypher: str, motivo: str
) -> None:
    """No SINT-CT-001/quotas-beta, cada elemento da âncora (EXIGE, CONFRONTA e nó do balanço)
    proposto tira o achado dos apontamentos e aparece pelo nome nos motivos."""
    from irpf_ai.checks.verificador.motor import rodar

    with _status(grafo_sintetico, cypher, "proposto"):
        relatorio = await rodar(leitor, BETA[0], regras={"V04": V04()})
    [beta] = [r for r in relatorio.sinalizados if r.achado.alvo == BETA[1]]
    assert motivo in beta.motivos, beta.motivos
    assert all(r.achado.alvo != BETA[1] for r in relatorio.apontamentos)
