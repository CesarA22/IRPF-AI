"""Ata que aprova a distribuição de lucros (#222): texto livre, lido pela frase.

A empresa, a data e o período dizem se os lucros ficam fora da tributação da Lei nº 15.270/2025;
quem compara com a lei é a V14 e a V15. Por isso, na dúvida, o campo fica de fora e a ata vai para
revisão. Tudo é lido sem acento e em maiúsculas.

- **Empresa:** o CNPJ do cabeçalho, antes da reunião, ou o que a frase liga à empresa ("na sede da
  ...", "os sócios da ..."). O de uma sócia pessoa jurídica e o do contador que redigiu a ata nunca
  valem, mesmo que sejam o único.
- **Data:** a da reunião, na abertura da ata ("Data: ...", "realizada em ...", "Aos ... dias ...
  reuniram-se"), em números ou por extenso. A do balanço, a da lei, a de outra reunião citada nas
  deliberações e a da assinatura não servem.
- **Período:** o último ano dos lucros ("apurados nos exercícios de 2022 a 2025"). Entre os lucros
  e o ano só entram palavras de apuração: a data do pagamento nunca é o período. Sem ele, a ata
  continua lida; com dois diferentes, ou com um depois da ata, revisão.
- **Valor e forma de pagamento:** o total da distribuição, nunca a parte de um sócio, e se é em
  parcela única ou parcelado. São informativos: na dúvida ficam de fora, sem revisão.
- Distribuição rejeitada, adiada ou cancelada vai para revisão. A ata não tem ano-calendário a
  conferir.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import replace
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict

from irpf_ai.agents.extrator.leitura import (
    CNPJ,
    DINHEIRO,
    Linha,
    TextoCorrido,
    campo,
    digitos,
    dinheiro,
)
from irpf_ai.agents.extrator.modelos import Ano, Cnpj, Dinheiro, Extracao, Valor


def _conjunto(palavras: str) -> frozenset[str]:
    return frozenset(palavras.split())


def _sem_antes(palavras: str, depois: str = "") -> str:
    """Nenhuma destas palavras logo antes (cada uma tem largura fixa, como o ``re`` pede)."""
    return "".join(rf"(?<!\b{re.escape(p)}{depois})" for p in palavras.split())


TIPO = "TD-ATA-APROVACAO-LUCROS"
_CITADA = _sem_antes(  # "conforme ata de ...", "segue anexa ata ..."
    "A DA NA PELA EM DE CONFORME COM E POR SEGUNDO SEGUE ANEXA VIDE UMA ESTA PRESENTE REFERIDA", " "
)
TITULO = re.compile(  # e o assunto: ``do_tipo``
    rf"{_CITADA}\b(?:ATA|(?:DELIBERACAO|RESOLUCAO|DECISAO)(?= D[EOA]S? SOCI[OA]S?\b))\b"
    r"|\b(?:TERMO|INSTRUMENTO)(?: PARTICULAR)? DE DELIBERACAO\b"
)
NAO_APROVADA = "distribuição de lucros não aprovada"  # o motivo da revisão
NUMERICOS = ("valor_aprovado",)
IDENTIFICACAO = ("cnpj_empresa", "data_ata", "periodo_apuracao", "forma_pagamento")


class Esquema(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    cnpj_empresa: Cnpj
    data_ata: date
    periodo_apuracao: Ano | None = None  # o último ano dos lucros aprovados
    valor_aprovado: Dinheiro | None = None
    forma_pagamento: Literal["parcela_unica", "parcelado"] | None = None


# Um trecho da mesma frase: o ponto de uma abreviatura não a fecha ("na sede da Lúmen Ltda. e ...").
_ABREVIADAS = _sem_antes("AV R DR DRA SR SRA SRS LTDA CIA S.A S/A ART N NO ROD JR CONJ")
_NA_FRASE = rf"(?:(?!(?:;|{_ABREVIADAS}\.)(?=\s|$)).)"

# ------------------------------------------------------------------ assunto

_DISTRIBUIR_LUCROS = re.compile(
    rf"(?<!\bSEM )\b(?=(?:DISTRIBUI(?:CAO|R)\b{_NA_FRASE}{{0,150}}?|PAGAMENTO\b.{{0,60}}?)"
    r"\b(?:LUCROS?|DIVIDENDOS)\b)"
)
# Do título (o começo) ou da decisão até ali, na mesma frase. Quem altera o contrato não distribui.
_DECIDIDA = re.compile(
    r"(?:\A|\b(?:ORDEM DO DIA|PAUTA|DELIBERAC(?:AO|OES)\b[^.;:]{0,40}:"
    r"|(?:APROV|DELIBER|REJEIT|REPROV|AUTORIZ|RATIFIC)(?:AD[OA]S?|OU|ARAM|AM?)"
    r"|(?:DECID|RESOLV)(?:ID[OA]S?|IU|EU|IRAM|ERAM|EM?))(?!\w))"
    rf"(?:(?!\b(?:ALTER|CONSOLID|REDACAO|REFORMA|INCLUSAO)){_NA_FRASE}){{0,250}}\Z"
)


def do_tipo(ls: list[Linha]) -> bool:
    """A distribuição de lucros está no título, na ordem do dia ou na decisão, que pode vir bem
    depois, com muitos sócios qualificados. Só citada (uma cláusula do contrato), não basta."""
    t = " ".join(linha.chave for linha in ls)
    titulo = TITULO.search(t)
    inicio = titulo.end() if titulo else len(t)
    return any(
        _DECIDIDA.search(t[max(inicio, m.start() - 300) : m.start()])
        for m in _DISTRIBUIR_LUCROS.finditer(t, inicio)
    )


# ------------------------------------------------------------------ empresa

_SOCIOS = r"(?:SOCI[OA]S?|ACIONISTAS?|QUOTISTAS?|COTISTAS?)"
_CORPO = re.compile(  # onde acaba o cabeçalho
    r"\bDATA\b|\bPRESEN[CT]|\bCOMPARECE|\bREUNI(?:RAM|U)\b|\bORDEM DO DIA\b|\bDIAS? DO MES\b"
    r"|\b(?:CONVOCACAO|MESA|DELIBERACOES(?! D[EOA]S?\b)|DELIBER(?:OU|ARAM)|APROVAD[OA]S?"
    rf"|DECIDI(?:U|RAM)|RESOLVE(?:U|RAM)?)\b|{_sem_antes('DE DOS', ' ')}\b{_SOCIOS} ?:"
)
# "..., CNPJ X, única sócia da ...", mas não "ATA DE REUNIÃO DE SÓCIOS"; e o timbre do contador que
# redigiu a ata: "Exemplo Contabilidade, CNPJ X" e "..., CNPJ X, CRC ..."
_DE_OUTRO_DEPOIS = re.compile(
    rf"[^\d.;:]{{0,60}}?(?:{_sem_antes('DE DO DA DOS DAS SOCIOS', ' ')}\b{_SOCIOS}|\bCRC)\b"
)
_DE_OUTRO_ANTES = re.compile(r"\b(?:CONTABILIDADE|CONTADOR(?:ES)?)\b\D*$")
_DA_EMPRESA = re.compile(
    r"^.*\b(?:(?:(?P<sede>SEDE(?: SOCIAL)?)|CAPITAL(?: SOCIAL)?"
    rf"|(?:UNIC[OA] )?{_SOCIOS}(?: UNIC[OA])?) D[AEO](?: (?:SOCIEDADE|EMPRESA|COMPANHIA))?"
    r"|(?:EMPRESA|SOCIEDADE|COMPANHIA|RAZAO SOCIAL|DENOMINACAO(?: SOCIAL)?):) "
    r"(?P<nome>[^:;]+?)(?:\bCNPJ[^\d;]{0,20})?$"
)
_INSCRICAO = _conjunto(  # o que liga o nome da empresa ao CNPJ
    "PESSOA PESSOAS JURIDICA JURIDICAS DE DIREITO PRIVADO INSCRITA INSCRITO COM NO NA CADASTRO "
    "NACIONAL DA DAS DO CNPJ MF ME MINISTERIO FAZENDA SOB O N NUMERO SOCIEDADE EMPRESARIA LIMITADA "
    "SIMPLES UNIPESSOAL ANONIMA"
)
_APELIDO = re.compile(  # 'Lúmen Ltda. (doravante "Sociedade")'
    r"\((?:(?:A|O|DORAVANTE|DENOMINAD[AO]|SIMPLESMENTE) )*\W?[A-Z]+\W?\)"
)
_ENDERECO = re.compile(  # "situada na Av. Exemplo, 1500, CEP ...", sem outra parte no meio
    r"\b(?:COM SEDE|(?:SITUAD|LOCALIZAD|ESTABELECID|SEDIAD|SIT)[AO]"
    r"|N[AO] (?:RUA|R|AVENIDA|AV|ALAMEDA|AL|PRACA|RODOVIA|ROD|ESTRADA))\b"
    r"(?:(?!\b(?:SOCI|ACIONISTA|QUOTISTA|COTISTA|EMPRESA|COMPANHIA|HOLDING|PARTICIPACOES|LTDA"
    r"|EIRELI|S[./]A\b|REUNI|PRESEN|COMPARECE|REPRESENTA|COM\b|E\b(?! \d))).)*?"
    r"(?=\bINSCRIT[AO]\b|$)"
)


def _da_empresa(antes: str) -> bool:
    """O texto antes do CNPJ o liga à empresa: "na sede da Lúmen Ltda., inscrita no CNPJ sob nº"."""
    m = _DA_EMPRESA.search(_APELIDO.sub("", antes))
    if m is None:
        return False
    nome, *resto = re.split(r"[,(]|\. ", m["nome"])
    if re.search(rf"\b{_SOCIOS}\b|\d", nome):
        return False
    inscricao = " ".join(resto)
    if m["sede"]:  # só ela traz o endereço: depois de "os sócios da ..." vêm os sócios
        inscricao = _ENDERECO.sub("", inscricao)
    return _INSCRICAO.issuperset(re.findall(r"[A-Z]+|\d+", inscricao))


def _cnpjs(t: str) -> Iterator[tuple[str, int]]:
    corpo = _CORPO.search(t)
    topo = corpo.start() if corpo else 0
    for m in re.finditer(CNPJ, t):
        antes = t[max(0, m.start() - 400) : m.start()]
        de_outro = _DE_OUTRO_ANTES.search(antes) or _DE_OUTRO_DEPOIS.match(t, m.end(), topo)
        if (m.start() < topo and not de_outro) or _da_empresa(antes):
            yield digitos(m.group(0)), m.start()


# ------------------------------------------------------------------ data

_MESES = "JANEIRO FEVEREIRO MARCO ABRIL MAIO JUNHO JULHO AGOSTO SETEMBRO OUTUBRO NOVEMBRO DEZEMBRO"
_MES = {nome: n for n, nome in enumerate(_MESES.split(), start=1)}
_UNIDADES = (
    "ZERO UM DOIS TRES QUATRO CINCO SEIS SETE OITO NOVE DEZ ONZE DOZE TREZE QUATORZE QUINZE "
    "DEZESSEIS DEZESSETE DEZOITO DEZENOVE VINTE"
)
_NUMERO = {nome: n for n, nome in enumerate(_UNIDADES.split())}
_NUMERO |= {"PRIMEIRO": 1, "CATORZE": 14, "TRINTA": 30, "MIL": 1000}
_PALAVRA = rf"(?:{'|'.join(_NUMERO)})\b"
_EXTENSO = rf"{_PALAVRA}(?: (?:E )?{_PALAVRA})*"
_DATA = re.compile(
    rf"(?<![\w/.])(?:(\d{{1,2}})[/.-](\d{{1,2}})[/.-](20\d\d)"
    rf"|(\d{{1,2}}|{_EXTENSO})[O°]?(?: ?\([^)]*\))?(?: DIAS? DO MES)? DE ({'|'.join(_MES)})"
    rf" (?:DE|DO ANO DE) (20\d\d|{_EXTENSO}))(?!\d)"
)
_DELIBERACOES = re.compile(  # onde acaba a abertura
    r"\bORDEM DO DIA\b|\bDELIBERACOES\b(?! D[EOA]S?\b)|\bDELIBER(?:OU|ARAM)\b|\bNADA MAIS\b"
)
_HORA_E_LOCAL = r"(?:HORA(?:RIO)?S?|LOCAL)"
_ROTULO = re.compile(  # "Data, hora e local:", e não "Data-base:"
    rf"\b(?:{_HORA_E_LOCAL}(?: ?,| E|/) ?)*(?:DATA|DIA)(?:(?: ?, ?| E |/){_HORA_E_LOCAL})*"
    r"(?: D[AE] (?:REUNIAO|ASSEMBLEIA|REALIZACAO|ATA))? ?(?::|[.\u2013-](?= ))"
)
_OUTRA_DATA = re.compile(  # entre o rótulo e a data: ela não é a da reunião
    rf"(?:;|{_ABREVIADAS}\.)(?=\s)|\b(?:LEI|BALANC|EXERCICIO)"
)
_REALIZADA = re.compile(r"\bREALIZAD[AO]S? (?:EM|NO DIA|DIA|AOS?) $|(?:\d|H|HORAS?|MIN) DO DIA $")
_NO_DIA = re.compile(r"(?:^|(?<!D[OA])(?<!D[OA]S) )(?:EM|NO DIA|AOS?) $")  # não "levantado em"
_REUNIAO = re.compile(
    rf"{_NA_FRASE}{{0,300}}?\b(?:REUNI(?:RAM|U)|REALIZ(?:OU|ARAM|AD[OA])|COMPARECE(?:U|RAM)"
    r"|DELIBER(?:OU|ARAM)|DECIDI(?:U|RAM)|RESOLVE(?:U|RAM))\b"
)


def _inteiro(texto: str) -> int:
    """``22``, ``VINTE E DOIS`` ou ``DOIS MIL E VINTE E CINCO``."""
    if texto.isdigit():
        return int(texto)
    total = 0
    for palavra in texto.split():
        n = _NUMERO.get(palavra, 0)  # o "E" não soma
        total = total * n if n == 1000 else total + n
    return total


def _data(m: re.Match[str]) -> date | None:
    dia, mes, ano = m.group(1, 2, 3) if m.group(1) else m.group(4, 5, 6)
    try:
        lida = date(_inteiro(ano), _MES.get(mes) or int(mes), _inteiro(dia))
    except ValueError:  # 31 de fevereiro
        return None
    return lida if lida.year >= 2000 else None


def _datas(t: str) -> Iterator[tuple[date | None, int]]:
    """As da reunião, na abertura da ata: a primeira depois do rótulo e as das frases dela."""
    fim = _DELIBERACOES.search(t)
    limite = fim.start() if fim else len(t)
    for r in _ROTULO.finditer(t, 0, limite):
        m = _DATA.search(t, r.end(), r.end() + 200)
        if m and not _OUTRA_DATA.search(t, r.end(), m.start()):
            yield _data(m), m.start()
    for m in _DATA.finditer(t, 0, limite):
        antes = t[max(0, m.start() - 40) : m.start()]
        # "Aos 22 dias do mês de ..." já é a abertura de uma ata; "em 22/12/2025" pede a reunião
        da_reuniao = " DO MES DE " in m.group(0) or _REUNIAO.match(t, m.end())
        if _REALIZADA.search(antes) or (_NO_DIA.search(antes) and da_reuniao):
            yield _data(m), m.start()


# ------------------------------------------------------------------ período e valor

_LUCROS = re.compile(r"\b(?:LUCROS?|DIVIDENDOS|RESULTADOS?)\b")
_DISTRIBUICAO = re.compile(r"\b(?:DISTRIBUI|DESTINA)(?:CAO|R)\b")
_ANO = re.compile(r"(?<![\w/.,-])(?:\d{1,2}[/.-]\d{1,2}[/.-])?(20\d\d)(?!\w|[/.,-]\d)")
_REAIS = re.compile(rf"R\$ ?({DINHEIRO})(?!\d)(?: ?\([^)]*\))?")
_ENTRE = re.compile(rf"{_REAIS.pattern}|\bNAO DISTRIBUIDOS?\b")  # não separa os lucros do ano
_UNITARIO = re.compile(r" ?(?:POR (?:ACAO|QUOTA|COTA|SOCI[OA])|(?:(?:PARA|A) )?CADA)\b")
_LIGACAO = _conjunto(f"A O AS OS AO AOS E DE DO DA DOS DAS EM NO NA NOS NAS ATE {_MESES}")
_APURADOS = _conjunto(
    "APURADO APURADOS ACUMULADO ACUMULADOS AUFERIDO AUFERIDOS OBTIDO OBTIDOS GERADO GERADOS "
    "RELATIVO RELATIVOS REFERENTE REFERENTES CORRESPONDENTE CORRESPONDENTES EXISTENTE EXISTENTES "
    "LEVANTADO LEVANTADOS ENCERRADO ENCERRADOS FINDO FINDOS"
)
_EXERCICIO = _conjunto(
    "EXERCICIO EXERCICIOS ANO ANOS CALENDARIO SOCIAL SOCIAIS PERIODO PERIODOS SEMESTRE TRIMESTRE "
    "BALANCO BALANCETE"
)
_QUALIFICA = _conjunto(  # o que mais pode vir entre os lucros e o período
    "LIQUIDO LIQUIDOS CONFORME PATRIMONIAL INTERMEDIARIO ESPECIAL CONTABIL DIA MES PRIMEIRO "
    "SEGUNDO TERCEIRO QUARTO ANTERIOR ANTERIORES REMANESCENTES CONSTANTE CONSTANTES SOCIEDADE "
    "EMPRESA COMPANHIA SOCIOS ACIONISTAS QUOTISTAS COTISTAS VALOR MONTANTE TOTAL"
)
_DO_PERIODO = _LIGACAO | _APURADOS | _EXERCICIO | _QUALIFICA
_DO_PAGAMENTO = _conjunto(
    "PAGO PAGOS PAGA PAGAR PAGAMENTO SER SEREM DISTRIBUIR DISTRIBUIDO DISTRIBUIDOS DISTRIBUICAO "
    "CREDITADO CREDITADOS PARCELA PARCELAS"
)
_DO_VALOR = _DO_PERIODO | _conjunto(
    "LUCRO LUCROS DIVIDENDOS RESULTADO RESULTADOS RESERVA RESERVAS CONTA INTERMEDIARIOS "
    "INTERCALARES PARA PELO GLOBAL BRUTO QUANTIA IMPORTANCIA TERMOS LEI"
)


def _palavras(trecho: str) -> list[str] | None:
    """As palavras do trecho; ``None`` se ele passa do fim da frase."""
    return None if re.search(r"[;:]|\. ", trecho) else re.findall(r"[A-Z]+", trecho)


def _liga_ao_ano(palavras: list[str]) -> bool:
    """Entre os lucros e o ano há só palavras de apuração, e é ela que o ano completa: "lucros
    acumulados até 2025", e não "lucros acumulados no valor de R$ X em 2026"."""
    if palavras == ["DE"]:
        return True  # "lucros de 2024"
    if not palavras or not _DO_PERIODO.issuperset(palavras):
        return False
    if palavras[0] in ("EM", "NO", "NOS", "NA", "NAS") and not _APURADOS & set(palavras):
        return False  # "a distribuição de lucros no exercício de 2026" pode ser o pagamento
    ultima = next((p for p in reversed(palavras) if p not in _LIGACAO), "")
    return ultima in _APURADOS or ultima in _EXERCICIO


def _ultimo_ano(t: str, inicio: int) -> tuple[int | None, int] | None:
    """O último ano do período dos lucros citados em ``inicio`` (``None`` se não é certo), e a
    posição dele."""
    m = _ANO.search(t, inicio, inicio + 250)
    palavras = _palavras(_ENTRE.sub(" ", t[inicio : m.start()])) if m else None
    if m is None or palavras is None or not _liga_ao_ano(palavras):
        return None
    anos = [m]
    while m := _ANO.search(t, anos[-1].end(), anos[-1].end() + 80):  # "2023, 2024 e até 30/11/2025"
        trecho = t[anos[-1].end() : m.start()]
        palavras = _palavras(trecho)
        segue = trecho.strip() == "," or (palavras and palavras[0] in ("E", "A", "ATE"))
        if not segue or _DO_PAGAMENTO.intersection(palavras or ()):
            break
        if not (_LIGACAO | _EXERCICIO).issuperset(palavras or ()):
            return None, m.start()  # "2025 e nos primeiros meses de 2026": não é 2025
        anos.append(m)
    ultimo = max(anos, key=lambda m: m.group(1))
    return int(ultimo.group(1)), ultimo.start()


def _total(t: str, inicio: int) -> tuple[Valor, int] | None:
    """O valor da distribuição citada em ``inicio``, se nada indicar que é só uma parte dela."""
    posicao = t.find("R$", inicio, inicio + 300)
    palavras = _palavras(t[inicio:posicao]) if posicao >= 0 else None
    m = (
        _REAIS.match(t, posicao)
        if palavras is not None and _DO_VALOR.issuperset(palavras)
        else None
    )
    if m is None or _UNITARIO.match(t, m.end()):
        return None
    return dinheiro(m.group(1)), posicao


# ------------------------------------------------------------------ o resto

_FORMAS = {
    "parcela_unica": re.compile(
        r"\bPARCELA UNICA\b|\bUNIC[OA] (?:PAGAMENTO|PARCELA|VEZ)\b|\bPAGAMENTO UNICO\b|\bA VISTA\b"
    ),
    "parcelado": re.compile(r"\bPARCELAS\b|\bPARCELAD[OA]S?\b|\bPRESTACOES\b"),
}
_RECUSA = (
    r"\b(?:(?:REJEIT|REPROV|ADI)(?:AD[OA]S?|OU|ARAM)"
    r"|NAO (?:(?:FOI|FORAM) )?APROV(?:AD[OA]S?|OU|ARAM))\b"
)
_DESFEITA = r"\b(?:(?:CANCEL|REVOG)(?:AD[OA]S?|OU|ARAM)|SUSPENS[OA]S?)\b"
_DOS_LUCROS = r"\b(?:DISTRIBUI(?:CAO|R)|LUCROS|DIVIDENDOS)\b"
_RECUSADA = re.compile(
    rf"{_RECUSA}{_NA_FRASE}{{0,80}}?{_DOS_LUCROS}|{_DOS_LUCROS}{_NA_FRASE}{{0,80}}?{_RECUSA}"
    # "cancelada a distribuição", mas não "suspensa a reunião" nem "revogadas as disposições"
    rf"|{_DESFEITA}(?:,[^,;]{{0,40}},)?(?: [AO]S?)? {_DOS_LUCROS}"
    rf"|{_DOS_LUCROS}{_NA_FRASE}{{0,80}}? (?:FICAM?|FICOU|FOI|FORAM) {_DESFEITA}(?! [AO]S? )"
    r"|\bNAO (?:HAVERA )?DISTRIBUI(?:CAO|R)\b"
)


_RODAPE = re.compile(r"\W*(?:PAGINA|PAG|FOLHAS?|FLS?)\b[ .:]*\d+(?: ?(?:DE|/) ?\d+)?\W*")


def extrair(ls: list[Linha], ext: Extracao) -> None:
    ls = [linha for linha in ls if not _RODAPE.fullmatch(linha.chave)]  # cai no meio da frase
    corrido = TextoCorrido.de([replace(linha, texto=linha.chave) for linha in ls])
    t = corrido.texto

    def registrar(
        nome: str,
        achados: Iterable[tuple[Valor | None, int]],
        motivo: str = "",
        ilegivel: str = "data ilegível",
    ) -> None:
        """O valor, quando é um só. ``motivo``: o da revisão, quando há mais de um. ``ilegivel``:
        o de um achado sem valor certo (``None``)."""
        posicoes = dict(reversed(list(achados)))
        if len(posicoes) == 1 and None not in posicoes:
            [(valor, posicao)] = posicoes.items()
            ext.registrar(nome, campo(valor, ls[corrido.indice(posicao)]))
        elif posicoes and motivo:
            ext.revisar(f"{nome}: {ilegivel if None in posicoes else motivo}")

    diferentes = "ocorrências com valores diferentes"
    registrar("cnpj_empresa", _cnpjs(t), "mais de um CNPJ possível")
    registrar("data_ata", _datas(t), diferentes)
    anos = [_ultimo_ano(t, m.end()) for m in _LUCROS.finditer(t)]
    registrar("periodo_apuracao", filter(None, anos), diferentes, "último ano incerto")
    registrar(
        "valor_aprovado", filter(None, (_total(t, m.end()) for m in _DISTRIBUICAO.finditer(t)))
    )
    formas = [(nome, m.start()) for nome, p in _FORMAS.items() if (m := p.search(t))]
    registrar("forma_pagamento", formas)
    if _RECUSADA.search(t):
        ext.revisar(NAO_APROVADA)


def validar(ext: Extracao, ano_esperado: int | None) -> None:
    """Coerência, em código. O ano informado na ingestão não se aplica: a ata é atemporal."""
    data, periodo = ext.valor("data_ata"), ext.valor("periodo_apuracao")
    if isinstance(data, date) and isinstance(periodo, int) and periodo > data.year:
        ext.revisar("período dos lucros posterior à data da ata")
        del ext.campos["data_ata"], ext.campos["periodo_apuracao"]  # não se sabe qual está certo
