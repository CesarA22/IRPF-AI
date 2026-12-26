"""O ano-calendário de uma resposta (#291): como a pergunta o diz e como a resposta o mostra."""

import pytest

from irpf_ai.agents.answer.ano import AnoPedido, AnoUsado, ler


@pytest.mark.parametrize(
    "pergunta",
    [
        "O que fundamenta a V14 no ano-calendário 2025?",
        "O que fundamenta a V14 no ano-calendário de 2025?",
        "O que fundamenta a V14 no Ano Calendário 2025?",
        "V14 no ano–calendário 2025",  # noqa: RUF001 - meia-risca, como sai do Word
        "V14, ano-base 2025",
        "V14 (ano-calendário: 2025)",
    ],
)
def test_ano_calendario_escrito(pergunta: str) -> None:
    assert ler(pergunta) == AnoPedido((2025,), exercicio=False)


@pytest.mark.parametrize(
    "pergunta",
    [
        "O que fundamenta a V14 no exercício 2026?",
        "O que fundamenta a V14 no exercício de 2026?",
        "O que fundamenta a V14 no exercício financeiro de 2026?",
        "O que fundamenta a V14 na DIRPF 2026?",
        "O que fundamenta a V14 na DIRPF de 2026?",
        "O que fundamenta a V14 na DIRPF/2026?",
        "O que fundamenta a V14 no IRPF 2026?",
        "O que fundamenta a V14 no IR 2026?",
        "O que fundamenta a V14 na declaração de 2026?",
        "O que fundamenta a V14 na declaração 2026?",
        "O que fundamenta a V14 na declaração de ajuste anual de 2026?",
        "O que fundamenta a V14 na declaração do imposto de renda 2026?",
        # O exercício com o ano-calendário dele ao lado, nas duas ordens
        "O que fundamenta a V14 na DIRPF 2026/2025?",
        "O que fundamenta a V14 na DIRPF 2025/2026?",
        "O que fundamenta a V14 no exercício 2026, ano-calendário 2025?",
        "O que fundamenta a V14 no ano-calendário 2025 (exercício 2026)?",
    ],
)
def test_exercicio_e_o_ano_calendario_mais_um(pergunta: str) -> None:
    assert ler(pergunta) == AnoPedido((2025,), exercicio=True)


@pytest.mark.parametrize(
    "pergunta",
    [
        "Comprei um imóvel em 2019. Como declaro?",
        "Lucros apurados até 2025 e pagos em 2026 são tributados?",
        "O prazo vence em 30/04/2026?",
        "A Lei nº 14.754/2023 vale para mim?",
        "O prazo pode ir de 2025 a 2026?",  # o verbo, e não o imposto
        "Qual a diferença entre ano-calendário e exercício?",
        "Posso declarar 2025 dependentes?",
        "exercício 20265",
        "DIRPF 26",
    ],
)
def test_ano_do_caso_nao_e_o_ano_da_regra(pergunta: str) -> None:
    """Lista positiva: sem uma palavra que diga de que ano se trata, o ano não conta."""
    assert ler(pergunta) == AnoPedido()


@pytest.mark.parametrize(
    ("pergunta", "anos"),
    [
        ("O que fundamenta a V14 em 2025?", (2025,)),
        ("Em 2025, o que fundamenta a V14?", (2025,)),
        ("O que fundamenta a V14 no ano de 2025?", (2025,)),
        ("O que fundamenta a V14 no ano 2025?", (2025,)),
        ("O que fundamenta a V14 para 2025?", (2025,)),
        ("O que fundamenta a V14 a partir de 2025?", (2025,)),
        ("Base da V14/2025", (2025,)),
        ("Base da V 14 (2025)", (2025,)),
        ("O que fundamenta a V14 em 2025 e 2026?", (2025, 2026)),
        ("O que fundamenta a V14 em 2025 e em 2026?", (2025, 2026)),
        # O que não é o ano da regra não conta nem aqui
        ("O que fundamenta a V14 para lucros apurados até 2025?", ()),
        ("O que fundamenta a V14 para o lucro de 2025?", ()),
        ("O que fundamenta a V14 desde 2025?", ()),
        ("O que fundamenta a V14?", ()),
    ],
)
def test_ano_solto_so_conta_na_base_da_verificacao(pergunta: str, anos: tuple[int, ...]) -> None:
    assert ler(pergunta, soltos=True) == AnoPedido(anos)
    assert ler(pergunta) == AnoPedido()


@pytest.mark.parametrize(
    ("pergunta", "anos"),
    [
        ("V14 no ano-calendário 2025 para o imóvel comprado em 2019", (2025,)),
        ("Em 2019 comprei um imóvel: V14 na DIRPF 2026", (2025,)),
    ],
)
def test_o_ano_escrito_por_inteiro_vence_o_solto(pergunta: str, anos: tuple[int, ...]) -> None:
    assert ler(pergunta, soltos=True).anos == anos


@pytest.mark.parametrize(
    ("pergunta", "anos"),
    [
        ("V14 nos anos-calendário 2025 e 2026", (2025, 2026)),
        ("V14 nos anos-calendário de 2024, 2025 e 2026", (2024, 2025, 2026)),
        ("V14 no ano-calendário 2025 e no ano-calendário 2026", (2025, 2026)),
        ("V14 nos exercícios 2025 e 2026", (2024, 2025)),
        ("V14 nos exercícios de 2025 e de 2026", (2024, 2025)),
        ("V14 nas DIRPF 2024 a 2026", (2023, 2025)),
        ("V14 na DIRPF 2026 ou na DIRPF 2025", (2024, 2025)),
        # O exercício não é o do ano-calendário dito: não dá para saber qual vale.
        ("V14 no ano-calendário 2026, exercício 2026", (2025, 2026)),
        # Dois anos separados por uma barra depois de "ano-calendário" são dois anos.
        ("V14 no ano-calendário 2025/2026", (2025, 2026)),
        # Anos que não são seguidos não são o exercício e o ano-calendário dele.
        ("V14 na DIRPF 2026/2023", (2022, 2025)),
    ],
)
def test_mais_de_um_ano_calendario_aparece_como_mais_de_um(
    pergunta: str, anos: tuple[int, ...]
) -> None:
    assert ler(pergunta).anos == anos


def test_o_ano_do_caso_perto_do_exercicio_nao_vira_o_segundo_ano() -> None:
    assert ler("Entreguei a declaração de 2026 e em 2024 comprei um carro").anos == (2025,)


@pytest.mark.parametrize(
    ("usado", "exercicio", "frase"),
    [
        (AnoUsado(2025), False, "Considerei o ano-calendário 2025."),
        (AnoUsado(2025), True, "Considerei o ano-calendário 2025 (exercício 2026)."),
        (AnoUsado(2026, dossie="SINT-CT-001"), False,
         "Considerei o ano-calendário 2026, o do dossiê SINT-CT-001."),
        (AnoUsado(2026, dossie="SINT-CT-001"), True,
         "Considerei o ano-calendário 2026 (exercício 2027), o do dossiê SINT-CT-001."),
        (AnoUsado(2025, assumido=True), False,
         "Considerei o ano-calendário 2025, porque a pergunta não diz qual é."),
    ],
)  # fmt: skip
def test_a_frase_diz_o_ano_e_de_onde_ele_saiu(usado: AnoUsado, exercicio: bool, frase: str) -> None:
    assert usado.frase(exercicio=exercicio) == frase
