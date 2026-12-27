"""A abertura da ata (#222): de que empresa ela é e quando foi a reunião.

Numa ata, o título, a empresa e a data vêm em seguida. A leitura segue essa ordem e precisa entender
tudo o que está no caminho: com uma peça desconhecida antes da data ("Edital de convocação", "Sócia
pessoa jurídica"), não se sabe de quem é o CNPJ nem de que é a data.

- **Empresa:** o CNPJ do cabeçalho, se ele só tem uma empresa e nada a põe no papel de outra parte
  ("Sócia única: ..."), ou o que uma frase da abertura liga à empresa ("os sócios da ..., inscrita
  no CNPJ ..."). A empresa que é um escritório de contabilidade ou de advocacia vai para revisão: não
  se distingue do timbre de quem redigiu a ata.
- **Data:** a do título e a que vem logo depois do cabeçalho, num rótulo ("Data, hora e local: ...")
  ou na frase que abre a reunião ("Aos ... dias ..., reuniram-se"). Outra data na abertura precisa de
  explicação (a do balanço, a da convocação); sem ela, não se sabe qual é a da reunião.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from irpf_ai.agents.extrator import leitura
from irpf_ai.agents.extrator.ata_texto import (
    DATA,
    NA_FRASE,
    POR_EXTENSO,
    QUANTOS,
    Texto,
    data,
    segmento,
    segmentos,
    um_de,
)
from irpf_ai.agents.extrator.modelos import Valor

Achado = tuple[Valor | None, int, int]  # o que foi lido e o trecho que o diz

# ------------------------------------------------------------------ título

SOCIO = r"(?:SOCI[OA]|ACIONISTA|QUOTISTA|COTISTA)"
SOCIOS = rf"(?:{SOCIO}S?(?:\(S\))?)"
_ANTES_DA_CITADA = (
    "A DA NA PELA EM DE CONFORME COM E POR SE SEGUNDO SEGUE ANEXA VIDE UMA ESTA DESTA NESTA ESSA "
    "DESSA SUA PRESENTE REFERIDA MESMA ULTIMA AS DAS NAS"
)  # "conforme ata de ...", "segue anexa ata ...", "lavrou-se ata"
_CITADA = "".join(rf"(?<!\b{p} )" for p in _ANTES_DA_CITADA.split())
_TITULO = (
    rf"{_CITADA}\b(?:(?:ATA|(?:DELIBERACAO|RESOLUCAO|DECISAO)(?= D[EOA]S? SOCI[OA]S?\b)"
    r"|(?P<assembleia>ASSEMBLEIAS? GERA(?:L|IS)))\b"  # ou o edital dela: ``e_ata``
    r"|(?:TERMO|INSTRUMENTO)(?: PARTICULAR)? DE DELIBERACAO\b)"
)
TITULO = re.compile(_TITULO)
_LAVRADA = re.compile(r"\bLAVR\w+\b[^.;]{0,80}\bATA\b|\b(?:PRESENTE|ESTA) ATA\b")
_ACABA = re.compile(  # a abertura
    r"\bORDEM DO DIA\b|\bPAUTA\b|\bDELIBERAC(?:AO|OES) ?:|\bDELIBERACOES\b(?! D[EOA]S?\b)"
    r"|\b(?:DELIBER|APROV)(?:OU|ARAM)\b|\bAPROVAD[OA]S?\b(?! A ATA\b)|\b(?:DECIDI|RESOLVE)(?:U"
    r"|RAM)\b|\b(?:RESOLVE|DECIDE|DELIBERA)M?\b(?! LAVRAR)|\bNADA MAIS\b"
)
_OUTRA_ABERTURA = 1500  # a de um anexo que repete o título não chega ao estatuto que vem depois


def e_ata(t: str, titulo: re.Match[str]) -> bool:
    """O título já diz, ou é "Assembleia geral extraordinária" e o texto diz que a ata foi lavrada:
    o edital que a convoca tem o mesmo título."""
    return not titulo["assembleia"] or _LAVRADA.search(t) is not None


# ------------------------------------------------------------------ peças do cabeçalho

_N = r"(?:N(?:[.O°]|\.O)*(?!\w))"  # "nº", "n°", "N.º"
_ITEM = r"(?:\(?(?:\d{1,2}|[IVX]{1,4})(?:[.)]| ?[\u2013-]) ?)"
_PAPEIS = (  # de outra parte: "Sócia única: ...", "Interveniente anuente: ..."
    rf"(?:{SOCIO}|(?:CONTROLAD|INVESTID|ADMINISTRAD|GEST|PROCURAD|CRED|DEVED|GARANTID|FIAD|DETENT"
    r"|COMPRAD|VENDED|LOCAD|CONTAD|AUDIT|ESCRITURAD|INCORPORAD|SUCESS|FORNECED|OPERAD)OR(?:A|ES"
    r"|AS)?"
    r"|(?:CONTROLAD|INVESTID|REPRESENTAD|CONTRATAD|CONVIDAD|INTERESSAD|COLIGAD|INCORPORAD)[OA]S?"
    r"|(?:SUBSIDIARI|MANDATARI|USUFRUTUARI|PROPRIETARI|BENEFICIARI|CESSIONARI|LOCATARI|DEPOSITARI"
    r"|SIGNATARI)[OA]S?|(?:INTERVENI|ANU|REPRESENTA|CED|CONTRATA|PREST|PARTICIPA|REQUER|SOLICITA"
    r"|EMIT|AG|CLI|DECLARA)(?:E?NTES?)|AVALISTA|TITULAR(?:ES)?|BANCO|PARTES?|OUTR[OA]S?"
    r"|CUSTODIANTE)\b"
)
_FORA_DO_NOME = (
    r"(?:CNPJ|NIRE|INSCRIT|ENDERECO|SEDE|ATA|DATA|DIA|HORA|LOCAL|REALIZADA|REUNIAO|ASSEMBLEIA|AOS"
    r"|PRESEN(?:TES?|CAS?)|COMPARECE(?:RAM|U)|PARTICIPANTES?|POR|PEL[AO]S?|QUE|FOI|FORAM)\b"
)
_PALAVRA_DO_NOME = rf"(?!{_FORA_DO_NOME})[^\s|:;(),]+ "
_TIPO = r"(?:LTDA|LIMITADA|S[./ ]?A|S[./]?S|EIRELI|EPP|ME)\b\.?(?: ?[\u2013-]? ?(?:ME|EPP)\b)?"
_NOME = (  # até o tipo de sociedade, na mesma linha
    rf"(?P<nome>(?:{_PALAVRA_DO_NOME}){{1,10}}?)[\u2013-]? ?{_TIPO}"
)
_ONDE = (
    r"(?:SEDE|FILIAL|MATRIZ|RUA|R\.|AV\.?|AVENIDA|ALAMEDA|AL\.|PRACA|RODOVIA|ROD\.|ESTRADA|TRAVESSA"
    r"|BR|CIDADE|MUNICIPIO|ENDERECO|ESCRITORIO|SALA)(?!\w)"
)
_ENDERECO = (
    r"(?:(?:ENDERECO|SEDE)(?: SOCIAL)? ?:|COM SEDE\b|(?:SITUAD|LOCALIZAD|ESTABELECID|SEDIAD"
    r"|SIT)[AO]\b"
    rf"|(?!ESCRITORIO)(?:N[AO] )?{_ONDE})"
)
_CNPJ = (
    rf"(?:INSCRIT[AO] )?(?:NO )?CNPJ(?:[/-]M[FE])?(?: ?(?:SOB|O|{_N}))* ?[:\u2013-]? ?"
    rf"{leitura.CNPJ}"
)
_PECA = um_de(
    titulo=segmento(
        _TITULO,
        "REUNIAO ASSEMBLEIAS? GERA(?:L|IS) (?:EXTRA)?ORDINARIAS? AGO AGE AGOE CONSELHO "
        "ADMINISTRACAO "
        f"DIRETORIA {SOCIOS} UNIC[OA] TITULAR DELIBERACAO DECISAO RESOLUCAO APROVACAO SOBRE "
        r"EMPRESA(?!\s?:) "
        "DISTRIBUICAO LUCROS DIVIDENDOS SOCIEDADE EMPRESARIA SIMPLES LIMITADA INDIVIDUAL LTDA",
        rf"(?:{_N} ?\d+(?:/\d+)?|\d{{1,3}}/\d{{2,4}}(?!/))",
        r"(?:ANO )?20\d\d",
    )
    + r"(?: D[AEO]S?\b)?",
    sumario=r"LAVRADA(?: EM)? FORMA DE SUMARIO\b",
    assunto=r"(?:(?:DELIBERACAO|APROVACAO)\b)?(?: ?(?:SOBRE|D[EAO]S?|PARA) (?:[AO] )?)?"
    r"DISTRIBUICAO D[EO]S? LUCROS\b(?: E DIVIDENDOS\b)?",
    data=rf"(?P<realizada>(?:FOI )?REALIZADAS?,? )?(?P<de>(?:EM|[ND]?O DIA|AOS?|DE|DIA) )?"
    rf"(?={DATA.pattern})",
    cnpj=_CNPJ,
    cnpj_alheio=rf"CNPJ(?:[/-]M[FE])? D[AEO]S? {_PAPEIS}\D{{0,40}}{leitura.CNPJ}",
    registro=rf"(?:NIRE(?:/REGISTRO)?|OAB(?:/[A-Z]+)?|CRC(?:/[A-Z]+)?)\b(?: ?{_N})?[ "
    r":]*[\dA-Z./-]*\d",
    rotulo=r"(?:EMPRESA|SOCIEDADE|COMPANHIA|RAZAO SOCIAL|DENOMINACAO(?: SOCIAL)?|NOME EMPRESARIAL)"
    r" ?[:\u2013-]",
    papel=rf"(?:UNIC[OA] )?{_PAPEIS}(?: (?:{_PAPEIS}|(?:PESSOA|JURIDICA|RESPONSAVEL|ANUENTE"
    r"|UNIC[OA]"
    r"|MAJORITARI[OA]|MINORITARI[OA])\b))*"
    r"(?:(?P<socia_de>(?<!SUCESSORA)(?<!SUCESSOR) D[AEO]\b(?! [A-Z ]{1,20}:))|(?P<rotula> "
    r"?[:\u2013-]))?",
    redigida=r"(?:REDIGID|ELABORAD|PREPARAD|EMITID|GERAD)[OA] POR\b",
    tipo=segmento(
        rf"\(?(?:SOCIEDADE|COMPANHIA|CAPITAL|TIPO ?:|EMPRESA INDIVIDUAL|{_TIPO})",
        "EMPRESARIA SIMPLES LIMITADA UNIPESSOAL ANONIMA ACOES CAPITAL ABERT[OA] FECHAD[OA] "
        "AUTORIZADO RESPONSABILIDADE LTDA S[./]?A EIRELI",
    )
    + r"\)?",
    empresa=_NOME,
    endereco=_ENDERECO,
    apelido=r"\(\W?[A-Z]+\W?\)",
    pagina=r"\d{1,2}\b(?![./])",
    sem_tipo=rf"(?:{_PALAVRA_DO_NOME}){{0,7}}(?!{_FORA_DO_NOME})[^\s|:;(),]+,? (?=(?:TIPO ?: "
    rf"?{_TIPO} )?{_CNPJ})",
)
_PAPEL_NA_LINHA = re.compile(
    rf"(?<!DE )(?<!D[AO] )(?<!D[AO]S )(?<!E ){_PAPEIS}|(?<!DE )(?<!D[AO]S ){SOCIO}S\b"
)
_ENTRE_PECAS = re.compile(r"[\s.,;|\u2013\u2014_-]*")
_CEP = re.compile(r"\bCEP[ .:]*\d{2}\.?\d{3} ?[\u2212-]? ?\d{3}\b")
_NAO_E_ENDERECO = re.compile(rf"\b(?:{_PAPEIS}|LTDA|EIRELI|S[./]A\b|CNPJ|DATA\b|REUNI|HOLDING)")
_ESCRITORIO = re.compile(  # o timbre de quem redigiu a ata
    r"\b(?:CONTAB|CONTADOR|ADVOGAD|ADVOCACIA|ESCRITORIO|AUDITOR)"
)
_DE_OUTRA = re.compile(  # no começo do nome, qualquer papel ("Administradora X"); no meio, só estes
    rf"^{_PAPEIS}|\b(?:{SOCIO}S?|INTERVENIENTES?|ANUENTES?|REPRESENTAD[OA]S?|TITULAR(?:ES)?)\b"
)
_SECAO = re.compile(  # o que pode vir depois do cabeçalho
    rf"{_ITEM}?(?:DATA|DIA|HORA|HORARIO|LOCAL|PRESEN\w+|COMPARECE\w+|REUNI\w+|ORDEM DO DIA|PAUTA"
    r"|CONVOCACAO|MESA|DELIBER\w+|DECID\w+|RESOLVE\w*|APROVAD[OA]S?|ASSUNTOS?|QUORUM|DISTRIBUICAO"
    r"|EDITA(?:L|IS)|BALANCO|(?:EM|NO DIA|AOS?|AS) \d+H?|PEL[AO] PRESENTE"
    rf"|{SOCIO}S ?:|(?:OS? |AS? ){SOCIOS}\b(?! D[AEO]S?\b))(?!\w)"
)


@dataclass
class _Empresa:
    texto: str  # como o cabeçalho a chama, sem o tipo de sociedade
    outra: bool = False  # a que o texto põe no papel de outra parte, ou a que redigiu a ata
    cnpjs: list[Achado] = field(default_factory=list)

    @property
    def nome(self) -> frozenset[str]:
        """As palavras do nome. Em "Empresa A", a letra."""
        palavras = re.findall(r"[A-Z0-9]+", self.texto)
        comuns = {
            "A",
            "O",
            "E",
            "DE",
            "DA",
            "DO",
            "DOS",
            "DAS",
            "EMPRESA",
            "SOCIEDADE",
            "COMPANHIA",
        }
        letra = palavras[-1:] if len(palavras[-1:]) and len(palavras[-1]) == 1 else []
        return frozenset(palavras) - comuns | frozenset(letra)


@dataclass
class _Cabecalho:
    inicio: int
    fim: int  # onde a leitura parou: daqui em diante é a data, outra seção ou algo desconhecido
    corpo: int = 0  # o mesmo, ou o começo da linha, se parou no meio de uma frase
    titulo: bool = False
    entendido: bool = False
    empresas: list[_Empresa] = field(default_factory=list)
    datas: list[Achado] = field(default_factory=list)  # a do título

    @property
    def dela(self) -> list[_Empresa]:
        return [e for e in self.empresas if not e.outra]

    def frase(self, t: Texto) -> int:
        """De onde ler as frases da abertura: a que segue "Sócia:" fala da sócia."""
        aberto = self.empresas and self.empresas[-1].outra and not self.empresas[-1].texto
        return t.fim(self.fim) if aberto else self.fim


def _numero(m: re.Match[str]) -> str:
    """O CNPJ, que é o fim do que foi lido."""
    return leitura.digitos(m[0][-18:])


def _da_mesma(empresas: list[_Empresa]) -> bool:
    """São uma só: o nome curto ("Lúmen Ltda.") cabe no completo."""
    nomes = [e.nome for e in empresas]
    completo = max(nomes, key=len, default=frozenset())
    return all(nome <= completo for nome in nomes)


def _fim_do_endereco(t: Texto, inicio: int) -> int | None:
    """Até o CEP ou o fim da linha. ``None`` se o trecho fala de outra coisa."""
    cep = _CEP.search(t, inicio, inicio + 250)
    linha = next(iter(t.linhas_entre(inicio, len(t))), len(t) + 1) - 1
    fim = cep.end() if cep else linha
    return None if _NAO_E_ENDERECO.search(t, inicio, fim) else fim


def _cabecalho(t: Texto, inicio: int) -> _Cabecalho:
    """As peças que se seguem a partir daqui, até a primeira que não é do cabeçalho."""
    c = _Cabecalho(inicio, inicio)
    outra = False
    while True:
        entre = _ENTRE_PECAS.match(t, c.fim)
        aqui = entre.end() if entre else c.fim
        m = None if aqui == len(t) else _PECA.match(t, aqui)
        if m is None:
            break
        peca, fim = m.lastgroup, m.end()
        if peca == "titulo":
            c.titulo = True  # e não leva a linha seguinte, se ela é o papel de alguém: "Sócia"
            fim = next(
                (i - 1 for i in t.linhas_entre(aqui, fim) if _PAPEL_NA_LINHA.match(t, i)), fim
            )
        elif peca in ("empresa", "sem_tipo"):
            if t.quebra(m.start(), m.end() - 1) or (peca == "sem_tipo" and aqui not in t.comecos):
                break
            nome = m["nome"] or m[0]
            de_outra = _ESCRITORIO.search(nome) or _DE_OUTRA.search(nome)
            c.empresas.append(_Empresa(nome.strip(" ,"), outra or de_outra is not None))
        elif peca == "cnpj":
            if not c.empresas:
                c.empresas.append(_Empresa("", outra))
            c.empresas[-1].cnpjs.append((_numero(m), m.start(), m.end()))
        elif peca == "papel":
            segue = "," in t[c.fim : aqui] or aqui not in t.comecos
            if c.empresas and segue and not m["rotula"]:  # "..., CNPJ X, única sócia da Lúmen"
                c.empresas[-1].outra = True
            if outra := not (c.empresas and segue and m["socia_de"]):
                c.empresas.append(_Empresa("", outra))
        elif peca == "redigida":
            outra = True
        elif peca == "endereco":
            if (acaba := _fim_do_endereco(t, fim)) is None:
                break
            fim = acaba
        elif peca == "data":
            lida = DATA.match(t, fim)  # "realizada em ...", ou na linha do título
            do_titulo = m["realizada"] or m["de"] == "DE " or not t.quebra(c.fim - 1, aqui + 1)
            if not (c.titulo and do_titulo and lida) or outra or _da_reuniao(t, c.fim):
                break
            c.datas.append((data(lida), m.start(), lida.end()))
            fim = segmentos(t, lida.end(), len(t), _DEPOIS_DA_DATA)[1]
        c.fim = fim
    if len(c.empresas) > 1 and not (c.empresas[-1].texto or c.empresas[-1].cnpjs):
        c.empresas[-2].outra = True
    entre = _ENTRE_PECAS.match(t, c.fim)
    depois = entre.end() if entre else c.fim
    acabou = depois == len(t) or _SECAO.match(t, depois) or _da_reuniao(t, c.fim)
    c.entendido = c.titulo and bool(acabou)
    na_linha = acabou or depois in t.comecos or t.linha(c.fim) <= inicio
    c.corpo = c.fim if na_linha else t.linha(c.fim)  # "os sócios da X, CNPJ Y, | aprovaram ..."
    return c


# ------------------------------------------------------------------ data

_HORA = (
    rf"AS (?:\d[\w:]*|{QUANTOS})(?:{POR_EXTENSO}| ?\(\d[^)]*\))?"
    r"(?: ?(?:HORAS?|HRS?|HS?|MIN\w*)\b\.?)*(?: ?\(\d[^)]*\))?"
)
_ROTULO = re.compile(  # "I - Data, hora e local:", e não "Data-base:"
    rf"{_ITEM}?(?:(?:HORA(?:RIO)?S?|LOCAL)(?: ?,| E|/) ?)*(?:DATA|DIA)"
    r"(?:(?: ?, ?| E |/)(?:HORA(?:RIO)?S?|LOCAL))*(?: D[AE] (?:REUNIAO|ASSEMBLEIA|REALIZACAO|ATA))?"
    r"(?: ?[:.\u2013-](?= )|(?P<sem_sinal>(?= )))"
)
_ATE_A_DATA = re.compile(  # "reunião realizada às 10h do dia"
    r" ?(?:(?:(?P<reuniao>(?:A )?(?:PRESENTE )?(?:REUNIAO|ASSEMBLEIA GERAL(?: "
    r"(?:EXTRA)?ORDINARIA)?))(?: FOI)? )?REALIZADAS? )?"
    rf"(?P<hora>{_HORA},? )?(?P<em>(?:EM|[ND]?O DIA|DIA|AOS?) )?"
)
OUTRO_FATO = re.compile(  # o que explica uma data que não é a da reunião
    r"\b(?:LEI|DECRETO|BALANC|DEMONSTRAC|EXERCICIO|LUCRO|APURAD|ENCERRAD|LEVANTAD|FIND[OA]|CONVOCA"
    r"|EDITA|EDICO|PUBLICA|ANUNCI|AVISO|INSTRUCAO|PORTARIA|VOTAC|AUDITORIA|REGISTR|ARQUIV|CONTRATO"
    r"|CONSTITUI|ALTERAC|NASC|PROCURAC|LAUDO|LAVRAD|IMPRESS|ASSINA|EXPEDI|EMI(?:TID|SSAO)|CERTIFIC"
    r"|PROTOCOL|VENC|MANDATO|ANTERIOR|ULTIM[OA]|PROXIM[OA])|\b(?:A|DA|NA|PELA) ATA\b"
    r"|\b(?:NA|PELA) (?:REUNIAO|ASSEMBLEIA)\b"
)
_OS_SOCIOS = rf"(?:OS?|AS?) (?:UNIC[OA] )?{SOCIOS}\b"
_REUNIRAM_SE = (  # a reunião desta ata, e não a dos diretores nem a convocação dos sócios
    r"(?:(?:REUNI(?:RAM|U)(?:-SE)?+|REUNID[OA]S)\b(?=[ ,]*+(?:(?!(?:OS?|AS?) )|(?:TOD[OA]S "
    r")?(?:OS?|AS?) "
    rf"(?:{SOCIOS}|S(?:ENHOR|R|RA|RS)\w*|UNIC[OA]|TOTALIDADE|PRESENTES|ABAIXO|SEGUINTES"
    r"|TITULAR(?:ES)?|REPRESENTANTES)\b))"
    r"|(?:REALIZ(?:OU|ARAM)-SE|FOI REALIZADA|TEVE LUGAR|INSTALOU-SE)(?: A| ESTA| A PRESENTE)?"
    r" (?:REUNIAO|ASSEMBLEIA)\b(?! D[AEO]S? (?:DIRETOR|COMI|CONSELH))"
    r"|COMPARECE(?:RAM|U)\b|(?:(?:ESTANDO|FORAM) )?PRESENTES\b"
    rf"|{_OS_SOCIOS}(?=(?:(?!\b(?:FO(?:I|RAM)|SER(?:A|AO|EM)?|RECEB|CONVOC|TOMA|SOLICIT))"
    rf"{NA_FRASE}){{0,300}}?\b(?:REUNI|DELIBER|RESOLV|DECID|APROV)))"
)
# palavras de outra oração: "na sede social, não se reuniram", "..., foi expedido o edital pelo qual"
_OUTRA_ORACAO = (
    r"(?:NAO|NEM|SEM|QUE|QUA(?:L|IS)|CUJ[OA]S?|QUANDO|ONDE SE|APOS|DEPOIS|ANTES|HOJE|FALTA|HOUVE"
    r"|FO(?:I|RAM)|FICOU|SERIA|DEVERIAM?|DEVIAM?)\b"
)
_LUGAR = (  # texto livre, até o fim da frase, a reunião ou outra seção
    rf"(?:N[AO] (?:SUA |PROPRIA )?)?{_ONDE}(?:(?![ ,]*{_REUNIRAM_SE}|[ ,]+{_ITEM}(?:CONVOCACAO"
    r"|PRESENCA|MESA|ORDEM)"
    rf"|\b(?:CONVOCA|EDITA|PUBLICA|PRAZO|ANTERIOR|ULTIM[OA]|{_OUTRA_ORACAO})|{DATA.pattern})"
    rf"{NA_FRASE})*+"
)
_DEPOIS_DA_DATA = um_de(
    extenso=rf"{POR_EXTENSO}| ?\((?P<ano>20\d\d)\)",
    semana=r"\(?(?:SEGUNDA|TERCA|QUARTA|QUINTA|SEXTA)-FEIRA\)?|\(\d\d/\d\d/20\d\d\)",
    hora=_HORA,
    lugar=_LUGAR,
    modo=segmento(
        r"(?:DE|POR) (?:FORMA|MODO|MEIO|VIDEOCONFERENCIA)|VIRTUALMENTE|(?:NESTA|NA) CIDADE"
        r"|(?:SENDO )?CONSIDERADA (?:COMO )?REALIZADA",
        "(?:VIRTUA|DIGITA|PRESENCIA)(?:L|IS) REMOT[OA] HIBRID[OA] ELETRONIC[OA] VIDEOCONFERENCIA",
    ),
)
_FECHA = re.compile(rf"[ ,]*(?:[.;|]|$|{_REUNIRAM_SE})")
_ATE_O_LUGAR = re.compile(  # "local e data: na sede social, na Rua ..., em"
    rf" ?N[AO] {_ONDE}(?:(?!{OUTRO_FATO.pattern}|{DATA.pattern}|LTDA|S[./]A\b"
    rf"|CNPJ){NA_FRASE}){{0,250}}?,"
    r" (?:EM|NO DIA|AOS?) "
)
_CIDADE = re.compile(r" ?(?P<cidade>[A-Z]+(?: [A-Z]+){0,4})(?: ?[/,\u2013-] ?[A-Z]{2})?, ")
_EXPLICADA_DEPOIS = re.compile(  # "20/12/2025 (convocação)", "em 20/12/2025 foi publicado o edital"
    r" ?[(\u2013-][^).;,]{0,60}\)?| (?:FOI|FORAM) [^.;,]{0,60}"
)


def _e_cidade(t: Texto, nome: str) -> bool:
    """O texto a trata como cidade em outro lugar: "município de ...", ".../SP", "..., 5 de maio"."""
    n = re.escape(nome)
    citada = re.search(rf"\b(?:MUNICIPIO|CIDADE) DE {n}\b|\b{n} ?[/\u2013-] ?[A-Z]{{2}}\b", t)
    return citada is not None or len(re.findall(rf"\b{n}[^.;:]{{0,8}}, \d{{1,2}}[O°]? DE", t)) > 1


def _da_reuniao(t: Texto, p: int) -> Achado | None:
    """A data que vem logo depois do cabeçalho, num rótulo ou na frase que abre a reunião."""
    entre = _ENTRE_PECAS.match(t, p)
    inicio = entre.end() if entre else p
    rotulo = _ROTULO.match(t, inicio)
    if rotulo and rotulo["sem_sinal"] is not None and rotulo.end() + 1 not in t.comecos:
        return None  # "data e local informados em 20/12/2025"
    aqui = rotulo.end() if rotulo else inicio
    caminho = _ATE_A_DATA.match(t, aqui)
    lida = DATA.match(t, caminho.end()) if caminho else None
    certa = rotulo is not None
    if lida and caminho:
        certa |= bool(caminho["reuniao"] or caminho["hora"] or " DO MES DE " in lida[0])
        if not rotulo and not (caminho["em"] or caminho["reuniao"]):
            return None
    elif rotulo and (lugar := _ATE_O_LUGAR.match(t, aqui)):
        lida = DATA.match(t, lugar.end())
    elif (cidade := _CIDADE.match(t, aqui)) and _e_cidade(t, cidade["cidade"]):
        lida = DATA.match(t, cidade.end())
        certa |= bool(lida and re.match(rf",? {_HORA},? N[AO] SEDE\b", t[lida.end() :]))
    if lida is None:
        return None
    depois, _ = segmentos(t, lida.end(), len(t), _DEPOIS_DA_DATA)
    ano = next((m["ano"] for m in depois if m["ano"]), None)  # "dois mil e vinte e cinco (2025)"
    acaba = depois[-1].end() if depois else lida.end()
    fecha = _FECHA.match(t, acaba) or acaba + 1 in t.comecos
    reuniram = re.match(rf"[ ,]*{_REUNIRAM_SE}", t[acaba : acaba + 200])
    if not (reuniram or (certa and fecha)):
        return None
    certo = (dita := data(lida)) is not None and ano in (None, str(dita.year))
    return dita if certo else None, inicio, lida.end()


# ------------------------------------------------------------------ empresa, na frase

_LIGA = (
    r"(?:SEDE(?: SOCIAL)?|(?:(?:A )?(?:TOTALIDADE|INTEGRALIDADE) DO )?CAPITAL(?: SOCIAL)?|(?:OS "
    rf"|TODOS OS )?{SOCIO}S|(?:O )?UNIC[OA] {SOCIO}"
    rf"|(?:O |A )?{SOCIO} UNIC[OA])"
)
_DA_EMPRESA = re.compile(  # "na sede social da empresa X Ltda., inscrita no CNPJ sob o nº ..."
    rf"\b(?:{_LIGA} D[AEO] (?:(?:SOCIEDADE|EMPRESA|COMPANHIA),? )?|(?P<rotulo>(?:EMPRESA|SOCIEDADE"
    r"|COMPANHIA|RAZAO SOCIAL|DENOMINACAO(?: SOCIAL)?|NOME EMPRESARIAL) ?: ?))"
    rf"{_NOME}(?P<ate>(?: ?\((?:(?!CNPJ)[^)]){{0,60}}\))?"
    rf"(?:(?!CNPJ|:){NA_FRASE}){{0,250}}?){_CNPJ}"
)
_ATE_O_CNPJ = um_de(
    apelido=r"\((?:(?:A|O|DORAVANTE|DENOMINAD[AO]|SIMPLESMENTE) )*\W?[A-Z]+\W?\)",
    tipo=segmento(
        r"(?:SOCIEDADE|PESSOA|INSCRITA|COM INSCRICAO|SIMPLES)",
        "JURIDICA DIREITO PRIVADO CADASTRO NACIONAL MINISTERIO FAZENDA NUMERO EMPRESARIA LIMITADA "
        "SIMPLES UNIPESSOAL ANONIMA PESSOAS JURIDICAS LTDA",
    ),
    solto=r"(?:\(|[SN]OB?|NO|N[.O°]*)(?!\w)|[\u2013-]",
)
_ANTES_DA_EMPRESA = um_de(
    item=_ITEM,
    rotulo=r"(?:DATA|DIA|HORA|HORARIO|LOCAL|PRESENCAS?|E|CONVOCACAO)(?: ?[,:]| E\b)",
    quando=rf"(?:(?:EM|[ND]?O DIA|AOS?) )?{DATA.pattern}",
    hora=_HORA,
    reuniram=rf"{_REUNIRAM_SE}|{_OS_SOCIOS}",
    realizada=r"(?:(?:A )?(?:PRESENTE )?REUNIAO )?REALIZADA\b",
    todos=segmento(
        r"(?:REPRESENTANDO|REPRESENTANTES|(?:TITULAR|DETENTOR)(?:ES|AS?)?|A TOTALIDADE|100 ?%|NA)",
        f"TOTALIDADE INTEGRALIDADE CAPITAL SOCIAL SOCIEDADE {SOCIOS}",
    ),
)
_DEPOIS_DO_CNPJ = re.compile(  # a frase acaba ou segue com o endereço, a data ou os sócios
    rf" ?\)?(?: ?[.;:)\u2013-]|$|[ ,]*(?:(?:AQUI|NESTE ATO|E) )?(?:NIRE|{_ENDERECO}|{_REUNIRAM_SE}"
    rf"|{_OS_SOCIOS}"
    rf"|{_HORA}|(?:(?:EM|NO DIA|AOS?) )?{DATA.pattern}|A SABER|DORAVANTE|DENOMINAD|REGISTRAD|COM "
    r"(?:SEUS )?ATOS"
    r"|COM CONTRATO|COM NIRE|REPRESENTANDO))"
)


def _entendido(t: Texto, inicio: int, fim: int, padrao: re.Pattern[str]) -> bool:
    return segmentos(t, inicio, fim, padrao)[1] >= fim


def _na_frase(t: Texto, inicio: int, fim: int) -> Iterator[_Empresa]:
    """A empresa que uma frase da abertura apresenta com o CNPJ, se a frase foi entendida."""
    for m in _DA_EMPRESA.finditer(t, inicio, fim):
        if _ESCRITORIO.search(m["nome"]) or re.search(rf"\b{_PAPEIS}", m["nome"]):
            continue
        antes, chegou = segmentos(t, max(inicio, t.comeco(m.start())), m.start(), _ANTES_DA_EMPRESA)
        if chegou < m.start() or (m["rotulo"] and any(a.lastgroup == "reuniram" for a in antes)):
            continue  # "Presentes: Razão social: ...": é a de quem compareceu
        ate = re.sub(rf"{_ENDERECO}.*?(?=\bINSCRIT|$)", " ", m["ate"])  # "com sede na ..., CEP ..."
        if _NAO_E_ENDERECO.search(m["ate"]) or not _entendido(
            Texto.de(ate, []), 0, len(ate), _ATE_O_CNPJ
        ):
            continue
        depois = _DEPOIS_DO_CNPJ.match(t, m.end()) or (
            m.end() + 1 in t.comecos and _SECAO.match(t, m.end() + 1)
        )
        if depois:
            yield _Empresa(m["nome"].strip(), cnpjs=[(_numero(m), m.start("nome"), m.end())])


# ------------------------------------------------------------------ a abertura


_NO_LUGAR = "SOCIEDADE"


@dataclass(frozen=True)
class Abertura:
    cnpjs: list[Achado]
    datas: list[Achado]
    corpo: int  # onde começa o que vem depois do cabeçalho
    nomes: list[str]  # os da empresa da ata

    def sem_o_nome(self, t: str) -> str:
        """O texto com "SOCIEDADE" no lugar do nome dela, do mesmo tamanho."""
        nomes = "|".join(re.escape(n) for n in sorted(self.nomes, key=len, reverse=True) if n)
        if not nomes:
            return t
        padrao = rf"\b(?:{nomes})(?!\w)(?:,? ?[\u2013-]? ?{_TIPO})?"
        return re.sub(padrao, lambda m: _NO_LUGAR.ljust(len(m[0])) if len(m[0]) > 8 else m[0], t)


def ler(t: Texto) -> Abertura:
    """A do começo do texto ou, se antes do título há um timbre, a do título. Outra ata no mesmo
    arquivo também conta: com outra empresa ou outra data, não se sabe de qual se trata."""
    cnpjs: list[Achado] = []
    datas: list[Achado] = []
    soltas: list[Achado] = []
    nomes: list[str] = []
    corpo = lido = 0
    for inicio in dict.fromkeys([0, *(t.linha(m.start()) for m in TITULO.finditer(t))]):
        if inicio and inicio < lido:
            continue
        c = _cabecalho(t, inicio)
        acaba = _ACABA.search(t, c.fim)
        if not c.titulo or (corpo and acaba is None):
            continue  # o timbre, ou o nome do arquivo na página das assinaturas
        fim = acaba.start() if acaba else len(t)
        fim = min(fim, inicio + _OUTRA_ABERTURA) if corpo else fim
        corpo, lido = corpo or c.corpo, max(c.fim, lido)
        antes = _cabecalho(t, 0) if inicio and not cnpjs else c  # o timbre pode ser o da empresa
        dela = [*c.dela, *(antes.dela if antes is not c else [])]
        apresentadas = [*(dela if c.entendido else []), *_na_frase(t, c.frase(t), fim)]
        uma_so = _da_mesma([*dela, *apresentadas])
        cnpjs += [(n if uma_so else None, i, f) for e in apresentadas for n, i, f in e.cnpjs]
        nomes += [e.texto for e in [*dela, *apresentadas] if uma_so]
        do_titulo = c.datas if c.entendido else []
        reuniao = _da_reuniao(t, c.fim)
        certas = [*do_titulo, *([reuniao] if reuniao else [])]
        datas += certas
        soltas += _sem_explicacao(t, inicio, fim, certas)
    return Abertura(cnpjs, [*datas, *soltas] if datas else [], corpo, nomes)


def _sem_explicacao(t: Texto, inicio: int, fim: int, certas: list[Achado]) -> Iterator[Achado]:
    """As outras datas da abertura, se nada perto delas diz que são de outro fato."""
    anterior = inicio
    lidas = {acaba for _, _, acaba in certas}
    for m in DATA.finditer(t, inicio, fim):
        explicacao = _EXPLICADA_DEPOIS.match(t, m.end())
        perto = max(t.comeco(m.start()), m.start() - 80, anterior)
        if (
            m.end() not in lidas
            and not (explicacao and OUTRO_FATO.search(explicacao[0]))
            and not OUTRO_FATO.search(t, perto, m.start())
        ):
            yield data(m), m.start(), m.end()
        anterior = explicacao.end() if explicacao else m.end()
