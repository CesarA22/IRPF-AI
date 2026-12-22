"""Camada 1 do Classificador: o tipo pelo título, com as regras de ``regras.yaml``.

A comparação é sobre o cabeçalho normalizado (maiúsculas, sem acento, só letras, dígitos e
espaço simples). Nenhum trecho do documento sai daqui: o resultado diz só QUAL regra casou e
em que página e linha.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from irpf_ai.agents.classificador.modelos import Evidencia

REGRAS = Path(__file__).with_name("regras.yaml")
_NAO_ALFANUMERICO = re.compile(r"[^A-Z0-9]+")
# O pseudônimo (64 hex) vira só "CPF" antes de normalizar: não pode esticar as janelas de
# distância dos padrões nem formar palavra por acaso.
_TOKEN = re.compile(r"<cpf:[0-9a-f]{64}>")


@dataclass(frozen=True)
class Titulo:
    padrao: re.Pattern[str]
    secoes: tuple[int, ...] | None  # restrição ao SUBSIDIA; None = todas


@dataclass(frozen=True)
class Contraparte:
    """Rótulo da outra parte e as seções que ela decide: com pseudônimo de CPF (pessoa
    física) ou com CNPJ (pessoa jurídica)."""

    rotulos: re.Pattern[str]
    pf: tuple[int, ...]
    pj: tuple[int, ...]


@dataclass(frozen=True)
class Papel:
    nome: str
    rotulos: re.Pattern[str]
    secoes: tuple[int, ...]
    contraparte: Contraparte | None = None


@dataclass(frozen=True)
class RegraTipo:
    codigo: str
    titulos: tuple[Titulo, ...]
    exclui: tuple[re.Pattern[str], ...]
    papeis: tuple[Papel, ...] = ()


@dataclass(frozen=True)
class Achado:
    evidencia: Evidencia
    secoes: tuple[int, ...] | None


@dataclass(frozen=True)
class Regras:
    versao: str
    linhas_cabecalho: int  # alcance das exclusões
    tipos: tuple[RegraTipo, ...]
    linhas_titulo: int = 12  # alcance dos títulos: o topo do documento


@dataclass(frozen=True)
class LinhaCabecalho:
    pagina: int
    linha: int
    texto: str  # normalizado


def normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return _NAO_ALFANUMERICO.sub(" ", sem_acento.upper()).strip()


def _titulo(item: str | dict[str, object]) -> Titulo:
    if isinstance(item, str):
        return Titulo(re.compile(item), None)
    secoes = item.get("secoes")
    return Titulo(
        re.compile(str(item["padrao"])),
        tuple(sorted(int(str(n)) for n in secoes)) if isinstance(secoes, list) else None,
    )


def _secoes(valor: object) -> tuple[int, ...]:
    if not isinstance(valor, list):
        raise ValueError("seções precisam ser uma lista")
    return tuple(sorted(int(str(n)) for n in valor))


def _papel(nome: str, item: dict[str, Any]) -> Papel:
    contraparte = item.get("contraparte")
    return Papel(
        nome=nome,
        rotulos=re.compile(str(item["rotulos"])),
        secoes=_secoes(item["secoes"]),
        contraparte=None
        if contraparte is None
        else Contraparte(
            re.compile(str(contraparte["rotulos"])),
            _secoes(contraparte["pf"]),
            _secoes(contraparte["pj"]),
        ),
    )


@cache
def carregar(caminho: Path = REGRAS) -> Regras:
    dados = yaml.safe_load(caminho.read_text(encoding="utf-8"))
    tipos = tuple(
        RegraTipo(
            codigo=codigo,
            titulos=tuple(_titulo(t) for t in regra["titulos"]),
            exclui=tuple(re.compile(p) for p in regra.get("exclui") or ()),
            papeis=tuple(_papel(n, p) for n, p in (regra.get("papeis") or {}).items()),
        )
        for codigo, regra in dados["tipos"].items()
    )
    return Regras(
        str(dados["versao"]),
        int(dados["linhas_cabecalho"]),
        tipos,
        int(dados["linhas_titulo"]),
    )


def cabecalho(paginas: tuple[str, ...], limite: int) -> list[LinhaCabecalho]:
    """As primeiras ``limite`` linhas não vazias do documento, normalizadas."""
    linhas: list[LinhaCabecalho] = []
    for p, texto in enumerate(paginas, start=1):
        for n, bruta in enumerate(texto.splitlines(), start=1):
            norm = normalizar(_TOKEN.sub(" CPF ", bruta))
            if norm:
                linhas.append(LinhaCabecalho(p, n, norm))
                if len(linhas) == limite:
                    return linhas
    return linhas


def _linha_do_offset(linhas: list[LinhaCabecalho], offset: int) -> int:
    """Índice, no cabeçalho, da linha que contém o offset do texto juntado."""
    inicio = 0
    for i, linha in enumerate(linhas):
        fim = inicio + len(linha.texto)
        if offset <= fim:
            return i
        inicio = fim + 1  # o espaço da junção
    return len(linhas) - 1


def candidatos(paginas: tuple[str, ...], regras: Regras | None = None) -> dict[str, Achado]:
    """``{codigo: achado}`` dos tipos cujo título casa e que nenhuma exclusão retira.

    O título vale só nas primeiras ``linhas_titulo`` linhas; a exclusão, em todo o cabeçalho
    (``linhas_cabecalho``, mais linhas): a evidência contra o tipo vai mais longe que a a
    favor. As linhas são juntadas por espaço, para valer o título quebrado em duas linhas. O
    achado é a primeira regra do tipo que casa (página e linha do início do casamento).
    """
    regras = regras or carregar()
    linhas = cabecalho(paginas, max(regras.linhas_cabecalho, regras.linhas_titulo))
    if not linhas:
        return {}
    topo = linhas[: regras.linhas_titulo]
    junto = " ".join(linha.texto for linha in linhas[: regras.linhas_cabecalho])
    junto_topo = " ".join(linha.texto for linha in topo)
    achados: dict[str, Achado] = {}
    for tipo in regras.tipos:
        if any(e.search(junto) for e in tipo.exclui):
            continue
        for i, titulo in enumerate(tipo.titulos, start=1):
            m = titulo.padrao.search(junto_topo)
            if m is not None:
                onde = topo[_linha_do_offset(topo, m.start())]
                evidencia = Evidencia(onde.pagina, onde.linha, f"{tipo.codigo}/titulo-{i}")
                achados[tipo.codigo] = Achado(evidencia, titulo.secoes)
                break
    return achados
