"""Classificador primário v0 (#92): camada 1 determinística, seções e abstenção."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from irpf_ai.agents.classificador import regras, taxonomia
from irpf_ai.agents.classificador.classificador import (
    AMBIGUO,
    SEM_REGRA,
    SEM_SECAO,
    Classificador,
)
from irpf_ai.agents.classificador.modelos import DocumentoParaClassificar, Taxonomia
from irpf_ai.agents.classificador.secoes import CODIGOS_GCAP_RV, CODIGOS_IMPOSTO_PAGO
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed

SEED = carregar_seed(DIR_PADRAO)
# Pastas inventadas para o teste: a estrutura real fica só no seed privado.
PASTAS = {t.codigo: f"P-{i:02d}" for i, t in enumerate(SEED.tipos_documento, start=1)}
TOKEN = "<cpf:" + "a1" * 32 + ">"

INFORME_PJ = (
    "Ministério da Fazenda\n"
    "Comprovante de Rendimentos Pagos e de\n"
    "Imposto sobre a Renda Retido na Fonte\n"
    "Ano-calendário de 2025\n"
    f"2. Pessoa física beneficiária: {TOKEN} Fulana Sintética\n"
)
DARF = "Receita Federal\nDARF\nDocumento de Arrecadação de Receitas Federais\n04 Código 0190\n"


def _tax() -> Taxonomia:
    return taxonomia.de_seed(SEED, PASTAS)


def _doc(*paginas: str, **kw: Any) -> DocumentoParaClassificar:
    return DocumentoParaClassificar(id="doc-1", paginas=paginas, **kw)


def _classificar(*paginas: str, **kw: Any) -> Any:
    return Classificador(_tax()).classificar(_doc(*paginas, **kw))


# ---------------------------------------------------------------- tipo pelo título


def test_titulo_quebrado_em_duas_linhas_reconhece_o_informe_pj() -> None:
    c = _classificar(INFORME_PJ)
    assert c.proposta
    assert c.status == "proposto"
    assert c.tipo_codigo == "TD-INFORME-RENDIMENTOS-PJ"
    assert c.camada == "regra_titulo"
    assert c.secoes == (3, 5, 6, 8)  # SUBSIDIA inteiro: sem extração, sem refino
    assert c.pasta == PASTAS["TD-INFORME-RENDIMENTOS-PJ"]
    assert c.evidencias[0].pagina == 1
    assert c.evidencias[0].linha == 2
    assert c.fontes == (
        "TipoDocumento:TD-INFORME-RENDIMENTOS-PJ",
        "SecaoDeclaracao:3",
        "SecaoDeclaracao:5",
        "SecaoDeclaracao:6",
        "SecaoDeclaracao:8",
    )


def test_caixa_acento_e_pontuacao_nao_importam() -> None:
    c = _classificar("NOTA DE CORRETAGEM nº 123\nPregão 10/05/2025")
    assert c.tipo_codigo == "TD-NOTA-CORRETAGEM"
    c = _classificar("demonstrativo de apuração do carnê-leão\njaneiro")
    assert c.tipo_codigo == "TD-COMPROVANTE-CARNE-LEAO"


def test_titulo_na_segunda_pagina_depois_da_capa() -> None:
    c = _classificar("Banco Sintético S.A.\nDocumento confidencial", "Extrato de conta corrente\n")
    assert c.tipo_codigo == "TD-EXTRATO-BANCARIO"
    assert (c.evidencias[0].pagina, c.evidencias[0].linha) == (2, 1)


def test_exclusao_retira_o_tipo_generico() -> None:
    c = _classificar("Extrato do financiamento\nSaldo devedor em 31/12/2025")
    assert c.tipo_codigo == "TD-EXTRATO-DIVIDA"
    c = _classificar("Relação de DARFs pagos\nDocumento de Arrecadação de Receitas Federais")
    assert c.tipo_codigo == "TD-RELACAO-DARFS"


def test_previdencia_no_nome_da_fonte_pagadora_nao_vira_ambiguidade() -> None:
    c = _classificar(INFORME_PJ + "Nome empresarial: Sintética Previdência Complementar S.A.\n")
    assert c.tipo_codigo == "TD-INFORME-RENDIMENTOS-PJ"


@pytest.mark.parametrize(
    ("titulo", "esperado"),
    [
        ("Consulta de pagamentos - e-CAC", "TD-RELACAO-DARFS"),
        ("Relação de DARFs pagos no ano", "TD-RELACAO-DARFS"),
        ("Receita Federal\nExtrato de arrecadações do contribuinte", "TD-RELACAO-DARFS"),
        ("Extrato de conta corrente", "TD-EXTRATO-BANCARIO"),
        ("Extrato de conta de empréstimo", "TD-EXTRATO-DIVIDA"),
        ("Relação de pagamentos de mensalidades escolares", "TD-RECIBO-DESPESA-DEDUTIVEL"),
        ("Extrato de pagamentos de benefício do INSS", None),
        # "mensalidade" sozinha não é despesa dedutível (rodada 2 do Coruja)
        ("Demonstrativo de pagamentos de mensalidades da academia", None),
        ("Demonstrativo de pagamentos de mensalidades do clube", None),
        ("Recibo de mensalidade da academia", None),
        ("Nota fiscal de mensalidade do clube", None),
        (
            "Demonstrativo de pagamentos de mensalidades do plano de saúde",
            "TD-INFORME-PLANO-SAUDE",
        ),
        ("Recibo de mensalidade escolar", "TD-RECIBO-DESPESA-DEDUTIVEL"),
        # rodada 1 do Coruja no #129: genéricos exigem contexto fiscal, médico ou bancário
        (
            "Consulta de comprovantes de pagamento\nBanco Sintético | PIX e boletos de condomínio",
            None,
        ),
        ("Consulta de comprovantes de pagamento - e-CAC", "TD-RELACAO-DARFS"),
        ("Receita Federal\nConsulta comprovante de pagamento", "TD-RELACAO-DARFS"),
        ("Plano familiar de telefonia móvel", None),
        ("Plano empresarial de internet e telefonia", None),
        ("Plano familiar de assistência à saúde", "TD-INFORME-PLANO-SAUDE"),
        ("Informe anual de pagamentos - plano individual/familiar", "TD-INFORME-PLANO-SAUDE"),
        ("Internet Banking - extrato para simples conferência", "TD-EXTRATO-BANCARIO"),
        # e os outros genéricos de uma frase só, pelo mesmo princípio
        ("Comprovante de PIX\nInstituição de pagamento: Banco Sintético", None),
        ("Instituição de pagamento sintética - extrato do aplicativo", "TD-EXTRATO-BANCARIO"),
        ("Plano de benefícios do clube sintético", None),
        ("Plano de benefícios de contribuição definida", "TD-INFORME-PREVIDENCIA"),
        ("Confirmação de dados de entrega do pedido", None),
        ("Confirmação de dados para o IR 2026", "TD-CONFIRMACAO-CADASTRAL"),
        ("Ingresso CCB - Centro Cultural Sintético", None),
        ("CCB - crédito pessoal", "TD-CONTRATO-FINANCIAMENTO"),
        ("Cooperativa Agroindustrial Sintética\nBoletim informativo", None),
        ("Operadora sintética - Registro ANS 123456", "TD-INFORME-PLANO-SAUDE"),
        ("Extrato mensal de pagamentos de benefício do INSS", None),
        ("Extrato mensal de pagamentos de benefício do INSS\nBanco pagador: Banco Sintético", None),
        ("Extrato mensal da conta corrente", "TD-EXTRATO-BANCARIO"),
        (
            "Banco Sintético S.A.\nExtrato consolidado - conta corrente e poupança",
            "TD-EXTRATO-BANCARIO",
        ),
    ],
)
def test_pagamentos_e_contas_genericos_exigem_contexto(titulo: str, esperado: str | None) -> None:
    c = _classificar(titulo + "\nPeríodo 2025")
    assert c.tipo_codigo == esperado


def test_darf_individual_com_termo_de_relacao_generico_continua_darf() -> None:
    c = _classificar("Documento de Arrecadação de Receitas Federais\nRelação de pagamentos de 2025")
    assert c.tipo_codigo == "TD-DARF"


def test_mais_de_um_tipo_no_titulo_e_abstencao_com_candidatos() -> None:
    c = _classificar("Escritura pública de doação\nImóvel sintético")
    assert not c.proposta
    assert c.abstencao == AMBIGUO
    assert c.tipo_codigo is None
    assert c.secoes == ()
    assert c.pasta is None
    assert c.candidatos == ("TD-ESCRITURA", "TD-INSTRUMENTO-DOACAO")
    assert c.fontes == ("TipoDocumento:TD-ESCRITURA", "TipoDocumento:TD-INSTRUMENTO-DOACAO")


def test_sem_titulo_conhecido_e_abstencao() -> None:
    c = _classificar("Prezado cliente,\nsegue o documento solicitado.")
    assert c.abstencao == SEM_REGRA
    assert c.candidatos == ()
    assert c.camada == "nenhuma"


def test_titulo_fora_do_cabecalho_nao_conta() -> None:
    linhas = "\n".join(f"linha {n}" for n in range(30))
    assert _classificar(linhas + "\nNota de corretagem").abstencao == SEM_REGRA


def test_documento_vazio_e_abstencao() -> None:
    assert _classificar("", "  \n").abstencao == SEM_REGRA


def test_tipo_fora_da_taxonomia_aprovada_nao_e_proposto() -> None:
    tax = _tax()
    sem_nota = Taxonomia(
        tipos={k: v for k, v in tax.tipos.items() if k != "TD-NOTA-CORRETAGEM"},
        fora_do_escopo=tax.fora_do_escopo,
    )
    c = Classificador(sem_nota).classificar(_doc("Nota de corretagem"))
    assert c.abstencao == SEM_REGRA


def test_proposta_nao_carrega_texto_do_documento() -> None:
    c = _classificar(INFORME_PJ)
    tudo = " ".join((*c.justificativa, *c.fontes, *(e.regra for e in c.evidencias)))
    for proibido in ("Fulana", "a1a1", "cpf:", "2025"):
        assert proibido not in tudo


# ---------------------------------------------------------------- Extrator


def test_tipo_do_extrator_com_extracao_ok_refina_as_secoes() -> None:
    campos = {
        "rendimentos_tributaveis": Decimal("120000.00"),
        "imposto_retido": Decimal("18000.00"),
        "decimo_terceiro": Decimal("0.00"),
    }
    c = _classificar(
        INFORME_PJ, tipo_extraido="TD-INFORME-RENDIMENTOS-PJ", extracao_status="ok", campos=campos
    )
    assert c.camada == "extrator"
    assert c.confianca == 0.95
    assert c.secoes == (3, 8)
    assert "Seção 5 retirada: sem evidência nos campos extraídos." in c.justificativa
    assert "Seção 3: campo rendimentos_tributaveis maior que zero." in c.justificativa
    assert c.fontes[1:] == ("SecaoDeclaracao:3", "SecaoDeclaracao:8")


def test_extracao_em_revisao_nao_refina() -> None:
    c = _classificar(
        INFORME_PJ,
        tipo_extraido="TD-INFORME-RENDIMENTOS-PJ",
        extracao_status="revisao",
        campos={"rendimentos_tributaveis": Decimal("1.00")},
    )
    assert c.camada == "extrator"
    assert c.confianca == 0.85
    assert c.secoes == (3, 5, 6, 8)


def test_extrator_sem_titulo_reconhecido_pelas_regras_ainda_vale() -> None:
    c = _classificar("texto sem título", tipo_extraido="TD-DARF", extracao_status="ok", campos={})
    assert c.tipo_codigo == "TD-DARF"
    assert c.secoes == (8, 12, 13)


def test_regra_apontando_outro_tipo_alem_do_extraido_e_abstencao() -> None:
    c = _classificar("Nota de corretagem", tipo_extraido="TD-DARF", extracao_status="ok")
    assert c.abstencao == AMBIGUO
    assert c.candidatos == ("TD-DARF", "TD-NOTA-CORRETAGEM")


def test_tipo_extraido_desconhecido_cai_nas_regras() -> None:
    c = _classificar(DARF, tipo_extraido="TD-INEXISTENTE", extracao_status="ok")
    assert c.camada == "regra_titulo"
    assert c.tipo_codigo == "TD-DARF"


# ---------------------------------------------------------------- seções por campo


def _darf(codigo: str, periodo: date, pago: date) -> Any:
    campos = {"codigo_receita": codigo, "periodo_apuracao": periodo, "data_arrecadacao": pago}
    return _classificar(DARF, tipo_extraido="TD-DARF", extracao_status="ok", campos=campos)


def test_darf_de_ganho_de_capital_vai_so_para_a_secao_13() -> None:
    assert _darf("4600", date(2025, 5, 31), date(2025, 6, 30)).secoes == (13,)


def test_darf_comum_vai_para_a_secao_8() -> None:
    assert _darf("0190", date(2025, 3, 31), date(2025, 4, 30)).secoes == (8,)


def test_darf_de_dezembro_pago_em_janeiro_tambem_vai_para_a_12() -> None:
    assert _darf("0190", date(2025, 12, 31), date(2026, 1, 30)).secoes == (8, 12)
    assert _darf("6015", date(2025, 12, 31), date(2026, 1, 30)).secoes == (12, 13)
    assert _darf("4600", date(2025, 12, 31), date(2026, 1, 31)).secoes == (12, 13)


def test_darf_de_dezembro_pago_depois_de_janeiro_nao_vai_para_a_12() -> None:
    # Lince no #120: a 12 é só do período de dezembro pago em JANEIRO do ano seguinte.
    assert _darf("0190", date(2025, 12, 31), date(2026, 2, 5)).secoes == (8,)
    assert _darf("6015", date(2025, 12, 31), date(2026, 3, 10)).secoes == (13,)


def test_darf_de_dezembro_pago_dois_anos_depois_nao_vai_para_a_12() -> None:
    c = _darf("4600", date(2023, 12, 31), date(2025, 1, 31))
    assert c.secoes == (13,)
    assert "Seção 12 retirada: sem evidência nos campos extraídos." in c.justificativa


def test_codigos_de_darf_sao_os_das_verificacoes_do_seed() -> None:
    gcap = [v for v in SEED.verificacoes if "TD-DEMONSTRATIVO-GCAP" in v.confronta]
    assert gcap
    assert all(set(v.codigos_receita) == CODIGOS_GCAP_RV for v in gcap)
    do_darf = set().union(
        *(v.codigos_receita for v in SEED.verificacoes if "TD-DARF" in v.confronta)
    )
    assert do_darf == CODIGOS_GCAP_RV | CODIGOS_IMPOSTO_PAGO
    assert not CODIGOS_GCAP_RV & CODIGOS_IMPOSTO_PAGO


def test_darf_de_codigo_fora_das_verificacoes_nao_e_evidencia() -> None:
    # 0211 (quota do exercício anterior) não alimenta seção do ano: sem evidência, o
    # consultor vê o SUBSIDIA inteiro, em vez de uma seção inventada.
    c = _darf("0211", date(2025, 3, 31), date(2025, 4, 30))
    assert c.secoes == (8, 12, 13)
    assert "Nenhuma seção com evidência nos campos: ficam todas as do SUBSIDIA." in c.justificativa


def test_informe_financeiro_por_campo() -> None:
    campos = {
        "rendimentos_isentos": Decimal("0"),
        "rendimentos_exclusivos": Decimal("350.10"),
        "irrf": Decimal("52.50"),
        "saldo_total:atual": Decimal("10000.00"),
        "saldo:cdb:anterior": Decimal("0"),
    }
    c = _classificar(
        "Informe de rendimentos financeiros",
        tipo_extraido="TD-INFORME-FINANCEIRO",
        extracao_status="ok",
        campos=campos,
    )
    assert c.secoes == (6, 8, 11)


def test_sem_evidencia_em_nenhuma_secao_fica_o_subsidia() -> None:
    campos = {"rendimentos_tributaveis": Decimal("0"), "lucros_dividendos": Decimal("0")}
    c = _classificar(
        INFORME_PJ, tipo_extraido="TD-INFORME-RENDIMENTOS-PJ", extracao_status="ok", campos=campos
    )
    assert c.secoes == (3, 5, 6, 8)


def test_recibo_fica_na_secao_9_sem_regra_de_campo() -> None:
    campos = {"natureza": "saude", "valor": Decimal("300.00")}
    c = _classificar(
        "Recibo de consulta médica",
        tipo_extraido="TD-RECIBO-DESPESA-DEDUTIVEL",
        extracao_status="ok",
        campos=campos,
    )
    assert c.secoes == (9,)


@pytest.mark.parametrize("valor", [True, "100", None])
def test_valor_que_nao_e_numero_nao_e_evidencia(valor: Any) -> None:
    campos = {"lucros_dividendos": valor, "rendimentos_tributaveis": Decimal("10")}
    c = _classificar(
        INFORME_PJ, tipo_extraido="TD-INFORME-RENDIMENTOS-PJ", extracao_status="ok", campos=campos
    )
    assert 5 not in c.secoes


def test_titulo_restringe_as_secoes_do_subsidia() -> None:
    c = _classificar("Certidão de nascimento\nRegistro civil")
    assert c.tipo_codigo == "TD-DOCUMENTO-DEPENDENTE"
    assert c.secoes == (2,)
    assert any("restringe" in f for f in c.justificativa)
    c = _classificar("Acordo de alimentos homologado\nVara de família")
    assert c.secoes == (2, 9)


def test_restricao_do_titulo_nunca_sai_do_subsidia() -> None:
    tax = _tax()
    dep = tax.tipos["TD-DOCUMENTO-DEPENDENTE"]
    so_9 = Taxonomia(
        tipos={**tax.tipos, dep.codigo: type(dep)(dep.codigo, dep.nome, (9,), dep.pasta)},
        fora_do_escopo=tax.fora_do_escopo,
    )
    c = Classificador(so_9).classificar(_doc("Certidão de nascimento"))
    assert c.secoes == (9,)  # a restrição (2) não cabe no SUBSIDIA (9): fica o SUBSIDIA


def _sem_secoes(codigo: str) -> Taxonomia:
    tax = _tax()
    t = tax.tipos[codigo]
    return Taxonomia(
        tipos={**tax.tipos, codigo: type(t)(t.codigo, t.nome, (), t.pasta)},
        fora_do_escopo=tax.fora_do_escopo,
    )


def test_tipo_sem_secao_aprovada_e_abstencao_pelo_titulo() -> None:
    c = Classificador(_sem_secoes("TD-IPTU")).classificar(_doc("Carnê do IPTU 2025"))
    assert not c.proposta
    assert c.abstencao == SEM_SECAO
    assert c.secoes == ()
    assert c.candidatos == ("TD-IPTU",)
    assert c.fontes == ("TipoDocumento:TD-IPTU",)
    assert c.confianca == 0.0


def test_tipo_sem_secao_aprovada_e_abstencao_pelo_extrator() -> None:
    doc = _doc("texto", tipo_extraido="TD-DARF", extracao_status="ok", campos={})
    c = Classificador(_sem_secoes("TD-DARF")).classificar(doc)
    assert c.abstencao == SEM_SECAO
    assert c.candidatos == ("TD-DARF",)


# ---------------------------------------------------------------- pasta e escopo


def test_sem_seed_privado_a_pasta_fica_vazia_e_dita() -> None:
    c = Classificador(taxonomia.de_seed(SEED)).classificar(_doc(DARF))
    assert c.pasta is None
    assert "Pasta não cadastrada para o tipo no Grafo 1." in c.justificativa


def test_atividade_rural_e_sinalizada_fora_do_escopo() -> None:
    c = _classificar("Livro caixa da atividade rural\n2025")
    assert c.tipo_codigo == "TD-DOCUMENTO-ATIVIDADE-RURAL"
    assert c.secoes == (14,)
    assert c.fora_do_escopo
    assert any("fora do escopo" in f for f in c.justificativa)


# ---------------------------------------------------------------- regras e taxonomia


def test_toda_regra_aponta_um_tipo_do_seed_e_todo_tipo_tem_regra() -> None:
    codigos = {t.codigo for t in SEED.tipos_documento if t.classificavel is not False}
    nas_regras = {r.codigo for r in regras.carregar().tipos}
    assert nas_regras == codigos


def test_normalizar() -> None:
    assert regras.normalizar("Carnê-Leão — 31/12, Nº 5") == "CARNE LEAO 31 12 NO 5"


class _Grafo:
    def __init__(self, tipos: list[dict[str, Any]], fora: list[int]) -> None:
        self._tipos, self._fora = tipos, fora
        self.consultas: list[str] = []

    async def read(self, cypher: str) -> list[Any]:
        self.consultas.append(cypher)
        if "TipoDocumento" in cypher:
            return self._tipos
        return [{"numero": n} for n in self._fora]


async def test_taxonomia_do_grafo_le_so_aprovados_e_a_pasta() -> None:
    grafo = _Grafo(
        [
            {"codigo": "TD-DARF", "nome": "DARF", "pasta": "P-9", "secoes": [13, 8, 12]},
            {"codigo": "TD-IPTU", "nome": "IPTU", "pasta": None, "secoes": []},
        ],
        [14],
    )
    tax = await taxonomia.do_grafo(grafo)
    assert tax.tipos["TD-DARF"].secoes == (8, 12, 13)
    assert tax.tipos["TD-DARF"].pasta == "P-9"
    assert tax.tipos["TD-IPTU"].pasta is None
    assert tax.tipos["TD-IPTU"].secoes == ()
    assert tax.fora_do_escopo == frozenset({14})
    consulta = grafo.consultas[0]
    assert "td.status = 'aprovado'" in consulta
    assert "r.status = 'aprovado'" in consulta


# ---------------------------------------------------------------- lote 2 (regras-2)


def test_token_nao_estica_a_distancia_dos_padroes() -> None:
    longo = " ".join(f"<cpf:{c * 64}>" for c in "abcdef")
    c = _classificar(f"Vara de família e sucessões\nPartes: {longo}\nAcordo de pensão alimentícia")
    assert c.tipo_codigo == "TD-DOCUMENTO-DEPENDENTE"
    assert c.secoes == (2, 9)


def test_dois_tipos_no_cabecalho_abstem_mesmo_com_um_no_topo() -> None:
    # Conservador: mais de um tipo é sempre abstenção, a posição não desempata.
    corpo = "\n".join(f"cláusula {n}" for n in range(6))
    c = _classificar(f"Contrato de financiamento imobiliário\n{corpo}\nCertidão de matrícula")
    assert c.abstencao == AMBIGUO
    assert c.candidatos == ("TD-CONTRATO-FINANCIAMENTO", "TD-MATRICULA")


def test_matricula_citada_no_contrato_nao_e_candidata() -> None:
    c = _classificar(
        "Contrato de financiamento imobiliário\n"
        "imóvel da matrícula 12.345 do Registro de Imóveis da comarca"
    )
    assert c.tipo_codigo == "TD-CONTRATO-FINANCIAMENTO"
    assert c.confianca == 0.9


def test_titulo_so_vale_nas_primeiras_linhas_e_a_exclusao_no_cabecalho_todo() -> None:
    capa = "\n".join(f"linha {n}" for n in range(12))
    assert _classificar(capa + "\nNota de corretagem").abstencao == SEM_REGRA
    corpo = "\n".join(f"lançamento {n}" for n in range(12))
    c = _classificar(f"Extrato de conta corrente\n{corpo}\nParcela do empréstimo")
    assert c.tipo_codigo != "TD-EXTRATO-BANCARIO"  # a exclusão na linha 14 ainda vale


def test_titulos_na_mesma_regiao_continuam_ambiguos() -> None:
    c = _classificar("Escritura pública de doação\nImóvel sintético")
    assert c.abstencao == AMBIGUO


@pytest.mark.parametrize(
    ("texto", "secoes"),
    [
        (
            "Comprovante de arrecadação\nCódigo da receita 6015 Período de apuração 31/08/2025",
            (13,),
        ),
        ("Documento de Arrecadação de Receitas Federais\n0190 IRPF carnê-leão", (8,)),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo 0190 PA 12/2025 pago em 30/01/2026",
            (8, 12),
        ),
        ("Documento de Arrecadação de Receitas Federais\nValor 4600,00", (8, 12, 13)),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo 0190 PA 12/2025\n"
            "Data de arrecadação 29/01/2026",
            (8, 12),
        ),
        # o vencimento cai em janeiro, mas o pagamento foi em fevereiro: sem a 12
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo 0190 PA 12/2025\n"
            "Data de vencimento 30/01/2026\nPago em 10/02/2026",
            (8,),
        ),
        # rodada 1 do Coruja no #129: prazo, limite e agendamento não são pagamento, e a
        # arrecadação explícita prevalece
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nData limite para pagamento: 30/01/2026\n"
            "Data de arrecadação: 10/02/2026",
            (8,),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nData limite para pagamento: 30/01/2026\n"
            "Data de arrecadação: 29/01/2026",
            (8, 12),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento agendado para 30/01/2026",
            (8,),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento efetuado em 28/01/2026",
            (8, 12),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nAgendamento de pagamento: 30/01/2026",
            (8,),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nVencimento do pagamento: 30/01/2026",
            (8,),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nData limite do pagamento: 30/01/2026",
            (8,),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento: 30/01/2026 (agendado)",
            (8,),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nData do pagamento: 29/01/2026",
            (8, 12),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nVencimento 30/01/2026 Pagamento 29/01/2026",
            (8, 12),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nAgendado para pagamento em 30/01/2026",
            (8,),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPrevisão de arrecadação: 30/01/2026",
            (8,),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nData de pagamento prevista: 29/01/2026",
            (8,),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPago em 29/01/2026",
            (8, 12),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento 29/01/2026\nVencimento 30/01/2026",
            (8, 12),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento 29/01/2026 Vencimento 30/01/2026",
            (8, 12),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento 29/01/2026\nAgendado em 20/01/2026",
            (8,),  # agendamento sem arrecadação explícita não prova liquidação
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento 30/01/2026\nAgendado",
            (8,),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento 30/01/2026 agendado R$ 1.512,64",
            (8,),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento: 30/01/2026 agendado 1.512,64",
            (8,),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento 30/01/2026 programado\nValor 1.512,64",
            (8,),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento agendado em 20/01/2026\n"
            "Data de arrecadação 29/01/2026",
            (8, 12),  # a arrecadação explícita prevalece sobre o agendamento
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento 30/01/2026 (agendado)\nValor 350,00",
            (8,),  # rodada 1 do Coruja no #135
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento 30/01/2026 (agendado)\nVencimento 31/01/2026",
            (8,),  # rodada 1 do Coruja no #135
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento 30/01/2026 (agendado)\nData de arrecadação 29/01/2026",
            (8, 12),  # sugestão do Coruja no #135: o rótulo é da própria linha
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nAgendado\nData de arrecadação 29/01/2026",
            (8, 12),
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nData de arrecadação agendada 29/01/2026",
            (8,),  # o próprio rótulo diz agendada
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nData de arrecadação\n29/01/2026",
            (8, 12),  # rótulo e valor em linhas separadas
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPagamento 29/01/2026 R$ 1.512,64 agendado",
            (8,),  # o documento fala em agendamento: só a arrecadação explícita prova
        ),
        (
            "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"
            "Período de apuração 31/12/2025\nPrazo para pagamento 30/01/2026\n"
            "Pago em 05/02/2026",
            (8,),
        ),
    ],
)
def test_codigo_de_receita_no_texto_sem_extracao(texto: str, secoes: tuple[int, ...]) -> None:
    c = _classificar(texto)
    assert c.tipo_codigo == "TD-DARF"
    assert c.secoes == secoes


def test_relacao_de_darfs_pelos_codigos_no_texto() -> None:
    texto = "Relação de DARFs pagos\nCód 6015 PA 03/2025\nCód 6015 PA 08/2025"
    assert _classificar(texto).secoes == (13,)


@pytest.mark.parametrize(
    ("texto", "nao_e"),
    [
        ("Demonstrativo de apuração do carnê-leão\nDedução IPTU pago pelo locador", "TD-IPTU"),
        ("Contrato particular de doação\nO donatário recolherá o ITCMD devido", "TD-ITCMD-GARE"),
        ("Demonstrativo de ganhos de capital\nPlataforma de criptoativos", "TD-POSICAO-CUSTODIA"),
        ("Certidão de nascimento\nMatrícula 000000 01 55 2025", "TD-MATRICULA"),
        # campo do modelo da RFB, não título (Lince no #120)
        (
            "Recibo de pagamento de salário\nContribuições a entidades de previdência "
            "complementar 100,00",
            "TD-INFORME-PREVIDENCIA",
        ),
        (
            "Cooperativa de crédito sintética\nInforme de rendimentos\n"
            "Empréstimo: saldo devedor em 31/12/2025",
            "TD-EXTRATO-DIVIDA",
        ),
        (
            "Demonstrativo de apuração de ganhos de capital\nAlienação de participação societária",
            "TD-BALANCO-PARTICIPACAO",
        ),
    ],
)
def test_mencao_no_corpo_nao_vira_tipo(texto: str, nao_e: str) -> None:
    c = _classificar(texto)
    assert c.tipo_codigo != nao_e
    assert nao_e not in c.candidatos


# ---------------------------------------------- rodada 1 do Coruja no #148 (quebras de linha)

_DARF_0190 = "Documento de Arrecadação de Receitas Federais\nCódigo da receita 0190\n"


@pytest.mark.parametrize(
    ("corpo", "secoes"),
    [
        # rótulo negativo quebrado: continua sem liquidação
        ("Período de apuração 31/12/2025\nPrazo para\npagamento 30/01/2026", (8,)),
        ("Período de apuração 31/12/2025\nData limite de\npagamento 30/01/2026", (8,)),
        ("Período de apuração 31/12/2025\nPrevisão de\narrecadação 30/01/2026", (8,)),
        # rodada 2: a preposição abre a segunda linha
        ("Período de apuração 31/12/2025\nData limite\nde pagamento 29/01/2026", (8,)),
        ("Período de apuração 31/12/2025\nVencimento\ndo pagamento 29/01/2026", (8,)),
        ("Período de apuração 31/12/2025\nPrevisão\nde arrecadação 29/01/2026", (8,)),
        # linha separadora entre as partes do período
        ("Período de\n----\napuração 31/12/2025\nData de arrecadação 29/01/2026", (8, 12)),
        # controles: campo completo em cima não alcança o de baixo
        (
            "Período de apuração 31/12/2025\nPagamento 30/01/2026 (agendado)\n"
            "Data de arrecadação 29/01/2026",
            (8, 12),
        ),
        ("Período de apuração 31/12/2025\nData de\narrecadação 29/01/2026", (8, 12)),
        # período e código quebrados de linha continuam valendo
        ("Período de\napuração 31/12/2025\nData de arrecadação 29/01/2026", (8, 12)),
        ("Período de apuração 31/12/2025\nData de arrecadação 29/01/2026", (8, 12)),
    ],
)
@pytest.mark.parametrize("revisao", [False, True])
def test_quebras_de_linha_no_darf_sem_e_com_extracao_em_revisao(
    corpo: str, secoes: tuple[int, ...], revisao: bool
) -> None:
    kw = {"tipo_extraido": "TD-DARF", "extracao_status": "revisao"} if revisao else {}
    assert _classificar(_DARF_0190 + corpo, **kw).secoes == secoes


@pytest.mark.parametrize("revisao", [False, True])
def test_codigo_com_descricao_quebrada_de_linha(revisao: bool) -> None:
    kw = {"tipo_extraido": "TD-DARF", "extracao_status": "revisao"} if revisao else {}
    texto = "Documento de Arrecadação de Receitas Federais\n0190 Carnê\nLeão\nValor 100,00"
    assert _classificar(texto, **kw).secoes == (8,)
    texto = "Documento de Arrecadação de Receitas Federais\n0190 Carnê-Leão\nValor 100,00"
    assert _classificar(texto, **kw).secoes == (8,)
    texto = "Documento de Arrecadação de Receitas Federais\n0190 Carnê\n----\nLeão\nValor 100,00"
    assert _classificar(texto, **kw).secoes == (8,)
