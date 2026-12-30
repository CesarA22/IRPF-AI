"""Leitor do arquivo do programa IRPF (.DBK). Só DBK SINTÉTICO, gerado pelo mesmo leiaute."""

from __future__ import annotations

import dataclasses
from decimal import Decimal

import pytest

from irpf_ai.pipelines.declaracao.dbk import CAMPOS, LARGURAS, campo_t9, ler_dbk
from irpf_ai.pipelines.declaracao.parser import DeclaracaoExtraida, extrair
from irpf_ai.pipelines.declaracao.sintetica import DeclaracaoSintetica, completa


def _linhas(dbk: bytes) -> list[str]:
    return dbk.decode("latin-1").split("\r\n")[:-1]


def _junta(linhas: list[str]) -> bytes:
    return ("\r\n".join(linhas) + "\r\n").encode("latin-1")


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
    t9 = campo_t9("23")
    i = t9.inicio - 1
    linhas[-1] = linhas[-1][:i] + "00001" + linhas[-1][i + 5 :]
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
    assert "registro 27: 1 linha(s) com largura fora do leiaute" in d.divergencias


def test_trailer_com_quantidade_errada_vai_para_revisao() -> None:
    linhas = _linhas(completa().dbk())
    linhas.pop(next(n for n, x in enumerate(linhas) if x[:2] == "26"))
    d = ler_dbk(_junta(linhas))
    assert d.status == "revisao"
    assert d.divergencias == ["T9: quantidade do registro 26 difere do arquivo"]


def test_registro_de_outro_cpf_vai_para_revisao() -> None:
    linhas = _linhas(completa().dbk())
    i = next(n for n, x in enumerate(linhas) if x[:2] == "21")
    linhas[i] = linhas[i][:2] + "11144477735" + linhas[i][13:]
    d = ler_dbk(_junta(linhas))
    assert d.status == "revisao"
    assert d.divergencias == ["registro 21: 1 linha(s) com CPF diferente do header"]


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
