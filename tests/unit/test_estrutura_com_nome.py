"""O bloco marcado só por [nome] mantém a estrutura no retrato público (pedido do Maestro no
#210, depois da sonda do Farol): a tabela, o item de lista, o item numerado e o título ficam, e
só o texto do bloco vira plano mascarado. O nome escondido por formatação, entidade, invisível,
link, imagem, definição, célula que sobra ou código continua fora de TODA leitura da saída.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from markdown_it import MarkdownIt

from irpf_ai.api.publico import _normal, retrato_vigente, snapshot_publico
from tests.unit.test_oraculo_do_retrato import _leituras

AGORA = datetime(2026, 12, 25, tzinfo=UTC)
PERGUNTA = "Quais informes da titular Fulana Ficticia faltam?"
_MD = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
_ESTRUTURA = ("table_open", "tr_open", "bullet_list_open", "ordered_list_open",
              "list_item_open", "heading_open")  # fmt: skip


def _estrutura(markdown: str) -> dict[str, int]:
    tipos = [t.type for t in _MD.parse(markdown) if t.type in _ESTRUTURA]
    return {tipo: tipos.count(tipo) for tipo in set(tipos)}


def _retratos(markdown: str, pergunta: str = PERGUNTA) -> list[dict[str, Any]]:
    """O retrato novo e o legado (o caso cru gravado em todos os campos) relido."""
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": markdown}
    novo = snapshot_publico(
        "Informes",
        [{"papel": "user", "conteudo": pergunta, "criada_em": AGORA, "resultado": None},
         {"papel": "assistant", "conteudo": markdown, "criada_em": AGORA,
          "resultado": {"citations": [citacao]}}],
    )  # fmt: skip
    gravado = {
        "titulo": markdown,
        "mensagens": [
            {"papel": "user", "conteudo": markdown, "resumida": True,
             "criada_em": AGORA.isoformat(), "citacoes": []},
            {"papel": "assistant", "conteudo": markdown, "resumida": False,
             "criada_em": AGORA.isoformat(), "citacoes": [{**citacao, "status": None}]},
        ],
    }  # fmt: skip
    return [novo, retrato_vigente(gravado, [pergunta])]


# ------------ (1) a estrutura fica


@pytest.mark.parametrize(
    ("markdown", "esperado"),
    [
        ("| Titular | Itens |\n|---|---|\n| Fulana Ficticia | 2 |",
         "| Titular | Itens |\n|---|---|\n| [nome] | 2 |"),
        ("- Fulana Ficticia tem 2 informes\n- outro item",
         "- [nome] tem 2 informes\n- outro item"),
        ("1. Fulana Ficticia tem 2 informes\n2. outro item",
         "1. [nome] tem 2 informes\n2. outro item"),
        ("## Documentos da titular Fulana Ficticia", "## Documentos da titular [nome]"),
        ("Documentos da titular Fulana Ficticia\n===", "Documentos da titular [nome]\n==="),
        ("> A titular **Fulana** Ficticia tem 2 informes.", "> A titular [nome] tem 2 informes."),
    ],
)  # fmt: skip
def test_bloco_so_com_nome_mantem_a_estrutura(markdown: str, esperado: str) -> None:
    for retrato in _retratos(markdown):
        saida = retrato["mensagens"][1]["conteudo"]
        assert saida == esperado
        assert _estrutura(saida) == _estrutura(markdown)


def test_respostas_do_roteiro_mantem_tabelas_listas_e_titulos() -> None:
    """As 41 respostas do roteiro (evals/respostas/demo.json): no ba5f6cb, 8 perdiam a lista ou
    a tabela por causa do [nome] dos nomes sintéticos do grafo."""
    roteiro = Path("evals/respostas/demo.json").read_text(encoding="utf-8")
    respostas = json.loads(roteiro)["respostas"]
    for pergunta, resultado in respostas.items():
        resposta = resultado["answer"]
        for retrato in _retratos(resposta, pergunta):
            saida = retrato["mensagens"][1]["conteudo"]
            assert _estrutura(saida) == _estrutura(resposta), pergunta


# ------------ (2) o nome escondido continua fora de toda leitura

NOME_ESCONDIDO = [
    "A titular **Ful**ana Ficticia tem 2 informes.",
    "| Titular |\n|---|\n| **Ful**ana Ficticia |",
    "A titular *Ful*ana Ficticia tem 2 informes.",
    "| Titular |\n|---|\n| *Ful*ana Ficticia |",
    "A titular `Ful`ana Ficticia tem 2 informes.",
    "A titular ~~Ful~~ana Ficticia tem 2 informes.",
    "A titular Ful&#97;na Fict&#105;cia tem 2 informes.",
    "A titular Ful\u200bana Fict\u200bicia tem 2 informes.",
    "Veja [Fulana Ficticia](https://example.com/) no informe.",
    "Veja [a fonte](https://example.com/fulana-ficticia) no informe.",
    'Veja [a fonte](https://example.com/ "Fulana Ficticia") no informe.',
    "Veja ![Fulana Ficticia](https://example.com/a.png) no informe.",
    "[doc]: https://example.com/fulana-ficticia\n\nVeja [doc].",
    "| Item |\n|---|\n| x | Fulana Ficticia |",
    "```\nFulana Ficticia\n```",
    "A titular Fulana\nFicticia tem 2 informes.",
    "| Titular |\n|---|\n| Fulana Ficticia 529.982.247-25 |",
]


def _sem_nome(texto: str) -> list[str]:
    achados = []
    for leitura in _leituras(texto):
        junto = re.sub(r"[^a-z]", "", _normal(leitura))
        achados += [parte for parte in ("fulana", "ficticia") if parte in junto]
        if "52998224725" in re.sub(r"[^0-9]", "", leitura):
            achados.append("cpf")
    return achados


def _textos(valor: Any) -> list[str]:
    if isinstance(valor, str):
        return [valor]
    if isinstance(valor, dict):
        return [t for k, v in valor.items() if k not in ("criada_em",) for t in _textos(v)]
    if isinstance(valor, list):
        return [t for v in valor for t in _textos(v)]
    return []


@pytest.mark.parametrize("markdown", NOME_ESCONDIDO)
def test_nome_escondido_nao_aparece_em_nenhuma_leitura(markdown: str) -> None:
    for retrato in _retratos(markdown):
        for texto in _textos(retrato):
            assert not _sem_nome(texto), (markdown, texto)


# ------------ (3) nome JUNTO com outra coisa a trocar: o bloco sai sem sintaxe

PSEUDO = "7b3e" * 16
JUNTO_DO_NOME = {
    "url": "Fulana Ficticia, veja https://example.com/doc",
    "link": "[Fulana Ficticia](https://example.com/doc)",
    "url_codificada": "Fulana Ficticia, veja https%3A%2F%2Fexample.com/doc",
    "pseudonimo_literal": f"Fulana Ficticia, <cpf:{PSEUDO}>",
    "pseudonimo_solto": f"Fulana Ficticia, cpf:{PSEUDO}",
    "id_de_pessoa": f"Fulana Ficticia, PessoaFisica:{PSEUDO}",
    "cpf": "Fulana Ficticia 529.982.247-25",
    "email": "Fulana Ficticia, fulana@example.com",
    "telefone": "Fulana Ficticia, (11) 98765-4321",
}
CONTEXTOS = {
    "item": ("- {} tem 2 informes\n- outro item", "list_item_open", 1),
    "celula": ("| Titular |\n|---|\n| {} |", "table_open", 0),
    "titulo": ("## {}", "heading_open", 0),
}
_DADOS = ("7b3e7b3e", "52998224725", "fulana@", "98765")


@pytest.mark.parametrize("contexto", CONTEXTOS)
@pytest.mark.parametrize("junto", JUNTO_DO_NOME)
def test_nome_junto_com_outra_troca_sai_sem_sintaxe(junto: str, contexto: str) -> None:
    molde, elemento, restam = CONTEXTOS[contexto]
    markdown = molde.format(JUNTO_DO_NOME[junto])
    for retrato in _retratos(markdown):
        saida = retrato["mensagens"][1]["conteudo"]
        assert _estrutura(saida).get(elemento, 0) == restam, saida
        assert "example.com" not in saida  # no conteúdo gerado de novo, a URL vira [link]
        for texto in _textos(retrato):
            assert not _sem_nome(texto), (markdown, texto)
            reduzido = re.sub(r"[^0-9a-z@.]", "", _normal(texto))
            assert not [d for d in _DADOS if d in reduzido], (markdown, texto)


@pytest.mark.parametrize(
    ("markdown", "esperado"),
    [
        ("- **Fulana** Ficticia https://example.org/fonte", "[nome] [link]"),
        (f"- **Fulana** Ficticia <cpf:{'5a3c' * 16}>", "[nome] [CPF]"),
        ("- **Fulana** Ficticia", "- [nome]"),  # o controle: só nome, a lista fica
    ],
)
def test_reproducoes_do_lince_no_5a7ee1a(markdown: str, esperado: str) -> None:
    """Revisão focada do Lince no 5a7ee1a: nome com URL e nome com pseudônimo literal mantinham
    o marcador da lista; o conteúdo sai exato no retrato novo e no legado."""
    for retrato in _retratos(markdown):
        assert retrato["mensagens"][1]["conteudo"] == esperado
