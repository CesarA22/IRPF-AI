"""Ata que aprova a distribuição de lucros (#222): texto livre, lido pela frase.

A empresa, a data e o período dizem se os lucros ficam fora da tributação da Lei nº 15.270/2025;
quem compara com a lei é a V14 e a V15. Por isso, cada leitura pede uma evidência própria, e a frase
que não se entende por inteiro leva a ata para revisão. A empresa e a data são lidas em
``ata_abertura``; o assunto e a aprovação, em ``ata_decisao``; aqui, o resto:

- **Período:** o último ano dos lucros. O que não foi entendido na frase, se fala de tempo, põe o ano
  em dúvida; e outra frase que dá aos lucros um ano maior, também. Sem período, a ata continua lida.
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
from itertools import pairwise, takewhile
from typing import Literal

from pydantic import BaseModel, ConfigDict

from irpf_ai.agents.extrator import ata_abertura
from irpf_ai.agents.extrator.ata_abertura import SOCIO, Achado
from irpf_ai.agents.extrator.ata_decisao import (
    RECUSADA,
    Decisao,
    Distribuicao,
    decisao,
    distribuicoes,
    em_pauta,
    posta_em_duvida,
    sem_pessoas,
)
from irpf_ai.agents.extrator.ata_texto import MESES, REAIS, Texto
from irpf_ai.agents.extrator.leitura import (
    CNPJ,
    DINHEIRO,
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

_ANOS = re.compile(r"(?<!\d)(?<!\d,)(20\d\d)(?!\d|[.,]\d)")  # em qualquer formato
_FORA_DO_TEMPO = re.compile(rf"{REAIS}|\d+(?:,\d+)? ?%")
# o que não se entendeu fala de tempo: "e do mês passado", "e 1T26", "até hoje"
_TEMPO = re.compile(
    r"\d|\b(?:ANOS?|EXERCICIOS?|PERIODOS?|MES(?:ES)?|(?:BI|TRI|SE)MESTRES?"
    rf"|{'|'.join(MESES.split())}"
    r"|DOIS MIL|ATE|HOJE|DATA|DIANTE|SEGUINTES?|CORRENTES?|VIGENTES?|ATUA(?:L|IS)|FUTUR[OA]S?"
    r"|VINDOUR[OA]S?|POSTERIOR(?:ES)?|SUBSEQUENTES?|PROXIM[OA]S?|VIER(?:EM)?|FOREM|APURAD[OA]S?"
    r"|APURAR)\b"
)
# "do exercício em curso"; "anteriores a 2026" não diz qual é o último
_SEM_ANO = re.compile(r"\b(?:CURSO|CORRENTE|VIGENTE|ATUAL)\b(?!.*20\d\d)")
_ANTES_DO_ANO = re.compile(r"\bANTERIORES (?:A|AO)\b")
_E_MAIS = re.compile(r"[.;] ?(?:E|A|ATE|BEM COMO) [^.;]{0,30}20\d\d")  # "... de 2025. E 2026"
_CITADOS = re.compile(
    r"\b(?:LUCROS?|DIVIDENDOS|RESULTADOS?|(?P<balanco>BALANC(?:OS?|ETES?)|DEMONSTRACOES))\b"
)
_ASSUNTO_DO_ANO = re.compile(  # a palavra mais perto do ano diz de que ele é
    r"\b(?:(?P<outro>PAG(?:O|A)|PARCELA|PRESTAC|CREDIT|DISTRIBU(?!ICAO E D)|VENC|QUIT|TRANSFER"
    r"|DISPONIB|PRAZO|DEPOSIT|EXIGI|CRONOGRAMA|LEI\b|DECRETO|A PARTIR|TRIBUT)"
    r"|APURA|ACUMULAD|AUFERID|OBTID|GERAD|RELATIV|REFERE|CORRESPONDENTE|LEVANTAD|ENCERRAD|FINDO"
    r"|BALANC|DEMONSTRAC|EXERCICIO|ANOS?\b|PERIODO|(?:TRI|SE)MESTRE|LUCRO|DIVIDENDO|RESULTADO)"
)
_LOGO = re.compile(r" (?:D[EO]S?|EM|ATE) (?:(?:\d{1,2}[O°]? DE )?[A-Z]+ DE )?(?:\d{1,2}[/.-]){0,2}")


def _sem_fim(d: Distribuicao) -> bool:
    """ "Apurados a partir de 2025". Com vírgula, é de quando se paga."""
    return any(
        a.lastgroup == "periodo" and not _ANOS.search(a[0]) and b.start() == a.end() + 1
        for a, b in pairwise(d.lidos)
        if b[0].startswith("A PARTIR")
    )


def _periodo(d: Distribuicao) -> Achado | None:
    """O último ano dos lucros desta distribuição. ``None`` no lugar dele se não é certo."""
    tempos = d.segmentos("periodo")
    do_periodo = [m for m in tempos if _ANOS.search(m[0])]
    da_base = [m for m in d.segmentos("base", "conta") if _ANOS.search(m[0])]
    ditos = do_periodo or da_base
    resto = _FORA_DO_TEMPO.sub(" ", d.resto)
    if ditos and not _TEMPO.search(resto):
        ultimo = max(int(ano) for m in ditos for ano in _ANOS.findall(m[0]))
        # "de 2025, conforme balanço de 31/01/2026"; "de 2025 e de janeiro"; "de 2024 e do ano em curso"
        incerto = (
            any(int(ano) > ultimo for m in da_base for ano in _ANOS.findall(m[0]))
            or any(m.start() > ditos[-1].start() and _TEMPO.search(m[0]) for m in tempos)
            or any(_SEM_ANO.search(m[0]) or _ANTES_DO_ANO.search(m[0]) for m in tempos)
        )
        return None if incerto else ultimo, d.inicio, ditos[-1].end()
    return (None, d.inicio, d.fim) if ditos or _ANOS.search(resto) or _sem_fim(d) else None


def _periodos(t: Texto, decisoes: dict[Distribuicao, Decisao | None]) -> Iterator[Achado]:
    """Os das distribuições desta ata. Uma decisão que não se entendeu ("os sócios da controlada
    aprovaram ...") ou uma frase com palavras soltas não basta para dar o ano: só confirma o de
    outra ou o põe em dúvida. A dúvida da pauta cede ao que foi aprovado, e um ano maior noutra
    frase sobre lucros ("os de 2026 também serão distribuídos") a põe de volta."""
    desta_ata = [d for d, dita in decisoes.items() if dita or em_pauta(t, d)]
    lidos = [(d, lido) for d in desta_ata if (lido := _periodo(d))]
    certos = [
        lido
        for d, lido in lidos
        if lido[0] is not None and decisoes[d] != "incerta" and d.sem_palavra_solta
    ]
    anos = {ano for ano, _, _ in certos}
    yield from certos
    for d, (ano, inicio, fim) in lidos:
        if ano not in anos and (decisoes[d] or not certos):
            yield None, inicio, fim
    ultimo = max((int(str(ano)) for ano, _, _ in certos), default=0)
    yield from ((None, d.inicio, d.fim) for d, _ in lidos if _E_MAIS.match(t, d.fim))
    for m in _CITADOS.finditer(t, t.corpo):
        if any(d.inicio <= m.start() < d.fim for d in desta_ata) or (m["balanco"] and not ultimo):
            continue
        for dito in _ANOS.finditer(t, m.end(), min(t.fim(m.end()), m.end() + 250)):
            antes = t[m.end() : dito.start()]
            assuntos = [*_ASSUNTO_DO_ANO.finditer(antes)]
            dos_lucros = (
                not assuntos[-1]["outro"] if assuntos else m["balanco"] or _LOGO.fullmatch(antes)
            )
            if int(dito[1]) > ultimo and dos_lucros:
                yield None, m.start(), dito.end()


# ------------------------------------------------------------------ valor e forma de pagamento

_A_UM_SOCIO = rf"\b(?:AO?|PARA [AO]) {SOCIO}\b(?! UNIC)"
_NAO_E_O_TOTAL = {  # "a cada sócio"; "adicional de R$ X"; "R$ X, a pagar por mês", "a pagar à sócia A"
    "destinatario": re.compile(rf"{_A_UM_SOCIO}|\bCADA\b"),
    "tipo": re.compile(r"\b(?:ADICIONA|COMPLEMENTAR)"),
    "pagamento": re.compile(
        rf"{_A_UM_SOCIO}|\bPOR (?:MES|ANO|TRIMESTRE|SEMESTRE|{SOCIO})\b|/ ?(?:MES|ANO)\b"
    ),
}
_OU = re.compile(r"\bOU\b|\bA PRAZO\b")
_FORMAS = {
    "parcela_unica": re.compile(
        r"\bPARCELA UNICA\b|\bUNIC[OA] (?:PAGAMENTO|PARCELA|VEZ)\b|\bPAGAMENTO UNICO\b|\bA VISTA\b"
    ),
    "parcelado": re.compile(r"\bPARCELAS\b|\bPARCELAD[OA]S?\b|\bPRESTACOES\b"),
}


_DO_QUE_SE_DISTRIBUI = ("acao", "tipo", "modo", "destinatario", "proporcao", "agora", "empresa")
_DOS_LUCROS = (*_DO_QUE_SE_DISTRIBUI, "lucros", "dividendos", "resultado", "periodo")
_SO_PARTE = re.compile(r"%|\b(?:PARTE|PARCELA|SALDO|PARCIA(?:L|IS))\b")
_DE_ONDE_SAI = re.compile(r"\b(?:RESERVAS?|A CONTA)\b")
_QUANTIA = re.compile(r"\b(?:VALOR|MONTANTE|TOTAL|IMPORTANCIA|QUANTIA)\b")


def _do_distribuido(antes: list[re.Match[str]], valor: re.Match[str]) -> bool:
    """O valor é o do que se distribui, e não o do lucro ("50% do lucro de R$ X"), o da reserva ("à
    conta da reserva de R$ X"), o de uma parcela nem o do que já foi pago."""
    if all(m.lastgroup in _DO_QUE_SE_DISTRIBUI for m in antes):
        return True  # "a distribuição de R$ X, 50% dos lucros"
    if any(m.lastgroup in ("lucros", "tipo") and _SO_PARTE.search(m[0]) for m in antes):
        return False
    vizinho = antes[-1]
    if vizinho.lastgroup in _DOS_LUCROS and not _DE_ONDE_SAI.search(vizinho[0]):
        return True
    # "à conta de lucros acumulados, no valor de R$ X", mas não "considerando o saldo de R$ X"
    a_parte = "," in valor.string[vizinho.end() : valor.start()] and _QUANTIA.search(valor[0])
    citado = vizinho.lastgroup in ("lei", "base", "conta", "lucros")
    return citado and "CONSIDERANDO" not in vizinho[0] and bool(a_parte)


def _total(d: Distribuicao) -> Achado:
    """O valor da distribuição, se é o total: o único antes de a frase o repartir ("cabendo R$ ... a
    cada sócio"), e não ligado a uma parcela nem a um sócio."""
    antes = [*takewhile(lambda m: m.lastgroup != "rateio", d.lidos)]
    valores = [i for i, m in enumerate(antes) if m.lastgroup == "valor"]
    de_parte = any(m.lastgroup in ("parte", "de_cada", "pessoa") for m in antes) or any(
        padrao.search(m[0]) for tipo, padrao in _NAO_E_O_TOTAL.items() for m in d.segmentos(tipo)
    )
    if len(valores) != 1 or de_parte or not d.entendida:
        return None, d.inicio, d.fim
    [i] = valores
    if not _do_distribuido(antes[:i], antes[i]):
        return None, d.inicio, d.fim
    lido = re.search(DINHEIRO, antes[i][0])
    return lido and dinheiro(lido[0]), d.inicio, antes[i].end()


def _forma(d: Distribuicao) -> Achado:
    """Mais de uma ("em parcela única ou em 4 parcelas") não diz qual é."""
    ditas = {
        nome: m.start() + dita.end()
        for m in d.segmentos("pagamento")
        for nome, padrao in _FORMAS.items()
        if (dita := padrao.search(m[0]))
    }
    alternativa = any(_OU.search(m[0]) for m in d.segmentos("pagamento"))
    if len(ditas) != 1 or alternativa or not d.entendida:
        return None, d.inicio, d.fim
    [(forma, fim)] = ditas.items()
    return forma, d.inicio, fim


# ------------------------------------------------------------------ a ata toda

_RODAPE = re.compile(  # e o carimbo da assinatura eletrônica: caem no meio de uma frase
    r"\W*(?:PAGINA|PAG|FOLHAS?|FLS?)\b[ .:]*\d+(?: ?(?:DE|/) ?\d+)?\W*"
    r"|(?:DOCUSIGN ENVELOPE|D4SIGN|DOCUMENTO ASSINADO (?:ELETRONICA|DIGITAL)MENTE)\b.*"
)
_EMENDA = re.compile(r"\bEM TEMPO ?[:,]|\bERRATA\b|\bLEIA-SE\b|\bONDE SE LE\b")
_ENCERRAMENTO = re.compile(
    r"\bNADA MAIS (?:HAVENDO|A |PARA |FOI TRATAD)|\bENCERRAMENTO\b[^.;:]{0,40}:"
    r"|\bENCERRAD(?:A A (?:REUNI|ASSEMB)|OS OS TRABALHOS)|\bLAVR(?:OU-SE"
    r"|AD[AO])\b[^.;]{0,60}\bATA\b"
)


_ANEXO = re.compile(r"\b(?:ANEXO|ESTATUTO|CONTRATO SOCIAL|CAPITULO|CLAUSULA|ART)\b")
_RESSALVA = 800  # "Observação: a distribuição fica condicionada a ...", ao pé da ata


def _fim_da_ata(t: Texto, encerramento: int) -> int:
    """Depois do encerramento ainda pode vir uma ressalva, e então o estatuto consolidado, que fala
    de lucros sem decidir nada."""
    linhas = t.linhas_entre(encerramento, encerramento + _RESSALVA)
    return next((i - 1 for i in linhas if _ANEXO.match(t, i)), encerramento + _RESSALVA)


_SO_NUMERO = re.compile(r"\W*(\d{1,3})(?: ?(?:DE|/) ?\d{1,3})?\W*")


def _sem_carimbo(ls: list[Linha]) -> list[Linha]:
    def carimbo(i: int) -> bool:
        numero = _SO_NUMERO.fullmatch(ls[i].chave)
        na_borda = not 0 < i < len(ls) - 1 or ls[i - 1].pagina != ls[i + 1].pagina
        da_pagina = numero is not None and na_borda and int(numero[1]) == ls[i].pagina
        return da_pagina or _RODAPE.fullmatch(ls[i].chave) is not None

    return [linha for i, linha in enumerate(ls) if not carimbo(i)]


_RASCUNHO = re.compile(r"\b(?:MINUTA|RASCUNHO)\b(?! D[AEO]S? (?!ATA\b|\d))")  # "minuta do contrato"


def do_tipo(ls: list[Linha]) -> bool:
    """Distribuir lucros é o assunto da ata: do título, da pauta ou da decisão, que pode vir bem
    depois, com muitos sócios qualificados."""
    _, t, _ = _textos(_sem_carimbo(ls))
    titulo = TITULO.search(t)
    if titulo is None or _RASCUNHO.search(t, 0, titulo.end() + 200):
        return False
    return ata_abertura.e_ata(t, titulo) and any(
        d.inicio > titulo.start() and d.de_lucros and (em_pauta(t, d) or decisao(t, d, None))
        for d in distribuicoes(t)
    )


def _textos(ls: list[Linha]) -> tuple[TextoCorrido, Texto, ata_abertura.Abertura]:
    """O texto corrido; o mesmo sem os nomes e os números da empresa e das pessoas, que não mudam a
    decisão (e um pedaço de um número parece um ano); e o que a abertura diz."""
    corrido = TextoCorrido.de([replace(linha, texto=linha.chave) for linha in ls])
    abertura = ata_abertura.ler(Texto.de(corrido.texto, corrido.inicios))
    sem_numeros = re.sub(rf"<CPF:[^>]*>|{CNPJ}", lambda m: " " * len(m[0]), corrido.texto)
    t = Texto.de(sem_pessoas(abertura.sem_o_nome(sem_numeros)), corrido.inicios)
    t.corpo = abertura.corpo
    return corrido, t, abertura


def extrair(ls: list[Linha], ext: Extracao) -> None:
    ls = _sem_carimbo(ls)
    corrido, t, abertura = _textos(ls)

    def linhas_da_frase(inicio: int, fim: int) -> range:
        return range(corrido.indice(inicio), corrido.indice(max(fim, t.fim(fim)) - 1) + 1)

    def registrar(
        nome: str, achados: Iterable[Achado], motivo: str = "", incerto: str = "data ilegível"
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

    diferentes, empresas = "ocorrências com valores diferentes", "mais de uma empresa possível"
    registrar("cnpj_empresa", abertura.cnpjs, empresas, empresas)
    registrar("data_ata", abertura.datas, diferentes)

    citadas = distribuicoes(t)
    decisoes = {d: decisao(t, d, ext.valor("data_ata")) for d in citadas}
    decididas = [d for d in citadas if decisoes[d]]
    aprovadas = [d for d in citadas if decisoes[d] == "aprova"]
    registrar("periodo_apuracao", _periodos(t, decisoes), diferentes, "último ano incerto")
    # informativos: só entram se toda distribuição decidida foi aprovada e os diz
    for nome, ler in (("valor_aprovado", _total), ("forma_pagamento", _forma)):
        registrar(nome, map(ler, decididas) if aprovadas == decididas else ())
    desta_ata = [d for d in citadas if decisoes[d] or em_pauta(t, d)]
    dos_valores = {i for d in desta_ata for i in linhas_da_frase(d.inicio, d.fim)}
    if any(corrompido(ls[i].texto) for i in dos_valores):
        ext.revisar("valor_aprovado: valor ilegível")

    if _EMENDA.search(t):  # "onde se lê 2025, leia-se 2026": nenhum campo é certo
        ext.campos.clear()
        ext.revisar(EMENDADA)
    decidida = max((d.fim for d in decididas), default=0)
    encerramento = m.start() if (m := _ENCERRAMENTO.search(t, decidida)) else len(t)
    if "recusa" in decisoes.values() or RECUSADA.search(t):
        ext.revisar(NAO_APROVADA)
    elif (
        not aprovadas
        or aprovadas != decididas
        or posta_em_duvida(t, aprovadas[0].fim, _fim_da_ata(t, encerramento))
    ):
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
