"""Extrator documental v0 (#91) sobre texto de página, sem PDF, sem Neo4j e sem OpenAI.

O texto chega como a ingestão (#5) entrega: CPF válido já trocado por ``<cpf:HEX64>``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from irpf_ai.agents.extrator.extrator import extrair
from irpf_ai.agents.extrator.modelos import (
    LIMIAR_CONFIANCA,
    DocumentoEntrada,
    Extracao,
    PaginaEntrada,
)
from irpf_ai.pipelines.sinteticos import cnpj_sintetico

TOKEN = "<cpf:" + "ab" * 32 + ">"
CNPJ = cnpj_sintetico("teste-extrator")
CNPJ_FMT = f"{CNPJ[:2]}.{CNPJ[2:5]}.{CNPJ[5:8]}/{CNPJ[8:12]}-{CNPJ[12:]}"


def _informe(ano: int = 2025, cnpj: str = CNPJ_FMT, benef: str = TOKEN, irrf: str = "18.000,50",
             quebra: bool = False) -> list[str]:  # fmt: skip
    p1 = [
        "COMPROVANTE DE RENDIMENTOS PAGOS E DE IMPOSTO SOBRE A RENDA RETIDO NA FONTE",
        f"Ano-calendário de {ano}",
        "1. FONTE PAGADORA PESSOA JURÍDICA",
        f"CNPJ: {cnpj} Nome Empresarial: Empresa Sintética Ltda.",
        "2. PESSOA FÍSICA BENEFICIÁRIA DOS RENDIMENTOS",
        f"CPF: {benef} Nome Completo: Beneficiário Sintético",
        "3. RENDIMENTOS TRIBUTÁVEIS, DEDUÇÕES E IMPOSTO SOBRE A RENDA RETIDO NA FONTE",
        "01. Total dos rendimentos (inclusive férias) 120.000,00",
        "02. Contribuição previdenciária oficial 9.000,00",
    ]
    if quebra:  # rótulo quebrado em três linhas, valor na última
        p1 += ["03. Contribuições a entidades de previdência complementar, pública ou",
               "privada, e a fundos de aposentadoria programada individual", "(Fapi) 1.500,00"]  # fmt: skip
    else:
        p1 += ["03. Contribuições a entidades de previdência complementar 1.500,00"]
    p1 += ["04. Pensão alimentícia 0,00", f"05. Imposto sobre a renda retido na fonte {irrf}"]
    p2 = [
        "4. RENDIMENTOS ISENTOS E NÃO TRIBUTÁVEIS",
        "05. Lucros e dividendos, apurados a partir de 1996 45.000,00",
        "5. RENDIMENTOS SUJEITOS À TRIBUTAÇÃO EXCLUSIVA (RENDIMENTO LÍQUIDO)",
        "01. Décimo terceiro salário 10.000,00",
        "02. Imposto sobre a renda retido na fonte sobre 13º salário 1.200,00",
        "7. INFORMAÇÕES COMPLEMENTARES",
        "Plano de saúde, operadora CNPJ 11.222.333/0001-81",
    ]
    return ["\n".join(p1), "\n".join(p2)]


def _doc(paginas: list[str], ano: int | None = 2025, ocr: float | None = None) -> DocumentoEntrada:
    return DocumentoEntrada(
        "doc-1", "h" * 64, [PaginaEntrada(n, t, ocr) for n, t in enumerate(paginas, 1)], ano
    )


# ------------------------------------------------------------------ informe PJ


def test_informe_pj_campos_e_proveniencia() -> None:
    ext = extrair(_doc(_informe()))
    assert (ext.tipo_codigo, ext.status, ext.motivos) == ("TD-INFORME-RENDIMENTOS-PJ", "ok", [])
    assert ext.valor("fonte_cnpj") == CNPJ
    assert ext.valor("fonte_nome") == "Empresa Sintética Ltda."
    assert ext.valor("beneficiario") == "ab" * 32  # o token é o id_pseudonimo
    assert ext.valor("rendimentos_tributaveis") == Decimal("120000.00")
    assert ext.valor("imposto_retido") == Decimal("18000.50")
    assert ext.valor("lucros_dividendos") == Decimal("45000.00")
    assert ext.valor("irrf_decimo_terceiro") == Decimal("1200.00")
    lucros = ext.campos["lucros_dividendos"]
    assert (lucros.pagina, lucros.confianca) == (2, 1.0)  # texto nativo
    assert lucros.trecho.startswith("05. Lucros e dividendos")
    assert "<cpf:" in ext.campos["beneficiario"].trecho  # o trecho nunca tem o CPF em claro


def test_rotulo_quebrado_nao_consome_o_item_seguinte() -> None:
    ext = extrair(_doc(_informe(quebra=True)))
    assert ext.status == "ok", ext.motivos
    assert ext.valor("previdencia_complementar") == Decimal("1500.00")
    assert ext.campos["previdencia_complementar"].trecho == "(Fapi) 1.500,00"
    assert ext.valor("pensao_alimenticia") == Decimal("0.00")  # a linha seguinte foi lida


def test_cnpj_de_outro_quadro_nao_vira_fonte_pagadora() -> None:
    paginas = _informe()
    paginas[0] = paginas[0].replace(f"CNPJ: {CNPJ_FMT} ", "")
    ext = extrair(_doc(paginas))
    assert "fonte_cnpj" not in ext.campos  # o do quadro 7 (plano de saúde) não serve
    assert "campo obrigatório ausente: fonte_cnpj" in ext.motivos


@pytest.mark.parametrize(
    ("kwargs", "ano_ingestao", "motivo"),
    [
        (
            {"cnpj": CNPJ_FMT[:-1] + str((int(CNPJ_FMT[-1]) + 1) % 10)},
            2025,
            "fonte_cnpj: tipo ou formato inválido",
        ),
        ({"benef": "529.982.247-24"}, 2025, "CPF em claro ou com dígito verificador inválido"),
        ({"irrf": "130.000,00"}, 2025, "imposto_retido maior que rendimentos_tributaveis"),
        ({"ano": 2024}, 2025, "ano-calendário do documento diferente"),
    ],
)
def test_informe_duvidoso_vai_para_revisao(kwargs: dict[str, object], ano_ingestao: int,
                                           motivo: str) -> None:  # fmt: skip
    ext = extrair(_doc(_informe(**kwargs), ano_ingestao))  # type: ignore[arg-type]
    assert ext.status == "revisao"
    assert any(motivo in m for m in ext.motivos), ext.motivos


def test_ocr_com_confianca_baixa_vai_para_revisao() -> None:
    ext = extrair(_doc(_informe(), ocr=LIMIAR_CONFIANCA - 0.05))
    assert ext.status == "revisao"
    assert ext.campos["imposto_retido"].confianca == pytest.approx(LIMIAR_CONFIANCA - 0.05)
    assert any("confiança abaixo" in m for m in ext.motivos)


def test_motivos_nao_trazem_cpf_nem_valores() -> None:
    ext = extrair(_doc(_informe(benef="529.982.247-24", irrf="130.000,00")))
    texto = " ".join(ext.motivos)
    assert "529" not in texto
    assert "130" not in texto


# ------------------------------------------------------------------------ DARF


def _darf(total: str = "1.210,00", periodo: str = "31/03/2025", contrib: str = TOKEN) -> str:
    return "\n".join([
        "Documento de Arrecadação de Receitas Federais",
        "DARF",
        "01 NOME / TELEFONE Contribuinte Sintético",
        f"02 PERÍODO DE APURAÇÃO {periodo}",
        f"03 NÚMERO DO CPF OU CNPJ {contrib}",
        "04 CÓDIGO DA RECEITA 0190",
        "05 NÚMERO DE REFERÊNCIA",
        "06 DATA DE VENCIMENTO 30/04/2025",
        "07 VALOR DO PRINCIPAL 1.000,00",
        "08 VALOR DA MULTA 200,00",
        "09 VALOR DOS JUROS E/OU ENCARGOS DL - 1.025/69",
        "10,00",
        f"10 VALOR TOTAL {total}",
        "Data de arrecadação: 15/05/2025 Banco Sintético",
    ])  # fmt: skip


def test_darf_campos_e_juros_na_linha_seguinte() -> None:
    ext = extrair(_doc([_darf()]))
    assert (ext.tipo_codigo, ext.status) == ("TD-DARF", "ok"), ext.motivos
    assert ext.valor("contribuinte") == "ab" * 32
    assert ext.valor("codigo_receita") == "0190"
    assert ext.valor("periodo_apuracao") == date(2025, 3, 31)
    assert ext.valor("data_arrecadacao") == date(2025, 5, 15)
    assert ext.valor("juros") == Decimal("10.00")
    assert ext.valor("valor_total") == Decimal("1210.00")


@pytest.mark.parametrize(
    ("kwargs", "motivo"),
    [
        ({"total": "1.220,00"}, "valor total diferente"),
        ({"periodo": "31/03/2024"}, "fora do ano-calendário"),
        ({"contrib": "529.982.247-24"}, "CPF em claro ou com dígito verificador inválido"),
    ],
)
def test_darf_duvidoso_vai_para_revisao(kwargs: dict[str, str], motivo: str) -> None:
    ext = extrair(_doc([_darf(**kwargs)]))
    assert ext.status == "revisao"
    assert any(motivo in m for m in ext.motivos), ext.motivos


# --------------------------------------------------------- layout desconhecido


def test_layout_desconhecido_vai_para_revisao_sem_fallback() -> None:
    ext = extrair(_doc(["Extrato qualquer\nSaldo 1.000,00"]))
    assert (ext.tipo_codigo, ext.status, ext.metodo) == (None, "revisao", "nenhum")
    assert ext.motivos == ["layout não reconhecido; fallback LLM desligado"]


def test_proposta_do_fallback_passa_pelas_mesmas_conferencias() -> None:
    from irpf_ai.agents.extrator.modelos import Campo

    def llm(doc: DocumentoEntrada) -> Extracao:
        e = Extracao(doc.id, "TD-DARF")
        for nome, valor in {"valor_principal": Decimal("100.00"), "multa": Decimal("0.00"),
                            "juros": Decimal("0.00"), "valor_total": Decimal("999.00")}.items():  # fmt: skip
            e.campos[nome] = Campo(valor, 1, "proposta do LLM", 0.95)
        return e

    ext = extrair(_doc(["Extrato qualquer"]), fallback=llm)
    assert ext.metodo == "llm"
    assert ext.status == "revisao"
    assert "valor total diferente de principal + multa + juros" in ext.motivos
    assert "campo obrigatório ausente: contribuinte" in ext.motivos


# ---------------------------------------------------- review 6456050631 do #96


@pytest.mark.parametrize(
    ("trocar", "por"),
    [
        ("05. Imposto sobre a renda retido na fonte 18.000,50",
         "05. Imposto sobre a renda retido na fonte DOC52998224725 18.000,50"),
        (f"CPF: {TOKEN} Nome", f"CPF: {TOKEN} 529.982.247-24 Nome"),
    ],
)  # fmt: skip
def test_cpf_em_claro_em_qualquer_linha_vai_para_revisao_sem_campos(trocar: str, por: str) -> None:
    paginas = [p.replace(trocar, por) for p in _informe()]
    ext = extrair(_doc(paginas))
    assert ext.status == "revisao"
    assert ext.campos == {}  # nenhum valor ou trecho montado
    assert ext.motivos == ["CPF em claro ou com dígito verificador inválido no documento"]


def test_valor_inteiro_sem_milhar_e_sinal_preservado() -> None:
    paginas = [p.replace("18.000,50", "18000,50") for p in _informe()]
    assert extrair(_doc(paginas)).valor("imposto_retido") == Decimal("18000.50")
    negativo = [p.replace("05. Imposto sobre a renda retido na fonte 18.000,50",
                          "05. Imposto sobre a renda retido na fonte -R$ 18.000,50") for p in _informe()]  # fmt: skip
    ext = extrair(_doc(negativo))
    assert ext.status == "revisao"
    assert "imposto_retido: valor negativo" in ext.motivos


def test_darf_valores_sem_milhar_e_multa_negativa() -> None:
    texto = _darf(total="1210,00").replace("1.000,00", "1000,00")
    ext = extrair(_doc([texto]))
    assert ext.status == "ok", ext.motivos
    assert (ext.valor("valor_principal"), ext.valor("valor_total")) == (
        Decimal("1000.00"),
        Decimal("1210.00"),
    )
    negativa = _darf(total="790,00").replace(
        "08 VALOR DA MULTA 200,00", "08 VALOR DA MULTA -200,00"
    )
    ext = extrair(_doc([negativa]))
    assert ext.status == "revisao"
    assert "multa: valor negativo" in ext.motivos


def test_data_inexistente_vira_revisao_e_o_lote_continua() -> None:
    ruim = extrair(_doc([_darf(periodo="31/02/2025")]))
    assert ruim.status == "revisao"
    assert "periodo_apuracao: data ilegível" in ruim.motivos
    vencimento = extrair(_doc([_darf().replace("30/04/2025", "99/99/2025")]))
    assert "data_vencimento: data ilegível" in vencimento.motivos
    assert extrair(_doc([_darf()])).status == "ok"  # o próximo documento segue normal


def test_marcador_sem_espaco_nao_empresta_o_valor_do_item_seguinte() -> None:
    paginas = [p.replace("01. Total dos rendimentos (inclusive férias) 120.000,00",
                         "01. Total dos rendimentos (inclusive férias)")
                .replace("02. Contribuição", "02.Contribuição") for p in _informe()]  # fmt: skip
    ext = extrair(_doc(paginas))
    assert "rendimentos_tributaveis" not in ext.campos
    assert ext.valor("contribuicao_previdenciaria") == Decimal("9000.00")
    assert ext.status == "revisao"
    darf_vazio = (
        _darf()
        .replace("07 VALOR DO PRINCIPAL 1.000,00", "07 VALOR DO PRINCIPAL")
        .replace("08 VALOR DA MULTA", "08.VALOR DA MULTA")
    )
    ext = extrair(_doc([darf_vazio]))
    assert "valor_principal" not in ext.campos
    assert ext.valor("multa") == Decimal("200.00")
    assert ext.status == "revisao"


def test_repeticao_divergente_vai_para_revisao_e_via_identica_passa() -> None:
    paginas = _informe()
    paginas[0] += "\n05. Imposto sobre a renda retido na fonte 17.000,00"
    ext = extrair(_doc(paginas))
    assert "imposto_retido: ocorrências com valores diferentes" in ext.motivos
    assert extrair(_doc([_darf(), _darf()])).status == "ok"  # duas vias iguais
    outra = _darf(total="1.310,00").replace("1.000,00", "1.100,00")
    ext = extrair(_doc([_darf(), outra]))
    assert ext.status == "revisao"
    assert "valor_principal: ocorrências com valores diferentes" in ext.motivos


@pytest.mark.parametrize(
    ("campos", "motivo"),
    [
        ({"valor_principal": 100, "valor_total": 999}, "valor_principal: tipo ou formato inválido"),
        ({"periodo_apuracao": "31/03/2024"}, "periodo_apuracao: tipo ou formato inválido"),
        ({"contribuinte": "52998224725"}, "contribuinte: CPF em claro no trecho ou no valor"),
    ],
)
def test_proposta_fora_do_schema_vai_para_revisao_sem_ecoar(
    campos: dict[str, object], motivo: str
) -> None:
    from irpf_ai.agents.extrator.modelos import Campo

    def llm(doc: DocumentoEntrada) -> Extracao:
        e = Extracao(doc.id, "TD-DARF")
        for nome, valor in campos.items():
            e.campos[nome] = Campo(valor, 1, "proposta do LLM", 0.95)  # type: ignore[arg-type]
        return e

    ext = extrair(_doc(["Extrato qualquer"]), fallback=llm)
    assert ext.status == "revisao"
    assert motivo in ext.motivos
    assert not set(campos) & set(ext.campos)  # o inválido sai da extração
    assert all("529" not in m and "999" not in m for m in ext.motivos)


# ---------------------------------------------------- review 6456417841 do #96


@pytest.mark.parametrize(
    "linha",
    [
        "05. Imposto sobre a renda retido na fonte DOC529982247-25 18.000,50",
        "05. Imposto sobre a renda retido na fonte 529.982.247-25DE 18.000,50",
        "05. Imposto sobre a renda retido na fonte DOC529 982 247 25 18.000,50",
    ],
)
def test_cpf_agrupado_encostado_em_letras_vai_para_revisao_sem_fallback(linha: str) -> None:
    chamadas: list[str] = []

    def llm(doc: DocumentoEntrada) -> Extracao | None:
        chamadas.append(doc.id)
        return None

    paginas = [p.replace("05. Imposto sobre a renda retido na fonte 18.000,50", linha)
               for p in _informe()]  # fmt: skip
    ext = extrair(_doc(paginas), fallback=llm)
    assert (ext.status, ext.campos, chamadas) == ("revisao", {}, [])


@pytest.mark.parametrize("separador", [" ", "\u2009", "\u202f", "\u00a0"])
def test_milhar_com_espaco_e_reconhecido(separador: str) -> None:
    paginas = [p.replace("18.000,50", f"18{separador}000,50") for p in _informe()]
    ext = extrair(_doc(paginas))
    assert ext.status == "ok", ext.motivos
    assert ext.valor("imposto_retido") == Decimal("18000.50")  # nunca o sufixo 0,50
    darf = _darf(total=f"1{separador}210,00").replace("1.000,00", f"1{separador}000,00")
    ext = extrair(_doc([darf]))
    assert ext.status == "ok", ext.motivos
    assert (ext.valor("valor_principal"), ext.valor("valor_total")) == (
        Decimal("1000.00"), Decimal("1210.00"))  # fmt: skip


def test_milhar_com_espaco_grudado_em_numero_do_rotulo_e_ambiguo() -> None:
    linha = "05. Imposto sobre a renda retido na fonte ref. 3/69 100 000,00"
    paginas = [p.replace("05. Imposto sobre a renda retido na fonte 18.000,50", linha)
               for p in _informe()]  # fmt: skip
    ext = extrair(_doc(paginas))
    assert "imposto_retido" not in ext.campos  # "69 100 000,00" ou "100 000,00"? revisão
    assert ext.status == "revisao"


def test_darf_cada_parcela_contra_o_total_impresso() -> None:
    zerado = _darf(total="210,00").replace("1.000,00", "0,00")
    ext = extrair(_doc([zerado]))
    assert "valor principal zerado" in ext.motivos
    maior = _darf(total="1.210,00").replace(
        "08 VALOR DA MULTA 200,00", "08 VALOR DA MULTA 1.300,00"
    )
    ext = extrair(_doc([maior]))
    assert "multa maior que o valor total" in ext.motivos


def test_juros_na_mesma_linha_do_rotulo_do_decreto_lei() -> None:
    texto = _darf().replace("09 VALOR DOS JUROS E/OU ENCARGOS DL - 1.025/69\n10,00",
                            "09 VALOR DOS JUROS E/OU ENCARGOS DL - 1.025/69 10,00")  # fmt: skip
    ext = extrair(_doc([texto]))
    assert ext.valor("juros") == Decimal("10.00")
    assert ext.campos["juros"].trecho.endswith("DL - 1.025/69 10,00")  # trecho original


def test_numero_do_rotulo_nao_e_milhar_ambiguo() -> None:
    texto = _darf().replace("09 VALOR DOS JUROS E/OU ENCARGOS DL - 1.025/69\n10,00",
                            "09 VALOR DOS JUROS E/OU ENCARGOS DL - 1.025/69 10,00")  # fmt: skip
    ext = extrair(_doc([texto]))
    assert ext.status == "ok", ext.motivos
    assert ext.valor("juros") == Decimal("10.00")


def test_chave_de_proposta_nunca_vai_para_os_motivos() -> None:
    from irpf_ai.agents.extrator.modelos import Campo

    def llm(doc: DocumentoEntrada) -> Extracao:
        e = Extracao(doc.id, "TD-DARF")
        e.campos["ref-52998224725"] = Campo("x", 1, "proposta", 0.95)
        e.campos["ref-ABC123"] = Campo("y", 1, "proposta", 0.95)
        return e

    ext = extrair(_doc(["Extrato qualquer"]), fallback=llm)
    assert ext.status == "revisao"
    texto = " ".join(ext.motivos)
    assert "52998224725" not in texto
    assert "ABC123" not in texto
    assert "campo extra" in texto


# --------------------------------------------------------- informe financeiro


def _financeiro(total_atual: str = "57.345,67", cnpj: str = CNPJ_FMT) -> str:
    return "\n".join([
        "INFORME DE RENDIMENTOS FINANCEIROS",
        "Ano-calendário: 2025",
        f"Instituição: Banco Sintético S.A. CNPJ: {cnpj}",
        f"Cliente: Titular Sintético CPF: {TOKEN}",
        "1 - SALDOS EM 31/12 (BENS E DIREITOS)",
        "Produto Saldo em 31/12/2024 Saldo em 31/12/2025",
        "Conta corrente 1.234,56 2.345,67",
        "Poupança R$ 10.000,00 R$ 10.000,00",
        "CDB 40.000,00 45.000,00",
        f"Total 51.234,56 {total_atual}",
        "2 - RENDIMENTOS ISENTOS E NÃO TRIBUTÁVEIS",
        "Rendimentos de poupança 500,00",
        "Total 500,00",
        "3 - RENDIMENTOS SUJEITOS À TRIBUTAÇÃO EXCLUSIVA/DEFINITIVA",
        "Rendimento líquido de aplicações financeiras 4.250,00",
        "Imposto de renda retido na fonte 750,00",
    ])  # fmt: skip


def test_informe_financeiro_saldos_por_produto_sem_acento_na_chave() -> None:
    ext = extrair(_doc([_financeiro()]))
    assert (ext.tipo_codigo, ext.status) == ("TD-INFORME-FINANCEIRO", "ok"), ext.motivos
    assert ext.valor("saldo:poupanca:atual") == Decimal("10000.00")  # "Poupança" → poupanca
    assert ext.valor("saldo:conta_corrente:anterior") == Decimal("1234.56")
    assert ext.valor("saldo:cdb:atual") == Decimal("45000.00")
    assert ext.valor("rendimentos_isentos") == Decimal("500.00")
    assert ext.valor("rendimentos_exclusivos") == Decimal("4250.00")
    assert ext.campos["rendimentos_exclusivos"].trecho.startswith("Rendimento líquido")
    assert ext.valor("irrf") == Decimal("750.00")
    assert ext.valor("beneficiario") == "ab" * 32


@pytest.mark.parametrize(
    ("kwargs", "motivo"),
    [
        ({"total_atual": "57.445,67"}, "soma dos produtos difere do total impresso"),
        (
            {"cnpj": CNPJ_FMT[:-1] + str((int(CNPJ_FMT[-1]) + 1) % 10)},
            "fonte_cnpj: tipo ou formato inválido",
        ),
    ],
)
def test_informe_financeiro_duvidoso_vai_para_revisao(kwargs: dict[str, str], motivo: str) -> None:
    ext = extrair(_doc([_financeiro(**kwargs)]))
    assert ext.status == "revisao"
    assert any(motivo in m for m in ext.motivos), ext.motivos


# ----------------------------------------------------------------------- recibo

TOKEN_PAG = "<cpf:" + "01" * 32 + ">"  # hexadecimal com dígitos: não pode parecer CPF cru
TOKEN_PAC = "<cpf:" + "cd" * 32 + ">"
TOKEN_PRE = "<cpf:" + "ef" * 32 + ">"


def test_recibo_de_profissional_pessoa_fisica() -> None:
    texto = "\n".join([
        "RECIBO",
        f"Recebi de Pagador Sintético, CPF {TOKEN_PAG}, a importância de",
        f"R$ 1.200,00, referente a consulta médica, em favor do paciente Paciente Sintético, CPF {TOKEN_PAC}.",
        "São Paulo, 10/03/2025.",
        f"Dra. Prestadora Sintética - CRM 12345/SP - CPF {TOKEN_PRE}",
    ])  # fmt: skip
    ext = extrair(_doc([texto]))
    assert (ext.tipo_codigo, ext.status) == ("TD-RECIBO-DESPESA-DEDUTIVEL", "ok"), ext.motivos
    assert ext.valor("pagador") == "01" * 32
    assert ext.valor("beneficiario") == "cd" * 32
    assert ext.valor("prestador") == "ef" * 32
    assert ext.valor("valor") == Decimal("1200.00")
    assert ext.valor("data") == date(2025, 3, 10)
    assert ext.valor("natureza") == "saude"
    assert ext.campos["valor"].trecho.startswith("R$ 1.200,00")


def test_recibo_de_escola_e_beneficiario_igual_ao_pagador() -> None:
    texto = "\n".join([
        "RECIBO DE MENSALIDADE",
        f"Escola Sintética Ltda. - CNPJ {CNPJ_FMT}",
        f"Recebemos de Responsável Sintético, CPF {TOKEN_PAG}, a quantia de",
        "R$ 2.300,00 referente à mensalidade escolar de março.",
        "Data do pagamento: 05/03/2025",
    ])  # fmt: skip
    ext = extrair(_doc([texto]))
    assert ext.status == "ok", ext.motivos
    assert (ext.valor("prestador"), ext.valor("natureza")) == (CNPJ, "instrucao")
    assert ext.valor("beneficiario") == ext.valor("pagador") == "01" * 32


@pytest.mark.parametrize(
    ("troca", "motivo"),
    [
        (("consulta médica", "serviços prestados"), "campo obrigatório ausente: natureza"),
        (("10/03/2025", "10/03/2024"), "fora do ano-calendário"),
        ((TOKEN_PRE, "529.982.247-24"), "CPF em claro ou com dígito verificador inválido"),
    ],
)
def test_recibo_duvidoso_vai_para_revisao(troca: tuple[str, str], motivo: str) -> None:
    texto = "\n".join([
        "RECIBO",
        f"Recebi de Pagador Sintético, CPF {TOKEN_PAG}, a importância de",
        "R$ 1.200,00, referente a consulta médica.",
        "São Paulo, 10/03/2025.",
        f"Dra. Prestadora Sintética - CRM 12345/SP - CPF {TOKEN_PRE}",
    ]).replace(*troca)  # fmt: skip
    ext = extrair(_doc([texto]))
    assert ext.status == "revisao"
    assert any(motivo in m for m in ext.motivos), ext.motivos


def test_financeiro_e_recibo_leem_milhar_com_espaco() -> None:
    ext = extrair(
        _doc([_financeiro().replace("CDB 40.000,00 45.000,00", "CDB 40 000,00 45 000,00")])
    )
    assert ext.status == "ok", ext.motivos
    assert ext.valor("saldo:cdb:atual") == Decimal("45000.00")
    recibo = "\n".join([
        "RECIBO",
        f"Recebi de Pagador Sintético, CPF {TOKEN_PAG}, a importância de",
        "R$ 1 200,00, referente a consulta médica.",
        "São Paulo, 10/03/2025.",
        f"Dra. Prestadora Sintética - CRM 12345/SP - CPF {TOKEN_PRE}",
    ])  # fmt: skip
    ext = extrair(_doc([recibo]))
    assert ext.status == "ok", ext.motivos
    assert ext.valor("valor") == Decimal("1200.00")
