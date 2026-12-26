"""O que a ata decide sobre distribuir lucros (#222): se é o assunto dela, e se foi aprovado.

- **Assunto:** distribuir lucros é o objeto do título, de um item da pauta ou da decisão, e não
  algo que outro assunto cita ("o relatório sobre a ...") nem o que o contrato consolidado permite.
- **Aprovação:** uma decisão ligada à distribuição, desta reunião, em que tudo o que vem depois está
  no vocabulário do pagamento ou só explica ("conforme reconhecidos na contabilidade"). Uma palavra
  de fora ("observada a existência de caixa") pode ser uma condição, e a ata vai para revisão. As
  frases seguintes não podem recusar, desfazer nem condicionar o que foi aprovado; aí a busca é por
  palavras, e a contradição dita de outro modo passa.
"""

from __future__ import annotations

import re
from typing import Literal

from irpf_ai.agents.extrator import ata_abertura
from irpf_ai.agents.extrator.ata_abertura import (
    DATA,
    MESES,
    NA_FRASE,
    NO_TITULO,
    OUTRO_FATO,
    PONTO_FINAL,
    SOCIOS,
    Texto,
    conjunto,
    palavras,
)
from irpf_ai.agents.extrator.leitura import DINHEIRO
from irpf_ai.agents.extrator.modelos import Valor

Distribuicao = re.Match[str]  # onde o texto fala em distribuir lucros

# ------------------------------------------------------------------ vocabulário
#
# O que pode estar entre a evidência e o que ela diz. Com outra palavra no meio, não se sabe.

LIGACAO = conjunto(f"A O AS OS AO AOS E DE DO DA DOS DAS EM NO NA NOS NAS ATE ENTRE {MESES}")
APURADOS = conjunto(
    "APURADO APURADOS ACUMULADO ACUMULADOS AUFERIDO AUFERIDOS OBTIDO OBTIDOS GERADO GERADOS "
    "RELATIVO RELATIVOS REFERENTE REFERENTES CORRESPONDENTE CORRESPONDENTES EXISTENTE EXISTENTES "
    "LEVANTADO LEVANTADOS LEVANTADAS ENCERRADO ENCERRADOS FINDO FINDOS"
)
EXERCICIO = conjunto(
    "EXERCICIO EXERCICIOS ANO ANOS CALENDARIO SOCIAL SOCIAIS PERIODO PERIODOS SEMESTRE TRIMESTRE "
    "BALANCO BALANCETE DEMONSTRACOES FINANCEIRAS CONTABEIS"
)
ORDINAL = conjunto("PRIMEIRO SEGUNDO TERCEIRO QUARTO MES DIA")
ATE_O_ANO = (LIGACAO | APURADOS | EXERCICIO | ORDINAL) | conjunto(
    "LIQUIDO LIQUIDOS CONFORME COM BASE PATRIMONIAL INTERMEDIARIO ESPECIAL CONTABIL ANTERIOR "
    "ANTERIORES REMANESCENTES CONSTANTE CONSTANTES SOCIEDADE EMPRESA COMPANHIA SOCIOS ACIONISTAS "
    "QUOTISTAS COTISTAS VALOR MONTANTE TOTAL PELA PELO PELAS CURSO SALDO FISCAL OPERACOES "
    "OPERACIONAIS COMPREENDIDO ANUAL ADICIONAIS EVIDENCIADO EVIDENCIADOS"
)
DO_VALOR = ATE_O_ANO | conjunto(
    "DISTRIBUICAO DISTRIBUIR DESTINACAO DECLARACAO DECLARAR PAGAMENTO PAGAR CREDITO ANTECIPACAO "
    "LUCRO LUCROS DIVIDENDOS RESULTADO RESULTADOS RESERVA RESERVAS INTERMEDIARIOS INTERCALARES "
    "PROPORCIONAL DESPROPORCIONAL ANTECIPADA INTERMEDIARIA INTERCALAR PARCIAL INTEGRAL IMEDIATA "
    "TOTALIDADE GLOBAL BRUTO QUANTIA IMPORTANCIA TERMOS LEI TITULO CONTA PARA PROPORCAO QUOTAS "
    "PARTICIPACAO PARTICIPACOES CAPITAL CADA UM SUAS"
)
DO_PAGAMENTO = DO_VALOR | conjunto(
    # em quantas vezes, quando e como
    "PAGO PAGOS PAGA SER SEREM SERA SERAO OCORRERA CUJO MEDIANTE POR UMA UNICA UNICO DUAS TRES "
    "QUATRO PARCELA PARCELAS PARCELADO PARCELADA PRESTACOES VEZ VISTA PRAZO MENSAIS TRIMESTRAIS "
    "SEMESTRAIS ANUAIS IGUAIS SUCESSIVAS PRIMEIRA VENCIMENTO INICIO PARTIR CREDITADOS CORRENTE "
    "TRANSFERENCIA EXIGIVEIS FORMA CONTRATO CLAUSULA ARTIGO ART DESTA ATA "
    # a quem, e em que proporção
    "SOCIO SOCIA ACIONISTA QUOTISTA COTISTA TODOS PROPORCIONALMENTE CABENDO SENDO RAZAO "
    "EQUIVALENTES ACAO ACOES QUOTA COTA"
)
_DA_APROVACAO = DO_PAGAMENTO | conjunto(
    "QUE QUAL QUAIS CUJA SUA SEU AINDA TAMBEM ORA NESTA ATUAL ACORDO PODENDO INDEPENDENTEMENTE "
    "FEITO FEITA FEITOS MANTENDO PERMANECENDO DISPOSTO OBSERVADA OBSERVADO RESPEITADA RESPEITADO "
    # quem aprova
    "UNANIMIDADE MAIORIA VOTOS PRESENTES SOCIAS ABSTENCAO LEGALMENTE IMPEDIDOS EMPRESARIA "
    # quando, em que valor e a quem se paga
    "PRESENTE DATA CINCO SEIS SETE OITO NOVE DEZ ONZE DOZE DIAS MESES UTIL UTEIS ULTIMO FINAL "
    "MAXIMO IMEDIATO IMEDIATAMENTE OCORRER PAGAS PAGAVEL PAGAVEIS EFETUADO EFETUADA EFETUADOS "
    "REALIZADO REALIZADA DISTRIBUIDO DISTRIBUIDOS QUITADOS R MIL MILHAO MILHOES REAIS RESTANTE "
    "REMANESCENTE PROPORCIONAIS DESPROPORCIONALMENTE RESPECTIVA RESPECTIVAS SOCIETARIA SOCIETARIAS "
    "FAVOR QUADRO TABELA ANEXO ANEXA ABAIXO ACIMA SEGUIR "
    # por que meio, e de que conta sai
    "CREDITADO CREDITADA CREDITADAS MEIO DEPOSITO PIX TED CHEQUE BANCARIA BANCARIAS BANCARIO "
    "CONTAS MOEDA NACIONAL DINHEIRO CAIXA DISPONIBILIDADE DISPONIVEL DISPONIVEIS REGISTRADO "
    "REGISTRADOS CONTABILIZADOS DEBITO DEBITADOS IMPUTADO IMPUTADOS PATRIMONIO SALDO CONSEQUENTE "
    "BAIXA CONSTITUINDO OBRIGACAO EXIGIVEL "
    # o imposto e a lei
    "ISENTO ISENTOS IMPOSTO RENDA IR RETENCAO FONTE SUJEITO SUJEITOS INCIDENCIA TRIBUTACAO "
    "LEGISLACAO VIGENTE APLICAVEL AUTORIZA CODIGO CIVIL ESTATUTO"
)

REAIS = re.compile(rf"R\$ ?({DINHEIRO})(?!\d| MIL)(?: ?\([^)]*\))?")  # e não "R$ 1,50 milhão"
ENTRE = re.compile(
    rf"{REAIS.pattern}|\bNAO DISTRIBUIDOS?\b|\bPEL[AO] (?:SOCIEDADE|EMPRESA|COMPANHIA)\b"
    r"|\bAPOS O (?:ENCERRAMENTO|FECHAMENTO|LEVANTAMENTO)(?: DEFINITIVO)?"
    r"(?= D[AO]S? (?:BALANC|DEMONST))"  # "após o encerramento do exercício de 2025" já é outro ano
)  # não separa os lucros do ano
REPARTE = re.compile(  # daqui em diante os valores são partes do total
    r"\b(?:(?:DIVIDID|RATEAD)[OA]S?|CRONOGRAMA|(?:CABENDO|SENDO|D[OA]S? QUA(?:L|IS)|RAZAO DE"
    r"|CORRESPONDENDO|EQUIVALENTES?)(?=[^.;]{0,60}(?:R\$|\d ?%|\bCADA\b|\bMETADE\b)))"
    rf"|R\$ ?{DINHEIRO}(?: ?\([^)]*\))? (?:AO?|PARA) (?!TITULO|CONTA|SER|DEBITO|CREDITO|PAGA)"
)


def sem_extenso(trecho: str) -> str:
    return re.sub(r"\([^)]*\)", " ", REAIS.sub(" ", trecho))


# ------------------------------------------------------------------ assunto

_LUCROS = r"(?:LUCROS?|DIVIDENDOS)\b(?: (?:E|OU|E/OU) (?:LUCROS|DIVIDENDOS)\b)?"
_ATE_OS_LUCROS = DO_VALOR - {"LUCRO", "LUCROS", "DIVIDENDOS"} | conjunto(
    "PARTE PARCELA MENSAL EXTRAORDINARIA COMPLEMENTAR ADICIONAL EVENTUAL PROPORCIONALMENTE "
    "RESPECTIVAS DATA TODO TODOS DEMAIS OUTROS REFERIDOS TAIS"
)
# Cada pedaço é indivisível (``(?>``): "R$ 1,00" lido de mais de um jeito dobraria o tempo a cada
# valor de uma lista.
_ENTRE_ELES = (
    r"(?>[ ,-]+(?:R\$ ?[^\s;]+|\([^()]*\)|[\d.,/]*\d[%O]?"
    rf"|(?:{'|'.join(sorted(_ATE_OS_LUCROS))})\b))"
)
_AO_SOCIO = (  # "à sócia Fulana Exemplo", até o valor da próxima
    r"(?>[ ,-]+(?:SOCI[OA]|ACIONISTA|QUOTISTA|COTISTA)\b"
    r"(?: (?!R\$|A TITULO|E (?:AO? )?(?:R\$|SOCI|ACION|QUOT|COT))[A-Z.]+){0,7})"
)
DISTRIBUICAO = re.compile(  # e não "distribuição de tarefas" nem "pagamento da remuneração"
    r"\b(?:DISTRIBUI(?:CAO|R)|PAGA(?:MENTO|R)|CREDITO|DECLARA(?:CAO|R)|ANTECIPACAO)\b"
    rf"{_ENTRE_ELES}{{0,30}}?[ ,]+(?<!\bPARTICIPACAO NOS ){_LUCROS}"
    # "distribuição de R$ X à sócia A e R$ Y à sócia B, a título de lucros"
    rf"|\b(?:DISTRIBUI(?:CAO|R)|PAGA(?:MENTO|R))\b(?:{_ENTRE_ELES}|{_AO_SOCIO}){{0,60}}?"
    rf"[ ,]+A TITULO DE (?:(?:DISTRIBUICAO|ANTECIPACAO) DE )?{_LUCROS}"
    rf"|\bDESTINA(?:CAO|R)\b{NA_FRASE}{{0,150}}?\b(?:PARA|COMO|COM) (?:(?:O |A )?(?:PAGAMENTO"
    r"|DISTRIBUICAO) D[EO]S? |OS )?DIVIDENDOS\b"
    # "aprovada a distribuição de R$ X": de lucros, se o título ou a pauta é
    r"|(?P<so_valor>\bDISTRIBUICAO D[EOA] (?:(?:VALOR|MONTANTE|IMPORTANCIA|QUANTIA)(?: TOTAL)? DE )?"
    r"R\$ ?[^\s;]*[^\s;.,](?: ?\([^)]*\))?+"
    r"(?! (?:D[EOA]S?|A TITULO|AOS? (?:EMPREGAD|FUNCIONARI|COLABORAD))))"
)
_VERBO = (
    r"(?:DELIBERA(?:R|CAO)|APROVA(?:R|CAO)|DISCUTIR|DISCUSSAO|VOTA(?:R|CAO)|EXAMINAR|EXAME"
    r"|APRECIA(?:R|CAO)|ANALIS(?:AR|E)|TRATAR|DECIDIR)"
)
_SOBRE_A_PROPOSTA = (  # "deliberar e votar sobre a proposta de"
    rf"(?:SOBRE |{_VERBO} (?:E {_VERBO} )?(?:(?:SOBRE|D[EAO]S?|ACERCA D[EAO]) )?)?"
    r"(?:[AO] )?(?:(?:PROPOSTA|AUTORIZACAO) (?:D[EA]|PARA) (?:[AO] )?)?"
)
_COMECA_O_ITEM = re.compile(rf"(?:^|[:;,)\u2013-]|\bE\b|\b[\dIVX]+\.) *{_SOBRE_A_PROPOSTA}$")
_NO_TITULO = re.compile(  # "ata de reunião de sócios da Lúmen Ltda. - distribuição de ..."
    rf"^{NA_FRASE}{{0,150}}?(?:[\u2013-] *|\bPARA ){_SOBRE_A_PROPOSTA}$"
)
_REUNIDOS_PARA = re.compile(rf"\bREUNI(?:RAM|U)\b.*\b(?:PARA|FIM DE) {_SOBRE_A_PROPOSTA}$")
_PAUTA = re.compile(
    r"\b(?:ORDEM DO DIA|PAUTA|(?:ASSUNTOS?|OBJETO|FINALIDADE) ?:|DELIBERAC(?:AO|OES)\b[^.;:]{0,40}:)"
)
_DO_CONTRATO = re.compile(r"\b(?:ALTER|CONSOLID|REDACAO|REFORMA|INCLUSAO|CLAUSULA)[^:;]*$")


def em_pauta(t: Texto, d: Distribuicao, titulo: int) -> bool:
    """A distribuição é o assunto do título ou de um item da pauta."""
    entre = t[titulo : min(d.start(), titulo + 400)]
    if d.start() - titulo < 400 and (
        NO_TITULO.issuperset(palavras(entre))
        or (_NO_TITULO.search(entre) and not ata_abertura.CORPO.search(entre))
    ):
        return True
    pautas = [*_PAUTA.finditer(t, max(titulo, d.start() - 600), d.start())]
    if pautas and not PONTO_FINAL.search(item := t[pautas[-1].end() : d.start()]):
        decidida = any(not v["infinitivo"] for v in _DECISAO.finditer(item))  # e não só pautada
        return bool(_COMECA_O_ITEM.search(item)) and not decidida and not _DO_CONTRATO.search(item)
    return bool(_REUNIDOS_PARA.search(t[max(titulo, t.comeco(d.start())) : d.start()]))


# ------------------------------------------------------------------ decisão

_RECUSA = (
    r"(?:(?:REJEIT|REPROV|POSTERG|DESAPROV)(?:AD[OA]S?|OU|ARAM|AR|ACAO)"
    r"|ADI(?:AD[OA]S?|OU|ARAM|AR|AMENTO)|RETIRAD[OA]S? DE PAUTA)"
)
_DESFEITA = (
    r"(?:(?:CANCEL|REVOG|ANUL)(?:AD[OA]S?|OU|ARAM|AR|AMENTO|ACAO)|SEM EFEITO"
    r"|SUSPEN(?:S[OA]S?|SAO|DER|DEU|DERAM))"
)
_DECISAO = re.compile(
    r"\b(?:(?P<infinitivo>APROVAR|AUTORIZAR|DELIBERAR(?= PEL[AO]\b))"
    r"|(?P<presente>(?:APROV|AUTORIZ|DELIBER)AM?|(?:DECID|RESOLV)EM?)"
    r"|(?:APROV|AUTORIZ|DELIBER)(?:AD[OA]S?|OU|ARAM)|(?:DECID|RESOLV)(?:ID[OA]S?|IU|EU|IRAM|ERAM)"
    rf"|(?P<sem_aprovar>{_RECUSA}|{_DESFEITA}|(?:RER)?RATIFIC(?:AD[OA]S?|OU|ARAM|AR)))\b"
)
_ORDENA = re.compile(  # o que dá força ao infinitivo: "resolvem: 1. Aprovar ...", e não a pauta
    r"\b(?:(?P<pauta>ORDEM DO DIA|PAUTA)|DELIBER(?:OU|ARAM|AM?)|DECID(?:IU|IRAM|EM?)"
    r"|RESOLV(?:EU|ERAM|EM?)|DELIBERAC(?:AO|OES)\b[^.;:]{0,40}:(?= ))(?!\w)"
)
_VERBO_FINITO = re.compile(  # o que governa o infinitivo: "recomendaram aprovar" não aprova
    r"\b(?!(?:ORDEM|TAMBEM|ITEM|ALEM|QUEM|ORIGEM|MARGEM|[A-Z]+AGEM|REPRESENTAM|DETEM|POSSUEM)\b)"
    r"[A-Z]{2,}(?:[AEI]RAM|[OEI]U|[AE]M)\b"
)
_PODERES = re.compile(r"\b(?:PODE|DEVE|CABE|COMPET|INCUMB|ATRIBUIC|OUTORG)")  # e não uma decisão
_SEM_RESSALVAS = re.compile(
    r"\bO QUANTO SEGUE\b|\bSEM (?:QUALQUER |QUAISQUER )?(?:RESSALVA|RESTRICAO|RESTRICOES|RESERVA|OPOSICAO)S?\b"
)
_NEGA = conjunto("NAO NEM NADA NUNCA JAMAIS TAMPOUCO SEQUER NINGUEM NENHUM NENHUMA")
_SUJEITO = conjunto(  # e o auxiliar, e o modo de votar: não mudam a decisão
    "A O AS OS DO DA DOS DAS E I II III IV V VI B C D FOI FORAM FICA FICAM FICOU FICARAM RESTOU "
    "SENDO POR DE COM "
    "UNANIMIDADE UNANIMEMENTE MAIORIA VOTO VOTOS TODOS PRESENTES SOCIO SOCIA SOCIOS SOCIAS UNICO "
    "UNICA ACIONISTAS QUOTISTAS COTISTAS ENTAO TAMBEM AINDA IGUALMENTE SEGUINTE SEGUINTES VOTACAO "
    "UNANIME INTEGRALMENTE EXPRESSAMENTE"
)
_NAO_DECIDE = conjunto(  # antes da decisão: ela é hipótese, ou é de outro ato
    "SE CASO QUANDO QUE SEJA SEJAM FOSSE FOSSEM SER SEREM SERA SERAO SERIA FOR FOREM PARA APOS JA VEZ "
    "PODERA PODERAO DEVERA DEVERAO CABERA CABE COMO CONFORME ANTERIOR ANTERIORMENTE ANTES CUJA CUJO"
)
_PREPOSICAO = re.compile(
    r"\b(?P<qual>SOBRE|D[EAO]S?|PARA|COM|PEL[AO]|N[AO]|AO|ACERCA D[EAO])(?: (?:A|O|AS|OS))? $"
)
_PROPOSTA = conjunto("PROPOSTA DESTINACAO ANTECIPACAO REALIZACAO EFETIVACAO APROVACAO PROCEDER")
_DA_PROPOSTA = conjunto(
    "A O AS E DE DA DO DOS EM ADMINISTRACAO DIRETORIA PRESIDENTE SOCIOS LUCRO LIQUIDO RESULTADO "
    "EXERCICIO SOCIAL ENCERRADO FINDO"
)
_ATE_A_DISTRIBUICAO = (  # o modo de votar, a base legal e outros itens da mesma lista
    _SUJEITO | _DA_PROPOSTA | _PROPOSTA
) | conjunto(
    "NOS NA NO PELA PELO PARA TOTALIDADE CAPITAL TERMOS FORMA ART ARTS ARTIGO ARTIGOS PARAGRAFO "
    "INCISO CLAUSULA CONTRATO ESTATUTO CODIGO CIVIL LEI N CONTAS BALANCO BALANCOS PATRIMONIAL "
    "DEMONSTRACOES FINANCEIRAS CONTABEIS RELATORIO PARECER FISCAL CONSELHO ELEICAO REELEICAO "
    "REMUNERACAO ADMINISTRADORES LEVANTADO LEVANTADOS ANO CALENDARIO REALIZAR EFETUAR PROMOVER FAZER "
    "ITENS MATERIAS ORDEM DIA INCLUSIVE"
)
_PASSIVA = re.compile(
    rf"(?P<meio>{NA_FRASE}{{0,250}}?)\b(?P<nao>NAO )?(?:FOI|FORAM|FICA|FICAM|FICOU|RESTOU)(?: POR"
    rf" UNANIMIDADE)? (?:(?P<sim>(?:APROV|AUTORIZ)AD[OA]S?)|{_RECUSA}|{_DESFEITA})\b"
    r"(?! (?:EM|N[AO]|[AO]S?(?! UNANIMIDADE)) )"  # a de outra reunião, ou a de outro assunto
)
_SE = (
    r"(?<![-\w])(?<!QUE )(?<!NAO )(?<!ORA )(?<!COMO )SE\b|\b(?:CASO|DESDE QUE|CONTANTO|SALVO|EXCETO"
    r"|A MENOS QUE|QUANDO|ENQUANTO)\b(?![^.;,]{0,30}\b(?:EM CONTRARIO|DIVERS[OA])\b)"
)
_DEPENDE = (
    r"\b(?:AD REFERENDUM|CONDICIONAD|SOB CONDICAO|SUBORDINAD|PENDENTE|PROVISORI|EFICACIA"
    r"|DEPENDE(?:M|RA|NDO|NTE D[EAO])?\b|PRELIMINAR\b|(?:COM|PRODUZ\w+|SURTI\w+) EFEITOS?\b)"
    r"|\bSUJEIT[OA]S? (?!A[OS]? (?:RETENC|TRIBUT|INCIDENC|IMPOST|IR\b|AJUSTE))"
)
_CONDICAO = re.compile(  # a aprovação depende de outra coisa, ou é de algo que talvez não haja
    rf"{_SE}|{_DEPENDE}|\bEVENTUAL (?:DISTRIB|PAGAM)|\b(?:DISTRIBUICAO|PAGAMENTO) EVENTUAL\b"
)
_HIPOTESE = re.compile(_SE)
_E_O_PAGAMENTO = re.compile(  # quem depende: "o pagamento será feito quando houver caixa"
    r"[^A-Z]*(?:[A-Z]{1,3}[.)] ?)?(?:OS?|AS?) (?:PAGAMENTOS?|PARCELAS?|VALORES)\b"
)
_OUTRO_ATO = re.compile(  # de que depende: "se o conselho aprovar"
    r"\b(?:APROV|CONFIRM|RATIFI|AUTORIZ|ANU[EI]|DECI[DS]|DELIBER|HOMOLOG|CONSELHO|ASSEMBLEIA|REUNIAO"
    r"|BANCO|CREDOR|DISTRIBUI)"
)
_DO_ESTATUTO = re.compile(r"(?:^|[:;.]) ?(?:CLAUSULA|ART(?:IGO)?|PARAGRAFO)\b")
_OUTRO_ITEM = re.compile(  # "... e a reeleição dos administradores": o resto é de outro assunto
    r",? (?:E|BEM COMO|ASSIM COMO)(?: TAMBEM)? (?:(?:AUTORIZAR(?:AM)?|FIC\w+ AUTORIZAD[OA]S?) [AO]S? "
    r"|(?:[AO]S? )?(?:(?:RE)?(?:ELEICAO|ELEGER\w*)|NOMEACAO|RECONDUCAO|REMUNERACAO|ALTERA\w+"
    r"|MUDANCA|CONSOLIDACAO|CONTAS|(?:OUTR[OA]S|DEMAIS) (?:ASSUNTO|MATERIA)S|ASSUNTOS|AUMENTO"
    r"|REDUCAO|ABERTURA|CONTRATACAO|CONSTITUICAO)\b)"
    r"|,? FICANDO (?:DESDE JA )?(?:[AO]S? \w+ (?:DESDE JA )?)?AUTORIZAD[OA]S? "
)
_EXPLICADO = re.compile(  # "à sócia Fulana Exemplo", "foi aprovada", "dividendos recebidos da ..."
    rf"\b(?:A|AOS?|PARA [AO]S?) {SOCIOS}(?: UNIC[OA])?:?(?: +[A-Z]+){{1,7}}?(?= *(?:[,;(]|$))"
    r"|\b(?:AO?|E|PARA)(?: +[A-Z]+){1,7}?,? CPF\b"
    r"|\b(?:FOI|FORAM|FICA|FICAM|FICOU|RESTOU)(?: \w+)? (?:APROV|AUTORIZ)AD[OA]S?\b"
    r"|\bRECEBIDOS D[AEO]S?(?: SUAS?)? (?:CONTROLADA|INVESTIDA|SUBSIDIARIA|COLIGADA)S?\b[^,;]*"
    r"|\bCNPJ\b|-SE\b|\bA DISPOSICAO D[AEO]S? \w+"
    # "conforme reconhecidos na contabilidade", e não "conforme vier a decidir o conselho"
    r"|\b(?:CONFORME|NOS (?:SEGUINTES )?TERMOS|COM BASE|DE ACORDO|EM CONFORMIDADE|EVIDENCIAD[OA]S?"
    r"|VISANDO|CONSIDERANDO|COM VISTAS|PARA (?:FINS DE CUMPRIMENTO|ATENDIMENTO)"
    r"|OBSERVAD[OA]S? AS? (?:NORMAS|LEGISLACAO|DISPOSICOES))\b"
    r"(?:(?!\b(?:VIER|A SER|SERA|CONFIRM|APROVACAO|AUTORIZ|ANUENCIA|DECI[DS]|DELIBERACAO|PROPOST"
    r"|BANCO|CREDOR|CONSELHO|QUE|QUANDO|SOMENTE|APENAS))[^,;])*"
)
_A_MATERIA = re.compile(  # numa frase seguinte, o que foi aprovado
    r"\b(?:DISTRIBUICAO|LUCROS|DIVIDENDOS|VALIDADE|(?:PAGAMENTO|PROPOSTA|MATERIA|VOTACAO"
    r"|DELIBERACAO|DECISAO|APROVACAO)\b(?! D[EAO]S? (?!DISTRIB|LUCR|DIVID|PAGAM)))"
)
_EM_DUVIDA = re.compile(  # "... fica sujeita à confirmação do conselho", "... foi cancelada"
    rf"{_DEPENDE}|\b(?:{_RECUSA}|{_DESFEITA}|(?:DES|RE)CONSIDER|RETIRAD|VOLT(?:OU|ARAM) ATRAS"
    r"|(?:NAO|SO|SOMENTE|APENAS) (?:TERA|TEM|PRODUZ|SURT|VALE|OCORRER)|NAO HA |SUBMETID|IMPUGN|VEDAD"
    r"|REVER\b|(?:MANTER|RETER|RETENCAO D)[EO]?S? (?:OS )?LUCROS)"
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


def _e_o_objeto(caminho: str) -> bool:
    """A decisão chega à distribuição: "aprovadas as contas e a ...", "aprovada a proposta de ...",
    e não "aprovado o relatório sobre a ..."."""
    if m := _PREPOSICAO.search(caminho):
        antes = palavras(caminho[: m.start()])
        nome = next((p for p in reversed(antes) if p not in _DA_PROPOSTA), "")
        direta = m["qual"][0] in "AP" and _SUJEITO.issuperset(antes)  # "deliberaram pela ..."
        if nome not in _PROPOSTA and not direta:
            return False
    return _ATE_A_DISTRIBUICAO.issuperset(palavras(caminho))


def _ordenado(t: Texto, inicio: int) -> bool:
    """O infinitivo que começa aqui decide: quem o governa é a decisão ("deliberaram aprovar",
    "resolvem: 1. Distribuir ..."), e não a pauta nem outro verbo ("deixaram de aprovar")."""
    antes = t[t.comeco(inicio) : inicio]
    verbos = _VERBO_FINITO.findall(antes)
    if re.search(r"\b(?:DE|A|EM) $", antes) and not re.search(r"\bDELIBER(?:OU|ARAM) EM $", antes):
        return False
    if verbos and not _ORDENA.match(verbos[-1]):
        return False
    ordens = [*_ORDENA.finditer(t, max(0, inicio - 2000), inicio)]
    return (
        bool(ordens)
        and not ordens[-1]["pauta"]
        and not _PODERES.search(t, ordens[-1].end(), inicio)
    )


def decisao(t: Texto, d: Distribuicao) -> Literal["aprova", "trata"] | None:
    """O que a decisão ligada a esta distribuição faz: ``trata`` é recusar, adiar, ratificar ou só
    pautar. ``None`` se nenhuma se liga a ela, ou se é hipótese ou de outro ato."""
    decisoes = [*_DECISAO.finditer(t, max(0, d.start() - 400), d.start())]
    v = decisoes[-1] if decisoes else None
    caminho = _SEM_RESSALVAS.sub(" ", t[v.end() : d.start()]) if v else ""
    caminho = re.sub(r"^-SE\b", " ", caminho)
    nega = "NAO" in palavras(caminho)
    if (
        v is None
        or PONTO_FINAL.search(caminho)
        or not _e_o_objeto(re.sub(r"\bNAO\b", " ", caminho))
    ):
        item = _COMECA_O_ITEM.search(t[t.comeco(d.start()) : d.start()])
        if d[0].split()[0].endswith("R") and item and _ordenado(t, d.start()):
            return "aprova"  # "decidiram: 1) aprovar as contas; 2) distribuir os lucros"
        return _na_voz_passiva(t, d)
    pontos = [*PONTO_FINAL.finditer(t, max(0, v.start() - 1000), v.start())]
    item_todo = t[pontos[-1].end() if pontos else t.comeco(v.start()) : v.start()]
    if v["presente"] and _DO_ESTATUTO.search(item_todo):
        return None  # "Cláusula 11. Os sócios aprovam ...", no contrato consolidado
    # a palavra que governa a decisão, sem o sujeito, o auxiliar e o modo de votar
    antes = palavras(re.sub(r"-SE\b", " ", t[t.comeco(v.start()) : v.start()]))
    regente = next((p for p in reversed(antes) if p not in _SUJEITO), "")
    if regente in _NAO_DECIDE:
        return None
    if nega or regente in _NEGA or v["sem_aprovar"]:
        return "trata"
    if v["infinitivo"] and not _ordenado(t, v.start()):  # a pauta, ou o que o contrato permite
        return None if _PODERES.search(item_todo) else "trata"
    return "aprova"


def _na_voz_passiva(t: Texto, d: Distribuicao) -> Literal["aprova", "trata"] | None:
    """ "A distribuição de lucros, no valor de R$ X, foi aprovada"."""
    m = _PASSIVA.match(t, d.end())
    if m is None or not DO_VALOR.issuperset(palavras(REAIS.sub(" ", m["meio"]))):
        return None
    antes = t[t.comeco(d.start()) : d.start()]
    if (p := _PREPOSICAO.search(antes)) and palavras(antes[: p.start()])[-1:] != ["PROPOSTA"]:
        return None  # "o relatório sobre a distribuição de lucros foi aprovado"
    nega = m["nao"] or (_NEGA | {"SEM"}) & {*palavras(antes)}
    return "aprova" if m["sim"] and not nega else "trata"


def desta_reuniao(t: Texto, d: Distribuicao, reuniao: Valor | None) -> bool:
    """ "Em 10/12/2024 foi aprovada a distribuição ..." é de outra."""
    comeco = t.comeco(d.start())
    return all(
        ata_abertura.data(m) == reuniao or OUTRO_FATO.search(t, comeco, m.start())
        for m in DATA.finditer(t, comeco, d.start())
    )


def explicado(t: Texto, inicio: int, fim: int) -> bool:
    """Até os valores de cada sócio ou outro assunto, o trecho só diz como os lucros são pagos."""
    acaba = [m.start() for p in (REPARTE, _OUTRO_ITEM) if (m := p.search(t, inicio, fim))]
    trecho = sem_extenso(ENTRE.sub(" ", t[inicio : min(acaba, default=fim)]))
    return _DA_APROVACAO.issuperset(palavras(_EXPLICADO.sub(" ", trecho)))


def sem_condicao(t: Texto, d: Distribuicao) -> bool:
    fim = t.fim(d.end())
    return explicado(t, d.end(), fim) and not _CONDICAO.search(t, t.comeco(d.start()), fim)


def _condiciona(frase: str) -> bool:
    """ "O pagamento será feito se houver caixa" não põe a aprovação em dúvida; "se o conselho
    aprovar", sim."""
    do_pagamento = _E_O_PAGAMENTO.match(frase)
    return any(
        not do_pagamento or _OUTRO_ATO.search(frase, m.end()) for m in _HIPOTESE.finditer(frase)
    )


def posta_em_duvida(t: Texto, inicio: int, fim: int) -> bool:
    """Uma frase depois da aprovação a condiciona ou a desfaz."""
    return any(
        (_A_MATERIA.search(f) and (_EM_DUVIDA.search(f) or _condiciona(f)))
        or (_E_O_PAGAMENTO.match(f) and _condiciona(f))
        for f in t.frases(inicio, fim)
    )
