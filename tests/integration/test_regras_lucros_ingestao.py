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

from irpf_ai.checks.verificador.contrato import Regra
from irpf_ai.checks.verificador.motor import Relatorio, rodar
from irpf_ai.checks.verificador.regras.v14 import INFORME, MOTIVO_SEM_DISCRIMINACAO, V14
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


def _pelo_motor(settings: Settings, dossie: str, regra: Regra) -> Relatorio:  # noqa: F811
    async def avaliar() -> Relatorio:
        graph = GraphClient.from_settings(settings)
        try:
            return await rodar(graph, dossie, regras={regra.codigo: regra})
        finally:
            await graph.close()

    return asyncio.run(avaliar())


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

    r = _pelo_motor(settings, dossie_2026, V15())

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


def test_v14_a_retencao_que_so_um_informe_proposto_mostra_sai_sinalizada(
    settings: Settings, dossie_2026: str  # noqa: F811
) -> None:  # fmt: skip
    """Revisão do Coruja no #261, pelo motor: os mesmos R$ 60 mil na declaração, sem documento, e
    num informe. Proposto é só o vínculo da V14 com o informe, ou só o tipo dele."""
    declarado, informe = (f"FatoFiscal:{dossie_2026}/fato/{x}" for x in ("declarado", "informe"))
    documento = f"Documento:{'d' * 64}"

    def avaliar(retencoes: tuple[int, int], vinculo: str, tipo: str) -> Relatorio:
        with _driver(settings) as d:
            d.execute_query(
                "MATCH (:Verificacao {codigo: 'V14'})-[c:CONFRONTA]->(td:TipoDocumento {codigo: $t}) "
                "SET c.status = $vinculo, td.status = $tipo "
                "WITH td MATCH (p:PessoaFisica)-[:TITULAR_DE]->(d:Dossie {id: $d}) "
                "MERGE (doc:Documento:Contribuinte {hash: $hash}) SET doc.tipo_codigo = $t "
                "MERGE (doc)-[:INTEGRA]->(d) WITH d, p, doc UNWIND range(0, 1) AS i "
                "MERGE (f:FatoFiscal:Contribuinte {id: $d + '/fato/' + ['declarado', 'informe'][i]}) "
                "SET f.natureza = 'lucros_dividendos', f.valor = 60000.0, f.imposto = $retencoes[i], "
                "f.data_pagamento = date('2026-04-15'), f.contraparte_cnpj = $cnpj "
                "MERGE (d)-[:CONTEM]->(f) MERGE (f)-[:BENEFICIARIO]->(p) "
                "FOREACH (_ IN CASE i WHEN 1 THEN [1] ELSE [] END | MERGE (f)-[:EXTRAIDO_DE]->(doc))",
                {"t": INFORME, "vinculo": vinculo, "tipo": tipo, "d": dossie_2026, "cnpj": FONTE,
                 "hash": "d" * 64, "retencoes": [float(r) for r in retencoes]},
            )  # fmt: skip
        return _pelo_motor(settings, dossie_2026, V14())

    try:
        for proposto in (("proposto", "aprovado"), ("aprovado", "proposto")):
            # só o informe mostra os R$ 2 mil: a divergência depende dele
            r = avaliar((0, 2000), *proposto)
            assert (r.apontamentos, r.inconclusivos) == ((), ())
            [s] = r.sinalizados
            assert (s.achado.alvo, s.achado.situacao) == (informe, "divergente")
            assert [m for m in s.motivos if f"TipoDocumento:{INFORME} proposto" in m]
            # controle: o informe repete a retenção declarada, e o achado se sustenta sem ele
            r = avaliar((2000, 2000), *proposto)
            assert (r.sinalizados, r.inconclusivos) == ((), ())
            [a] = r.apontamentos
            assert (a.achado.alvo, a.achado.valores[0].ref_documento) == (declarado, declarado)
            assert a.achado.documentos == (documento,)
        # com tudo aprovado, a referência é a da leitura que mostra os R$ 2 mil, nos dois sentidos
        for retencoes, fonte in (((2000, 1000), declarado), ((1000, 2000), documento)):
            [a] = avaliar(retencoes, "aprovado", "aprovado").apontamentos
            (v,) = a.achado.valores
            assert (v.no_documento, v.ref_documento) == (Decimal("2000"), fonte)
        # sem o vínculo, resta a pendência da declaração
        [a] = avaliar((0, 2000), "rejeitado", "aprovado").apontamentos
        assert (a.achado.alvo, a.achado.situacao) == (declarado, "pendente")
    finally:
        avaliar((0, 0), "aprovado", "aprovado")  # o Grafo 1 do módulo volta ao que era
