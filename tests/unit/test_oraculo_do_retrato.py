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


def _sem_vazios(texto: str) -> str:
    """O sinal onde não há caractere (U+FFFD, uso privado, código sem uso, metade de par) lido
    como nada: o markdown põe U+FFFD no lugar do controle escrito em código."""
    return "".join(
        c for c in texto if c != "\ufffd" and unicodedata.category(c) not in ("Cs", "Co", "Cn")
    )


_LIMITE_DO_ORACULO = 4000


def _nfkc(texto: str) -> str:
    return unicodedata.normalize("NFKC", texto)


def _fecho(textos: set[str]) -> set[str]:
    """O fecho, com a BIBLIOTECA PADRÃO (independente da implementação), de `unquote`,
    `html.unescape`, remoção de invisíveis, remoção do que não é caractere e NFKC, em qualquer
    ordem, até não haver leitura
    nova: TODAS as leituras intermediárias entram."""
    vistas, fila = set(textos), list(textos)
    while fila:
        atual = fila.pop()
        for operacao in (unquote, html.unescape, _sem_invisiveis, _sem_vazios, _nfkc):
            nova = operacao(atual)
            if nova not in vistas:
                vistas.add(nova)
                fila.append(nova)
                assert len(vistas) < _LIMITE_DO_ORACULO, "a saída não estabiliza"
    return vistas


def _leituras(texto: str) -> set[str]:
    """Todas as leituras de um texto de saída: o fecho das decodificações e, de cada leitura,
    o markdown renderizado (o texto e os atributos), de novo com o fecho."""
    formas = _fecho({texto})
    renderizadas: set[str] = set()
    for forma in formas:
        pagina = _HTML.render(forma)
        renderizadas.add(re.sub(r"<[^>]+>", " ", pagina))
        renderizadas |= set(re.findall(r'="([^"]*)"', pagina))
    return formas | _fecho(renderizadas)


def _pedacos(digitos: str, tamanho: int = 5) -> set[str]:
    return {digitos[i : i + tamanho] for i in range(len(digitos) - tamanho + 1)}


_PROIBIDOS = _pedacos(CPF_DIGITOS) | _pedacos(CNPJ_DIGITOS)


def _revela(texto: str) -> list[str]:
    """O que alguma leitura do texto revela (vazio se nada)."""
    achados = []
    for leitura in _leituras(texto):
        reduzido = re.sub(r"[^0-9A-Za-z:]", "", unicodedata.normalize("NFKC", leitura))
        achados += [p for p in _PROIBIDOS if p in reduzido]
        # O miolo partido por marca de HTML escrita como texto ("7b3e<i>7b3e"): também sem ela.
        sem_marcas = re.sub(r"<[^<>]*>", "", unicodedata.normalize("NFKC", leitura))
        juntos = (reduzido, re.sub(r"[^0-9A-Za-z:]", "", sem_marcas))
        if any(PSEUDO_MIOLO[:16] in j.lower() for j in juntos):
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
        # rodada 2 da dirigida (Lince em d8f3ed3): separador e invisível em UTF-8 codificado,
        # a leitura intermediária ("%" literal antes do DV) e o ponto em quatro camadas
        ("Registro 529%C2%A0982%C2%A0247%C2%A025 no informe.", "Registro [CPF] no informe."),
        ("Registro 529%E2%80%8B982%E2%80%8B247%E2%80%8B25 no informe.",
         "Registro [CPF] no informe."),
        ("Consulte https://example.com/529%C2%A0982%C2%A0247%C2%A025 no recibo.",
         "Consulte [link] no recibo."),
        ("Consulte https://example.com/529%E2%80%8B982%E2%80%8B247%E2%80%8B25 no recibo.",
         "Consulte [link] no recibo."),
        (f"Titular c%E2%80%8Bpf:{PSEUDO_MIOLO} consta.", "Titular [CPF] consta."),
        ("Registro 529%2E982%2E247%2525 no informe.", "Registro [CPF] no informe."),
        ("Registro 529%25252E982%25252E247%25252D25 no informe.", "Registro [CPF] no informe."),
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


_SEPARADORES_UNICODE = ["\u00a0", "\u2009", "\u202f", "\u3000", "\u00b7", "\u2013", "\u2212"]


def _codificado(rng: random.Random, c: str) -> str:
    """Uma camada de codificação de um caractere: percent em UTF-8 ou referência numérica."""
    sorte = rng.random()
    if sorte < 0.5:
        return "".join(f"%{b:02X}" for b in c.encode("utf-8"))
    if sorte < 0.75:
        return f"&#{ord(c)};"
    return f"&#x{ord(c):x};"


def _em_camadas(rng: random.Random, c: str) -> str:
    """O caractere codificado em 1 a 4 camadas (o "%" e o "&" da camada anterior também)."""
    texto = c
    for _ in range(rng.randint(1, 4)):
        texto = "".join(_codificado(rng, ch) if ch in "%&" or ch == texto else ch for ch in texto)
        if len(texto) > 1 and rng.random() < 0.5:
            texto = "".join(_codificado(rng, ch) if ch in "%&" else ch for ch in texto)
    return texto


def _disfarcado(rng: random.Random, texto: str) -> str:
    """Um subconjunto aleatório dos caracteres (algarismo, letra, separador) codificado em
    camadas; invisíveis e separadores Unicode, crus ou codificados, no meio. O extra só entra
    entre dois algarismos (ou hexadecimais): ao lado de um separador, passaria de 3 seguidos, e
    pela regra o número já não seria um só."""
    saida = []
    for k, c in enumerate(texto):
        saida.append(_em_camadas(rng, c) if rng.random() < 0.3 else c)
        entre_algarismos = k + 1 < len(texto) and c.isalnum() and texto[k + 1].isalnum()
        if entre_algarismos and rng.random() < 0.15:
            extra = rng.choice(_INVISIVEIS + _SEPARADORES_UNICODE)
            saida.append(_em_camadas(rng, extra) if rng.random() < 0.5 else extra)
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


# O pseudônimo nas formas da revisão do #216 (Vitral): sinal no prefixo e antes do miolo, o que
# não é caractere no prefixo, marca de HTML no meio, palavra colada no fim (com 8 hexadecimais
# seguidos no fim, sai mesmo assim).
_PREFIXOS = [
    "cpf:", "<cpf:", "&lt;cpf:", "C.P.F.: ", "c pf:", "c-pf:", "cpf \U0001f539: ", "cpf:\"",
    "c\ufffdpf:", "c\ue000pf:", "c&#1;pf:", "c&#0;pf:", "cp&#xFDD0;f:", "c<b>pf</b>:",
    "**cpf**: ", "c%EF%BF%BDpf:",
]  # fmt: skip
_MARCAS_NO_MIOLO = ["", "<i>", "</i>", "<!-- n -->", "<br>", "&#8203;", " ", "\U0001f539"]
_SUFIXOS = ["", ">", "&gt;", "xyz", "o", '"', " consta"]


def _gerados_pseudonimo(quantos: int) -> list[str]:
    rng = random.Random(216)  # noqa: S311 (semente fixa, não é criptografia)
    casos = []
    for _ in range(quantos):
        corte = rng.randrange(1, len(PSEUDO_MIOLO))
        miolo = PSEUDO_MIOLO[:corte] + rng.choice(_MARCAS_NO_MIOLO) + PSEUDO_MIOLO[corte:]
        dado = rng.choice(_PREFIXOS) + miolo + rng.choice(_SUFIXOS)
        casos.append(rng.choice(_EMBRULHOS).format(dado))
    return casos


@pytest.mark.parametrize("markdown", _gerados_pseudonimo(160))
def test_oraculo_pseudonimo_nas_formas_novas(markdown: str) -> None:
    _sem_revelar(markdown)


def test_sem_estabilizar_o_trecho_sai_oculto() -> None:
    """O ponto em 300 camadas aninhadas ("%2525...2E") passa do limite de leituras: o trecho
    sai [omitido], no markdown da resposta e nos campos de texto plano."""
    markdown = "Registro 529%" + "25" * 300 + "2E982.247-25 no informe."

    for retrato in _retratos(markdown):
        assert retrato["mensagens"][1]["conteudo"] == "[omitido]"
        assert retrato["mensagens"][1]["citacoes"][0]["texto"] == "[omitido]"
    _sem_revelar(markdown)
