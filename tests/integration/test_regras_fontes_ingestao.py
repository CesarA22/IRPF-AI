"""V01 pelo fluxo da ingestão, sem os vínculos pré-montados do #142 (#132, revisão do Lince no #165).

Os documentos entram como a ingestão os registra (Postgres, `INTEGRAR`, fila) e passam pelo
worker do Extrator de verdade. A pessoa de cada fato vem só do `BENEFICIARIO` que o Extrator
grava (#172): nada de `EM_NOME_DE` montado à mão, fora o caso que o testa de propósito.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase
from pydantic import SecretStr

from irpf_ai.checks.verificador.contrato import Achado
from irpf_ai.checks.verificador.regras.v01 import V01
from irpf_ai.checks.verificador.regras.v08 import SEM_ANO, SEM_BENEFICIARIO, V08
from irpf_ai.core.config import Settings
from irpf_ai.core.security import pseudonimizar_cpf, pseudonimizar_documento
from irpf_ai.db import documentos, migrate
from irpf_ai.db.engine import create_db_engine
from irpf_ai.graph.client import GraphClient
from irpf_ai.graph.documentos import INTEGRAR
from irpf_ai.pipelines.documentos_sinteticos import DocSintetico, _item, pagina_fontes
from irpf_ai.pipelines.extrator_processar import executor_local, processar
from irpf_ai.pipelines.sinteticos import cnpj_sintetico, cpf_sintetico
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

ANO = 2025
TITULAR, DEPENDENTE = cpf_sintetico("v01-ingestao-titular"), cpf_sintetico("v01-ingestao-filha")
FONTE, OUTRA = cnpj_sintetico("v01-ingestao-fonte"), cnpj_sintetico("v01-ingestao-outra")
ZERO = Decimal("0.00")


@pytest.fixture
def settings(postgres_isolado: Settings, neo4j_exclusivo: Neo4jConn) -> Settings:
    migrate.upgrade(postgres_isolado)
    return postgres_isolado.model_copy(update={
        "neo4j_uri": neo4j_exclusivo.uri, "neo4j_username": neo4j_exclusivo.username,
        "neo4j_password": SecretStr(neo4j_exclusivo.password),
    })  # fmt: skip


@pytest.fixture
def dossie(settings: Settings) -> Iterator[str]:
    """Dossiê com titular e dependente, só com o que a ingestão e o #11 gravam."""
    dossie = f"SINT-CT-V01{uuid.uuid4().hex[:6]}"
    auth = (settings.neo4j_username, settings.neo4j_password.get_secret_value())
    with GraphDatabase.driver(settings.neo4j_uri, auth=auth) as d:
        d.execute_query(
            "MERGE (x:Dossie:Contribuinte {id: $d}) SET x.status = 'em_analise', "
            "x.ano_calendario = $ano, x.sintetico = true "
            "MERGE (t:PessoaFisica:Contribuinte {id_pseudonimo: $t}) MERGE (t)-[:TITULAR_DE]->(x) "
            "MERGE (f:PessoaFisica:Contribuinte {id_pseudonimo: $f}) "
            "MERGE (f)-[:DEPENDENTE_EM]->(x)",
            {"d": dossie, "ano": ANO, "t": _pseudo(settings, TITULAR),
             "f": _pseudo(settings, DEPENDENTE)},
        )  # fmt: skip
        yield dossie
        d.execute_query("MATCH (n:Contribuinte) DETACH DELETE n")
        d.execute_query("MATCH (c:CargaControle) WHERE c.id STARTS WITH 'extrator:' DELETE c")


def _pseudo(settings: Settings, cpf: str) -> str:
    return pseudonimizar_cpf(cpf, settings.pseudonimo_key)


def _relatorio(nome: str, cpf: str, valor: Decimal, cnpj: str = FONTE) -> DocSintetico:
    linhas = [(cnpj, (valor, (valor * Decimal("0.1")).quantize(Decimal("0.01")), ZERO, ZERO))]
    return DocSintetico(nome=nome, tipo="TD-RELATORIO-FONTES-PAGADORAS",
                        paginas=[pagina_fontes(ANO, "Beneficiário Sintético", cpf, linhas)],
                        gabarito={}, cpfs={"beneficiario": cpf}, ano_calendario=ANO)  # fmt: skip


def _informe(
    nome: str, cpf: str, *, rendimento: Decimal, lucros: Decimal = ZERO, cnpj: str = FONTE,
    ano: int = ANO, irrf: Decimal = ZERO,
) -> DocSintetico:  # fmt: skip
    """Informe PJ no layout do gerador, com os valores escolhidos (variante 0)."""

    def item(n: str, rotulo: str, v: Decimal) -> list[str]:
        return _item(n, rotulo, v, 0)

    cnpj_fmt = f"{cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}"
    cpf_fmt = f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}"
    pagina = [
        "MINISTÉRIO DA FAZENDA", "SECRETARIA ESPECIAL DA RECEITA FEDERAL DO BRASIL",
        "IMPOSTO SOBRE A RENDA DA PESSOA FÍSICA",
        "COMPROVANTE DE RENDIMENTOS PAGOS E DE IMPOSTO SOBRE A RENDA RETIDO NA FONTE",
        f"Ano-calendário de {ano}", "1. FONTE PAGADORA PESSOA JURÍDICA",
        f"CNPJ: {cnpj_fmt} Nome Empresarial: Fonte Sintética Ltda.",
        "2. PESSOA FÍSICA BENEFICIÁRIA DOS RENDIMENTOS",
        f"CPF: {cpf_fmt} Nome Completo: Beneficiário Sintético",
        "Natureza do Rendimento: Rendimento do trabalho assalariado",
        "3. RENDIMENTOS TRIBUTÁVEIS, DEDUÇÕES E IMPOSTO SOBRE A RENDA RETIDO NA FONTE",
        *item("01", "Total dos rendimentos (inclusive férias)", rendimento),
        *item("02", "Contribuição previdenciária oficial", ZERO),
        *item("03", "Contribuições a entidades de previdência complementar, pública ou privada, "
              "e a fundos de aposentadoria programada individual (Fapi)", ZERO),
        *item("04", "Pensão alimentícia (preencher também o quadro 7)", ZERO),
        *item("05", "Imposto sobre a renda retido na fonte", irrf),
        "4. RENDIMENTOS ISENTOS E NÃO TRIBUTÁVEIS",
        *item("01", "Parcela isenta dos proventos de aposentadoria, reserva remunerada, "
              "reforma e pensão (65 anos ou mais)", ZERO),
        *item("02", "Parcela isenta do 13º salário de aposentadoria (65 anos ou mais)", ZERO),
        *item("03", "Diárias e ajudas de custo", ZERO),
        *item("04", "Pensão e proventos de aposentadoria ou reforma por moléstia grave", ZERO),
        *item("05", "Lucros e dividendos, apurados a partir de 1996, pagos por pessoa jurídica",
              lucros),
        *item("06", "Valores pagos ao titular ou sócio da microempresa ou empresa de pequeno "
              "porte, exceto pro labore, aluguéis ou serviços prestados", ZERO),
        *item("07", "Indenizações por rescisão de contrato de trabalho", ZERO),
        *item("08", "Juros de mora recebidos, devidos pelo atraso no pagamento", ZERO),
        *item("09", "Outros", ZERO),
        "5. RENDIMENTOS SUJEITOS À TRIBUTAÇÃO EXCLUSIVA (RENDIMENTO LÍQUIDO)",
        *item("01", "Décimo terceiro salário", ZERO),
        *item("02", "Imposto sobre a renda retido na fonte sobre 13º salário", ZERO),
        *item("03", "Outros", ZERO),
        "6. RENDIMENTOS RECEBIDOS ACUMULADAMENTE", "Sem informações.",
        "7. INFORMAÇÕES COMPLEMENTARES", "Sem informações.",
        "8. RESPONSÁVEL PELAS INFORMAÇÕES", f"Nome: Responsável Sintético Data: 20/02/{ano + 1}",
    ]  # fmt: skip
    return DocSintetico(nome=nome, tipo="TD-INFORME-RENDIMENTOS-PJ", paginas=[pagina],
                        gabarito={}, cpfs={"beneficiario": cpf}, ano_calendario=ano)  # fmt: skip


def _registrar(settings: Settings, doc: DocSintetico, dossie: str, ocr: float | None = None) -> str:
    """Como a ingestão (#5): texto pseudonimizado, INTEGRAR e liberação para a fila."""
    h = hashlib.sha256(f"{dossie}/{doc.nome}".encode()).hexdigest()
    paginas = [documentos.Pagina(n, pseudonimizar_documento("\n".join(p), settings.pseudonimo_key),
                                 ocr) for n, p in enumerate(doc.paginas, start=1)]  # fmt: skip

    async def gravar() -> None:
        engine = create_db_engine(settings)
        graph = GraphClient.from_settings(settings)
        try:
            reg = await documentos.registrar(engine, documentos.NovoDocumento(
                id=uuid.uuid4().hex, hash_sha256=h, dossie_id=dossie, origem="teste/v01",
                mime="application/pdf", ano_calendario=doc.ano_calendario, metadados={},
                paginas=paginas,
            ))  # fmt: skip
            await graph.write(INTEGRAR, {"id": reg.id, "hash": h, "dossie_id": dossie,
                                         "mime": "application/pdf", "paginas": len(paginas),
                                         "ano_calendario": doc.ano_calendario})  # fmt: skip
            await documentos.liberar_para_extracao(engine, reg.id)
        finally:
            await graph.close()
            await engine.dispose()

    asyncio.run(gravar())
    return h


def _processar_e_avaliar(settings: Settings, dossie: str, regra: Any = None) -> list[Achado]:
    async def rodar() -> list[Achado]:
        engine = create_db_engine(settings)
        graph = GraphClient.from_settings(settings)
        try:
            await processar(engine, graph, ambiente="test",
                            executar_plano=executor_local(settings), limite=20)  # fmt: skip
            return await (regra or V01()).avaliar(graph, dossie)
        finally:
            await graph.close()
            await engine.dispose()

    return asyncio.run(rodar())


def _driver(settings: Settings) -> Driver:
    auth = (settings.neo4j_username, settings.neo4j_password.get_secret_value())
    return GraphDatabase.driver(settings.neo4j_uri, auth=auth)


def _valores(achados: list[Achado]) -> list[tuple[str, str]]:
    return sorted((a.situacao, a.explicacao.split("tributável de ")[-1].split(",")[0])
                  for a in achados)  # fmt: skip


def test_titular_e_dependente_da_mesma_fonte_ficam_separados_pela_ingestao(
    settings: Settings, dossie: str
) -> None:
    _registrar(settings, _relatorio("rel-titular", TITULAR, Decimal("120000.00")), dossie)
    _registrar(settings, _relatorio("rel-filha", DEPENDENTE, Decimal("90000.00")), dossie)

    antes = _processar_e_avaliar(settings, dossie)
    assert _valores(antes) == [("pendente", "R$ 120.000"), ("pendente", "R$ 90.000")]

    _registrar(settings, _informe("inf-titular", TITULAR, rendimento=Decimal("120000.00")),
               dossie)  # fmt: skip
    depois = _processar_e_avaliar(settings, dossie)

    assert _valores(depois) == [("pendente", "R$ 90.000")]  # só a da dependente, pelo valor dela


def test_informe_de_outro_ano_nao_deixa_a_fonte_em_duvida(settings: Settings, dossie: str) -> None:
    _registrar(settings, _relatorio("rel", TITULAR, Decimal("50000.00")), dossie)
    h = _registrar(settings, _informe("inf-2024", TITULAR, rendimento=Decimal("50000.00"),
                                      ano=ANO - 1), dossie)  # fmt: skip

    [a] = _processar_e_avaliar(settings, dossie)

    with _driver(settings) as d:
        (r,) = d.execute_query(
            "MATCH (doc:Documento {hash: $h}) RETURN doc.divergencia_periodo AS div, "
            "COUNT { (:FatoFiscal)-[:EXTRAIDO_DE]->(doc) } AS fatos",
            {"h": h},
        )[0]
    assert (r["div"], r["fatos"]) == (True, 0)
    assert a.situacao == "pendente"


def test_informe_em_revisao_de_outro_membro_nao_deixa_em_duvida(
    settings: Settings, dossie: str
) -> None:
    _registrar(settings, _relatorio("rel-filha", DEPENDENTE, Decimal("30000.00")), dossie)
    h = _registrar(settings, _informe("inf-ruim", TITULAR, rendimento=Decimal("1000.00")),
                   dossie, ocr=0.2)  # fmt: skip
    _processar_e_avaliar(settings, dossie)
    with _driver(settings) as d:  # o documento em nome do titular, como o #142 o deixa
        (r,) = d.execute_query(
            "MATCH (doc:Documento {hash: $h}) RETURN doc.extracao_status AS st, "
            "COUNT { (:FatoFiscal)-[:EXTRAIDO_DE]->(doc) } AS fatos",
            {"h": h},
        )[0]
        assert (r["st"], r["fatos"]) == ("revisao", 0)  # ilegível de verdade, sem fato
        d.execute_query(
            "MATCH (doc:Documento {hash: $h}), (p:PessoaFisica {id_pseudonimo: $p}) "
            "MERGE (doc)-[:EM_NOME_DE]->(p)",
            {"h": h, "p": _pseudo(settings, TITULAR)},
        )

    [a] = _processar_e_avaliar(settings, dossie)

    assert a.situacao == "pendente"


def test_informe_so_com_lucros_da_fonte_e_presenca_e_de_outra_fonte_nao(
    settings: Settings, dossie: str
) -> None:
    _registrar(settings, _relatorio("rel", TITULAR, Decimal("40000.00")), dossie)
    _registrar(settings, _informe("inf-lucros-outra", TITULAR, rendimento=ZERO,
                                  lucros=Decimal("15000.00"), cnpj=OUTRA), dossie)  # fmt: skip

    [controle] = _processar_e_avaliar(settings, dossie)
    assert controle.situacao == "pendente"

    _registrar(settings, _informe("inf-lucros", TITULAR, rendimento=ZERO,
                                  lucros=Decimal("15000.00")), dossie)  # fmt: skip

    assert _processar_e_avaliar(settings, dossie) == []


# ------------------------------------------------------------------- V08


def test_v08_compara_titular_e_dependente_cada_um_com_o_seu_informe(
    settings: Settings, dossie: str
) -> None:
    """Mesma fonte, dois relatórios (IRRF de 10%) e dois informes: o da dependente bate, o do
    titular traz outro IRRF. Só o do titular diverge, pelo valor dele."""
    _registrar(settings, _relatorio("rel-titular", TITULAR, Decimal("120000.00")), dossie)
    _registrar(settings, _relatorio("rel-filha", DEPENDENTE, Decimal("90000.00")), dossie)
    _registrar(settings, _informe("inf-titular", TITULAR, rendimento=Decimal("120000.00"),
                                  irrf=Decimal("11000.00")), dossie)  # fmt: skip
    _registrar(settings, _informe("inf-filha", DEPENDENTE, rendimento=Decimal("90000.00"),
                                  irrf=Decimal("9000.00")), dossie)  # fmt: skip

    [a] = _processar_e_avaliar(settings, dossie, V08())

    assert a.situacao == "divergente"
    [v] = a.valores
    assert (v.campo, v.declarado, v.no_documento) == (
        "irrf", Decimal("12000.00"), Decimal("11000.00"),
    )  # fmt: skip


# ---------------------- princípios do Maestro para a V08 (revisão do Lince no #184)


def _sem_ano(settings: Settings, dossie: str) -> None:
    with _driver(settings) as d:
        d.execute_query("MATCH (x:Dossie {id: $d}) REMOVE x.ano_calendario", {"d": dossie})


@pytest.mark.parametrize("nomes", [("rel-a", "rel-z"), ("rel-z", "rel-a")])
def test_v08_cnpj_fora_cita_so_o_relatorio_do_mesmo_membro(
    settings: Settings, dossie: str, nomes: tuple[str, str]
) -> None:
    """Relatório do titular com a OUTRA; o da dependente só com a FONTE; informe da dependente
    da OUTRA. Diverge para a dependente, citando só o relatório dela (nas duas ordens)."""
    h_titular = _registrar(settings, _relatorio(nomes[0], TITULAR, Decimal("50000.00"),
                                                cnpj=OUTRA), dossie)  # fmt: skip
    h_filha = _registrar(settings, _relatorio(nomes[1], DEPENDENTE, Decimal("30000.00")), dossie)
    h_inf = _registrar(settings, _informe("inf-filha-outra", DEPENDENTE,
                                          rendimento=Decimal("20000.00"), cnpj=OUTRA), dossie)  # fmt: skip

    [a] = _processar_e_avaliar(settings, dossie, V08())

    assert a.situacao == "divergente"
    assert a.valores[0].ref_declarado == f"Documento:{h_filha}"
    assert set(a.documentos) == {f"Documento:{h_filha}", f"Documento:{h_inf}"}
    assert f"Documento:{h_titular}" not in a.documentos_confrontados


@pytest.mark.parametrize("com_ano", [False, True])
def test_v08_sem_ano_no_dossie_nao_cruza_relatorio_e_informe(
    settings: Settings, dossie: str, com_ano: bool
) -> None:
    """Sem ano: relatório de 2025 da FONTE e informe da OUTRA não se cruzam (inconclusivo).
    Controle: os dois no ano do dossiê, e a OUTRA é fonte fora do relatório."""
    _registrar(settings, _relatorio("rel", TITULAR, Decimal("50000.00")), dossie)
    informe = _informe("inf-outra", TITULAR, rendimento=Decimal("20000.00"), cnpj=OUTRA,
                       ano=ANO if com_ano else ANO - 1)  # fmt: skip
    _registrar(settings, informe, dossie)
    if not com_ano:
        _sem_ano(settings, dossie)

    achados = _processar_e_avaliar(settings, dossie, V08())

    if com_ano:
        [a] = achados
        assert (a.situacao, a.valores[0].campo) == ("divergente", "rendimento")
    else:
        assert [(a.situacao, a.motivo) for a in achados] == [("inconclusivo", SEM_ANO)]


@pytest.mark.parametrize("legado", [True, False])
def test_v08_informe_sem_beneficiario_fica_fora_da_soma_de_todos(
    settings: Settings, dossie: str, legado: bool
) -> None:
    """Titular (R$ 5.000, IRRF R$ 500) e dependente (R$ 9.000, IRRF R$ 900) da mesma fonte. Sem o
    BENEFICIARIO no informe do titular (formato anterior ao #172), a soma da dependente não o
    pega: as duas fontes ficam inconclusivas. Controle: com as duas pessoas, nada a apontar."""
    _registrar(settings, _relatorio("rel-titular", TITULAR, Decimal("5000.00")), dossie)
    _registrar(settings, _relatorio("rel-filha", DEPENDENTE, Decimal("9000.00")), dossie)
    h = _registrar(settings, _informe("inf-titular", TITULAR, rendimento=Decimal("5000.00"),
                                      irrf=Decimal("500.00")), dossie)  # fmt: skip
    _registrar(settings, _informe("inf-filha", DEPENDENTE, rendimento=Decimal("9000.00"),
                                  irrf=Decimal("900.00")), dossie)  # fmt: skip
    _processar_e_avaliar(settings, dossie, V08())
    if legado:
        with _driver(settings) as d:
            d.execute_query(
                "MATCH (f:FatoFiscal)-[:EXTRAIDO_DE]->(:Documento {hash: $h}) "
                "MATCH (f)-[b:BENEFICIARIO]->() DELETE b",
                {"h": h},
            )

    achados = _processar_e_avaliar(settings, dossie, V08())

    if not legado:
        assert achados == []
        return
    assert sorted((a.situacao, a.motivo) for a in achados) == [
        ("inconclusivo", SEM_BENEFICIARIO), ("inconclusivo", SEM_BENEFICIARIO),
    ]  # fmt: skip
    for a in achados:
        assert f"Documento:{h}" in a.documentos
        assert all(v.no_documento not in (Decimal("14000.00"), Decimal("1400.00"))
                   for v in a.valores)  # fmt: skip
