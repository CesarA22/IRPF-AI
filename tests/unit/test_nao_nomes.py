"""Vocabulário que não conta como eco de nome no link público (#107)."""

import itertools
import re
from pathlib import Path

import pytest
import yaml

from irpf_ai.api.publico import NAO_NOMES, _listas, _nao_nomes, _normal

SEED = Path("data/seed/ontologia")
NOMES_DO_GRAFO1 = [
    ("tipos_item.yaml", "tipos_item"),
    ("tipos_documento.yaml", "tipos_documento"),
    ("secoes.yaml", "secoes"),
    ("verificacoes.yaml", "verificacoes"),
]
# Nomes e sobrenomes brasileiros comuns: nenhum pode entrar no vocabulário, senão o eco dele
# deixaria de ser mascarado. Inclui os nomes sintéticos dos testes.
NOMES_DE_PESSOA = """
silva santos oliveira souza sousa rodrigues ferreira alves pereira lima gomes costa ribeiro
martins carvalho almeida lopes soares fernandes vieira barbosa rocha dias nascimento andrade
moreira nunes marques machado mendes freitas cardoso ramos teixeira coelho pinto leao lobo
cruz reis campos prado neves castro araujo monteiro moura cavalcanti batista
maria joao jose ana paulo carlos pedro lucas augusto cesar mariana joaquim fulana fulano
ficticia ficticio exemplo
"""


def _palavras(texto: str) -> set[str]:
    return {_normal(p) for p in re.findall(r"[^\W\d_][\w'-]*", texto) if len(_normal(p)) >= 3}


def test_toda_palavra_dos_nomes_do_grafo1_esta_no_vocabulario() -> None:
    """A imagem da api não leva data/seed: o vocabulário é cópia. Ao mudar o seed, atualize."""
    grafo1 = {
        _normal(p) for p in yaml.safe_load(NAO_NOMES.read_text(encoding="utf-8"))["grafo1"].split()
    }
    faltam: set[str] = set()
    for arquivo, chave in NOMES_DO_GRAFO1:
        for item in yaml.safe_load((SEED / arquivo).read_text(encoding="utf-8"))[chave]:
            faltam |= _palavras(item["nome"]) - grafo1

    assert faltam == set()


@pytest.mark.parametrize("nome", NOMES_DE_PESSOA.split())
def test_nome_de_pessoa_comum_fica_fora_do_vocabulario(nome: str) -> None:
    assert nome not in _nao_nomes()


def test_pares_vizinhos_dos_nomes_do_grafo1_estao_nas_expressoes_fiscais() -> None:
    """Em caixa de título, o par não vira nome só pela maiúscula. Ao mudar o seed, atualize."""
    comuns = _listas()["funcionais"] | _listas()["substantivos"]
    expressoes = _listas()["expressoes_fiscais"]
    faltam: set[str] = set()
    for arquivo, chave in NOMES_DO_GRAFO1:
        for item in yaml.safe_load((SEED / arquivo).read_text(encoding="utf-8"))[chave]:
            nome = item["nome"]
            palavras = list(re.finditer(r"[^\W\d_][\w'-]*", nome))
            for a, b in itertools.pairwise(palavras):
                na, nb = _normal(a.group(0)), _normal(b.group(0))
                vizinhas = not nome[a.end() : b.start()].strip()
                if vizinhas and min(len(na), len(nb)) >= 3 and not {na, nb} & comuns:
                    faltam |= {f"{na} {nb}"} - expressoes

    assert faltam == set()


def test_nomes_do_grafo1_estao_nas_expressoes_exatas() -> None:
    """Os nomes do Grafo 1, em trechos de 2+ palavras, ficam isentos inteiros (rodada 5 do
    #125). A imagem da api não leva data/seed: ao mudar o seed, atualize nomes_do_grafo1."""
    copia = {
        tuple(_normal(p) for p in re.findall(r"[^\W\d_][\w'\u2019-]*", e))
        for e in yaml.safe_load(NAO_NOMES.read_text(encoding="utf-8"))["nomes_do_grafo1"]
    }
    faltam: set[tuple[str, ...]] = set()
    for arquivo, chave in NOMES_DO_GRAFO1:
        for item in yaml.safe_load((SEED / arquivo).read_text(encoding="utf-8"))[chave]:
            for trecho in re.split(r"[()\u00d7,;:/]+", item["nome"]):
                palavras = tuple(_normal(p) for p in re.findall(r"[^\W\d_][\w'\u2019-]*", trecho))
                if len(palavras) >= 2 and palavras not in copia:
                    faltam.add(palavras)

    assert faltam == set()


def test_codigos_do_dominio_sao_os_do_seed() -> None:
    """Lista exata dos códigos que nunca recebem máscara de nome (rodada 3 do #194): os de
    TipoDocumento, TipoItem e Verificacao e os de DARF do seed. A imagem da api não leva
    data/seed: ao mudar o seed, atualize codigos_do_dominio."""
    seed: set[str] = set()
    for arquivo, chave in [
        ("tipos_documento.yaml", "tipos_documento"),
        ("tipos_item.yaml", "tipos_item"),
        ("verificacoes.yaml", "verificacoes"),
    ]:
        for item in yaml.safe_load((SEED / arquivo).read_text(encoding="utf-8"))[chave]:
            seed |= {item["codigo"], *item.get("codigos_receita", [])}
    copia = yaml.safe_load(NAO_NOMES.read_text(encoding="utf-8"))["codigos_do_dominio"].split()

    assert set(copia) == seed
    assert len(copia) == len(set(copia))


# ------------------------------------------------- #272: o vocabulário que as respostas usam


@pytest.mark.parametrize("nome", NOMES_DE_PESSOA.split())
def test_nome_de_pessoa_comum_fica_fora_do_vocabulario_das_respostas(nome: str) -> None:
    from irpf_ai.api.publico import _vocabulario_das_respostas

    assert nome not in _vocabulario_das_respostas()


def test_sobrenome_comum_nunca_entra_no_vocabulario_das_respostas() -> None:
    """Mesmo que alguém o acrescente à lista gerada, o sobrenome comum é sempre eco."""
    from irpf_ai.api.publico import _vocabulario_das_respostas

    assert _listas()["sobrenomes_comuns"] & _vocabulario_das_respostas() == frozenset()


def test_vocabulario_das_respostas_e_o_que_o_script_gera() -> None:
    """A lista é gerada por script e revisada (decisão do Maestro na #272). Mudou o seed ou as
    respostas do roteiro? Rode `uv run python -m irpf_ai.api.vocabulario_das_respostas`, revise o
    diff e suba a versão nova."""
    from irpf_ai.api.vocabulario_das_respostas import CHAVE, gerar

    gravada = yaml.safe_load(NAO_NOMES.read_text(encoding="utf-8"))[CHAVE].split()

    assert gravada == gerar()


def test_regravar_troca_so_a_lista_e_sobe_a_versao() -> None:
    from datetime import date

    from irpf_ai.api.vocabulario_das_respostas import CHAVE, regravar

    texto = f'versao: "2026-12-26.1"\n\n{CHAVE}: >-\n  velha\n\noutra: >-\n  fica\n'
    novo = regravar(texto, ["alfa", "beta"], date(2026, 12, 26))

    assert novo == f'versao: "2026-12-26.2"\n\n{CHAVE}: >-\n  alfa beta\n\noutra: >-\n  fica\n'
    assert 'versao: "2026-12-27.1"' in regravar(texto, ["alfa"], date(2026, 12, 27))


@pytest.mark.parametrize("chave", ["sobrenomes_comuns", "vocabulario_das_respostas"])
def test_lista_nova_sem_repeticao_depois_de_normalizar(chave: str) -> None:
    """Sugestão do Lince no PR #297: "moraes" aparecia duas vezes."""
    brutas = [
        _normal(p) for p in yaml.safe_load(NAO_NOMES.read_text(encoding="utf-8"))[chave].split()
    ]

    assert len(brutas) == len(set(brutas))
