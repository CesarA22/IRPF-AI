"""O ano-calendário de uma resposta (#291): como a pergunta o diz e como a resposta o mostra.

Ano-calendário é o ano dos fatos. Exercício é o da entrega da declaração, sempre o seguinte. A conta
é regra fixa, feita aqui, e nunca pelo modelo.

A ordem é: o ano escrito na pergunta; o do dossiê citado nela; o do último dossiê de que a pessoa
falou na conversa; o da configuração (`ANO_CALENDARIO_PADRAO`). Sem nenhum, o agente pede o ano. Se
no da configuração não há resposta, vale o ano em que há, e a resposta começa dizendo isso.

A leitura é por lista POSITIVA: o ano só conta logo depois de uma palavra que diz de que ano se
trata. O que não se lê vira um pedido para que a pessoa o diga, e nunca a resposta de outro ano. O
dossiê não dispensa essa leitura (Coruja no #308): o ano escrito vence o dele, e a resposta diz quando
os dois não são o mesmo. Só a data do caso ("que vendeu a casa em 2019") fica de fora, também por lista
positiva.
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
_CODIGO = r"\b(?:v[ -]?\d\d?|(?:(?:dossie|contribuinte|cliente) )?(?:sint[ -]?)?ct[ -]?\d{1,4})\b"
_DIA = r"(?:0?[1-9]|[12]\d|3[01])"
_MES = r"(?:0?[1-9]|1[0-2])"
_NOME_DO_MES = (
    "(?:janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)"
)
_UM_A_NOVE = "um|dois|tres|quatro|cinco|seis|sete|oito|nove"
_DEZ_A_TRINTA = (
    "dez|onze|doze|treze|quatorze|catorze|quinze|dezesseis|dezessete|dezoito|dezenove|vinte|trinta"
)
_DEZ_OU_MAIS = rf"{_DEZ_A_TRINTA}|quarenta|cinquenta|sessenta|setenta|oitenta|noventa|cem|cento|mil"
# Todo número da pergunta precisa de explicação: ou é um ano que se lê, ou é um destes. O que sobra
# ("DIRPF 26", "CT-001/25", "nos exercícios 2026 e 27", "em 2.026") é dúvida. O contrário, uma lista
# do que parece ano, deixa sumir em silêncio o jeito de escrever que ela não previu.
_COM_O_ANO = re.compile(  # o ano, com o dia e o mês dele: "no ano de 2025", "31/12/2025"
    rf"(?:\banos?(?: de)?[ :(/-]*)?(?:(?<!\d)(?:{_DIA}[/.-])?{_MES}[/.-])?{_AAAA}"
)
_NUMERO = r"(?<![\d.,])\d+(?:[.,]\d+)*"
_EXTENSO = rf"(?:{_UM_A_NOVE}|{_DEZ_OU_MAIS})"
_MILHOES = r"(?:mil|milh(?:ao|oes)|bilh(?:ao|oes))"
_NAO_E_ANO = re.compile(
    rf"{_CODIGO}"
    rf"|(?:\$ ?)?{_NUMERO} {_MILHOES}\b|\$ ?{_NUMERO}"  # "600 mil", "R$ 2025"
    rf"|(?:{_NUMERO}|\b{_EXTENSO}(?:(?: e)? {_EXTENSO}){{0,5}}) ?(?:%|(?:por cento|reais|dolares|dias?"
    r"|mes(?:es)?|semanas?|horas?|minutos?|vezes|parcelas?|linhas?|frases?|ite(?:m|ns)|bens|imoveis"
    r"|documentos?|comprovantes?|pendencias?|acoes|cotas|quotas|contas|empresas|dependentes|filhos"
    r"|pessoas|secoes|verificacoes|regras|normas|maiores|menores|primeir[ao]s|principais)\b)"
    rf"|\b{_DIA}[/.-]{_MES}(?![/.-]?\d)|\b{_DIA}o? de {_NOME_DO_MES}\b|\bdia {_DIA}\b"
    r"|\b\d+(?:[ao]s?|h(?:\d\d)?)\b"  # "10º", "19h30"
    r"|\b(?:ite(?:m|ns)|sec(?:ao|oes)|grupos?|codigos?|fichas?|linhas?|paginas?|anexos?|arts?\.?"
    r"|artigos?|leis?|decretos?|in|mp|lc) \d+(?:[.,/-]\d+)*(?:(?:,| e| ou) \d\d?\b(?![/.-]))*"
    r"|\banos?[ -]?(?:de )?(?:calendarios?|bases?|exercicios?)\b"
    rf"(?! d[aeo]s? (?!#|{_CODIGO}|(?:dossies?|contribuintes?|declarac(?:ao|oes)|dirpf|exercicio)\b))"
    r"|\b(?:por|ao|(?:fim|final|inicio|comeco|meio) d[eo]) ano\b"
)
_SEM_EXPLICACAO = re.compile(  # um algarismo só não é um ano, mas "2025/6" pode ser dois
    rf"\d[\w .,/-]?\d|#{_SEPARA}\d|\b(?:{_DEZ_OU_MAIS}|anos?)\b"
)
# "Antes do exercício 2026" e "a não ser na DIRPF 2026" dizem o ano, e a pergunta é sobre outros.
_MENOS_ESTE = re.compile(
    r"\b(?:antes|depois|apos|ate|desde|exce(?:to|cao|tuando)|exclu(?:indo|ido|sive)|salvo|fora|menos"
    r"|tirando|alem|contrario|diferentes?|em vez|(?:anterior|posterior)(?:es)?|nem"
    r"|(?:nao|sem)(?: (?:ser|seja|sendo|for|era|e|consider\w+|inclu\w+|cont(?:e|ar)))?)"
    r"(?: (?:[aoe]s?|ao|em|[dn][aeo]s?))* ?$"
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
    rf"|posterior)|\b{_ANO} (?:em que|de quando|da (?:venda|compra|entrega|doacao|heranca))\b"
)
# "No exercício 2026 e no seguinte", "do ano-calendário 2025 em diante": depois de um ano, é outro.
_E_OUTRO = re.compile(
    r"\b(?:(?:seguinte|(?:anteri|posteri)or)(?:es|s)?|proxim[ao]s?|a?diante|hoje"
    r"|(?:antes|depois)(?! d[aeo]s? \w))\b"  # "antes da entrega" não é outro ano
)
# "Em 2026", sem "calendário" nem "exercício", numa pergunta que só fala da verificação e do que a
# sustenta. Qualquer outra palavra pode ser do caso: "para quem vendeu a casa em 2026".
_SOLTO = re.compile(
    rf"(?:\b(?:em|(?:n?o )?ano(?: de)?|para(?: o ano(?: de)?)?|a partir de|aplicam? a)"
    rf"|{_CODIGO}(?: de)?)[ :(/,-]*{_AAAA}"
)
_DA_BASE = re.compile(
    r"[aoe]s?|em|ao|[dn][aeo]s?|que|qual|quais|como|para|por|com|se|ja|ainda|me|foi|era|sao|ser|ha|tem"
    # quem pede
    r"|oi|ola|bom|boa|dia|tarde|noite|favor|gentileza|obrigad[ao]"
    r"|pode(?:ria)?|gostaria|quero|saber|diz(?:er)?|diga|fale"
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
# Com um dossiê, também o que se pergunta das pendências dele. "Sem", só o documento: "sem o ano de
# 2026" é sobre os outros.
_DAS_PENDENCIAS = re.compile(
    r"falt\w*|pendenc\w*|pendentes?|incomplet\w*|ausentes?|algo|algu(?:m|ns|mas?)"
    r"|documentos?|documentacao|comprovantes?|ite(?:m|ns)"
)
_SEM_DOCUMENTO = re.compile(r"\bsem (?=(?:documento|comprovante)s?\b|documentacao\b)")
# A data do caso: quando um bem mudou de dono, com o verbo, o bem e a data em seguida. Com qualquer
# outra palavra no meio, ou com uma vírgula, o ano pode ser o da pergunta: "que vendeu a casa e quer a
# base de 2025". "Receber" fica fora da lista: em "que recebeu da empresa em 2025", o assunto é a
# renda, e o ano dela é o ano-calendário.
_VERBO = r"(?:vend|compr|adquir|do|herd|alien|permut|transfer)"
_VENDIDO = rf"{_VERBO}[ai]d[ao]s?"
_VENDEU = rf"(?:{_VERBO}(?:ou|ei|eu|iu?|[aei]ram|[aei]mos)|{_VENDIDO})"  # e "tinha vendido"
_COISA = (
    r"(?:casas?|apartamentos?|imove(?:l|is)|terrenos?|fazendas?|sitios?|salas?|lojas?|carros?"
    r"|veiculos?|motos?|barcos?|be(?:m|ns)|joias?|ac(?:ao|oes)|cotas?|quotas?|participac(?:ao|oes)"
    r"|titulos?|criptomoedas?|criptoativos?|bitcoins?)"
)
_BEM = rf"(?:{_COISA}|empresas?|fundos?)"  # "a empresa que vendeu" pode ser quem vendeu
_ARTIGO = r"(?:[ao]s?|um(?:as?)?|uns|(?:seu|sua|meu|minha)s?|\d\d?)"
_COMPLEMENTO = (  # "e o carro", "da empresa", "para a filha", "no exterior"
    rf"(?:e|em|para|aos?|as?|d[aeo]s?|n[ao]s?) (?:{_ARTIGO} ){{0,2}}(?:{_BEM}|filh[ao]s?|pais?|mae"
    r"|irma(?:o|os|s)?|espos[ao]|marido|conjuge|soci[ao]s?|heranca|doacao|exterior|brasil)"
)
_DO_CASO = re.compile(
    rf"\b(?:{_VENDEU} (?:{_ARTIGO} ){{0,3}}{_BEM}|{_COISA} que {_VENDEU}"
    rf"|{_BEM} (?:fo(?:i|ram) )?{_VENDIDO})(?: {_COMPLEMENTO}){{0,4}}"
    r" (?:em|ate|(?:antes|depois) de|no (?:ano|mes|dia)(?: de)?)"
    rf" (?:\d\d?o? de )?(?:{_NOME_DO_MES}(?: de |[ /]))?(?:\d\d?[/.-]){{0,2}}(?P<ano>{_AAAA})"
)

# Com um dossiê, o ano da renda recebida, ou da despesa paga, é o ano-calendário dela (#360): "o que o
# CT-103 recebeu em 2025", "as despesas pagas em 2025". Até seis palavras entre o verbo e o ano, sem
# pontuação. O imposto, o DARF e a restituição ficam de fora: costumam ser do ano da declaração, e o
# ano segue solto. "Recebe", no presente, também: pode ser o ano que vem. Sem dossiê, o ano pode ser
# do caso que a regra trata ("lucros apurados até 2025 e pagos em 2026"), e segue solto.
_RECEBEU = (
    r"(?:receb(?:eu|i|emos|eram|id[ao]s?)|pag(?:ou|uei|amos|aram|[ao]s?)"
    r"|aufer(?:iu|i|imos|iram|id[ao]s?))"
)
_DO_IMPOSTO = r"(?:impostos?|darfs?|restituic(?:ao|oes)|irpf|dirpf|ir|declarac(?:ao|oes)|multas?)"
# Uma palavra tem letra ou algarismo: "R$ 1.000" e "CT-101" são palavras; a vírgula, o ponto e o
# travessão sozinho (que `_escrito` troca por hífen) cortam a ligação.
_PALAVRA = r"(?=[^\s,;.?!:()]*[a-z0-9])(?:[^\s,;.?!:()]|\.(?=\d))+"
_NO_ANO_DE_RECEBER = re.compile(
    rf"\b{_RECEBEU}\b(?: (?!{_DO_IMPOSTO}\b){_PALAVRA}){{0,6}}"
    rf" (?P<quando>em|no ano de|durante(?: o ano de)?) (?P<ano>{_AAAA})(?! ?/ ?\d)"
)
# O imposto também vem antes do particípio: "com o DARF pago em 2026", "a restituição recebida", "o
# imposto de renda que foi pago". A expressão inteira conta como uma, antes das três palavras.
_FISCAL = rf"(?:impostos? (?:de|sobre a) renda(?: retido(?: na fonte)?)?|{_DO_IMPOSTO})"
_IMPOSTO_ANTES = re.compile(rf"\b{_FISCAL}\b(?: {_PALAVRA}){{0,3}} ?$")


@dataclass(frozen=True, slots=True)
class AnoPedido:
    """O que a pergunta diz do ano."""

    anos: tuple[int, ...] = ()  # anos-calendário, em ordem; mais de um: não dá para saber qual vale
    exercicio: bool = False  # a pergunta fala em exercício: a resposta diz os dois
    soltos: tuple[int, ...] = ()  # os que ela cita sem dizer de que ano se trata
    duvida: bool = False  # há um ano que o código não lê: "DIRPF 26", "no próximo exercício"
    do_caso: tuple[int, ...] = ()  # com um dossiê, os que são a data do caso


@dataclass(frozen=True, slots=True)
class AnoUsado:
    """O ano-calendário que a resposta usou e de onde ele saiu."""

    ano: int
    dossie: str | None = None  # é o ano deste dossiê
    outro_no_caso: bool = False  # e a pergunta dá outro ao caso
    assumido: bool = False  # é o da configuração: ninguém disse o ano
    qual: str | None = None  # no da configuração não há resposta: "o primeiro em que ela vale"

    def frase(self, *, exercicio: bool) -> str:
        texto = f"Considerei o {por_extenso(self.ano, exercicio=exercicio)}"
        if self.dossie is not None:
            texto += f", o do dossiê {self.dossie}"
            if self.outro_no_caso:
                texto += ", e não o da data que a pergunta cita"
        elif self.qual is not None:
            texto += f", {self.qual}"
        elif self.assumido:
            texto += ", porque a pergunta não diz qual é"
        return f"{texto}."


def por_extenso(ano: int, *, exercicio: bool) -> str:
    return f"ano-calendário {ano}" + (f" (exercício {ano + 1})" if exercicio else "")


def ler(pergunta: str) -> AnoPedido:
    """Os anos que a pergunta diz, e o que ela diz deles sem que o código saiba ler."""
    return _ler(_escrito(pergunta))


def _ler(texto: str, *, do_recebimento: bool = False) -> AnoPedido:
    texto = texto.replace("\n", " ")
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
    for m in _NO_ANO_DE_RECEBER.finditer(texto) if do_recebimento else ():
        if m.start("ano") in lidos or _IMPOSTO_ANTES.search(texto[: m.start()]):
            continue  # o ano do imposto segue solto: costuma ser o da declaração
        if _MENOS_ESTE.search(texto[: m.start("quando")]):
            duvida = True  # "exceto em 2026", "mas não em 2026": nunca esse ano, e na dúvida pede
            continue
        anos.add(int(m["ano"]))
        lidos.update(range(*m.span("ano")))
    soltos = {int(m[0]) for m in re.finditer(_AAAA, texto) if m.start() not in lidos}
    resto = _NAO_E_ANO.sub(" ; ", _COM_O_ANO.sub("#", texto))
    duvida = duvida or bool(_SEM_EXPLICACAO.search(resto) or ANO_RELATIVO.search(texto))
    duvida = duvida or (bool(lidos) and _E_OUTRO.search(texto, min(lidos)) is not None)
    return AnoPedido(tuple(sorted(anos)), exercicio, tuple(sorted(soltos)), duvida)


_TRACO = re.compile("[\u2010-\u2015\u2212\u00b7\u2022\u2190-\u21ff]")  # e o marcador, e a seta
_BARRA = re.compile("[\u2044\u2215]")
_DOIS_MIL = re.compile(
    rf"\b(dois mil)(?: e)? ((?:{_DEZ_A_TRINTA})(?: (?:e )?(?:{_UM_A_NOVE}))?|{_UM_A_NOVE})\b"
)
_CPF_TROCADO = "<cpf:[^>]*>"
# "LC 224/2025", "2.312/2026": o número e o ano de uma norma que a gramática de `NORMA` não conhece.
# Só com a sigla dela ou com o ponto do milhar: em "CT-001/2025" e em "001/2025", o ano é da pergunta.
_OUTRA_NORMA = re.compile(
    rf"(?:(?<![\d./])\d{{1,3}}(?:\.\d{{3}})+|\b(?:lc|dl|in|mp|sc|adi|pn)(?: [a-z]+){{0,2}} \d+)/{_AAAA}"
)


def _escrito(pergunta: str) -> str:
    """Sem acento e em minúsculas, mas com a pontuação e as linhas: "2026, 2027" são dois anos, e
    "2026/2025" pode ser um só. O ano de uma norma sai com ela: é parte do nome, e não da pergunta."""
    texto = re.sub(f"{NORMA}|{_CPF_TROCADO}", " ", unicodedata.normalize("NFC", pergunta))
    texto = re.sub("[\"'*_`]", "", sem_acento(_BARRA.sub("/", _TRACO.sub("-", texto))))
    texto = "\n".join(" ".join(linha.split()) for linha in texto.splitlines())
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


def _so_ha_um_ano_possivel(texto: str, *, com_dossie: bool) -> bool:
    """ "O que fundamenta a V15 em 2026?", "O que falta no CT-001 em 2026?": o ano só pode ser o da
    regra ou o do dossiê."""
    resto = re.sub(_CODIGO, " ", _SOLTO.sub(" ", texto.replace("\n", " ")))
    listas = [_DA_BASE]
    if com_dossie:
        resto, listas = _SEM_DOCUMENTO.sub(" ", resto), [_DA_BASE, _DAS_PENDENCIAS]
    return all(any(x.fullmatch(p) for x in listas) for p in re.findall(r"\w+", resto))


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


def _qual_e(ano: int) -> str:
    return (f"a pergunta não diz se {ano} é o ano-calendário ou o ano da declaração; escreva "
            f"“ano-calendário {ano}” ou “DIRPF {ano}”")  # fmt: skip


def _um_ano_so(pergunta: str, *, com_dossie: bool) -> AnoPedido:
    """O que a pergunta diz do ano, ou o pedido de que a pessoa o diga: nenhum ano escrito fica sem
    leitura. Com um dossiê, a data do caso fica de fora, e pode sobrar um ano solto, que
    `_do_dossie` compara com o dele."""
    texto, do_caso = _escrito(pergunta), tuple[int, ...]()
    if com_dossie:
        do_caso = tuple(int(m["ano"]) for m in _DO_CASO.finditer(texto))
        texto = _DO_CASO.sub(" ; ", texto)
    pedido = _ler(texto, do_recebimento=com_dossie)
    if _so_ha_um_ano_possivel(texto, com_dossie=com_dossie):
        pedido = replace(pedido, anos=pedido.anos or pedido.soltos)
    soltos = tuple(a for a in pedido.soltos if a not in pedido.anos)
    if len(pedido.anos) + len(soltos) > 1:
        ditos = [por_extenso(a, exercicio=pedido.exercicio) for a in pedido.anos]
        raise AnoIndefinidoError(_mais_de_um("ano", [*ditos, *map(str, soltos)]))
    if soltos and not com_dossie:
        raise AnoIndefinidoError(_qual_e(soltos[0]))
    if pedido.duvida:
        msg = ("não deu para saber de qual ano-calendário é a pergunta; escreva um ano só, com quatro "
               "algarismos, depois de “ano-calendário” ou de “DIRPF”")  # fmt: skip
        if com_dossie:
            msg += ", ou não escreva nenhum, e vale o do dossiê"
        raise AnoIndefinidoError(msg)
    return replace(pedido, soltos=soltos, do_caso=do_caso)


async def rodar(
    ferramenta: Ferramenta[Any],
    consultas: Consultas,
    params: Mapping[str, object],
    request: AnswerRequest,
    *,
    padrao: int | None,
    um_dossie: bool = True,
) -> tuple[ResultadoFerramenta, str | None]:
    """A ferramenta no ano-calendário certo, e a frase que diz qual foi (None: ela não usa o ano).

    `um_dossie=False`: a comparação chama a ferramenta uma vez por dossiê (#353), e cada chamada
    usa o ano do seu dossiê; a pergunta cita mais de um sem que isso seja dúvida.

    Quando há resposta, a frase é também um fato, com a citação de onde o ano saiu: o último ou, se o
    ano não é o que se esperava, o primeiro."""
    if ferramenta.ano is None:
        return await ferramenta.rodar(consultas, params), None
    com_dossie = ferramenta.ano != "filtro" or bool(dossies_citados(request.question))
    pedido = _um_ano_so(request.question, com_dossie=com_dossie)
    if um_dossie:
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
    """O ano do dossiê, se a pergunta não diz outro. O ano solto pode ser o ano-calendário ou o da
    declaração, que é o seguinte."""
    if dossie.ano is None:
        msg = f"o dossiê {dossie.id} não traz o ano-calendário"
        raise AnoIndefinidoError(msg)
    if pedido.anos and pedido.anos[0] != dossie.ano:
        dele, da_pergunta = (
            por_extenso(a, exercicio=pedido.exercicio) for a in (dossie.ano, pedido.anos[0])
        )
        msg = f"o dossiê {dossie.id} é do {dele}, e a pergunta é sobre o {da_pergunta}"
        raise AnoIndefinidoError(msg)
    for solto in pedido.soltos:
        if solto in (dossie.ano, dossie.ano + 1):
            raise AnoIndefinidoError(_qual_e(solto))
        msg = (f"o dossiê {dossie.id} é do {por_extenso(dossie.ano, exercicio=False)}, e a pergunta "
               f"fala em {solto}; para usar o ano do dossiê, pergunte sem o outro")  # fmt: skip
        raise AnoIndefinidoError(msg)
    outro_no_caso = any(a != dossie.ano for a in pedido.do_caso)
    return AnoUsado(dossie.ano, dossie=dossie.id, outro_no_caso=outro_no_caso)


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
