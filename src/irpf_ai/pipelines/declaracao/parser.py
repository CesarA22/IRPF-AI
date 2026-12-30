"""PDF da Declaração de Ajuste Anual (impressão do programa da Receita) → dados estruturados.

DETERMINÍSTICO, sem LLM (#18): o texto vem da camada de texto do PDF (``pdfplumber``), as
fichas são separadas pelos títulos e cada linha é lida por padrão. Valores em ``Decimal``.
A extração é validada pelos TOTAIS que a própria declaração imprime em cada ficha: se a soma
dos itens não bater, a declaração fica em ``revisao`` e não segue para carga. PDF sem camada
de texto (tarja ou escaneamento) fica ``sem_texto`` (OCR/visão, com confiança por página).

O LAYOUT (títulos, cabeçalho e rodapé de página, padrões de linha) está concentrado nas
constantes ``FICHAS``, ``_IGNORAR`` e nos padrões abaixo: é o que se calibra quando as
declarações anonimizadas chegarem. Nada aqui registra CPF, nome ou valor em log.
"""

from __future__ import annotations

import io
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

import pdfplumber

from irpf_ai.core.security import cpf_valido

Ficha = Literal["identificacao", "dependentes", "rendimentos_pj", "pagamentos", "bens", "dividas"]

FICHAS: dict[Ficha, re.Pattern[str]] = {
    "identificacao": re.compile(r"^IDENTIFICA[CÇ][AÃ]O DO CONTRIBUINTE$"),
    "dependentes": re.compile(r"^DEPENDENTES$"),
    "rendimentos_pj": re.compile(r"^RENDIMENTOS TRIBUT[AÁ]VEIS RECEBIDOS DE PESSOA JUR[IÍ]DICA"),
    "pagamentos": re.compile(r"^PAGAMENTOS EFETUADOS$"),
    "bens": re.compile(r"^DECLARA[CÇ][AÃ]O DE BENS E DIREITOS$"),
    "dividas": re.compile(r"^D[IÍ]VIDAS E [OÔ]NUS REAIS$"),
}
# Qualquer outro título em maiúsculas encerra a ficha corrente (fichas ainda não lidas).
_OUTRO_TITULO = re.compile(r"^(?=.*[A-Z]{4})[A-ZÁÉÍÓÚÂÊÔÃÕÇ /,()º.-]{12,}$")
# Cabeçalho e rodapé que se repetem em toda página.
_IGNORAR = re.compile(
    r"^(P[aá]gina \d+ de \d+|NOME: .* CPF: .*|IMPOSTO SOBRE A RENDA - PESSOA F[IÍ]SICA)$"
)

# Cabeçalho das colunas de cada tabela (repete a cada página).
_COLUNAS = re.compile(
    r"^(GRUPO C[OÓ]DIGO|C[OÓ]DIGO (NOME|DISCRIMINA|RELA)|NOME DA FONTE PAGADORA)", re.IGNORECASE
)

_DINHEIRO = r"-?\d{1,3}(?:\.\d{3})*,\d{2}"
_CPF = r"\d{3}\.\d{3}\.\d{3}-\d{2}"
_CNPJ = r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}"
_DATA = r"\d{2}/\d{2}/\d{4}"

_DADO = re.compile(rf"{_DINHEIRO}|{_CPF}|{_CNPJ}|{_DATA}")
_EXERCICIO = re.compile(r"EXERC[IÍ]CIO (\d{4})\s+ANO-CALEND[AÁ]RIO (\d{4})")
_ID_CPF = re.compile(rf"^CPF:\s*({_CPF})$")
_ID_NOME = re.compile(r"^Nome:\s*(.+)$")
_ID_NASC = re.compile(rf"^Data de Nascimento:\s*({_DATA})$")
_DEPENDENTE = re.compile(rf"^(\d{{2}})\s+(.+?)\s+({_DATA})\s+({_CPF})$")
_RENDIMENTO = re.compile(rf"^(.+?)\s+({_CNPJ})\s+((?:{_DINHEIRO}\s*){{5}})$")
_PAGAMENTO = re.compile(rf"^(\d{{2}})\s+(.+?)\s+({_CPF}|{_CNPJ})\s+((?:{_DINHEIRO}\s*){{2}})$")
_BEM = re.compile(rf"^(\d{{2}})\s+(\d{{2}})\s+(.*?)\s*({_DINHEIRO})\s+({_DINHEIRO})$")
_DIVIDA = re.compile(rf"^(\d{{2}})\s+(.*?)\s*({_DINHEIRO})\s+({_DINHEIRO})\s+({_DINHEIRO})$")
_PAIS = re.compile(r"^Localiza[cç][aã]o \(Pa[ií]s\):\s*(\d{3})\s*-\s*(.+)$")
_PREFIXO_ITEM = {"bens": re.compile(r"^\d{2}\s+\d{2}\b"), "dividas": re.compile(r"^\d{2}\b")}
_TERMINA_EM_VALOR = re.compile(rf"{_DINHEIRO}$")
_TOTAL = re.compile(rf"^TOTAL\s+((?:{_DINHEIRO}\s*)+)$")


def dinheiro(texto: str) -> Decimal:
    return Decimal(texto.replace(".", "").replace(",", "."))


def _valores(texto: str) -> list[Decimal]:
    return [dinheiro(v) for v in re.findall(_DINHEIRO, texto)]


@dataclass
class Linha:
    pagina: int
    texto: str


@dataclass
class Dependente:
    codigo: str
    relacao: str
    nascimento: str
    cpf: str
    pagina: int


@dataclass
class RendimentoPJ:
    fonte: str
    cnpj: str
    rendimentos: Decimal
    previdencia: Decimal
    imposto_retido: Decimal
    decimo_terceiro: Decimal
    irrf_decimo_terceiro: Decimal
    pagina: int


@dataclass
class Pagamento:
    codigo: str
    beneficiario: str
    documento: str
    valor_pago: Decimal
    parcela_nao_dedutivel: Decimal
    pagina: int


@dataclass
class Bem:
    grupo: str
    codigo: str
    discriminacao: str
    saldo_anterior: Decimal
    saldo_atual: Decimal
    pagina: int
    pais_codigo: str | None = None
    pais_nome: str | None = None


@dataclass
class Divida:
    codigo: str
    discriminacao: str
    saldo_anterior: Decimal
    saldo_atual: Decimal
    pago_no_ano: Decimal
    pagina: int


@dataclass
class DeclaracaoExtraida:
    status: Literal["ok", "revisao", "sem_texto"] = "ok"
    exercicio: int | None = None
    ano_calendario: int | None = None
    cpf: str | None = None
    nascimento: str | None = None
    # Só em memória, para a carga provar que o nome não sobrou em texto livre. Fora do repr
    # e de qualquer saída.
    nome: str | None = field(default=None, repr=False)
    dependentes: list[Dependente] = field(default_factory=list)
    rendimentos_pj: list[RendimentoPJ] = field(default_factory=list)
    pagamentos: list[Pagamento] = field(default_factory=list)
    bens: list[Bem] = field(default_factory=list)
    dividas: list[Divida] = field(default_factory=list)
    totais: dict[str, list[Decimal]] = field(default_factory=dict)
    divergencias: list[str] = field(default_factory=list)
    linhas_nao_lidas: dict[str, int] = field(default_factory=dict)
    paginas_sem_texto: list[int] = field(default_factory=list)
    # Arquivo do programa (.DBK): registros conhecidos que este leitor ainda não mapeia.
    registros_ignorados: dict[str, int] = field(default_factory=dict)


def linhas_do_pdf(pdf: bytes) -> tuple[list[Linha], list[int]]:
    """Linhas de texto na ordem da página; e as páginas sem camada de texto."""
    linhas: list[Linha] = []
    sem_texto: list[int] = []
    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        for n, pagina in enumerate(doc.pages, start=1):
            texto = pagina.extract_text() or ""
            if not texto.strip():
                sem_texto.append(n)
            for bruta in texto.splitlines():
                limpa = re.sub(r"\s+", " ", bruta).strip()
                if limpa and not _IGNORAR.match(limpa):
                    linhas.append(Linha(n, limpa))
    return linhas, sem_texto


def _por_ficha(linhas: Iterable[Linha]) -> dict[Ficha | None, list[Linha]]:
    grupos: dict[Ficha | None, list[Linha]] = {}
    atual: Ficha | None = None
    for linha in linhas:
        nova = next((f for f, padrao in FICHAS.items() if padrao.match(linha.texto)), None)
        if nova is not None:
            atual = nova
            continue
        if not _COLUNAS.match(linha.texto) and _OUTRO_TITULO.match(linha.texto):
            atual = None
            continue
        grupos.setdefault(atual, []).append(linha)
    return grupos


def _ler_ficha(d: DeclaracaoExtraida, ficha: Ficha, linhas: list[Linha]) -> None:
    nao_lidas = 0
    for linha in linhas:
        t = linha.texto
        if _COLUNAS.match(t):
            continue
        if m := _TOTAL.match(t):
            if ficha in d.totais:  # qual total vale é ambíguo: revisão
                d.divergencias.append(f"{ficha}: mais de um TOTAL")
            d.totais[ficha] = _valores(m.group(1))
            continue
        if ficha == "identificacao":
            if m := _ID_CPF.match(t):
                d.cpf = m.group(1)
            elif m := _ID_NOME.match(t):
                d.nome = m.group(1).strip()
            elif m := _ID_NASC.match(t):
                d.nascimento = m.group(1)
            elif re.search(rf"{_DINHEIRO}|{_CNPJ}", t):
                nao_lidas += 1  # dado financeiro não esperado na identificação
            continue  # demais campos cadastrais não são lidos (e nunca registrados)
        if ficha == "dependentes" and (m := _DEPENDENTE.match(t)):
            d.dependentes.append(Dependente(m[1], m[2], m[3], m[4], linha.pagina))
        elif ficha == "rendimentos_pj" and (m := _RENDIMENTO.match(t)):
            r, prev, irrf, dec, irrf13 = _valores(m[3])
            d.rendimentos_pj.append(
                RendimentoPJ(m[1], m[2], r, prev, irrf, dec, irrf13, linha.pagina)
            )
        elif ficha == "pagamentos" and (m := _PAGAMENTO.match(t)):
            pago, nao_dedutivel = _valores(m[4])
            d.pagamentos.append(Pagamento(m[1], m[2], m[3], pago, nao_dedutivel, linha.pagina))
        elif ficha == "bens" and (m := _BEM.match(t)):
            d.bens.append(Bem(m[1], m[2], m[3], dinheiro(m[4]), dinheiro(m[5]), linha.pagina))
        elif ficha == "dividas" and (m := _DIVIDA.match(t)):
            ant, atu, pago = dinheiro(m[3]), dinheiro(m[4]), dinheiro(m[5])
            d.dividas.append(Divida(m[1], m[2], ant, atu, pago, linha.pagina))
        elif ficha == "bens" and d.bens and (m := _PAIS.match(t)):
            d.bens[-1].pais_codigo, d.bens[-1].pais_nome = m[1], m[2].strip()
        elif (
            ficha in ("bens", "dividas")
            and (d.bens if ficha == "bens" else d.dividas)
            and not _PREFIXO_ITEM[ficha].match(t)
            and not _TERMINA_EM_VALOR.search(t)
        ):
            alvo = d.bens[-1] if ficha == "bens" else d.dividas[-1]
            alvo.discriminacao = f"{alvo.discriminacao} {t}".strip()  # discriminação continua
        else:
            nao_lidas += 1
    if nao_lidas:
        d.linhas_nao_lidas[ficha] = nao_lidas


_CAMPOS_TOTAL: dict[str, tuple[str, ...]] = {
    "rendimentos_pj": (
        "rendimentos",
        "previdencia",
        "imposto_retido",
        "decimo_terceiro",
        "irrf_decimo_terceiro",
    ),
    "pagamentos": ("valor_pago", "parcela_nao_dedutivel"),
    "bens": ("saldo_anterior", "saldo_atual"),
    "dividas": ("saldo_anterior", "saldo_atual", "pago_no_ano"),
}


def validar(d: DeclaracaoExtraida) -> None:
    """Soma dos itens == TOTAL impresso, campo a campo; qualquer falha leva a ``revisao``."""
    for ficha, campos in _CAMPOS_TOTAL.items():
        itens = getattr(d, ficha)
        total = d.totais.get(ficha)
        if itens and total is None:
            d.divergencias.append(f"{ficha}: total ausente")
            continue
        if total is None:
            continue
        if len(total) != len(campos):
            d.divergencias.append(
                f"{ficha}: total com {len(total)} valores, esperado {len(campos)}"
            )
            continue
        for campo, impresso in zip(campos, total, strict=True):
            soma = sum((getattr(i, campo) for i in itens), Decimal("0"))
            if soma != impresso:
                d.divergencias.append(f"{ficha}.{campo}: soma dos itens difere do total impresso")
    if d.linhas_nao_lidas:
        d.divergencias.append(f"linhas não lidas: {d.linhas_nao_lidas}")
    cpfs_pagamento = [p.documento for p in d.pagamentos if re.fullmatch(_CPF, p.documento)]
    for cpf in [d.cpf, *(x.cpf for x in d.dependentes), *cpfs_pagamento]:
        if cpf is not None and not cpf_valido(cpf):
            d.divergencias.append("CPF com dígito verificador inválido")  # valor nunca citado
    if d.divergencias:
        d.status = "revisao"


def extrair(pdf: bytes) -> DeclaracaoExtraida:
    linhas, sem_texto = linhas_do_pdf(pdf)
    d = DeclaracaoExtraida(paginas_sem_texto=sem_texto)
    if not linhas:
        d.status = "sem_texto"
        return d
    for linha in linhas[:10]:
        if m := _EXERCICIO.search(linha.texto):
            d.exercicio, d.ano_calendario = int(m[1]), int(m[2])
            break
    grupos = _por_ficha(linhas)
    if not any(f is not None for f in grupos):
        d.divergencias.append("nenhuma ficha reconhecida")
    for ficha, grupo in grupos.items():
        if ficha is not None:
            _ler_ficha(d, ficha, grupo)
        else:  # título não reconhecido não pode descartar dados em silêncio
            com_dado = [
                x for x in grupo if _DADO.search(x.texto) and not _EXERCICIO.search(x.texto)
            ]
            if com_dado:
                d.linhas_nao_lidas["fora_de_ficha"] = len(com_dado)
    validar(d)
    if sem_texto:  # página sem texto no meio: pode faltar item, nunca carga silenciosa
        d.divergencias.append(f"páginas sem camada de texto: {sem_texto}")
        d.status = "revisao"
    return d
