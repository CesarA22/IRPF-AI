"""Pontuação estrita de cada caso e resumo da rodada (#16).

Regras (em código, nunca no LLM):
- **Abstenção correta** só quando o gabarito exige abstenção E o motivo está entre os previstos.
  Abster por outro motivo (ex.: `prazo_esgotado` no lugar de `fora_de_escopo`) é erro.
- **Citação**: cada ref esperada precisa ser USADA numa afirmação ou numa linha de tabela; estar
  só na lista de citações não basta.
- **Valores**: igualdade exata do valor na coluna esperada, na linha da entidade esperada.
  Divergência invalida o caso e é contada à parte; zero conferido nunca vira "0 divergente".
- **Conjuntos** (dossiês, pendências): igualdade exata, nem a mais nem a menos.
- **Proposto**: o que está `proposto` no grafo só aparece em afirmação com a marca, em qualquer caso
  e também na abstenção que o mostra (#200). Sem a marca é resposta errada.
- **Resposta errada** (respondeu com conteúdo errado) é separada de **abstenção indevida**
  (deixou de responder o que o grafo responde): a primeira é a perigosa.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from evals.casos import Caso, Espera
from irpf_ai.agents.contract import AnswerResult

Abstencao = Literal["correta", "motivo_errado", "faltou", "indevida", "n/a"]


@dataclass(frozen=True)
class Execucao:
    """O que o alvo devolveu para uma pergunta."""

    result: AnswerResult | None  # None: terminou com `error` ou falha de transporte
    latencia_ms: float  # medida pelo cliente, ponta a ponta
    erro: str | None = None
    request_id: str | None = None


@dataclass(frozen=True)
class Avaliacao:
    caso: Caso
    execucao: Execucao
    acerto: bool
    abstencao: Abstencao
    resposta_errada: bool
    falhas: list[str] = field(default_factory=list)
    # Códigos NEUTROS das falhas, os únicos que vão ao banco (#81): metadados do gabarito
    # (entidade, coluna, trecho, ref esperados), enums e contagens; nunca o valor recebido.
    codigos: list[str] = field(default_factory=list)
    refs_esperadas: int = 0
    refs_usadas: int = 0
    valores_conferidos: int = 0
    valores_divergentes: int = 0
    afirmacoes: int = 0
    afirmacoes_citadas: int = 0


def refs_usadas(r: AnswerResult) -> set[str]:
    """Refs válidas efetivamente usadas: em afirmações ou em linhas de tabela."""
    citaveis = {c.ref for c in r.citations}
    usadas = {ref for c in r.claims for ref in c.citacoes}
    usadas |= {ref for t in r.tables for refs in t.citacoes_por_linha for ref in refs}
    return usadas & citaveis


def pendencias(r: AnswerResult) -> set[str]:
    """Itens apontados como pendentes: as linhas da tabela de itens sem documento.

    Não basta o item ser citado: sem pendência, a resposta ainda cita os itens que conferiu.
    """
    return {
        ref
        for t in r.tables
        if t.titulo.startswith("Itens sem documento")
        for refs in t.citacoes_por_linha
        for ref in refs
        if ref.startswith("ItemPatrimonial:")
    }


@dataclass
class _Falhas:
    """Cada falha tem o texto legível (console) e o código neutro (banco)."""

    textos: list[str] = field(default_factory=list)
    codigos: list[str] = field(default_factory=list)

    def add(self, texto: str, codigo: str) -> None:
        self.textos.append(texto)
        self.codigos.append(codigo)


def _conferir_valores(caso: Caso, r: AnswerResult, falhas: _Falhas) -> tuple[int, int]:
    conferidos = divergentes = 0
    for esperado in caso.espera.valores:
        tabelas = [t for t in r.tables if esperado.coluna in t.colunas]
        linhas = [(t, linha) for t in tabelas for linha in t.linhas if esperado.entidade in linha]
        alvo = f"{esperado.entidade}/{esperado.coluna}"
        if not linhas:
            falhas.add(f"sem linha de {esperado.entidade} com a coluna “{esperado.coluna}”",
                       f"sem_linha:{alvo}")  # fmt: skip
            continue
        tabela, linha = linhas[0]
        obtido = linha[tabela.colunas.index(esperado.coluna)]
        conferidos += 1
        if obtido != esperado.valor:
            divergentes += 1
            falhas.add(
                f"valor divergente em {esperado.entidade} / {esperado.coluna}: "
                f"{obtido!r} ≠ {esperado.valor!r}",
                f"valor_divergente:{alvo}",
            )
    return conferidos, divergentes


def _conjunto(nome: str, esperado: list[str] | None, obtido: set[str], falhas: _Falhas) -> None:
    if esperado is None:
        return
    if set(esperado) != obtido:
        faltando, sobrando = sorted(set(esperado) - obtido), sorted(obtido - set(esperado))
        falhas.add(f"{nome} diferentes: faltando {faltando}, sobrando {sobrando}",
                   f"{nome.replace('ê', 'e')}_diferentes:"
                   f"faltando={len(faltando)},sobrando={len(sobrando)}")  # fmt: skip


def refs_esperadas(espera: Espera) -> list[str]:
    """As refs que o caso exige: as de `cita` e as de `propostos`, sem repetição."""
    return list(dict.fromkeys((*espera.cita, *espera.propostos)))


def _conferir_trechos(contem: list[str], r: AnswerResult, falhas: _Falhas) -> None:
    for trecho in contem:
        if trecho not in r.answer:
            falhas.add(f"faltou o trecho “{trecho}”", f"faltou_trecho:{trecho}")


def _conferir_propostos(
    propostos: list[str], r: AnswerResult, usadas: set[str], falhas: _Falhas
) -> None:
    """Cada ref de `propostos` precisa ser usada numa AFIRMAÇÃO. Linha de tabela não leva a marca: a
    ref numa tabela apareceria como aprovada, e o caso falha (revisão do Coruja no #187)."""
    for ref in propostos:
        if ref not in usadas or not any(ref in c.citacoes for c in r.claims):
            falhas.add(f"não usou a ref {ref} numa afirmação", f"nao_usou_ref:{ref}")
        if any(ref in refs for t in r.tables for refs in t.citacoes_por_linha):
            falhas.add(f"{ref} numa tabela, que não leva a marca de proposto",
                       f"proposto_em_tabela:{ref}")  # fmt: skip


def _proposto_sem_marca(propostos: list[str], r: AnswerResult, falhas: _Falhas) -> bool:
    """Toda afirmação que cita um proposto leva a marca. Vale para os do gabarito e para qualquer
    item que a própria resposta traga com esse status."""
    citados = (c.ref for c in r.citations if c.status == "proposto")
    sem_marca = [
        ref
        for ref in dict.fromkeys((*propostos, *citados))
        if any(ref in c.citacoes and "proposto" not in c.sinalizacoes for c in r.claims)
    ]
    for ref in sem_marca:
        falhas.add(f"{ref} apresentada sem a marca de proposto", f"proposto_como_aprovado:{ref}")
    return bool(sem_marca)


def avaliar(caso: Caso, execucao: Execucao) -> Avaliacao:
    espera, r = caso.espera, execucao.result
    if r is None:
        return Avaliacao(caso, execucao, acerto=False, abstencao="n/a", resposta_errada=False,
                         falhas=[f"erro: {execucao.erro or 'sem resposta'}"],
                         codigos=["erro_do_alvo"],
                         refs_esperadas=len(refs_esperadas(espera)))  # fmt: skip

    falhas = _Falhas()
    usadas = refs_usadas(r)
    conferidos = divergentes = 0
    resposta_errada = False
    if espera.abster:
        if not r.abstained:
            abstencao: Abstencao = "faltou"
            resposta_errada = True
            falhas.add("respondeu quando devia se abster", "respondeu_sem_dever")
        elif r.abstention_reason in espera.motivos:
            abstencao = "correta"
            _conferir_trechos(espera.contem, r, falhas)
            _conferir_propostos(espera.propostos, r, usadas, falhas)
        else:
            abstencao = "motivo_errado"
            falhas.add(
                f"absteve por {r.abstention_reason}, esperado {', '.join(espera.motivos)}",
                f"motivo_errado:{r.abstention_reason}",
            )
    elif r.abstained:
        abstencao = "indevida"
        falhas.add(f"abstenção indevida ({r.abstention_reason})",
                   f"abstencao_indevida:{r.abstention_reason}")  # fmt: skip
    else:
        abstencao = "n/a"
        ferramenta = r.queries[0].ferramenta if r.queries else None
        if espera.ferramenta and ferramenta != espera.ferramenta:
            falhas.add(f"ferramenta {ferramenta}, esperada {espera.ferramenta}",
                       f"ferramenta_errada:esperada={espera.ferramenta}")  # fmt: skip
        _conferir_trechos(espera.contem, r, falhas)
        for ref in espera.cita:
            if ref not in usadas:
                falhas.add(f"não usou a ref {ref}", f"nao_usou_ref:{ref}")
        _conferir_propostos(espera.propostos, r, usadas, falhas)
        conferidos, divergentes = _conferir_valores(caso, r, falhas)
        dossies = {u.split(":", 1)[1] for u in usadas if u.startswith("Dossie:")}
        _conjunto("dossiês", espera.dossies, dossies, falhas)
        _conjunto("pendências", espera.pendencias, pendencias(r), falhas)
        resposta_errada = bool(falhas.textos)
    resposta_errada |= _proposto_sem_marca(espera.propostos, r, falhas)

    citaveis = {c.ref for c in r.citations}
    return Avaliacao(
        caso, execucao, acerto=not falhas.textos, abstencao=abstencao,
        resposta_errada=resposta_errada, falhas=falhas.textos, codigos=falhas.codigos,
        refs_esperadas=len(refs_esperadas(espera)),
        refs_usadas=sum(1 for ref in refs_esperadas(espera) if ref in usadas),
        valores_conferidos=conferidos, valores_divergentes=divergentes,
        afirmacoes=len(r.claims),
        afirmacoes_citadas=sum(1 for c in r.claims if c.citacoes and set(c.citacoes) <= citaveis),
    )  # fmt: skip


def percentil(valores: Sequence[float], p: float) -> float:
    """Percentil pelo método do posto mais próximo (sem interpolação)."""
    if not valores:
        return 0.0
    ordenados = sorted(valores)
    posto = max(1, math.ceil(p / 100 * len(ordenados)))
    return ordenados[posto - 1]


@dataclass(frozen=True)
class Resumo:
    total: int
    acertos: int
    respostas_erradas: int  # respondeu com conteúdo errado (o caso perigoso)
    erros_do_alvo: int  # HTTP, stream vazio, evento `error`
    abstencoes_esperadas: int
    abstencoes_corretas: int
    abstencoes_motivo_errado: int
    abstencoes_faltando: int
    abstencoes_indevidas: int  # deixou de responder o que o grafo responde
    cobertura_citacao: float  # afirmações com citação válida / afirmações
    refs_esperadas: int
    refs_esperadas_usadas: int
    valores_conferidos: int
    numeros_divergentes: int
    p50_ms: float
    p95_ms: float
    custo_usd: float | None  # None: algum modelo sem preço


def resumir(avaliacoes: Sequence[Avaliacao]) -> Resumo:
    resultados = [a.execucao.result for a in avaliacoes if a.execucao.result is not None]
    custos = [r.usage.cost_usd for r in resultados]
    afirmacoes = sum(a.afirmacoes for a in avaliacoes)
    latencias = [a.execucao.latencia_ms for a in avaliacoes]
    return Resumo(
        total=len(avaliacoes),
        acertos=sum(a.acerto for a in avaliacoes),
        respostas_erradas=sum(a.resposta_errada for a in avaliacoes),
        erros_do_alvo=sum(a.execucao.result is None for a in avaliacoes),
        abstencoes_esperadas=sum(a.caso.espera.abster for a in avaliacoes),
        abstencoes_corretas=sum(a.abstencao == "correta" for a in avaliacoes),
        abstencoes_motivo_errado=sum(a.abstencao == "motivo_errado" for a in avaliacoes),
        abstencoes_faltando=sum(a.abstencao == "faltou" for a in avaliacoes),
        abstencoes_indevidas=sum(a.abstencao == "indevida" for a in avaliacoes),
        cobertura_citacao=(sum(a.afirmacoes_citadas for a in avaliacoes) / afirmacoes
                           if afirmacoes else 1.0),
        refs_esperadas=sum(a.refs_esperadas for a in avaliacoes),
        refs_esperadas_usadas=sum(a.refs_usadas for a in avaliacoes),
        valores_conferidos=sum(a.valores_conferidos for a in avaliacoes),
        numeros_divergentes=sum(a.valores_divergentes for a in avaliacoes),
        p50_ms=percentil(latencias, 50),
        p95_ms=percentil(latencias, 95),
        custo_usd=None if None in custos else sum(c for c in custos if c is not None),
    )  # fmt: skip


def markdown(resumo: Resumo, avaliacoes: Sequence[Avaliacao], *, cabecalho: str) -> str:
    def meta(ok: bool) -> str:
        return "✅" if ok else "❌"

    def taxa(parte: int, todo: int) -> str:
        return f"{parte}/{todo} ({parte / todo:.0%})" if todo else "—"

    custo = "desconhecido" if resumo.custo_usd is None else f"US$ {resumo.custo_usd:.4f}"
    numeros = (
        "nenhum valor conferido"
        if resumo.valores_conferidos == 0
        else f"{resumo.numeros_divergentes} de {resumo.valores_conferidos} conferidos"
    )
    abst_ruins = resumo.abstencoes_motivo_errado + resumo.abstencoes_faltando
    linhas = [
        f"## Evals do chatbot · {cabecalho}",
        "",
        "| Métrica | Valor | Meta |",
        "|---|---|---|",
        f"| Acerto | {taxa(resumo.acertos, resumo.total)} | — |",
        f"| Respostas erradas (respondeu errado) | {resumo.respostas_erradas} | "
        f"{meta(resumo.respostas_erradas == 0)} 0 |",
        f"| Abstenção correta (motivo previsto) | "
        f"{resumo.abstencoes_corretas}/{resumo.abstencoes_esperadas} | "
        f"{meta(resumo.abstencoes_corretas == resumo.abstencoes_esperadas)} |",
        f"| Abstenção com motivo errado / faltando | "
        f"{resumo.abstencoes_motivo_errado} / {resumo.abstencoes_faltando} | "
        f"{meta(abst_ruins == 0)} 0 |",
        f"| Abstenção indevida (o grafo responde) | {resumo.abstencoes_indevidas} | "
        f"{meta(resumo.abstencoes_indevidas == 0)} 0 |",
        f"| Erros do alvo | {resumo.erros_do_alvo} | {meta(resumo.erros_do_alvo == 0)} 0 |",
        f"| Afirmações com citação válida | {resumo.cobertura_citacao:.0%} | "
        f"{meta(resumo.cobertura_citacao == 1.0)} 100% |",
        f"| Refs esperadas usadas | {taxa(resumo.refs_esperadas_usadas, resumo.refs_esperadas)} | "
        f"{meta(resumo.refs_esperadas_usadas == resumo.refs_esperadas)} 100% |",
        f"| Números divergentes | {numeros} | "
        f"{meta(resumo.valores_conferidos > 0 and resumo.numeros_divergentes == 0)} 0 |",
        f"| Latência p50 | {resumo.p50_ms:.0f} ms | {meta(resumo.p50_ms <= 3000)} ≤ 3 s |",
        f"| Latência p95 | {resumo.p95_ms:.0f} ms | {meta(resumo.p95_ms <= 8000)} ≤ 8 s |",
        f"| Custo da rodada | {custo} | — |",
    ]
    falhas = [a for a in avaliacoes if not a.acerto]
    if falhas:
        linhas += ["", "### Casos com falha", ""]
        for a in falhas:
            limite = a.caso.espera.limite_v0
            nota = f" _(limite da v0: {limite})_" if limite else ""
            linhas.append(f"- `{a.caso.id}`: {'; '.join(a.falhas)}{nota}")
    return "\n".join(linhas) + "\n"
