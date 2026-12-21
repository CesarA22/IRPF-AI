from decimal import Decimal

import pytest

from irpf_ai.checks.filtros import conferir, extrair_filtros, numeral, quantificadores_soltos


@pytest.mark.parametrize(
    ("pergunta", "operador", "valor", "colunas"),
    [
        ("Quem tem mais de 10 ativos?", ">", 10, ("n_ativos",)),
        ("quem tem mais que três jurisdições?", ">", 3, ("jurisdicoes",)),
        ("quem tem mais do que vinte e cinco itens?", ">", 25, ("n_ativos_passivos", "n_itens")),
        ("dossiês com volume acima de R$ 1,5 milhão", ">", 1_500_000, ("volume_patrimonial",)),
        ("acima de 500 mil reais", ">", 500_000, ("volume_patrimonial",)),
        ("quem tem pelo menos dois imóveis?", ">=", 2, ()),  # por tipo: sem métrica (#52)
        ("os 2 mais complexos com pelo menos 2 imóveis", ">=", 2, ()),
        ("mais de 3 contas", ">", 3, ()),
        ("no mínimo cem itens no exterior", ">=", 100, ("n_itens_exterior",)),
        ("quem tem menos de 2 ativos?", "<", 2, ("n_ativos",)),
        ("menos que uma dívida", "<", 1, ("n_passivos",)),
        ("abaixo de 3 países", "<", 3, ("jurisdicoes",)),
        ("até 3 jurisdições", "<=", 3, ("jurisdicoes",)),
        ("no máximo dois mil reais", "<=", 2000, ("volume_patrimonial",)),
        ("maior que 4 operações entre familiares", ">", 4, ("operacoes_familiares",)),
        ("mais de 7 coisas", ">", 7, ()),  # métrica desconhecida: não dá para conferir
    ],
)  # fmt: skip
def test_extrai_limite_com_digitos_e_por_extenso(
    pergunta: str, operador: str, valor: int, colunas: tuple[str, ...]
) -> None:
    [filtro] = extrair_filtros(pergunta)
    assert (filtro.operador, filtro.valor, filtro.colunas) == (operador, Decimal(valor), colunas)


@pytest.mark.parametrize(
    "pergunta",
    ["Quais os 3 mais complexos?", "quem tem mais operações entre familiares?",
     "lucros apurados até 2025", "o que falta até o fim do ano?", "os menos complexos",
     "Quais documentos são exigidos para imóveis?"],
)  # fmt: skip
def test_sem_limite_nao_extrai_nem_acusa_quantificador(pergunta: str) -> None:
    assert extrair_filtros(pergunta) == []
    assert quantificadores_soltos(pergunta) == []


@pytest.mark.parametrize(
    ("pergunta", "solto"),
    [("quem tem mais de alguns ativos?", "mais de alguns"),
     ("dossiês com pelo menos vários imóveis", "pelo menos varios"),
     ("menos que poucas jurisdições", "menos que poucas")],
)  # fmt: skip
def test_quantificador_que_nao_vira_filtro_e_acusado(pergunta: str, solto: str) -> None:
    assert extrair_filtros(pergunta) == []
    assert quantificadores_soltos(pergunta) == [solto]


@pytest.mark.parametrize(
    ("texto", "valor"),
    [("três", 3), ("vinte e cinco", 25), ("cem", 100), ("cento e vinte", 120),
     ("dois mil", 2000), ("mil", 1000), ("1.000.000", 1_000_000), ("1,5", 1.5), ("xis", None)],
)  # fmt: skip
def test_numeral(texto: str, valor: float | None) -> None:
    esperado = None if valor is None else Decimal(str(valor))
    assert numeral(texto) == esperado


def test_conferir_aponta_violacoes_e_coluna_ausente() -> None:
    [filtro] = extrair_filtros("mais que três jurisdições")
    linhas = [{"dossie": "A", "jurisdicoes": 4}, {"dossie": "B", "jurisdicoes": 1},
              {"dossie": "C", "jurisdicoes": 0}]  # fmt: skip

    [c] = conferir([filtro], linhas)
    assert (c.coluna, c.violacoes, c.ok) == ("jurisdicoes", ("B", "C"), False)

    [ok] = conferir([filtro], linhas[:1])
    assert ok.ok

    [sem] = conferir([filtro], [{"dossie": "A", "n_ativos": 9}])
    assert (sem.coluna, sem.ok) == (None, False)
    assert not conferir(extrair_filtros("acima de 1 milhão de reais"),
                        [{"volume_patrimonial": "999999.99"}])[0].ok  # fmt: skip


@pytest.mark.parametrize(
    ("pergunta", "substantivo"),
    [("pelo menos 2 imóveis", "imóveis"), ("mais de 3 contas", "contas"),
     ("mais de 1 ação", "ações"), ("menos de 2 participações", "participações")],
)  # fmt: skip
def test_substantivo_sem_metrica_nunca_e_aproximado(pergunta: str, substantivo: str) -> None:
    [filtro] = extrair_filtros(pergunta)
    assert (filtro.colunas, filtro.substantivo) == ((), substantivo)
    [c] = conferir([filtro], [{"dossie": "A", "n_ativos": 9, "n_ativos_passivos": 9}])
    assert (c.coluna, c.ok) == (None, False)  # nem n_ativos nem n_ativos_passivos servem
