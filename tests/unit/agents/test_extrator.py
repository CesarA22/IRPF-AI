"""Extrator documental v0 (#91) sobre texto de página, sem PDF, sem Neo4j e sem OpenAI.

O texto chega como a ingestão (#5) entrega: CPF válido já trocado por ``<cpf:HEX64>``.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest
from pydantic import SecretStr

from irpf_ai.agents.extrator.extrator import extrair
from irpf_ai.agents.extrator.modelos import (
    LIMIAR_CONFIANCA,
    Campo,
    DocumentoEntrada,
    Extracao,
    PaginaEntrada,
)
from irpf_ai.core.security import pseudonimizar_texto
from irpf_ai.pipelines.documentos_sinteticos import DocSintetico, brl, lote
from irpf_ai.pipelines.sinteticos import cnpj_sintetico

TOKEN = "<cpf:" + "ab" * 32 + ">"
CHAVE_PROPRIEDADE = SecretStr("chave-de-teste-do-extrator-" + "y" * 32)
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


# ------------------------------------- informe financeiro: rodada 1 do Lince no #109

_IRRF_LINHA = "Imposto de renda retido na fonte 750,00"


@pytest.mark.parametrize(
    ("linha", "esperado"),
    [
        ("Imposto de renda retido na fonte:18 750,00", Decimal("18750.00")),  # 1
        ("Imposto de renda retido na fonte:18.750,00", Decimal("18750.00")),
        ("Imposto de renda retido na fonte: R$ 18.750,00", Decimal("18750.00")),
    ],
)
def test_financeiro_irrf_com_rotulo_colado_le_o_valor_inteiro(
    linha: str, esperado: Decimal
) -> None:
    ext = extrair(_doc([_financeiro().replace(_IRRF_LINHA, linha)]))
    assert ext.status == "ok", ext.motivos
    assert ext.valor("irrf") == esperado


def test_financeiro_irrf_presente_e_ilegivel_vai_para_revisao() -> None:
    ext = extrair(
        _doc([_financeiro().replace(_IRRF_LINHA, "Imposto de renda retido na fonte 7S0,0")])
    )
    assert ext.status == "revisao"
    assert "irrf: valor ilegível" in ext.motivos
    assert "irrf" not in ext.campos


_CDB = "CDB 40.000,00 45.000,00"
_TOTAL = "Total 51.234,56 57.345,67"


@pytest.mark.parametrize(
    ("troca", "motivo"),
    [
        # 2: produto repetido (colisão sem representação inequívoca), com o total "fechando"
        ((_TOTAL, f"{_CDB}\nTotal 91.234,56 102.345,67"), "saldos: produto repetido"),
        # 2: linha depois do total
        ((_TOTAL, f"{_TOTAL}\nLCI 88,00 88,00"), "saldos: soma dos produtos difere do total"),
        ((_TOTAL, ""), "saldos: total impresso ausente"),  # 2: sem total
        ((_TOTAL, "Total 57.345,67"), "saldos: linha com uma coluna"),  # 2: total com uma coluna
        # 3: colunas de outro ano-calendário
        (("31/12/2024 Saldo em 31/12/2025", "31/12/2023 Saldo em 31/12/2024"),
         "saldos: colunas fora do ano-calendário"),
        # 5: o dígito da conta encostado num valor com milhar por espaço: rótulo incerto
        ((_CDB, "CDB Ag 0001 CC 56789-4 140 000,00 145 000,00"),  # "4 140 000,00"?
         "valor com separador de milhar ambíguo"),
        # 3: sem o cabeçalho das colunas
        (("Produto Saldo em 31/12/2024 Saldo em 31/12/2025\n", ""),
         "saldos: cabeçalho das colunas ausente"),
    ],
)  # fmt: skip
def test_financeiro_saldos_duvidosos_vao_para_revisao(troca: tuple[str, str], motivo: str) -> None:
    texto = _financeiro().replace(*troca)
    assert texto != _financeiro()
    ext = extrair(_doc([texto]))
    assert ext.status == "revisao"
    assert any(motivo in m for m in ext.motivos), ext.motivos


def test_financeiro_colunas_invertidas_sao_mapeadas_pela_data() -> None:  # 3
    texto = (
        _financeiro()
        .replace("31/12/2024 Saldo em 31/12/2025", "31/12/2025 Saldo em 31/12/2024")
        .replace("Conta corrente 1.234,56 2.345,67", "Conta corrente 2.345,67 1.234,56")
        .replace(_CDB, "CDB 45.000,00 40.000,00")
        .replace(_TOTAL, "Total 57.345,67 51.234,56")
    )
    ext = extrair(_doc([texto]))
    assert ext.status == "ok", ext.motivos
    assert ext.valor("saldo:cdb:atual") == Decimal("45000.00")
    assert ext.valor("saldo:conta_corrente:anterior") == Decimal("1234.56")
    assert ext.valor("saldo_total:atual") == Decimal("57345.67")


def _financeiro_duas_paginas(total_exclusivos: str | None) -> DocumentoEntrada:
    p1 = (
        _financeiro()
        .replace("Rendimento líquido de aplicações financeiras 4.250,00", "Fundo Alfa 300,00")
        .replace(_IRRF_LINHA, "")
    )
    p2 = "\n".join(["Fundo Beta 100,00", *([total_exclusivos] if total_exclusivos else [])])
    return DocumentoEntrada("doc-1", "h" * 64, [PaginaEntrada(1, p1, None), PaginaEntrada(2, p2, 0.65)],
                            2025)  # fmt: skip


def test_financeiro_soma_de_varias_linhas_sem_total_vai_para_revisao() -> None:  # 4
    ext = extrair(_financeiro_duas_paginas(None))
    assert ext.status == "revisao"
    assert "rendimentos_exclusivos: soma de várias linhas sem total impresso" in ext.motivos
    assert "rendimentos_exclusivos" not in ext.campos


def test_financeiro_total_impresso_herda_a_menor_confianca_das_parcelas() -> None:  # 4
    ext = extrair(_financeiro_duas_paginas("Total 400,00"))
    assert ext.status == "revisao"
    c = ext.campos["rendimentos_exclusivos"]
    assert (c.valor, c.confianca) == (Decimal("400.00"), 0.65)
    assert any(m.startswith("rendimentos_exclusivos: confiança abaixo") for m in ext.motivos)


def test_financeiro_conta_fora_da_chave_e_dos_motivos() -> None:  # 5
    texto = _financeiro().replace(_CDB, "CDB Ag 0001 CC 56789-0 40.000,00 45.000,00")
    ext = extrair(_doc([texto]))
    assert ext.status == "ok", ext.motivos
    assert ext.valor("saldo:cdb:atual") == Decimal("45000.00")
    assert not any(ch.isdigit() for nome in ext.campos for ch in nome)
    ext = extrair(_doc([texto], ocr=0.65))  # baixa confiança: motivo com rótulo fixo
    assert ext.status == "revisao"
    assert "saldos: confiança abaixo de 0.9" in ext.motivos
    assert not any("56789" in m or "cdb" in m for m in ext.motivos), ext.motivos


def test_financeiro_proposta_com_total_errado_e_chave_extra_vai_para_revisao() -> None:  # 2 e 5
    def llm(_doc: DocumentoEntrada) -> Extracao:
        e = Extracao("doc-1", "TD-INFORME-FINANCEIRO")
        for nome, valor in [
            ("ano_calendario", 2025), ("fonte_cnpj", CNPJ), ("beneficiario", "ab" * 32),
            ("saldo:cdb:anterior", Decimal("100.00")), ("saldo:cdb:atual", Decimal("250.00")),
            ("saldo_total:anterior", Decimal("100.00")), ("saldo_total:atual", Decimal("15.00")),
            ("saldo:conta 12345-6:atual", Decimal("1.00")), ("conta 98765-4", "x"),
        ]:  # fmt: skip
            e.campos[nome] = Campo(valor, 1, "linha", 1.0)
        return e

    ext = extrair(_doc(["Extrato qualquer"]), fallback=llm)
    assert ext.status == "revisao"
    assert "saldos: soma dos produtos difere do total impresso" in ext.motivos
    texto = " ".join(ext.motivos)
    assert "12345" not in texto, ext.motivos
    assert "98765" not in texto, ext.motivos


# --------------------------------------------------- recibo: rodada 1 do Lince no #109

_CLINICA = [
    "RECIBO Nº 123",
    f"Clínica Santa Aurora Ltda. (sintética) - CNPJ {CNPJ_FMT}",
    f"Recebemos de Pagador Sintético, CPF {TOKEN_PAG}, o valor de R$ 1.200,00",
    "referente a tratamento odontológico.",
    f"Paciente: Paciente Sintético, CPF {TOKEN_PAC}",
    "Data: 10/03/2025",
]


def test_recibo_de_clinica_com_paciente_distinto() -> None:
    ext = extrair(_doc(["\n".join(_CLINICA)]))
    assert ext.status == "ok", ext.motivos
    assert (ext.valor("pagador"), ext.valor("beneficiario")) == ("01" * 32, "cd" * 32)
    assert (ext.valor("prestador"), ext.valor("natureza")) == (CNPJ, "saude")


@pytest.mark.parametrize(
    ("troca", "motivo", "proibido"),
    [
        # 6: sem o CPF do pagador, o do paciente não pode virar pagador
        ((f", CPF {TOKEN_PAG}", ""), "campo obrigatório ausente: pagador", "pagador"),
        # 6: paciente indicado sem CPF não vira o pagador
        ((f", CPF {TOKEN_PAC}", ""), "beneficiario: indicado sem CPF", "beneficiario"),
    ],
)
def test_recibo_papeis_ficam_na_propria_clausula(
    troca: tuple[str, str], motivo: str, proibido: str
) -> None:
    ext = extrair(_doc(["\n".join(_CLINICA).replace(*troca)]))
    assert ext.status == "revisao"
    assert motivo in ext.motivos, ext.motivos
    assert proibido not in ext.campos


@pytest.mark.parametrize(
    "segunda_via",
    [
        "\n".join(_CLINICA).replace("1.200,00", "1.850,00"),  # 7: valores divergentes
        "\n".join(_CLINICA).replace("10/03/2025", "11/03/2025"),  # 7: datas divergentes
    ],
)
def test_recibo_vias_divergentes_vao_para_revisao(segunda_via: str) -> None:
    ext = extrair(_doc(["\n".join(_CLINICA), segunda_via]))
    assert ext.status == "revisao"
    assert any("ocorrências com valores diferentes" in m for m in ext.motivos), ext.motivos


def test_recibo_vias_identicas_passam_e_valor_do_titulo_diferente_nao() -> None:  # 7
    assert extrair(_doc(["\n".join(_CLINICA)] * 2)).status == "ok"
    titulo = "\n".join(_CLINICA).replace("RECIBO Nº 123", "RECIBO Nº 123 - R$ 1.500,00")
    ext = extrair(_doc([titulo]))
    assert ext.status == "revisao"
    assert "valor: ocorrências com valores diferentes" in ext.motivos


@pytest.mark.parametrize(
    ("troca", "motivo"),
    [
        # 8: a assinatura não decide a natureza
        (("referente a tratamento odontológico.", "Referente a serviços prestados\n"
          "Assinatura do médico responsável"), "campo obrigatório ausente: natureza"),
        # 8: sem "referente", o nome da clínica não decide
        (("referente a tratamento odontológico.", "Clínica Médica"),
         "campo obrigatório ausente: natureza"),
        (("tratamento odontológico", "consulta e mensalidade escolar"), "natureza: ambígua"),
    ],
)  # fmt: skip
def test_recibo_natureza_so_pela_clausula_do_servico(troca: tuple[str, str], motivo: str) -> None:
    ext = extrair(_doc(["\n".join(_CLINICA).replace(*troca)]))
    assert ext.status == "revisao"
    assert motivo in ext.motivos, ext.motivos


# ---------------------------------------------------- rodada 2 do Lince no #109

_IRRF_OCR = "Imposto de renda retido na fonte: R$ {}"


@pytest.mark.parametrize("corrompido", ["7S0,00", "1.2O5,25", "750,0O", "18 7S0,00"])
def test_financeiro_valor_com_letra_nos_digitos_vai_para_revisao_sem_campo(corrompido: str) -> None:
    ext = extrair(
        _doc([_financeiro().replace(_IRRF_LINHA, _IRRF_OCR.format(corrompido))], ocr=0.98)
    )
    assert ext.status == "revisao"
    assert "irrf: valor ilegível" in ext.motivos, ext.motivos
    assert "irrf" not in ext.campos
    ext = extrair(_doc([_financeiro().replace(_CDB, f"CDB 40.000,00 {corrompido}")]))
    assert ext.status == "revisao"
    assert "saldos: valor ilegível" in ext.motivos, ext.motivos
    assert "saldo:cdb:atual" not in ext.campos


@pytest.mark.parametrize("valido", ["18 750,00", "18.750,00"])
def test_financeiro_irrf_valido_com_dois_pontos_continua_lido(valido: str) -> None:
    ext = extrair(
        _doc([_financeiro().replace(_IRRF_LINHA, f"Imposto de renda retido na fonte:{valido}")])
    )
    assert ext.status == "ok", ext.motivos
    assert ext.valor("irrf") == Decimal("18750.00")


@pytest.mark.parametrize("corrompido", ["7S0,00", "1.2O5,25"])
def test_informe_pj_darf_e_recibo_nao_aproveitam_sufixo_de_valor_corrompido(
    corrompido: str,
) -> None:
    pj = "\n".join(_informe()).replace("18.000,50", corrompido)
    ext = extrair(_doc([pj]))
    assert ext.status == "revisao"
    assert "imposto_retido" not in ext.campos
    ext = extrair(
        _doc([_darf().replace("08 VALOR DA MULTA 200,00", f"08 VALOR DA MULTA {corrompido}")])
    )
    assert ext.status == "revisao"
    assert "multa: valor não encontrado na linha" in ext.motivos, ext.motivos
    assert "multa" not in ext.campos
    recibo = "\n".join(_CLINICA).replace("1.200,00", corrompido)
    ext = extrair(_doc([recibo]))
    assert ext.status == "revisao"
    assert "valor: valor ilegível" in ext.motivos, ext.motivos
    assert "valor" not in ext.campos
    # um valor bom em outra via não salva o token corrompido
    ext = extrair(_doc(["\n".join(_CLINICA), recibo]))
    assert ext.status == "revisao"


def test_financeiro_itens_numerados_nos_quadros_2_e_3_e_quarto_quadro_fora() -> None:
    texto = (
        _financeiro()
        .replace("Rendimentos de poupança 500,00", "01. Rendimentos de poupança 500,00")
        .replace("Total 500,00", "02. Total 500,00")
        .replace(
            "Rendimento líquido de aplicações financeiras 4.250,00",
            "01. Rendimento líquido de aplicações financeiras 4.250,00",
        )
        .replace(_IRRF_LINHA, "02. " + _IRRF_LINHA)
    ) + "\n4 - INFORMAÇÕES COMPLEMENTARES\nValor bloqueado judicialmente 100,00"
    ext = extrair(_doc([texto]))
    assert ext.status == "ok", ext.motivos
    assert ext.valor("rendimentos_isentos") == Decimal("500.00")
    assert ext.valor("rendimentos_exclusivos") == Decimal("4250.00")  # o quarto quadro não soma
    assert ext.valor("irrf") == Decimal("750.00")


# ------------------------------------ rodada 4 (dirigida): milhar com OCR corrompido

_OCR = {"0": "O", "1": "l", "2": "Z", "3": "B", "4": "A", "5": "S", "6": "G", "7": "T",
        "8": "B", "9": "g"}  # fmt: skip


@pytest.mark.parametrize(
    ("linha", "corrompida"),
    [
        ("Rendimento líquido de aplicações financeiras 4.250,00",
         "Rendimento líquido de aplicações financeiras 2O 932,93"),
        (_IRRF_LINHA, "Imposto de renda retido na fonte R$ 1O 000,00"),
        (_IRRF_LINHA, "Imposto de renda retido na fonte 1 2O0 000,00"),
        (_CDB, "CDB 40.000,00 Z 932,93"),
    ],
)  # fmt: skip
def test_grupo_de_milhar_corrompido_antes_do_espaco_vai_para_revisao(
    linha: str, corrompida: str
) -> None:
    ext = extrair(_doc([_financeiro().replace(linha, corrompida)], ocr=0.98))
    assert ext.status == "revisao"
    assert any("valor ilegível" in m for m in ext.motivos), ext.motivos
    pj = "\n".join(_informe(irrf="R$ 4O 765,13"))
    ext = extrair(_doc([pj], ocr=0.98))
    assert ext.status == "revisao"
    assert "imposto_retido" not in ext.campos


@pytest.mark.parametrize("valor", ["20 932,93", "20.932,93", "R$ 20 932,93"])
def test_controles_de_milhar_valido_e_rotulos_continuam_lidos(valor: str) -> None:
    ext = extrair(
        _doc([_financeiro().replace(_IRRF_LINHA, f"Imposto de renda retido na fonte {valor}")])
    )
    assert ext.status == "ok", ext.motivos
    assert ext.valor("irrf") == Decimal("20932.93")
    produtos = (
        _financeiro()
        .replace("Produto Saldo", "Produto Saldo")
        .replace(_CDB, "Fundo DI 40 000,00 45 000,00")
    )
    ext = extrair(_doc([produtos]))
    assert ext.status == "ok", ext.motivos  # "DI" é nome de produto, não grupo de milhar
    assert ext.valor("saldo:fundo_di:atual") == Decimal("45000.00")
    assert extrair(_doc([_darf()])).status == "ok"  # "DL - 1.025/69" continua rótulo


def _entrada(doc: DocSintetico, paginas: list[list[str]]) -> DocumentoEntrada:
    return DocumentoEntrada(
        doc.nome, "h" * 64,
        [PaginaEntrada(n, pseudonimizar_texto("\n".join(p), CHAVE_PROPRIEDADE), doc.confianca_ocr)
         for n, p in enumerate(paginas, start=1)],
        doc.ano_calendario,
    )  # fmt: skip


@pytest.mark.parametrize("semente", [7, 11, 23])
def test_propriedade_erro_de_ocr_em_cada_posicao_de_cada_valor_vai_para_revisao(
    semente: int,
) -> None:
    """Para cada valor do gerador, na linha de onde o campo saiu (proveniência), trocar CADA
    dígito pela letra que o OCR confunde dá sempre revisão e nunca ``ok`` com outro valor
    (ponto ou espaço como milhar). O valor da ata é informativo: fica de fora, sem revisão."""
    casos = 0
    for doc in lote(3, semente=semente):
        if doc.esperado != "ok":
            continue
        base = extrair(_entrada(doc, doc.paginas))
        assert base.status == "ok", doc.nome
        for nome, valor in doc.gabarito.items():
            if not isinstance(valor, Decimal) or nome not in base.campos:
                continue
            c = base.campos[nome]
            p = c.pagina - 1
            i = next(  # a linha crua cuja versão lida (pseudonimizada, NFKC) é o trecho
                j for j, linha in enumerate(doc.paginas[p])
                if " ".join(pseudonimizar_texto(linha, CHAVE_PROPRIEDADE).split()) == c.trecho
            )  # fmt: skip
            for alvo in {brl(valor, "."), brl(valor, " ")}:
                padrao = re.compile(rf"(?<![\d.,])(?<!\d ){re.escape(alvo)}(?!\d)")
                if (m := padrao.search(doc.paginas[p][i])) is None:
                    continue
                for k, ch in enumerate(alvo):
                    if not ch.isdigit():
                        continue
                    paginas = [list(x) for x in doc.paginas]
                    linha = paginas[p][i]
                    paginas[p][i] = linha[: m.start() + k] + _OCR[ch] + linha[m.start() + k + 1 :]
                    ext = extrair(_entrada(doc, paginas))
                    status = "ok" if doc.tipo == "TD-ATA-APROVACAO-LUCROS" else "revisao"
                    assert ext.status == status, (doc.nome, nome, paginas[p][i])
                    assert ext.valor(nome) in (None, valor), (doc.nome, nome, paginas[p][i])
                    casos += 1
    assert casos > 300, casos


def test_letra_solta_antes_de_grupo_de_milhar_e_ambigua_e_vai_para_revisao() -> None:
    # "Fundo A 300,00" pode ser "Fundo 4 300,00" com o 4 lido como A: na dúvida, revisão.
    texto = _financeiro().replace(
        "Rendimento líquido de aplicações financeiras 4.250,00", "Fundo A 300,00"
    )
    ext = extrair(_doc([texto]))
    assert ext.status == "revisao"
    assert "rendimentos_exclusivos" not in ext.campos


# ------------------------------------------------------ consultas do e-CAC (#132)

CNPJ2 = cnpj_sintetico("teste-extrator-2")
CNPJ2_FMT = f"{CNPJ2[:2]}.{CNPJ2[2:5]}.{CNPJ2[5:8]}/{CNPJ2[8:12]}-{CNPJ2[12:]}"


def _fontes(*linhas: str, total: str = "Total 300.000,00 60.000,00 25.000,00 2.000,00") -> str:
    return "\n".join([
        "Receita Federal do Brasil - e-CAC",
        "RENDIMENTOS INFORMADOS POR FONTES PAGADORAS",
        "Ano-calendário: 2025",
        f"Beneficiário: Titular Sintético CPF {TOKEN}",
        "Linha CNPJ da fonte pagadora Rendimento tributável IRRF 13º salário IRRF sobre o 13º",
        *(linhas or (f"01 {CNPJ_FMT} 200.000,00 40.000,00 16.666,67 1.500,00",
                     f"02 {CNPJ2_FMT} 100.000,00 20.000,00 8.333,33 500,00")),
        total,
    ])  # fmt: skip


def test_relatorio_de_fontes_por_linha() -> None:
    ext = extrair(_doc([_fontes()]))
    assert (ext.tipo_codigo, ext.status) == ("TD-RELATORIO-FONTES-PAGADORAS", "ok"), ext.motivos
    assert ext.valor("fonte_cnpj:01") == CNPJ
    assert ext.valor("rendimento:02") == Decimal("100000.00")
    assert ext.valor("irrf_decimo_terceiro:01") == Decimal("1500.00")
    assert ext.valor("beneficiario") == "ab" * 32


@pytest.mark.parametrize(
    ("linhas", "motivo"),
    [
        ((f"01 {CNPJ_FMT} 200.000,00 40.000,00 16.666,67 1.500,00",
          f"01 {CNPJ2_FMT} 100.000,00 20.000,00 8.333,33 500,00"), "linhas: linha repetida"),
        ((f"01 {CNPJ_FMT} 200.000,00 40.000,00 16.666,67",
          f"02 {CNPJ2_FMT} 100.000,00 20.000,00 8.333,33 500,00"),
         "linhas: linha sem as quatro colunas"),
        ((f"01 {CNPJ_FMT[:-1]}{(int(CNPJ_FMT[-1]) + 1) % 10} 200.000,00 40.000,00 16.666,67 1.500,00",
          f"02 {CNPJ2_FMT} 100.000,00 20.000,00 8.333,33 500,00"), "linhas: CNPJ inválido"),
        ((f"01 {CNPJ_FMT} 200.000,00 40.000,00 16.666,67 1.500,00",
          f"02 {CNPJ2_FMT} 100.000,00 20.000,00 8.333,33 5OO,00"), "linhas: valor ilegível"),
    ],
)  # fmt: skip
def test_relatorio_de_fontes_duvidoso_vai_para_revisao(
    linhas: tuple[str, ...], motivo: str
) -> None:
    ext = extrair(_doc([_fontes(*linhas)]))
    assert ext.status == "revisao"
    assert motivo in ext.motivos, ext.motivos
    assert not any(CNPJ in m or "16.666" in m for m in ext.motivos)  # rótulo fixo


def _relacao(*linhas: str, total: str = "Total 1.500,00") -> str:
    return "\n".join([
        "Receita Federal do Brasil - e-CAC",
        "RELAÇÃO DE PAGAMENTOS - DOCUMENTOS DE ARRECADAÇÃO",
        f"Contribuinte: Contribuinte Sintético CPF {TOKEN}",
        "Período de arrecadação: 01/01/2025 a 31/12/2025",
        "Linha Número do documento Código Período de apuração Arrecadação Valor total",
        *(linhas or ("01 07.01.26123.4567890-1 0190 31/03/2025 30/04/2025 1.000,00",
                     "02 07.01.26123.4567891-3 0190 31/03/2025 30/04/2025 500,00")),
        total,
    ])  # fmt: skip


def test_relacao_de_darfs_por_linha_e_duplicidade_com_numeros_diferentes() -> None:
    ext = extrair(_doc([_relacao()]))
    assert (ext.tipo_codigo, ext.status) == ("TD-RELACAO-DARFS", "ok"), ext.motivos
    assert ext.valor("codigo_receita:01") == ext.valor("codigo_receita:02") == "0190"
    assert ext.valor("numero_documento:02") == "07012612345678913"
    assert ext.valor("periodo_apuracao:01") == date(2025, 3, 31)
    assert ext.valor("valor_total:01") == Decimal("1000.00")
    assert ext.valor("ano_calendario") == 2025


@pytest.mark.parametrize(
    ("troca", "motivo"),
    [
        (("Total 1.500,00", "Total 1.600,00"), "linhas: soma das linhas difere do total impresso"),
        (("30/04/2025 500,00", "15/01/2026 500,00"), "linhas: arrecadação fora do período da relação"),
        (("02 07.01.26123.4567891-3", "01 07.01.26123.4567891-3"), "linhas: linha repetida"),
        (("31/03/2025 30/04/2025 1.000,00", "31/05/2025 30/04/2025 1.000,00"),
         "linhas: período de apuração posterior à arrecadação"),
    ],
)  # fmt: skip
def test_relacao_de_darfs_duvidosa_vai_para_revisao(troca: tuple[str, str], motivo: str) -> None:
    ext = extrair(_doc([_relacao().replace(*troca)]))
    assert ext.status == "revisao"
    assert motivo in ext.motivos, ext.motivos


# ------------------------------------------------- e-CAC: rodada 1 do Lince no #138

_D1 = "01 07.01.26123.4567890-1 0190 31/03/2025 30/04/2025 1.000,00"
_D2 = "02 07.01.26123.4567891-3 0190 31/03/2025 30/04/2025 500,00"


def test_relacao_com_o_mesmo_numero_em_duas_linhas_vai_para_revisao() -> None:  # item 1
    repetido = _D2.replace("07.01.26123.4567891-3", "07.01.26123.4567890-1")
    ext = extrair(_doc([_relacao(_D1, repetido)]))
    assert ext.status == "revisao"
    assert "linhas: número de documento repetido" in ext.motivos
    # controle: mesmo código, período e valor, números diferentes, é duplicidade (V03)
    igual = _D2.replace("500,00", "1.000,00")
    ext = extrair(_doc([_relacao(_D1, igual, total="Total 2.000,00")]))
    assert ext.status == "ok", ext.motivos
    assert ext.valor("valor_total:01") == ext.valor("valor_total:02")


def test_relacao_que_cruza_o_ano_vai_para_revisao() -> None:  # item 2
    texto = (
        _relacao()
        .replace("31/12/2025", "31/12/2026")
        .replace("30/04/2025 500,00", "15/01/2026 500,00")
    )
    ext = extrair(_doc([texto]))
    assert ext.status == "revisao"
    assert "período de arrecadação fora de um ano-calendário" in ext.motivos
    # controle: apuração de dezembro paga em janeiro, na relação do ano do pagamento
    dezembro = _relacao("01 07.01.26123.4567890-1 0190 31/12/2024 30/01/2025 1.000,00", _D2)
    assert extrair(_doc([dezembro])).status == "ok"


@pytest.mark.parametrize(
    ("texto", "motivo"),
    [
        (_fontes(f"01 {CNPJ_FMT}", f"02 {CNPJ2_FMT} 100.000,00 20.000,00 8.333,33 500,00",
                 total="Total 100.000,00 20.000,00 8.333,33 500,00"),
         "linhas: linha fora do formato"),
        (_relacao("01 07.01.26123.4567890-1 0190", _D2, total="Total 500,00"),
         "linhas: linha fora do formato"),
    ],
)  # fmt: skip
def test_linha_truncada_nunca_some_do_esperado(texto: str, motivo: str) -> None:  # item 3
    ext = extrair(_doc([texto]))
    assert ext.status == "revisao"
    assert motivo in ext.motivos, ext.motivos


@pytest.mark.parametrize("indice", ["01", "01   "])
def test_so_o_indice_da_linha_tambem_vai_para_revisao_sem_fatos(indice: str) -> None:
    from irpf_ai.agents.extrator.grafo import mapear
    from irpf_ai.graph.membros import Membros

    membros = Membros("SINT-CT-900", 2025, True, frozenset({"ab" * 32}))
    fontes = _fontes(indice, f"02 {CNPJ2_FMT} 100.000,00 20.000,00 8.333,33 500,00",
                     total="Total 100.000,00 20.000,00 8.333,33 500,00")  # fmt: skip
    relacao = _relacao(indice, _D2, total="Total 500,00")
    for texto in (fontes, relacao):
        ext = extrair(_doc([texto]))
        assert ext.status == "revisao", ext.motivos
        assert "linhas: linha fora do formato" in ext.motivos
        assert mapear(ext, documento="cd" * 32, membros=membros).nos == []


@pytest.mark.parametrize("campo_data", ["periodo_apuracao:01", "data_arrecadacao:01"])
def test_proposta_da_relacao_com_data_de_tipo_errado_vai_para_revisao(campo_data: str) -> None:
    def llm(_doc: DocumentoEntrada) -> Extracao:
        e = Extracao("doc-1", "TD-RELACAO-DARFS")
        for nome, valor in [
            ("ano_calendario", 2025), ("contribuinte", "ab" * 32),
            ("arrecadacao_inicio", date(2025, 1, 1)), ("arrecadacao_fim", date(2025, 12, 31)),
            ("numero_documento:01", "07012612345678901"), ("codigo_receita:01", "0190"),
            ("periodo_apuracao:01", date(2025, 3, 31)), ("data_arrecadacao:01", date(2025, 4, 30)),
            ("valor_total:01", Decimal("10.00")), ("total:valor_total", Decimal("10.00")),
        ]:  # fmt: skip
            e.campos[nome] = Campo(valor, 1, "linha", 1.0)
        e.campos[campo_data] = Campo("31/03/2025", 1, "linha", 1.0)  # texto, não data
        return e

    ext = extrair(_doc(["Extrato qualquer"]), fallback=llm)
    assert ext.status == "revisao"
    assert "linhas: data inválida" in ext.motivos


def test_proposta_da_relacao_sem_os_campos_da_linha_vai_para_revisao() -> None:  # sugestão 4
    def llm(_doc: DocumentoEntrada) -> Extracao:
        e = Extracao("doc-1", "TD-RELACAO-DARFS")
        for nome, valor in [
            ("ano_calendario", 2025), ("contribuinte", "ab" * 32),
            ("arrecadacao_inicio", date(2025, 1, 1)), ("arrecadacao_fim", date(2025, 12, 31)),
            ("codigo_receita:01", "0190"), ("valor_total:01", Decimal("10.00")),
            ("total:valor_total", Decimal("10.00")),
        ]:  # fmt: skip
            e.campos[nome] = Campo(valor, 1, "linha", 1.0)
        return e

    ext = extrair(_doc(["Extrato qualquer"]), fallback=llm)
    assert ext.status == "revisao"
    assert "linhas: linha incompleta" in ext.motivos
