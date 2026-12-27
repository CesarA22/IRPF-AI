"""O ano-calendário de uma resposta (#291): como a pergunta o diz e como a resposta o mostra.

Ano-calendário é o ano dos fatos. Exercício é o da entrega da declaração, sempre o seguinte. A conta
é regra fixa, feita aqui, e nunca pelo modelo.

A ordem é: o ano escrito na pergunta; o do dossiê citado nela; o do último dossiê de que a pessoa
falou na conversa; o da configuração (`ANO_CALENDARIO_PADRAO`). Sem nenhum, o agente pede o ano. Se
no da configuração não há resposta, vale o ano em que há, e a resposta começa dizendo isso.

A leitura é por lista POSITIVA: o ano só conta logo depois de uma palavra que diz de que ano se
trata. Em "comprei em 2019", 2019 é a data do caso. Mas o ano que não se lê fica marcado: na pergunta
sobre a base de uma verificação, em que é ele que escolhe a norma, o agente pede que a pessoa o diga,
em vez de responder com a de outro ano.
"""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from irpf_ai.agents.answer.context import Consulta, Consultas
from irpf_ai.agents.answer.normas import NORMA
from irpf_ai.agents.answer.router import dossies_citados
from irpf_ai.agents.answer.routes.ferramentas.comum import ano_lido, valor_citado
from irpf_ai.agents.answer.routes.tools import (
    DossieLido,
    Fato,
    Ferramenta,
    ResultadoFerramenta,
    lista_pt,
)
from irpf_ai.agents.contract import AnswerRequest, Turn
from irpf_ai.checks.filtros import numeral, sem_acento

# Os padrões valem sobre o texto de `_escrito`: sem acento, em minúsculas e com a pontuação.
_AAAA = r"(?<![\d$])(?<!\$ )(?:19|20)\d\d(?!\d|[.,]\d{1,3}(?!\d))"  # "R$ 2025" e "2025,50" não são
# "2025, 2026", "2025 e de 2026", "2025 e na do ano de 2026".
_SEPARA = r"(?:[ ,;/&+(-]|(?:e|ou|a|ate|n[ao]s?|d[aeo]s?|anos?)\b)+"
_LISTA = rf"(?P<anos>{_AAAA}(?:{_SEPARA}{_AAAA})*)"
# Quem diz de que ano se trata. Vale o mais próximo: "o ano-calendário da DIRPF 2026" é 2025.
_CALENDARIO = r"\b(?:anos?[ -]?(?:calendarios?|bases?)|ac)"
_EXERCICIO = (
    r"(?:\b(?:n|d|pel)?[ao]s )?\b(?:(?:anos?[ -]?(?:de )?)?exercicios?"
    r"(?: (?:financeiros?|fisca(?:l|is)))?|(?:dirpf|irpf|daa)s?|declarac(?:ao|oes)"
    r"|ajustes? anua(?:l|is)|impostos? (?:de|sobre a) renda"
    # "IR" só depois de artigo ou preposição: sozinho pode ser o verbo ("pode ir de 2025 a 2026").
    r"|(?:o|no|do|ao|de|pelo|meu|seu) ir)"
)
_LIGA = r"(?:[ :()/-]|(?:d[aeo]s?|anos?|anual|ajuste|pessoas? fisicas?)\b)*"
_DITO = re.compile(rf"(?:{_CALENDARIO}|(?P<exercicio>{_EXERCICIO})){_LIGA}{_LISTA}")
# "2026/2025" é o exercício e o ano-calendário dele. Em "nos exercícios 2026/2025", são dois.
_PAR = re.compile(rf"({_AAAA}) ?/ ?({_AAAA})")
_PLURAL = re.compile(r"^\w*[ao]s |exercicios|pfs|daas|declaracoes|anuais|impostos")
# O exercício da empresa é o próprio ano-calendário, e não o seguinte: "lucros do exercício de 2025".
_DA_EMPRESA = re.compile(
    r"\b(?:lucros?|prejuizos?|dividendos?|resultados?|balanc\w+|demonstrac\w+|dre|atas?|empresas?"
    r"|apura\w+|distribu\w+)\b[^.,;:?!()]*$"
)
# O ano escrito de um jeito que não se lê. Depois de quem o diz, qualquer número: "DIRPF 26",
# "exercício 2025/26". Depois de "em", de "para" ou de outro ano, só o que parece um: "em 26",
# "em 2.026", "nos exercícios 2026 e 27".
_NAO_E_ANO = r"(?!\d| ?%|[.,]\d|[/-]\d\d?[/-]\d)"  # "27,5%", "30.000" e "30/04/2026" não são
_NUMERO = rf"(?!{_AAAA})(?:19|3\d|2\d{{1,4}}|2[. ]0\d\d){_NAO_E_ANO}|(?:dezenove|vinte|trinta)\b"
_PELA_METADE = rf"{_AAAA} ?[/-] ?\d\d?(?!\d)"
_ILEGIVEL = re.compile(
    rf"(?:{_CALENDARIO}|{_EXERCICIO}){_LIGA}"
    rf"(?:(?!{_AAAA})\d{{2,}}{_NAO_E_ANO}|{_NUMERO}|{_PELA_METADE})"
)
_PARECE_ANO = re.compile(
    rf"(?:\b(?:em|para|anos?(?: de)?|v[ -]?\d\d?(?: de)?)[ (/-]|{_AAAA}{_SEPARA})(?:{_NUMERO})"
)
# "Antes do exercício 2026" e "a não ser na DIRPF 2026" dizem o ano, e a pergunta é sobre outros.
_MENOS_ESTE = re.compile(
    r"\b(?:antes|depois|apos|ate|desde|exceto|salvo|fora|menos|(?:anterior|posterior)(?:es)?"
    r"|nao(?: (?:seja|sendo|for|era|e))?|sem ser|nao ser)(?: (?:[aoe]s?|ao|em|[dn][aeo]s?))* ?$"
)
_ANO = r"(?:anos?(?:[ -]?(?:calendarios?|bases?))?|exercicios?)"
_ANO_OU_DECLARACAO = rf"(?:{_ANO}|declarac(?:ao|oes)|dirpf|irpf|temporadas?)"
# "No ano passado", "a próxima declaração": o ano que alguém teria de calcular. "Neste ano-calendário
# 2026" diz qual é.
ANO_RELATIVO = re.compile(
    rf"\b(?:(?:[nd]?(?:este|esse|aquele)s?|(?:outr|mesm)os?)(?: \w+)? (?>{_ANO})"
    rf"|(?:(?:proxim|ultim)[ao]s?|atua(?:l|is)|correntes?|presentes?)(?: \w+)? (?>{_ANO_OU_DECLARACAO}))"
    rf"\b(?!{_LIGA}{_AAAA})"
    rf"|\b{_ANO_OU_DECLARACAO} (?:passad[ao]|retrasad[ao]|atual|corrente|que vem|seguinte|anterior"
    r"|posterior)"
)
# "No exercício 2026 e no seguinte", "do ano-calendário 2025 em diante": depois de um ano, é outro.
_E_OUTRO = re.compile(
    r"\b(?:(?:seguinte|(?:anteri|posteri)or)(?:es|s)?|proxim[ao]s?|antes|depois|a?diante"
    r"|hoje)\b"
)
# "Em 2026", sem "calendário" nem "exercício", numa pergunta que só fala da verificação e do que a
# sustenta. Qualquer outra palavra pode ser do caso: "para quem vendeu a casa em 2026".
_CODIGO = r"\b(?:v[ -]?\d\d?|(?:(?:dossie|contribuinte|cliente) )?(?:sint[ -]?)?ct[ -]?\d{1,4})\b"
_SOLTO = re.compile(
    rf"(?:\b(?:em|(?:n?o )?ano(?: de)?|para(?: o ano(?: de)?)?|a partir de|aplicam? a)"
    rf"|{_CODIGO}(?: de)?)[ :(/,-]*{_AAAA}"
)
_DA_BASE = re.compile(
    r"[aoe]s?|em|ao|[dn][aeo]s?|que|qual|quais|como|para|por|com|se|ja|ainda|me|foi|era|sao|ser|ha|tem"
    # quem pede
    r"|oi|ola|bom|boa|dia|tarde|noite|favor|pode(?:ria)?|gostaria|quero|saber|diz(?:er)?|diga|fale"
    r"|expli[cq]\w*|mostr\w*|liste|detalh\w*|descrev\w*|resum\w*|cit[ea]"
    # a verificação e o que ela faz
    r"|verificac(?:ao|oes)|regras?|confere|verifica|compara|exige|trata|faz|usa|funciona|significa"
    # o que a sustenta
    r"|fundament\w*|embas\w*|sustent\w*|justific\w*|bas(?:e|es|eia|eada)|apoi\w*|lega(?:l|is)|fontes?"
    r"|juridic[ao]s?|normativ[ao]s?|leis?|decretos?|instruc(?:ao|oes)|normas?|artigos?|dispositivos?"
    r"|legislacao|dossie"
    # a vigência
    r"|val(?:e|em|er|endo|ia|iam|eu)|vig(?:ente|entes|or|ora|orava|encia)|aplica(?:m|r|va|vam)?"
    r"|exist(?:e|em|ia)|esta(?:o|va)?"
)


@dataclass(frozen=True, slots=True)
class AnoPedido:
    """O que a pergunta diz do ano."""

    anos: tuple[int, ...] = ()  # anos-calendário, em ordem; mais de um: não dá para saber qual vale
    exercicio: bool = False  # a pergunta fala em exercício: a resposta diz os dois
    soltos: tuple[int, ...] = ()  # os que ela cita sem dizer de que ano se trata
    ilegivel: bool = False  # ela diz de que ano se trata, e não dá para ler o número: "DIRPF 26"
    duvida: bool = False  # isso, ou outro ano que o código não calcula: "no próximo exercício"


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


def ler(pergunta: str) -> AnoPedido:
    """Os anos que a pergunta diz, e o que ela diz deles sem que o código saiba ler."""
    texto = _escrito(pergunta)
    anos: set[int] = set()
    lidos: set[int] = set()  # onde está cada ano que tem quem o diga
    exercicio = duvida = False
    for m in _DITO.finditer(texto):
        antes, rotulo = texto[: m.start()], m["exercicio"]
        if rotulo and "exercicio" in rotulo and _DA_EMPRESA.search(antes):
            continue
        anos |= _do_exercicio(m["anos"], rotulo) if rotulo else _anos(m["anos"])
        exercicio = exercicio or rotulo is not None
        duvida = duvida or _MENOS_ESTE.search(antes) is not None
        lidos.update(range(*m.span("anos")))
    soltos = {int(m[0]) for m in re.finditer(_AAAA, texto) if m.start() not in lidos}
    ilegivel = _ILEGIVEL.search(texto) is not None
    duvida = duvida or ilegivel or any(p.search(texto) for p in (_PARECE_ANO, ANO_RELATIVO))
    duvida = duvida or (bool(lidos) and _E_OUTRO.search(texto, min(lidos)) is not None)
    return AnoPedido(tuple(sorted(anos)), exercicio, tuple(sorted(soltos)), ilegivel, duvida)


_TRACO = re.compile("[\u2010-\u2015\u2212]")
_BARRA = re.compile("[\u2044\u2215]")
_UM_A_NOVE = "um|dois|tres|quatro|cinco|seis|sete|oito|nove"
_DOIS_MIL = re.compile(
    r"\b(dois mil) e ((?:dez|onze|doze|treze|quatorze|catorze|quinze|dezesseis|dezessete|dezoito"
    rf"|dezenove|vinte|trinta)(?: (?:e )?(?:{_UM_A_NOVE}))?|{_UM_A_NOVE})\b"
)
# "LC 224/2025": o número e o ano de uma norma que a gramática de `NORMA` não conhece.
_OUTRA_NORMA = re.compile(rf"(?<![\d./])(?:\d{{3}}|\d{{1,3}}(?:\.\d{{3}})+)/{_AAAA}")


def _escrito(pergunta: str) -> str:
    """Sem acento e em minúsculas, mas com a pontuação: "2026, 2027" são dois anos, e "2026/2025"
    pode ser um só. O ano de uma norma sai com ela: é parte do nome, e não da pergunta."""
    texto = re.sub(NORMA, " ", unicodedata.normalize("NFC", pergunta))
    texto = sem_acento(_BARRA.sub("/", _TRACO.sub("-", texto)))
    texto = " ".join(re.sub("[\"'*_`]", "", texto).split())
    return _OUTRA_NORMA.sub(" ", _DOIS_MIL.sub(_em_algarismos, texto))


def _em_algarismos(m: re.Match[str]) -> str:
    return str(sum(int(n) for parte in m.groups() if (n := numeral(parte)) is not None))


def _anos(lista: str) -> set[int]:
    return {int(ano) for ano in re.findall(_AAAA, lista)}


def _do_exercicio(lista: str, rotulo: str) -> set[int]:
    """ "2026" é 2025. "2026/2025", com anos seguidos, é o exercício e o ano-calendário dele."""
    anos = _anos(lista)
    if _PAR.fullmatch(lista) and max(anos) - min(anos) == 1 and not _PLURAL.search(rotulo):
        return {min(anos)}
    return {ano - 1 for ano in anos}


def _so_da_verificacao(pergunta: str) -> bool:
    """ "O que fundamenta a V15 em 2026?": o ano só pode ser o da regra."""
    resto = re.sub(_CODIGO, " ", _SOLTO.sub(" ", _escrito(pergunta)))
    return all(_DA_BASE.fullmatch(p) for p in re.findall(r"\w+", resto))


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
    return f"a pergunta cita mais de um {o_que}: {lista_pt(quais)}; pergunte sobre um de cada vez"


def _um_ano_so(pergunta: str, *, escolhe_a_norma: bool) -> AnoPedido:
    """O ano da pergunta, ou o pedido de que a pessoa o diga. Quando é ele que escolhe a norma, nenhum
    ano escrito fica sem leitura."""
    pedido = ler(pergunta)
    if _so_da_verificacao(pergunta):
        pedido = replace(pedido, anos=pedido.anos or pedido.soltos)
    if not escolhe_a_norma or dossies_citados(pergunta):
        # O ano é o do dossiê, e o que mais houver é data do caso.
        pedido = replace(pedido, soltos=(), duvida=pedido.ilegivel)
    soltos = [a for a in pedido.soltos if a not in pedido.anos]
    if len(pedido.anos) + len(soltos) > 1:
        ditos = [por_extenso(a, exercicio=pedido.exercicio) for a in pedido.anos]
        raise AnoIndefinidoError(_mais_de_um("ano", [*ditos, *map(str, soltos)]))
    if soltos:
        msg = (f"a pergunta não diz se {soltos[0]} é o ano-calendário ou o ano da declaração; "
               f"escreva “ano-calendário {soltos[0]}” ou “DIRPF {soltos[0]}”")  # fmt: skip
        raise AnoIndefinidoError(msg)
    if pedido.duvida:
        msg = ("não deu para saber de qual ano-calendário é a pergunta; escreva um ano só, com quatro "
               "algarismos, depois de “ano-calendário” ou de “DIRPF”")  # fmt: skip
        raise AnoIndefinidoError(msg)
    return pedido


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
    pedido = _um_ano_so(request.question, escolhe_a_norma=ferramenta.ano == "filtro")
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
