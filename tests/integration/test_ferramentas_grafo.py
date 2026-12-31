"""Ferramentas determinísticas e resolvedor de refs contra um Neo4j real.

Grafo sintético mínimo nos dois grafos (Grafo 1 com aprovados, um proposto e um rejeitado;
Grafo 2 com três dossiês fictícios). Todo nó leva `:TesteFerramentas`, e só eles são apagados. O
grafo usa chaves reais (TI-IMOVEL, V02, CT-001) e o rótulo não separa duas execuções no mesmo banco:
o módulo roda no Neo4j exclusivo (`neo4j_exclusivo`; rodada 1 do Lince no PR #296).
"""

import time
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import contextmanager
from decimal import Decimal
from typing import Any, LiteralString

import pytest
from neo4j import AsyncDriver, AsyncGraphDatabase, GraphDatabase, Query, Record, RoutingControl

from irpf_ai.agents.answer.agent import AgenteRespostas
from irpf_ai.agents.answer.ano import CYPHER_ANO_DO_DOSSIE
from irpf_ai.agents.answer.context import Consultas, resolver_refs
from irpf_ai.agents.answer.routes.ferramentas import FERRAMENTAS
from irpf_ai.agents.answer.routes.tools import ResultadoFerramenta
from irpf_ai.agents.contract import AnswerRequest, AnswerResult, DoneEvent, Turn
from irpf_ai.core.config import Settings
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

GRAFO = """
CREATE
  (s11:SecaoDeclaracao:Normativo:TesteFerramentas {numero: 11, nome: 'Bens e direitos',
     em_escopo: true, status: 'aprovado', origem: 'manual'}),
  (s12:SecaoDeclaracao:Normativo:TesteFerramentas {numero: 12, nome: 'Dívidas e ônus reais',
     em_escopo: true, status: 'aprovado', origem: 'manual'}),
  (s14:SecaoDeclaracao:Normativo:TesteFerramentas {numero: 14, nome: 'Atividade rural',
     em_escopo: false, status: 'aprovado', origem: 'manual'}),
  (imovel:TipoItem:Normativo:TesteFerramentas {codigo: 'TI-IMOVEL', nome: 'Imóvel',
     natureza: 'ativo', status: 'aprovado', origem: 'manual'}),
  (part:TipoItem:Normativo:TesteFerramentas {codigo: 'TI-PARTICIPACAO-SOCIETARIA',
     nome: 'Participação societária', natureza: 'ativo', status: 'aprovado', origem: 'manual'}),
  (ext:TipoItem:Normativo:TesteFerramentas {codigo: 'TI-APLICACAO-EXTERIOR',
     nome: 'Aplicação financeira no exterior', natureza: 'ativo', status: 'aprovado',
     origem: 'manual'}),
  (divida:TipoItem:Normativo:TesteFerramentas {codigo: 'TI-DIVIDA-FINANCIAMENTO',
     nome: 'Financiamento ou empréstimo obtido', natureza: 'passivo', status: 'aprovado',
     origem: 'manual'}),
  (:TipoItem:Normativo:TesteFerramentas {codigo: 'TI-CRIPTOATIVO', nome: 'Criptoativo',
     natureza: 'ativo', status: 'proposto', origem: 'llm'}),
  (:TipoItem:Normativo:TesteFerramentas {codigo: 'TI-REJEITADO', nome: 'Tipo rejeitado',
     natureza: 'ativo', status: 'rejeitado', origem: 'llm'}),
  (esc:TipoDocumento:Normativo:TesteFerramentas {codigo: 'TD-ESCRITURA', nome: 'Escritura',
     status: 'aprovado', origem: 'manual'}),
  (mat:TipoDocumento:Normativo:TesteFerramentas {codigo: 'TD-MATRICULA', nome: 'Matrícula',
     status: 'aprovado', origem: 'manual'}),
  (bal:TipoDocumento:Normativo:TesteFerramentas {codigo: 'TD-BALANCO-PARTICIPACAO',
     nome: 'Balanço da participação', status: 'aprovado', origem: 'manual'}),
  (ato:TipoDocumento:Normativo:TesteFerramentas {codigo: 'TD-ATO-SOCIETARIO',
     nome: 'Ato societário', status: 'aprovado', origem: 'manual'}),
  (extr:TipoDocumento:Normativo:TesteFerramentas {codigo: 'TD-EXTRATO-EXTERIOR',
     nome: 'Extrato no exterior', status: 'aprovado', origem: 'manual'}),
  (contr:TipoDocumento:Normativo:TesteFerramentas {codigo: 'TD-CONTRATO-FINANCIAMENTO',
     nome: 'Contrato de financiamento', status: 'aprovado', origem: 'manual'}),
  (exdiv:TipoDocumento:Normativo:TesteFerramentas {codigo: 'TD-EXTRATO-DIVIDA',
     nome: 'Extrato da dívida', status: 'aprovado', origem: 'manual'}),
  (iptu:TipoDocumento:Normativo:TesteFerramentas {codigo: 'TD-IPTU', nome: 'IPTU',
     status: 'proposto', origem: 'llm'}),
  (imovel)-[:EXIGE {grupo: 'G1', status: 'aprovado'}]->(esc),
  (imovel)-[:EXIGE {grupo: 'G1', status: 'aprovado'}]->(mat),
  (imovel)-[:EXIGE {grupo: 'G1', status: 'proposto'}]->(iptu),
  (part)-[:EXIGE {grupo: 'G1', status: 'aprovado'}]->(bal),
  (part)-[:EXIGE {grupo: 'G2', status: 'aprovado',
     condicao: 'houve alteração societária no ano'}]->(ato),
  (ext)-[:EXIGE {grupo: 'G1', status: 'aprovado'}]->(extr),
  (divida)-[:EXIGE {grupo: 'G1', status: 'aprovado'}]->(contr),
  (divida)-[:EXIGE {grupo: 'G2', status: 'aprovado'}]->(exdiv),
  (divida)-[:EXIGE {grupo: 'G3', status: 'rejeitado'}]->(iptu),
  (imovel)-[:DECLARADO_EM {status: 'aprovado'}]->(s11),
  (part)-[:DECLARADO_EM {status: 'aprovado'}]->(s11),
  (divida)-[:DECLARADO_EM {status: 'aprovado'}]->(s12),
  (esc)-[:SUBSIDIA {status: 'aprovado'}]->(s11),
  (contr)-[:SUBSIDIA {status: 'aprovado'}]->(s12),
  (v02:Verificacao:Normativo:TesteFerramentas {codigo: 'V02', tipo: 'completude',
     nome: 'Bens sem documento de atualização', regra: 'Todo bem precisa de documento.',
     status: 'aprovado', origem: 'manual'}),
  (v04:Verificacao:Normativo:TesteFerramentas {codigo: 'V04', tipo: 'completude',
     nome: 'Participações sem suporte', regra: 'Toda participação precisa de balanço.',
     status: 'aprovado', origem: 'manual'}),
  (v02)-[:CONFRONTA {status: 'aprovado'}]->(esc),
  (v04)-[:CONFRONTA {status: 'aprovado'}]->(bal),
  (lei:Fonte:Normativo:TesteFerramentas {id: 'urn:lex:br:federal:lei:1995;9250',
     titulo: 'Lei nº 9.250/1995', autoridade: 1, status: 'aprovado', origem: 'manual'}),
  (cp:Fonte:Normativo:TesteFerramentas {id: 'cp:manual-interno', titulo: 'Manual interno',
     autoridade: 3, status: 'aprovado', origem: 'manual'}),
  (art:Dispositivo:Normativo:TesteFerramentas {id: 'urn:lex:br:federal:lei:1995;9250!art25',
     referencia: 'Art. 25', ano_inicio: 1996, status: 'aprovado', origem: 'manual'}),
  (velho:Dispositivo:Normativo:TesteFerramentas {id: 'urn:teste:revogado',
     referencia: 'Art. revogado', ano_inicio: 1990, ano_fim: 2020, status: 'aprovado',
     origem: 'manual'}),
  (interp:Interpretacao:Normativo:TesteFerramentas {id: 'cp:interp:001',
     referencia: 'Caso interno 1', status: 'proposto', origem: 'llm'}),
  (art)-[:FUNDAMENTA {status: 'aprovado'}]->(v04),
  (velho)-[:FUNDAMENTA {status: 'aprovado'}]->(v04),
  (interp)-[:FUNDAMENTA {status: 'proposto'}]->(v04),
  (art)-[:PERTENCE_A]->(lei),
  (interp)-[:PERTENCE_A]->(cp),

  (d1:Dossie:Contribuinte:TesteFerramentas {id: 'CT-001', exercicio: 2027,
     ano_calendario: 2026, status: 'em_analise'}),
  (d2:Dossie:Contribuinte:TesteFerramentas {id: 'CT-002', exercicio: 2027,
     ano_calendario: 2026, status: 'em_analise'}),
  (d3:Dossie:Contribuinte:TesteFerramentas {id: 'CT-003', exercicio: 2027,
     ano_calendario: 2026, status: 'em_analise'}),
  (d5:Dossie:Contribuinte:TesteFerramentas {id: 'CT-101', exercicio: 2026,
     ano_calendario: 2025, status: 'concluido', documentos_carregados: false}),
  (d6:Dossie:Contribuinte:TesteFerramentas {id: 'CT-102', exercicio: 2026,
     ano_calendario: 2025, status: 'concluido', documentos_carregados: false}),
  (a:PessoaFisica:Contribuinte:TesteFerramentas {id_pseudonimo: 'aaaa', rotulo: 'Ana'}),
  (b:PessoaFisica:Contribuinte:TesteFerramentas {id_pseudonimo: 'bbbb', rotulo: 'Beto'}),
  (c:PessoaFisica:Contribuinte:TesteFerramentas {id_pseudonimo: 'cccc', rotulo: 'Caio'}),
  (e:PessoaFisica:Contribuinte:TesteFerramentas {id_pseudonimo: 'eeee', rotulo: 'Eva'}),
  (g:PessoaFisica:Contribuinte:TesteFerramentas {id_pseudonimo: 'gggg', rotulo: 'Gil'}),
  (h:PessoaFisica:Contribuinte:TesteFerramentas {id_pseudonimo: 'hhhh',
     rotulo: 'CT-102/TITULAR'}),
  (pj:PessoaJuridica:Contribuinte:TesteFerramentas {cnpj: '11222333000181', nome: 'Beta Ltda.'}),
  (a)-[:TITULAR_DE]->(d1), (b)-[:DEPENDENTE_EM]->(d1), (c)-[:TITULAR_DE]->(d2),
  (e)-[:TITULAR_DE]->(d3), (c)-[:PARENTE_DE {grau: 'irmao'}]->(a), (g)-[:TITULAR_DE]->(d5),
  (i1:ItemPatrimonial:Contribuinte:TesteFerramentas {id: 'IT-1', tipo_codigo: 'TI-IMOVEL',
     natureza: 'ativo', identificador: 'Apartamento fictício', pais: 'BR'}),
  (i2:ItemPatrimonial:Contribuinte:TesteFerramentas {id: 'IT-2',
     tipo_codigo: 'TI-PARTICIPACAO-SOCIETARIA', natureza: 'ativo',
     identificador: 'Quotas Beta Ltda.', pais: 'BR'}),
  (i3:ItemPatrimonial:Contribuinte:TesteFerramentas {id: 'IT-3',
     tipo_codigo: 'TI-APLICACAO-EXTERIOR', natureza: 'ativo',
     identificador: 'Conta fictícia nos EUA', pais: 'US'}),
  (i4:ItemPatrimonial:Contribuinte:TesteFerramentas {id: 'IT-4',
     tipo_codigo: 'TI-DIVIDA-FINANCIAMENTO', natureza: 'passivo',
     identificador: 'Financiamento fictício', pais: 'BR'}),
  (i5:ItemPatrimonial:Contribuinte:TesteFerramentas {id: 'IT-5', tipo_codigo: 'TI-IMOVEL',
     natureza: 'ativo', identificador: 'Casa fictícia', pais: 'BR'}),
  (i6:ItemPatrimonial:Contribuinte:TesteFerramentas {id: 'IT-6',
     tipo_codigo: 'TI-APLICACAO-EXTERIOR', natureza: 'ativo',
     identificador: 'Fundo fictício em Cayman', pais: 'KY'}),
  (a)-[:POSSUI {percentual: 100.0}]->(i1), (a)-[:POSSUI {percentual: 50.0}]->(i2),
  (b)-[:POSSUI {percentual: 50.0}]->(i2), (b)-[:POSSUI {percentual: 100.0}]->(i3),
  (a)-[:POSSUI {percentual: 100.0}]->(i4), (c)-[:POSSUI {percentual: 100.0}]->(i5),
  (c)-[:POSSUI {percentual: 100.0}]->(i6), (i2)-[:PARTICIPACAO_EM]->(pj),
  (i2)-[:TEM_SALDO]->(:Saldo:Contribuinte:TesteFerramentas {id: 'SA-2', data: date('2026-12-31'),
     valor: 100000.5, moeda: 'BRL', base: 'custo', fonte_dado: 'declaracao'}),
  (i2)-[:TEM_SALDO]->(:Saldo:Contribuinte:TesteFerramentas {id: 'SA-2b', data: date('2026-12-31'),
     valor: 999999.0, moeda: 'BRL', base: 'contabil', fonte_dado: 'documento'}),
  (i3)-[:TEM_SALDO]->(:Saldo:Contribuinte:TesteFerramentas {id: 'SA-3', data: date('2026-12-31'),
     valor: 50000.25, moeda: 'BRL', base: 'custo', fonte_dado: 'declaracao'}),
  (i3)-[:TEM_SALDO]->(:Saldo:Contribuinte:TesteFerramentas {id: 'SA-3a', data: date('2025-12-31'),
     valor: 40000.0, moeda: 'BRL', base: 'custo', fonte_dado: 'declaracao'}),
  (i5)-[:TEM_SALDO]->(:Saldo:Contribuinte:TesteFerramentas {id: 'SA-5', data: date('2026-12-31'),
     valor: 300000.0, moeda: 'BRL', base: 'custo', fonte_dado: 'declaracao'}),
  (i4)-[:TEM_SALDO]->(:Saldo:Contribuinte:TesteFerramentas {id: 'SA-4', data: date('2026-12-31'),
     valor: 80000.0, moeda: 'BRL', base: 'custo', fonte_dado: 'declaracao'}),
  (i6)-[:TEM_SALDO]->(:Saldo:Contribuinte:TesteFerramentas {id: 'SA-6', data: date('2026-12-31'),
     valor: 1000.0, moeda: 'USD', base: 'custo', fonte_dado: 'declaracao'}),
  (i7:ItemPatrimonial:Contribuinte:TesteFerramentas {id: 'IT-7', tipo_codigo: 'TI-IMOVEL',
     natureza: 'ativo', identificador: 'Sala fictícia', pais: 'BR', grupo_receita: '01',
     codigo_receita: '11'}),
  (g)-[:POSSUI {percentual: 100.0}]->(i7),
  (i7)-[:TEM_SALDO]->(sa7:Saldo:Contribuinte:TesteFerramentas {id: 'SA-7',
     data: date('2025-12-31'), valor: 1000.0, moeda: 'BRL', base: 'custo',
     fonte_dado: 'declaracao'}),
  (i7)-[:TEM_SALDO]->(sa7a:Saldo:Contribuinte:TesteFerramentas {id: 'SA-7a',
     data: date('2024-12-31'), valor: 800.0, moeda: 'BRL', base: 'custo',
     fonte_dado: 'declaracao'}),
  // Declarações entregues (#353): Hugo é dependente no CT-101 e titular do CT-102, com um bem do
  // mesmo ano que só a declaração do CT-102 declara.
  (decl1:Documento:Contribuinte:TesteFerramentas {hash: 'h-declaracao-101',
     tipo_codigo: 'TD-DECLARACAO-ENTREGUE', ano_calendario: 2025, exercicio: 2026}),
  (decl2:Documento:Contribuinte:TesteFerramentas {hash: 'h-declaracao-102',
     tipo_codigo: 'TD-DECLARACAO-ENTREGUE', ano_calendario: 2025, exercicio: 2026}),
  (decl1)-[:INTEGRA]->(d5), (decl2)-[:INTEGRA]->(d6), (decl1)-[:REFERE_SE_A]->(i7),
  (sa7)-[:EXTRAIDO_DE]->(decl1), (sa7a)-[:EXTRAIDO_DE]->(decl1),
  (h)-[:TITULAR_DE]->(d6), (h)-[:DEPENDENTE_EM {codigo_relacao: '21'}]->(d5),
  (i9:ItemPatrimonial:Contribuinte:TesteFerramentas {id: 'IT-9',
     tipo_codigo: 'TI-APLICACAO-EXTERIOR', natureza: 'ativo', identificador: 'Conta fictícia',
     pais: 'US', grupo_receita: '06', codigo_receita: '01'}),
  (h)-[:POSSUI {percentual: 100.0}]->(i9), (decl2)-[:REFERE_SE_A]->(i9),
  (i9)-[:TEM_SALDO]->(sa9:Saldo:Contribuinte:TesteFerramentas {id: 'SA-9',
     data: date('2025-12-31'), valor: 5000.0, moeda: 'BRL', base: 'custo',
     fonte_dado: 'declaracao'}),
  (sa9)-[:EXTRAIDO_DE]->(decl2),
  (d5)-[:CONTEM]->(ff7:FatoFiscal:Contribuinte:TesteFerramentas {id: 'FF-7',
     natureza: 'rendimento_tributavel_pj', valor: 1200.0, imposto: 100.0, secao: 3,
     contraparte_nome: 'Empresa Fictícia Ltda.', fonte_dado: 'declaracao', ano_calendario: 2025}),
  (d5)-[:CONTEM]->(ff8:FatoFiscal:Contribuinte:TesteFerramentas {id: 'FF-8',
     natureza: 'pagamento_dedutivel', codigo: '10', valor: 300.0, secao: 9,
     contraparte_nome: 'Clínica Fictícia', fonte_dado: 'declaracao', ano_calendario: 2025}),
  (ff7)-[:EXTRAIDO_DE]->(decl1), (ff8)-[:EXTRAIDO_DE]->(decl1),
  // Dívida sem país, como a carga grava (#353, revisão): não é do Brasil nem do exterior.
  (i10:ItemPatrimonial:Contribuinte:TesteFerramentas {id: 'IT-10',
     tipo_codigo: 'TI-DIVIDA-FINANCIAMENTO', natureza: 'passivo',
     identificador: 'Dívida fictícia', codigo_receita: '11'}),
  (g)-[:POSSUI {percentual: 100.0}]->(i10), (decl1)-[:REFERE_SE_A]->(i10),
  (i10)-[:TEM_SALDO]->(sa10:Saldo:Contribuinte:TesteFerramentas {id: 'SA-10',
     data: date('2025-12-31'), valor: 345.0, moeda: 'BRL', base: 'custo',
     fonte_dado: 'declaracao'}),
  (i10)-[:TEM_SALDO]->(sa10a:Saldo:Contribuinte:TesteFerramentas {id: 'SA-10a',
     data: date('2024-12-31'), valor: 0.0, moeda: 'BRL', base: 'custo',
     fonte_dado: 'declaracao'}),
  (sa10)-[:EXTRAIDO_DE]->(decl1), (sa10a)-[:EXTRAIDO_DE]->(decl1),
  (doc1:Documento:Contribuinte:TesteFerramentas {hash: 'h-escritura', tipo_codigo: 'TD-ESCRITURA',
     ano_calendario: 2026}),
  (doc4:Documento:Contribuinte:TesteFerramentas {hash: 'h-contrato',
     tipo_codigo: 'TD-CONTRATO-FINANCIAMENTO', ano_calendario: 2026}),
  (doc1)-[:INTEGRA]->(d1), (doc1)-[:REFERE_SE_A]->(i1),
  (doc4)-[:INTEGRA]->(d1), (doc4)-[:REFERE_SE_A]->(i4),
  (f1:FatoFiscal:Contribuinte:TesteFerramentas {id: 'FF-1', natureza: 'rendimento_pj'}),
  (f2:FatoFiscal:Contribuinte:TesteFerramentas {id: 'FF-2', natureza: 'doacao',
     fonte_dado: 'declaracao'}),
  (f4:FatoFiscal:Contribuinte:TesteFerramentas {id: 'FF-4', natureza: 'pagamento_dedutivel',
     fonte_dado: 'documento'}),
  (f3:FatoFiscal:Contribuinte:TesteFerramentas {id: 'FF-3', natureza: 'rendimento_pj'}),
  (d1)-[:CONTEM]->(f1), (d1)-[:CONTEM]->(f2), (d2)-[:CONTEM]->(f3), (d1)-[:CONTEM]->(f4),
  (f1)-[:CONTRAPARTE]->(pj), (f2)-[:CONTRAPARTE]->(c), (f3)-[:CONTRAPARTE]->(pj),
  (f4)-[:CONTRAPARTE]->(c),
  (i2)-[:TEM_MOVIMENTO]->(m1:Movimento:Contribuinte:TesteFerramentas {id: 'MV-1',
     tipo: 'cessao_quotas', data: date('2026-06-30'), valor: 1000.0, moeda: 'BRL'}),
  (m1)-[:CONTRAPARTE]->(b)
"""


@pytest.fixture(scope="module")
def grafo_carregado(neo4j_exclusivo: Neo4jConn) -> Iterator[None]:
    with GraphDatabase.driver(
        neo4j_exclusivo.uri, auth=(neo4j_exclusivo.username, neo4j_exclusivo.password)
    ) as driver:
        driver.execute_query("MATCH (n:TesteFerramentas) DETACH DELETE n")
        driver.execute_query(GRAFO)
        yield
        driver.execute_query("MATCH (n:TesteFerramentas) DETACH DELETE n")


class Leitor:
    """Mesma assinatura do `GraphClient.read` (#4), sobre o driver async."""

    def __init__(self, driver: AsyncDriver) -> None:
        self.driver = driver

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Record]:
        records, _, _ = await self.driver.execute_query(
            Query(cypher, timeout=timeout_s), dict(params or {}), routing_=RoutingControl.READ
        )
        return list(records)


@pytest.fixture
async def leitor(neo4j_exclusivo: Neo4jConn, grafo_carregado: None) -> AsyncIterator[Leitor]:
    driver = AsyncGraphDatabase.driver(
        neo4j_exclusivo.uri, auth=(neo4j_exclusivo.username, neo4j_exclusivo.password)
    )
    yield Leitor(driver)
    await driver.close()


async def rodar(leitor: Leitor, ferramenta: str, **params: Any) -> ResultadoFerramenta:
    return await FERRAMENTAS[ferramenta].rodar(Consultas(leitor, timeout_s=5.0), params)


def textos(resultado: ResultadoFerramenta) -> list[str]:
    return [f.texto for f in resultado.fatos]


async def test_tipos_de_ativo_e_quem_usa(leitor: Leitor) -> None:
    r = await rodar(leitor, "tipos_de_ativo_e_contribuintes", natureza="ativo")

    [consulta] = r.consultas
    por_codigo = {linha["tipo_codigo"]: linha for linha in consulta.linhas}
    assert set(por_codigo) == {
        "TI-IMOVEL", "TI-PARTICIPACAO-SOCIETARIA", "TI-APLICACAO-EXTERIOR", "TI-CRIPTOATIVO"
    }  # fmt: skip
    assert por_codigo["TI-IMOVEL"]["n_itens"] == 2
    assert por_codigo["TI-IMOVEL"]["contribuintes"] == ["CT-001", "CT-002"]
    assert por_codigo["TI-PARTICIPACAO-SOCIETARIA"]["n_itens"] == 1  # dois donos, um item
    assert textos(r)[0] == (
        "A ontologia tem 4 tipos de ativo (1 proposto, ainda não aprovado); 3 aparecem em ao "
        "menos um dossiê."
    )
    assert r.fatos[0].sinalizacoes == ["proposto"]
    assert {linha[1]: linha[3] for linha in r.tabelas[0].linhas}["TI-CRIPTOATIVO"] == "proposto"
    assert "“Imóvel” (TI-IMOVEL): 2 itens em 2 dossiês: CT-001 e CT-002." in textos(r)
    cripto = next(f for f in r.fatos if "TI-CRIPTOATIVO" in f.texto)
    assert cripto.sinalizacoes == ["proposto"]
    assert r.tabelas[0].linhas[0][:2] == [
        "Aplicação financeira no exterior",
        "TI-APLICACAO-EXTERIOR",
    ]


async def test_tipo_sem_status_entra_como_proposto(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn
) -> None:
    with GraphDatabase.driver(
        neo4j_exclusivo.uri, auth=(neo4j_exclusivo.username, neo4j_exclusivo.password)
    ) as driver:
        driver.execute_query(
            "CREATE (:TipoItem:Normativo:TesteFerramentas {codigo: 'TI-SEM-STATUS', "
            "nome: 'Sem status', natureza: 'ativo'})"
        )
        try:
            r = await rodar(leitor, "tipos_de_ativo_e_contribuintes", natureza="ativo")
        finally:
            driver.execute_query(
                "MATCH (n:TipoItem:TesteFerramentas {codigo: 'TI-SEM-STATUS'}) DETACH DELETE n"
            )

    linha = next(x for x in r.consultas[0].linhas if x["tipo_codigo"] == "TI-SEM-STATUS")
    assert linha["status"] == "proposto"
    fato = next(f for f in r.fatos if "TI-SEM-STATUS" in f.texto)
    assert fato.sinalizacoes == ["proposto"]


async def test_ranking_por_ativos_e_passivos_e_volume(leitor: Leitor) -> None:
    r = await rodar(leitor, "ranking_complexidade", criterio="n_ativos_passivos", n=2)

    linhas = r.consultas[0].linhas
    assert [(x["dossie"], x["n_ativos_passivos"]) for x in linhas] == [
        ("CT-001", 4), ("CT-002", 2), ("CT-003", 0)
    ]  # fmt: skip
    ct1 = linhas[0]
    assert ct1["rotulo"] == "Ana"
    assert ct1["volume_patrimonial"] == "150000.75"  # base custo, declaração, 31/12/2026
    assert ct1["jurisdicoes"] == 1  # só o US conta (#47)
    # o fato extraído de documento (FF-4, fonte_dado 'documento') não entra em C3 nem em C6
    assert ct1["naturezas_fatos"] == 2
    assert ct1["operacoes_familiares"] == 2  # doação ao irmão (PARENTE_DE) e cessão ao dependente
    assert linhas[1]["operacoes_familiares"] == 0
    assert textos(r)[1] == "1º: CT-001 (Ana), com 4 ativos e passivos."
    assert len(r.tabelas[0].linhas) == 2

    volume = await rodar(leitor, "ranking_complexidade", criterio="volume_patrimonial")
    assert textos(volume)[1] == "1º: CT-002 (Caio), com volume patrimonial de R$ 300.000,00."

    score = await rodar(leitor, "ranking_complexidade")
    assert score.consultas[0].linhas[0]["dossie"] == "CT-001"
    assert Decimal(str(score.consultas[0].linhas[2]["score"])) == 0


async def test_listar_dossies(leitor: Leitor) -> None:
    """#333: os mesmos dossiês do ranking, com o titular, o ano e o número de itens."""
    r = await rodar(leitor, "listar_dossies")

    linhas = r.consultas[0].linhas
    assert [x["dossie"] for x in linhas] == ["CT-001", "CT-002", "CT-003"]
    assert linhas[0]["rotulo"] == ["Ana"]
    assert all(isinstance(x["itens"], int) for x in linhas)
    assert textos(r)[0] == "Há 3 dossiês em análise."
    assert textos(r)[1].startswith("CT-001 (Ana): ano-calendário ")


async def test_documentos_exigidos_por_termo(leitor: Leitor) -> None:
    r = await rodar(leitor, "documentos_exigidos", tipo_item="imóveis")

    assert textos(r) == [
        "Para “Imóvel” (TI-IMOVEL) basta um destes documentos (grupo G1): Escritura "
        "(TD-ESCRITURA), IPTU (TD-IPTU) e Matrícula (TD-MATRICULA)."
    ]
    assert r.fatos[0].sinalizacoes == ["proposto"]  # IPTU e a relação estão propostos
    assert r.consultas[0].filtros == {"tipo_item": "imóveis"}

    divida = await rodar(leitor, "documentos_exigidos", tipo_item="TI-DIVIDA-FINANCIAMENTO")
    assert len(divida.fatos) == 2  # G3 rejeitado fica de fora

    nada = await rodar(leitor, "documentos_exigidos", tipo_item="barco")
    assert nada.vazio
    assert nada.vazio_motivo == "nenhum tipo de item da ontologia corresponde a “barco”"


async def test_secoes_e_verificacoes(leitor: Leitor) -> None:
    secoes = await rodar(leitor, "secoes_da_declaracao")
    assert textos(secoes)[0].startswith(f"A declaração tem {len(textos(secoes)) - 1} seções")
    assert textos(secoes)[1] == (
        "Seção 11, “Bens e direitos”: subsidiada por 1 tipo de documento; nela se declaram "
        "TI-IMOVEL e TI-PARTICIPACAO-SOCIETARIA."
    )
    assert "(fora do escopo da PoC)" in textos(secoes)[3]

    verificacoes = await rodar(leitor, "verificacoes", tipo="completude")
    assert [x["codigo"] for x in verificacoes.consultas[0].linhas] == ["V02", "V04"]
    assert textos(verificacoes)[0].startswith("Há 2 verificações de completude")
    assert verificacoes.consultas[0].linhas[1]["confronta"] == [
        {"codigo": "TD-BALANCO-PARTICIPACAO", "status": "aprovado"}
    ]


async def test_base_da_verificacao_respeita_vigencia(leitor: Leitor) -> None:
    r = await rodar(leitor, "base_da_verificacao", codigo="v4", ano=2026)

    assert textos(r)[1:] == [
        "Fundamenta V04: Art. 25 (Lei nº 9.250/1995), dispositivo.",
        "Fundamenta V04: Caso interno 1 (Manual interno), interpretação do escritório.",
    ]
    assert r.fatos[2].sinalizacoes == ["proposto"]
    assert "Dispositivo:urn:teste:revogado" not in r.consultas[0].refs_por_linha[0]

    vazia = await rodar(leitor, "base_da_verificacao", codigo="V02", ano=2026)
    assert vazia.vazio  # sem base no ano: abstenção, não fato
    assert vazia.vazio_motivo == (
        "o grafo ainda não liga dispositivos ou interpretações a V02 vigentes no "
        "ano-calendário 2026"
    )


async def test_itens_sem_documento_so_com_exigencias_aprovadas(leitor: Leitor) -> None:
    r = await rodar(leitor, "itens_sem_documento", dossie="ct-001")

    assert r.gera_apontamento is True
    pendencias = [(x["item_id"], x["grupo"]) for x in r.consultas[0].linhas]
    # IT-1 tem escritura; IT-4 tem o contrato (G1) mas não o extrato (G2); o ato societário
    # de IT-2 é condicional e fica fora.
    assert pendencias == [("IT-2", "G1"), ("IT-3", "G1"), ("IT-4", "G2")]
    assert textos(r)[0] == (
        "No dossiê CT-001, o item “Quotas Beta Ltda.” (Participação societária) está sem o "
        "documento exigido: Balanço da participação (TD-BALANCO-PARTICIPACAO)."
    )

    vazio = await rodar(leitor, "itens_sem_documento", dossie="CT-003")
    assert textos(vazio) == [
        "No dossiê CT-003, nenhum item está sem documento de um grupo exigido (0 itens "
        "conferidos; exigências aprovadas e incondicionais)."
    ]
    inexistente = await rodar(leitor, "itens_sem_documento", dossie="CT-999")
    assert inexistente.vazio


async def test_dossie_sem_documentos_carregados_nao_lista_itens(leitor: Leitor) -> None:
    # IT-7 (imóvel sem escritura) seria pendência; a marca do dossiê vale antes (#344).
    r = await rodar(leitor, "itens_sem_documento", dossie="ct-101")

    assert textos(r) == [
        "Os documentos do dossiê CT-101 ainda não foram carregados: a completude (itens sem "
        "documento exigido) só pode ser avaliada depois dessa carga."
    ]
    assert r.consultas[0].refs_por_linha == [["Dossie:CT-101"]]
    verificacoes = await rodar(
        leitor, "itens_sem_documento", dossie="CT-101", pedido="verificacoes"
    )
    assert textos(verificacoes) == [
        "Os documentos do dossiê CT-101 ainda não foram carregados: as verificações de "
        "completude e de consistência só podem rodar depois dessa carga."
    ]
    # Sem a marca (os sintéticos), as verificações do dossiê se abstêm com o motivo.
    com_documentos = await rodar(
        leitor, "itens_sem_documento", dossie="CT-001", pedido="verificacoes"
    )
    assert com_documentos.vazio


async def test_declaracao_entregue_so_traz_o_que_a_declaracao_do_dossie_declara(
    leitor: Leitor,
) -> None:
    r = await rodar(leitor, "declaracao_entregue", dossie="ct-101")

    # IT-9 é de Hugo, dependente no CT-101 com saldo no mesmo ano: o escopo do ADR 0003 o traria.
    assert [x["id"] for x in r.consultas[0].linhas] == ["IT-7"]
    assert textos(r) == [
        "Na declaração entregue do dossiê CT-101, há 1 bem ou direito, com total de R$ 1.000,00 "
        "em 31/12/2025 (R$ 800,00 em 31/12/2024).",
        "No dossiê CT-101, “Sala fictícia” (grupo 01, código 11; no Brasil): R$ 800,00 em "
        "31/12/2024 e R$ 1.000,00 em 31/12/2025.",
    ]
    exterior = await rodar(leitor, "declaracao_entregue", dossie="CT-101", exterior=True)
    assert textos(exterior) == [
        "Na declaração entregue do dossiê CT-101, não há bens e direitos no exterior."
    ]
    rendimentos = await rodar(leitor, "declaracao_entregue", dossie="CT-101", quadro="rendimentos")
    assert textos(rendimentos)[0] == (
        "Na declaração entregue do dossiê CT-101, há 1 rendimento tributável recebido de pessoa "
        "jurídica, com total de R$ 1.200,00 e imposto retido de R$ 100,00."
    )
    pagamentos = await rodar(
        leitor, "declaracao_entregue", dossie="CT-101", quadro="pagamentos", codigo="10"
    )
    assert textos(pagamentos)[1] == (
        "No dossiê CT-101, pagamento de código 10 a “Clínica Fictícia”: R$ 300,00."
    )
    dependentes = await rodar(leitor, "declaracao_entregue", dossie="CT-101", quadro="dependentes")
    assert textos(dependentes)[1] == (
        "No dossiê CT-101, dependente CT-102/TITULAR (código de relação 21)."
    )
    outro = await rodar(leitor, "declaracao_entregue", dossie="CT-102")
    assert [x["id"] for x in outro.consultas[0].linhas] == ["IT-9"]
    # IT-9 não tem o saldo de 2024: esse total não sai, em vez de virar zero.
    assert textos(outro)[0] == (
        "Na declaração entregue do dossiê CT-102, há 1 bem ou direito, com total de R$ 5.000,00 "
        "em 31/12/2025; o total de 31/12/2024 não sai, porque nem todo item tem saldo declarado "
        "nesse ano."
    )
    # Dívida sem país: listada sem lado, e o recorte de exterior se abstém.
    dividas = await rodar(leitor, "declaracao_entregue", dossie="CT-101", quadro="dividas")
    assert textos(dividas)[1] == (
        "No dossiê CT-101, “Dívida fictícia” (código 11): R$ 0,00 em 31/12/2024 e R$ 345,00 em "
        "31/12/2025."
    )
    fora = await rodar(
        leitor, "declaracao_entregue", dossie="CT-101", quadro="dividas", exterior=True
    )
    assert fora.vazio_motivo == (
        "no dossiê CT-101, 1 item do quadro não tem país na declaração entregue: não dá para "
        "separar exterior e Brasil"
    )
    # Os sintéticos não têm declaração entregue: abstenção com motivo.
    sintetico = await rodar(leitor, "declaracao_entregue", dossie="CT-001")
    assert sintetico.vazio_motivo == "o dossiê CT-001 não tem a declaração entregue no Grafo 2"


async def test_resolvedor_traz_status_so_do_grafo_1(leitor: Leitor) -> None:
    itens = await resolver_refs(
        leitor,
        ["TipoItem:TI-CRIPTOATIVO", "Dossie:CT-001", "SecaoDeclaracao:11", "Consulta:1",
         "TipoItem:TI-INEXISTENTE", "Dispositivo:urn:lex:br:federal:lei:1995;9250!art25"],
        timeout_s=5.0,
    )  # fmt: skip

    assert itens["TipoItem:TI-CRIPTOATIVO"].status == "proposto"
    assert itens["TipoItem:TI-CRIPTOATIVO"].origem == "llm"
    assert itens["Dossie:CT-001"].status is None  # `status` do dossiê é de fluxo, não aprovação
    assert itens["Dossie:CT-001"].props == {"id": "CT-001", "exercicio": 2027,
                                            "ano_calendario": 2026}  # fmt: skip
    assert itens["SecaoDeclaracao:11"].props["nome"] == "Bens e direitos"
    assert "Consulta:1" not in itens
    assert "TipoItem:TI-INEXISTENTE" not in itens
    assert itens["Dispositivo:urn:lex:br:federal:lei:1995;9250!art25"].status == "aprovado"


async def test_resolvedor_normativo_sem_status_vira_proposto(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn
) -> None:
    # Criado e apagado aqui, para não mudar a fixture que as ferramentas leem.
    with GraphDatabase.driver(
        neo4j_exclusivo.uri, auth=(neo4j_exclusivo.username, neo4j_exclusivo.password)
    ) as driver:
        driver.execute_query(
            "CREATE (:TipoItem:Normativo:TesteFerramentas {codigo: 'TI-SEM-STATUS', nome: 'X'})"
        )
        try:
            itens = await resolver_refs(
                leitor,
                ["TipoItem:TI-SEM-STATUS", "Dossie:CT-001", "TipoItem:TI-REJEITADO"],
                timeout_s=5.0,
            )
        finally:
            driver.execute_query(
                "MATCH (n:TipoItem:TesteFerramentas {codigo: 'TI-SEM-STATUS'}) DETACH DELETE n"
            )

    assert itens["TipoItem:TI-SEM-STATUS"].status == "proposto"
    assert itens["Dossie:CT-001"].status is None
    assert itens["TipoItem:TI-REJEITADO"].status == "rejeitado"


async def test_toda_citacao_das_ferramentas_resolve_no_grafo(leitor: Leitor) -> None:
    resultados = [
        await rodar(leitor, "tipos_de_ativo_e_contribuintes"),
        await rodar(leitor, "ranking_complexidade"),
        await rodar(leitor, "documentos_exigidos"),
        await rodar(leitor, "secoes_da_declaracao"),
        await rodar(leitor, "verificacoes"),
        await rodar(leitor, "base_da_verificacao", codigo="V04", ano=2026),
        await rodar(leitor, "itens_sem_documento", dossie="CT-001"),
        await rodar(leitor, "listar_dossies"),
    ]
    refs = {
        ref
        for r in resultados
        for ref in [*(x for f in r.fatos for x in f.citacoes),
                    *(x for c in r.consultas for linha in c.refs_por_linha for x in linha)]
        if not ref.startswith("Consulta:")
    }  # fmt: skip

    resolvidos = await resolver_refs(leitor, refs, timeout_s=5.0)

    assert refs - resolvidos.keys() == set()
    assert all(i.status != "rejeitado" for i in resolvidos.values())


@contextmanager
def mutacao(conn: Neo4jConn, aplicar: str, desfazer: str) -> Iterator[None]:
    """Altera a fixture só durante o bloco (os testes rodam em sequência)."""
    with GraphDatabase.driver(conn.uri, auth=(conn.username, conn.password)) as driver:
        driver.execute_query(aplicar)
        try:
            yield
        finally:
            driver.execute_query(desfazer)


ART25 = "urn:lex:br:federal:lei:1995;9250!art25"
LEI = "urn:lex:br:federal:lei:1995;9250"


@pytest.mark.parametrize(
    ("aplicar", "desfazer"),
    [
        (f"MATCH (s:Fonte:TesteFerramentas {{id: '{LEI}'}}) SET s.status = 'rejeitado'",
         f"MATCH (s:Fonte:TesteFerramentas {{id: '{LEI}'}}) SET s.status = 'aprovado'"),
        (f"MATCH (:Dispositivo:TesteFerramentas {{id: '{ART25}'}})-[pa:PERTENCE_A]->(:TesteFerramentas) SET pa.status = 'rejeitado'",
         f"MATCH (:Dispositivo:TesteFerramentas {{id: '{ART25}'}})-[pa:PERTENCE_A]->(:TesteFerramentas) REMOVE pa.status"),
    ],
    ids=["fonte_rejeitada", "pertence_a_rejeitada"],
)  # fmt: skip
async def test_base_nao_cita_fonte_ou_vinculo_rejeitado(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn, aplicar: str, desfazer: str
) -> None:
    with mutacao(neo4j_exclusivo, aplicar, desfazer):
        r = await rodar(leitor, "base_da_verificacao", codigo="V04", ano=2026)

    assert "Fundamenta V04: Art. 25, dispositivo." in textos(r)
    assert all("Lei nº 9.250/1995" not in t for t in textos(r))
    refs = {x for f in r.fatos for x in f.citacoes} | set(r.consultas[0].refs_por_linha[0])
    assert f"Fonte:{LEI}" not in refs


@pytest.mark.parametrize(
    ("aplicar", "desfazer"),
    [
        (f"MATCH (s:Fonte:TesteFerramentas {{id: '{LEI}'}}) SET s.status = 'proposto'",
         f"MATCH (s:Fonte:TesteFerramentas {{id: '{LEI}'}}) SET s.status = 'aprovado'"),
        (f"MATCH (:Dispositivo:TesteFerramentas {{id: '{ART25}'}})-[pa:PERTENCE_A]->(:TesteFerramentas) SET pa.status = 'proposto'",
         f"MATCH (:Dispositivo:TesteFerramentas {{id: '{ART25}'}})-[pa:PERTENCE_A]->(:TesteFerramentas) REMOVE pa.status"),
        ("MATCH (v:Verificacao:TesteFerramentas {codigo: 'V04'}) REMOVE v.status",
         "MATCH (v:Verificacao:TesteFerramentas {codigo: 'V04'}) SET v.status = 'aprovado'"),
    ],
    ids=["fonte_proposta", "pertence_a_proposta", "verificacao_sem_status"],
)  # fmt: skip
async def test_base_sinaliza_fonte_vinculo_e_verificacao_propostos(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn, aplicar: str, desfazer: str
) -> None:
    with mutacao(neo4j_exclusivo, aplicar, desfazer):
        r = await rodar(leitor, "base_da_verificacao", codigo="V04", ano=2026)

    art25 = next(f for f in r.fatos if "Art. 25" in f.texto)
    assert art25.sinalizacoes == ["proposto"]


async def test_exige_sem_status_entre_nos_aprovados_aparece_proposto(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn
) -> None:
    alvo = ("MATCH (:TipoItem:TesteFerramentas {codigo: 'TI-PARTICIPACAO-SOCIETARIA'})"
            "-[e:EXIGE]->(:TipoDocumento:TesteFerramentas {codigo: 'TD-BALANCO-PARTICIPACAO'}) ")  # fmt: skip
    with mutacao(neo4j_exclusivo, alvo + "REMOVE e.status", alvo + "SET e.status = 'aprovado'"):
        r = await rodar(leitor, "documentos_exigidos", tipo_item="participação")

    balanco = next(f for f in r.fatos if "TD-BALANCO-PARTICIPACAO" in f.texto)
    assert balanco.sinalizacoes == ["proposto"]
    linha = next(x for x in r.tabelas[0].linhas if "TD-BALANCO-PARTICIPACAO" in x[2])
    assert linha[4] == "proposto"


@pytest.mark.parametrize(
    ("relacao", "ferramenta", "onde", "codigo"),
    [
        ("(:TipoItem:TesteFerramentas {codigo: 'TI-IMOVEL'})-[r:DECLARADO_EM]->"
         "(:SecaoDeclaracao:TesteFerramentas {numero: 11})",
         "secoes_da_declaracao", "Seção 11", "TI-IMOVEL"),
        ("(:TipoDocumento:TesteFerramentas {codigo: 'TD-ESCRITURA'})-[r:SUBSIDIA]->"
         "(:SecaoDeclaracao:TesteFerramentas {numero: 11})",
         "secoes_da_declaracao", "Seção 11", "TD-ESCRITURA"),
        ("(:Verificacao:TesteFerramentas {codigo: 'V02'})-[r:CONFRONTA]->"
         "(:TipoDocumento:TesteFerramentas {codigo: 'TD-ESCRITURA'})",
         "verificacoes", "V02", "TD-ESCRITURA"),
    ],
    ids=["declarado_em", "subsidia", "confronta"],
)  # fmt: skip
async def test_relacao_proposta_entre_nos_aprovados_e_sinalizada(
    leitor: Leitor,
    neo4j_exclusivo: Neo4jConn,
    relacao: str,
    ferramenta: str,
    onde: str,
    codigo: str,
) -> None:
    with mutacao(neo4j_exclusivo, f"MATCH {relacao} SET r.status = 'proposto'",
                 f"MATCH {relacao} SET r.status = 'aprovado'"):  # fmt: skip
        r = await rodar(leitor, ferramenta)

    fato = next(f for f in r.fatos if f.texto.startswith(onde))
    assert fato.sinalizacoes == ["proposto"]
    linha = next(x for x in r.tabelas[0].linhas if onde.split()[-1] in x[:2])
    assert any(f"{codigo} (proposto)" in celula for celula in linha)


async def test_dossie_completo_tem_linha_de_evidencia_da_contagem(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn
) -> None:
    criar = """
    CREATE (d:Dossie:Contribuinte:TesteFerramentas {id: 'CT-900', ano_calendario: 2026}),
      (p:PessoaFisica:Contribuinte:TesteFerramentas {id_pseudonimo: 'p900'}),
      (i:ItemPatrimonial:Contribuinte:TesteFerramentas {id: 'IT-900', tipo_codigo: 'TI-IMOVEL',
         natureza: 'ativo', identificador: 'Imóvel fictício documentado', pais: 'BR'}),
      (doc:Documento:Contribuinte:TesteFerramentas {hash: 'h-900', tipo_codigo: 'TD-ESCRITURA',
         ano_calendario: 2026}),
      (p)-[:TITULAR_DE]->(d), (p)-[:POSSUI]->(i), (doc)-[:INTEGRA]->(d), (doc)-[:REFERE_SE_A]->(i)
    """
    apagar = ("MATCH (n:TesteFerramentas) WHERE n.id IN ['CT-900', 'IT-900'] "
              "OR n.id_pseudonimo = 'p900' OR n.hash = 'h-900' DETACH DELETE n")  # fmt: skip
    with mutacao(neo4j_exclusivo, criar, apagar):
        completo = await rodar(leitor, "itens_sem_documento", dossie="CT-900")
    vazio = await rodar(leitor, "itens_sem_documento", dossie="CT-003")
    inexistente = await rodar(leitor, "itens_sem_documento", dossie="CT-999")

    assert textos(completo) == [
        "No dossiê CT-900, nenhum item está sem documento de um grupo exigido (1 item "
        "conferido; exigências aprovadas e incondicionais)."
    ]
    [linha] = completo.consultas[0].linhas
    assert (linha["n_itens"], linha["itens"]) == (1, ["IT-900"])
    assert completo.consultas[0].refs_por_linha == [["Dossie:CT-900", "ItemPatrimonial:IT-900"]]
    valor = next(v for v in completo.fatos[0].valores if v.campo == "n_itens")
    assert (valor.linha, valor.valor) == (0, "1")
    assert vazio.consultas[0].linhas[0]["n_itens"] == 0
    assert not vazio.vazio
    assert inexistente.vazio
    assert inexistente.consultas[0].linhas == []


async def test_dossie_sem_prefixo_acha_o_sintetico_mas_prefere_o_id_exato(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn
) -> None:
    criar = (
        "CREATE (:Dossie:Contribuinte:TesteFerramentas {id: 'SINT-CT-950', ano_calendario: 2026}),"
        " (:Dossie:Contribuinte:TesteFerramentas {id: 'SINT-CT-001', ano_calendario: 2026})"
    )
    # Só os dois que o teste criou: o SINT-CT-001 do seed, se houver, fica (#289).
    apagar = ("MATCH (d:Dossie:TesteFerramentas) WHERE d.id IN ['SINT-CT-950', 'SINT-CT-001'] "
              "DETACH DELETE d")  # fmt: skip
    with mutacao(neo4j_exclusivo, criar, apagar):
        sintetico = await rodar(leitor, "itens_sem_documento", dossie="CT-950")
        exato = await rodar(leitor, "itens_sem_documento", dossie="CT-001")

    assert textos(sintetico)[0].startswith("No dossiê SINT-CT-950, nenhum item")
    assert sintetico.consultas[0].refs_por_linha[0][0] == "Dossie:SINT-CT-950"
    assert all("SINT-CT-001" not in t for t in textos(exato))  # o id exato vence


@pytest.mark.parametrize(
    ("pergunta", "trecho"),
    [
        ("Quais tipos de ativo existem e quais contribuintes os usam?",
         "“Imóvel” (TI-IMOVEL): 2 itens em 2 dossiês: CT-001 e CT-002."),
        ("Quais são os 2 contribuintes mais complexos por ativos e passivos?",
         "1º: CT-001 (Ana), com 4 ativos e passivos."),
        ("Quais documentos são exigidos para imóveis?", "basta um destes documentos (grupo G1)"),
        ("O que fundamenta a V4?", "Fundamenta V04: Art. 25 (Lei nº 9.250/1995), dispositivo."),
        ("O que falta no dossiê CT-001?", "está sem o documento exigido"),
        ("Quais as seções da declaração?", "Seção 11, “Bens e direitos”"),
    ],
)  # fmt: skip
async def test_agente_responde_as_perguntas_da_demo_ponta_a_ponta(
    leitor: Leitor, settings: Settings, pergunta: str, trecho: str
) -> None:
    agente = AgenteRespostas(leitor, settings)
    request = AnswerRequest(question=pergunta, request_id="it", deadline=time.monotonic() + 8)

    eventos = [e async for e in agente.answer(request)]

    done = eventos[-1]
    assert isinstance(done, DoneEvent)
    r = AnswerResult.model_validate_json(done.result.model_dump_json())  # relê como a auditoria
    assert not r.abstained, r.answer
    assert trecho in r.answer
    assert r.confidence >= settings.agent_confidence_threshold
    assert all(p.ok for p in r.verification)
    assert r.latency_ms["total"] < 8000


# ------------------------------------------- 2 dossiês por pessoa (decisão do Maestro, ADR 0003)


def _segundo_dossie_da_ana(status: str) -> tuple[str, str]:
    """Ana (titular do CT-001, ano 2026) ganha o CT-009 do ano 2025, com um imóvel de 2025."""
    aplicar = (
        "MATCH (a:PessoaFisica:TesteFerramentas {id_pseudonimo: 'aaaa'}) "
        "CREATE (d9:Dossie:Contribuinte:TesteFerramentas {id: 'CT-009', exercicio: 2026, "
        f"ano_calendario: 2025, status: '{status}'}}), (a)-[:TITULAR_DE]->(d9), "
        "(i9:ItemPatrimonial:Contribuinte:TesteFerramentas {id: 'IT-9', tipo_codigo: 'TI-IMOVEL', "
        "natureza: 'ativo', identificador: 'Terreno fictício', pais: 'BR'}), "
        "(a)-[:POSSUI {percentual: 100.0}]->(i9), "
        "(i9)-[:TEM_SALDO]->(:Saldo:Contribuinte:TesteFerramentas {id: 'SA-9', "
        "data: date('2025-12-31'), valor: 70000.0, moeda: 'BRL', base: 'custo', "
        "fonte_dado: 'declaracao'})"
    )
    desfazer = "MATCH (n:TesteFerramentas) WHERE n.id IN ['CT-009', 'IT-9', 'SA-9'] DETACH DELETE n"
    return aplicar, desfazer


DUAS_VIGENCIAS = (
    "MATCH (v:Verificacao:TesteFerramentas {codigo: 'V04'}) CREATE "
    "(:Dispositivo:Normativo:TesteFerramentas {id: 'urn:teste:ate2025', referencia: 'Art. antigo', "
    "ano_inicio: 1990, ano_fim: 2025, status: 'aprovado'})-[:FUNDAMENTA {status: 'aprovado'}]->(v), "
    "(:Dispositivo:Normativo:TesteFerramentas {id: 'urn:teste:desde2026', referencia: 'Art. novo', "
    "ano_inicio: 2026, status: 'aprovado'})-[:FUNDAMENTA {status: 'aprovado'}]->(v)",
    "MATCH (n:TesteFerramentas) WHERE n.id IN ['urn:teste:ate2025', 'urn:teste:desde2026'] "
    "DETACH DELETE n",
)


@pytest.mark.parametrize(
    ("anterior", "pergunta", "norma", "ano"),
    [
        ("", "O que fundamenta a V4 para o CT-009?", "Art. antigo", "2025, o do dossiê CT-009."),
        ("", "O que fundamenta a V4 para o CT-001?", "Art. novo", "2026, o do dossiê CT-001."),
        ("O que falta no CT-009?", "E o que fundamenta a V4?", "Art. antigo",
         "2025, o do dossiê CT-009."),
        ("O que falta no CT-001?", "E o que fundamenta a V4?", "Art. novo",
         "2026, o do dossiê CT-001."),
        ("O que falta no CT-001?", "E o que fundamenta a V4 na DIRPF 2026?", "Art. antigo",
         "2025 (exercício 2026)."),
        ("", "O que fundamenta a V4 em 2026?", "Art. novo", "2026."),
        ("", "O que fundamenta a V4 no exercício fiscal de 2026?", "Art. antigo",
         "2025 (exercício 2026)."),
        ("", "O que fundamenta a V4 na DIRPF do ano de 2026?", "Art. antigo",
         "2025 (exercício 2026)."),
        ("", "O que fundamenta a V4?", "Art. antigo", "2025, porque a pergunta não diz qual é."),
        ("", "O que falta no CT-009?", None, "2025, o do dossiê CT-009."),
        ("", "O que falta no CT-001 na DIRPF 2027?", None,
         "2026 (exercício 2027), o do dossiê CT-001."),
    ],
)  # fmt: skip
async def test_a_resposta_usa_as_normas_do_ano_e_diz_qual(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn, settings: Settings,
    anterior: str, pergunta: str, norma: str | None, ano: str,
) -> None:  # fmt: skip
    """Aceite da #291: um dossiê de 2025 e outro de 2026, uma norma até 2025 e outra desde 2026."""
    historico = [Turn(role="user", content=anterior)] if anterior else []
    pedido = AnswerRequest(question=pergunta, history=historico, request_id="it",
                           deadline=time.monotonic() + 8)  # fmt: skip
    with (mutacao(neo4j_exclusivo, *_segundo_dossie_da_ana("em_analise")),
          mutacao(neo4j_exclusivo, *DUAS_VIGENCIAS)):  # fmt: skip
        *_, done = [e async for e in AgenteRespostas(leitor, settings).answer(pedido)]

    assert isinstance(done, DoneEvent)
    r = done.result
    assert not r.abstained, r.answer
    assert all(p.ok for p in r.verification)
    assert r.claims[-1].texto == f"Considerei o ano-calendário {ano}"
    citadas = {n for n in ("Art. antigo", "Art. novo") if n in r.answer}
    assert citadas == ({norma} if norma else set())


@pytest.mark.parametrize(
    ("dossies", "resposta"),
    [
        # Dois dossiês com o mesmo número: um de cada vez (Coruja no #308).
        ({"CT-951": 2026, "SINT-CT-951": 2025}, None),
        # Um só, com o nome curto e com o inteiro.
        ({"SINT-CT-951": 2025}, "2025, o do dossiê SINT-CT-951."),
        # O nome inteiro não é de ninguém: não dá para saber se é o mesmo.
        ({"CT-951": 2026}, None),
    ],
)
@pytest.mark.parametrize("nomes", ["o CT-951 e o SINT-CT-951", "o SINT-CT-951 e o CT-951"])
@pytest.mark.parametrize("pedido", ["O que fundamenta a V4 para {}?", "O que falta para {}?"])
async def test_o_dossie_dito_com_e_sem_o_prefixo(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn, settings: Settings,
    pedido: str, nomes: str, dossies: dict[str, int], resposta: str | None,
) -> None:  # fmt: skip
    criar = "CREATE " + ", ".join(
        f"(:Dossie:Contribuinte:TesteFerramentas {{id: '{id_}', ano_calendario: {ano}}})"
        for id_, ano in dossies.items()
    )
    apagar = f"MATCH (d:Dossie:TesteFerramentas) WHERE d.id IN {list(dossies)} DETACH DELETE d"
    request = AnswerRequest(question=pedido.format(nomes), request_id="it",
                            deadline=time.monotonic() + 8)  # fmt: skip
    with (mutacao(neo4j_exclusivo, criar, apagar),
          mutacao(neo4j_exclusivo, *DUAS_VIGENCIAS)):  # fmt: skip
        *_, done = [e async for e in AgenteRespostas(leitor, settings).answer(request)]

    assert isinstance(done, DoneEvent)
    r = done.result
    assert r.abstained is (resposta is None), r.answer
    if resposta is None:
        assert r.answer.endswith("a pergunta cita mais de um dossiê: CT-951 e SINT-CT-951; "
                                 "pergunte sobre um de cada vez.")  # fmt: skip
        # As duas leituras que impediram a resposta ficam na auditoria.
        assert {q.params["dossie"] for q in r.queries} == {"CT-951", "SINT-CT-951"}
    else:
        assert r.claims[-1].texto == f"Considerei o ano-calendário {resposta}"
        assert "Art. novo" not in r.answer


def _v15_desde_2026(*normas: tuple[str, str]) -> tuple[str, str]:
    """A V15 só vale desde 2026. De cada norma, as propriedades e o status da ligação."""
    ligadas = "".join(
        f", (:Dispositivo:Normativo:TesteFerramentas {{id: 'urn:teste:v15:{i}', "
        f"referencia: 'Norma {i}', {props}}})-[:FUNDAMENTA {{status: '{ligacao}'}}]->(v)"
        for i, (props, ligacao) in enumerate(normas)
    )
    return (
        "CREATE (v:Verificacao:Normativo:TesteFerramentas {codigo: 'V15', tipo: 'consistencia', "
        f"nome: 'Regra nova', regra: 'A regra.', ano_inicio: 2026, status: 'aprovado'}}){ligadas}",
        "MATCH (n:TesteFerramentas) WHERE n.codigo = 'V15' OR n.id STARTS WITH 'urn:teste:v15:' "
        "DETACH DELETE n",
    )


@pytest.mark.parametrize(
    ("normas", "usado", "citadas"),
    [
        ([("ano_inicio: 2026, status: 'aprovado'", "proposto"),
          ("ano_inicio: 2026, status: 'aprovado'", "rejeitado")],
         "2026, o primeiro em que ela vale.", {"Norma 0"}),
        ([("ano_inicio: 2026, status: 'rejeitado'", "aprovado"),
          ("ano_inicio: 2026, status: 'aprovado'", "rejeitado"),
          ("ano_inicio: 2027, status: 'proposto'", "aprovado"),
          ("ano_inicio: 2028, status: 'aprovado'", "aprovado")],
         "2027, o próximo em que ela tem base.", {"Norma 2"}),
        ([("status: 'aprovado'", "aprovado"), ("ano_fim: 2025, status: 'aprovado'", "aprovado")],
         "2026, o primeiro em que ela vale.", {"Norma 0"}),
        # Nenhuma vale em ano nenhum: retirada, rejeitada, ou acabou antes de a regra valer.
        ([("ano_inicio: 2026, ano_fim: 0, status: 'aprovado'", "aprovado"),
          ("ano_inicio: 2026, status: 'rejeitado'", "aprovado"),
          ("ano_fim: 2025, status: 'aprovado'", "aprovado")], None, set()),
    ],
)  # fmt: skip
async def test_a_regra_que_so_vale_depois_e_respondida_pelo_ano_em_que_tem_base(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn, settings: Settings,
    normas: list[tuple[str, str]], usado: str | None, citadas: set[str],
) -> None:  # fmt: skip
    pedido = AnswerRequest(question="O que fundamenta a V15?", request_id="it",
                           deadline=time.monotonic() + 8)  # fmt: skip
    with mutacao(neo4j_exclusivo, *_v15_desde_2026(*normas)):
        *_, done = [e async for e in AgenteRespostas(leitor, settings).answer(pedido)]

    assert isinstance(done, DoneEvent)
    r = done.result
    porque = "V15 vale a partir do ano-calendário 2026 e não se aplica a 2025."
    assert r.abstained is (usado is None), r.answer
    if usado is None:
        padrao = "Considerei o ano-calendário 2025, porque a pergunta não diz qual é."
        assert r.answer.endswith(f"Motivo: a {porque} {padrao}")
        return
    assert all(p.ok for p in r.verification)
    assert r.claims[0].texto == f"A {porque} Considerei o ano-calendário {usado}"
    assert {f"Norma {i}" for i in range(len(normas)) if f"Norma {i}" in r.answer} == citadas
    # A fonte da frase mostra a vigência.
    assert next(c for c in r.citations if c.ref == "Verificacao:V15").props["ano_inicio"] == 2026


UM_DE_CADA_VEZ = "a pergunta cita mais de um ano: "
DIVERGE = "o dossiê CT-001 é do ano-calendário 2026, e a pergunta "
SEM_O_OUTRO = "; para usar o ano do dossiê, pergunte sem o outro."
NAO_DEU = "não deu para saber de qual ano-calendário é a pergunta; "


@pytest.mark.parametrize(
    ("pergunta", "diz"),
    [
        # As do Coruja no #308, com o CT-001 de 2026 e a V15 desde 2026.
        ("O que fundamenta a V15 no ano de 2025 para o dossiê CT-001?",
         f"{DIVERGE}é sobre o ano-calendário 2025."),
        ("O que fundamenta a V15 no ano de 2025 para o dossiê CT-001, por gentileza?",
         f"{DIVERGE}é sobre o ano-calendário 2025."),
        ("O que fundamenta a V15 no ano de 2025 para o dossiê CT-001, é urgente?",
         f"{DIVERGE}fala em 2025{SEM_O_OUTRO}"),
        ("O que fundamenta a V15 para o CT-001 em 2024 e 2025?", f"{UM_DE_CADA_VEZ}2024 e 2025;"),
        ("O que fundamenta a V15 para o CT-001 em 2024 e em 2025?",
         f"{UM_DE_CADA_VEZ}ano-calendário 2024 e ano-calendário 2025;"),
        ("O que fundamenta a V15 para o CT-001 nos exercícios 2027 e 28?", NAO_DEU),
        ("Nos exercícios 2027 e 28, o que falta no CT-001?", NAO_DEU),
        ("O que fundamenta a V15 para o CT-001 antes do exercício 2027?", NAO_DEU),
        ("Antes do exercício 2027, o que falta no CT-001?", NAO_DEU),
        ("O que falta no CT-001 em 2025?", f"{DIVERGE}é sobre o ano-calendário 2025."),
        ("O que falta no CT-001/2025?", f"{DIVERGE}é sobre o ano-calendário 2025."),
        ("O que fundamenta a V15 para o CT-001/2025?", f"{DIVERGE}é sobre o ano-calendário 2025."),
        # O ano da renda recebida é o ano-calendário (#360), e o dossiê é de outro.
        ("O que falta no CT-001, que recebeu lucros em 2025?",
         f"{DIVERGE}é sobre o ano-calendário 2025."),
        # E o controle: a data em que o bem mudou de dono não é o ano da pergunta.
        ("O que fundamenta a V15 para o CT-001, que vendeu a casa em 2025?", None),
        ("O que falta no CT-001, que vendeu a casa em 2025?", None),
    ],
)  # fmt: skip
async def test_o_ano_escrito_vence_o_do_dossie(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn, settings: Settings, pergunta: str, diz: str | None
) -> None:
    pedido = AnswerRequest(question=pergunta, request_id="it", deadline=time.monotonic() + 8)
    norma = ("ano_inicio: 2026, status: 'aprovado'", "aprovado")
    with mutacao(neo4j_exclusivo, *_v15_desde_2026(norma)):
        *_, done = [e async for e in AgenteRespostas(leitor, settings).answer(pedido)]

    assert isinstance(done, DoneEvent)
    r = done.result
    assert r.abstained is (diz is not None), r.answer
    if diz is not None:
        assert f" Motivo: {diz}" in r.answer
        assert r.claims == []
        return
    assert ("Norma 0" in r.answer) is ("V15" in pergunta)
    assert r.claims[-1].texto == (
        "Considerei o ano-calendário 2026, o do dossiê CT-001, e não o da data que a pergunta cita."
    )


async def test_o_ano_e_o_do_dossie_de_id_exato(leitor: Leitor, neo4j_exclusivo: Neo4jConn) -> None:
    """Sem ele, vale o sintético de mesmo número. A ordem em que os dois foram criados não importa."""
    dossies = {"SINT-CT-951": 2024, "CT-951": 2026, "CT-952": 2026, "SINT-CT-952": 2024,
               "SINT-CT-953": 2025}  # fmt: skip
    criar = "CREATE " + ", ".join(
        f"(:Dossie:Contribuinte:TesteFerramentas {{id: '{id_}', ano_calendario: {ano}}})"
        for id_, ano in dossies.items()
    )
    apagar = f"MATCH (d:Dossie:TesteFerramentas) WHERE d.id IN {list(dossies)} DETACH DELETE d"
    with mutacao(neo4j_exclusivo, criar, apagar):
        anos = [
            [r["ano_calendario"] for r in await leitor.read(CYPHER_ANO_DO_DOSSIE, {"dossie": id_})]
            for id_ in ("CT-951", "CT-952", "CT-953")
        ]
    assert anos == [[2026], [2026], [2025]]


async def test_dois_dossies_da_mesma_pessoa_nao_se_misturam(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn
) -> None:
    """O item é da pessoa, mas pertence ao dossiê do ano dele: CT-001 não herda o IT-9."""
    with mutacao(neo4j_exclusivo, *_segundo_dossie_da_ana("em_analise")):
        ct1 = await rodar(leitor, "itens_sem_documento", dossie="CT-001")
        ct9 = await rodar(leitor, "itens_sem_documento", dossie="CT-009")
        tipos = await rodar(leitor, "tipos_de_ativo_e_contribuintes", natureza="ativo")
        ranking = await rodar(leitor, "ranking_complexidade", criterio="n_ativos_passivos")

    assert [x["item_id"] for x in ct1.consultas[0].linhas] == ["IT-2", "IT-3", "IT-4"]
    assert [(x["item_id"], x["grupo"]) for x in ct9.consultas[0].linhas] == [("IT-9", "G1")]
    imovel = next(x for x in tipos.consultas[0].linhas if x["tipo_codigo"] == "TI-IMOVEL")
    assert imovel["n_itens"] == 3
    assert imovel["contribuintes"] == ["CT-001", "CT-002", "CT-009"]
    por_dossie = {x["dossie"]: x["n_ativos_passivos"] for x in ranking.consultas[0].linhas}
    assert por_dossie["CT-001"] == 4  # sem o IT-9, que é de 2025
    assert por_dossie["CT-009"] == 1


async def test_dossie_fora_de_analise_nao_entra_em_contagem_nem_ranking(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn
) -> None:
    """Contagens e ranking só contam dossiês em análise; a pergunta direta continua valendo."""
    with mutacao(neo4j_exclusivo, *_segundo_dossie_da_ana("referencia")):
        tipos = await rodar(leitor, "tipos_de_ativo_e_contribuintes", natureza="ativo")
        ranking = await rodar(leitor, "ranking_complexidade", criterio="n_ativos_passivos")
        direto = await rodar(leitor, "itens_sem_documento", dossie="CT-009")

    imovel = next(x for x in tipos.consultas[0].linhas if x["tipo_codigo"] == "TI-IMOVEL")
    assert imovel["n_itens"] == 2
    assert imovel["contribuintes"] == ["CT-001", "CT-002"]
    assert "CT-009" not in {x["dossie"] for x in ranking.consultas[0].linhas}
    assert [x["item_id"] for x in direto.consultas[0].linhas] == ["IT-9"]


def _movimento_familiar_de_2025() -> tuple[str, str]:
    """Cessão de quotas do IT-2 (de Ana e Beto) ao irmão Caio, em 2025."""
    aplicar = (
        "MATCH (i2:ItemPatrimonial:TesteFerramentas {id: 'IT-2'}), "
        "(c:PessoaFisica:TesteFerramentas {id_pseudonimo: 'cccc'}) "
        "CREATE (i2)-[:TEM_MOVIMENTO]->(m:Movimento:Contribuinte:TesteFerramentas {id: 'MV-25', "
        "tipo: 'cessao_quotas', data: date('2025-05-01'), valor: 500.0, moeda: 'BRL'}), "
        "(m)-[:CONTRAPARTE]->(c)"
    )
    return aplicar, "MATCH (m:TesteFerramentas {id: 'MV-25'}) DETACH DELETE m"


def _ops(ranking: ResultadoFerramenta) -> dict[str, int]:
    return {x["dossie"]: x["operacoes_familiares"] for x in ranking.consultas[0].linhas}


def _refs_da_linha(ranking: ResultadoFerramenta, dossie: str) -> set[str]:
    tabela = ranking.tabelas[0]
    [refs] = [r for linha, r in zip(tabela.linhas, tabela.citacoes_por_linha, strict=True)
              if dossie in linha]  # fmt: skip
    return set(refs)


@pytest.mark.parametrize("status", ["em_analise", "referencia"])
async def test_movimento_conta_so_no_ano_do_dossie(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn, status: str
) -> None:
    """Revisão do Coruja (#83): o mesmo item com movimentos em 2025 e 2026 não soma os anos."""
    with mutacao(neo4j_exclusivo, *_segundo_dossie_da_ana(status)), \
            mutacao(neo4j_exclusivo, *_movimento_familiar_de_2025()):  # fmt: skip
        ranking = await rodar(leitor, "ranking_complexidade", criterio="operacoes_familiares")

    ops = _ops(ranking)
    assert ops["CT-001"] == 2  # doação ao irmão e cessão de 2026 ao dependente; não a de 2025
    refs = _refs_da_linha(ranking, "CT-001")
    assert "Movimento:MV-1" in refs
    assert "Movimento:MV-25" not in refs
    if status == "em_analise":
        assert ops["CT-009"] == 1  # só a cessão de 2025
        assert "Movimento:MV-25" in _refs_da_linha(ranking, "CT-009")
    else:
        assert "CT-009" not in ops


@pytest.mark.parametrize(
    ("status", "conta"),
    [("aberto", True), ("em_analise", True), ("concluido", False), ("arquivado", False),
     (None, True)],  # sem status: conta só na transição (TODO #87)
)  # fmt: skip
async def test_status_que_entram_no_ranking(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn, status: str | None, conta: bool
) -> None:
    valor = "REMOVE d.status" if status is None else f"SET d.status = '{status}'"
    aplicar = f"MATCH (d:Dossie:TesteFerramentas {{id: 'CT-003'}}) {valor}"
    desfazer = "MATCH (d:Dossie:TesteFerramentas {id: 'CT-003'}) SET d.status = 'em_analise'"
    with mutacao(neo4j_exclusivo, aplicar, desfazer):
        ranking = await rodar(leitor, "ranking_complexidade", criterio="n_ativos_passivos")

    assert ("CT-003" in {x["dossie"] for x in ranking.consultas[0].linhas}) is conta


# Três sintéticos ao lado dos reais simulados (CT-001 a CT-003): pela marca e pelo prefixo, cada um
# com um imóvel grande, que passaria à frente no ranking se entrasse (#364).
SINTETICOS = {"SINT-CT-960": "sintetico: true, ", "SINT-CT-961": "", "CT-962": "sintetico: true, "}
CRIAR_SINTETICOS = "CREATE " + ", ".join(
    f"(:Dossie:Contribuinte:TesteFerramentas {{id: '{id_}', {marca}ano_calendario: 2026, "
    f"status: 'aberto'}})<-[:TITULAR_DE]-(:PessoaFisica:Contribuinte:TesteFerramentas "
    f"{{id_pseudonimo: 'sint-{n}', rotulo: 'Sintética {n}'}})-[:POSSUI {{percentual: 100}}]->"
    f"(:ItemPatrimonial:TesteFerramentas {{id: 'IT-SINT-{n}', tipo_codigo: 'TI-IMOVEL', "
    f"natureza: 'ativo', pais: 'BR'}})-[:TEM_SALDO]->(:Saldo:TesteFerramentas {{id: 'SA-SINT-{n}', "
    f"data: date('2026-12-31'), valor: 9000000.0, base: 'custo', fonte_dado: 'declaracao', "
    f"moeda: 'BRL'}})"
    for n, (id_, marca) in enumerate(SINTETICOS.items())
)
APAGAR_SINTETICOS = (
    "MATCH (n:TesteFerramentas) WHERE n.id IN $ids OR n.id STARTS WITH 'IT-SINT-' "
    "OR n.id STARTS WITH 'SA-SINT-' OR n.id_pseudonimo STARTS WITH 'sint-' DETACH DELETE n"
).replace("$ids", str(list(SINTETICOS)))
REAIS = ["CT-001", "CT-002", "CT-003"]


async def test_agregados_deixam_os_sinteticos_de_fora_por_padrao(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn
) -> None:
    with mutacao(neo4j_exclusivo, CRIAR_SINTETICOS, APAGAR_SINTETICOS):
        ranking = await rodar(leitor, "ranking_complexidade", criterio="volume_patrimonial")
        lista = await rodar(leitor, "listar_dossies")
        tipos = await rodar(leitor, "tipos_de_ativo_e_contribuintes", natureza="ativo")

    assert [x["dossie"] for x in ranking.consultas[0].linhas] == ["CT-002", "CT-001", "CT-003"]
    assert [x["dossie"] for x in lista.consultas[0].linhas] == REAIS
    imovel = next(x for x in tipos.consultas[0].linhas if x["tipo_codigo"] == "TI-IMOVEL")
    assert not set(SINTETICOS) & set(imovel["contribuintes"])
    for r in (ranking, lista, tipos):
        assert r.fatos[-1].texto == (
            "Considerei só os dossiês reais: os sintéticos (SINT), de demonstração, ficaram de "
            "fora; para incluí-los, peça os sintéticos."
        )
    assert textos(lista)[0] == "Há 3 dossiês reais em análise."


@pytest.mark.parametrize(
    ("amostra", "dossies"), [("sinteticos", sorted(SINTETICOS)), ("todos", [*REAIS, *SINTETICOS])]
)
async def test_agregados_com_os_sinteticos_quando_pedidos(
    leitor: Leitor, neo4j_exclusivo: Neo4jConn, amostra: str, dossies: list[str]
) -> None:
    with mutacao(neo4j_exclusivo, CRIAR_SINTETICOS, APAGAR_SINTETICOS):
        lista = await rodar(leitor, "listar_dossies", amostra=amostra)
        ranking = await rodar(leitor, "ranking_complexidade", criterio="volume_patrimonial",
                              amostra=amostra)  # fmt: skip

    assert sorted(x["dossie"] for x in lista.consultas[0].linhas) == sorted(dossies)
    assert ranking.consultas[0].linhas[0]["dossie"] in SINTETICOS  # o imóvel grande passa à frente
    assert ranking.consultas[0].filtros["amostra"] == amostra
