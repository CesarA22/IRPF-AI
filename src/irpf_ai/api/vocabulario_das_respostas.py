"""Gera a lista `vocabulario_das_respostas` do `nao_nomes.yaml` (#272, decisão do Maestro).

É o vocabulário que as respostas do sistema usam: as palavras que aparecem em minúsculas no
texto público do Grafo 1 (o seed da Receita em `data/seed`) e nas respostas gravadas do roteiro
(`evals/respostas/demo.json`). Fora da posição de nome, a palavra da pergunta que está na lista
não vira eco, e "art", "trata" e "limite" deixam de virar [nome] na resposta. Em posição de nome
(depois de pista, com maiúscula, vizinha de nome), o eco continua vencendo.

Ficam fora da lista:
- os nomes e sobrenomes comuns (`sobrenomes_comuns`), que continuam eco como hoje;
- as palavras dos nomes das pessoas do seed sintético;
- as que já estão em outra lista.

Uso: `uv run python -m irpf_ai.api.vocabulario_das_respostas`. Ele mostra o que entra e o que sai
e regrava a lista com a versão nova. Revise o diff antes de subir.
"""

import json
import re
import sys
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from irpf_ai.api.publico import _PALAVRA, NAO_NOMES, _canonico, _listas, _normal

RAIZ = Path(__file__).resolve().parents[3]
FONTES_DO_SEED = (
    RAIZ / "data" / "seed" / "ontologia",
    RAIZ / "data" / "seed" / "fontes_receita.yaml",
    RAIZ / "data" / "seed" / "fontes_legislacao.yaml",
    RAIZ / "data" / "seed" / "curadoria",
    RAIZ / "data" / "seed" / "declaracao",
)
RESPOSTAS = RAIZ / "evals" / "respostas" / "demo.json"
SINTETICOS = RAIZ / "data" / "seed" / "sinteticos" / "dossies.yaml"
CHAVE = "vocabulario_das_respostas"
# As outras listas: o que já está nelas não precisa entrar de novo.
_OUTRAS = (
    "grafo1", "funcionais", "substantivos", "bens", "pistas_de_pessoa", "siglas",
    "marcadores_de_empresa", "sobrenomes_comuns",
)  # fmt: skip
_LARGURA = 96


def _textos(valor: Any) -> Iterator[str]:
    if isinstance(valor, str):
        yield valor
    elif isinstance(valor, dict):
        for item in valor.values():
            yield from _textos(item)
    elif isinstance(valor, list):
        for item in valor:
            yield from _textos(item)


def _arquivos_do_seed() -> Iterator[Path]:
    for fonte in FONTES_DO_SEED:
        yield from sorted(fonte.rglob("*.yaml")) if fonte.is_dir() else [fonte]


def _textos_das_fontes() -> Iterator[str]:
    for arquivo in _arquivos_do_seed():
        yield from _textos(yaml.safe_load(arquivo.read_text(encoding="utf-8")))
    respostas = json.loads(RESPOSTAS.read_text(encoding="utf-8"))["respostas"]
    for resposta in respostas.values():
        yield resposta.get("answer") or ""
        for afirmacao in resposta.get("claims") or []:
            yield afirmacao.get("texto") or ""


def _partes(texto: str, *, so_minusculas: bool) -> Iterator[str]:
    for m in _PALAVRA.finditer(_canonico(texto)):
        palavra = m.group(0)
        if so_minusculas and not palavra[:1].islower():
            continue
        for parte in re.split(r"['-]", _normal(palavra)):
            if len(parte) >= 3 and parte.isalpha():
                yield parte


def _nomes_sinteticos() -> set[str]:
    pessoas = yaml.safe_load(SINTETICOS.read_text(encoding="utf-8"))["pessoas"]
    return {p for nome in _textos(pessoas) for p in _partes(nome, so_minusculas=False)}


def gerar() -> list[str]:
    """A lista nova, em ordem: as palavras em minúsculas das fontes, menos as das outras listas,
    os nomes comuns e os nomes das pessoas sintéticas."""
    listas = _listas()
    fora = set().union(*(listas[c] for c in _OUTRAS)) | _nomes_sinteticos()
    vistas = {p for texto in _textos_das_fontes() for p in _partes(texto, so_minusculas=True)}
    return sorted(vistas - fora)


def _bloco(palavras: list[str]) -> str:
    linhas, linha = [], "  "
    for palavra in palavras:
        if len(linha) + len(palavra) + 1 > _LARGURA and linha.strip():
            linhas.append(linha.rstrip())
            linha = "  "
        linha += palavra + " "
    if linha.strip():
        linhas.append(linha.rstrip())
    return f"{CHAVE}: >-\n" + "\n".join(linhas) + "\n"


def _versao_nova(atual: str, hoje: date) -> str:
    dia, _, numero = atual.partition(".")
    if dia == hoje.isoformat() and numero.isdigit():
        return f"{dia}.{int(numero) + 1}"
    return f"{hoje.isoformat()}.1"


def regravar(texto: str, palavras: list[str], hoje: date) -> str:
    """O `nao_nomes.yaml` com a lista nova no lugar da antiga e a versão nova."""
    bloco = re.compile(rf"^{CHAVE}: >-\n(?:  .*\n?)*", re.MULTILINE)
    if bloco.search(texto) is None:
        msg = f"sem o bloco {CHAVE} no nao_nomes.yaml"
        raise ValueError(msg)
    texto = bloco.sub(lambda _: _bloco(palavras), texto, count=1)
    versao = re.search(r'^versao: "([^"]+)"', texto, re.MULTILINE)
    if versao is None:
        msg = "sem a versão no nao_nomes.yaml"
        raise ValueError(msg)
    nova = _versao_nova(versao.group(1), hoje)
    return texto[: versao.start(1)] + nova + texto[versao.end(1) :]


def main() -> int:
    texto = NAO_NOMES.read_text(encoding="utf-8")
    atual = set((yaml.safe_load(texto).get(CHAVE) or "").split())
    novas = gerar()
    entram, saem = sorted(set(novas) - atual), sorted(atual - set(novas))
    sys.stdout.write(
        f"entram {len(entram)}: {' '.join(entram)}\nsaem {len(saem)}: {' '.join(saem)}\n"
    )
    if entram or saem:
        # newline="\n": no Windows, o write_text gravaria CRLF.
        NAO_NOMES.write_text(regravar(texto, novas, date.today()), encoding="utf-8", newline="\n")
        sys.stdout.write(f"{NAO_NOMES.name}: {len(novas)} palavras, versão nova\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
