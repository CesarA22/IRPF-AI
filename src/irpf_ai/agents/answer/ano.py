"""O ano-calendário de uma resposta (#291): como a pergunta o diz e como a resposta o mostra.

Ano-calendário é o ano dos fatos. Exercício é o da entrega da declaração, sempre o seguinte. A conta
é regra fixa, feita aqui, e nunca pelo modelo.

A leitura é por lista POSITIVA: o ano só conta logo depois de uma palavra que diz de que ano se
trata. Em "comprei em 2019", 2019 é a data do caso, e não o ano da regra.
"""

import re
from dataclasses import dataclass

from irpf_ai.agents.answer.routes.tools import normalizar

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

    def frase(self, *, exercicio: bool) -> str:
        texto = f"Considerei o {por_extenso(self.ano, exercicio=exercicio)}"
        if self.dossie is not None:
            texto += f", o do dossiê {self.dossie}"
        elif self.assumido:
            texto += ", porque a pergunta não diz o ano"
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
