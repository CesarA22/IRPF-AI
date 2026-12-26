"""Ata que aprova a distribuição de lucros (#222): texto livre, lido pela frase.

A empresa, a data e o período dizem se os lucros ficam fora da tributação da Lei nº 15.270/2025;
quem compara com a lei é a V14 e a V15. Por isso, cada leitura pede uma evidência própria, e o que
poderia contradizê-la, sem explicação, leva a ata para revisão. A empresa e a data são lidas em
``ata_abertura``; o assunto e a aprovação, em ``ata_decisao``; aqui, o resto:

- **Período:** o último ano dos lucros. Um ano maior, depois dele na frase, precisa ser o do
  pagamento ou o da lei. Sem período, a ata continua lida.
- **Valor e forma de pagamento:** o total aprovado, nunca a parte de um sócio, e se é em parcela
  única ou parcelado. São informativos: na dúvida ficam de fora, sem revisão. Só o valor com letra
  no meio, do OCR, vai para revisão, como em todos os tipos.
- **Confiança:** a menor das linhas da frase. O texto todo precisa estar legível até o
  encerramento, porque uma recusa que não se lê muda a decisão.

A ata não tem ano-calendário a conferir.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import replace
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict

from irpf_ai.agents.extrator import ata_abertura
from irpf_ai.agents.extrator.ata_abertura import MESES, Texto, conjunto, palavras
from irpf_ai.agents.extrator.ata_decisao import (
    APURADOS,
    ATE_O_ANO,
    DISTRIBUICAO,
    DO_PAGAMENTO,
    DO_VALOR,
    ENTRE,
    EXERCICIO,
    LIGACAO,
    ORDINAL,
    REAIS,
    RECUSADA,
    REPARTE,
    Distribuicao,
    decisao,
    desta_reuniao,
    em_pauta,
    explicado,
    posta_em_duvida,
    sem_condicao,
    sem_extenso,
)
from irpf_ai.agents.extrator.leitura import (
    CNPJ,
    Linha,
    TextoCorrido,
    campo,
    corrompido,
    dinheiro,
)
from irpf_ai.agents.extrator.modelos import (
    LIMIAR_CONFIANCA,
    Ano,
    Cnpj,
    Dinheiro,
    Extracao,
    Valor,
)

TIPO = "TD-ATA-APROVACAO-LUCROS"
TITULO = ata_abertura.TITULO  # e o assunto: ``do_tipo``
NAO_APROVADA = "distribuição de lucros não aprovada"  # os motivos da revisão
SEM_APROVACAO = "aprovação da distribuição de lucros não encontrada ou com condição"
EMENDADA = "a ata tem uma emenda"
ILEGIVEL = f"texto da ata: confiança abaixo de {LIMIAR_CONFIANCA}"
NUMERICOS = ("valor_aprovado",)
IDENTIFICACAO = ("cnpj_empresa", "data_ata", "periodo_apuracao", "forma_pagamento")


class Esquema(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    cnpj_empresa: Cnpj
    data_ata: date
    periodo_apuracao: Ano | None = None  # o último ano dos lucros aprovados
    valor_aprovado: Dinheiro | None = None
    forma_pagamento: Literal["parcela_unica", "parcelado"] | None = None


# ------------------------------------------------------------------ período

_CITADOS = re.compile(
    r"\b(?:LUCROS?|DIVIDENDOS|RESULTADOS?"
    r"|(?P<balanco>(?:COM BASE|CONFORME|A VISTA)(?: EM| [ND]?[OA]S?)?"
    r" (?:BALANCO|BALANCETE|DEMONSTRACOES)))\b"
)
_ANO = re.compile(  # "2025", "31/12/2025", "12/2025" ou "DEZEMBRO/2025"
    rf"(?<![\w/.,-])(?:(?:\d{{1,2}}[/.-]){{1,2}}|(?:{MESES.replace(' ', '|')})/)?(20\d\d)"
    r"(?!\w|[/.,-]\d)"
)
_ANO_SOLTO = re.compile(r"(?<!\d)(?<!\d,)(20\d\d)(?!\d|[.,]\d)")  # em qualquer formato
_ASSUNTO_DO_ANO = re.compile(  # a palavra mais perto do ano diz de que ele é
    r"\b(?:(?P<outro>PAG(?:O|A)|PARCELA|PRESTAC|CREDIT|DISTRIBU|VENC|QUIT|TRANSFER|DISPONIB|PRAZO"
    r"|DEPOSIT|EXIGI|CRONOGRAMA|LEI\b|DECRETO|AOS (?:SOCI|ACION|QUOT|COT)\w+ (?:EM|N[OA]S?)\b)"
    r"|APURA|ACUMULAD|AUFERID|OBTID|GERAD|RELATIV|REFERENTE|CORRESPONDENTE|LEVANTAD|ENCERRAD|FINDO"
    r"|BALANC|DEMONSTRAC|LUCRO|DIVIDENDO|RESULTADO"
    r"|(?P<neutra>EXERCICIO|ANOS?\b|PERIODO|SEMESTRE|TRIMESTRE))"  # "pagos no exercício de 2026"
)
_DOS = re.compile(r"\b(?:D[EO]S?|AOS?|NOS) $")  # "à conta de lucros", e não "os lucros de 2021 já"


def _assunto_do_ano(trecho: str) -> Literal["pagamento ou lei", "apuração"] | None:
    citados = [*_ASSUNTO_DO_ANO.finditer(trecho)]
    if not citados:
        return None
    ultimo = next((m for m in reversed(citados) if not m["neutra"]), citados[-1])
    return "pagamento ou lei" if ultimo["outro"] else "apuração"


_EM = conjunto("EM NO NOS NA NAS")
_TEMPO = conjunto("EXERCICIO EXERCICIOS ANO ANOS PERIODO PERIODOS SEMESTRE TRIMESTRE MES")
_PELA_SOCIEDADE = (
    (LIGACAO - {"AO", "AOS"})
    | EXERCICIO
    | conjunto("PELA PELAS SOCIEDADE EMPRESA COMPANHIA OPERACOES")
)


def _liga_ao_ano(entre: list[str]) -> bool:
    """Entre os lucros e o ano há só palavras de apuração, e é ela que o ano completa: "lucros
    acumulados até 2025", e não "lucros acumulados no valor de R$ X em 2026"."""
    if entre == ["DE"] or (len(entre) == 3 and entre[0] == "DE" and entre[1] in MESES.split()):
        return True  # "lucros de 2024", "lucros de janeiro de 2026"
    if not entre or not ATE_O_ANO.issuperset(entre):
        return False
    # "a distribuição de lucros no exercício de 2026" pode ser o pagamento
    em = max((i for i, p in enumerate(entre) if p in _EM), default=None)
    do_tempo = em is not None and _TEMPO.issuperset(entre[em + 1 : em + 2])
    if do_tempo and not APURADOS & {*entre[:em]}:
        return False
    ultima = next((p for p in reversed(entre) if p not in LIGACAO - {"ATE"}), "")
    if ultima != "ATE":
        return ultima in APURADOS or ultima in EXERCICIO
    # "apurados pela sociedade até 2025", e não "acumulados aos sócios até 2028"
    apurados = max((i for i, p in enumerate(entre) if p in APURADOS), default=None)
    return apurados is not None and _PELA_SOCIEDADE.issuperset(entre[apurados + 1 :])


def _continua(trecho: str) -> bool:
    """O ano seguinte é do mesmo período: "2023, 2024 e até 30/11/2025", "01/01/2025 - 31/01/2026"."""
    entre, sinal = palavras(trecho), trecho.strip()[:1]
    if not entre:
        return re.sub(r"[\d/.]*$", "", trecho).strip() in (",", "-", "\u2013", "\u2014")
    liga = entre[0] in ("E", "A", "ATE", "AO", "AOS") or sinal in ("-", "\u2013", "\u2014")
    return liga and (LIGACAO | EXERCICIO | ORDINAL).issuperset(entre)


_PAUSA = re.compile(r"[,;](?!\d)|\(| E SERA(?:O)? PAG")


def _liga_a_outro_ano(t: Texto, inicio: int, fim: int) -> bool:
    m = _ANO.search(t, inicio, min(fim, inicio + 250))
    return m is not None and _liga_ao_ano(palavras(ENTRE.sub(" ", t[inicio : m.start()])))


_DO_TEMPO = (
    r"(?:ANOS?|EXERCICIOS?|PERIODOS?|MES(?:ES)?|BIMESTRE|TRIMESTRE|SEMESTRE"
    rf"|{MESES.replace(' ', '|')})"
)
_OUTRO_TEMPO = re.compile(  # "2025 e seguintes", "2025 mais o do mês passado", "2025 até hoje"
    rf"\b(?:{_DO_TEMPO}\b(?! ANTERIOR| (?:SOCIA(?:L|IS)|FINDO)\W*$)|HOJE\b|DIANTE\b"
    r"|SEGUINTES?\b(?! (?:TERMOS|FORMA|CONDICOES|PROPORC|VALOR|CRONOGRAMA))"
    r"|POSTERIOR|SUBSEQUENTE|FUTURO|VINDOURO|VIER|ATE (?:A |ESTA |A PRESENTE )DATA\b)"
)
_AGORA = re.compile(  # "lucros do exercício em curso"
    rf"\b(?:{_DO_TEMPO} (?:CORRENTE|VIGENTE|ATUAL|PRESENTE|EM CURSO|SEGUINTE)"
    rf"|(?:CORRENTE|VIGENTE|ATUAL|PRESENTE|PROXIMO|[ND]?ESTE) {_DO_TEMPO}|FUTUROS|QUE VIER)\b"
)


def _soma_outro_tempo(t: Texto, inicio: int, fim: int) -> int | None:
    """Onde, depois do período, a frase fala de outro tempo sem dizer o ano e antes de chegar ao
    pagamento ou à lei: não se sabe se os lucros vão até ele."""
    for m in _OUTRO_TEMPO.finditer(t, inicio, min(fim, inicio + 200)):
        if _assunto_do_ano(t[inicio : m.start()]) == "pagamento ou lei":
            return None
        if not re.match(r"[^,.;]{0,25}?\b20\d\d", t[m.start() : m.start() + 40]):
            return m.end()
    return None


def _periodo(t: Texto, inicio: int) -> tuple[int | None, int] | None:
    """O último ano do período dos lucros citados em ``inicio``, ``None`` se não é certo, e onde
    ele acaba. Depois dele, um ano maior na mesma frase é o do pagamento ou da lei, ou é dúvida."""
    fim = t.fim(inicio)
    if re.match(r"; E\b[^.;]{0,20}\b20\d\d", t[fim : fim + 30]):  # "em 2025; e em 2026"
        fim = t.fim(fim + 1)
    seguinte = _CITADOS.search(t, inicio, fim)  # "dividendos ..., à conta de lucros apurados em"
    limite = min(seguinte.start() if seguinte else fim, inicio + 250)
    m, solto = _ANO.search(t, inicio, limite), _ANO_SOLTO.search(t, inicio, limite)
    if solto is None:
        agora = _AGORA.search(t, inicio, min(limite, inicio + 80))
        pagos = agora and _assunto_do_ano(t[inicio : agora.start()]) == "pagamento ou lei"
        return (None, agora.end()) if agora and not pagos else None
    antes = ENTRE.sub(" ", t[inicio : solto.start()])
    certo = m and m.start(1) == solto.start() and ":" not in antes and _liga_ao_ano(palavras(antes))
    if not certo and _assunto_do_ano(antes) != "apuração":
        return None
    ultimo, acaba = int(solto[1]), solto.end()
    # os anos dos próximos lucros da frase são lidos com eles
    outros = _CITADOS.search(t, acaba, fim)
    fim = outros.start() if outros and _liga_a_outro_ano(t, outros.end(), fim) else fim
    for n in _ANO_SOLTO.finditer(t, acaba, fim):
        trecho = t[acaba : n.start()]
        if _assunto_do_ano(trecho) == "pagamento ou lei":
            continue
        if _continua(trecho):
            ultimo, acaba = max(ultimo, int(n[1])), n.end()
        elif int(n[1]) > ultimo:
            return None, n.end()  # "2025, inclusive janeiro de 2026": não é 2025
    if alem := _soma_outro_tempo(t, acaba, fim):
        return None, alem
    logo = _PAUSA.search(t, acaba, fim)
    certo = certo and explicado(t, acaba, logo.start() if logo else fim)
    return ultimo if certo else None, acaba


def _periodos(
    t: Texto,
    citadas: list[Distribuicao],
    desta_ata: list[Distribuicao],
    decididas: list[Distribuicao],
) -> Iterator[tuple[Valor | None, int, int]]:
    """Os dos lucros que cada distribuição desta ata cita, até o último ano. O de outros lucros ("os
    de 2021 já foram pagos") e o incerto da pauta só põem em dúvida, se são maiores ou os únicos."""
    dela: dict[Distribuicao, list[tuple[int | None, int, int]]] = {}
    outros: list[tuple[int, int]] = []
    for m in _CITADOS.finditer(t):
        if lido := _periodo(t, m.end()):
            frase = t.comeco(m.start())
            dona = next((d for d in citadas[::-1] if frase <= d.start() <= m.start()), None)
            liga = dona and (
                m.start() < dona.end() or m["balanco"] or _DOS.search(t[frase : m.start()])
            )
            if dona and liga and dona in desta_ata:
                dela.setdefault(dona, []).append((lido[0], m.start(), lido[1]))
            else:
                outros.append((m.start(), lido[1]))
    ultimo = 0
    for d, lidos in dela.items():
        incertos = [lido for lido in lidos if lido[0] is None]
        if incertos and d not in decididas:
            outros += [(inicio, fim) for _, inicio, fim in incertos]
            continue
        maior = max(lidos, key=lambda lido: lido[0] or 0)
        yield from incertos or [maior]
        ultimo = max(ultimo, maior[0] or 0)
    for inicio, fim in outros:
        anos = [int(ano) for ano in _ANO_SOLTO.findall(t[inicio:fim])]
        if not ultimo or any(ano > ultimo for ano in anos):
            yield None, inicio, fim


# ------------------------------------------------------------------ valor e forma de pagamento

_SO_DELE = re.compile(  # logo depois do valor: "R$ X por sócio", "R$ X mensais"
    r"/|,? ?(?:POR|(?:(?:A|EM|PARA) )?CADA|AO (?:MES|ANO|TRIMESTRE|SEMESTRE)|N[AO] (?:PRIMEIR|ULTIM)[AO]"
    r"|(?:MENSA|TRIMESTRA|SEMESTRA|ANUA)(?:L|IS))\b"
)
_DE_UMA_PARTE = re.compile(  # "30% de R$ X", "saldo de R$ X, dos quais serão distribuídos R$ Y"
    r"(?:% ?(?:\([^)]*\) ?)?|\b(?:SALDO|METADE|PARTE|FRACAO) )D[EO]S? $"
)
_LIQUIDO = re.compile(r"(?<!LUCRO )(?<!LUCROS )\bLIQUIDOS?\b")
_A_UM_SOCIO = re.compile(r"\b(?:AO?|PARA [AO]) (?:SOCI[OA]|ACIONISTA|QUOTISTA|COTISTA)\b(?! UNIC)")
_PARCELAS = re.compile(r"\b(?:PARCELAS|PRESTACOES|CADA)\b")
_FORMAS = {
    "parcela_unica": re.compile(
        r"\bPARCELA UNICA\b|\bUNIC[OA] (?:PAGAMENTO|PARCELA|VEZ)\b|\bPAGAMENTO UNICO\b"
        r"|\bA VISTA\b(?! (?:D[AEO]S?|OU)\b)"  # e não "à vista das demonstrações"
    ),
    "parcelado": re.compile(
        r"\bPARCELAS\b|\bPARCELAD[OA]S?\b(?! [AO]S? (?!PAGAMENTO))|\bPRESTACOES\b(?! DE CONTAS)"
    ),
}


def _total(t: Texto, d: Distribuicao) -> tuple[Valor, int, int] | None:
    """O valor da distribuição, se é o total: a frase não o liga a um sócio nem a outra coisa, e os
    outros valores dela o repartem ("cabendo R$ ... a cada sócio")."""
    fim = t.fim(d.end())
    valores = [*REAIS.finditer(t, t.comeco(d.start()), fim)]
    if not valores or valores[0].start() < d.start():
        return None
    total, outros = valores[0], valores[1:]
    reparte = REPARTE.search(t, total.end(), fim)
    ate = reparte.start() if reparte else fim
    antes, parcelas = palavras(t[d.start() : total.start()]), _PARCELAS.search(t, total.end(), ate)
    if (
        not DO_VALOR.issuperset(antes)
        or antes[-1:] == ["ATE"]  # é o teto
        or _DE_UMA_PARTE.search(t[d.start() : total.start()])
        or not DO_PAGAMENTO.issuperset(palavras(sem_extenso(t[total.end() : ate])))
        or _SO_DELE.match(t, total.end())
        or _A_UM_SOCIO.search(t, total.end(), ate)
        or _LIQUIDO.search(t, d.start(), ate)
        or (outros and outros[0].start() < (parcelas.start() if parcelas else ate))
    ):
        return None
    return dinheiro(total[1]), d.start(), total.end()


def _forma(t: Texto, d: Distribuicao) -> Iterator[tuple[Valor, int, int]]:
    """Como a distribuição será paga, dita na frase dela. Todas as formas da frase: mais de uma
    ("em parcela única ou em 4 parcelas") não diz qual é."""
    citadas = [
        (m.start(), m.end(), nome)
        for nome, padrao in _FORMAS.items()
        for m in padrao.finditer(t, d.end(), t.fim(d.end()))
    ]
    entre = t[d.end() : min(citadas)[0]] if citadas else ""
    if DO_PAGAMENTO.issuperset(palavras(sem_extenso(entre))):
        yield from ((nome, d.start(), fim) for _, fim, nome in citadas)


# ------------------------------------------------------------------ a ata toda

_RODAPE = re.compile(  # e o carimbo da assinatura eletrônica: caem no meio de uma frase
    r"\W*(?:PAGINA|PAG|FOLHAS?|FLS?)\b[ .:]*\d+(?: ?(?:DE|/) ?\d+)?\W*"
    r"|(?:DOCUSIGN ENVELOPE|D4SIGN|DOCUMENTO ASSINADO (?:ELETRONICA|DIGITAL)MENTE)\b.*"
)
_EMENDA = re.compile(r"\bEM TEMPO ?[:,]|\bERRATA\b|\bLEIA-SE\b|\bONDE SE LE\b")
_ENCERRAMENTO = re.compile(
    r"\bNADA MAIS (?:HAVENDO|A |PARA |FOI TRATAD)|\bENCERRAMENTO\b[^.;:]{0,40}:"
    r"|\bENCERRAD(?:A A (?:REUNI|ASSEMB)|OS OS TRABALHOS)|\bLAVR(?:OU-SE|AD[AO])\b[^.;]{0,60}\bATA\b"
)


_ANEXO = re.compile(r"\b(?:ANEXO|ESTATUTO|CONTRATO SOCIAL|CAPITULO|CLAUSULA|ART)\b")
_RESSALVA = 800  # "Observação: a distribuição fica condicionada a ...", ao pé da ata


def _fim_da_ata(t: Texto, encerramento: int) -> int:
    """Depois do encerramento ainda pode vir uma ressalva, e então o estatuto consolidado, que fala
    de lucros sem decidir nada."""
    linhas = t.linhas_entre(encerramento, encerramento + _RESSALVA)
    return next((i - 1 for i in linhas if _ANEXO.match(t, i)), encerramento + _RESSALVA)


def _sem_carimbo(ls: list[Linha]) -> list[Linha]:
    return [linha for linha in ls if not _RODAPE.fullmatch(linha.chave)]


def _sem_numeros(t: str, linhas: list[int]) -> Texto:
    """O texto sem o token do CPF e o CNPJ, no mesmo tamanho: um pedaço deles parece um ano."""
    return Texto.de(re.sub(rf"<CPF:[^>]*>|{CNPJ}", lambda m: " " * len(m[0]), t), linhas)


def do_tipo(ls: list[Linha]) -> bool:
    """Distribuir lucros é o assunto da ata: do título, da pauta ou da decisão, que pode vir bem
    depois, com muitos sócios qualificados."""
    t = _sem_numeros(" ".join(linha.chave for linha in _sem_carimbo(ls)), [])
    titulo = TITULO.search(t)
    if titulo is None or re.search(r"\b(?:MINUTA|RASCUNHO)\b", t[: titulo.end() + 200]):
        return False
    if not ata_abertura.e_ata(t, titulo):
        return False
    return any(
        not d["so_valor"] and (em_pauta(t, d, titulo.end()) or decisao(t, d))
        for d in DISTRIBUICAO.finditer(t, titulo.end())
    )


def extrair(ls: list[Linha], ext: Extracao) -> None:
    ls = _sem_carimbo(ls)
    corrido = TextoCorrido.de([replace(linha, texto=linha.chave) for linha in ls])
    t = _sem_numeros(corrido.texto, corrido.inicios)

    def linhas_da_frase(inicio: int, fim: int) -> range:
        return range(corrido.indice(inicio), corrido.indice(max(fim, t.fim(fim)) - 1) + 1)

    def registrar(
        nome: str,
        achados: Iterable[tuple[Valor | None, int, int]],
        motivo: str = "",
        incerto: str = "data ilegível",
    ) -> None:
        """O valor, quando é um só, com a menor confiança das linhas da frase, da evidência ao fim.
        ``motivo``: o da revisão, quando há mais de um; ``incerto``: o de um achado sem valor."""
        lidos: dict[Valor | None, tuple[float, Linha]] = {}
        for valor, inicio, fim in achados:
            confianca = min(ls[i].confianca for i in linhas_da_frase(inicio, fim))
            if valor not in lidos or confianca > lidos[valor][0]:
                lidos[valor] = confianca, ls[corrido.indice(fim - 1)]
        if len(lidos) == 1 and None not in lidos:
            [(valor, (confianca, linha))] = lidos.items()
            ext.registrar(nome, campo(valor, replace(linha, confianca=confianca)))
        elif lidos and motivo:
            ext.revisar(f"{nome}: {incerto if None in lidos else motivo}")

    diferentes = "ocorrências com valores diferentes"
    empresas = ata_abertura.cnpjs(Texto.de(corrido.texto, corrido.inicios))
    registrar(
        "cnpj_empresa", empresas, "mais de uma empresa possível", "mais de uma empresa possível"
    )
    registrar("data_ata", ata_abertura.datas(t), diferentes)

    titulo, reuniao = TITULO.search(t), ext.valor("data_ata")
    citadas = [*DISTRIBUICAO.finditer(t)]
    decisoes = {d: decisao(t, d) for d in citadas if desta_reuniao(t, d, reuniao)}
    aprovadas = [
        d for d, decidida in decisoes.items() if decidida == "aprova" and sem_condicao(t, d)
    ]
    desta_ata = [d for d in citadas if decisoes.get(d) or (titulo and em_pauta(t, d, titulo.end()))]
    periodos = _periodos(t, citadas, desta_ata, [d for d in decisoes if decisoes[d] == "aprova"])
    registrar("periodo_apuracao", periodos, diferentes, "último ano incerto")
    totais = [total for d in aprovadas if (total := _total(t, d))]
    if len(totais) == len(aprovadas):  # senão o valor é de uma parte ("adicionalmente, ...")
        registrar("valor_aprovado", totais)
    dos_valores = {i for d in desta_ata for i in linhas_da_frase(d.start(), d.end())}
    if any(corrompido(ls[i].texto) for i in dos_valores):
        ext.revisar("valor_aprovado: valor ilegível")
    registrar("forma_pagamento", (f for d in aprovadas for f in _forma(t, d)))

    if _EMENDA.search(t):  # "onde se lê 2025, leia-se 2026": nenhum campo é certo
        ext.campos.clear()
        ext.revisar(EMENDADA)
    decidida = max((d.end() for d in decisoes if decisoes[d]), default=0)
    encerramento = m.start() if (m := _ENCERRAMENTO.search(t, decidida)) else len(t)
    if RECUSADA.search(t):
        ext.revisar(NAO_APROVADA)
    elif not aprovadas or posta_em_duvida(t, aprovadas[0].end(), _fim_da_ata(t, encerramento)):
        ext.revisar(SEM_APROVACAO)
    corpo = ls[: corrido.indice(encerramento - 1) + 1]
    if any(linha.confianca < LIMIAR_CONFIANCA for linha in corpo):
        ext.revisar(ILEGIVEL)


def validar(ext: Extracao, ano_esperado: int | None) -> None:
    """Coerência, em código. O ano informado na ingestão não se aplica: a ata é atemporal."""
    data, periodo = ext.valor("data_ata"), ext.valor("periodo_apuracao")
    if isinstance(data, date) and isinstance(periodo, int) and periodo > data.year:
        ext.revisar("período dos lucros posterior à data da ata")
        del ext.campos["data_ata"], ext.campos["periodo_apuracao"]  # não se sabe qual está certo
