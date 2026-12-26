"""Leitura da ata de aprovação de lucros pelo Extrator (#222), sobre texto de página."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from time import perf_counter
from typing import Any

import pytest
from evals.classificador import sinteticos

from irpf_ai.agents.extrator.extrator import extrair
from irpf_ai.agents.extrator.modelos import DocumentoEntrada, Extracao, PaginaEntrada
from irpf_ai.pipelines.sinteticos import cnpj_sintetico

TIPO = "TD-ATA-APROVACAO-LUCROS"
TOKEN = "<cpf:" + "ab" * 32 + ">"
CNPJ, SOCIA = cnpj_sintetico("teste-ata"), cnpj_sintetico("teste-ata-socia")


def _fmt(c: str) -> str:
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"


ATA = [
    "ATA DE REUNIÃO DE SÓCIOS",
    "LÚMEN TECNOLOGIA LTDA.",
    f"CNPJ nº {_fmt(CNPJ)}",
    "Data, hora e local: 22 de dezembro de 2025, às 10h, na sede social, Avenida Exemplo, 1500.",
    f"Presença: a totalidade do capital social: Fulano Sintético, CPF {TOKEN}, e Beltrana Exemplo.",
    "Ordem do dia: deliberar sobre a distribuição dos lucros acumulados até o exercício de 2025.",
    "Deliberação: aprovada por unanimidade a distribuição de R$ 600.000,00 de lucros apurados",
    "nos exercícios de 2022 a 2025, cabendo R$ 300.000,00 a cada sócio, em 4 parcelas semestrais,",
    "a primeira em junho de 2026, na forma da Lei nº 15.270, de 26 de novembro de 2025.",
    "Nada mais havendo a tratar, lavrou-se a presente ata, lida e aprovada por todos.",
    "Cidade Exemplo, 22 de dezembro de 2025.",
]
LIDA = {
    "cnpj_empresa": CNPJ,
    "data_ata": date(2025, 12, 22),
    "periodo_apuracao": 2025,
    "valor_aprovado": Decimal("600000.00"),
    "forma_pagamento": "parcelado",
}


def _ler(linhas: list[str], *, ocr: float | None = None, ano: int | None = 2026) -> Extracao:
    doc = DocumentoEntrada("doc", "h" * 64, [PaginaEntrada(1, "\n".join(linhas), ocr)], ano)
    return extrair(doc)


def _com(*trocas: tuple[str, str]) -> list[str]:
    texto = "\n".join(ATA)
    for de, para in trocas:
        assert de in texto, de
        texto = texto.replace(de, para)
    return texto.split("\n")


def _campos(ext: Extracao) -> dict[str, Any]:
    return {nome: c.valor for nome, c in ext.campos.items()}


def test_le_os_campos_com_a_linha_de_cada_um() -> None:
    ext = _ler(ATA)

    assert (ext.tipo_codigo, ext.status, ext.motivos) == (TIPO, "ok", [])
    assert _campos(ext) == LIDA
    assert {n: ATA.index(c.trecho) + 1 for n, c in ext.campos.items()} == {
        "cnpj_empresa": 3,
        "data_ata": 4,
        "periodo_apuracao": 6,
        "valor_aprovado": 7,
        "forma_pagamento": 8,
    }


def test_le_a_ata_de_assembleia_com_pagamento_unico() -> None:
    ext = _ler(
        [
            f"AURORA INDÚSTRIA S.A. | CNPJ/MF nº {_fmt(CNPJ)} | NIRE 35.300.000.000",
            "ATA DA ASSEMBLEIA GERAL EXTRAORDINÁRIA REALIZADA EM 29 DE DEZEMBRO DE 2025",
            "Presença: acionistas representando 100% do capital social.",
            "Deliberações: aprovada a distribuição de dividendos de R$ 1.200.000,00, à razão de",
            "R$ 0,20 por ação, à conta de lucros apurados até 31/12/2025, pagos em parcela única em",
            "30/05/2026.",
        ]
    )
    assert (ext.tipo_codigo, ext.status, ext.motivos) == (TIPO, "ok", [])
    assert _campos(ext) == {
        "cnpj_empresa": CNPJ,
        "data_ata": date(2025, 12, 29),
        "periodo_apuracao": 2025,  # e não 2026, que é o do pagamento
        "valor_aprovado": Decimal("1200000.00"),
        "forma_pagamento": "parcela_unica",
    }


def test_a_deliberacao_do_socio_unico_e_uma_ata() -> None:
    ext = _ler(
        [
            "TERMO DE DELIBERAÇÃO DO SÓCIO ÚNICO",
            f"Vértice Serviços Ltda., CNPJ {_fmt(CNPJ)}",
            "Aos dezenove dias do mês de dezembro de 2025, o sócio único deliberou a distribuição",
            "de lucros do exercício social encerrado em 31 de dezembro de 2024, no montante de",
            "R$ 90.000,00.",
        ]
    )
    assert (ext.tipo_codigo, ext.status, ext.motivos) == (TIPO, "ok", [])
    assert _campos(ext) == {
        "cnpj_empresa": CNPJ,
        "data_ata": date(2025, 12, 19),
        "periodo_apuracao": 2024,
        "valor_aprovado": Decimal("90000.00"),
    }


def test_le_a_ata_de_livro_num_paragrafo_so() -> None:
    ext = _ler(
        [
            "ATA DE REUNIÃO DOS SÓCIOS QUOTISTAS",
            "Aos 22 (vinte e dois) dias do mês de dezembro do ano de 2025, às 10:00 (dez) horas, na",
            f"sede social da empresa LÚMEN TECNOLOGIA LTDA., inscrita no CNPJ sob o nº {_fmt(CNPJ)},",
            "localizada na Rua Exemplo, nº 100, Centro, reuniram-se os sócios representando a",
            f"totalidade do capital social: Fulano Sintético e {HOLDING}, para deliberar sobre a",
            "distribuição de lucros. Colocada a matéria em votação, foi aprovada por unanimidade a",
            "distribuição dos lucros acumulados até 30/11/2025, no valor de R$ 250.000,00 (duzentos e",
            "cinquenta mil reais), a serem pagos em 10 parcelas mensais, na proporção de suas quotas.",
            "Nada mais havendo a tratar, foi encerrada a reunião.",
        ]
    )
    assert (ext.tipo_codigo, ext.status, ext.motivos) == (TIPO, "ok", [])
    assert _campos(ext) == {
        "cnpj_empresa": CNPJ,
        "data_ata": date(2025, 12, 22),
        "periodo_apuracao": 2025,
        "valor_aprovado": Decimal("250000.00"),
        "forma_pagamento": "parcelado",
    }


def test_le_a_ata_em_secoes_com_mais_de_uma_deliberacao() -> None:
    ext = _ler(
        [
            f"LÚMEN PARTICIPAÇÕES S.A.\nCompanhia Fechada\nCNPJ/MF nº {_fmt(CNPJ)}",
            "ATA DA ASSEMBLEIA GERAL EXTRAORDINÁRIA",
            "DATA, HORÁRIO E LOCAL: Realizada aos 30 (trinta) dias do mês de dezembro de 2025, às 9h.",
            "PRESENÇA: Acionistas representando a totalidade do capital social.",
            "ORDEM DO DIA: (i) aprovação do balanço levantado em 30 de novembro de 2025; e (ii)",
            "declaração de dividendos intermediários.",
            "DELIBERAÇÕES: Os acionistas, por unanimidade, (i) aprovaram o balanço intermediário; e",
            "(ii) aprovaram a declaração de dividendos no valor de R$ 5.000.000,00, à conta de lucros",
            "apurados no balanço de 30/11/2025, cabendo R$ 1,00 por ação.",
            "ENCERRAMENTO: Nada mais havendo a tratar, encerrou-se a assembleia.",
        ]
    )
    assert (ext.tipo_codigo, ext.status, ext.motivos) == (TIPO, "ok", [])
    assert _campos(ext) == {
        "cnpj_empresa": CNPJ,
        "data_ata": date(2025, 12, 30),
        "periodo_apuracao": 2025,
        "valor_aprovado": Decimal("5000000.00"),
    }


# ------------------------------------------------------------------ data da ata

DATA = "Data, hora e local: 22 de dezembro de 2025, às 10h"


@pytest.mark.parametrize(
    ("abertura", "data"),
    [
        ("Data, hora e local: Aos 22 (vinte e dois) dias do mês de dezembro de 2025", (12, 22)),
        ("Data e local: 22/12/2025, na sede social", (12, 22)),
        ("DATA: 22.12.2025", (12, 22)),
        ("Data da reunião: 1º de dezembro de 2025", (12, 1)),
        ("Ao primeiro dia do mês de dezembro do ano de dois mil e vinte e cinco, às dez horas", (12, 1)),
        ("Aos trinta e um dias do mês de dezembro de dois mil e vinte e cinco", (12, 31)),
        ("No dia 22 de dezembro de 2025, às 10h, na sede social, reuniram-se os sócios", (12, 22)),
        ("Em 5 de março de 2025 realizou-se a reunião dos sócios", (3, 5)),
        ("Reunião realizada no dia 30 de novembro de 2025", (11, 30)),
        ("Às 10h00 do dia 22 de dezembro de 2025", (12, 22)),
        ("Local, data e hora: na sede social, em 22 de dezembro de 2025, às 10h", (12, 22)),
        ("Dia e local: Cidade Exemplo, 22 de dezembro de 2025", (12, 22)),
        ("Em 22/12/2025, na sede da Lúmen Ltda. e na Av. Exemplo, reuniram-se os sócios", (12, 22)),
        ("Data e local: na Av. Exemplo, 10, conj. 12, em 22/12/2025", (12, 22)),
    ],
)  # fmt: skip
def test_data_da_ata(abertura: str, data: tuple[int, int]) -> None:
    ext = _ler(_com((DATA, abertura)))
    assert (ext.status, ext.valor("data_ata")) == ("ok", date(2025, *data)), ext.motivos


SEM_DATA = "Local: sede social"  # e a da lei e a da assinatura não são a da reunião


@pytest.mark.parametrize(
    ("trocas", "motivo"),
    [
        ([(DATA, SEM_DATA)], None),
        ([(DATA, "Data-base do balanço: 30/11/2025")], None),
        ([(DATA, "Balanço levantado aos 30 dias do mês de novembro de 2025, reuniram-se")], None),
        ([(DATA, "Edital publicado em 10/12/2025, e reuniram-se os sócios")], None),
        # sem a data da reunião, a que vem depois do rótulo é a de outra coisa
        ([(DATA, "Data: ____. Balanço levantado em 30/11/2025")], None),
        ([(DATA, "Data: 22 de dezembr0 de 2025. Convocação dispensada (Lei nº 10.406, de 10/01/2002)")],
         None),
        ([(DATA, "Data: ____, com base no balanço de 30/11/2025")], None),
        ([(DATA, "Data: ____, na forma da Lei nº 10.406, de 10 de janeiro de 2002")], None),
        ([(DATA, SEM_DATA), ("Cidade Exemplo, 22", "Local e data: Cidade Exemplo, 22")], None),
        ([(DATA, SEM_DATA), ("Nada mais", "As contas foram aprovadas na reunião realizada em 30/04/2025.\nNada mais")],
         None),
        ([(DATA, "Data: 31 de fevereiro de 2025")], "data_ata: data ilegível"),
        ([("SÓCIOS\n", "SÓCIOS REALIZADA EM 23 DE DEZEMBRO DE 2025\n")],
         "data_ata: ocorrências com valores diferentes"),
    ],
)  # fmt: skip
def test_sem_uma_data_certa_vai_para_revisao(
    trocas: list[tuple[str, str]], motivo: str | None
) -> None:
    ext = _ler(_com(*trocas))
    assert ext.status == "revisao"
    assert ext.motivos == [*filter(None, [motivo]), "campo obrigatório ausente: data_ata"]


@pytest.mark.parametrize(
    "troca",
    [
        ("Nada mais", "As contas foram aprovadas na reunião realizada em 30/04/2025.\nNada mais"),
        ("Cidade Exemplo, 22 de dezembro de 2025", "Local e data: Cidade Exemplo, 5 de janeiro de 2026"),
        ("Cidade Exemplo, 22 de dezembro de 2025", "Cópia registrada em 05/01/2026 e realizada em 06/01/2026"),
    ],
)  # fmt: skip
def test_outra_data_nao_toma_o_lugar_da_reuniao(troca: tuple[str, str]) -> None:
    ext = _ler(_com(troca))
    assert (ext.status, ext.valor("data_ata")) == ("ok", date(2025, 12, 22)), ext.motivos


AGE = "ATA DA ASSEMBLEIA GERAL EXTRAORDINÁRIA"
OUTRO_EVENTO = [
    "Convocação realizada em 20/12/2025.",
    "Aprovada a ata da reunião anterior realizada em 20/12/2025.",
    "Data da convocação: 20/12/2025.",
    "Edital publicado em 20/12/2025.",
]
OUTRA_REUNIAO = [  # não diz se é a desta ata: com a do título, são duas datas possíveis
    "Reunião de diretoria realizada em 20/12/2025.",
    "Em 20/12/2025, em primeira convocação, compareceram dois sócios.",
    "Às 10h do dia 20/12/2025 encerrou-se o prazo de convocação.",
    "Reunião adiada de 20/12/2025.",
]


def _curta(data: str, *, titulo: str = AGE, decisao: str = "") -> Extracao:
    """Só o título, a empresa, a data e a decisão."""
    decisao = decisao or "Deliberação: aprovada a distribuição de lucros apurados em 2025."
    return _ler([titulo, "LÚMEN TECNOLOGIA LTDA.", f"CNPJ nº {_fmt(CNPJ)}", data, decisao])


@pytest.mark.parametrize("evento", OUTRO_EVENTO)
def test_a_data_do_titulo_vale_e_a_de_outro_evento_nao(evento: str) -> None:
    ext = _curta(evento, titulo=f"{AGE} DE 15 DE FEVEREIRO DE 2026")
    assert (ext.status, ext.valor("data_ata")) == ("ok", date(2026, 2, 15)), ext.motivos


@pytest.mark.parametrize("evento", OUTRA_REUNIAO)
def test_a_data_do_titulo_e_a_de_outra_reuniao_vao_para_revisao(evento: str) -> None:
    ext = _curta(evento, titulo=f"{AGE} DE 15 DE FEVEREIRO DE 2026")
    assert "data_ata: ocorrências com valores diferentes" in ext.motivos
    assert "data_ata" not in ext.campos


@pytest.mark.parametrize("evento", [*OUTRO_EVENTO, *OUTRA_REUNIAO])
def test_so_com_a_data_de_outro_evento_vai_para_revisao(evento: str) -> None:
    ext = _curta(evento)
    assert ext.motivos == ["campo obrigatório ausente: data_ata"]


# ------------------------------------------------------------------ período dos lucros

ORDEM = "a distribuição dos lucros acumulados até o exercício de 2025"
APURADOS = "de lucros apurados\nnos exercícios de 2022 a 2025"


@pytest.mark.parametrize(
    ("trecho", "ano"),
    [
        ("de lucros apurados até 2025", 2025),
        ("de lucros apurados até 31/12/2025", 2025),
        ("de lucros acumulados apurados até 30 de novembro de 2025", 2025),
        ("de lucros apurados até o ano-calendário de 2025", 2025),
        ("de lucros acumulados, conforme balanço levantado em 30/11/2025", 2025),
        ("de lucros apurados de 1º de janeiro a 30 de novembro de 2025", 2025),
        ("de lucros apurados em 2023, 2024 e até 30/11/2025", 2025),
        ("de lucros constantes do balanço patrimonial levantado em 30/11/2025", 2025),
        ("de lucros de 2024", 2024),
        ("do lucro líquido do exercício social encerrado em 31/12/2024", 2024),
        ("do resultado apurado no 3º trimestre de 2025", 2025),
        ("de lucros relativos ao exercício de 2026", 2026),
        ("de lucros apurados até 2025 e do resultado do exercício de 2026", 2026),  # o último
        # a data do pagamento não é o período
        ("de lucros acumulados, a pagar em 30/06/2026", None),
        ("de lucros em 30/06/2026", None),
        ("de lucros, em parcelas de 2026 a 2028", None),
        ("de lucros apurados até 2025, a serem pagos em 2026", 2025),
        ("de lucros apurados até 2025 em 30/06/2026", None),  # apurados ou pagos em 2026?
        ("de lucros apurados até 2025 e a pagar em 2026", 2025),
        ("de lucros apurados até 2025 e distribuídos em 2026", 2025),
        ("de lucros apurados em 2024 e de janeiro a novembro de 2025", 2025),
        ("de lucros apurados em 2025 e nos primeiros meses de 2026", None),  # e não 2025
        ("de lucros apurados até 2025, a Fulano, CPF <cpf:" + "ab2026cd" * 8 + ">", 2025),
        ("de lucros acumulados", None),
        ("de lucros do exercício de 2025/2026", None),  # atravessa dois anos: não se escolhe
        ("de lucros acumulados e não distribuídos até 31/12/2025", 2025),
        ("de lucros aos sócios, relativos ao exercício de 2024", 2024),
        (
            "de lucros no valor de R$ 9.000,00 (nove mil reais), referentes ao exercício de 2024",
            2024,
        ),
        ("de lucros acumulados no valor de R$ 9.000,00 em 30/06/2026", None),
        ("de lucros no exercício de 2026", None),
    ],
)
def test_periodo_dos_lucros(trecho: str, ano: int | None) -> None:
    ata = _com((ORDEM, "a distribuição de lucros"), (APURADOS, trecho), (DATA, "Data: 05/01/2027"))
    ext = _ler(ata)
    assert ext.valor("periodo_apuracao") == ano, ext.motivos


@pytest.mark.parametrize(
    ("lucros", "ano"),
    [
        ("lucros apurados em 01/01/2025 - 31/01/2026", 2026),
        ("lucros apurados em 2025\u20132026", 2026),
        ("lucros apurados de dezembro de 2025 a janeiro de 2026", 2026),
        ("lucros apurados em 2025, 2026", 2026),
        ("lucros apurados em 2025; e em 2026", 2026),
        ("lucros de 2025 e 01.2026", 2026),
        ("lucros apurados em 2025, a pagar em 2026", 2025),
        ("lucros apurados em 2024 e 2025, com pagamento em 2026", 2025),
    ],
)  # fmt: skip
def test_o_periodo_vai_ate_o_ultimo_ano_dos_lucros(lucros: str, ano: int) -> None:
    ext = _curta("Data: 15/02/2026.", decisao=f"Deliberação: aprovada a distribuição de {lucros}.")
    assert (ext.status, ext.valor("periodo_apuracao")) == ("ok", ano), ext.motivos


@pytest.mark.parametrize(
    "lucros",
    [
        "lucros apurados em 2025, inclusive janeiro de 2026",
        "lucros apurados em 2025/2026",
        "lucros de 2025 e seguintes",
        "lucros de 2025 até a presente data",
        "lucros apurados no exercício de 2025 e no trimestre corrente",
        "lucros de 2025 mais o resultado do mês passado",
        "lucros de 2025 e 1T26",
        "lucros de 2025. Os lucros referem-se aos exercícios de 2025 e 2026",
    ],
)
def test_sem_o_ultimo_ano_certo_o_periodo_vai_para_revisao(lucros: str) -> None:
    ext = _curta("Data: 15/02/2026.", decisao=f"Deliberação: aprovada a distribuição de {lucros}.")
    assert "periodo_apuracao: último ano incerto" in ext.motivos
    assert "periodo_apuracao" not in ext.campos


def test_a_duvida_da_pauta_cede_ao_periodo_aprovado() -> None:
    ext = _ler(_com((ORDEM, "a distribuição dos lucros de 2025 e do ano corrente")))
    assert (ext.status, ext.valor("periodo_apuracao")) == ("ok", 2025), ext.motivos


@pytest.mark.parametrize("rodape", ["Página 1 de 2", "Pág. 1/2", "1 de 2", "1/2", "- 1 -"])
def test_o_rodape_no_meio_da_frase_nao_muda_a_leitura(rodape: str) -> None:
    antes, depois = "\n".join(ATA).split("2022 a 2025,")
    paginas = [PaginaEntrada(1, f"{antes}2022 a\n{rodape}"), PaginaEntrada(2, f"2025,{depois}")]
    ext = extrair(DocumentoEntrada("doc", "h" * 64, paginas, 2026))
    assert (ext.status, _campos(ext)) == ("ok", LIDA), ext.motivos


def test_periodos_diferentes_na_mesma_ata_vao_para_revisao() -> None:
    ext = _ler(_com((APURADOS, "de lucros apurados em 2024")))
    assert ext.motivos == ["periodo_apuracao: ocorrências com valores diferentes"]
    assert "periodo_apuracao" not in ext.campos


def test_periodo_depois_da_ata_vai_para_revisao() -> None:
    # em dezembro de 2025 ninguém aprova o lucro de 2026: a leitura pegou outra data
    ext = _ler(_com((ORDEM, "a distribuição de lucros"), (APURADOS, "de lucros apurados em 2026")))
    assert ext.motivos == ["período dos lucros posterior à data da ata"]
    assert not {"periodo_apuracao", "data_ata"} & set(ext.campos)


# ------------------------------------------------------------------ empresa


NO_CABECALHO = f"CNPJ nº {_fmt(CNPJ)}\n"
LUMEN, HOLDING = "Lúmen Tecnologia Ltda.", f"Holding Exemplo Ltda., CNPJ {_fmt(SOCIA)}"
TIMBRE = f"Exemplo Contabilidade S/S, CNPJ {_fmt(SOCIA)}"  # o de quem redigiu a ata
DUAS = "cnpj_empresa: mais de uma empresa possível"


def _da_empresa(cabecalho: str, presenca: str) -> Extracao:
    """A ata com este cabeçalho e, no lugar da presença, este texto."""
    return _ler(_com((NO_CABECALHO, cabecalho), (ATA[4], presenca)))


@pytest.mark.parametrize(
    ("cabecalho", "presenca"),
    [
        (NO_CABECALHO, f"Presença: Fulano Sintético e {HOLDING}."),
        ("", f"Reuniram-se na sede da {LUMEN}, inscrita no CNPJ sob o nº {_fmt(CNPJ)}, os sócios"
             f" Fulano e {HOLDING}."),
        ("", f"Presentes os sócios da {LUMEN} (CNPJ/MF nº {_fmt(CNPJ)}): Fulano e {HOLDING}."),
        ("", f"Presença: a totalidade do capital social da sociedade {LUMEN} CNPJ {_fmt(CNPJ)}."),
        ("", f"Empresa: {LUMEN} - CNPJ: {_fmt(CNPJ)}"),
        ("", f"Reuniram-se os sócios da {LUMEN} (“Sociedade”), inscrita no CNPJ nº {_fmt(CNPJ)}."),
        ("", f"Na sede da {LUMEN} (doravante denominada \"Sociedade\"), CNPJ {_fmt(CNPJ)}."),
        ("", f"Na sede social da {LUMEN}, sociedade empresária limitada, com sede na Av. Exemplo,"
             f" nº 1.500, conj. 12, CEP 01000-000, inscrita no CNPJ/MF sob o nº {_fmt(CNPJ)},"
             f" reuniram-se Fulano e {HOLDING}."),
        (f"{HOLDING}, única sócia da {LUMEN}, CNPJ {_fmt(CNPJ)}.\n", "Presença: a sócia."),
        (f"{TIMBRE}\n", f"Presentes os sócios da {LUMEN}, CNPJ {_fmt(CNPJ)}."),
        (f"{NO_CABECALHO}Redigida por Exemplo Contabilidade S/S\n", "Presença: os sócios."),
        # o tipo de sociedade e o que está entre parênteses não são outro nome
        (f"{LUMEN} (sintética) SOCIEDADE SIMPLES LTDA\n{NO_CABECALHO}", "Presença: os sócios."),
        (f"{LUMEN} (sintética) S.A.\n{NO_CABECALHO}", "Presença: os sócios."),
        (f"{LUMEN} (sintética) SOCIEDADE SIMPLES LTDA\n",
         f"Reuniram-se os sócios da {LUMEN} (sintética), inscrita no CNPJ {_fmt(CNPJ)}."),
    ],
)  # fmt: skip
def test_o_cnpj_e_o_da_empresa_e_nao_o_da_socia(cabecalho: str, presenca: str) -> None:
    ext = _da_empresa(cabecalho, presenca)
    assert (ext.status, ext.valor("cnpj_empresa")) == ("ok", CNPJ), ext.motivos


@pytest.mark.parametrize(
    ("cabecalho", "presenca", "motivo"),
    [
        # o único CNPJ é o da sócia: a ata não é dela
        ("", f"Presença: Fulano Sintético e {HOLDING}.", None),
        ("", f"Presentes os sócios da {LUMEN}, {HOLDING}, e Fulano.", None),
        ("", f"Presente a única sócia da Lúmen, a {HOLDING}.", None),
        ("", f"Reuniram-se na sede da sócia {HOLDING}.", None),
        ("", f"Na sede da Lúmen, com a presença da {HOLDING}.", None),
        ("", f"Na sede da Lúmen, situada na Av. Exemplo, 1500, reuniram-se Fulano e {HOLDING}.", None),
        ("", f"Na sede da Lúmen, na Av. Exemplo, 1500, com a {HOLDING}.", None),
        ("", f"Na sede da Lúmen, situada na Av. Exemplo, 1500, a sócia Exemplo, CNPJ {_fmt(SOCIA)}.", None),
        ("", f"Os sócios da Lúmen, com sede na Av. Exemplo, 1500, Exemplo Bens, CNPJ {_fmt(SOCIA)}.", None),
        ("", f"Os sócios da Lúmen (Fulano e {HOLDING}) reuniram-se.", None),
        (f"{HOLDING}, única sócia da {LUMEN}.\n", "Presença: a sócia.", None),
        ("", "Presença: os sócios.", None),
        (f"{TIMBRE}\n", "Presença: os sócios.", None),
        (f"Escritório Exemplo, CNPJ {_fmt(SOCIA)} - CRC 1SP000000\n", "Presença: os sócios.", None),
        (f"{NO_CABECALHO}{HOLDING}\n", "Presença: os sócios.", DUAS),
        # o CNPJ do cabeçalho vem com o papel de outra parte
        (f"Sócia única: {HOLDING}\n", "Presença: os sócios.", None),
        (f"Acionista majoritária: {HOLDING}\n", "Presença: os sócios.", None),
        (f"Contadora responsável: {HOLDING}\n", "Presença: os sócios.", None),
        (f"Controladora - {HOLDING}\n", "Presença: os sócios.", None),
        (f"Interveniente anuente: {HOLDING}\n", "Presença: os sócios.", None),
        (f"{HOLDING}, administradora da Lúmen\n", "Presença: os sócios.", DUAS),
        (f"CNPJ da sócia: {_fmt(SOCIA)}\n", "Presença: os sócios.", None),
        ("", f"Reunião realizada na sede da {HOLDING}.", DUAS),
        ("Empresa A Ltda.\n", f"Na sede da Empresa B Ltda., CNPJ {_fmt(SOCIA)}.", DUAS),
        ("", f"Presentes também os sócios da Alvo Ltda., CNPJ {_fmt(SOCIA)}, como convidados.", DUAS),
        # a empresa que é um escritório parece o timbre de quem redigiu a ata
        ("", f"Na sede da Exemplo Contabilidade Ltda., CNPJ {_fmt(CNPJ)}, reuniram-se os sócios.", None),
    ],
)  # fmt: skip
def test_sem_a_empresa_certa_vai_para_revisao(
    cabecalho: str, presenca: str, motivo: str | None
) -> None:
    ext = _da_empresa(cabecalho, presenca)
    assert ext.status == "revisao"
    assert ext.motivos == [*filter(None, [motivo]), "campo obrigatório ausente: cnpj_empresa"]


def test_o_timbre_antes_do_titulo_nao_e_o_da_empresa() -> None:
    ext = _ler([f"{TIMBRE}, CRC 1SP000000", *ATA])
    assert (ext.status, ext.valor("cnpj_empresa")) == ("ok", CNPJ), ext.motivos


APROVADA = " Aprovada a distribuição de lucros."


@pytest.mark.parametrize(
    "corpo",
    [
        "Em 19/12/2025, o sócio único deliberou a distribuição de lucros. Sócia: {socia}.",
        "Convocação: edital de 10/12/2025, à acionista {socia}. Realizada em 19/12/2025."
        + APROVADA,
        "Sócios: Fulano e {socia}. Realizada em 19/12/2025." + APROVADA,
        "Mesa: Fulano, pela {socia}. Reunião realizada em 19/12/2025." + APROVADA,
        "Presentes os sócios da Lúmen: {socia}. Reunião realizada em 19/12/2025." + APROVADA,
    ],
)
def test_o_cabecalho_acaba_onde_comeca_a_reuniao(corpo: str) -> None:
    titulo = f"ATA DE REUNIÃO DE SÓCIOS - DISTRIBUIÇÃO DE LUCROS\n{LUMEN} CNPJ {_fmt(CNPJ)}\n"
    ext = _ler([titulo + corpo.format(socia=HOLDING)])
    assert (ext.status, ext.valor("cnpj_empresa")) == ("ok", CNPJ), ext.motivos


def test_cnpj_com_digito_errado_vai_para_revisao() -> None:
    errado = _fmt(CNPJ)[:-1] + str((int(CNPJ[-1]) + 1) % 10)
    ext = _ler(_com((_fmt(CNPJ), errado)))
    assert ext.motivos == ["cnpj_empresa: tipo ou formato inválido"]
    assert "cnpj_empresa" not in ext.campos


# ------------------------------------------------------------------ valor e pagamento


@pytest.mark.parametrize(
    ("trecho", "valor"),
    [
        ("a distribuição de lucros no montante de R$ 450.000,00", "450000.00"),
        (
            "a destinação do lucro líquido de 2024 para dividendos, no valor de R$ 70.000,00",
            "70000.00",
        ),
        (
            "a distribuição de lucros acumulados até 2025, no valor total de R$ 80 000,00",
            "80000.00",
        ),
        # a parte de um sócio não é o total
        (
            "a distribuição de lucros aos sócios: Fulano, R$ 300.000,00; Beltrana, R$ 100.000,00",
            None,
        ),
        ("a distribuição de lucros, cabendo a cada sócio R$ 300.000,00", None),
        ("a distribuição de dividendos de R$ 0,50 por ação", None),
        ("a distribuição de lucros de R$ 300.000,00 para cada sócio", None),
        ("a distribuição de R$ 100.000,00 e a distribuição de R$ 200.000,00", None),
        ("a distribuição de R$ 70.000,00 à sócia A e R$ 30.000,00 à sócia B, a título de lucros", None),
        ("a distribuição de lucros de R$ 70.000,00 à sócia Fulana Exemplo", None),
        ("a distribuição de lucros de R$ 10.000,00 por quota", None),
        ("a distribuição de lucros de R$ 10.000,00 mensais", None),
        ("a distribuição de lucros de R$ 10.000,00 ao mês", None),
        ("a distribuição de lucros de até R$ 10.000,00", None),
        ("a distribuição de lucros de 30% de R$ 10.000,00", None),
        ("a distribuição de lucros, saldo de R$ 9.000,00, dos quais R$ 3.000,00 agora", None),
        ("a distribuição de lucros no valor líquido de R$ 90.000,00", None),
        ("a distribuição de lucros de R$ 1,50 milhão", None),
        ("a distribuição de lucros, em 3 parcelas de R$ 10.000,00", None),
        ("a distribuição de lucros de R$ 90.000,00, em 3 parcelas de R$ 30.000,00", "90000.00"),
        ("a distribuição de lucros de R$ 90.000,00, dos quais R$ 40.000,00 à sócia A", "90000.00"),
    ],
)  # fmt: skip
def test_valor_aprovado(trecho: str, valor: str | None) -> None:
    ext = _ler(_com(("a distribuição de R$ 600.000,00 " + APURADOS, trecho)))
    lido = ext.valor("valor_aprovado")
    assert lido == (Decimal(valor) if valor else None)
    assert ext.status == "ok", ext.motivos  # é informativo: sem ele, a ata continua lida


@pytest.mark.parametrize("pauta", ["", "Ordem do dia: distribuição de lucros.\n"])
def test_a_parte_de_cada_socia_nao_e_o_total(pauta: str) -> None:
    decisao = (
        "Aprovada a distribuição de R$ 70.000,00 à sócia A e R$ 30.000,00 à sócia B, a título de"
        " lucros."
    )
    ext = _curta("Data: 22/12/2025.", decisao=pauta + decisao)
    assert (ext.tipo_codigo, ext.status) == (TIPO, "ok"), ext.motivos
    assert "valor_aprovado" not in ext.campos


def test_uma_lista_de_numeros_nao_trava_a_leitura() -> None:
    inicio = perf_counter()
    _curta("Data: 22/12/2025.", decisao="Aprovada a distribuição de " + "1,2,3,4 " * 9)
    assert perf_counter() - inicio < 5  # leva milésimos, e já levou mais de um minuto


@pytest.mark.parametrize("valor", ["6O0.000,00", "Z00.000,00", "l 600 000,00"])
def test_o_valor_corrompido_pelo_ocr_vai_para_revisao(valor: str) -> None:
    ext = _ler(_com(("R$ 600.000,00", f"R$ {valor}")))
    assert ext.status == "revisao"
    assert "valor_aprovado: valor ilegível" in ext.motivos
    assert "valor_aprovado" not in ext.campos


@pytest.mark.parametrize(
    ("trecho", "forma"),
    [
        ("em 4 parcelas semestrais", "parcelado"),
        ("em prestações mensais", "parcelado"),
        ("em parcela única", "parcela_unica"),
        ("em um único pagamento", "parcela_unica"),
        ("em parcela única ou em 4 parcelas", None),
        ("na forma do contrato social", None),
        ("à vista ou em 4 parcelas", None),
        ("à vista", "parcela_unica"),
        ("compensadas as parcelas de 2024", None),
        ("parcelado o imposto", None),
        ("parcelado o pagamento em 4 vezes", "parcelado"),
    ],
)
def test_forma_de_pagamento(trecho: str, forma: str | None) -> None:
    ext = _ler(_com(("em 4 parcelas semestrais,\na primeira em junho de 2026", trecho)))
    assert (ext.status, ext.valor("forma_pagamento")) == ("ok", forma), ext.motivos


@pytest.mark.parametrize(
    "decisao",
    [
        "À vista das demonstrações financeiras, fica aprovada a distribuição de lucros.",
        "Aprovada a distribuição de lucros, à vista do balanço de 30/11/2025.",
    ],
)
def test_a_vista_do_balanco_nao_e_forma_de_pagamento(decisao: str) -> None:
    ext = _curta("Data: 22/12/2025.", decisao=decisao)
    assert (ext.status, ext.valor("forma_pagamento")) == ("ok", None), ext.motivos


# ------------------------------------------------------------------ o que é ata de lucros


@pytest.mark.parametrize(
    "trecho",
    [
        "rejeitada a distribuição",
        "não foi aprovada a distribuição",
        "a proposta de distribuição foi reprovada; retirada a distribuição",
        "não haverá distribuição de lucros; mantido em reserva o saldo da distribuição",
        "cancelada a distribuição",
        "revogada, por unanimidade, a distribuição",
        "fica suspensa a distribuição",
        "a distribuição aprovada em 10/12/2025 fica cancelada: a distribuição",
    ],
)
def test_distribuicao_rejeitada_vai_para_revisao(trecho: str) -> None:
    ext = _ler(_com(("aprovada por unanimidade a distribuição", trecho)))
    assert (ext.tipo_codigo, ext.status) == (TIPO, "revisao")
    assert ext.motivos == ["distribuição de lucros não aprovada"]


PAUTA = "Ordem do dia: deliberar sobre a distribuição de lucros.\n"


@pytest.mark.parametrize(
    "decisao",
    [
        "Os sócios deliberaram não aprovar a distribuição de lucros.",
        "Os sócios decidiram não realizar a distribuição de lucros de 2025.",
        "Os sócios, por unanimidade, não aprovaram a distribuição de lucros de 2025.",
        "Os sócios nunca aprovaram a distribuição de lucros.",
        "Nenhum dos sócios aprovou a distribuição de lucros.",
        "Tampouco foi aprovada a distribuição de lucros.",
        "Os sócios resolveram não proceder à distribuição de lucros de 2025.",
        "Os sócios decidiram pela não distribuição de lucros.",
        "Os sócios decidiram adiar a distribuição de lucros de 2025.",
        "Os sócios decidiram: a) aprovar as contas; b) não distribuir lucros.",
        "A proposta de distribuição de lucros de 2025 não foi aprovada.",
        "Aprovada a distribuição de lucros. A deliberação acima fica sem efeito.",
    ],
)
def test_a_decisao_de_nao_distribuir_vai_para_revisao(decisao: str) -> None:
    for pauta in ("", PAUTA):
        ext = _curta("Data: 22/12/2025.", decisao=pauta + decisao)
        assert (ext.tipo_codigo, ext.status) == (TIPO, "revisao")
        assert "distribuição de lucros não aprovada" in ext.motivos


@pytest.mark.parametrize(
    "decisao",
    [
        "Aprovada a eleição da diretoria.",  # só a pauta fala em lucros
        "Aprovada a eleição da diretoria, que poderá propor a distribuição de lucros.",
        "Aprovado o relatório sobre a distribuição de lucros de 2024.",
        # quem governa o verbo não é a decisão
        "Os sócios recomendaram aprovar a distribuição de lucros.",
        "Os sócios deixaram de aprovar a distribuição de lucros.",
        "Os sócios autorizaram a diretoria a propor a distribuição de lucros.",
        "Os sócios aprovaram a supressão da distribuição de lucros.",
        "Caso aprovada a distribuição de lucros, a diretoria será ouvida.",
        # é de outra reunião
        "Em 10/12/2024 foi aprovada a distribuição de lucros de 2024.",
        "Na reunião anterior foi aprovada a distribuição de lucros de 2024.",
        "Ratificada a distribuição de lucros aprovada em 10/12/2024.",
        # depende de outra coisa, dita com as palavras que forem
        "Aprovada a distribuição de lucros, condicionada à aprovação do banco credor.",
        "Aprovada a distribuição de lucros, a ser confirmada em nova assembleia.",
        "Aprovada a distribuição de lucros, observada a existência de saldo em caixa.",
        "Aprovada a distribuição de lucros, somente após o registro da ata.",
        "Aprovada a distribuição de lucros, cabendo ao conselho confirmar a decisão.",
        "Aprovada, ad referendum da assembleia, a distribuição de lucros.",
        "Aprovada a distribuição de lucros se houver caixa.",
        # outra frase a condiciona ou a desfaz
        "Aprovada a distribuição de lucros. O pagamento dependerá de autorização do banco.",
        "Aprovada a distribuição de lucros. A decisão acima não produzirá efeitos.",
        "Aprovada a distribuição de lucros. A deliberação será submetida à assembleia geral.",
        "Aprovada a distribuição de lucros. Fica a distribuição sujeita à confirmação do conselho.",
    ],
)
def test_sem_uma_aprovacao_certa_vai_para_revisao(decisao: str) -> None:
    ext = _curta("Data: 22/12/2025.", decisao=PAUTA + decisao)
    assert (ext.tipo_codigo, ext.status) == (TIPO, "revisao")
    assert "aprovação da distribuição de lucros não encontrada ou com condição" in ext.motivos
    assert not {"valor_aprovado", "forma_pagamento"} & set(ext.campos)


@pytest.mark.parametrize(
    "decisao",
    [
        "Foi aprovada, sem ressalvas e por unanimidade, a distribuição de lucros.",
        "Aprovou-se a distribuição de lucros.",
        "A distribuição de lucros, no valor de R$ 90.000,00, foi aprovada por unanimidade.",
        "Os sócios decidiram: 1) aprovar as contas; 2) distribuir os lucros de 2025.",
        "Os sócios aprovaram a antecipação de lucros do exercício de 2025.",
        "Os sócios aprovaram a distribuição de lucros e a reeleição dos administradores.",
        "Os sócios aprovaram a distribuição de lucros, ficando a administração autorizada a praticar"
        " os atos necessários.",
        "Os sócios aprovaram a distribuição de lucros, a ser paga mediante transferência bancária.",
        "Os sócios aprovaram a distribuição de lucros de 2025, cabendo R$ 60.000,00 a Fulano Exemplo"
        " e R$ 40.000,00 a Beltrana Exemplo.",
        # a frase seguinte fala da distribuição sem a pôr em dúvida, ou é de outro assunto
        "Aprovada a distribuição de lucros. A distribuição não compromete o capital social.",
        "Aprovada a distribuição de lucros. Rejeitada a proposta de aumento do capital.",
        "Aprovada a distribuição de lucros. Ficam revogadas as deliberações em contrário.",
    ],
)  # fmt: skip
def test_a_aprovacao_dita_de_outro_modo(decisao: str) -> None:
    ext = _curta("Data: 22/12/2025.", decisao=decisao)
    assert (ext.tipo_codigo, ext.status) == (TIPO, "ok"), ext.motivos


@pytest.mark.parametrize(
    "emenda", ["Em tempo: onde se lê 2025, leia-se 2026.", "Errata: a reunião foi em 15/01/2026."]
)
def test_a_ata_com_emenda_nao_tem_campo_certo(emenda: str) -> None:
    ext = _ler(_com(("Nada mais", f"{emenda}\nNada mais")))
    assert (ext.status, ext.campos) == ("revisao", {})
    assert "a ata tem uma emenda" in ext.motivos


@pytest.mark.parametrize(
    "outro_assunto",
    [
        "rejeitado o aumento do capital;",
        "suspensa a reunião por dez minutos, foi",
        "revogadas as disposições em contrário,",
        "canceladas as quotas em tesouraria e",
        "sobre os lucros, ficam revogadas as disposições em contrário e",
    ],
)
def test_a_rejeicao_de_outro_assunto_nao_conta(outro_assunto: str) -> None:
    ext = _ler(_com(("Deliberação: aprovada", f"Deliberação: {outro_assunto} aprovada")))
    assert ext.status == "ok", ext.motivos


@pytest.mark.parametrize(
    "citacao",
    [
        "Declaramos que, conforme ata de reunião de sócios, houve a distribuição de lucros de 2025.",
        "Por deliberação dos sócios, foi feito o pagamento de dividendos de 2025.",
        "MINUTA DE ATA DE REUNIÃO: a distribuição de lucros de 2025.",
        "Prezados, segue anexa ata que aprovou a distribuição de lucros de 2025.",
        "Contabilizar os lucros: vide ata em que foi aprovada a distribuição de lucros de 2025.",
    ],
)
def test_o_documento_que_so_cita_a_ata_nao_e_a_ata(citacao: str) -> None:
    ext = _ler([f"{LUMEN} CNPJ {_fmt(CNPJ)}", "Data: 22/12/2025", citacao])
    assert (ext.tipo_codigo, ext.status) == (None, "revisao")


def test_o_recibo_de_lucros_que_cita_a_ata_nao_e_a_ata() -> None:
    ext = _ler(["RECIBO", "Recebi os valores da ata que aprovou a distribuição de lucros de 2025."])
    assert ext.tipo_codigo == "TD-RECIBO-DESPESA-DEDUTIVEL"  # e, sem os campos dele, revisão
    assert ext.status == "revisao"


def test_ocr_com_confianca_baixa_vai_para_revisao() -> None:
    ext = _ler(ATA, ocr=0.8)
    assert ext.status == "revisao"
    assert "data_ata: confiança abaixo de 0.9" in ext.motivos


INICIO = f"ATA DE REUNIÃO DE SÓCIOS\nLÚMEN TECNOLOGIA LTDA.\nCNPJ nº {_fmt(CNPJ)}\n"


@pytest.mark.parametrize(
    ("nativa", "digitalizada", "campo"),
    [
        # a data atravessa as páginas, e o ano está na ruim
        ("Data: 22 de dezembro de", "2025.\nDeliberação: aprovada a distribuição de lucros.", "data_ata"),
        # a frase continua na página ruim, com outro ano ou outro sócio que não se lê
        ("Data: 15/02/2026.\nDeliberação: aprovada a distribuição de lucros apurados até 2025",
         "e jane1ro de 2O26.", "periodo_apuracao"),
        ("Data: 15/02/2026.\nDeliberação: aprovada a distribuição de lucros no valor de R$ 70.000,00",
         "à sóc1a A e R$ 3O.000,00 à sócia B.", "valor_aprovado"),
    ],
)  # fmt: skip
def test_o_campo_tem_a_menor_confianca_da_frase_em_que_esta(
    nativa: str, digitalizada: str, campo: str
) -> None:
    paginas = [PaginaEntrada(1, INICIO + nativa), PaginaEntrada(2, digitalizada, 0.4)]
    ext = extrair(DocumentoEntrada("doc", "h" * 64, paginas, 2026))
    assert ext.status == "revisao"
    assert campo not in ext.campos or ext.campos[campo].confianca == 0.4  # fora do grafo
    assert ext.campos["cnpj_empresa"].confianca == 1.0


@pytest.mark.parametrize("ano", [2024, 2025, 2026, None])
def test_a_ata_nao_tem_ano_calendario_a_conferir(ano: int | None) -> None:
    assert _ler(ATA, ano=ano).status == "ok"


SOCIOS_QUALIFICADOS = [
    f"Sócio Sintético {n}, brasileiro, casado, empresário, inscrito no CPF sob o nº {TOKEN},\n"
    f"residente e domiciliado na Rua Exemplo, {n}00, apto. {n}1, Cidade Exemplo, CEP 01000-000"
    for n in range(1, 11)
]


@pytest.mark.parametrize("socios", [2, 10])
def test_o_assunto_pode_vir_bem_depois_do_titulo(socios: int) -> None:
    presenca = "Presença: " + ";\n".join(SOCIOS_QUALIFICADOS[:socios]) + "."
    ext = _ler(_com((ATA[4], presenca)))
    assert (ext.status, _campos(ext)) == ("ok", LIDA), ext.motivos


@pytest.mark.parametrize(
    "decisao",
    [
        "Deliberação: aprovada, nos termos do art. 1.072 do Código Civil, a distribuição de lucros.",
        "Os sócios resolvem, por unanimidade, distribuir os lucros apurados até 2025.",
        "Deliberações: 1) Distribuição de lucros no valor de R$ 100.000,00.",
        "Pauta: contas do exercício e pagamento de dividendos.",
        "Assunto: distribuição de lucros.\nAprovadas as contas do exercício.",
        "Aprovada, na forma da cláusula 10ª do contrato social, a distribuição de lucros.",
        "Aprovados: (i) a alteração do endereço; e, por fim, fica aprovada a distribuição de lucros.",
        "Deliberação: rejeitada a distribuição de lucros.",
    ],
)
def test_a_ata_e_de_lucros_pela_ordem_do_dia_ou_pela_decisao(decisao: str) -> None:
    presenca = "Presença: " + "; ".join(SOCIOS_QUALIFICADOS[:3]) + "."
    assert _ler([*ATA[:4], presenca, decisao]).tipo_codigo == TIPO


@pytest.mark.parametrize(
    "assunto",
    [
        "Ordem do dia: deliberar sobre o aumento do capital social para R$ 100.000,00.\n"
        "Deliberação: aprovado o aumento do capital social.",
        "Deliberação: aprovado o aumento do capital com lucros, sem distribuição de lucros.",
        "Deliberação: aprovada a alteração da cláusula 10ª, que trata da distribuição de lucros.",
        "Ordem do dia: alterar a cláusula da distribuição de lucros.",
        "Deliberação: aprovada a consolidação do contrato social. Cláusula 10ª. O exercício acaba em"
        " 31/12. A distribuição de lucros será aprovada pelos sócios, por maioria.",
        "Deliberação: aprovada a mudança do endereço. Os sócios poderão deliberar, a qualquer tempo,"
        " a distribuição de lucros intermediários.",
        "Deliberação: aprovada a eleição da diretoria, que poderá propor a distribuição de lucros.",
        "Aprovado o relatório sobre a distribuição de lucros de 2024.",
        "Aprovado o pagamento da remuneração dos administradores. Lucros retidos em reserva.",
        "Aprovada a contratação de consultoria para a distribuição de lucros.",
        "Aprovada a política de distribuição de lucros.",
        "Aprovado o acordo de sócios, que trata da distribuição de lucros.",
        "Aprovada a distribuição de tarefas entre os sócios e a retenção dos lucros.",
        "Aprovada a distribuição de R$ 10.000,00 aos empregados a título de participação nos lucros.",
        "Aprovado o pagamento do imposto sobre os lucros.",
        "Aprovada a outorga de poderes para: a) abrir contas; b) distribuir lucros.",
        "Aprovada a eleição da diretoria. A distribuição de lucros será decidida em outra reunião.",
    ],
)  # fmt: skip
def test_ata_de_outro_assunto_nao_e_ata_de_lucros(assunto: str) -> None:
    ext = _ler(["ATA DE REUNIÃO DE SÓCIOS", f"CNPJ nº {_fmt(CNPJ)}", "Data: 22/12/2025", assunto])
    assert (ext.tipo_codigo, ext.status) == (None, "revisao")


def test_nos_cenarios_do_classificador_so_as_atas_de_lucros_sao_lidas_como_ata() -> None:
    # os conjuntos de desenvolvimento; o holdout fica fora (ADR 0008)
    for arquivo in (sinteticos.CENARIOS, sinteticos.CENARIOS_LOTE2):
        casos = sinteticos.gerar(sinteticos.carregar(arquivo))
        lidos = {c.id for c in casos if _ler([*c.doc.paginas]).tipo_codigo == TIPO}
        assert lidos == {c.id for c in casos if c.cenario.tipo == TIPO}
