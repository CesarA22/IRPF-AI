"""O que a ata decide sobre distribuir lucros (#222): se é o assunto dela, e se foi aprovado.

- **Aprovação:** a frase da decisão, do começo ao fim, é lida em segmentos (``ata_texto``): quem
  decide e como ("os sócios, por unanimidade,"), o que liga a decisão à distribuição ("aprovar a
  proposta de") e o que se diz dela (os lucros, o período, o valor, o pagamento). Só aprova a que é
  entendida por inteiro. "Quase aprovada", "o relatório referente à distribuição foi aprovado" ou
  "observada a existência de caixa" têm palavras de fora, e a ata vai para revisão. "Aprovado o
  relatório de distribuição de lucros" é entendida, mas aprova o relatório.
- **As outras frases** não podem recusar, desfazer nem condicionar o que foi aprovado. Aí a busca é
  por palavras, e a contradição dita de outro modo passa.
- **Assunto:** distribuir lucros é o objeto da decisão, do título ou de um item da pauta, e não algo
  que outro assunto cita nem o que o contrato consolidado permite.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from irpf_ai.agents.extrator.ata_abertura import SOCIO, SOCIOS
from irpf_ai.agents.extrator.ata_texto import (
    ANO,
    DATA,
    DIA,
    ITEM,
    MESES,
    NA_FRASE,
    POR_EXTENSO,
    QUANTOS,
    REAIS,
    Texto,
    data,
    segmento,
    segmentos,
    um_de,
)
from irpf_ai.agents.extrator.modelos import Valor

# ------------------------------------------------------------------ segmentos de qualquer parte

PESSOA = "\u00a4"  # no lugar das letras de um nome: ``sem_pessoas``
_PESSOA = rf"{PESSOA}+(?:,? ?\(?CPF(?:/M[FE])?(?: (?:SOB )?(?:O )?N[O°.]*)? *\)?)?"
_NUMERO = r"\d+(?:[./,-]\d+)*[OA°]?(?:-[A-Z](?!\w))?"  # "16-A", "6º-A"
_CADA_UM = rf"{SOCIOS}(?: [A-Z](?=[,;)]| E | R\$|$))?"  # "aos sócios", "à sócia A"
_EMPRESA = r"(?:SOCIEDADE|EMPRESA|COMPANHIA)"
_ADMINISTRACAO = rf"(?:ADMINISTRACAO|DIRETORIA|ADMINISTRADOR(?:ES)?|{_EMPRESA})"
_RESSALVA = r"(?:RESSALVA|RESTRICAO|RESTRICOE|RESERVA|OPOSICAO|EMENDA|VOTOS? CONTRARIO)S?"
_MODO = (
    segmento(
        r"POR (?:DECISAO |VOTACAO )?(?:UNANIMIDADE|UNANIME|MAIORIA|TODOS)|(?:PELA|A) UNANIMIDADE"
        r"|PELA MAIORIA",
        f"ABSOLUTA SIMPLES VOTOS PROFERIDOS VALIDOS PRESENTES {SOCIOS} CAPITAL SOCIAL",
    )
    + rf"|(?:SEM|NAO HAVENDO) (?:QUALQUER |QUAISQUER )?{_RESSALVA}(?: (?:E|OU) {_RESSALVA})?\b"
    r"|COM A ABSTENCAO DOS LEGALMENTE IMPEDIDOS\b|DE COMUM ACORDO\b"
    r"|EM CARATER (?:DEFINITIVO|IRREVOGAVEL)(?: E IRRETRATAVEL)?\b"
    r"|(?:UNANIME|INTEGRAL|EXPRESSA)MENTE\b"
)
_LEI = segmento(
    r"NOS TERMOS|NA FORMA|CONFORME|(?:EM|DE) (?:CONFORMIDADE|ACORDO|CONSONANCIA) COM|COM (?:BASE"
    r"|FUNDAMENTO)|EM (?:ATENDIMENTO|CUMPRIMENTO)|OBSERVAD[OA]S?|RESPEITAD[OA]S?|PREVIST[OA]S?",
    "LEIS? LEGISLACAO NORMAS DISPOSICOES TRANSITORIAS DISPOSTO DISPOE PREVE AUTORIZA "
    "PREVIST[OA]S? ARTS?\\.? ARTIGOS? PARAGRAFOS? INCISOS? "
    "ALINEAS? CAPUT CLAUSULAS? CONTRATO SOCIAL ESTATUTO DECRETO CODIGO CIVIL COMPLEMENTAR FEDERAL "
    "INSTRUCAO NORMATIVA CONTABIL CONTABEIS TRIBUTARIAS? FISCAL FISCAIS LEGAIS SOCIETARIAS? "
    f"APLICAVE(?:L|IS) VIGENTES? ESPECIALMENTE RESPECTIVAS? {_EMPRESA} ANEXO UNICO DESTA ATA "
    f"{MESES}",
    r"N[.O°]*",
    _NUMERO,
    r"§+ ?\d*[O°]?",
    r"[IVXL]+",
    r"\W?[A-Z]\W?",
    exige=True,
)
_BASE = segmento(
    r"CONFORME|COM BASE|A VISTA|DE ACORDO COM|SEGUNDO|N[AO] DATA-BASE|CONSTANTES?"
    r"|(?:EVIDENCIAD|RECONHECID|REGISTRAD|CONTABILIZAD)(?:OS?|AS)",
    "BALANCOS? BALANCETES? PATRIMONIA(?:L|IS) DEMONSTRACAO DEMONSTRACOES DEMONSTRATIVOS? "
    "FINANCEIRAS? CONTABIL CONTABEIS CONTABILIDADE ESCRITURACAO REGISTROS? RESULTADOS? (?:LEVANTAD"
    "|ENCERRAD|APURAD|RECONHECID|REGISTRAD|DATAD|ANEX)[OA]S? (?:ESPECIA|ANUA)(?:L|IS) "
    "INTERMEDIARI[OA]S? EXTRAORDINARIO REGULARMENTE EXERCICIO SOCIAL MESMA LUCROS? "
    f"REFERID[OA]S? DATA DATA-BASE CONTA SUBCONTA {_EMPRESA} {MESES}",
    r"APROVAD[OA]S?(?: EM (?:REUNIAO|ASSEMBLEIA)(?: GERAL)?)?",
    r"\((?>(?:BALANC[A-Z]*|DRE|DMPL|DLPA|DFC|DEMONSTRACOES|ANEX[OA]S?|E)[ ,]*)+\)",
    _NUMERO,
    exige=True,
)
_OUTROS_ITENS = segmento(  # da mesma decisão: "as contas da administração, o balanço e"
    r"(?:BEM COMO )?(?:[AO]S? )?(?:CONTAS|BALANCOS?|DEMONSTRACOES|RELATORIO|PARECER|(?:RE)?ELEICAO"
    r"|REMUNERACAO|AUMENTO|REDUCAO|ALTERACAO|MUDANCA|ELEGER)",
    "ADMINISTRACAO ADMINISTRADORES DIRETORIA DIRETORES CONSELHO FISCAL PATRIMONIA(?:L|IS) "
    "FINANCEIRAS "
    "CONTABEIS INTERMEDIARI[OA]S? LEVANTAD[OA]S? EXERCICIOS? SOCIA(?:L|IS) ENCERRAD[OA]S? CAPITAL "
    f"CONTRATO ENDERECO SEDE {MESES}",
    _NUMERO,
)
_QUANDO = (
    rf"(?:(?:EM|[ND]?O DIA|AOS?) )?{DATA.pattern}(?: AS \d[\w:]*(?: HORAS)?|, AS "
    rf"[^,]{{1,40}}(?=,))?(?:,? NA SEDE(?: SOCIAL)?(?: DA {_EMPRESA})?\b)?|NEST[AE] (?:DATA|ATO)\b"
)

# ------------------------------------------------------------------ quem decide, e como

_VERBO = re.compile(
    r"\b(?:(?P<presente>(?:APROV|AUTORIZ|DELIBER)AM?|(?:DECID|RESOLV)EM?)"
    r"|(?:APROV|AUTORIZ|DELIBER)(?:AD[OA]S?|OU|ARAM)|(?:DECID|RESOLV)(?:ID[OA]S?|IU|EU|IRAM|ERAM)"
    r"|(?P<ratifica>(?:RER)?RATIFIC(?:AD[OA]S?|OU|ARAM|AM?))"
    r"|(?P<recusa>(?:(?:REJEIT|REPROV|POSTERG|DESAPROV|CANCEL|REVOG|ANUL)(?:AD[OA]S?|OU|ARAM)"
    r"|ADI(?:AD[OA]S?|OU|ARAM)|RETIRAD[OA]S?(?: DE PAUTA)?|SUSPENS[OA]S?))"
    r"|(?P<rotulo>DELIBERAC(?:AO|OES)\b[^.;:]{0,40}:))(?:-SE)?(?!\w)"
)
_NAO = r"(?:NAO|NUNCA|JAMAIS|TAMPOUCO|SEQUER|NINGUEM|NENHUMA?(?: D[OA]S)?)\b"
_DISCUSSAO = segmento(
    r"APOS|DEPOIS DE|EM (?:SEGUIDA|DISCUSSAO|VOTACAO)|D(?:AD|AND)O INICIO|PASS(?:OU-SE|ANDO)"
    r"|INCLUSIVE"
    r"|ABRINDO|(?:FEIT|INSTALAD|ENCERRAD|INICIAD|ABERT|COLOCAD|POST|SUBMETID|LID|DISCUTID|EXAMINAD"
    r"|ANALISAD)[OA]S?",
    "NOVAS ANALISES? ANALISAR DISCUSSAO DISCUSSOES DISCUTIR DEBATES? EXAME LEITURA VOTACAO "
    "APRECIACAO DELIBERACAO DELIBERAR TRABALHOS REUNIAO ASSEMBLEIA SESSAO MATERIAS? PROPOSTAS? "
    "ASSUNTOS? TEMAS? ITEM ITENS PAUTA ORDEM DIA INICIO ADMINISTRACAO DIRETORIA PRESIDENTE "
    "ESCLARECIMENTOS NECESSARIOS CONSTANTES? (?:APRESENTAD|INDICAD|PRESTAD|DISCUTID|EXAMINAD"
    "|ANALISAD|LEVANTAD|DATAD|REFERID)[OA]S? BALANCO DEMONSTRACOES CONTABIL CONTABEIS FINANCEIRAS "
    "INTERMEDIARI[OA]S? REGULARMENTE VERIFICACAO EXISTENCIA DISPONIVEIS DISTRIBUICAO LUCROS "
    "DIVIDENDOS",
    _NUMERO,
)
_SUJEITO = segmento(
    rf"(?:TODOS )?(?:(?:OS?|AS?) )?(?:SENHORE?S? |SRA?S?\.? )?(?:UNIC[OA] |TOTALIDADE DOS )?"
    rf"(?:{SOCIOS}|PRESENTES|ASSEMBLEIA(?: GERAL)?)|(?:TITULAR|DETENTORA?)(?:ES)?|REPRESENTANDO",
    f"{SOCIOS} UNIC[OA]S? PRESENTES VOTANTES REPRESENTANDO TITULAR(?:ES)? DETENTOR(?:ES)? "
    f"{_EMPRESA} "
    "USUFRUTUARI[OA]S? TOTALIDADE INTEGRALIDADE CAPITAL SOCIAL QUOTAS COTAS ACOES",
    "100 ?%",
    r"QUE (?:REPRESENTAM?|DETEM)",
)
_PREFIXO = um_de(
    item=ITEM,
    rotulo=r"(?:D[AE]S? )?(?:DELIBERAC(?:AO|OES)|DECIS(?:AO|OES)|RESOLUC(?:AO|OES)|VOTACAO)\b"
    r"(?: TOMADAS?\b)?(?: D[AEO]S? (?:ORDEM DO DIA|REUNIAO|ASSEMBLEIA|SOCIOS|SOCIO UNICO)\b)?",
    titulo=r"(?:(?:DELIBERACAO|APROVACAO) (?:(?:SOBRE|D[AE]) )?(?:A )?)?DISTRIBUICAO D[EO]S? "
    r"LUCROS\b(?: E DIVIDENDOS\b)?"
    r"|APROVACAO D[AEO]S? (?:DISTRIBUICAO|LUCROS)(?: ACUMULADOS| E DIRETRIZES DE PAGAMENTO)? ?:",
    discussao=_DISCUSSAO,
    sujeito=_SUJEITO,
    pessoa=rf"(?:(?:E|SRA?S?\.?) )*{_PESSOA}",
    modo=_MODO,
    reunidos=segmento(  # "reuniram-se os sócios e", "reunidos na sede da empresa,"
        r"REUNI(?:RAM|U)(?:-SE)?|REUNID[OA]S|COMPARECE(?:RAM|U)",
        "SEDE SOCIAL PRIMEIRA SEGUNDA CONVOCACAO ASSEMBLEIA REUNIAO GERAL (?:EXTRA)?ORDINARIA "
        f"{SOCIOS} UNIC[OA] {_EMPRESA}",
    ),
    dados=rf"(?:DATA|DIA|HORA(?:RIO)?|LOCAL)(?:(?: ?,| E|/) ?(?:DATA|HORA(?:RIO)?|LOCAL))* ?: ?"
    rf"(?:{DATA.pattern}|\d[\w:]*(?: HORAS)?\b|(?:N[AO] )?SEDE(?: SOCIAL)?(?: DA {_EMPRESA})?\b)",
    instrumento=r"PEL[AO] PRESENTE (?:INSTRUMENTO|TERMO|ATA)(?: PARTICULAR)?\b(?:,? DATAD[OA] "
    r"DE\b)?",
    considerando=segmento(  # o motivo, e não uma condição
        r"CONSIDERANDO",
        "LEIS? LEGISLACAO LEGISLATIVA QUE INSTITUIU INTRODUZ INTRODUZIU ALTEROU ALTERACAO NOVAS "
        "REGRAS TRIBUTACAO TRIBUTARIA ISENCAO FISCAL IMPOSTO RENDA LUCROS? DIVIDENDOS RESULTADOS? "
        "RESERVAS? PARTIR VIGENCIA VIGOR ENTRADA JANELA OPORTUNIDADE GARANTIR SOBRE EXISTENCIA "
        "ACUMULADOS DISPONIVEIS APURAD[OA]S? BALANCO BALANCETE EXTRAORDINARIO DEMONSTRACOES "
        "CONTABEIS EXERCICIOS? "
        f"ANOS? SALDO VALOR {_EMPRESA}",
        r"N[.O°]*",
        REAIS,
        DATA.pattern,
        r"\d{1,2}[O°]? DE [A-Z]+ DE 20\d\d",
        _NUMERO,
        exige=True,
    ),
    auxiliar=r"(?:FOI|FORAM|FICAM?|FICOU|FICARAM|RESTOU|RESTARAM|SENDO|ESTAO?|TAMBEM|IGUALMENTE"
    r"|AINDA|ENTAO|DESDE JA|POR FIM|FINALMENTE|ADICIONALMENTE)\b",
    lei=_LEI,
    base=_BASE,
    quando=_QUANDO,
    outra=rf"(?:NAO )?{_VERBO.pattern.replace('?P<', '?P<o_')}",  # "aprovaram as contas e ..."
    outros=_OUTROS_ITENS,
    sobre=r"SOBRE (?:OS LUCROS|A DISTRIBUICAO D[EO]S? LUCROS)\b",
    # o que se decide no caminho e não muda a distribuição
    revogadas=r"(?:AS (?:DISPOSICOES|DELIBERACOES) EM"
    r" CONTRARIO|A REUNIAO POR [A-Z\d]+ (?:MINUTOS|HORAS)|AS QUOTAS EM TESOURARIA)\b",
    nao=_NAO,
)
_HIPOTESE = re.compile(  # antes do verbo: a decisão é suposta, ou é de outro ato
    r"\b(?:SE|CASO|QUANDO|QUE|SEJAM?|FOSSEM?|SER|SEREM|SERA|SERAO|SERIA|FOREM?|PARA|VEZ|PODERAO?"
    r"|DEVERAO?|CABERA|CABE|COMO|CONFORME|ANTERIOR|ANTERIORMENTE)(?: (?:OS?|AS?|SOCIOS|FOI|E|POR"
    r" UNANIMIDADE))*,? $"
)

# ------------------------------------------------------------------ da decisão à distribuição

_CAMINHO = um_de(
    segue=r"O (?:QUANTO |QUE )?SEGUE\b|O SEGUINTE\b|AS SEGUINTES MATERIAS\b",
    itens=r"(?:TOD[OA]S )?(?:OS|AS) (?:ITENS|MATERIAS)\b(?: D[AO] (?:ORDEM DO DIA|PAUTA)\b)?"
    r"|INCLUSIVE\b",
    item=rf"(?:{ITEM}|ART(?:IGO)?\.? \d+[O°]?(?!\w))",
    # "aprovaram os sócios", mas não "aprovada à sócia"
    sujeito=rf"(?:PEL)?(?:[OA]S {SOCIO}S|[OA] (?:UNIC[OA] {SOCIO}|{SOCIO} UNIC[OA]|ASSEMBLEIA(?: "
    r"GERAL)?))\b",
    modo=_MODO,
    lei=_LEI,
    base=_BASE,
    quando=_QUANDO,
    infinitivo=r"(?:(?:EM|POR|PEL[AO]) )?(?:APROVAR|AUTORIZAR|REALIZAR|EFETUAR|PROMOVER|PROCEDER"
    r"|FAZER)\b",
    proposta=segmento(
        r"(?:(?:A|SUA|PELA) )?(?:PROPOSTA|REALIZACAO|EFETIVACAO|APROVACAO)",
        "ADMINISTRACAO DIRETORIA PRESIDENTE APRESENTADA PARA",
    )
    + r"(?: (?:D[AEO]|PARA)\b)?",
    destinacao=r"(?:(?:A|PELA) )?DESTINACAO\b(?: D[EO]S? (?:LUCROS?|RESULTADOS?)\b(?: "
    r"LIQUIDO\b)?)?",
    outros=_OUTROS_ITENS,
    recusa=r"(?:(?:REJEIT|REPROV|POSTERG|CANCEL|REVOG|ANUL|ADI)AR|SUSPENDER|RETIRAR(?: DE "
    r"PAUTA)?)\b",
    nao=_NAO,
    artigo=r"(?:[AO]S?|PEL[AO]S?|D[AEO]S?)\b",
)
_ATE_O_ITEM = um_de(  # da pauta: "deliberar sobre a proposta de"
    item=ITEM,
    seguinte=r"(?:[AO]S? )?SEGUINTES?\b(?: (?:ORDEM DO DIA|PAUTA|ASSUNTOS?|MATERIAS?|ITENS"
    r"|TEMAS?)\b)?",
    sobre=segmento(
        r"DELIBERA(?:R|CAO)|APROVA(?:R|CAO)|DISCUTIR|DISCUSSAO|VOTA(?:R|CAO)|EXAME|EXAMINAR"
        r"|APRECIA(?:R|CAO)|ANALIS(?:AR|E)|TRATAR|DECIDIR",
        "DELIBERAR APROVAR APROVACAO VOTAR VOTACAO DISCUTIR EXAMINAR SOBRE ACERCA RESPEITO "
        "CONSTITUICAO MANUTENCAO DESTINACAO",
    ),
    proposta=r"(?:A )?(?:PROPOSTA|AUTORIZACAO) (?:D[AEO]|PARA)\b",
    outros=_OUTROS_ITENS,
    artigo=r"(?:[AO]S?|D[AEO]S?)\b",
)

# ------------------------------------------------------------------ o que se diz da distribuição

_LUCROS = r"(?:LUCROS?|DIVIDENDOS)\b(?: (?:E|OU|E/OU) (?:LUCROS|DIVIDENDOS)\b)?(?: LIQUIDOS?\b)?"
_APURADOS = (
    r"(?:(?:APURAD|ACUMULAD|AUFERID|OBTID|GERAD|REALIZAD|LEVANTAD|ENCERRAD|FIND|REGISTRAD|RELATIV)"
    r"[OA]S?|EXISTENTES?|REFERENTES?|CORRESPONDENTES?|REMANESCENTES?|CONSTANTES?|DISPONIVEIS"
    rf"|NAO DISTRIBUIDOS|PEL[AO] {_EMPRESA}|(?:PEL|N)AS OPERACOES(?: DA {_EMPRESA})?"
    r"|APOS O (?:ENCERRAMENTO|FECHAMENTO)(?: DEFINITIVO)?(?= D[AO]S? (?:BALANC|DEMONSTRAC))"
    r"|RESULTADOS?|BALANCOS?|BALANCETES?|DEMONSTRACOES|PATRIMONIAL|ESPECIAL|INTERMEDIARIO"
    r"|FINANCEIRAS|CONTABEIS)(?!\w)"
)
_TEMPO = (
    r"(?:EXERCICIOS?|ANTERIORES|CURSO|ANOS?(?:-CALENDARIO)?|CALENDARIO|SOCIA(?:L|IS)|FISCA(?:L|IS)"
    r"|PERIODOS?|MES(?:ES)?"
    rf"|SEMESTRE|TRIMESTRE|{MESES.replace(' ', '|')}|PRIMEIROS?|SEGUNDO|TERCEIRO|QUARTO)(?!\w)"
)
_LIGA_O_ANO = r"(?:[AO]S?|AOS?|D[EOA]S?|EM|N[OA]S?|ATE|ENTRE|E)"
_ATE_O_ANO = rf"(?>[ ,]*+(?:{_LIGA_O_ANO} )*+(?:{_APURADOS}|{_TEMPO}|{DIA}))*+"
_PAGO = r"(?:(?:PAG|DISTRIBUID|CREDITAD|QUITAD|DEPOSITAD|TRANSFERID|LIQUIDAD)[OA]S?)"
_PERIODO = (  # "apurados nos exercícios de 2022 a 2025": acaba no último ano da sequência
    rf"(?:{_APURADOS}|(?:D[EO]S?|ATE(?: OS?)?) (?:(?={ANO})|{_TEMPO}|{DIA}))"
    rf"{_ATE_O_ANO}(?:[ ,]*+(?:{_LIGA_O_ANO} )*+{ANO}"
    rf"(?:, ?{ANO}|(?> ?[,;]?(?: (?:E|A|ATE|AOS?)\b| ?[\u2013-]|(?<=;)))(?> LUCROS?\b| D[EO]S? "
    rf"(?:LUCROS?|RESULTADOS?)\b)?{_ATE_O_ANO}[ ,]*+(?:{_LIGA_O_ANO} )*+{ANO}(?! {_PAGO}))*+)?"
)
_QUANTIA = r"(?:VALOR|MONTANTE|TOTAL|IMPORTANCIA|QUANTIA)"
_PARTE = (  # um valor que não é o total
    rf"(?:(?:D[EO]|NO|EM|PELO) )?(?:(?:{_QUANTIA} )?(?:LIQUIDO|PARCIAL|MAXIMO|MENSAL)(?: TOTAL)? DE"
    rf"|ATE(?: O (?:{_QUANTIA}|LIMITE)(?: TOTAL)? DE)?|SALDO DE|\d+(?:,\d+)? ?%{POR_EXTENSO}? DE)"
    rf" {REAIS}|(?:DE )?R\$ ?[\d.,]+ (?:MIL|MILHAO|MILHOES)\b(?: DE REAIS)?"
)
_DE_CADA = (  # logo depois de um valor: "por sócio", "(primeira parcela)"
    rf"\(?(?:POR (?:CADA )?(?:{SOCIOS}|QUOTA|COTA|ACAO|PARCELA|MES|ANO)|(?:PARA )?CADA(?: UMA?)?"
    rf"(?:(?: D[OA]S)? (?:{SOCIOS}|QUOTA|COTA|ACAO|PARCELA|MES|ANO))?|AO (?:MES|ANO)"
    r"|(?:MENSA|TRIMESTRA|SEMESTRA|ANUA)(?:L|IS)"
    r"|(?:PRIMEIRA|SEGUNDA|TERCEIRA|QUARTA|ULTIMA) PARCELA)(?:\)|(?!\w))"
)


def _depois_de(*termos: str) -> str:
    """Uma destas palavras logo antes (cada uma tem largura fixa, como o ``re`` pede)."""
    return f"(?:{'|'.join(rf'(?<=\b{termo} )' for termo in termos)})"


# A conta de onde o lucro sai ("da reserva de lucros"), e não aquela para onde vai: "crédito à reserva
# de lucros" e "destinação para lucros acumulados" o deixam na empresa
_LUCROS_E = [f"{lucros} {e}" for lucros in ("LUCROS", "ACUMULADOS") for e in ("E", "OU", "E/OU")]
_FONTE = rf"{_depois_de('DA')}CONTA|{_depois_de('D[AE]', 'DAS', 'DEMAIS', *_LUCROS_E)}RESERVAS?"
_NO_BALANCO = _depois_de(
    "EXISTENTE",
    "EXISTENTES",
    "CONSTANTES",
    "SALDO",
    "REGISTRAD[OA]S",
    "ACUMULAD[OA]S",
    "APURAD[OA]S",
)
_DE_QUEM_E = r" D[AEO]S? (?:RESERVAS?|LUCROS|CAPITAL|RESULTADOS?)\b"
_DEPOIS = um_de(
    acao=r"(?:[AO] )?(?:PAGAMENTO(?= (?:E |D[EO]|AOS|,))"
    r"|(?:DISTRIBUICAO|CREDITO|DECLARACAO)(?= (?:E |D[EO]|AOS|EM|,)))",
    proporcao=segmento(
        r"(?:DE FORMA |DE MODO )?(?:DES)?PROPORCIONA(?:L|IS|LMENTE)|NA (?:MESMA |EXATA )?PROPORCAO"
        r"|(?:CONFORME|SEGUNDO|DE ACORDO COM|(?:OBSERVAD|RESPEITAD)[OA]S?|INDEPENDENTEMENTE)"
        r"(?= (?:D?[AO]S? )?(?:SUA|RESPECTIVA|PARTICIPA|PROPORCAO|QUOTAS|COTAS)\w*)",
        "PARTICIPACAO PARTICIPACOES PROPORCAO QUOTAS COTAS ACOES CAPITAL SOCIAL SOCIETARIAS? SUAS? "
        f"RESPECTIV[OA]S? DETIDAS CADA UMA? {SOCIOS} {_EMPRESA}",
    ),
    tipo=r"(?:(?:TOTA|PARCIA|INTEGRA)(?:L|IS)|IMEDIATA"
    r"|(?:ANTECIPAD|INTERMEDIARI|EXTRAORDINARI|COMPLEMENTAR|ADICIONA|OBRIGATORI)(?:[AO]S?|L|IS|ES)?"
    r"|INTERCALAR(?:ES)?|EXIGIVE(?:L|IS)|A TITULO DE (?:ANTECIPACAO|ADIANTAMENTO)(?! D[EO]S? ))\b",
    dividendos=r"(?:PARA|COMO|COM) (?:O |A )?(?:(?:PAGAMENTO|DISTRIBUICAO) D[EO]S? |(?=DIVIDENDOS))"
    rf"{_LUCROS}",
    lucros=r"(?:(?:A TITULO D[EO](?! RESERVA)|A CONTA D[EOA]S?|CORRESPONDENTES? A) )?"
    rf"(?:(?:TOTALIDADE|PARTE|PARCELA|SALDO|ATUAL|{_FONTE}|DEMAIS|TODOS|RESULTADOS?"
    r"|DISTRIBUICAO"
    rf"|ANTECIPACAO|VALOR|MONTANTE|\d+(?:,\d+)? ?%{POR_EXTENSO}?|[AO]S?|D[EOA]S?|E) )*+{_LUCROS}",
    resultado=r"D[EO]S? RESULTADOS?\b(?: LIQUIDOS?\b)?",
    periodo=_PERIODO,
    parte=_PARTE,
    valor=rf"(?:(?:(?:N[OA]|PEL[OA]|D[OA]|EM|O|A) )?{_QUANTIA}(?: (?:TOTAL|GLOBAL|BRUTO))?(?: "
    r"DE)?:? "
    rf"|(?:D[EOA]S?|A|EM|NO) )?{REAIS}",
    de_cada=_DE_CADA,
    rateio=segmento(  # daqui em diante os valores são partes do total
        r"(?:CABENDO|SENDO|D[OA]S? QUA(?:L|IS)|A RAZAO DE|CORRESPONDENDO|EQUIVALENTES?"
        r"|(?:DIVIDID|RATEAD)[OA]S?)",
        r"AGORA CADA(?:\sUMA?)? METADE PARTES IGUAIS QUOTAS? COTAS? ACAO ACOES ORDINARIAS? "
        r"PROPORCAO "
        "PARTICIPACAO",
        r"(?:VALOR|MONTANTE) (?:CORRESPONDENTE|PROPORCIONAL)",
        r"SUAS?",
        REAIS,
        r"\d+(?:,\d+)? ?%",
        _CADA_UM,
        exige=True,
    ),
    quadro=r"(?:CONFORME|SEGUNDO|DE ACORDO COM) (?:[AO] )?(?:QUADRO|TABELA|PLANILHA|RELACAO"
    r"|CRONOGRAMA)"
    r"(?:(?> (?:ABAIXO|ANEX[OA]|EM ANEXO|A SEGUIR|SEGUINTE|DEMONSTRATIV[OA]|DE PAGAMENTOS?)\b)++"
    r"|(?=:))"
    rf"(?: ?: ?(?>(?:EM )?20\d\d ?[:\u2013-] ?{REAIS}[;,]?(?: E)? ?)++)?",
    pagamento=segmento(
        r"(?:(?:A|PARA) SER(?:EM)? |(?:(?:O|OS) QUA(?:L|IS)|QUE|CUJO VALOR) SERAO? |SENDO "
        rf"|PODENDO SER(?:EM)? )?{_PAGO}"
        r"|A SER(?:EM)? (?:FEIT|REALIZAD|EFETUAD)[OA]S?"
        r"|A PAGAR|PAGAVE(?:L|IS)|(?:COM |CUJO |COM O |O |PARA |PARA O )?PAGAMENTO(?: SERA| "
        r"OCORRERA)?|PODENDO O PAGAMENTO SER (?:FEITO|EFETUADO|REALIZADO)"
        r"|(?:[OA] )?(?:(?:DEFINICAO|FIXACAO) D[EO] )?(?:CRONOGRAMA|CALENDARIO)(?= DE PAGAMENTO)"
        rf"|EM (?:{QUANTOS} )?(?:PARCELAS?|PRESTACOES|VEZES)|EM (?:UMA? )?UNIC[OA] (?:PAGAMENTO"
        r"|PARCELA|VEZ)"
        r"|A VISTA(?! D[AEO])|DE FORMA PARCELADA|(?:PARCELAD[OA]S? )(?:O PAGAMENTO)?|MEDIANTE|POR "
        r"MEIO|VIA|(?:COM |NO )PRAZO|COM VENCIMENTO|A PARTIR|IMEDIATAMENTE|DE IMEDIATO|A PRIMEIRA",
        "PARCELAS? PRESTACOES VEZ VEZES PAGAMENTOS? UNIC[OA] PRIMEIR[OA] ULTIM[OA] DEMAIS IGUAIS "
        "SUCESSIVAS CONSECUTIVAS (?:MENSA|TRIMESTRA|SEMESTRA|ANUA)IS DIAS? MES MESES "
        "ANOS?(?:-CALENDARIO)? EXERCICIO "
        "UTIL UTEIS DATA PRAZO VENCIMENTO VENCIVEL INICIO FINAL FIM PARTIR IMEDIATO ENTRE "
        "CREDITO EMPREGO ENTREGA OCORRERA CORRENTES? BANCARI[OA]S? "
        "CREDITO DEPOSITO TRANSFERENCIA PIX TED CHEQUE DINHEIRO MOEDA NACIONAL A VISTA OU "
        f"{SOCIOS} {MESES}",
        REAIS,
        QUANTOS,
        DATA.pattern,
        _NUMERO,
        rf"(?:D[OA]S?|CADA) {SOCIOS}",
        rf"CONTAS?(?!{_DE_QUEM_E})",
        rf"CONFORME (?:A )?DISPONIBILIDADE (?:DE CAIXA|FINANCEIRA)(?: DA {_EMPRESA})?",
        liga=r"A|O|AS|OS|AOS?|EM|N[OA]S?|DE|DO|COM|POR|PARA|ATE|E(?! D[EO])",
    ),
    destinatario=segmento(
        rf"(?:AOS?|A|ENTRE|PARA|EM FAVOR D[EOA]S?)(?: OS| AS| O)?(?: CADA UMA? D[OA]S)?"
        rf"(?: TODOS OS| SEUS| ATUAIS| UNIC[OA])* {_CADA_UM}|EM SEU FAVOR",
        f"{SOCIOS} UNIC[OA] PESSOAS? FISICAS? {_EMPRESA} SIMPLES EMPRESARIA",
    ),
    conta=segmento(
        r"(?:(?:A SER(?:EM)?|(?:QUE|O QUAL|OS QUAIS) (?:SERAO?|PODERAO? SER)) )?(?:DEBITAD|IMPUTAD)"
        r"[OA]S?|A CONTA|A DEBITO|MEDIANTE (?:DEBITO|UTILIZACAO)|CONSIDERANDO"
        rf"|{_NO_BALANCO}N[AO](?= (?:CONTA|RESERVA|PATRIMONIO)\b)"
        r"|(?:COM A )?(?:CONSEQUENTE )?BAIXA",
        "CONTAS? LUCROS ACUMULADOS RESERVAS? EXERCICIO SOCIAL PATRIMONIO LIQUIDO SALDO DIVIDENDO "
        f"OBRIGATORIO {_EMPRESA}",
        "LUCROS A (?:PAGAR|DISTRIBUIR)",
        exige=True,
    ),
    passivo=r"(?:(?:A SER(?:EM)?|QUE SERAO?) )?(?:LEVAD|CONTABILIZAD|REGISTRAD|CREDITAD)[OA]S? (?:A|N[AO]"
    r"|EM) (?:CONTA D[EO]S? )?(?:LUCROS|DIVIDENDOS) A (?:PAGAR|DISTRIBUIR)\b",
    obrigacao=segmento(
        r"CONSTITUINDO(?:-SE)?|CONFIGURANDO(?:-SE)?",
        f"DATA DESTA NESTA OBRIGACAO EXIGIVEL PASSIVO CREDITO {SOCIOS} {_EMPRESA}",
        exige=True,
    ),
    imposto=segmento(
        r"(?:PARCELADO )?O IMPOSTO|ISENT[OA]S?|(?:SEM|COM|SUJEIT[OA]S? A) (?:RETENCAO|INCIDENCIA"
        r"|TRIBUTACAO)",
        "IMPOSTO RENDA FONTE RETENCAO INCIDENCIA TRIBUTACAO",
    ),
    compensadas=rf"(?:COMPENSAD|DEDUZID)AS AS (?:PARCELAS|ANTECIPACOES)(?: (?:DE|EM) {ANO})?",
    restante=segmento(
        r"(?:MANTENDO|PERMANECENDO|FICANDO)(?:-SE)? O (?:SALDO|RESTANTE|REMANESCENTE)",
        f"RESTANTE REMANESCENTE RESERVAS? DISPOSICAO ASSEMBLEIA LUCROS ACUMULADOS CONTA {SOCIOS} "
        f"{_EMPRESA}",
        exige=True,
    ),
    finalidade=segmento(
        r"COM (?:VISTAS|O (?:OBJETIVO|FIM|INTUITO))|VISANDO|A FIM|PARA (?:FINS|GARANTIR|ASSEGURAR"
        r"|PRESERVAR|MANTER|ATENDIMENTO|ATENDER)",
        "GARANTIR ASSEGURAR PRESERVAR MANTER ATENDER MANUTENCAO ISENCAO TRIBUTARIA FISCAL "
        "APLICAVEL BENEFICIARIOS TRIBUTACAO IMPOSTO RENDA BENEFICIO LEI LEGISLACAO",
        r"N[.O°]*",
        _NUMERO,
        exige=True,
    ),
    autorizada=segmento(
        rf"(?:FICANDO (?:DESDE JA )?(?:[AO]S? )?{_ADMINISTRACAO} (?:DESDE JA )?AUTORIZAD[OA]S? A"
        rf"|AUTORIZA(?:RAM|NDO|M)? (?:[AO]S? )?{_ADMINISTRACAO} A)",
        "PRATICAR TOMAR REALIZAR EFETUAR TODOS TODAS ATOS PROVIDENCIAS NECESSARI[OA]S PAGAMENTO "
        "EFETIVACAO DISTRIBUICAO",
        exige=True,
    ),
    outros=_OUTROS_ITENS,
    lei=_LEI,
    base=_BASE,
    modo=_MODO,
    agora=r"NEST[AE] (?:DATA|ATO)\b",
    empresa=rf"(?:D|N|PEL)[AO] {_EMPRESA}\b",
    termos=rf"NOS SEGUINTES TERMOS\b(?: ?: {ITEM}(?= (?:A )?(?:DISTRIBUICAO|PAGAMENTO)\b))?",
    passiva=rf"(?:FOI|FORAM|FICAM?|FICOU|RESTOU)(?: (?:{_MODO}))? (?:APROV|AUTORIZ)AD[OA]S?\b",
    negada=rf"(?:{_NAO} (?:FOI|FORAM|FICAM?|FICOU|RESTOU|ESTA) (?:APROV|AUTORIZ)AD[OA]S?"
    r"|(?:FOI|FORAM|FICAM?|FICOU|RESTOU) (?:(?:REJEIT|REPROV|CANCEL|REVOG|ADI)AD|SUSPENS)[OA]S?)\b",
    pessoa=rf"(?:(?:AO?|PARA|E) )?{_PESSOA}",
    # daqui em diante a leitura segue, mas a distribuição não é certa
    limite=r"EVENTUAL\b|ATE O LIMITE D[OA]S? (?:SALDO|LUCROS|RESERVAS?)\b(?> (?:EFETIVAMENTE"
    r"|DISPONIVE(?:L|IS)|APURAD[OA]S?|EXISTENTES?|N[AO]|D[EO]S?|CONTABILIDADE|LUCROS"
    r"|ACUMULADOS)\b)*+"
    r"|\(?SALVO DISPOSICAO CONTRATUAL (?:DIVERSA|EM CONTRARIO)(?: OU ATA DELIBERANDO "
    r"DESPROPORCIONALIDADE(?: D[EA] DISTRIBUICAO)?)?(?:\)|(?!\w))",
    solto=r"\([^()]*\)|\*+",
)


@dataclass(frozen=True)
class Distribuicao:
    """Uma distribuição de lucros citada na ata, lida até o fim da frase."""

    inicio: int
    fim: int
    parou: int
    lidos: tuple[re.Match[str], ...]
    infinitivo: bool
    resto: str  # o que não se entendeu dela

    def segmentos(self, *tipos: str) -> list[re.Match[str]]:
        return [m for m in self.lidos if m.lastgroup in tipos]

    @property
    def de_lucros(self) -> bool:
        return bool(self.segmentos("lucros", "dividendos"))

    @property
    def entendida(self) -> bool:
        return not self.resto.strip() and not self.segmentos("limite")

    @property
    def sem_palavra_solta(self) -> bool:
        """Entendida, mesmo com um limite. "Lucros de 2022 da controlada" são de outra empresa."""
        return not re.search(r"\w", self.resto)


_ACAO = re.compile(
    r"\b(?:DISTRIBUI(?:CAO|(?P<r1>R))|PAGA(?:MENTO|(?P<r2>R))|CREDITO|DECLARA(?:CAO|(?P<r3>R))"
    r"|ANTECIPACAO|(?P<destina>DESTINA(?:CAO|(?P<r4>R))))\b"
)

_LIGA_O_NOME = r"(?:E|OS?|AS?|SR|SRA|SRS|SENHORE?S?|SENHORAS?|SOCI[OA]S?|ACIONISTAS?)\.?"
_DE_NOME = r"(?!(?:NAO|POR|COM|SEM|PARA|QUE|SE|EM|N[OA]S?|AOS?|PEL[OA]S?|FO(?:I|RAM))\b)[A-Z]{2,}"
_PELO_NOME = rf"{_DE_NOME}(?: (?:(?:D[AEO]S?|E) )?{_DE_NOME}){{1,6}}"
_QUALIFICADA = re.compile(  # "Fulano Sintético, brasileiro, ...", "e Beltrana Exemplo (CPF ...)"
    rf"(?:^|[:,;.(\u2013-]|\b{_LIGA_O_NOME}) (?:{_LIGA_O_NOME} )*"
    rf"({_PELO_NOME})(?=(?:,| -| \u2013)? \(?(?:INSCRIT[OA] NO )?CPF"
    r"|(?:,| -| \u2013) (?:BRASILEIR|PORTADOR|CASAD|SOLTEIR|DIVORCIAD|VIUV|EMPRESARI|NACIONALIDADE"
    r"|RESIDE))"
    rf"|\bUNIC[OA](?: {SOCIO})?,? ({_PELO_NOME})(?=, (?:TITULAR|DETENTOR)A?\b)"
)


def sem_pessoas(t: str) -> str:
    """O texto com um sinal no lugar das pessoas que ele qualifica: na frase da decisão, um nome não
    muda nada, mas uma sequência de palavras desconhecidas ("mediante aval do banco"), sim."""
    nomes = sorted({m[1] or m[2] for m in _QUALIFICADA.finditer(t)}, key=len, reverse=True)
    padrao = rf"\b(?:{'|'.join(map(re.escape, nomes))})\b"
    return re.sub(padrao, lambda m: PESSOA * len(m[0]), t) if nomes else t


_A_ALGUEM = re.compile(rf"\b(?:DIVIDENDOS|{SOCIOS}|DISTRIBUI|PAG)")
_CREDITO = re.compile(r"\b(?:CREDIT|DEPOSIT|TRANSFER)")
_COM_DESTINO = re.compile(rf"\bCONTAS?\b|\b{SOCIOS}\b")


def _na_propria_conta(acao: str, lidos: Sequence[re.Match[str]]) -> bool:
    """ "Creditados à conta de reserva de lucros": o lucro fica na empresa. Sem o crédito, ou com ele
    na conta dos sócios, essa é a conta de onde o lucro sai."""
    creditado = acao == "CREDITO"
    for m in lidos:
        if (
            creditado
            and m[0].startswith("A CONTA")
            and not m[0].endswith((" PAGAR", " DISTRIBUIR"))
        ):
            return True
        if m.lastgroup in ("pagamento", "destinatario"):
            creditado = bool(_CREDITO.search(m[0])) and not _COM_DESTINO.search(m[0])
    return False


def distribuicoes(t: Texto) -> list[Distribuicao]:
    """As de lucros, e as que só dizem o valor ("a distribuição de R$ X"), que são de lucros se o
    título ou a pauta é."""
    achadas: list[Distribuicao] = []
    for m in _ACAO.finditer(t):
        if achadas and m.start() < achadas[-1].parou:
            continue  # "a distribuição e o pagamento de dividendos"
        fim = t.fim(m.start())
        fim = min(fim, t.corpo) if m.start() < t.corpo else fim  # o título não tem ponto final
        lidos, parou = segmentos(t, m.end(), fim, _DEPOIS)
        if m[0].startswith(("CREDITO", "DECLARA")) and not any(
            _A_ALGUEM.search(x[0]) for x in lidos
        ):
            continue  # "o crédito dos lucros de 2025": aos sócios ou à reserva?
        na_propria_conta = _na_propria_conta(m[0], lidos)
        soltos = [x[0] for x in lidos if x.lastgroup == "solto" or na_propria_conta]
        resto = " ".join([*soltos, t[parou:fim]])
        d = Distribuicao(m.start(), fim, parou, tuple(lidos), m[0].endswith("R"), resto)
        dela = (
            d.segmentos("dividendos") if m["destina"] else d.segmentos("lucros", "valor", "parte")
        )
        if dela or (m[0].startswith("DISTRIBUI") and re.search(_LUCROS, resto)):
            achadas.append(d)
    return achadas


# ------------------------------------------------------------------ a decisão

# "ressalva": desta ata, mas com algo que limita a distribuição ou que não se entendeu dela
Decisao = Literal["aprova", "ressalva", "recusa", "incerta"]
_ATE_O_VERBO = 1500  # numa lista, o verbo pode ficar vários itens antes
_ITEM_DA_LISTA = re.compile(rf"(?:(?<=[:;.,] )|(?<= E )){ITEM}")
_ABRE_LISTA = re.compile(rf":(?= {ITEM})")
_NEGA_ANTES = re.compile(rf"\b{_NAO}[^.,;:]{{0,60}}$")
_INFINITIVO = re.compile(r"\b(?:APROVAR|AUTORIZAR|DELIBERAR)\b")


def _desta(reuniao: Valor | None, lidos: Sequence[re.Match[str]]) -> bool:
    """ "Em 10/12/2024 foi aprovada a distribuição ..." é de outra reunião."""
    return all(
        data(quando) == reuniao
        for m in lidos
        if m.lastgroup in ("quando", "dados")
        for quando in DATA.finditer(m[0])
    )


_COORDENA = re.compile(r",|\b(?:E|INCLUSIVE)\b")


def _e_o_objeto(t: Texto, verbo: re.Match[str], lidos: Sequence[re.Match[str]]) -> bool:
    """O verbo decide a distribuição, e não outro objeto que a cita: "aprovado o relatório de
    distribuição", "o aumento foi aprovado pela distribuição". Depois de outro objeto, ela é o
    seguinte: "as contas e a distribuição", "a) as contas; b) a distribuição"."""
    outro: int | None = None  # onde ele acaba
    antes: str | None = None  # o pedaço anterior, sem o que só diz como ou quando
    pela = verbo[0].startswith(("DECID", "DELIBER", "RESOLV"))  # "decidiram pela distribuição"
    for m in lidos:
        tipo, de, por = m.lastgroup, m[0].startswith("D"), m[0].startswith(("PEL", "POR ", "EM "))
        if tipo in ("outros", "destinacao") or m[0].startswith("ART"):  # "o artigo 5º"
            outro = m.end()
        elif tipo == "item" or (antes == "item" and tipo in ("infinitivo", "proposta") and not por):
            outro = None  # "Art. 1º Aprovar a distribuição": era o número do item
        elif tipo in ("artigo", "proposta"):
            if (de and antes != "proposta") or (por and not pela):
                outro = m.end()
            elif outro and not (de or por) and _COORDENA.search(t, outro, m.start()):
                outro = None
        pela = pela and tipo not in ("infinitivo", "itens")
        antes = antes if tipo in ("modo", "quando") else tipo
    return outro is None


def _caminho(t: Texto, verbo: re.Match[str], fim: int) -> list[re.Match[str]] | None:
    """Do verbo à distribuição, se tudo no meio foi entendido e é ela que ele decide. Se o verbo abre
    uma lista ("deliberaram: (a) eleger ...; (b) distribuir lucros"), até o primeiro item e desde o
    último."""
    inicio = verbo.end()
    itens = [*_ITEM_DA_LISTA.finditer(t, inicio, fim)]
    direto = t[inicio : itens[0].start() if itens else fim].rstrip(" E,")
    if ";" in direto or (itens and direto.endswith(".")):
        return None  # "aprovadas as contas; 2. a distribuição ...": o verbo é do item anterior
    lidos, chegou = segmentos(t, inicio, fim, _CAMINHO)
    ate_ela = lidos
    if chegou < fim and itens and chegou >= itens[0].end():
        lidos = [m for m in lidos if m.end() <= itens[0].end()]
        if {"outros", "destinacao"} & {m.lastgroup for m in lidos} or _ABRE_LISTA.search(
            t, itens[0].end(), fim
        ):
            return None  # "aprovada a alteração do contrato: a) ...; b) distribuir lucros"
        ate_ela, chegou = segmentos(t, itens[-1].end(), fim, _CAMINHO)
        lidos += ate_ela
    return lidos if chegou == fim and _e_o_objeto(t, verbo, ate_ela) else None


def decisao(t: Texto, d: Distribuicao, reuniao: Valor | None) -> Decisao | None:
    """O que se decidiu desta distribuição. ``None`` se nenhuma decisão se liga a ela."""
    verbos = [*_VERBO.finditer(t, max(0, d.inicio - _ATE_O_VERBO), d.inicio)]
    ligados = ((v, c) for v in reversed(verbos) if (c := _caminho(t, v, d.inicio)) is not None)
    v, caminho = next(ligados, (None, []))
    if v is None:
        return _sem_verbo(t, d, reuniao)
    tipos = [m.lastgroup for m in caminho]
    antes = t[t.comeco(v.start()) : v.start()]
    if v["rotulo"] and not (d.infinitivo or "infinitivo" in tipos):
        return None  # "Deliberações: 1) Distribuição de lucros": o item, e não a decisão
    if _HIPOTESE.search(antes):
        return None
    inicio, chegou = segmentos(t, t.comeco(v.start()), v.start(), _PREFIXO)
    entendido = chegou == v.start()
    do_inicio = {m.lastgroup for m in inicio}
    if v["presente"] and not entendido:
        # "Cláusula 11. Ao fim de cada exercício, os sócios aprovam ..."
        return "incerta" if {"titulo", "sobre"} & do_inicio else None
    nega = {"nao", "recusa"} & {*tipos, *do_inicio}
    if nega or v["recusa"] or d.segmentos("negada") or _NEGA_ANTES.search(antes):
        return "recusa"
    if not entendido or v["ratifica"] or not _desta(reuniao, [*inicio, *caminho]):
        return "incerta"
    return "aprova" if d.entendida else "ressalva"


def _sem_verbo(t: Texto, d: Distribuicao, reuniao: Valor | None) -> Decisao | None:
    """A voz passiva ("a distribuição de lucros foi aprovada") e a recusa sem verbo de decisão ("não
    foi possível aprovar a distribuição")."""
    comeco = t.comeco(d.inicio)
    infinitivos = [*_INFINITIVO.finditer(t, comeco, d.inicio)]
    if infinitivos and _NEGA_ANTES.search(t[comeco : infinitivos[-1].start()]):
        return "recusa" if _caminho(t, infinitivos[-1], d.inicio) is not None else None
    if not d.segmentos("passiva", "negada"):
        return None
    inicio, chegou = segmentos(t, comeco, d.inicio, _DA_PASSIVA)
    if chegou != d.inicio:
        return None  # "o relatório referente à distribuição de lucros foi aprovado"
    if d.segmentos("negada") or any(m.lastgroup == "nao" for m in inicio):
        return "recusa"
    if not _desta(reuniao, inicio):
        return "incerta"
    return "aprova" if d.entendida else "ressalva"


_DA_PASSIVA = re.compile(
    rf"{_PREFIXO.pattern}|(?P<proposta>(?:A )?PROPOSTA D[AE]\b)|(?P<artigo>[AO]\b)"
)
_PAUTA = re.compile(
    r"\b(?:ORDEM DO DIA|PAUTA|(?:ASSUNTOS?|OBJETO|FINALIDADE) ?:|DELIBERAC(?:AO|OES)\b[^.;:]{0,40}:"
    r"|REUNI(?:RAM|U)\b[^.]*? (?:PARA|A FIM DE))(?!\w)"
)
_SEPARA_ITENS = re.compile(rf";|(?<= ){ITEM}")


def em_pauta(t: Texto, d: Distribuicao) -> bool:
    """A distribuição é o assunto do título ou de um item da pauta."""
    if d.inicio < t.corpo:
        return True
    pautas = [*_PAUTA.finditer(t, max(t.corpo, t.comeco(d.inicio) - 200), d.inicio)]
    if not pautas or t.comeco(d.inicio) > pautas[-1].end() + 600:
        return False
    inicio = pautas[-1].end()
    itens = [inicio, *(m.end() for m in _SEPARA_ITENS.finditer(t, inicio, d.inicio))]

    def entendido(ate: int) -> bool:
        do_item = max(i for i in itens if i <= ate)
        return segmentos(t, do_item, ate, _ATE_O_ITEM)[1] == ate

    # e não é a lista de outra coisa: "alteração do contrato, pela qual o administrador pode: a) ..."
    listas = [m.start() for m in _ABRE_LISTA.finditer(t, inicio, d.inicio)]
    return all(map(entendido, [*listas, d.inicio]))


# ------------------------------------------------------------------ as outras frases

_RECUSA = (
    r"(?:(?:REJEIT|REPROV|POSTERG|DESAPROV)(?:AD[OA]S?|OU|ARAM|AR|ACAO)"
    r"|ADI(?:AD[OA]S?|OU|ARAM|AR|AMENTO)|RETIRAD[OA]S? DE PAUTA)"
)
_DESFEITA = (
    r"(?:(?:CANCEL|REVOG|ANUL)(?:AD[OA]S?|OU|ARAM|AR|AMENTO|ACAO)|SEM EFEITO"
    r"|SUSPEN(?:S[OA]S?|SAO|DER|DEU|DERAM))"
)
_DOS_LUCROS = r"\b(?:DISTRIBUI(?:CAO|R)|LUCROS|DIVIDENDOS)\b"
_DA_DECISAO = r"(?:DELIBERAC(?:AO|OES)|DECIS(?:AO|OES)|APROVAC(?:AO|OES))\b"
_NEGADA = (
    rf"(?:NAO|NUNCA|JAMAIS|TAMPOUCO|SEQUER|NINGUEM|NENHUMA?(?: D[OA]S)? {SOCIOS}) (?:SE )?"
    r"(?:(?:FOI|FORAM|FICA|FICOU|SER|SERA|SERAO|SEJA|FOSSE) )?(?:APROV|REALIZ|AUTORIZ"
    r"|EFETU|PROMOV|PROCED|FAZER|PAGAR)\w*"
)
RECUSADA = re.compile(
    rf"\b(?:{_RECUSA}|{_NEGADA})\b{NA_FRASE}{{0,80}}?{_DOS_LUCROS}"
    rf"|{_DOS_LUCROS}{NA_FRASE}{{0,80}}?\b(?:{_RECUSA}|{_NEGADA})\b(?! [AO]S? (?!D[EO]S? ))"
    # "cancelada a distribuição", mas não "suspensa a reunião" nem "revogadas as disposições"
    rf"|\b{_DESFEITA}\b(?:,[^,;]{{0,40}},)?(?: D?[AO]S?)? {_DOS_LUCROS}"
    rf"|{_DOS_LUCROS}{NA_FRASE}{{0,80}}? (?:FICAM?|FICOU|FOI|FORAM) {_DESFEITA}\b(?! [AO]S? )"
    r"|\bNAO (?:HAVERA |HOUVE )?(?:A )?DISTRIBUI(?:CAO|R)\b"
    rf"|\bDESIST(?:IU|IRAM|IR|ENCIA)\b{NA_FRASE}{{0,80}}?\bDISTRIBUI"
    # "a deliberação acima fica sem efeito", mas não "revogadas as deliberações em contrário"
    rf"|\b{_DESFEITA}(?: D?[AO]S?)? {_DA_DECISAO}(?! (?:EM CONTRARIO|ANTERIOR))"
    rf"|\b{_DA_DECISAO}[^.;:]{{0,60}}? (?:FICAM?|FICOU|FOI|FORAM) {_DESFEITA}\b(?! [AO]S? )"
)
_DEPENDE = (
    r"\b(?:AD REFERENDUM|CONDICIONAD|SOB CONDICAO|SUBORDINAD|PENDENTE|PROVISORI|EFICACIA"
    r"|DEPENDE(?:M|RA|NDO|NTE D[EAO])?\b|PRELIMINAR\b|(?:COM|PRODUZ\w+|SURTI\w+) EFEITOS?\b)"
    r"|\bSUJEIT[OA]S? (?!A[OS]? (?:RETENC|TRIBUT|INCIDENC|IMPOST|IR\b|AJUSTE))"
)
_SE = re.compile(
    r"(?<![-\w])(?<!QUE )(?<!NAO )(?<!ORA )(?<!COMO )SE\b|\b(?:CASO|DESDE QUE|CONTANTO|SALVO|EXCETO"
    r"|A MENOS QUE|QUANDO|ENQUANTO)\b(?![^.;,]{0,30}\b(?:EM CONTRARIO|DIVERS[OA])\b)"
)
_E_O_PAGAMENTO = re.compile(  # quem depende: "o pagamento será feito quando houver caixa"
    r"[^A-Z]*(?:[A-Z]{1,3}[.)] ?)?(?:OS?|AS?) (?:PAGAMENTOS?|PARCELAS?|VALORES)\b"
)
_OUTRO_ATO = re.compile(  # de que depende: "se o conselho aprovar"
    r"\b(?:APROV|CONFIRM|RATIFI|AUTORIZ|ANU[EI]|DECI[DS]|DELIBER|HOMOLOG|CONSELHO|ASSEMBLEIA"
    r"|REUNIAO|BANCO|CREDOR|DISTRIBUI)"
)
_A_MATERIA = re.compile(  # o que foi aprovado
    r"\b(?:DISTRIBUICAO|LUCROS|DIVIDENDOS|VALIDADE|(?:PAGAMENTO|PROPOSTA|MATERIA|VOTACAO"
    r"|DELIBERACAO|DECISAO|APROVACAO)\b(?! D[EAO]S? (?!DISTRIB|LUCR|DIVID|PAGAM)))"
)
_EM_DUVIDA = re.compile(  # "... fica sujeita à confirmação do conselho", "... foi cancelada"
    rf"{_DEPENDE}|\b(?:{_RECUSA}|{_DESFEITA}|(?:DES|RE)CONSIDER|RETIRAD|VOLT(?:OU|ARAM) ATRAS"
    r"|(?:NAO|SO|SOMENTE|APENAS) (?:TERA|TEM|PRODUZ|SURT|VALE|OCORRER)|NAO HA |SUBMETID|IMPUGN"
    r"|VEDAD|REVER\b|(?:MANTER|RETER|RETENCAO D)[EO]?S? (?:OS )?LUCROS)"
)


# "nada será pago antes da auditoria"
_NADA = re.compile(r"\bNADA (?:SERA|SEJA|FOI|FICA|SE|DEVE)\b")


def _condiciona(frase: str) -> bool:
    """ "O pagamento será feito se houver caixa" não põe a aprovação em dúvida; "se o conselho
    aprovar", sim."""
    do_pagamento = _E_O_PAGAMENTO.match(frase)
    return any(not do_pagamento or _OUTRO_ATO.search(frase, m.end()) for m in _SE.finditer(frase))


def posta_em_duvida(t: Texto, inicio: int, fim: int) -> bool:
    """Uma frase depois da aprovação a condiciona ou a desfaz."""
    return any(
        (_A_MATERIA.search(f) and (_EM_DUVIDA.search(f) or _condiciona(f)))
        or (_E_O_PAGAMENTO.match(f) and _condiciona(f))
        or _NADA.search(f)
        for f in t.frases(inicio, fim)
    )
