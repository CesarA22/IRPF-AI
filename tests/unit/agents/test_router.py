import pytest

from irpf_ai.agents.answer.router import rotear
from irpf_ai.agents.answer.routes.ferramentas import FERRAMENTAS


@pytest.mark.parametrize(
    ("pergunta", "ferramenta", "params"),
    [
        # Perguntas da demo de 28/12 (#19).
        ("Quais tipos de ativo existem e quais contribuintes os usam?",
         "tipos_de_ativo_e_contribuintes", {"natureza": "ativo"}),
        ("Quais são os 5 contribuintes mais complexos pelo critério de jurisdições?",
         "ranking_complexidade", {"criterio": "jurisdicoes", "n": 5}),
        ("quais os três mais complexos por volume patrimonial",
         "ranking_complexidade", {"criterio": "volume_patrimonial", "n": 3}),
        ("Ranking de complexidade", "ranking_complexidade", {"criterio": "score"}),
        # Singular: um só (achado dos evals do #56).
        ("O mais complexo por operações entre familiares", "ranking_complexidade",
         {"criterio": "operacoes_familiares", "n": 1}),
        ("Qual o dossiê mais complexo?", "ranking_complexidade", {"criterio": "score", "n": 1}),
        ("Os 10 mais complexos em ativos e passivos",
         "ranking_complexidade", {"criterio": "n_ativos_passivos", "n": 10}),
        ("Quem tem mais operações entre familiares? ranking de complexidade",
         "ranking_complexidade", {"criterio": "operacoes_familiares"}),
        ("Quais documentos são exigidos para imóveis?",
         "documentos_exigidos", {"tipo_item": "imóveis"}),
        ("que documentos preciso para declarar participação societária?",
         "documentos_exigidos", {"tipo_item": "participação societária"}),
        ("Quais documentos são exigidos?", "documentos_exigidos", {}),
        ("Quais as seções da declaração?", "secoes_da_declaracao", {}),
        ("Quais verificações de completude existem?", "verificacoes", {"tipo": "completude"}),
        ("Liste as verificações", "verificacoes", {}),
        # O ano não é do roteador: quem o lê é `ano.py`.
        ("O que fundamenta a V4 em 2026?", "base_da_verificacao", {"codigo": "V04"}),
        ("Qual a base legal da v12?", "base_da_verificacao", {"codigo": "V12"}),
        ("O que falta no dossiê CT-001?", "itens_sem_documento", {"dossie": "CT-001"}),
        ("quais pendências do ct 7", "itens_sem_documento", {"dossie": "CT-007"}),
        ("O que falta no SINT-CT-003?", "itens_sem_documento", {"dossie": "SINT-CT-003"}),
        ("pendências do dossiê sint ct 12", "itens_sem_documento", {"dossie": "SINT-CT-012"}),
        ("quais tipos de passivo existem", "tipos_de_ativo_e_contribuintes",
         {"natureza": "passivo"}),
        ("tipos de ativos e passivos", "tipos_de_ativo_e_contribuintes", {}),
        # Ranking implícito: superlativo + critério, sem "complexidade" na frase.
        ("Quem tem mais operações entre familiares?",
         "ranking_complexidade", {"criterio": "operacoes_familiares"}),
        ("Quais dossiês têm mais itens no exterior?",
         "ranking_complexidade", {"criterio": "n_itens_exterior"}),
        ("Quem tem o maior volume patrimonial?",
         "ranking_complexidade", {"criterio": "volume_patrimonial"}),
        ("Os 3 contribuintes com mais jurisdições", "ranking_complexidade",
         {"criterio": "jurisdicoes", "n": 3}),
        ("quem tem mais dívidas?", "ranking_complexidade", {"criterio": "n_passivos"}),
    ],
)  # fmt: skip
def test_regras_decidem_ferramenta_e_parametros(
    pergunta: str, ferramenta: str, params: dict[str, object]
) -> None:
    decisao = rotear(pergunta)

    assert decisao is not None
    assert (decisao.ferramenta, decisao.params) == (ferramenta, params)
    assert decisao.ferramenta in FERRAMENTAS


@pytest.mark.parametrize(
    "pergunta",
    ["Calcule o imposto devido do CT-001", "Preencha a declaração do CT-002",
     "Quanto vou pagar de IR?", "transmita a declaração"],
)  # fmt: skip
def test_fora_de_escopo(pergunta: str) -> None:
    decisao = rotear(pergunta)
    assert decisao is not None
    assert decisao.fora_de_escopo


@pytest.mark.parametrize(
    "pergunta",
    ["Qual a cor do céu?", "", "   ", "e o CT-001?",
     # O ranking só ordena do mais complexo: o inverso abstém em vez de trazer os maiores.
     "Quais os 2 menos complexos por ativos?", "quais os dossiês mais simples?",
     "ranking de menor complexidade",
     # Superlativo sem critério conhecido continua sem regra.
     "quem tem mais pressa?", "qual o maior problema?",
     "quem tem menos itens no exterior?",
     # Limiar é filtro, não ranking; e o objeto precisa ser contribuinte/dossiê (#52).
     "Quem tem mais de 10 ativos?", "Quais são os ativos mais comuns?",
     "quais dossiês têm mais que 3 jurisdições?", "quem tem volume patrimonial acima de R$ 1 milhão?",
     "contribuintes com pelo menos 2 itens no exterior", "Os 3 com mais jurisdições",
     # Número por extenso também é limiar (2ª rodada do #52).
     "Quem tem mais de três jurisdições?", "quem tem mais que três jurisdições?",
     "quais contribuintes têm mais do que dois imóveis?"],
)  # fmt: skip
def test_sem_regra_devolve_none_para_o_roteador_llm(pergunta: str) -> None:
    assert rotear(pergunta) is None


def test_parametros_das_regras_validam_nas_ferramentas() -> None:
    for pergunta in ["Os 10 mais complexos em ativos e passivos", "O que fundamenta a V4?",
                     "O que falta no dossiê CT-001?", "Quais documentos são exigidos para imóveis?"]:  # fmt: skip
        decisao = rotear(pergunta)
        assert decisao is not None
        assert decisao.ferramenta is not None
        ferramenta = FERRAMENTAS[decisao.ferramenta]
        do_ano = {"ano": 2025} if ferramenta.ano == "filtro" else {}  # quem o põe é `ano.py`
        ferramenta.parametros.model_validate({**decisao.params, **do_ano})
