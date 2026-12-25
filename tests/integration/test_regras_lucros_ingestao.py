"""V14 e V15 pelo fluxo da ingestão (#132, revisão do Coruja no #218, item 1).

O Extrator grava o CNPJ da fonte no fato (``contraparte_cnpj``) e só cria a ``CONTRAPARTE``
quando a empresa já tem nó. Aqui nenhuma tem: os informes passam pela fila e pelo worker de
verdade, e as regras precisam ler o CNPJ do próprio fato.
"""

from __future__ import annotations

import asyncio
import copy
from decimal import Decimal

import pytest

from irpf_ai.checks.verificador.motor import Relatorio, rodar
from irpf_ai.checks.verificador.regras.v14 import MOTIVO_SEM_DISCRIMINACAO, V14
from irpf_ai.checks.verificador.regras.v15 import MOTIVO_DUVIDA, V15
from irpf_ai.core.config import Settings
from irpf_ai.graph.client import GraphClient
from irpf_ai.pipelines.carga_remota import executar
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed, plano_seed
from tests.integration.conftest import Neo4jConn
from tests.integration.test_regras_fontes_ingestao import (  # noqa: F401  (fixtures)
    FONTE,
    OUTRA,
    TITULAR,
    ZERO,
    _driver,
    _informe,
    _processar_e_avaliar,
    _registrar,
    dossie,
    settings,
)

pytestmark = pytest.mark.integration

ANO = 2026


@pytest.fixture
def dossie_2026(settings: Settings, dossie: str, neo4j_exclusivo: Neo4jConn) -> str:  # noqa: F811
    """O dossiê da ingestão, no primeiro ano da V14 e da V15, com o seed do Grafo 1."""
    executar(copy.deepcopy(plano_seed(carregar_seed(DIR_PADRAO), "development")),
             uri=neo4j_exclusivo.uri, usuario=neo4j_exclusivo.username,
             senha=neo4j_exclusivo.password, banco="neo4j")  # fmt: skip
    with _driver(settings) as d:
        d.execute_query(
            "MATCH (x:Dossie {id: $d}) SET x.ano_calendario = $ano", {"d": dossie, "ano": ANO}
        )
    return dossie


def _sem_no_de_empresa(settings: Settings, dossie: str) -> int:  # noqa: F811
    """Confere que nenhum fato tem CONTRAPARTE; devolve quantos CNPJs os fatos trazem."""
    with _driver(settings) as d:
        (r,) = d.execute_query(
            "MATCH (:Dossie {id: $d})-[:CONTEM]->(f:FatoFiscal) "
            "RETURN count(DISTINCT f.contraparte_cnpj) AS cnpjs, "
            "sum(COUNT { (f)-[:CONTRAPARTE]->() }) AS arestas",
            {"d": dossie},
        )[0]
    assert r["arestas"] == 0
    return int(r["cnpjs"])


@pytest.mark.parametrize(("cnpj", "situacao"), [(OUTRA, "sinalizado"), (FONTE, "inconclusivo")])
def test_v15_dois_informes_iguais_so_sao_segunda_via_na_mesma_empresa(
    settings: Settings, dossie_2026: str, cnpj: str, situacao: str  # noqa: F811
) -> None:  # fmt: skip
    valor = Decimal("400000.00")
    for nome, c in (("inf-1", FONTE), ("inf-2", cnpj)):
        _registrar(
            settings, _informe(nome, TITULAR, rendimento=valor, cnpj=c, ano=ANO), dossie_2026
        )

    [a] = _processar_e_avaliar(settings, dossie_2026, V15())

    assert _sem_no_de_empresa(settings, dossie_2026) == len({FONTE, cnpj})
    assert a.situacao == situacao
    if situacao == "sinalizado":  # duas fontes: a renda das duas soma
        assert "Soma dos rendimentos do ano: R$ 800.000,00" in a.explicacao
    else:  # controle: a mesma empresa e o mesmo valor, uma renda só com certeza
        assert a.motivo == MOTIVO_DUVIDA
        assert "Soma dos rendimentos do ano: R$ 400.000,00" in a.explicacao


@pytest.mark.parametrize("de_a", [False, True])
def test_v15_renda_declarada_sem_cnpj_pode_repetir_os_informes(
    settings: Settings, dossie_2026: str, de_a: bool  # noqa: F811
) -> None:  # fmt: skip
    """Segunda revisão do Coruja no #218, pelo motor: informes A (R$ 350 mil) e B (R$ 200 mil) e
    as mesmas duas rendas declaradas, sem documento. Sem CNPJ, uma pode repetir A e a outra, B: só
    R$ 550 mil são certos. Controle: declaradas como de A, os R$ 200 mil dela não são os de B, e
    falta o informe deles."""
    valores = {"350000.00": FONTE, "200000.00": OUTRA}
    for v, c in valores.items():
        doc = _informe(f"inf-{c}", TITULAR, rendimento=Decimal(v), cnpj=c, ano=ANO)
        _registrar(settings, doc, dossie_2026)
    _processar_e_avaliar(settings, dossie_2026, V15())
    with _driver(settings) as d:
        d.execute_query(
            "MATCH (t:PessoaFisica)-[:TITULAR_DE]->(d:Dossie {id: $d}) UNWIND $valores AS v "
            "CREATE (d)-[:CONTEM]->(f:FatoFiscal:Contribuinte {id: $d + '/fato/declarado-' + v, "
            "natureza: 'rendimento_tributavel_pj', valor: toFloat(v), contraparte_cnpj: $cnpj})"
            "-[:BENEFICIARIO]->(t)",
            {"d": dossie_2026, "valores": list(valores), "cnpj": FONTE if de_a else None},
        )

    async def pelo_motor() -> Relatorio:
        graph = GraphClient.from_settings(settings)
        try:
            return await rodar(graph, dossie_2026, regras={"V15": V15()})
        finally:
            await graph.close()

    r = asyncio.run(pelo_motor())

    ([x], outro) = (r.apontamentos, r.inconclusivos) if de_a else (r.inconclusivos, r.apontamentos)
    assert outro == ()
    if de_a:
        assert x.achado.situacao == "pendente"
        assert "Soma dos rendimentos do ano: R$ 750.000,00" in x.achado.explicacao
    else:
        assert "Soma dos rendimentos do ano: R$ 550.000,00" in x.achado.explicacao


@pytest.mark.parametrize(("cnpj", "aponta"), [(FONTE, True), (OUTRA, False)])
def test_v14_soma_os_lucros_da_mesma_empresa_pelo_cnpj_do_extrator(
    settings: Settings, dossie_2026: str, cnpj: str, aponta: bool  # noqa: F811
) -> None:  # fmt: skip
    """Dois totais anuais de R$ 30 mil, sem data: da mesma empresa, passam de R$ 50 mil no ano e
    não há como conferir o mês; de empresas diferentes, nenhum mês passou."""
    lucros = Decimal("30000.00")
    for nome, c in (("luc-1", FONTE), ("luc-2", cnpj)):
        doc = _informe(nome, TITULAR, rendimento=ZERO, lucros=lucros, cnpj=c, ano=ANO)
        _registrar(settings, doc, dossie_2026)

    achados = _processar_e_avaliar(settings, dossie_2026, V14())

    assert _sem_no_de_empresa(settings, dossie_2026) == len({FONTE, cnpj})
    assert {(a.situacao, a.motivo) for a in achados} == (
        {("inconclusivo", MOTIVO_SEM_DISCRIMINACAO)} if aponta else set()
    )
    assert len(achados) == (2 if aponta else 0)
