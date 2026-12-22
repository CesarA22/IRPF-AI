from __future__ import annotations

import re
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest

from irpf_ai.pipelines.declaracao.parser import dinheiro, extrair
from tests.unit.pipelines.declaracao_sintetica import DeclaracaoSintetica, brl, completa


def test_formato_monetario_ida_e_volta() -> None:
    for v in ("0.00", "1.00", "1234.56", "1000000.00", "-42.10"):
        assert dinheiro(brl(Decimal(v))) == Decimal(v)


def test_extrai_todas_as_fichas_e_valida_pelos_totais() -> None:
    d = extrair(completa().pdf())
    assert d.status == "ok", d.divergencias
    assert (d.exercicio, d.ano_calendario) == (2026, 2025)
    assert d.cpf == "529.982.247-25"
    assert d.nascimento == "01/01/1970"
    assert [x.codigo for x in d.dependentes] == ["21"]
    assert [r.cnpj for r in d.rendimentos_pj] == ["11.222.333/0001-81", "11.444.777/0001-61"]
    assert d.rendimentos_pj[0].imposto_retido == Decimal("18000.50")
    assert [p.valor_pago for p in d.pagamentos] == [Decimal("3200.00")]
    assert [(b.grupo, b.codigo) for b in d.bens] == [("01", "11"), ("04", "02"), ("07", "01")]
    assert d.bens[2].pais_codigo == "249"
    assert d.bens[1].saldo_atual == Decimal("78150.40")
    assert d.dividas[0].pago_no_ano == Decimal("41000.00")
    assert d.totais["bens"] == [Decimal("1322400.00"), Decimal("1383450.40")]


def test_discriminacao_longa_e_juntada() -> None:
    d = extrair(completa().pdf())
    apto = d.bens[0].discriminacao
    assert apto.startswith("Apartamento residencial")
    assert apto.endswith("matrícula 12345")
    assert "contrato sintético 999" in d.dividas[0].discriminacao


def test_tabela_que_atravessa_paginas_tem_proveniencia_por_pagina() -> None:
    sint = completa()
    sint.bens = [
        (
            f"{1 + i % 5:02d}",
            "99",
            f"Bem sintético número {i} com descrição curta",
            "105 - BRASIL",
            Decimal(i),
            Decimal(2 * i),
        )
        for i in range(1, 31)
    ]
    d = extrair(sint.pdf(linhas_por_pagina=25))
    assert d.status == "ok", d.divergencias
    assert len(d.bens) == 30
    assert len({b.pagina for b in d.bens}) > 1  # cabeçalho/rodapé repetidos não atrapalham


@pytest.mark.parametrize(
    ("ficha", "adulterado"),
    [
        ("bens", [Decimal("1322400.00"), Decimal("1383450.41")]),  # um centavo
        (
            "rendimentos_pj",
            [
                Decimal("144000.00"),
                Decimal("9000.00"),
                Decimal("18360.50"),
                Decimal("10000.00"),
                Decimal("0.00"),
            ],
        ),
        ("dividas", [Decimal("410000.00"), Decimal("382500.00")]),  # coluna faltando
    ],
)
def test_total_divergente_vai_para_revisao(ficha: str, adulterado: list[Decimal]) -> None:
    sint = completa()
    sint.totais_adulterados[ficha] = adulterado
    d = extrair(sint.pdf())
    assert d.status == "revisao"
    assert any(x.startswith(ficha) for x in d.divergencias)


def test_total_ausente_vai_para_revisao() -> None:
    sint = completa()
    sint.sem_total.add("pagamentos")
    d = extrair(sint.pdf())
    assert d.status == "revisao"
    assert "pagamentos: total ausente" in d.divergencias


def test_linha_que_nao_casa_com_o_layout_vai_para_revisao() -> None:
    sint = completa()
    sint.dependentes.append(("22", "Linha fora do padrão sem data nem CPF", "", ""))
    d = extrair(sint.pdf())
    assert d.status == "revisao"
    assert "dependentes" in str(d.divergencias)


def test_cpf_invalido_vai_para_revisao_sem_citar_o_valor() -> None:
    sint = completa()
    sint.cpf = "123.456.789-00"
    d = extrair(sint.pdf())
    assert d.status == "revisao"
    assert all("123.456.789-00" not in x for x in d.divergencias)


def test_pdf_sem_camada_de_texto() -> None:
    from io import BytesIO

    from reportlab.pdfgen import canvas

    buffer = BytesIO()
    c = canvas.Canvas(buffer)
    c.rect(50, 50, 200, 200, fill=1)  # só desenho, como uma página tarjada/escaneada
    c.showPage()
    c.save()
    d = extrair(buffer.getvalue())
    assert d.status == "sem_texto"
    assert d.paginas_sem_texto == [1]


def test_titulo_desconhecido_nao_descarta_dados_em_silencio() -> None:
    sint = completa()
    linhas = sint.linhas()
    i = linhas.index("DEPENDENTES")
    linhas[i] = "DEPENDENTES E ALIMENTANDOS DO TITULAR"  # título que o layout não conhece
    sint.linhas = lambda: linhas  # type: ignore[method-assign]
    d = extrair(sint.pdf())
    assert d.status == "revisao"
    assert d.linhas_nao_lidas.get("fora_de_ficha") == 1


def test_cli_de_calibracao_nao_expoe_dado_pessoal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    from irpf_ai.pipelines.__main__ import main

    boa, ruim = completa(), completa()
    ruim.totais_adulterados["bens"] = [Decimal("1.00"), Decimal("2.00")]
    (tmp_path / "Contribuinte Sintetico 2026.pdf").write_bytes(boa.pdf())
    (tmp_path / "outra.pdf").write_bytes(ruim.pdf())
    assert main(["declaracoes", "--pasta", str(tmp_path)]) == 0
    texto = capsys.readouterr().out
    saida = json.loads(texto)
    assert saida["por_status"] == {"ok": 1, "revisao": 1}
    for proibido in ("529.982.247-25", "Contribuinte Sint", "Lúmen", "Apartamento"):
        assert proibido not in texto


# ------------------------------------------------- review 6450764270 do #72 (Lince)


def _com_linhas(sint: DeclaracaoSintetica, troca: Callable[[list[str]], list[str]]) -> bytes:
    linhas = troca(sint.linhas())
    sint.linhas = lambda: linhas  # type: ignore[method-assign]
    return sint.pdf()


def test_cpf_de_beneficiario_de_pagamento_e_validado() -> None:
    sint = completa()
    sint.pagamentos.append(
        ("21", "Pessoa sintética", "123.456.789-00", [Decimal("0.00"), Decimal("0.00")])
    )
    d = extrair(sint.pdf())
    assert d.status == "revisao"
    assert "CPF com dígito verificador inválido" in d.divergencias


def test_item_incompleto_nao_vira_continuacao_da_discriminacao() -> None:
    def bem_sem_um_saldo(linhas: list[str]) -> list[str]:
        i = linhas.index("Localização (País): 249 - ESTADOS UNIDOS")
        return [*linhas[: i + 1], "02 01 Bem incompleto 0,00", *linhas[i + 1 :]]

    def divida_sem_valor_pago(linhas: list[str]) -> list[str]:
        i = next(n for n, x in enumerate(linhas) if x.startswith("11 Financiamento"))
        return [*linhas[: i + 1], "12 Dívida incompleta 0,00 0,00", *linhas[i + 1 :]]

    for troca in (bem_sem_um_saldo, divida_sem_valor_pago):
        d = extrair(_com_linhas(completa(), troca))
        assert d.status == "revisao", troca.__name__
        assert d.linhas_nao_lidas, troca.__name__
    # a discriminação em várias linhas continua aceita (regressão)
    assert extrair(completa().pdf()).bens[0].discriminacao.endswith("matrícula 12345")


def test_titulo_desconhecido_depois_da_identificacao() -> None:
    def outros(linhas: list[str]) -> list[str]:
        i = linhas.index("Data de Nascimento: 01/01/1970")
        return [
            *linhas[: i + 1],
            "RENDIMENTOS (OUTROS)",
            "Aluguel sintético 1.234,56",
            *linhas[i + 1 :],
        ]

    d = extrair(_com_linhas(completa(), outros))
    assert d.status == "revisao"
    assert d.linhas_nao_lidas.get("fora_de_ficha") == 1


def test_valor_na_identificacao_vai_para_revisao() -> None:
    def valor(linhas: list[str]) -> list[str]:
        i = linhas.index("Data de Nascimento: 01/01/1970")
        return [*linhas[: i + 1], "Rendimento sem título 9.999,99", *linhas[i + 1 :]]

    d = extrair(_com_linhas(completa(), valor))
    assert d.status == "revisao"
    assert d.linhas_nao_lidas.get("identificacao") == 1


def test_pdf_textual_sem_ficha_reconhecida_nao_e_ok() -> None:
    sint = DeclaracaoSintetica()
    pdf = _com_linhas(sint, lambda _: ["Um documento qualquer", "sem nenhuma ficha da declaração"])
    d = extrair(pdf)
    assert d.status == "revisao"
    assert "nenhuma ficha reconhecida" in d.divergencias


def test_dois_totais_na_mesma_ficha_vao_para_revisao() -> None:
    def total_duplo(linhas: list[str]) -> list[str]:
        i = next(n for n, x in enumerate(linhas) if x.startswith("TOTAL 1.322.400,00"))
        return [*linhas[:i], "TOTAL 1,00", *linhas[i:]]

    d = extrair(_com_linhas(completa(), total_duplo))
    assert d.status == "revisao"
    assert "bens: mais de um TOTAL" in d.divergencias


def test_divergencia_nao_cita_montantes() -> None:
    sint = completa()
    sint.totais_adulterados["bens"] = [Decimal("777.77"), Decimal("888.88")]
    d = extrair(sint.pdf())
    assert d.status == "revisao"
    assert not any(re.search(r"\d,\d{2}|\d\.\d{2}", x) for x in d.divergencias)


def test_cli_nao_expoe_caminho_nem_erro_bruto(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from irpf_ai.pipelines.__main__ import main

    pii = "Fulano de Tal 529.982.247-25"
    with pytest.raises(SystemExit) as erro:
        main(["declaracoes", "--pasta", str(tmp_path / pii)])
    assert pii not in str(erro.value)
    pasta = tmp_path / pii
    pasta.mkdir()
    (pasta / f"{pii}.pdf").write_bytes(b"isto nao e um pdf")
    assert main(["declaracoes", "--pasta", str(pasta)]) == 0
    saida = capsys.readouterr()
    assert '"erro_leitura"' in saida.out
    assert pii not in saida.out + saida.err
