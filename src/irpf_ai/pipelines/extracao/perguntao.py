"""Perguntão IRPF (PDF da Receita) para perguntas com capítulo, subtópico e página.

Estrutura do PDF: capítulo em corpo >= 13 pt, subtópico em negrito maiúsculo,
pergunta iniciada por ``NNN —`` (enunciado em negrito) e resposta em texto normal.
Só entram perguntas de capítulos mapeados em ``ConfigPerguntao.capitulos``.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

import pymupdf

from irpf_ai.pipelines.comum import Unidade, normalizar_titulo
from irpf_ai.pipelines.config import ConfigPerguntao

_INICIO_PERGUNTA = re.compile(r"^(\d{3})\s*[\u2012-\u2015\u2212-]\s*(.*)$")
_TAMANHO_CAPITULO = 13.0
_RODAPE = re.compile(r"^(\d{1,3}|Retorno ao sum[aá]rio)$", re.I)


@dataclass
class _Linha:
    texto: str
    negrito: bool
    tamanho: float
    pagina: int
    marcador: bool = False


@dataclass
class _Pergunta:
    numero: int
    pagina: int
    capitulo: str
    subtopico: str
    enunciado: list[str] = field(default_factory=list)
    resposta: list[str] = field(default_factory=list)
    lendo_enunciado: bool = True


@dataclass
class RelatorioPerguntao:
    total: int = 0
    incluidas: int = 0
    por_capitulo: Counter[str] = field(default_factory=Counter)
    capitulos_desconhecidos: list[str] = field(default_factory=list)
    numeros_faltantes: list[int] = field(default_factory=list)


def _linhas(doc: pymupdf.Document) -> list[_Linha]:
    saida: list[_Linha] = []
    for indice, pagina in enumerate(doc):
        altura = pagina.rect.height
        dados = pagina.get_text("dict")
        for bloco in dados["blocks"]:
            for linha in bloco.get("lines", []):
                spans = [s for s in linha["spans"] if s["text"].strip()]
                if not spans:
                    continue
                texto = re.sub(r"\s+", " ", "".join(s["text"] for s in linha["spans"])).strip()
                y = linha["bbox"][1]
                if _RODAPE.match(texto) and (y > altura * 0.9 or "retorno" in texto.lower()):
                    continue
                s0 = spans[0]
                negrito = bool(s0["flags"] & 16) or "bold" in s0["font"].lower()
                marcador = len(texto) == 1 and not texto.isalnum()
                saida.append(_Linha(texto, negrito, float(s0["size"]), indice + 1, marcador))
    return saida


def _parse(linhas: list[_Linha]) -> list[_Pergunta]:
    perguntas: list[_Pergunta] = []
    capitulo = ""
    subtopico = ""
    capitulo_aberto = False  # linhas grandes consecutivas formam um só título
    pendentes: list[str] = []  # negrito maiúsculo: subtópico se vier pergunta em seguida
    prefixo = ""
    atual: _Pergunta | None = None
    proximo = 1

    def descarregar_pendentes() -> None:
        nonlocal pendentes
        if atual is not None and pendentes:
            atual.resposta.extend(pendentes)
        pendentes = []

    for ln in linhas:
        if ln.tamanho >= _TAMANHO_CAPITULO:
            descarregar_pendentes()
            capitulo = f"{capitulo} {ln.texto}" if capitulo_aberto else ln.texto
            capitulo_aberto = True
            subtopico = ""
            if atual is not None:
                atual = None
            continue
        capitulo_aberto = False
        if ln.marcador:
            prefixo = "- "
            continue
        m = _INICIO_PERGUNTA.match(ln.texto)
        if m and int(m.group(1)) == proximo and ln.negrito:
            if pendentes:
                subtopico = " ".join(pendentes)
                pendentes = []
            atual = _Pergunta(
                numero=proximo, pagina=ln.pagina, capitulo=capitulo, subtopico=subtopico
            )
            atual.enunciado.append(m.group(2))
            perguntas.append(atual)
            proximo += 1
            prefixo = ""
            continue
        if ln.negrito and ln.texto.isupper() and (atual is None or not atual.lendo_enunciado):
            pendentes.append(ln.texto)
            continue
        if atual is None:
            pendentes = []
            continue
        descarregar_pendentes()
        texto = prefixo + ln.texto
        prefixo = ""
        if atual.lendo_enunciado and ln.negrito:
            atual.enunciado.append(texto)
        else:
            atual.lendo_enunciado = False
            atual.resposta.append(texto)
    descarregar_pendentes()
    return perguntas


_FIM_DE_PARAGRAFO = re.compile(r"[.:;?!)]$")
_INICIO_DE_ITEM = re.compile(
    r"^(- |\d+\s*[-\u2013.)]\s|[a-z]\)\s|Consulte\b|Notas?:|Atenção:)", re.I
)


def refluir(linhas: list[str]) -> str:
    """Junta as quebras de linha do PDF em parágrafos, mantendo itens e notas separados."""
    paragrafos: list[str] = []
    for ln in linhas:
        if (
            paragrafos
            and not _FIM_DE_PARAGRAFO.search(paragrafos[-1])
            and not _INICIO_DE_ITEM.match(ln)
        ):
            paragrafos[-1] = f"{paragrafos[-1]} {ln}"
        else:
            paragrafos.append(ln)
    return "\n".join(paragrafos)


def extrair_perguntas(
    pdf: bytes,
    cfg: ConfigPerguntao,
    *,
    url: str,
    capturado_em: datetime,
    hash_origem: str,
) -> tuple[list[Unidade], RelatorioPerguntao]:
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        perguntas = _parse(_linhas(doc))

    rel = RelatorioPerguntao(total=len(perguntas))
    if perguntas:
        rel.numeros_faltantes = sorted(
            set(range(1, perguntas[-1].numero + 1)) - {p.numero for p in perguntas}
        )
    unidades: list[Unidade] = []
    for p in perguntas:
        chave = normalizar_titulo(p.capitulo)
        rel.por_capitulo[chave] += 1
        if chave not in cfg.capitulos:
            if chave not in cfg.capitulos_excluidos and chave not in rel.capitulos_desconhecidos:
                rel.capitulos_desconhecidos.append(chave)
            continue
        enunciado = " ".join(p.enunciado).strip()
        resposta = refluir(p.resposta).strip()
        unidades.append(
            Unidade(
                id=f"{cfg.id_prefixo}:q{p.numero:03d}",
                fonte_id=cfg.fonte_id,
                tipo="pergunta",
                titulo=enunciado,
                texto=f"{p.numero:03d} — {enunciado}\n{resposta}".strip(),
                hierarquia=[h for h in (p.capitulo, p.subtopico) if h],
                url=f"{url}#page={p.pagina}",
                pagina=p.pagina,
                numero=p.numero,
                capitulo=p.capitulo,
                secoes_sugeridas=cfg.capitulos[chave],
                ano_calendario=cfg.ano_calendario,
                capturado_em=capturado_em,
                hash_origem=hash_origem,
                metodo="pdf_texto",
            )
        )
    rel.incluidas = len(unidades)
    return unidades, rel
