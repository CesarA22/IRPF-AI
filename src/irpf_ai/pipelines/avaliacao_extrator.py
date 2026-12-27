"""Acerto do Extrator (#91) sobre documentos SINTÉTICOS com gabarito.

Simula a ingestão do #5: PDF → texto por página (``pdfplumber``) → ``pseudonimizar_texto``
com uma chave de avaliação (nunca a de um ambiente). Mede, por campo, o acerto nos documentos
limpos e, nas armadilhas, se o documento foi para revisão. Meta da #91: 95% ou mais nos campos
numéricos e de identificação. Nada de CPF, nome ou texto do documento na saída.
"""

from __future__ import annotations

import hashlib
import io
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

import pdfplumber
from pydantic import SecretStr

from irpf_ai.agents.extrator import (
    ata_lucros,
    darf,
    ecac_darfs,
    ecac_fontes,
    informe_financeiro,
    informe_pj,
    recibo,
)
from irpf_ai.agents.extrator.extrator import extrair
from irpf_ai.agents.extrator.modelos import DocumentoEntrada, PaginaEntrada
from irpf_ai.core.security import pseudonimizar_cpf, pseudonimizar_texto
from irpf_ai.pipelines.documentos_sinteticos import DocSintetico

CHAVE_AVALIACAO = SecretStr("avaliacao-extrator-sintetico-" + "0" * 32)
META = 0.95
GRUPOS: dict[str, dict[str, tuple[str, ...]]] = {
    "TD-INFORME-RENDIMENTOS-PJ": {"numerico": informe_pj.NUMERICOS,
                                  "identificacao": informe_pj.IDENTIFICACAO},
    "TD-DARF": {"numerico": darf.NUMERICOS, "identificacao": darf.IDENTIFICACAO},
    # saldos por produto ("saldo:<produto>:<ano>") entram como numéricos pelo prefixo
    "TD-INFORME-FINANCEIRO": {"numerico": informe_financeiro.FIXOS_NUMERICOS,
                              "identificacao": informe_financeiro.IDENTIFICACAO},
    "TD-RECIBO-DESPESA-DEDUTIVEL": {"numerico": recibo.NUMERICOS,
                                    "identificacao": recibo.IDENTIFICACAO},
    "TD-RELATORIO-FONTES-PAGADORAS": {"identificacao": ecac_fontes.IDENTIFICACAO},
    "TD-RELACAO-DARFS": {"identificacao": ecac_darfs.IDENTIFICACAO},
    "TD-ATA-APROVACAO-LUCROS": {"numerico": ata_lucros.NUMERICOS,
                                "identificacao": ata_lucros.IDENTIFICACAO},
}  # fmt: skip
# Campos por linha ("<campo>:NN", "total:<coluna>"): o grupo vem do prefixo.
GRUPOS_POR_LINHA = {
    "TD-RELATORIO-FONTES-PAGADORAS": {"numerico": ecac_fontes.NUMERICOS_LINHA,
                                      "identificacao": ecac_fontes.IDENTIFICACAO_LINHA},
    "TD-RELACAO-DARFS": {"numerico": ecac_darfs.NUMERICOS_LINHA,
                         "identificacao": ecac_darfs.IDENTIFICACAO_LINHA},
}  # fmt: skip


def _grupo(tipo: str, nome: str, grupo_de: dict[str, str]) -> str | None:
    if nome in grupo_de:
        return grupo_de[nome]
    if nome.startswith("saldo"):
        return "numerico"
    prefixo = nome.split(":")[0]
    for grupo, prefixos in GRUPOS_POR_LINHA.get(tipo, {}).items():
        if prefixo in prefixos:
            return grupo
    return None


def ingerir(doc: DocSintetico) -> DocumentoEntrada:
    pdf = doc.pdf()
    with pdfplumber.open(io.BytesIO(pdf)) as arquivo:
        textos = [p.extract_text() or "" for p in arquivo.pages]
    paginas = [
        PaginaEntrada(n, pseudonimizar_texto(t, CHAVE_AVALIACAO), doc.confianca_ocr)
        for n, t in enumerate(textos, start=1)
    ]
    return DocumentoEntrada(doc.nome, hashlib.sha256(pdf).hexdigest(), paginas, doc.ano_calendario)


@dataclass
class Placar:
    acertos: int = 0
    total: int = 0

    def somar(self, ok: bool) -> None:
        self.acertos += ok
        self.total += 1

    @property
    def taxa(self) -> float:
        return self.acertos / self.total if self.total else 1.0


@dataclass
class Resultado:
    por_campo: dict[str, dict[str, Placar]] = field(default_factory=lambda: defaultdict(dict))
    por_grupo: dict[str, dict[str, Placar]] = field(default_factory=lambda: defaultdict(dict))
    limpos_em_revisao: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    armadilhas: dict[str, dict[str, bool]] = field(default_factory=lambda: defaultdict(dict))

    def resumo(self) -> dict[str, Any]:
        return {
            "por_tipo": {
                tipo: {
                    "campos": {c: round(p.taxa, 4) for c, p in sorted(campos.items())},
                    "grupos": {g: round(p.taxa, 4) for g, p in self.por_grupo[tipo].items()},
                    "limpos_em_revisao": self.limpos_em_revisao.get(tipo, []),
                    "armadilhas_detectadas": self.armadilhas.get(tipo, {}),
                }
                for tipo, campos in self.por_campo.items()
            },
            "meta": META,
            "atingiu_meta": self.atingiu_meta(),
        }

    def atingiu_meta(self) -> bool:
        """Sem amostra limpa de algum tipo avaliado, não há meta a declarar."""
        tipos = set(self.por_grupo) | set(self.armadilhas)
        if not tipos or any(not self.por_grupo.get(t) for t in tipos):
            return False
        grupos_ok = all(p.taxa >= META for g in self.por_grupo.values() for p in g.values())
        armadilhas_ok = all(all(d.values()) for d in self.armadilhas.values())
        return grupos_ok and armadilhas_ok


def avaliar(docs: list[DocSintetico]) -> Resultado:
    r = Resultado()
    for doc in docs:
        ext = extrair(ingerir(doc))
        if doc.esperado == "revisao":
            r.armadilhas[doc.tipo][doc.armadilha or doc.nome] = ext.status == "revisao"
            continue
        if ext.status != "ok":
            r.limpos_em_revisao[doc.tipo].append(doc.nome)  # motivos ficam no log de teste
        esperado = dict(doc.gabarito)
        for nome, cpf in doc.cpfs.items():
            esperado[nome] = pseudonimizar_cpf(cpf, CHAVE_AVALIACAO)
        grupo_de = {c: g for g, cs in GRUPOS[doc.tipo].items() for c in cs}
        for nome, valor in esperado.items():
            ok = ext.tipo_codigo == doc.tipo and ext.valor(nome) == valor
            r.por_campo[doc.tipo].setdefault(nome, Placar()).somar(ok)
            grupo = _grupo(doc.tipo, nome, grupo_de)
            if grupo is not None:
                r.por_grupo[doc.tipo].setdefault(grupo, Placar()).somar(ok)
    return r


def markdown(r: Resultado, n_por_tipo: int, semente: int) -> str:
    linhas = [
        "# Acerto do Extrator documental v0 (#91) sobre documentos sintéticos",
        "",
        f"{n_por_tipo} documentos limpos por tipo e uma armadilha de cada espécie (semente "
        f"{semente}). Meta: {META:.0%} ou mais nos campos numéricos e de identificação; toda "
        "armadilha em revisão.",
        "",
    ]
    for tipo, dados in r.resumo()["por_tipo"].items():
        linhas += [f"## {tipo}", "", "| campo | acerto |", "|---|---|"]
        linhas += [f"| {c} | {t:.1%} |" for c, t in dados["campos"].items()]
        linhas += ["", "| grupo | acerto |", "|---|---|"]
        linhas += [f"| {g} | {t:.1%} |" for g, t in dados["grupos"].items()]
        linhas += ["", f"Limpos que foram para revisão: {len(dados['limpos_em_revisao'])}.", ""]
        linhas += ["| armadilha | foi para revisão |", "|---|---|"]
        linhas += [
            f"| {a} | {'sim' if ok else 'NÃO'} |"
            for a, ok in dados["armadilhas_detectadas"].items()
        ]
        linhas.append("")
    linhas.append(f"**Meta atingida: {'sim' if r.atingiu_meta() else 'não'}.**")
    return "\n".join(linhas) + "\n"
