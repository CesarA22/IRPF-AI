"""V01 e V08 sobre o esperado do e-CAC (#132, ADR 0010), num Neo4j 5 real.

O Grafo 1 vem do seed; o Grafo 2, dos SINT-CT do #11 mais as consultas sintéticas do e-CAC do
#142, pelo mesmo parser e plano do Extrator. O gabarito (``gabarito_ecac.yaml``) diz o que cada
verificação precisa achar: a medição é exata (nem a mais, nem a menos). O banco é exclusivo do
módulo, porque o seed é global.
"""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from neo4j import AsyncGraphDatabase, Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.checks.verificador.contrato import ATENCAO
from irpf_ai.checks.verificador.motor import rodar
from irpf_ai.checks.verificador.regras.v01 import V01
from irpf_ai.checks.verificador.regras.v08 import V08
from irpf_ai.core.security import pseudonimizar_cpf, pseudonimizar_texto
from irpf_ai.graph.client import GraphClient
from irpf_ai.pipelines import ecac_sinteticos as ecac
from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed, plano_seed
from irpf_ai.pipelines.sinteticos import SPEC_PADRAO, carregar_spec, gerar, plano_sintetico
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

GABARITO = yaml.safe_load(ecac.GABARITO_ECAC.read_text(encoding="utf-8"))
DOSSIES = sorted(
    d["dossie"]
    for d in yaml.safe_load(Path("data/seed/sinteticos/gabarito.yaml").read_text(encoding="utf-8"))[
        "dossies"
    ]
)
CHAVE = SecretStr("chave-de-teste-do-verificador-ecac-" + "e" * 32)
REGRAS = {"V01": V01(), "V08": V08()}


def _executar(conn: Neo4jConn, plano: dict[str, Any]) -> None:
    executar(copy.deepcopy(plano), uri=conn.uri, usuario=conn.username,
             senha=conn.password, banco="neo4j")  # fmt: skip


@pytest.fixture(scope="module")
def grafo_ecac(neo4j_exclusivo: Neo4jConn) -> Iterator[Driver]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")
        _executar(neo4j_exclusivo, plano_seed(carregar_seed(DIR_PADRAO), "development"))
        spec = carregar_spec(SPEC_PADRAO)
        gerado = gerar(spec, lambda cpf: pseudonimizar_cpf(cpf, CHAVE))
        _executar(neo4j_exclusivo, plano_sintetico(gerado, "development"))
        planos, _ = ecac.planos_ecac(
            spec, ecac.carregar_ecac(), "development",
            pseudonimizar_texto=lambda t: pseudonimizar_texto(t, CHAVE),
            pseudonimizar_cpf=lambda c: pseudonimizar_cpf(c, CHAVE),
        )  # fmt: skip
        for plano in planos:
            _executar(neo4j_exclusivo, plano)
        yield d
        d.execute_query("MATCH (n) DETACH DELETE n")


@pytest.fixture
async def leitor(neo4j_exclusivo: Neo4jConn, grafo_ecac: Driver) -> AsyncIterator[GraphClient]:
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    g = GraphClient(
        AsyncGraphDatabase.driver(neo4j_exclusivo.uri, auth=auth),
        database="neo4j",
        query_timeout_s=10,
    )
    yield g
    await g.close()


def _esperado(verificacao: str) -> set[tuple[str, str, str]]:
    return {
        (c["dossie"], c["alvo"], c["situacao"])
        for c in GABARITO["casos"]
        if c["verificacao"] == verificacao
    }


async def _achados(codigo: str, leitor: GraphClient) -> dict[tuple[str, str, str], Any]:
    saida = {}
    for dossie in DOSSIES:
        for a in await REGRAS[codigo].avaliar(leitor, dossie):
            saida[(dossie, a.alvo, a.situacao)] = a
    return saida


@pytest.mark.parametrize("codigo", ["V01", "V08"])
async def test_regra_bate_com_o_gabarito_do_ecac_e_nada_mais(
    leitor: GraphClient, codigo: str
) -> None:
    esperado = _esperado(codigo)
    assert esperado, f"o gabarito do e-CAC não tem caso da {codigo}"

    achados = await _achados(codigo, leitor)

    assert set(achados) == esperado


async def test_v08_compara_o_irrf_em_decimal_com_as_refs_dos_dois_lados(
    leitor: GraphClient,
) -> None:
    caso = next(c for c in GABARITO["casos"]
                if c["verificacao"] == "V08" and c.get("recebido"))  # fmt: skip
    achado = (await _achados("V08", leitor))[(caso["dossie"], caso["alvo"], "divergente")]

    [valor] = achado.valores
    assert (valor.campo, str(valor.declarado), str(valor.no_documento)) == (
        "irrf",
        "34900.00",
        "34100.00",
    )
    assert (valor.ref_declarado, valor.ref_documento) == (caso["alvo"], caso["recebido"])
    assert caso["documento"] in achado.documentos
    assert "R$ 34.900,00" in achado.explicacao


async def test_v08_informe_de_fonte_fora_do_relatorio_cita_o_informe(
    leitor: GraphClient,
) -> None:
    caso = next(c for c in GABARITO["casos"]
                if c["verificacao"] == "V08" and not c.get("recebido"))  # fmt: skip
    achado = (await _achados("V08", leitor))[(caso["dossie"], caso["alvo"], "divergente")]

    assert caso["documento"] in achado.documentos
    [valor] = achado.valores
    assert (valor.campo, valor.declarado, valor.ref_documento) == (
        "rendimento", Decimal("0.00"), caso["alvo"],
    )  # fmt: skip


async def test_documentos_e_refs_sao_do_dossie(leitor: GraphClient) -> None:
    for codigo in REGRAS:
        for (dossie, _, _), achado in (await _achados(codigo, leitor)).items():
            for ref in achado.citacoes:
                if ref.startswith(("FatoFiscal:", "Dossie:")):
                    assert dossie in ref, ref
            (r,) = await leitor.read(
                "UNWIND $hashes AS h MATCH (doc:Documento {hash: h})-[:INTEGRA]->"
                "(:Dossie {id: $d}) RETURN count(doc) AS n",
                {"hashes": [d.removeprefix("Documento:") for d in achado.documentos],
                 "d": dossie},
            )  # fmt: skip
            assert r["n"] == len(achado.documentos)


# --------------------------- CONFRONTA aprovado; a base legal não é pré-condição


@contextmanager
def _fundamenta_aprovado(driver: Driver, codigo: str) -> Iterator[None]:
    driver.execute_query(
        "MATCH (v:Verificacao:Normativo {codigo: $v}) "
        "CREATE (:Dispositivo:Normativo:TesteBaseLegal {id: 'teste-base-' + $v, "
        "status: 'aprovado'})-[:FUNDAMENTA {status: 'aprovado'}]->(v)",
        {"v": codigo},
    )
    try:
        yield
    finally:
        driver.execute_query("MATCH (n:TesteBaseLegal) DETACH DELETE n")


@contextmanager
def _confronta(driver: Driver, codigo: str, tipo: str, status: str) -> Iterator[None]:
    cypher = "MATCH (:Verificacao {codigo: $v})-[c:CONFRONTA]->(:TipoDocumento {codigo: $t}) "
    (r,) = driver.execute_query(cypher + "RETURN c.status AS antes", {"v": codigo, "t": tipo})[0]
    driver.execute_query(cypher + "SET c.status = $s", {"v": codigo, "t": tipo, "s": status})
    try:
        yield
    finally:
        driver.execute_query(
            cypher + "SET c.status = $s", {"v": codigo, "t": tipo, "s": r["antes"]}
        )


@contextmanager
def _sem_relacao(driver: Driver, padrao: str) -> Iterator[None]:
    """Tira do grafo a relação ``r`` do padrão e a devolve no fim, com as mesmas propriedades."""
    (x,) = driver.execute_query(
        f"MATCH {padrao} WITH r, elementId(startNode(r)) AS de, elementId(endNode(r)) AS para, "
        "type(r) AS tipo, properties(r) AS props DELETE r RETURN de, para, tipo, props"
    )[0]
    try:
        yield
    finally:
        driver.execute_query(
            "MATCH (a), (b) WHERE elementId(a) = $de AND elementId(b) = $para "
            f"CREATE (a)-[r:{x['tipo']}]->(b) SET r = $props",
            {"de": x["de"], "para": x["para"], "props": x["props"]},
        )


def _alvos(resultados: Any) -> set[str]:
    return {r.achado.alvo for r in resultados}


@pytest.mark.parametrize(("codigo", "dossie"), [("V01", "SINT-CT-002"), ("V08", "SINT-CT-003")])
async def test_sem_fundamenta_aprovado_o_apontamento_sai_com_a_base_legal_vazia(
    leitor: GraphClient, codigo: str, dossie: str
) -> None:
    """Decisão do Maestro: a base legal não é pré-condição; só o estrutural (CONFRONTA)."""
    [alvo] = [a for d, a, _ in _esperado(codigo) if d == dossie]

    relatorio = await rodar(leitor, dossie, regras={codigo: REGRAS[codigo]})

    [resultado] = [r for r in relatorio.apontamentos if r.achado.alvo == alvo]
    assert resultado.base_legal == ()


@pytest.mark.parametrize(("codigo", "dossie"), [("V01", "SINT-CT-002"), ("V08", "SINT-CT-003")])
async def test_com_fundamenta_e_confronta_aprovados_vira_apontamento(
    leitor: GraphClient, grafo_ecac: Driver, codigo: str, dossie: str
) -> None:
    [alvo] = [a for d, a, _ in _esperado(codigo) if d == dossie]

    with _fundamenta_aprovado(grafo_ecac, codigo):
        aprovado = await rodar(leitor, dossie, regras={codigo: REGRAS[codigo]})
        with _confronta(grafo_ecac, codigo, "TD-INFORME-RENDIMENTOS-PJ", "proposto"):
            confronta_proposto = await rodar(leitor, dossie, regras={codigo: REGRAS[codigo]})

    assert alvo in _alvos(aprovado.apontamentos)
    [resultado] = [r for r in aprovado.apontamentos if r.achado.alvo == alvo]
    assert resultado.base_legal == (f"Dispositivo:teste-base-{codigo}",)
    assert alvo in _alvos(confronta_proposto.sinalizados)
    assert alvo not in _alvos(confronta_proposto.apontamentos)


async def test_inconclusivo_da_v01_cita_o_informe_em_revisao(leitor: GraphClient) -> None:
    [(dossie, alvo, _)] = [c for c in _esperado("V01") if c[2] == "inconclusivo"]

    achado = (await _achados("V01", leitor))[(dossie, alvo, "inconclusivo")]

    (r,) = await leitor.read(
        "MATCH (doc:Documento)-[:INTEGRA]->(:Dossie {id: $d}) "
        "WHERE doc.tipo_extraido = 'TD-INFORME-RENDIMENTOS-PJ' AND doc.extracao_status = 'revisao' "
        "RETURN 'Documento:' + doc.hash AS ref",
        {"d": dossie},
    )
    assert r["ref"] in achado.documentos
    assert achado.motivo


# ------------------------------------------------------------------------------- V05

SUPRESSOES = yaml.safe_load(Path("data/seed/sinteticos/gabarito.yaml").read_text(encoding="utf-8"))[
    "supressoes"
]


async def test_v05_aponta_o_ganho_sem_apuracao_do_gabarito_e_nada_mais(leitor: GraphClient) -> None:
    """As duas supressões da V05 no gabarito (GCAP e DARF do ganho do terreno) são do mesmo alvo
    e viram UM achado, pendente, com os dois tipos. O DARF 6015 com nota de corretagem, as
    linhas 6015 da relação do e-CAC e os comprovantes da V10 (0190/0246) não são apontados."""
    from irpf_ai.checks.verificador.regras.v05 import V05

    v05 = [s for s in SUPRESSOES if s["verificacao"] == "V05"]
    esperado: dict[tuple[str, str], set[str]] = {}
    for s in v05:
        esperado.setdefault((s["dossie"], s["alvo"]), set()).add(
            f"TipoDocumento:{s['documento_tipo']}"
        )
    assert len(v05) == 2  # o gabarito tem as duas supressões...
    assert len(esperado) == 1  # ... no mesmo alvo

    achados: dict[tuple[str, str], Any] = {}
    for d in DOSSIES:
        for a in await V05().avaliar(leitor, d):
            assert (d, a.alvo) not in achados, "um achado por alvo"
            achados[(d, a.alvo)] = a

    assert set(achados) == set(esperado)
    for chave, a in achados.items():
        assert (a.situacao, set(a.refs)) == ("pendente", esperado[chave])
        assert a.status_grafo1 == ("aprovado",)


GANHO_CT008 = "FatoFiscal:SINT-CT-008/fato/ganho-terreno"
DARF_TESTE = "FatoFiscal:SINT-CT-008/fato/teste-v05-darf-4600"


@contextmanager
def _darf_4600_sem_gcap(driver: Driver) -> Iterator[None]:
    """Um DARF 4600 SINTÉTICO, só durante o teste, com o comprovante e sem GCAP no CT-008."""
    driver.execute_query(
        "MATCH (d:Dossie {id: 'SINT-CT-008'}) "
        "CREATE (d)-[:CONTEM]->(f:FatoFiscal:TesteV05 {id: 'SINT-CT-008/fato/teste-v05-darf-4600',"
        " natureza: 'imposto_pago_darf', codigo: '4600', valor: 1234.56, periodo: '2026-05'})"
        "-[:EXTRAIDO_DE]->(doc:Documento:TesteV05 {hash: $h, tipo_codigo: 'TD-DARF',"
        " ano_calendario: 2026}), (doc)-[:INTEGRA]->(d)",
        {"h": "f" * 64},
    )
    try:
        yield
    finally:
        driver.execute_query("MATCH (n:TesteV05) DETACH DELETE n")


@contextmanager
def _tipo(driver: Driver, tipo: str, status: str) -> Iterator[None]:
    cypher = "MATCH (td:TipoDocumento {codigo: $t}) "
    (r,) = driver.execute_query(cypher + "RETURN td.status AS antes", {"t": tipo})[0]
    driver.execute_query(cypher + "SET td.status = $s", {"t": tipo, "s": status})
    try:
        yield
    finally:
        driver.execute_query(cypher + "SET td.status = $s", {"t": tipo, "s": r["antes"]})


async def test_v05_no_motor_o_status_do_td_darf_decide_o_darf_e_o_gcap_do_ganho_fica(
    leitor: GraphClient, grafo_ecac: Driver
) -> None:
    """Revisão do Coruja no #199 (item 2): o DARF 4600 sem GCAP vira apontamento só com o
    CONFRONTA e o TipoDocumento TD-DARF aprovados; proposto sinaliza; rejeitado tira o DARF da
    avaliação, sem suprimir a cobrança do GCAP sobre o ganho."""
    from irpf_ai.checks.verificador.regras.v05 import V05

    regras = {"V05": V05()}
    with _darf_4600_sem_gcap(grafo_ecac):
        aprovado = await rodar(leitor, "SINT-CT-008", regras=regras)
        with _confronta(grafo_ecac, "V05", "TD-DARF", "proposto"):
            confronta_proposto = await rodar(leitor, "SINT-CT-008", regras=regras)
        with _tipo(grafo_ecac, "TD-DARF", "proposto"):
            tipo_proposto = await rodar(leitor, "SINT-CT-008", regras=regras)
        with _confronta(grafo_ecac, "V05", "TD-DARF", "rejeitado"):
            rejeitado = await rodar(leitor, "SINT-CT-008", regras=regras)

    assert {DARF_TESTE, GANHO_CT008} <= _alvos(aprovado.apontamentos)
    for relatorio in (confronta_proposto, tipo_proposto):
        assert DARF_TESTE in _alvos(relatorio.sinalizados)
        assert DARF_TESTE not in _alvos(relatorio.apontamentos)
    todos = {*rejeitado.apontamentos, *rejeitado.sinalizados, *rejeitado.rejeitados,
             *rejeitado.inconclusivos}  # fmt: skip
    assert DARF_TESTE not in _alvos(todos)
    [ganho] = [r for r in rejeitado.apontamentos if r.achado.alvo == GANHO_CT008]
    assert ganho.achado.refs == ("TipoDocumento:TD-DEMONSTRATIVO-GCAP",)


# ------------------------------------------------- invariante entre regras (#132, (b))


async def test_nenhum_alvo_em_duas_regras_nos_sint_ct(leitor: GraphClient) -> None:
    """TODAS as regras registradas sobre os 8 SINT-CT (seed, sintéticos e e-CAC): nenhum alvo
    em duas regras, fora a única exceção de ``alvos_repetidos`` (o inconclusivo de período da
    V02/V04 com a V11). É a invariante que o Farol conferia à mão no smoke."""
    import irpf_ai.checks.verificador.regras  # noqa: F401  (registra todas)
    from irpf_ai.checks.verificador.contrato import REGRAS
    from tests.unit.checks.test_invariantes_regras import alvos_repetidos

    assert {"V03", "V10"} <= set(REGRAS)
    repetidos = {}
    for dossie in DOSSIES:
        achados = {codigo: await regra.avaliar(leitor, dossie) for codigo, regra in REGRAS.items()}
        for codigo, lista in achados.items():
            alvos = [a.alvo for a in lista]
            assert len(alvos) == len(set(alvos)), f"{codigo} com dois achados no mesmo alvo"
        if r := alvos_repetidos(achados):
            repetidos[dossie] = r
    assert repetidos == {}


# ------------------------------------------------------------------------------- V14

GABARITO_SINT = yaml.safe_load(
    Path("data/seed/sinteticos/gabarito.yaml").read_text(encoding="utf-8")
)


async def test_v14_aponta_o_caso_do_gabarito_e_nenhum_controle(leitor: GraphClient) -> None:
    """O lucro de R$ 720 mil da Beta num mês, sem retenção nem ata (CT-006), é o único achado
    da V14, pendente. Os controles do gabarito (R$ 50 mil exatos, duas empresas que só somadas
    passam do limite, acima do limite com ata) e os dividendos pequenos sem mês não apontam."""
    from irpf_ai.checks.verificador.regras.v14 import V14

    esperado = {(s["dossie"], s["alvo"]) for s in GABARITO_SINT["supressoes"]
                if s["verificacao"] == "V14"}  # fmt: skip
    controles = {(c["dossie"], c["alvo"]) for c in GABARITO_SINT["controles"]
                 if c["verificacao"] == "V14"}  # fmt: skip
    assert len(esperado) == 1
    assert len(controles) == 3

    achados: dict[tuple[str, str], Any] = {}
    for d in DOSSIES:
        for a in await V14().avaliar(leitor, d):
            assert (d, a.alvo) not in achados, "um achado por alvo"
            achados[(d, a.alvo)] = a

    assert set(achados) == esperado
    assert not set(achados) & controles
    for a in achados.values():
        assert a.situacao == "pendente"
        assert "TipoDocumento:TD-ATA-APROVACAO-LUCROS" in a.refs
        assert any(r.startswith("Documento:") for r in a.documentos)  # o informe


@contextmanager
def _paga_por(driver: Driver, fato: str, modelo: str) -> Iterator[None]:
    """Só durante o teste, o ``fato`` passa a ser pago pela empresa do fato ``modelo``."""
    (r,) = driver.execute_query(
        "MATCH (:FatoFiscal {id: $f})-[c:CONTRAPARTE]->(pj:PessoaJuridica) "
        "RETURN pj.cnpj AS cnpj, properties(c) AS props",
        {"f": fato},
    )[0]
    driver.execute_query(
        "MATCH (f:FatoFiscal {id: $f})-[c:CONTRAPARTE]->() "
        "MATCH (:FatoFiscal {id: $m})-[:CONTRAPARTE]->(pj:PessoaJuridica) "
        "DELETE c CREATE (f)-[:CONTRAPARTE]->(pj)",
        {"f": fato, "m": modelo},
    )
    try:
        yield
    finally:
        driver.execute_query(
            "MATCH (f:FatoFiscal {id: $f})-[c:CONTRAPARTE]->() "
            "MATCH (pj:PessoaJuridica {cnpj: $cnpj}) "
            "DELETE c CREATE (f)-[n:CONTRAPARTE]->(pj) SET n = $props",
            {"f": fato, "cnpj": r["cnpj"], "props": r["props"]},
        )


async def test_v14_o_controle_das_duas_empresas_testa_a_soma_por_empresa(
    leitor: GraphClient, grafo_ecac: Driver
) -> None:
    """Observação do Farol na #208: o controle precisa entrar na conta para testá-la. Com os dois
    pagamentos de junho da MESMA empresa, o mês soma R$ 80 mil e os dois apontam; pagos por
    empresas diferentes, como no spec, nenhum aponta."""
    from irpf_ai.checks.verificador.regras.v14 import V14

    fatos = "SINT-CT-006/fato/"
    caso, beta, boreal = (f"{fatos}{c}" for c in
                          ("lucros-beta-z", "lucros-beta-z-jun", "dividendos-boreal-z"))  # fmt: skip
    with _paga_por(grafo_ecac, boreal, beta):
        juntos = {a.alvo: a for a in await V14().avaliar(leitor, "SINT-CT-006")}
    separados = {a.alvo for a in await V14().avaliar(leitor, "SINT-CT-006")}

    assert set(juntos) == {f"FatoFiscal:{f}" for f in (caso, beta, boreal)}
    assert "R$ 80.000,00" in juntos[f"FatoFiscal:{boreal}"].explicacao
    assert separados == {f"FatoFiscal:{caso}"}


LUCRO_BETA = "SINT-CT-001/fato/lucros-beta"
DIVIDENDO_BOREAL = "SINT-CT-006/fato/dividendos-boreal-z"


@contextmanager
def _ata_emitida_por(driver: Driver, modelo: str | None) -> Iterator[None]:
    """Só durante o teste, quem emitiu a ata do lucro do CT-001 passa a ser a empresa do fato
    ``modelo``, ou ninguém que se conheça."""
    from irpf_ai.checks.verificador.regras.v14 import ATA

    ata = "MATCH (:FatoFiscal {id: $f})-[:EXTRAIDO_DE]->(a:Documento {tipo_codigo: $ata}) "
    params = {"f": LUCRO_BETA, "ata": ATA}
    (r,) = driver.execute_query(
        ata + "MATCH (a)-[e:EMITIDO_POR]->(pj) "
        "WITH pj, e, properties(e) AS props DELETE e RETURN pj.cnpj AS cnpj, props",
        params,
    )[0]
    trocar = (
        ata + "OPTIONAL MATCH (a)-[e:EMITIDO_POR]->() DELETE e "
        "WITH DISTINCT a MATCH (pj:PessoaJuridica {cnpj: $cnpj}) "
        "CREATE (a)-[n:EMITIDO_POR]->(pj) SET n = $props"
    )
    try:
        if modelo:
            (m,) = driver.execute_query(
                "MATCH (:FatoFiscal {id: $m})-[:CONTRAPARTE]->(pj) RETURN pj.cnpj AS cnpj",
                {"m": modelo},
            )[0]
            driver.execute_query(trocar, {**params, "cnpj": m["cnpj"], "props": r["props"]})
        yield
    finally:
        driver.execute_query(trocar, {**params, "cnpj": r["cnpj"], "props": r["props"]})


async def test_v14_a_ata_so_atende_o_lucro_da_empresa_que_a_emitiu(
    leitor: GraphClient, grafo_ecac: Driver
) -> None:
    """Revisão do Coruja no #218 (item 2): no CT-001, a ata do lucro é da Beta e o atende. Só com
    o ``EMITIDO_POR`` trocado para a Boreal, ela deixa de valer; sem ele, como na ata que entra
    pela ingestão, não dá para saber de quem é, e a V14 não decide."""
    from irpf_ai.checks.verificador.regras.v14 import V14

    async def achados() -> set[tuple[str, str]]:
        return {(a.alvo, a.situacao) for a in await V14().avaliar(leitor, "SINT-CT-001")}

    assert await achados() == set()
    with _ata_emitida_por(grafo_ecac, DIVIDENDO_BOREAL):
        assert await achados() == {(f"FatoFiscal:{LUCRO_BETA}", "pendente")}
    with _ata_emitida_por(grafo_ecac, None):
        assert await achados() == {(f"FatoFiscal:{LUCRO_BETA}", "inconclusivo")}
    assert await achados() == set()


async def test_v14_a_ata_de_outra_empresa_nao_aprova_o_que_so_o_informe_proposto_diz(
    leitor: GraphClient, grafo_ecac: Driver
) -> None:
    """Segunda rodada do Coruja no #261: o lucro do CT-001 está ligado ao informe e à ata. Com a
    ata da Boreal e o informe proposto (o vínculo, ou o tipo), a pendência e a divergência de
    R$ 5 mil dependem do informe: só sinalizam, e nenhum apontamento fica vigente."""
    from irpf_ai.checks.verificador.apontamentos import gravar
    from irpf_ai.checks.verificador.regras.v14 import INFORME, V14

    alvo = f"FatoFiscal:{LUCRO_BETA}"

    def reter(imposto: float | None) -> None:
        grafo_ecac.execute_query(
            "MATCH (f:FatoFiscal {id: $f}) SET f.imposto = $i", {"f": LUCRO_BETA, "i": imposto}
        )

    async def rodada() -> tuple[set[str], set[str], list[tuple[str, str]]]:
        r = await rodar(leitor, "SINT-CT-001", regras={"V14": V14()})
        assert (r.rejeitados, r.inconclusivos) == ((), ())
        for x in (*r.apontamentos, *r.sinalizados):  # a ata e o informe seguem citados
            assert len(x.achado.documentos) == 2
        await gravar(leitor, r)
        vigentes = grafo_ecac.execute_query(
            "MATCH (:Dossie {id: 'SINT-CT-001'})-[:TEM_APONTAMENTO]->(a:Apontamento {vigente: true}) "
            "RETURN a.alvo AS alvo, a.situacao AS situacao"
        )[0]
        return (_alvos(r.apontamentos), _alvos(r.sinalizados),
                [(x["alvo"], x["situacao"]) for x in vigentes])  # fmt: skip

    try:
        with _ata_emitida_por(grafo_ecac, DIVIDENDO_BOREAL):
            for imposto, situacao in ((None, "pendente"), (5000.0, "divergente")):
                reter(imposto)
                for proposto in (
                    _confronta(grafo_ecac, "V14", INFORME, "proposto"),
                    _tipo(grafo_ecac, INFORME, "proposto"),
                ):
                    assert await rodada() == ({alvo}, set(), [(alvo, situacao)])  # aprovado
                    with proposto:
                        assert await rodada() == (set(), {alvo}, [])
        assert await rodada() == (set(), set(), [])  # controle: a ata da própria Beta atende
    finally:
        reter(None)
        grafo_ecac.execute_query(
            "MATCH (d:Dossie {id: 'SINT-CT-001'}) REMOVE d.verificado_em "
            "WITH d MATCH (d)-[:TEM_APONTAMENTO]->(a:Apontamento) DETACH DELETE a"
        )


async def test_v14_no_motor_o_informe_rejeitado_nao_alimenta_apontamento(
    leitor: GraphClient, grafo_ecac: Driver
) -> None:
    """Revisão do Coruja no #208 (item 1): o lucro do CT-006 sai do informe. Com o CONFRONTA
    do informe proposto, o motor sinaliza; com o CONFRONTA ou o TipoDocumento rejeitados, o fato
    sustentado só por ele não entra na soma nem é citado, e não há achado."""
    from irpf_ai.checks.verificador.regras.v14 import INFORME, V14

    regras = {"V14": V14()}
    alvo = "FatoFiscal:SINT-CT-006/fato/lucros-beta-z"

    def todos(r: Any) -> set[str]:
        return _alvos([*r.apontamentos, *r.sinalizados, *r.rejeitados, *r.inconclusivos])

    aprovado = await rodar(leitor, "SINT-CT-006", regras=regras)
    with _confronta(grafo_ecac, "V14", INFORME, "proposto"):
        proposto = await rodar(leitor, "SINT-CT-006", regras=regras)
    with _confronta(grafo_ecac, "V14", INFORME, "rejeitado"):
        confronta_rejeitado = await rodar(leitor, "SINT-CT-006", regras=regras)
    with _tipo(grafo_ecac, INFORME, "rejeitado"):
        tipo_rejeitado = await rodar(leitor, "SINT-CT-006", regras=regras)

    assert alvo in _alvos(aprovado.apontamentos)
    assert alvo in _alvos(proposto.sinalizados)
    assert alvo not in _alvos(proposto.apontamentos)
    assert alvo not in todos(confronta_rejeitado)
    assert alvo not in todos(tipo_rejeitado)


# ------------------------------------------------------------------------------- V15


async def test_v15_sinaliza_so_o_caso_de_atencao_do_gabarito(leitor: GraphClient) -> None:
    """Só o CT-006 passa de R$ 600 mil. O gabarito o traz em ``atencao``, fora das supressões e
    divergências (ADR 0014). O CT-001 (salário e lucro COM ata) fica abaixo."""
    from irpf_ai.checks.verificador.regras.v15 import V15

    esperado = [(a["dossie"], a["alvo"], a["situacao"]) for a in GABARITO_SINT["atencao"]
                if a["verificacao"] == "V15"]  # fmt: skip
    achados = [(d, a) for d in DOSSIES for a in await V15().avaliar(leitor, d)]

    assert [(d, a.alvo, a.situacao) for d, a in achados] == esperado
    ((_, a),) = achados
    # o lucro da controlada entra na soma, com o CONFRONTA das demonstrações ainda proposto
    assert "Soma dos rendimentos do ano: R$ 1.381.000,00" in a.explicacao
    assert "sem eles, R$ 971.000,00, já acima do limite" in a.explicacao


async def test_v15_sem_beneficiario_vale_em_nome_de_quem_esta_o_documento(
    leitor: GraphClient, grafo_ecac: Driver
) -> None:
    """Como na V01. Sem o ``BENEFICIARIO`` do fato nem o ``EM_NOME_DE`` do documento, os lucros da
    Beta (R$ 720 mil) podem ser a renda de alguém já somada: ficam em dúvida, fora da soma."""
    from irpf_ai.checks.verificador.regras.v15 import DUVIDAS, V15

    lucros = "(f:FatoFiscal {id: 'SINT-CT-006/fato/lucros-beta-z'})"
    [antes] = await V15().avaliar(leitor, "SINT-CT-006")
    with _sem_relacao(grafo_ecac, lucros + "-[r:BENEFICIARIO]->()"):
        [pelo_documento] = await V15().avaliar(leitor, "SINT-CT-006")
        with _sem_relacao(grafo_ecac, lucros + "-[:EXTRAIDO_DE]->()-[r:EM_NOME_DE]->()"):
            [sem_dono] = await V15().avaliar(leitor, "SINT-CT-006")

    assert pelo_documento == antes
    assert "Soma dos rendimentos do ano: R$ 661.000,00" in sem_dono.explicacao
    assert f"R$ 720.000,00 {DUVIDAS['beneficiario']}" in sem_dono.explicacao
    assert await V15().avaliar(leitor, "SINT-CT-006") == [antes]  # o grafo voltou ao que era


async def test_v15_no_motor_grava_o_sinalizado_e_o_informe_proposto_o_segura(
    leitor: GraphClient, grafo_ecac: Driver
) -> None:
    """Com a parcela certa acima do limite, o achado vira apontamento de situação ``sinalizado``
    no próprio Dossie, mesmo com as demonstrações propostas. Com o CONFRONTA do informe de PJ
    proposto, o limite só é passado com fonte proposta: destino ``sinalizados``."""
    from irpf_ai.checks.verificador.apontamentos import gravar
    from irpf_ai.checks.verificador.regras.v15 import INFORME_PJ, V15

    regras, alvo = {"V15": V15()}, "Dossie:SINT-CT-006"
    aprovado = await rodar(leitor, "SINT-CT-006", regras=regras)
    with _confronta(grafo_ecac, "V15", INFORME_PJ, "proposto"):
        proposto = await rodar(leitor, "SINT-CT-006", regras=regras)

    assert _alvos(aprovado.apontamentos) == {alvo}
    assert (_alvos(proposto.apontamentos), _alvos(proposto.sinalizados)) == (set(), {alvo})
    try:
        await gravar(leitor, aprovado)
        (r,) = await leitor.read(
            "MATCH (:Dossie {id: 'SINT-CT-006'})-[:TEM_APONTAMENTO]->(a:Apontamento) "
            "RETURN a.verificacao_codigo AS v, a.situacao AS s, a.alvo AS alvo, a.vigente AS vigente,"
            " COUNT { (a)-[:FUNDAMENTADO_EM]->(:Documento) } AS docs"
        )
        # os seis rendimentos do CT-006, cada um com o seu documento
        assert (r["v"], r["s"], r["alvo"], r["vigente"], r["docs"]) == (
            "V15",
            ATENCAO,
            alvo,
            True,
            6,
        )
    finally:
        grafo_ecac.execute_query("MATCH (a:Apontamento) DETACH DELETE a")
