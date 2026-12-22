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
        ({"cnpj": CNPJ_FMT[:-1] + str((int(CNPJ_FMT[-1]) + 1) % 10)}, 2025, "CNPJ da fonte"),
        ({"benef": "529.982.247-24"}, 2025, "CPF do beneficiário não pseudonimizado"),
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
        ({"contrib": "529.982.247-24"}, "CPF do contribuinte não pseudonimizado"),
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
