"""O ano-calendário de uma resposta (#291): como a pergunta o diz e como a resposta o mostra."""

import unicodedata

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
        "V14 no ano-calendário do ano de 2025",
        "V14, AC 2025",
        "V14 no ano-calendário de dois mil e vinte e cinco",
        "V14 no ano-calendário dois mil e vinte cinco",
        "V14 no ano-calendário dois mil vinte e cinco",
        "V14 neste ano-calendário de 2025",
        "V14 no atual ano-calendário (2025)",
        "V14 no ano-calendário 2025, 25% de retenção",
        "V14 no ano-calendário 2025, a 27,5%",
        "V14 no ano-calendário\n2025",
        # O rótulo mais próximo do ano é o que vale.
        "V14 na DIRPF do ano-calendário 2025",
        "V14 no exercício do ano-calendário 2025",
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
        "O que fundamenta a V14 no exercício fiscal de 2026?",
        "O que fundamenta a V14 na DIRPF do ano de 2026?",
        "O que fundamenta a V14 nas DIRPFs do ano 2026?",
        "O que fundamenta a V14 na declaração do ano 2026?",
        "O que fundamenta a V14 para quem está sem documento na DIRPF 2026?",
        "O que fundamenta a V14, para eu entregar sem erro a DIRPF 2026?",
        "O que fundamenta a V14 na declaração anual de ajuste de 2026?",
        "O que fundamenta a V14 no imposto sobre a renda da pessoa física de 2026?",
        "O que fundamenta a V14 no ano-exercício 2026?",
        "O que fundamenta a V14 no ano de exercício (2026)?",
        "O que fundamenta a V14 no ano-calendário do exercício 2026?",
        "O que fundamenta a V14 na DAA: 2026?",
        "O que fundamenta a V14 no “exercício” 2026?",
        'O que fundamenta a V14 no "exercício" de *2026*?',
        "O que fundamenta a V14 neste exercício de 2026?",
        "O que fundamenta a V14 na próxima DIRPF 2026?",
        "O que fundamenta a V14 no exercício de dois mil e vinte e seis?",
        # O exercício só é o da empresa quando ela está na mesma oração.
        "Sobre os lucros, o que fundamenta a V14 no exercício de 2026?",
        "Como declaro os lucros na DIRPF 2026?",
        # O exercício com o ano-calendário dele ao lado, nas duas ordens
        "O que fundamenta a V14 na DIRPF 2026/2025?",
        "O que fundamenta a V14 na DIRPF 2025/2026?",
        "O que fundamenta a V14 na DIRPF 2026 / 2025?",
        "O que fundamenta a V14 no exercício de 2026\u20442025?",  # a barra de fração
        "O que fundamenta a V14 no exercício 2026, ano-calendário 2025?",
        "O que fundamenta a V14 no ano-calendário 2025 (exercício 2026)?",
    ],
)
def test_exercicio_e_o_ano_calendario_mais_um(pergunta: str) -> None:
    assert ler(pergunta) == AnoPedido((2025,), exercicio=True)


@pytest.mark.parametrize(
    ("pergunta", "soltos"),
    [
        ("Comprei um imóvel em 2019. Como declaro?", (2019,)),
        ("Lucros apurados até 2025 e pagos em 2026 são tributados?", (2025, 2026)),
        ("O prazo vence em 30/04/2026?", (2026,)),
        ("Vence em 30.04.2026?", (2026,)),
        ("Vence em 04.2026?", (2026,)),
        ("Vence em 04-2026?", (2026,)),
        ("Vence no ano: 2026?", (2026,)),
        ("Vence no ano (2026)?", (2026,)),
        ("O prazo pode ir de 2025 a 2026?", (2025, 2026)),  # o verbo, e não o imposto
        ("Posso declarar 2025 dependentes?", (2025,)),
        ("Entreguei em 2026 a declaração", (2026,)),
        ("Na declaração entregue em 2026", (2026,)),
        ("IRRF 2026", (2026,)),
        # O exercício da empresa é o ano-calendário dela, e não o da declaração.
        ("Como declaro os lucros do exercício de 2025?", (2025,)),
        ("Como declaro o lucro líquido apurado no exercício de 2025?", (2025,)),
        ("O balanço do exercício social de 2025", (2025,)),
        ("O que vale no exercício social de 2025?", (2025,)),
        # O ano de uma norma é parte do nome dela, e não é ano nenhum da pergunta.
        ("A Lei nº 14.754/2023 vale para mim?", ()),
        ("A lei 14.754, de 12 de dezembro de 2023, vale para mim?", ()),
        ("A LC 224/2025 e a IN RFB nº 2.312/2026 valem para mim?", ()),
        ("A LC nº 224/2025, a in rfb 208/2002 e a 2.312/2026 valem para mim?", ()),
        (unicodedata.normalize("NFD", "A Instrução Normativa nº 2.312, de 2026, vale?"), ()),
        ("Vence em 04/2026?", (2026,)),  # e isto é um mês, não o número de uma norma
        ("Nem dinheiro: R$ 2025, R$2025 ou R$ 2.025,00", ()),
        ("Acima de R$ 600 mil, de 50 mil por mês ou de 1,2 milhão por ano?", ()),
        ("Nem o fim de outro número: o item 12025", ()),
        ("Qual a diferença entre ano-calendário e exercício?", ()),
        ("Qual é o ano-calendário do CT-001, do dossiê, da declaração ou da DIRPF?", ()),
        ("Qual é o ano-calendário das declarações do contribuinte?", ()),
        ("Qual é o ano-calendário da DIRPF, ou o ano-base do contribuinte ou do dossiê?", ()),
        ("Qual é o ano-calendário do dossiê?", ()),
        ("Tenho renda do exercício da atividade rural, ou do exercício da opção de compra", ()),
        ("Falta a declaração da doação, ou a declaração em que informei a casa?", ()),
        ("Falta algo para os 25% em 12 parcelas?", ()),
        ("A retenção sobe em 25%, ou em 27,5%?", ()),
        ("Qual é a alíquota do IRPF de 27,5%?", ()),
        ("O IRPF de 25 % vale para mim?", ()),
        ("O imposto de renda 150% maior vale para mim?", ()),
        ("Paguei imposto de renda de 30.000 reais", ()),
        ("Na DIRPF 2 regras mudaram?", ()),
        ("Entrego a DIRPF de 30/04/2026?", (2026,)),
        ("Entrego a DIRPF de 30-04-2026?", (2026,)),
        # Nem o dia de um mês, nem uma quantidade.
        ("Entrego em 30/04 ou até 30 de abril?", ()),
        ("A posição em 31/12 ou de 31 de dezembro?", ()),
        ("Entrego em 30 dias, ou em 20 parcelas de 25 mil?", ()),
        ("Falta algo dos 25 imóveis, ou de 20 itens?", ()),
        ("Entrego até as 19h ou até 19h30, no dia 30?", ()),
        ("Faltam vinte documentos, ou vinte e cinco por cento deles, até o fim do ano?", ()),
        ("O item 12 da seção 14, o art. 16-A da Lei 9250 ou a 12ª parcela?", ()),
        ("As seções 10, 11 e 12, ou os códigos 01,11 ou 21, e o 100º item?", ()),
        ("Os 12 primeiros, ou os 10 principais?", ()),
        (f"O que vale para <cpf:{'0a2025b2' * 8}>?", ()),  # o CPF já trocado
    ],
)
def test_ano_do_caso_nao_e_o_ano_da_regra(pergunta: str, soltos: tuple[int, ...]) -> None:
    """Lista positiva: sem uma palavra que diga de que ano se trata, o ano não conta. Mas quem lê
    fica sabendo que havia um."""
    assert ler(pergunta) == AnoPedido(soltos=soltos)


@pytest.mark.parametrize(
    ("pergunta", "anos"),
    [
        *(
            (q, ())
            for q in (
                "exercício 20265",
                "exercício 3025",
                "exercício vinte e seis",
                "ano-calendário 25",
                "DIRPF 26",
                "DIRPF 18",
                "DIRPF 25/26",
            )
        ),
        ("DIRPF 2025/26", (2024,)),
        ("O que vale em 26?", ()),
        ("O que vale em 19?", ()),
        ("O que vale em 31?", ()),
        ("O que vale em 2.026?", ()),
        ("O que vale em 2 026?", ()),
        ("O que vale em 2206?", ()),
        ("O que vale para 20226?", ()),
        ("O que vale para vinte e seis?", ()),
        ("O que vale na V15/26?", ()),
        ("O que vale no CT-001/26?", ()),
        ("O que vale para o CT-001 de 26?", ()),
        ("O que vale para os lucros de 26?", ()),
        ("O que vale na base de 26?", ()),
        ("O que vale até 26?", ()),
        ("O que vale em 2O26?", ()),
        ("O que vale em 3026?", ()),
        ("O que vale em 1026?", ()),
        # Todo número precisa de explicação, e não só o que vem depois de "em".
        *(
            (f"O que vale no CT-001{fim}?", ())
            for fim in (
                " (25)",
                ", 25",
                ": 25",
                " 25",
                " em 18",
                " em 98",
                " em 202",
                " em 12025",
                " em 25 mesmo",
                " em 2k25",
                " em 2o2o",
                " em 2 0 2 5",
                " em 2.0.2.5",
                " em 2,0,2,5",
                " em 2-0-2-5",
                " em 2/0/2/5",
                " em 20 25",
                " em 20-25",
                " em 20.25",
                " em 20:25",
                " em 2,025",
                " em 2025,50",
                " em 2025,26",
                " em 2025.1",
                " em 12/25",
                " em dez/25",
                " em 31/12/25",
                " em 31.12.25",
                " no biênio 24-25",
                ", vinte e cinco",
                " em mil novecentos e noventa e nove",
            )
        ),
        ("O que vale na DIRPF 2026/7?", (2025,)),
        ("O que vale nos exercícios 2026 e 7?", (2025,)),
        ("O que vale no ano da venda?", ()),
        ("O que vale no ano-calendário da venda?", ()),
        ("O que vale no ano-calendário das vendas?", ()),
        ("O que vale no ano-calendário de entrega?", ()),
        ("O que vale no ano-base do casamento?", ()),
        ("O que vale no ano-calendário em que vendi a casa?", ()),
        ("O que vale no exercício em que vendi a casa?", ()),
        ("O que vale no exercício de quando vendi a casa?", ()),
        ("O que vale no exercício da venda?", ()),
        ("O que valia há 2 anos?", ()),
        ("O que valia dois anos atrás?", ()),
        ("O que vale neste ano?", ()),
        ("O que vale no ano passado?", ()),
        ("O que vale no ano-calendário anterior?", ()),
        ("O que vale no próximo exercício?", ()),
        ("O que vale nos últimos 5 anos?", ()),
        ("O que vale no ano que vem?", ()),
        ("O que vale no corrente exercício?", ()),
        ("O que vale no atual ano-calendário?", ()),
        ("O que vale na próxima temporada?", ()),
        ("O que vale na próxima DIRPF?", ()),
        ("O que vale no IRPF atual?", ()),
        # Um ano se lê, e o outro não.
        ("O que vale nos exercícios 2026 e 27?", (2025,)),
        ("O que vale nos exercícios de 2026, 27 e 28?", (2025,)),
        ("O que vale no ano-calendário 2025 ou vinte e seis?", (2025,)),
        ("O que vale no exercício 2026 e no seguinte?", (2025,)),
        ("O que vale nas DIRPF 2026 e anteriores?", (2025,)),
        ("O que vale na DIRPF 2026 e na próxima?", (2025,)),
        ("O que vale no ano-calendário 2025 e no ano seguinte?", (2025,)),
        ("O que vale do ano-calendário 2025 em diante?", (2025,)),
        ("O que vale do ano-calendário 2025 até hoje?", (2025,)),
        ("O que vale no ano-calendário 2025 e depois?", (2025,)),
        ("O que valia antes do exercício 2026?", (2025,)),
        ("O que vale até o ano-calendário de 2025?", (2025,)),
        ("O que vale desde a DIRPF 2026?", (2025,)),
        ("O que vale, a não ser no exercício 2026?", (2025,)),
        *(
            (f"O que vale, {menos} exercício 2026?", (2025,))
            for menos in (
                "tirando o",
                "sem o",
                "sem contar o",
                "com exceção do",
                "excluindo o",
                "exceto no",
                "nem no",
                "não considerando o",
                "em vez do",
                "além do",
                "ao contrário do",
            )
        ),
    ],
)
def test_ano_dito_de_um_jeito_que_nao_se_le_fica_marcado(
    pergunta: str, anos: tuple[int, ...]
) -> None:
    pedido = ler(pergunta)
    assert (pedido.anos, pedido.soltos, pedido.duvida) == (anos, (), True)


@pytest.mark.parametrize(
    "quando", ["24/2025", "32/12/2025", "24.2025", "24-2025", "seções 10 e 24/2025", "24, 2025"]
)
def test_o_numero_que_sobra_ao_lado_do_ano_tambem_e_duvida(quando: str) -> None:
    """Só o dia e o mês fazem parte da data: "24/2025" pode ser 2024 e 2025."""
    pedido = ler(f"O que vale em {quando}?")
    assert (pedido.anos, pedido.soltos, pedido.duvida) == ((), (2025,), True)


ROTULOS = ("nos exercícios", "nos exercícios de", "no exercício fiscal de", "na DIRPF",
           "nas DIRPF de", "na DIRPF do ano de", "nas declarações de", "no IRPF",
           "nos anos-calendário", "nos anos-calendário de", "no ano-base")  # fmt: skip
SEPARADORES = (", ", ",", "; ", " e ", ", e ", " ou ", " e/ou ", " a ", " até ", " - ", "-",
               " \u2013 ", "\u2013", " & ", " + ", " e de ", " e a de ", " e na de ", " e no do ano de ",
               " e do ano de ")  # fmt: skip


@pytest.mark.parametrize("rotulo", ROTULOS)
def test_gerativo_toda_lista_de_anos_tem_mais_de_um(rotulo: str) -> None:
    """A vírgula também separa: "exercícios 2026, 2027" respondia só pelo 2026 (Coruja no #308)."""
    menos = 0 if "calendário" in rotulo or "base" in rotulo else 1
    for separador in SEPARADORES:
        for primeiro, segundo in ((2026, 2027), (2027, 2026), (2024, 2027)):
            pergunta = f"O que fundamenta a V15 {rotulo} {primeiro}{separador}{segundo}?"
            esperado = tuple(sorted((primeiro - menos, segundo - menos)))
            assert ler(pergunta).anos == esperado, pergunta
        tres = f"O que fundamenta a V15 {rotulo} 2024, 2025{separador}2027?"
        assert len(ler(tres).anos) == 3, tres


@pytest.mark.parametrize(
    ("pergunta", "anos"),
    [
        ("V14 no ano-calendário 2025 e no ano-calendário 2026", (2025, 2026)),
        ("V14 na DIRPF 2026 ou na DIRPF 2025", (2024, 2025)),
        # O exercício não é o do ano-calendário dito: não dá para saber qual vale.
        ("V14 no ano-calendário 2026, exercício 2026", (2025, 2026)),
        # Dois anos separados por uma barra depois de "ano-calendário" são dois anos.
        ("V14 no ano-calendário 2025/2026", (2025, 2026)),
        # Só anos seguidos são o exercício e o ano-calendário dele.
        ("V14 na DIRPF 2026/2023", (2022, 2025)),
        ("V14 na DIRPF 2026-2025", (2024, 2025)),
        ("V14 nos exercícios 2026/2025", (2024, 2025)),
        ("V14 nas DIRPF 2026/2025", (2024, 2025)),
        ("V14 das declarações 2026/2025", (2024, 2025)),
        ("V14 em declarações 2026/2025", (2024, 2025)),
        ("V14, exercícios 2026/2025", (2024, 2025)),
        ("V14 em DAAs 2026/2025", (2024, 2025)),
        ("V14 nas DIRPF 2026/2025 e 2024", (2023, 2024, 2025)),
    ],
)
def test_mais_de_um_ano_calendario_aparece_como_mais_de_um(
    pergunta: str, anos: tuple[int, ...]
) -> None:
    assert ler(pergunta).anos == anos


def test_o_ano_do_caso_perto_do_exercicio_nao_vira_o_segundo_ano() -> None:
    pedido = ler("Entreguei a declaração de 2026 e em 2024 comprei um carro")
    assert (pedido.anos, pedido.soltos) == ((2025,), (2024,))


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
