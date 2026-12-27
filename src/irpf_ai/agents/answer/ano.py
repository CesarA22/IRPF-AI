"""O ano-calendário de uma resposta (#291): como a pergunta o diz e como a resposta o mostra.

Ano-calendário é o ano dos fatos. Exercício é o da entrega da declaração, sempre o seguinte. A conta
é regra fixa, feita aqui, e nunca pelo modelo.

A ordem é: o ano escrito na pergunta; o do dossiê citado nela; o do último dossiê de que a pessoa
falou na conversa; o da configuração (`ANO_CALENDARIO_PADRAO`). Sem nenhum, o agente pede o ano. Se
no da configuração não há resposta, vale o ano em que há, e a resposta começa dizendo isso.

A leitura é por lista POSITIVA: o ano só conta logo depois de uma palavra que diz de que ano se
trata. Em "comprei em 2019", 2019 é a data do caso, e não o ano da regra.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from irpf_ai.agents.answer.context import Consulta, Consultas
from irpf_ai.agents.answer.router import dossies_citados
from irpf_ai.agents.answer.routes.ferramentas.comum import ano_lido, valor_citado
from irpf_ai.agents.answer.routes.tools import (
    DossieLido,
    Fato,
    Ferramenta,
    ResultadoFerramenta,
    lista_pt,
    normalizar,
)
from irpf_ai.agents.contract import AnswerRequest, Turn

# No texto normalizado: sem acento, em minúsculas e com espaço no lugar dos sinais. A meia-risca do
# Word some sem deixar espaço ("anocalendario"), daí o espaço opcional.
_AAAA = r"(?:19|20)\d\d"
# "2025", "2025 e 2026", "2025 e de 2026", "2024 2025 e 2026" (era vírgula ou barra).
_LISTA = rf"(?P<anos>{_AAAA}(?: (?:(?:e|ou|a|ate) (?:de )?)?{_AAAA})*)\b"
_CALENDARIO = re.compile(rf"\b(?:anos? ?calendarios?|anos? ?base)(?: de)? ?{_LISTA}")
_EXERCICIO = re.compile(
    r"\b(?:exercicios?(?: financeiros?)?|dirpf|irpf|declarac(?:ao|oes)|ajuste anual"
    # "IR" só depois de artigo ou preposição: sozinho pode ser o verbo ("pode ir de 2025 a 2026").
    rf"|imposto de renda|(?:o|no|do|ao|de|pelo) ir)(?: de)? ?{_LISTA}"
)
_PAR = re.compile(rf"({_AAAA}) ({_AAAA})")
# O ano sem "calendário" nem "exercício". Só vale na pergunta sobre a base de uma verificação.
_SOLTO = re.compile(rf"\b(?:em|ano(?: de)?|para|a partir de|v ?\d\d?) {_LISTA}")


@dataclass(frozen=True, slots=True)
class AnoPedido:
    """O que a pergunta diz do ano."""

    anos: tuple[int, ...] = ()  # anos-calendário, em ordem; mais de um: não dá para saber qual vale
    exercicio: bool = False  # a pergunta fala em exercício: a resposta diz os dois


@dataclass(frozen=True, slots=True)
class AnoUsado:
    """O ano-calendário que a resposta usou e de onde ele saiu."""

    ano: int
    dossie: str | None = None  # é o ano deste dossiê
    assumido: bool = False  # é o da configuração: ninguém disse o ano
    qual: str | None = None  # no da configuração não há resposta: "o primeiro em que ela vale"

    def frase(self, *, exercicio: bool) -> str:
        texto = f"Considerei o {por_extenso(self.ano, exercicio=exercicio)}"
        if self.dossie is not None:
            texto += f", o do dossiê {self.dossie}"
        elif self.qual is not None:
            texto += f", {self.qual}"
        elif self.assumido:
            texto += ", porque a pergunta não diz qual é"
        return f"{texto}."


def por_extenso(ano: int, *, exercicio: bool) -> str:
    return f"ano-calendário {ano}" + (f" (exercício {ano + 1})" if exercicio else "")


def ler(pergunta: str, *, soltos: bool = False) -> AnoPedido:
    """Os anos-calendário que a pergunta diz. Com `soltos`, "em 2025" também conta, se ela não
    disser "ano-calendário" nem "exercício"."""
    texto = normalizar(pergunta)
    exercicios = [m["anos"] for m in _EXERCICIO.finditer(texto)]
    anos = {ano for m in _CALENDARIO.finditer(texto) for ano in _anos(m["anos"])}
    anos |= {ano for lista in exercicios for ano in _do_exercicio(lista)}
    if not anos and soltos:
        anos = {ano for m in _SOLTO.finditer(texto) for ano in _anos(m["anos"])}
    return AnoPedido(tuple(sorted(anos)), exercicio=bool(exercicios))


def _anos(lista: str) -> set[int]:
    return {int(ano) for ano in re.findall(_AAAA, lista)}


def _do_exercicio(lista: str) -> set[int]:
    """ "2026" é 2025. "2026/2025", com anos seguidos, é o exercício e o ano-calendário dele."""
    anos = _anos(lista)
    if _PAR.fullmatch(lista) and max(anos) - min(anos) == 1:
        return {min(anos)}
    return {ano - 1 for ano in anos}


# ---------------------------------------------------------------------- o ano da resposta

CYPHER_ANO_DO_DOSSIE = """
MATCH (d:Dossie:Contribuinte)
WHERE d.id IN [$dossie, 'SINT-' + $dossie]
RETURN d.id AS dossie, d.ano_calendario AS ano_calendario
ORDER BY CASE WHEN d.id = $dossie THEN 0 ELSE 1 END LIMIT 1
"""


class AnoIndefinidoError(ValueError):
    """Falta o ano-calendário, ou há mais de um possível. A mensagem é segura para quem pergunta."""


@dataclass(frozen=True, slots=True)
class _Leitura:
    """O dossiê lido só para saber o ano. É registrada depois da consulta da ferramenta, que continua
    a primeira da resposta: é ela que a telemetria e os evals leem."""

    codigo: str
    dossie: DossieLido | None
    ms: float

    def registrar(self, consultas: Consultas) -> Consulta:
        d = self.dossie
        return consultas.registrar(
            rota="ferramenta", ferramenta="ano_do_dossie", cypher=CYPHER_ANO_DO_DOSSIE,
            params={"dossie": self.codigo},
            linhas=[{"dossie": d.id, "ano_calendario": d.ano}] if d else [],
            refs_por_linha=[[f"Dossie:{d.id}"]] if d else [], latency_ms=self.ms,
        )  # fmt: skip


def _sem_prefixo(dossie: str) -> str:
    return dossie.removeprefix("SINT-")


def _mais_de_um(o_que: str, quais: Sequence[str]) -> str:
    return f"a pergunta cita mais de um {o_que} ({lista_pt(quais)}); pergunte sobre um de cada vez"


async def rodar(
    ferramenta: Ferramenta[Any],
    consultas: Consultas,
    params: Mapping[str, object],
    request: AnswerRequest,
    *,
    padrao: int | None,
) -> tuple[ResultadoFerramenta, str | None]:
    """A ferramenta no ano-calendário certo, e a frase que diz qual foi (None: ela não usa o ano).

    Quando há resposta, a frase é também um fato, com a citação de onde o ano saiu: o último ou, se o
    ano não é o que se esperava, o primeiro."""
    if ferramenta.ano is None:
        return await ferramenta.rodar(consultas, params), None
    pedido = ler(request.question, soltos=ferramenta.ano == "filtro")
    if len(pedido.anos) > 1:
        raise AnoIndefinidoError(_mais_de_um("ano-calendário", [str(a) for a in pedido.anos]))
    await _um_dossie_so(consultas, request.question)
    aviso: Fato | None = None
    if ferramenta.ano == "filtro":
        usado, leitura = await _escolher(consultas, request, pedido, padrao)
        resultado = await ferramenta.rodar(consultas, {**params, "ano": usado.ano})
        if usado.assumido and (outro := resultado.outro_ano) is not None:
            usado, aviso = AnoUsado(outro.ano, qual=outro.qual), outro.porque
            resultado = await ferramenta.rodar(consultas, {**params, "ano": usado.ano})
        fonte = resultado.consultas[0].ref
        if leitura is not None:
            lida = leitura.registrar(consultas).ref
            fonte = lida if usado.dossie else fonte
    else:
        resultado = await ferramenta.rodar(consultas, params)
        if resultado.dossie is None:  # ele não existe, e a resposta já diz isso
            return resultado, None
        usado, fonte = _do_dossie(resultado.dossie, pedido), resultado.consultas[0].ref
    fato = _fato(usado, fonte, aviso, exercicio=pedido.exercicio)
    if resultado.vazio:
        return resultado, fato.texto
    fatos = [*resultado.fatos, fato] if aviso is None else [fato, *resultado.fatos]
    return resultado.model_copy(update={"fatos": fatos}), fato.texto


async def _ler_dossie(consultas: Consultas, codigo: str) -> _Leitura:
    linhas, ms = await consultas.ler(CYPHER_ANO_DO_DOSSIE, {"dossie": codigo})
    lido = [DossieLido(id=str(x["dossie"]), ano=ano_lido(x["ano_calendario"])) for x in linhas]
    return _Leitura(codigo, lido[0] if lido else None, ms)


async def _um_dossie_so(consultas: Consultas, pergunta: str) -> None:
    """Cada dossiê pode ser de um ano. "CT-001" e "SINT-CT-001" são o mesmo se o primeiro nome só
    achar o segundo, e quem diz isso é o grafo."""
    ditos = list(dict.fromkeys(dossies_citados(pergunta)))
    quais = {_sem_prefixo(d) for d in ditos}
    if len(quais) == 1 and len(ditos) > 1:
        leituras = [await _ler_dossie(consultas, d) for d in ditos]
        if not any(x.dossie for x in leituras):
            return  # nenhum existe, e a ferramenta diz isso
        quais = {x.dossie.id if x.dossie else x.codigo for x in leituras}
        if len(quais) > 1:
            for x in leituras:
                x.registrar(consultas)  # o que impediu a resposta fica na auditoria
    if len(quais) > 1:
        raise AnoIndefinidoError(_mais_de_um("dossiê", sorted(quais)))


async def _escolher(
    consultas: Consultas, request: AnswerRequest, pedido: AnoPedido, padrao: int | None
) -> tuple[AnoUsado, _Leitura | None]:
    citado = next(iter(dossies_citados(request.question)), None)
    if citado is None and pedido.anos:
        return AnoUsado(pedido.anos[0]), None
    leitura: _Leitura | None = None
    if codigo := citado or _da_conversa(request.history):
        leitura = await _ler_dossie(consultas, codigo)
        try:
            if leitura.dossie is not None:
                return _do_dossie(leitura.dossie, pedido), leitura
            if citado is not None:
                msg = f"o dossiê {citado} não está no Grafo 2"
                raise AnoIndefinidoError(msg)
        except AnoIndefinidoError:
            leitura.registrar(consultas)  # o que impediu a resposta fica na auditoria
            raise
    if padrao is None:
        msg = "diga na pergunta qual é o ano-calendário"
        raise AnoIndefinidoError(msg)
    return AnoUsado(padrao, assumido=True), leitura


def _da_conversa(historico: Sequence[Turn]) -> str | None:
    """O último dossiê de que a PESSOA falou. O que só a resposta citou não é o assunto dela."""
    ditos = (dossies_citados(t.content) for t in reversed(historico) if t.role == "user")
    return next((d[-1] for d in ditos if d), None)


def _do_dossie(dossie: DossieLido, pedido: AnoPedido) -> AnoUsado:
    if dossie.ano is None:
        msg = f"o dossiê {dossie.id} não traz o ano-calendário"
        raise AnoIndefinidoError(msg)
    if pedido.anos and pedido.anos[0] != dossie.ano:
        dele, da_pergunta = (
            por_extenso(a, exercicio=pedido.exercicio) for a in (dossie.ano, pedido.anos[0])
        )
        msg = f"o dossiê {dossie.id} é do {dele}, e a pergunta é sobre o {da_pergunta}"
        raise AnoIndefinidoError(msg)
    return AnoUsado(dossie.ano, dossie=dossie.id)


def _fato(usado: AnoUsado, fonte: str, aviso: Fato | None, *, exercicio: bool) -> Fato:
    frase = usado.frase(exercicio=exercicio)
    citacoes = [fonte, *([f"Dossie:{usado.dossie}"] if usado.dossie else [])]
    campo = "ano_calendario" if usado.dossie else "ano"
    ditos = {campo: usado.ano} | ({f"{campo} + 1": usado.ano + 1} if exercicio else {})
    valores = [valor_citado(fonte, None, c, str(a), "ano", citacoes[-1]) for c, a in ditos.items()]
    if aviso is not None:
        frase = f"{aviso.texto} {frase}"
        citacoes += aviso.citacoes
        valores += aviso.valores
    return Fato(texto=frase, citacoes=citacoes, valores=valores, explicavel=False)
