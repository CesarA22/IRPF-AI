"""Leitor do arquivo do programa IRPF (.DBK). Só DBK SINTÉTICO, gerado pelo mesmo leiaute."""

from __future__ import annotations

import dataclasses
from decimal import Decimal
from pathlib import Path

import pytest

from irpf_ai.pipelines.declaracao.dbk import (
    CAMPOS,
    LARGURAS,
    QT_TOTAL,
    Campo,
    campo_t9,
    ler_dbk,
)
from irpf_ai.pipelines.declaracao.parser import DeclaracaoExtraida, extrair
from irpf_ai.pipelines.declaracao.sintetica import DeclaracaoSintetica, completa


def _linhas(dbk: bytes) -> list[str]:
    return dbk.decode("latin-1").split("\r\n")[:-1]


def _junta(linhas: list[str], fim: str = "\r\n") -> bytes:
    return (fim.join(linhas) + fim).encode("latin-1")


def _poe(linha: str, campo: Campo, texto: str) -> str:
    i = campo.inicio - 1
    return linha[:i] + texto.ljust(campo.tamanho)[: campo.tamanho] + linha[i + campo.tamanho :]


def _indice(linhas: list[str], reg: str) -> int:
    return next(n for n, x in enumerate(linhas) if x[:2] == reg)


def _com_qt(linhas: list[str], reg: str, q: int) -> None:
    linhas[-1] = _poe(linhas[-1], campo_t9(reg), str(q).zfill(5))
    linhas[-1] = _poe(linhas[-1], QT_TOTAL, str(sum(1 for x in linhas[:-1] if x)).zfill(6))


def test_campos_cabem_no_registro_e_nao_se_sobrepoem() -> None:
    for reg, campos in CAMPOS.items():
        ocupado: set[int] = set()
        for nome, c in campos.items():
            faixa = set(range(c.inicio, c.inicio + c.tamanho))
            assert max(faixa) <= LARGURAS[reg], (reg, nome)
            assert not faixa & ocupado, (reg, nome)
            ocupado |= faixa
        if reg != "IR":
            assert not ocupado & set(range(1, 14)), reg  # código + CPF do declarante
    assert campo_t9("92").inicio + 5 <= LARGURAS["T9"]


def test_le_todas_as_fichas_e_valida_pelo_proprio_arquivo() -> None:
    d = ler_dbk(completa().dbk())
    assert d.status == "ok", d.divergencias
    assert (d.exercicio, d.ano_calendario) == (2026, 2025)
    assert d.cpf == "529.982.247-25"
    assert d.nascimento == "01/01/1970"
    assert [(x.codigo, x.cpf) for x in d.dependentes] == [("21", "111.444.777-35")]
    assert [r.cnpj for r in d.rendimentos_pj] == ["11.222.333/0001-81", "11.444.777/0001-61"]
    assert d.rendimentos_pj[0].imposto_retido == Decimal("18000.50")
    assert [(p.documento, p.valor_pago) for p in d.pagamentos] == [
        ("11.222.333/0001-81", Decimal("3200.00"))
    ]
    assert [(b.grupo, b.codigo, b.pais_codigo) for b in d.bens] == [
        ("01", "11", "105"),
        ("04", "02", "105"),
        ("07", "01", "249"),
    ]
    assert d.bens[0].discriminacao.endswith("matrícula 12345")
    assert d.dividas[0].pago_no_ano == Decimal("41000.00")
    assert d.totais["bens"] == [Decimal("1322400.00"), Decimal("1383450.40")]


def _sem_origem(d: DeclaracaoExtraida, ficha: str) -> list[dict[str, object]]:
    fora = {"pagina", "relacao", "pais_nome"}  # origem e rótulos que só a impressão tem
    return [
        {k: v for k, v in dataclasses.asdict(x).items() if k not in fora} for x in getattr(d, ficha)
    ]


@pytest.mark.parametrize(
    "ficha", ["dependentes", "rendimentos_pj", "pagamentos", "bens", "dividas"]
)
def test_mesma_declaracao_em_dbk_e_em_pdf_da_os_mesmos_itens(ficha: str) -> None:
    dec = completa()
    assert _sem_origem(ler_dbk(dec.dbk()), ficha) == _sem_origem(extrair(dec.pdf()), ficha)


def test_registro_conhecido_nao_lido_e_contado_sem_revisao() -> None:
    linhas = _linhas(completa().dbk())
    cpf = linhas[1][2:13]
    extra = ("23" + cpf).ljust(LARGURAS["23"])
    linhas.insert(2, extra)
    _com_qt(linhas, "23", 1)
    d = ler_dbk(_junta(linhas))
    assert d.status == "ok", d.divergencias
    assert d.registros_ignorados == {"23": 1}


def test_total_do_registro_20_adulterado_vai_para_revisao() -> None:
    dec = completa()
    dec.totais_adulterados = {"bens": [Decimal("1322400.00"), Decimal("1383450.41")]}
    d = ler_dbk(dec.dbk())
    assert d.status == "revisao"
    assert d.divergencias == ["bens.saldo_atual: soma dos itens difere do registro 20"]


def test_sem_registro_20_nao_confere_totais_e_vai_para_revisao() -> None:
    dec = completa()
    dec.sem_total = {"bens"}
    d = ler_dbk(dec.dbk())
    assert d.status == "revisao"
    assert any("registro 20 ausente" in x for x in d.divergencias)


def test_linha_truncada_vai_para_revisao_sem_inventar_item() -> None:
    linhas = _linhas(completa().dbk())
    i = next(n for n, x in enumerate(linhas) if x[:2] == "27")
    linhas[i] = linhas[i][:-1]
    d = ler_dbk(_junta(linhas))
    assert d.status == "revisao"
    assert len(d.bens) == 2
    assert f"linha {i + 1}: registro 27: largura fora do leiaute" in d.divergencias


def test_trailer_com_quantidade_errada_vai_para_revisao() -> None:
    linhas = _linhas(completa().dbk())
    linhas.pop(next(n for n, x in enumerate(linhas) if x[:2] == "26"))
    d = ler_dbk(_junta(linhas))
    assert d.status == "revisao"
    assert d.divergencias == [
        "T9: total de registros difere do arquivo",
        "T9: quantidade do registro 26 difere do arquivo",
    ]


def test_registro_de_outro_cpf_vai_para_revisao() -> None:
    linhas = _linhas(completa().dbk())
    i = next(n for n, x in enumerate(linhas) if x[:2] == "21")
    linhas[i] = linhas[i][:2] + "11144477735" + linhas[i][13:]
    d = ler_dbk(_junta(linhas))
    assert d.status == "revisao"
    assert d.divergencias == [f"linha {i + 1}: registro 21: CPF diferente do header"]


@pytest.mark.parametrize("conteudo", [b"", b"%PDF-1.7\n", b"XX qualquer coisa\r\n"])
def test_arquivo_que_nao_e_dbk_vai_para_revisao(conteudo: bytes) -> None:
    d = ler_dbk(conteudo)
    assert d.status == "revisao"
    assert d.divergencias == ["header IRPF ausente"]


def test_divergencias_nao_citam_cpf_nome_nem_valor() -> None:
    dec = DeclaracaoSintetica(
        nome="Pessoa Fictícia Sintética",
        cpf="529.982.247-26",  # DV inválido
        totais_adulterados={"bens": [Decimal("1.00"), Decimal("2.00")]},
        bens=completa().bens,
    )
    d = ler_dbk(dec.dbk())
    assert d.status == "revisao"
    saida = " ".join(d.divergencias)
    for segredo in ("52998224726", "529.982.247-26", "Pessoa Fictícia", "850000", "1.00"):
        assert segredo not in saida
    assert "Pessoa Fictícia" not in repr(d)  # o nome fica fora do repr


# ------------------------------------------------ revisão #336: documento, número, estrutura


CPF_SINT, CNPJ_SINT = "11144477735", "11222333000181"


TIPO = CAMPOS["26"]["tipo_documento"]


@pytest.mark.parametrize(
    ("bruto", "tipo", "esperado"),
    [(CPF_SINT, "1", "111.444.777-35"), (CNPJ_SINT, "2", "11.222.333/0001-81")],
)
def test_documento_do_pagamento_confere_com_o_tipo(bruto: str, tipo: str, esperado: str) -> None:
    linhas = _linhas(completa().dbk())
    i = _indice(linhas, "26")
    linhas[i] = _poe(_poe(linhas[i], CAMPOS["26"]["documento"], bruto), TIPO, tipo)
    d = ler_dbk(_junta(linhas))
    assert d.status == "ok", d.divergencias
    assert d.pagamentos[0].documento == esperado


@pytest.mark.parametrize(
    ("bruto", "tipo"),
    [
        ("000" + CPF_SINT, "1"),  # CPF com zeros: o programa grava alinhado à esquerda
        ("000" + CPF_SINT, "2"),
        (CPF_SINT, "2"),  # tipo contradiz o número
        (CNPJ_SINT, "1"),
        (CPF_SINT, " "),  # tipo desconhecido
        (CPF_SINT[:-1] + "0", "1"),  # DV errado
        (CNPJ_SINT[:-1], "2"),  # incompleto
        ("", "2"),
    ],
)
def test_documento_do_pagamento_ambiguo_ou_invalido_vai_para_revisao(bruto: str, tipo: str) -> None:
    linhas = _linhas(completa().dbk())
    i = _indice(linhas, "26")
    linhas[i] = _poe(_poe(linhas[i], CAMPOS["26"]["documento"], bruto), TIPO, tipo)
    d = ler_dbk(_junta(linhas))
    assert d.status == "revisao"
    assert d.pagamentos[0].documento == ""
    assert d.divergencias == [
        f"linha {i + 1}: registro 26: documento do beneficiário ambíguo ou inválido"
    ]


def test_fonte_pagadora_com_cpf_no_lugar_do_cnpj_vai_para_revisao() -> None:
    linhas = _linhas(completa().dbk())
    i = _indice(linhas, "21")
    linhas[i] = _poe(linhas[i], CAMPOS["21"]["cnpj"], CPF_SINT)
    d = ler_dbk(_junta(linhas))
    assert d.status == "revisao"
    assert d.rendimentos_pj[0].cnpj == ""
    assert d.divergencias == [f"linha {i + 1}: registro 21: campo cnpj: CNPJ ausente ou inválido"]


@pytest.mark.parametrize(
    ("reg", "campo"),
    [
        ("IR", CAMPOS["IR"]["exercicio"]),
        ("21", CAMPOS["21"]["rendimentos"]),
        ("T9", campo_t9("21")),
    ],
)
def test_digito_nao_ascii_vai_para_revisao_sem_excecao_nem_eco(reg: str, campo: Campo) -> None:
    linhas = _linhas(completa().dbk())
    i = _indice(linhas, reg)
    bruto = campo.fatia(linhas[i])
    linhas[i] = _poe(linhas[i], campo, bruto[:-1] + "\u00b2")  # "²": isdigit() aceita
    d = ler_dbk(_junta(linhas))
    assert d.status == "revisao"
    assert all("\u00b2" not in x for x in d.divergencias)
    if reg == "21":  # o valor monetário bruto nunca aparece
        assert all(bruto[:-1] not in x for x in d.divergencias)


@pytest.mark.parametrize(
    ("exercicio", "ano"), [("20XX", "2025"), ("2026", "2024"), ("2025", "2024")]
)
def test_exercicio_fora_do_leiaute_suportado_vai_para_revisao(exercicio: str, ano: str) -> None:
    linhas = _linhas(completa().dbk())
    linhas[0] = _poe(
        _poe(linhas[0], CAMPOS["IR"]["exercicio"], exercicio), CAMPOS["IR"]["ano_base"], ano
    )
    d = ler_dbk(_junta(linhas))
    assert d.status == "revisao"
    assert d.divergencias == [
        "linha 1: registro IR: exercício e ano-base fora do leiaute suportado (2026)"
    ]


def test_valor_vazio_e_divergencia_e_zero_explicito_e_valido() -> None:
    linhas = _linhas(completa().dbk())
    i = _indice(linhas, "21")
    linhas[i] = _poe(linhas[i], CAMPOS["21"]["rendimentos"], "")
    d = ler_dbk(_junta(linhas))
    assert d.status == "revisao"
    assert d.divergencias == [f"linha {i + 1}: registro 21: campo rendimentos vazio"]
    zero = ler_dbk(completa().dbk())  # 2ª fonte tem previdência 0,00 gravada como zeros
    assert zero.status == "ok"
    assert zero.rendimentos_pj[1].previdencia == Decimal("0")


def test_segundo_header_vai_para_revisao() -> None:
    linhas = _linhas(completa().dbk())
    outro = _poe(linhas[0], CAMPOS["IR"]["cpf"], CPF_SINT)
    linhas.insert(2, outro)
    d = ler_dbk(_junta(linhas))
    assert d.status == "revisao"
    assert "linha 3: registro IR: header repetido" in d.divergencias


@pytest.mark.parametrize("reg", ["16", "20"])
def test_registro_unico_repetido_nao_sobrescreve_e_vai_para_revisao(reg: str) -> None:
    linhas = _linhas(completa().dbk())
    i = _indice(linhas, reg)
    copia = linhas[i]
    if reg == "16":
        linhas[i] = _poe(linhas[i], CAMPOS["16"]["nome"], "Outra Pessoa Sintética")
    else:
        linhas[i] = _poe(linhas[i], CAMPOS["20"]["bens_atual"], "1".zfill(13))
    linhas.insert(i + 1, copia)
    _com_qt(linhas, reg, 2)
    d = ler_dbk(_junta(linhas))
    assert d.status == "revisao"
    assert f"linha {i + 2}: registro {reg}: registro repetido" in d.divergencias
    if reg == "16":
        assert d.nome == "Outra Pessoa Sintética"  # o primeiro fica; nada é sobrescrito
    else:
        assert "bens.saldo_atual: soma dos itens difere do registro 20" in d.divergencias


def test_trailer_errado_seguido_do_correto_vai_para_revisao() -> None:
    linhas = _linhas(completa().dbk())
    errado = _poe(linhas[-1], campo_t9("27"), "00099")
    linhas.insert(len(linhas) - 1, errado)
    d = ler_dbk(_junta(linhas))
    assert d.status == "revisao"
    n = len(linhas)
    assert f"linha {n - 1}: registro T9: trailer fora do fim do arquivo" in d.divergencias
    assert f"linha {n}: registro T9: registro repetido" in d.divergencias


def test_so_header_e_trailer_nao_e_declaracao() -> None:
    linhas = _linhas(completa().dbk())
    trailer = linhas[-1]
    for reg in ("16", "20", "21", "25", "26", "27", "28"):
        trailer = _poe(trailer, campo_t9(reg), "00000")
    trailer = _poe(trailer, QT_TOTAL, "000001")
    d = ler_dbk(_junta([linhas[0], trailer]))
    assert d.status == "revisao"
    assert d.divergencias == ["registro 16 (identificação) ausente"]


@pytest.mark.parametrize("fim", ["\r\n", "\n"])
def test_pagina_e_a_linha_fisica_mesmo_com_linha_vazia(fim: str) -> None:
    linhas = _linhas(completa().dbk())
    i = _indice(linhas, "21")
    linhas.insert(1, "")
    d = ler_dbk(_junta(linhas, fim))
    assert d.status == "ok", d.divergencias
    assert d.rendimentos_pj[0].pagina == i + 2  # linha física (1-based) depois da vazia


# ------------------------------------------------ calibração: DBK gravado pelo próprio programa

FICTICIO = Path(__file__).parents[2] / "fixtures" / "declaracao" / "ficticio_irpf2026.dbk"


def test_dbk_gravado_pelo_programa_irpf_2026_le_sem_divergencia() -> None:
    """Declaração 100% fictícia gravada pelas classes do programa IRPF 2026 v1.5 (ADR 0016).

    Os campos de máquina do header (SO, JVM, MAC) foram apagados; o resto é como o programa gravou.
    """
    conteudo = FICTICIO.read_bytes()
    assert b"\r\n" in conteudo  # o programa grava CRLF; .gitattributes mantém o arquivo binário
    d = ler_dbk(conteudo)
    assert d.status == "ok", d.divergencias
    assert (d.exercicio, d.ano_calendario, d.cpf) == (2026, 2025, "529.982.247-25")
    assert d.registros_ignorados == {"19": 1}
    assert [(x.codigo, x.cpf, x.nascimento) for x in d.dependentes] == [
        ("21", "111.444.777-35", "01/02/2012")
    ]
    assert [(p.documento, p.valor_pago, p.parcela_nao_dedutivel) for p in d.pagamentos] == [
        ("123.456.789-09", Decimal("3200.00"), Decimal("0.00")),
        ("11.444.777/0001-61", Decimal("1500.00"), Decimal("100.00")),
    ]
    assert d.rendimentos_pj[0].imposto_retido == Decimal("18000.50")
    assert [(b.grupo, b.codigo, b.pais_codigo) for b in d.bens] == [
        ("01", "11", "105"),
        ("07", "01", "249"),
    ]
    assert d.bens[0].discriminacao.startswith("APARTAMENTO FICTICIO EM SAO PAULO")  # sem acento
    assert d.totais == {
        "bens": [Decimal("1260000.00"), Decimal("1305300.00")],
        "dividas": [Decimal("410000.00"), Decimal("382500.00")],
    }


def test_total_de_registros_do_trailer_errado_vai_para_revisao() -> None:
    linhas = _linhas(FICTICIO.read_bytes())
    linhas[-1] = _poe(linhas[-1], QT_TOTAL, "000012")  # o certo é 11: tudo menos o T9
    d = ler_dbk(_junta(linhas))
    assert d.status == "revisao"
    assert d.divergencias == ["T9: total de registros difere do arquivo"]
