"""Métricas do Classificador (#92) contra o gabarito: acerto geral, por seção e por tipo.

Situação de cada documento:
- ``exato``: tipo, pasta e conjunto de seções iguais ao gabarito;
- ``cobre``: tipo e pasta certos e todas as seções do gabarito na proposta, mas com seção a
  mais (o consultor só desmarca);
- ``secao_faltando``: tipo e pasta certos, mas falta seção do gabarito;
- ``errado``: proposta com tipo ou pasta diferentes do gabarito;
- ``abstencao``: sem proposta (vai para revisão humana).

O acerto ESTRITO conta só ``exato``. O acerto por COBERTURA conta ``exato`` e ``cobre``. A
meta da proposta (≥ 90% de classificação primária correta) ainda não diz qual dos dois vale,
então o relatório mostra os dois.

O relatório traz só números, códigos de tipo e seções: nunca a pasta (seed privado) nem
texto do documento.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from evals.classificador.sinteticos import Caso
from irpf_ai.agents.classificador.classificador import Classificador
from irpf_ai.agents.classificador.modelos import Classificacao, Taxonomia

META = 0.90
Situacao = Literal["exato", "cobre", "secao_faltando", "errado", "abstencao"]


@dataclass(frozen=True)
class Resultado:
    caso: Caso
    classificacao: Classificacao
    situacao: Situacao
    com_pasta: bool = False  # o tipo do gabarito tem pasta cadastrada (seed privado)

    @property
    def esperadas(self) -> set[int]:
        return set(self.caso.cenario.secoes)

    @property
    def propostas(self) -> set[int]:
        return set(self.classificacao.secoes)


def situacao(caso: Caso, c: Classificacao, taxonomia: Taxonomia) -> Situacao:
    if c.abstencao is not None:
        return "abstencao"
    pasta_esperada = taxonomia.tipos[caso.cenario.tipo].pasta
    if c.tipo_codigo != caso.cenario.tipo or c.pasta != pasta_esperada:
        return "errado"
    esperadas, propostas = set(caso.cenario.secoes), set(c.secoes)
    if propostas == esperadas:
        return "exato"
    return "cobre" if esperadas <= propostas else "secao_faltando"


def avaliar(casos: Sequence[Caso], taxonomia: Taxonomia) -> list[Resultado]:
    desconhecidos = sorted({c.cenario.tipo for c in casos} - set(taxonomia.tipos))
    if desconhecidos:
        raise ValueError(f"gabarito com tipo fora da taxonomia: {', '.join(desconhecidos)}")
    classificador = Classificador(taxonomia)
    resultados = []
    for caso in casos:
        c = classificador.classificar(caso.doc)
        com_pasta = taxonomia.tipos[caso.cenario.tipo].pasta is not None
        resultados.append(Resultado(caso, c, situacao(caso, c, taxonomia), com_pasta))
    return resultados


@dataclass(frozen=True)
class Resumo:
    total: int
    contagem: Counter[str]

    @property
    def estrito(self) -> float:
        return self.contagem["exato"] / self.total if self.total else 0.0

    @property
    def cobertura(self) -> float:
        return (self.contagem["exato"] + self.contagem["cobre"]) / self.total if self.total else 0.0


def resumir(resultados: Sequence[Resultado]) -> Resumo:
    return Resumo(len(resultados), Counter(r.situacao for r in resultados))


def acerto_do_tipo(resultados: Sequence[Resultado]) -> float:
    certos = sum(r.classificacao.tipo_codigo == r.caso.cenario.tipo for r in resultados)
    return certos / len(resultados) if resultados else 0.0


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%".replace(".", ",")


def _razao(a: int, b: int) -> str:
    return "—" if b == 0 else _pct(a / b)


def por_secao(resultados: Sequence[Resultado]) -> list[tuple[int, int, int, int, int, int]]:
    """(seção, docs no gabarito, docs propostos, acertos da seção, exatos, cobertos).

    Toda proposta que traz a seção conta no denominador da precisão, inclusive a de tipo ou
    pasta errados. O acerto da seção é ela estar no gabarito e na proposta.
    """
    linhas = []
    for s in range(1, 15):
        com = [r for r in resultados if s in r.esperadas]
        propostos = sum(s in r.propostas for r in resultados)
        acertos = sum(s in r.propostas for r in com)
        exatos = sum(r.situacao == "exato" for r in com)
        cobertos = sum(r.situacao in ("exato", "cobre") for r in com)
        linhas.append((s, len(com), propostos, acertos, exatos, cobertos))
    return linhas


def _linha_da_pasta(resultados: Sequence[Resultado]) -> str:
    com = sum(r.com_pasta for r in resultados)
    if com == 0:
        return "SEM seed privado: a pasta não foi medida (esperada e proposta vazias)."
    if com == len(resultados):
        return f"conferida contra o TipoDocumento.pasta nos {com} casos."
    return (
        f"conferida em {com} de {len(resultados)} casos; nos demais, o tipo não tem pasta"
        " cadastrada (cobertura PARCIAL do seed privado)."
    )


def relatorio(resultados: Sequence[Resultado], *, origem: str) -> str:
    geral = resumir(resultados)
    tipicos = resumir([r for r in resultados if r.caso.cenario.limite is None])
    limites = resumir([r for r in resultados if r.caso.cenario.limite is not None])
    c = geral.contagem
    linhas = [
        f"## Classificador primário: {geral.total} documentos sintéticos ({origem})",
        "",
        f"- Acerto estrito (tipo, pasta e seções iguais ao gabarito): **{_pct(geral.estrito)}**"
        f" (meta {_pct(META)}: {'atingida' if geral.estrito >= META else 'não atingida'})",
        f"- Acerto por cobertura (todas as seções do gabarito na proposta): **{_pct(geral.cobertura)}**"
        f" (meta {_pct(META)}: {'atingida' if geral.cobertura >= META else 'não atingida'})",
        f"- Tipo correto: {_pct(acerto_do_tipo(resultados))}",
        f"- Exatos {c['exato']}; com seção a mais {c['cobre']}; com seção faltando"
        f" {c['secao_faltando']}; propostas erradas {c['errado']}; abstenções {c['abstencao']}",
        f"- Casos típicos: {tipicos.total}, estrito {_pct(tipicos.estrito)}, cobertura"
        f" {_pct(tipicos.cobertura)}. Casos de limite conhecido: {limites.total}, estrito"
        f" {_pct(limites.estrito)}, cobertura {_pct(limites.cobertura)}",
        "- Pasta: " + _linha_da_pasta(resultados),
        "",
        "### Por seção",
        "",
        "| Seção | No gabarito | Propostas | Recall | Precisão | Estrito | Cobertura |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s, n, propostos, acertos, exatos, cobertos in por_secao(resultados):
        linhas.append(
            f"| {s} | {n} | {propostos} | {_razao(acertos, n)} | {_razao(acertos, propostos)} |"
            f" {_razao(exatos, n)} | {_razao(cobertos, n)} |"
        )
    por_tipo: dict[str, list[Resultado]] = defaultdict(list)
    for r in resultados:
        por_tipo[r.caso.cenario.tipo].append(r)
    linhas += [
        "",
        "### Por tipo (gabarito)",
        "",
        "| Tipo | Docs | Estrito | Cobertura | Abstenções |",
        "|---|---:|---:|---:|---:|",
    ]
    for tipo in sorted(por_tipo):
        rs = resumir(por_tipo[tipo])
        linhas.append(
            f"| {tipo} | {rs.total} | {_pct(rs.estrito)} | {_pct(rs.cobertura)} |"
            f" {rs.contagem['abstencao']} |"
        )
    falhas = [r for r in resultados if r.situacao != "exato"]
    if falhas:
        linhas += [
            "",
            "### Fora do exato",
            "",
            "| Caso | Situação | Limite conhecido |",
            "|---|---|---|",
        ]
        linhas += [
            f"| {r.caso.id} | {r.situacao} | {r.caso.cenario.limite or '—'} |" for r in falhas
        ]
    return "\n".join(linhas) + "\n"
