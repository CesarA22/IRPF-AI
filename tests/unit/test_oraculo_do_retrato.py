"""Oráculo do retrato público (rodada dirigida do #210, decisão do Maestro).

Sobre o JSON de SAÍDA (o retrato novo e o legado relido), aplica todas as decodificações
combinadas (percent-encoding repetido, entidades, invisíveis removidos, markdown renderizado) e
procura o que é proibido: a sequência pela regra de números e qualquer pedaço de 5 algarismos
seguidos do identificador. Roda nas reproduções do Lince e em casos gerados ao acaso (semente
fixa): CPF, CNPJ e pseudônimo com caracteres codificados, entidades, invisíveis e embrulhos de
markdown. O teste falha se qualquer leitura da saída revelar algo.
"""

from __future__ import annotations

import html
import random
import re
import unicodedata
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote

import pytest
from markdown_it import MarkdownIt

from irpf_ai.api.blindagem import faixas_numeros
from irpf_ai.api.publico import retrato_vigente, snapshot_publico

AGORA = datetime(2026, 12, 24, tzinfo=UTC)
CPF_DIGITOS, CNPJ_DIGITOS = "52998224725", "11222333000181"
PSEUDO_MIOLO = "7b3e" * 16
_HTML = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
_INVISIVEIS = ["\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad"]


def _sem_invisiveis(texto: str) -> str:
    return "".join(
        c for c in texto if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf")
    ).replace("\u00ad", "")


def _leituras(texto: str) -> set[str]:
    """Todas as leituras de um texto de saída: cru, decodificado em camadas, sem invisíveis e
    o markdown renderizado (texto e atributos) de cada uma."""
    formas = {texto, html.unescape(texto), unquote(texto)}
    decodificado = texto
    for _ in range(4):
        decodificado = html.unescape(unquote(decodificado))
        formas.add(decodificado)
    formas |= {_sem_invisiveis(f) for f in list(formas)}
    for forma in list(formas):
        pagina = _HTML.render(forma)
        formas.add(html.unescape(re.sub(r"<[^>]+>", " ", pagina)))
        formas |= {unquote(html.unescape(a)) for a in re.findall(r'="([^"]*)"', pagina)}
    return formas


def _pedacos(digitos: str, tamanho: int = 5) -> set[str]:
    return {digitos[i : i + tamanho] for i in range(len(digitos) - tamanho + 1)}


_PROIBIDOS = _pedacos(CPF_DIGITOS) | _pedacos(CNPJ_DIGITOS)


def _revela(texto: str) -> list[str]:
    """O que alguma leitura do texto revela (vazio se nada)."""
    achados = []
    for leitura in _leituras(texto):
        reduzido = re.sub(r"[^0-9A-Za-z:]", "", unicodedata.normalize("NFKC", leitura))
        achados += [p for p in _PROIBIDOS if p in reduzido]
        if PSEUDO_MIOLO[:16] in reduzido.lower():
            achados.append("pseudônimo")
        if faixas_numeros(_sem_invisiveis(leitura)):
            achados.append("sequência proibida")
    return achados


def _textos(valor: Any) -> list[str]:
    if isinstance(valor, str):
        return [valor]
    if isinstance(valor, dict):
        return [t for v in valor.values() for t in _textos(v)]
    if isinstance(valor, list):
        return [t for v in valor for t in _textos(v)]
    return []


def _retratos(markdown: str) -> list[dict[str, Any]]:
    """O retrato novo e o legado (o caso cru gravado em todos os campos) relido."""
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": markdown}
    novo = snapshot_publico(
        "Documentos",
        [{"papel": "user", "conteudo": "Quais documentos?", "criada_em": AGORA, "resultado": None},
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
    return [novo, retrato_vigente(gravado, ["Quais documentos?"])]


def _sem_revelar(markdown: str) -> None:
    for retrato in _retratos(markdown):
        for texto in _textos(retrato):
            assert not _revela(texto), (markdown, texto, _revela(texto))


# ------------ as reproduções do Lince em accb7d2, com o JSON exato

_URL_ESPACOS = "https://example.com/529%20982%20247%2025"


@pytest.mark.parametrize(
    ("markdown", "esperado"),
    [
        # o "%" literal antes do DV: o unquote consumiria os dois algarismos
        ("Registro 529.982.247%25 no informe.", "Registro [CPF] no informe."),
        ("| A | Registro |\n|---|---|\n| x | 529.982.247%25 |", "A\n\nRegistro\n\nx\n\n[CPF]"),
        ("```\nRegistro 529.982.247%25 no informe.\n```", "Registro [CPF] no informe."),
        ("1. item correto\n529. 982247%25", "-  item correto\n\n[CPF]"),
        # a URL delimitada no original: o %20 decodificado não a abre
        (f"Consulte {_URL_ESPACOS} no recibo.", "Consulte [link] no recibo."),
        (f"| A | URL |\n|---|---|\n| x | {_URL_ESPACOS} |", "A\n\nURL\n\nx\n\n[link]"),
        ("Consulte https%3A%2F%2Fexample.com%2F529%20982%20247%2025 no recibo.",
         "Consulte [link] no recibo."),
        # controles
        ("[a fonte](https://example.com/?cpf=52998224725) consta.", "a fonte consta."),
        ("O total de R$ 1.234.567,89 está no dossiê.", "O total de R$ 1.234.567,89 está no dossiê."),
    ],
)  # fmt: skip
def test_reproducao_do_lince_sai_exata_nos_dois_retratos(markdown: str, esperado: str) -> None:
    for retrato in _retratos(markdown):
        assert retrato["mensagens"][1]["conteudo"] == esperado
    _sem_revelar(markdown)


@pytest.mark.parametrize("corte", range(1, 11))
def test_percent_em_cada_corte_interno_do_cpf(corte: int) -> None:
    markdown = f"Registro {CPF_DIGITOS[:corte]}%{CPF_DIGITOS[corte:]} no informe."

    for retrato in _retratos(markdown):
        assert retrato["mensagens"][1]["conteudo"] == "Registro [CPF] no informe."
    _sem_revelar(markdown)


@pytest.mark.parametrize("corte", range(1, 11))
def test_espaco_codificado_em_cada_corte_interno_da_url(corte: int) -> None:
    url = f"https://example.com/{CPF_DIGITOS[:corte]}%20{CPF_DIGITOS[corte:]}"
    markdown = f"Consulte {url} no recibo."

    for retrato in _retratos(markdown):
        assert retrato["mensagens"][1]["conteudo"] == "Consulte [link] no recibo."
    _sem_revelar(markdown)


# ------------ casos gerados ao acaso

_SEPARADORES = ["", ".", "-", "/", " ", "\\.", "_", " - ", "*", "~"]
_EMBRULHOS = [
    "Registro {} no informe.",
    "Registro **{}** no informe.",
    "Registro *{}* no informe.",
    "Registro `{}` no informe.",
    "Registro [{}](https://example.com/) no informe.",
    "Veja [o doc](https://example.com/{}) no informe.",
    "Consulte https://example.com/{} no recibo.",
    "| A | B |\n|---|---|\n| x | {} |",
    "1. {}",
    "- {}",
    "## {}",
    "```\n{}\n```",
    "> {}",
    "[doc]: https://example.com/{}\n\nVeja [doc].",
]


def _formatado(rng: random.Random, digitos: str, grupos: list[int]) -> str:
    partes, i = [], 0
    for tamanho in grupos:
        partes.append(digitos[i : i + tamanho])
        i += tamanho
    return "".join(p + (rng.choice(_SEPARADORES) if k < len(partes) - 1 else "")
                   for k, p in enumerate(partes))  # fmt: skip


def _disfarcado(rng: random.Random, texto: str) -> str:
    """Um subconjunto aleatório dos caracteres codificado (percent ou entidade) e invisíveis."""
    saida = []
    for c in texto:
        sorte = rng.random()
        if c.isalnum() and sorte < 0.15:
            saida.append(f"%{ord(c):02X}")
        elif c.isalnum() and sorte < 0.25:
            saida.append(f"&#{ord(c)};" if rng.random() < 0.5 else f"&#x{ord(c):x};")
        else:
            saida.append(c)
        if rng.random() < 0.08:
            saida.append(rng.choice(_INVISIVEIS))
    return "".join(saida)


def _gerados(quantos: int) -> list[str]:
    rng = random.Random(210)  # noqa: S311 (semente fixa, não é criptografia)
    casos = []
    for _ in range(quantos):
        tipo = rng.random()
        if tipo < 0.45:
            dado = _formatado(rng, CPF_DIGITOS, [3, 3, 3, 2])
        elif tipo < 0.8:
            dado = _formatado(rng, CNPJ_DIGITOS, [2, 3, 3, 4, 2])
        else:
            dado = (
                rng.choice(["cpf:", "<cpf:", "&lt;cpf:"])
                + PSEUDO_MIOLO
                + rng.choice(["", ">", "&gt;"])
            )
        casos.append(rng.choice(_EMBRULHOS).format(_disfarcado(rng, dado)))
    return casos


@pytest.mark.parametrize("markdown", _gerados(240))
def test_oraculo_nenhuma_leitura_da_saida_revela_o_dado(markdown: str) -> None:
    _sem_revelar(markdown)
