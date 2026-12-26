"""A abertura de uma ata, do título à ordem do dia: de que empresa é e quando foi a reunião (#222).

É texto livre, lido pela frase, sem acento e em maiúsculas. Nada vale por estar perto:

- **Empresa:** o CNPJ do cabeçalho, se nada diz que é de outra pessoa, ou o que a frase liga à
  empresa ("na sede da ...", "os sócios da ..."). O da sócia, o de uma controlada e o do contador
  que redigiu a ata nunca valem, mesmo que sejam o único. Com o nome de outra empresa no cabeçalho,
  ou quando a própria empresa é um escritório de contabilidade ou de advocacia, vai para revisão.
- **Data:** a da reunião, no título, num rótulo ("Data: ...") ou na frase que a abre ("Aos ... dias
  ..., reuniram-se"). Outra data na abertura precisa de explicação (a do balanço, a da convocação);
  sem ela, não se sabe qual é a da reunião.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterator
from datetime import date
from functools import cached_property
from itertools import zip_longest

from irpf_ai.agents.extrator import leitura


def conjunto(palavras: str) -> frozenset[str]:
    return frozenset(palavras.split())


def palavras(trecho: str) -> list[str]:
    return re.findall(r"[A-Z]+", trecho)


def _sem_antes(termos: str, depois: str = "") -> str:
    """Nenhuma destas palavras logo antes (cada uma tem largura fixa, como o ``re`` pede)."""
    return "".join(rf"(?<!\b{re.escape(p)}{depois})" for p in termos.split())


# ------------------------------------------------------------------ título e frase

SOCIOS = r"(?:SOCI[OA]S?|ACIONISTAS?|QUOTISTAS?|COTISTAS?)"
_OS_SOCIOS = r"(?:SOCI[OA]S|ACIONISTAS|QUOTISTAS|COTISTAS)"
_CITADA = _sem_antes(  # "conforme ata de ...", "segue anexa ata ...", "lavrou-se ata"
    "A DA NA PELA EM DE CONFORME COM E POR SE SEGUNDO SEGUE ANEXA VIDE UMA ESTA DESTA NESTA ESSA "
    "DESSA SUA PRESENTE REFERIDA MESMA ULTIMA AS DAS NAS",
    " ",
)
TITULO = re.compile(
    rf"{_CITADA}\b(?:ATA|(?:DELIBERACAO|RESOLUCAO|DECISAO)(?= D[EOA]S? SOCI[OA]S?\b)"
    r"|(?P<assembleia>ASSEMBLEIAS? GERA(?:L|IS)))\b"  # ou o edital dela: ``e_ata``
    r"|\b(?:TERMO|INSTRUMENTO)(?: PARTICULAR)? DE DELIBERACAO\b"
)
_LAVRADA = re.compile(r"\bLAVR\w+\b[^.;]{0,80}\bATA\b|\b(?:PRESENTE|ESTA) ATA\b")
NO_TITULO = conjunto(  # "ata da assembleia geral extraordinária dos acionistas"
    "DE DA DO DOS DAS A O E REUNIAO ASSEMBLEIA ASSEMBLEIAS GERAL GERAIS ORDINARIA EXTRAORDINARIA "
    "AGO AGE AGOE CONSELHO ADMINISTRACAO DIRETORIA SOCIO SOCIA SOCIOS SOCIAS QUOTISTAS COTISTAS "
    "ACIONISTAS UNICO UNICA N NO"
)
# Não fecham a frase o ponto de uma abreviatura ("na sede da Lúmen Ltda. e ...") nem o de um item
# ("1. Aprovar ..."). O nome de uma seção fecha: "ORDEM DO DIA 1. Contas 2. Lucros DELIBERAÇÕES 1. ..."
_PONTO = (
    _sem_antes("AV DR DRA SR SRA SRS LTDA CIA ART ARTS NO ROD JR CONJ APTO")
    # nem as iniciais de um nome, "S.A." e "n.", mas sim o da "sócia B."
    + r"(?:(?<!\b[A-Z])|(?<=SOCI[OA] [A-Z])|(?<=ISTA [A-Z]))(?<!\s\d)(?<!\s\d\d)\.(?=\s|$)"
)
_FIM = (
    rf"(?:;(?=\s|$)|{_PONTO}| (?=(?:ORDEM DO DIA|PAUTA|DELIBERAC(?:AO|OES)|PRESENCAS?|CONVOCACAO"
    r"|MESA|DATA|ENCERRAMENTO)(?: ?:| \d+[.)] )))"
)
NA_FRASE = rf"(?:(?!{_FIM}).)"
PONTO_FINAL, _FIM_DA_FRASE = re.compile(_PONTO), re.compile(_FIM)
_FECHA = re.compile(r" ?[.,;)\u2013-]| (?:AS|N[AO]S?|EM|PARA|COM)\b|$")
_MAIOR_FRASE = 1000  # num texto sem pontos, cada citação lê só o que está perto dela
_OUTRA_ABERTURA = 1500  # a de um anexo que repete o título não chega ao estatuto que vem depois
_ABERTURA_ACABA = re.compile(
    r"\bORDEM DO DIA\b|\bPAUTA\b|\bDELIBERAC(?:AO|OES) ?:|\bDELIBERACOES\b(?! D[EOA]S?\b)"
    r"|\b(?:DELIBER|APROV)(?:OU|ARAM)\b|\bAPROVAD[OA]S?\b(?! A ATA\b)|\b(?:DECIDI|RESOLVE)(?:U|RAM)\b"
    r"|\b(?:RESOLVE|DECIDE|DELIBERA)M?\b(?! LAVRAR)|\bNADA MAIS\b"
)


class Texto(str):
    """O texto corrido da ata, com as linhas, as frases e as aberturas dele."""

    linhas: list[int]  # onde cada uma começa

    @classmethod
    def de(cls, texto: str, linhas: list[int]) -> Texto:
        t = cls(texto)
        t.linhas = linhas
        return t

    @cached_property
    def _comecos(self) -> frozenset[int]:
        return frozenset(self.linhas)

    def linhas_entre(self, inicio: int, fim: int) -> list[int]:
        return self.linhas[bisect_right(self.linhas, inicio) : bisect_left(self.linhas, fim)]

    def fecha(self, posicao: int) -> bool:
        """A oração acaba aqui, ou segue com a hora, o lugar ou o motivo da reunião."""
        return posicao + 1 in self._comecos or _FECHA.match(self, posicao) is not None

    @cached_property
    def _fins(self) -> list[re.Match[str]]:
        return [*_FIM_DA_FRASE.finditer(self)]

    def comeco(self, posicao: int) -> int:
        """Onde começa a frase desta posição."""
        i = bisect_right(self._fins, posicao, key=lambda m: m.end())
        return max(self._fins[i - 1].end() if i else 0, posicao - _MAIOR_FRASE)

    def fim(self, posicao: int) -> int:
        i = bisect_left(self._fins, posicao, key=lambda m: m.start())
        fim = self._fins[i].start() if i < len(self._fins) else len(self)
        return min(fim, posicao + _MAIOR_FRASE)

    def frases(self, inicio: int, fim: int) -> Iterator[str]:
        """As que começam depois de ``inicio`` e antes de ``fim``."""
        while (inicio := self.fim(inicio) + 1) < min(fim, len(self)):
            yield self[inicio : self.fim(inicio)]

    @cached_property
    def aberturas(self) -> list[range]:
        """Mais de uma: a de outra ata no arquivo, ou a do título repetido em cada página."""
        aberturas: list[range] = []
        for titulo in TITULO.finditer(self):
            if aberturas and titulo.start() not in self._comecos:
                continue  # "nos termos da ata", no meio de uma linha
            acaba = _ABERTURA_ACABA.search(self, titulo.end())
            if aberturas and acaba is None:
                continue  # o nome do arquivo, na página das assinaturas
            inicio = self.comeco(titulo.start()) if aberturas else 0
            fim = acaba.start() if acaba else len(self)
            aberturas.append(
                range(inicio, min(fim, inicio + _OUTRA_ABERTURA) if aberturas else fim)
            )
        return aberturas


def e_ata(t: str, titulo: re.Match[str]) -> bool:
    """O título já diz, ou é "Assembleia geral extraordinária" e o texto diz que a ata foi lavrada:
    o edital que a convoca tem o mesmo título."""
    return not titulo["assembleia"] or _LAVRADA.search(t) is not None


# ------------------------------------------------------------------ empresa

_CNPJ = re.compile(leitura.CNPJ)
CORPO = re.compile(  # onde acaba o cabeçalho
    r"\bDATA\b|\bPRESEN[CT]|\bCOMPARECE|\bREUNI(?:RAM|U|D[OA]S)\b|\bORDEM DO DIA\b|\bDIAS? DO MES\b"
    r"|\b(?:CONVOCACAO|MESA|DELIBERACOES(?! D[EOA]S?\b)|DELIBER(?:OU|ARAM)|APROVAD[OA]S?"
    r"|DECIDI(?:U|RAM)|RESOLVE(?:U|RAM)?|[A-Z]+[AI]D[OA]S? [AO]S?)\b"  # "autorizada a compra ..."
)
_SOCIOS_DO_TITULO = re.compile(  # "ata de reunião de sócios": estes não são uma parte
    rf"\b(?:REUNIAO|ASSEMBLEIA|DELIBERACAO|RESOLUCAO|DECISAO|ATA)[A-Z ]{{0,40}}? D[EOA]S? {SOCIOS}"
    r"(?: (?:QU|C)OTISTAS?)?(?: UNIC[OA])?\b(?! ?:)"
)
_TERCEIRO = re.compile(  # e o timbre de quem redigiu a ata
    rf"\b(?:{SOCIOS}|(?:CONTROLAD|INVESTID|SUBSIDIARIA|COLIGADA|CONTAB|CONTADOR|ADVOGAD|REPRESENTAD)"
    r"\w*|ESCRITORIO|ADVOCACIA|(?:REDIGID|ELABORAD|PREPARAD|ASSINAD|EMITID|GERAD)[OA] POR)\b"
)
_ROTULO_DA_EMPRESA = conjunto(  # com outro ("Interessada: ..."), o CNPJ é de outra parte
    "CNPJ MF ME N NO NIRE TIPO EMPRESA SOCIEDADE COMPANHIA SOCIAL EMPRESARIAL DENOMINACAO SEDE "
    "ENDERECO"
)
_NOME_DA_EMPRESA = (
    r"(?<!\bDA )(?<!\bDO )\b(?:EMPRESA|SOCIEDADE|COMPANHIA|RAZAO SOCIAL|DENOMINACAO(?: SOCIAL)?"
    r"|NOME EMPRESARIAL) ?:"
)
_NAO_OS = _sem_antes("OS AS", " ")
_APOSTO = re.compile(  # "..., CNPJ X, única sócia da ...", mas não "CNPJ X. Sócios: ..."
    rf"^(?:\s*[^\sA-Z].*?|\s*(?:UNIC[OA] )?)(?:\bCRC\b|\bREPRESENTAD|{_NAO_OS}\b(?:SOCI[OA]|ACIONISTA"
    rf"|QUOTISTA|COTISTA)\b(?!(?: [A-Z]+)? ?:)|{_NAO_OS}\b{SOCIOS} D[AEO]\b)"
)
_LIGA_A_EMPRESA = re.compile(
    rf"^.*(?:\b(?:(?P<sede>SEDE(?: SOCIAL)?)|CAPITAL(?: SOCIAL)?|{_OS_SOCIOS}|UNIC[OA] SOCI[OA]"
    rf"|SOCI[OA] UNIC[OA]) D[AEO](?: (?:SOCIEDADE|EMPRESA|COMPANHIA),?)?|{_NOME_DA_EMPRESA}) "
    r"(?P<nome>[^:;]+?)(?:\bCNPJ[^\d;]{0,20})?$"
)
_INSCRICAO = conjunto(  # o que liga o nome da empresa ao CNPJ
    "PESSOA PESSOAS JURIDICA JURIDICAS DE DIREITO PRIVADO INSCRITA INSCRITO COM NO NA CADASTRO "
    "NACIONAL DA DAS DO CNPJ MF ME MINISTERIO FAZENDA SOB O N NUMERO SOCIEDADE EMPRESARIA LIMITADA "
    "SIMPLES UNIPESSOAL ANONIMA"
)
_APELIDO = re.compile(  # 'Lúmen Ltda. (doravante "Sociedade")'
    r"\((?:(?:A|O|DORAVANTE|DENOMINAD[AO]|SIMPLESMENTE) )*\W?[A-Z]+\W?\)"
)
_ENDERECO = re.compile(  # "situada na Av. Exemplo, 1500, CEP ...", sem outra parte no meio
    r"\b(?:COM SEDE|(?:SITUAD|LOCALIZAD|ESTABELECID|SEDIAD|SIT)[AO]|(?:ENDERECO|SEDE) ?:"
    r"|(?:N[AO] )?(?:RUA|R|AVENIDA|AV|ALAMEDA|AL|PRACA|RODOVIA|ROD|ESTRADA)\b)"
    r"(?:(?!\b(?:SOCI|ACIONISTA|QUOTISTA|COTISTA|EMPRESA|COMPANHIA|HOLDING|PARTICIPACOES|LTDA"
    r"|EIRELI|S[./]A\b|REUNI|PRESEN|COMPARECE|REPRESENTA|COM\b|E\b(?! \d))).)*?"
    r"(?=\bINSCRIT[AO]\b|$)"
)
_TIPO_DE_SOCIEDADE = r"(?:LTDA|S[./]A|S/S|EIRELI)\b"
_NOME = re.compile(  # "Lúmen Tecnologia Ltda.", com até seis palavras
    rf"\b((?:[A-Z&]+ ){{0,5}}[A-Z&]+)(?:,| [\u2013-])? {_TIPO_DE_SOCIEDADE}"
)
_FORA_DO_NOME = (
    NO_TITULO
    | _ROTULO_DA_EMPRESA
    | conjunto("ATA RAZAO NOME LUCROS DIVIDENDOS DISTRIBUICAO EPP NA EM")
    | conjunto("EMPRESARIA SIMPLES LIMITADA UNIPESSOAL ANONIMA")
)
_ATE_O_CNPJ = (
    _INSCRICAO
    | _ROTULO_DA_EMPRESA
    | NO_TITULO
    | conjunto(
        "ATA PARA APROVACAO DELIBERACAO SOBRE DISTRIBUICAO LUCROS DIVIDENDOS EPP MATRIZ CAPITAL "
        "ABERTA ABERTO FECHADA FECHADO"
    )
)


def _em_branco(m: re.Match[str]) -> str:
    return " " * len(m[0])


def _nome(trecho: str) -> set[str]:
    """As palavras do nome da empresa: em "reunidos na sede da Lúmen Ltda.", só a do nome."""
    nome = re.split(rf"\b{_TIPO_DE_SOCIEDADE}", trecho)[0]
    nome = re.split(rf"\b(?:SEDE|{SOCIOS}|EMPRESA|SOCIEDADE)\b", nome)[-1]
    letra = re.search(r"\b[A-Z]\W*$", nome)  # em "Empresa A", é ela
    return {*palavras(nome)} - _FORA_DO_NOME | {*palavras(letra[0] if letra else "")}


def _da_mesma(nomes: list[set[str]]) -> bool:
    """São de uma empresa só: o nome curto ("Lúmen Ltda.") cabe no completo."""
    completo = max(nomes, key=len, default=set())
    return all(nome <= completo for nome in nomes)


def _nomes(cabecalho: str) -> list[set[str]]:
    """Os das empresas do cabeçalho, fora as que ele diz serem outra parte."""
    nomes, anterior = [], 0
    achados = [*_NOME.finditer(cabecalho)]
    for m, seguinte in zip_longest(achados, achados[1:]):
        depois = cabecalho[m.end() : seguinte.end() if seguinte else None]  # ", sócia da"
        if not _TERCEIRO.search(cabecalho, anterior, m.end()) and not _APOSTO.search(depois):
            nomes.append(_nome(m[1]))
        anterior = m.end()
    return nomes


def _na_frase_da_empresa(antes: str) -> tuple[int, str] | None:
    """O nome a que a frase liga o CNPJ, e onde ele começa: "na sede da Lúmen Ltda., inscrita no CNPJ
    sob o nº ..."."""
    m = _LIGA_A_EMPRESA.search(_APELIDO.sub(_em_branco, antes))
    if m is None:
        return None
    nome, *resto = re.split(r"[,(]|(?<!\b[A-Z])\. ", m["nome"])
    if _TERCEIRO.search(nome) or re.search(r"\d", nome):
        return None
    inscricao = " ".join(resto)
    if m["sede"]:  # só ela traz o endereço: depois de "os sócios da ..." vêm os sócios
        inscricao = _ENDERECO.sub("", inscricao)
    ligada = _INSCRICAO.issuperset(re.findall(r"[A-Z]+|\d+", inscricao))
    return (m.start("nome"), nome) if ligada else None


def cnpjs(t: Texto) -> Iterator[tuple[str | None, int, int]]:
    """Os da empresa, cada um com o trecho que o liga a ela. Sem valor: o cabeçalho e a frase falam
    de empresas diferentes, e só importa se nenhum outro é certo."""
    certos: list[tuple[str | None, int, int]] = []
    duvidosos: list[tuple[str | None, int, int]] = []
    for abertura in t.aberturas:
        corpo = CORPO.search(t, abertura.start, abertura.stop)
        cabecalho = t[: corpo.start() if corpo else abertura.stop]
        cabecalho = _SOCIOS_DO_TITULO.sub(_em_branco, cabecalho)
        achados = [*_CNPJ.finditer(t, abertura.start, abertura.stop)]
        primeira = PONTO_FINAL.search(cabecalho, achados[0].end()) if achados else None
        acaba = primeira.start() if primeira else len(cabecalho)  # na primeira frase inteira
        nomes = _nomes(cabecalho[abertura.start : acaba])
        for i, m in enumerate(achados):
            antes = cabecalho[achados[i - 1].end() if i else abertura.start : m.start()]
            antes = re.split(_NOME_DA_EMPRESA, antes)[-1]
            depois = cabecalho[m.end() : achados[i + 1].start() if i + 1 < len(achados) else None]
            rotulos = re.findall(r"([A-Z]+) ?:", antes)
            depois_do_nome = re.split(rf"\b{_TIPO_DE_SOCIEDADE}", _APELIDO.sub("", antes))[-1]
            perto = max(0, m.start() - 400)
            if ligada := _na_frase_da_empresa(t[perto : m.start()]):
                inicio, uma_so = perto + ligada[0], _da_mesma([*nomes, _nome(ligada[1])])
            elif (
                m.start() < acaba
                and not _TERCEIRO.search(antes)
                and not _APOSTO.search(depois)
                and _ROTULO_DA_EMPRESA.issuperset(rotulos)
                and (
                    _ATE_O_CNPJ.issuperset(palavras(_ENDERECO.sub("", depois_do_nome)))
                    or not _NOME.search(cabecalho)
                )
            ):
                inicio, uma_so = m.start(), _da_mesma(nomes)
            else:
                continue
            lido = leitura.digitos(m[0]) if uma_so else None
            (certos if uma_so else duvidosos).append((lido, inicio, m.end()))
    yield from certos or duvidosos


# ------------------------------------------------------------------ data

MESES = "JANEIRO FEVEREIRO MARCO ABRIL MAIO JUNHO JULHO AGOSTO SETEMBRO OUTUBRO NOVEMBRO DEZEMBRO"
_MES = {nome: n for n, nome in enumerate(MESES.split(), start=1)}
_UNIDADES = (
    "ZERO UM DOIS TRES QUATRO CINCO SEIS SETE OITO NOVE DEZ ONZE DOZE TREZE QUATORZE QUINZE "
    "DEZESSEIS DEZESSETE DEZOITO DEZENOVE VINTE"
)
_NUMERO = {nome: n for n, nome in enumerate(_UNIDADES.split())}
_NUMERO |= {"PRIMEIRO": 1, "CATORZE": 14, "TRINTA": 30, "MIL": 1000}
_PALAVRA = rf"(?:{'|'.join(_NUMERO)})\b"
_EXTENSO = rf"{_PALAVRA}(?: (?:E )?{_PALAVRA})*"
_ENTRE_PARENTESES = r"(?: ?\([^)]*\))?,?"  # "20 dias (vinte), do mês de dezembro (12), do ano de"
DATA = re.compile(
    rf"(?<![\w/.])(?:(\d{{1,2}})[/.-](\d{{1,2}})[/.-](20\d\d)"
    rf"|(\d{{1,2}}|{_EXTENSO})[O°]?{_ENTRE_PARENTESES}(?: DIAS?{_ENTRE_PARENTESES} DO MES)?"
    rf" DE ({'|'.join(_MES)}){_ENTRE_PARENTESES} (?:DE|DO ANO DE) (20\d\d|{_EXTENSO}))(?!\d)"
)
OUTRO_FATO = re.compile(  # o que explica uma data que não é a da reunião
    r"\b(?:LEI|DECRETO|BALANC|DEMONSTRAC|EXERCICIO|(?<!DISTRIBUICAO DE )(?<!DISTRIBUICAO DOS )LUCRO"
    r"|APURAD|ENCERRAD|LEVANTAD|FIND[OA]|CONVOCA|EDITA|EDICO|PUBLICA|ANUNCI|AVISO"
    r"|INSTRUCAO|PORTARIA|VOTAC|AUDITORIA|REGISTR"
    r"|ARQUIV|CONTRATO|CONSTITUI|ALTERAC|NASC|PROCURAC|LAUDO|LAVRAD|IMPRESS|ASSINA|EXPEDI"
    r"|EMI(?:TID|SSAO)|CERTIFIC|PROTOCOL|VENC|MANDATO|ANTERIOR|ULTIM[OA]|PROXIM[OA])"
    r"|\b(?:A|DA|NA|PELA) ATA\b|\b(?:NA|PELA) (?:REUNIAO|ASSEMBLEIA)\b"
)
_EXPLICADA_DEPOIS = re.compile(  # "20/12/2025 (convocação)", "em 20/12/2025 foi publicado o edital"
    r" ?[(\u2013-][^).;,]{0,60}\)?| (?:FOI|FORAM) [^.;,]{0,60}"
)
_HORA_E_LOCAL = r"(?:HORA(?:RIO)?S?|LOCAL)"
_ROTULO = re.compile(  # "Data, hora e local:", e não "Data-base:"
    rf"\b(?:{_HORA_E_LOCAL}(?: ?,| E|/) ?)*(?:DATA|DIA)(?:(?: ?, ?| E |/){_HORA_E_LOCAL})*"
    r"(?: D[AE] (?:REUNIAO|ASSEMBLEIA|REALIZACAO|ATA))? ?"
    r"(?::|[.\u2013-](?= )|(?P<sem_sinal>(?<=LOCAL )))"
)
_QUANDO = re.compile(  # o fim do que antecede a data: "..., realizada às 10h do dia "
    r"(?:\b(?:FOI )?(?P<realizada>REALIZADAS?)\b,?)?"
    r"(?: ?\bAS (?:\d[\w:]*|[A-Z]+(?= HORAS))(?: HORAS)?,?)?"
    r" ?(?:(?P<em>EM|NO DIA|AOS?) |(?:DE|DO DIA|DIA) |[,\u2013-] ?)?$"
)
_PARA_DISTRIBUIR = conjunto("PARA APROVACAO DELIBERACAO SOBRE DISTRIBUICAO LUCROS DIVIDENDOS")
_CABECALHO = re.compile(  # acaba no nome, no CNPJ (já em branco) ou no NIRE da empresa
    r"(?:^|\b(?:LTDA|S[./]A|EIRELI|EPP|ME)\b|\bCNPJ\b(?:\W|MF\b|NO?\b)*|\bNIRE\b[^A-Z]*)\W*$"
)
_REUNIAO = re.compile(r"\b(?:REUNIAO|ASSEMBLEIAS?)\b")
_ORGAOS = conjunto("DIRETORIA CONSELHO")
_LOGO_DECIDEM = re.compile(  # "o sócio único, em 19/12/2025, às 10h, resolve"
    r",(?: AS [^,]{1,30},)? (?:REUNI(?:RAM|U)-SE OS? SOCI|RESOLVEM?\b|DECIDEM?\b|DELIBERAM?\b)"
)
_OUTRA_REUNIAO = re.compile(  # "a realizada em 05/05/2024 aprovou ..."
    r" (?!COMPARECE|REUNI)(?:FOI|[A-Z]+(?:OU|[EI]U|RAM))\b"
)
_CIDADE = re.compile(  # "Betim, 12 de dezembro de 2025, às 12h, na sede", e não "convocação, ..."
    r"(?!.*(?:C[AO]O|COES|MENTOS?|TURAS?|REUNIAO|ASSEMBLEIA|EDITAL|ANTERIOR)\b)"
    r"[A-Z .'/\u2013-]{3,40}, ?$"
)
_AS_NA_SEDE = re.compile(r",? AS \d[\w:]*(?: HORAS| HS?)?,? N[AO] SEDE\b")
_HORAS_DO_DIA = re.compile(r"(?:\d|H|HORAS?|MIN) DO DIA $")
_REUNIRAM_SE = re.compile(  # a reunião desta ata, e não "reuniram-se os diretores para preparar"
    rf"{NA_FRASE}{{0,300}}?\b(?:REUNI(?:RAM|U)\b(?!(?:-SE)? (?:OS?|AS?) (?:DIRETOR|COMI))"
    r"|REALIZ(?:OU|ARAM|AD[OA])(?:-SE)?(?:,[^,]{0,80},)?(?: A| ESTA| PRESENTE)*"
    r" (?:REUNIAO|ASSEMBLEIA)"
    r"|COMPARECE(?:U|RAM)\b"
    r"|(?:DELIBER(?:OU|ARAM)|DECIDI(?:U|RAM)|RESOLVE(?:U|RAM))\b(?!.{0,9} CONVOCA))"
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


def data(m: re.Match[str]) -> date | None:
    dia, mes, ano = m.group(1, 2, 3) if m.group(1) else m.group(4, 5, 6)
    try:
        lida = date(_inteiro(ano), _MES.get(mes) or int(mes), _inteiro(dia))
    except ValueError:  # 31 de fevereiro
        return None
    return lida if lida.year >= 2000 else None


def _linha(t: Texto, posicao: int) -> int:
    """Onde começa a linha desta posição."""
    return [0, *t.linhas][bisect_right(t.linhas, posicao)]


def _no_rotulo(t: Texto, m: re.Match[str]) -> int | None:
    """Onde começa o rótulo desta data ("Data, hora e local: ..."), se ela é a primeira dele."""
    rotulos = [*_ROTULO.finditer(t, max(0, m.start() - 220), m.start())]
    if not rotulos:
        return None
    entre = t[rotulos[-1].end() : m.start()]
    if rotulos[-1]["sem_sinal"] is not None and not (
        re.fullmatch(r"(?:NO DIA|EM|AOS?) ", entre)
        and re.search(
            r"(?:^|[\d.)\u2013-]) ?$", t[_linha(t, rotulos[-1].start()) : rotulos[-1].start()]
        )
    ):
        return None  # "informados a data e local em 20/12/2025"
    outra = _FIM_DA_FRASE.search(entre) or OUTRO_FATO.search(entre) or DATA.search(entre)
    outra = outra or re.search(r"\d ?(?:E|A|ATE|OU|[/\u2013-]) ?$", entre)  # "20 e 21/12/2025"
    return None if outra else rotulos[-1].start()


def _na_frase_da_reuniao(t: Texto, m: re.Match[str]) -> int | None:
    """Onde começa a frase que diz que a reunião foi nesta data. ``None`` se nenhuma diz."""
    linha = _linha(t, m.start())
    if _CIDADE.fullmatch(t, linha, m.start()) and _AS_NA_SEDE.match(t, m.end()):
        return linha
    frase = t.comeco(m.start())
    titulo = TITULO.search(t, frase, m.start())
    topo = titulo.end() if titulo else frase
    if OUTRO_FATO.search(t, topo, m.start()):
        return None
    depois = _REUNIRAM_SE.match(t, m.end())
    reuniram = depois and not re.search(
        rf"{OUTRO_FATO.pattern}|{DATA.pattern}|\b(?:DIRETOR|COMI(?:TE|SSAO))", depois[0]
    )
    # o cabeçalho não tem ponto: a frase da reunião pode começar em qualquer linha dele
    fecha = t.fecha(m.end())
    for inicio in [topo, *t.linhas_entre(topo, m.start())]:
        antes = t[inicio : m.start()].lstrip()
        if " DO MES DE " in m[0] or (_HORAS_DO_DIA.search(antes) and (fecha or reuniram)):
            return inicio  # "aos ... dias do mês de ..." já é a abertura de uma ata
        quando = _QUANDO.search(antes)
        if quando is None:
            continue
        nome, realizada = antes[: quando.start()], quando["realizada"]
        if not nome and quando["em"] and not realizada and reuniram:
            return inicio  # "Em 22/12/2025, na sede social, reuniram-se ..."
        if nome.endswith(",") and quando["em"] and _LOGO_DECIDEM.match(t, m.end()):
            return inicio
        no_titulo = titulo and inicio == topo  # "ata da reunião de sócios da Lúmen Ltda. de ..."
        permitidas = NO_TITULO | (_PARA_DISTRIBUIR if realizada else frozenset())
        uma_so = permitidas.issuperset(palavras(nome)) and len(_REUNIAO.findall(nome)) <= 1
        if no_titulo and uma_so and not _OUTRA_REUNIAO.match(t, m.end()):
            return inicio
        if fecha and no_titulo and _CABECALHO.search(nome) and (realizada or not quando["em"]):
            return inicio
        no_cabecalho = not nome and _CABECALHO.search(t[topo:inicio])
        orgao = _ORGAOS & {*palavras(nome)}  # "reunião de diretoria", numa ata de sócios, é outra
        desta = _REUNIAO.search(nome) and orgao.issubset(palavras(t[t.aberturas[0].start : inicio]))
        if fecha and realizada and (no_cabecalho or (uma_so and desta)):
            return inicio
    return None


def datas(t: Texto) -> Iterator[tuple[date | None, int, int]]:
    """A da reunião e, com ela, o que a põe em dúvida: outra data na abertura, sem explicação."""
    certas, soltas, anterior = [], [], 0
    for m in DATA.finditer(t):
        explicacao = _EXPLICADA_DEPOIS.match(t, m.end())
        if any(m.start() in abertura for abertura in t.aberturas) and not (
            explicacao and OUTRO_FATO.search(explicacao[0])
        ):
            rotulo = _no_rotulo(t, m)
            inicio = _na_frase_da_reuniao(t, m) if rotulo is None else rotulo
            perto = max(t.comeco(m.start()), m.start() - 80, anterior)
            if inicio is not None:
                certas.append((data(m), inicio, m.end()))
            elif not OUTRO_FATO.search(t, perto, m.start()):
                soltas.append((data(m), m.start(), m.end()))
        anterior = explicacao.end() if explicacao else m.end()
    if certas:
        yield from [*certas, *soltas]
