"""Citação de norma na prosa do agente (#250): onde ela começa e termina, e que palavras são só dela.

A espécie do ato, o número, o ano e o artigo só dizem alguma coisa juntos: "Decreto nº 9.250/1995" e
"art. 16 da Lei nº 9.250/1995" têm números do fato e são outra norma. Por isso a citação inteira é UM
valor do fato, que só entra na frase pelo marcador, e o modelo não escreve nenhuma parte dela.

A gramática cobre a referência do `Dispositivo` ("Lei nº 9.250/1995, art. 4º, III, h (redação
anterior)"), o título da `Fonte` ("Lei nº 9.250, de 26/12/1995") e o texto corrido da Receita, onde o
artigo pode vir antes ("art. 6º da Lei nº 7.713, de 22 de dezembro de 1988"). O que ela não conhece
("Convênio nº 12/2020", "arts. 3º e 4º") continua como número solto, com o rótulo que o fato lhe dá.
"""

import re

from irpf_ai.checks.filtros import sem_acento

_ATO = (
    r"(?:(?i:leis?(?: complementar)?|decretos?(?:[- ]lei)?"
    r"|instrução normativa|medida provisória|emenda constitucional"
    r"|portaria(?: conjunta)?|resolução|parecer(?: normativo)?"
    r"|ato declaratório(?: interpretativo| executivo| normativo)?"
    r"|solução de (?:consulta(?: interna)?|divergência))|IN|MP)"
    r"(?: [A-Z][A-Za-z]{1,6}(?:/[A-Z]{2,6})*)?"  # quem editou: "RFB", "Cosit", "RFB/PGFN"
)
# Sem o "nº", só o que tem cara de número de norma: "a lei, 10 dias depois" não cita nada.
_NUMERO = (
    r"(?: ?[nN][\u00ba\u00b0] ?\d+(?:\.\d{3})*| \d{1,3}(?:\.\d{3})+| \d+(?=/\d{4}))(?:-\d{1,2})?"
)
_DATA = (
    r"(?:/\d{2,4}(?:/[A-Z]{2,6})?"
    r"|,? de (?:\d{1,2}/\d{1,2}/\d{4}|(?:\d{1,2}[\u00ba\u00b0]? de [a-zç]+ de )?\d{4}))?"
)
_ARTIGO = (
    r"(?i:art\.) ?\d+(?:\.\d{3})*[\u00ba\u00b0]?(?:-[A-Z]{1,2})?"
    r"(?:, (?:§ ?\d+[\u00ba\u00b0]?(?:-[A-Z])?|parágrafo único|caput|item \d+"
    r"|(?:inciso )?[IVXLC]+(?:-[A-Z])?|(?:alínea )?(?:[“\"][a-z][”\"]|[a-z](?! ?\w))))*"
    r"(?: \(redação anterior\))?"
)
# A citação inteira, nas duas ordens, sem nada colado no fim. Cada espaço do padrão vale qualquer
# espaço (o texto da Receita tem os que não quebram linha).
NORMA = (rf"(?<!\w)(?:{_ARTIGO},? d[ao] )?{_ATO}{_NUMERO}{_DATA}(?:, {_ARTIGO})?(?!-?\w)").replace(
    " ", r"\s"
)

# Antes da citação só cabe palavra de ligação ou pontuação: em "Dec. Lei nº...", "nº Lei nº..." e
# "caput da...", alguém escreveu outra citação em volta. Lista POSITIVA, lida como está escrita.
_LIGACAO = r"[ao]s?|às?|aos?|n[ao]s?|d[ao]s?|pel[ao]s?|e|em|de|com|por|é|são|conforme"
APRESENTADA = re.compile(
    rf"(?:\A|[(\[“\"'\u2018\u2013\u2014:;,]\s*|\b(?:{_LIGACAO})\s+)\Z", re.IGNORECASE
)

# As palavras que só uma citação diz, no texto sem acento e em minúsculas. Lista NEGATIVA: pegar
# demais só tira uma frase. "Resolução das pendências" e "constituição da empresa" não são normas.
_PALAVRAS = re.compile(
    r"\b(?:(?P<decreto_lei>decretos?[- ]?leis?)|(?P<decreto>decretos?)"
    r"|(?P<lei_complementar>leis? complementar(?:es)?)|(?P<lei>leis?)"
    r"|(?P<instrucao>instruc(?:ao|oes)(?: normativas?)?)"
    r"|(?P<medida_provisoria>medidas? provisorias?)|(?P<portaria>portarias?)"
    r"|(?P<resolucao>resoluc(?:ao|oes)(?! d[aeo]s?\b))"
    r"|(?P<ato_declaratorio>atos? declaratorios?)|(?P<parecer>parecer(?:es)?)"
    r"|(?P<solucao>soluc(?:ao|oes) de (?:consulta|divergencia))"
    r"|(?P<emenda>emendas? constituciona(?:l|is))|(?P<constituicao>constituicao federal)"
    r"|(?P<codigo>codigos? (?:civil|tributario|de processo|penal|comercial))"
    r"|(?P<regulamento>regulamentos?)|(?P<sumula>sumulas?)"
    r"|(?P<artigo>arts?|artigos?)|(?P<paragrafo>paragrafos?)|(?P<inciso>incisos?)"
    r"|(?P<alinea>alineas?)|(?P<caput>caput)|e (?:os )?(?P<seguintes>seguintes?))\b"
)
# As siglas, como estão escritas ("in" e "mp" são outra coisa).
_SIGLAS = {
    "IN": "instrucao", "INs": "instrucao", "MP": "medida_provisoria", "MPs": "medida_provisoria",
    "LC": "lei_complementar", "DL": "decreto_lei", "EC": "emenda", "CF": "constituicao",
    "CTN": "codigo", "RIR": "regulamento", "§": "paragrafo",
}  # fmt: skip
_SIGLA = re.compile(rf"\b(?:{'|'.join(s for s in _SIGLAS if s != '§')})\b|§")


def palavras_legais(texto: str) -> frozenset[str]:
    """As espécies de ato e as partes de norma que o texto escreve."""
    por_extenso = {m.lastgroup for m in _PALAVRAS.finditer(sem_acento(texto)) if m.lastgroup}
    return frozenset(por_extenso | {_SIGLAS[m.group(0)] for m in _SIGLA.finditer(texto)})
