"""Documentos SINTÉTICOS para medir o Extrator (#91): PDF + gabarito por campo.

Tudo inventado: empresas e pessoas fictícias, CNPJ e CPF derivados de chaves (válidos, só em
memória). O gabarito guarda o CPF esperado só em memória: o avaliador compara pelo HMAC,
como a ingestão (#5) entrega. Cada tipo tem variantes de layout (separadores, "R$", rótulo
quebrado em mais de uma linha, quebra de página) e ARMADILHAS que precisam ir para revisão
(DV inválido, soma que não fecha, ano fora do ano-calendário, OCR com confiança baixa).

``reportlab`` é dependência de desenvolvimento: este módulo não entra na imagem da api.
"""

from __future__ import annotations

import io
import random
import textwrap
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from reportlab.pdfgen import canvas  # type: ignore[import-untyped]

from irpf_ai.agents.extrator.informe_financeiro import chave_produto
from irpf_ai.core.security import contem_cpf
from irpf_ai.pipelines.sinteticos import cnpj_sintetico, cpf_sintetico

_A4 = (595.0, 842.0)
EMPRESAS = ("Lúmen Tecnologia Ltda. (sintética)", "Vértice Serviços Ltda. (sintética)",
            "Beta Participações Ltda. (sintética)", "Ômega Comércio Ltda. (sintética)",
            "Aurora Indústria S.A. (sintética)")  # fmt: skip
CODIGOS_DARF = ("0190", "4600", "6015", "0211")
MILHARES = (".", " ")  # separador de milhar por documento (o espaço fino não sai no PDF)
ARMADILHAS_INFORME = ("cnpj_dv", "cpf_dv", "irrf_maior", "ano", "ocr")
ARMADILHAS_DARF = ("total_soma", "periodo_fora", "cpf_dv", "ocr")
# Tabela cenário → seções combinada com o Sinapse (ADR 0008), dentro do SUBSIDIA do seed.
# DARF: 0190 (carnê-leão) na 8; 4600 e 6015 na 13; 0211 (quota do exercício anterior) não
# alimenta seção do ano e fica fora. Período de dezembro pago em janeiro soma a 12 (proposta
# Rev3, p. 3, linha 12).
SECOES_DARF: dict[str, frozenset[int]] = {
    "0190": frozenset({8}), "4600": frozenset({13}), "6015": frozenset({13}),
}  # fmt: skip


def _secoes(*grupos: tuple[bool, int]) -> tuple[int, ...]:
    return tuple(sorted({secao for presente, secao in grupos if presente}))


def _secoes_darf(codigo: str, periodo: date, pago: date) -> tuple[int, ...] | None:
    base = SECOES_DARF.get(codigo)
    if base is None:
        return None
    dezembro_pago_em_janeiro = periodo.month == 12 and (pago.year, pago.month) == (
        periodo.year + 1,
        1,
    )
    return _secoes(*((True, s) for s in base), (dezembro_pago_em_janeiro, 12))


ARMADILHAS_FINANCEIRO = ("cnpj_dv", "cpf_dv", "total_saldos", "sem_total", "ano", "ocr")
ARMADILHAS_RECIBO = ("cpf_dv", "cnpj_dv", "data_fora", "sem_natureza", "vias_divergentes", "ocr")
ARMADILHAS_FONTES = ("cpf_dv", "cnpj_dv", "total", "irrf_maior", "ano", "ocr")
ARMADILHAS_RELACAO = ("cpf_dv", "total", "arrecadacao_fora", "ocr")
ARMADILHAS_ATA = (
    "cnpj_dv",
    "cnpj_da_socia",
    "datas_divergentes",
    "periodo_fora",
    "rejeitada",
    "ocr",
)
BANCOS = ("Banco Aurora S.A. (sintético)", "Boreal Corretora de Valores S.A. (sintética)",
          "Banco Austral S.A. (sintético)")  # fmt: skip
PRODUTOS = ("Conta corrente", "Poupança", "CDB", "LCI", "Fundo DI", "Tesouro Direto")


@dataclass
class DocSintetico:
    nome: str
    tipo: str
    paginas: list[list[str]]
    gabarito: dict[str, str | int | Decimal | date]
    cpfs: dict[str, str] = field(default_factory=dict)  # campo → CPF (dígitos), só em memória
    esperado: Literal["ok", "revisao"] = "ok"
    armadilha: str | None = None
    ano_calendario: int = 2025
    confianca_ocr: float | None = None
    # Gabarito do Classificador (#92): seções da declaração (secoes.yaml) em que o documento
    # seria usado, pelo CENÁRIO que o gerou (nunca pelas regras do Classificador, para a
    # avaliação não ficar circular). None: fora do conjunto do Classificador (DARF 0211).
    secoes: tuple[int, ...] | None = None

    def pdf(self) -> bytes:
        buffer = io.BytesIO()
        c = canvas.Canvas(buffer, pagesize=_A4, invariant=True)
        for n, pagina in enumerate(self.paginas, start=1):
            c.setFont("Helvetica", 7.5)
            y = _A4[1] - 40
            for linha in pagina:
                c.drawString(30, y, linha)
                y -= 14
            c.drawString(260, 20, f"Página {n} de {len(self.paginas)}")
            c.showPage()
        c.save()
        return buffer.getvalue()


def brl(v: Decimal, milhar: str = ".") -> str:
    inteiro, centavos = f"{v:.2f}".split(".")
    grupos: list[str] = []
    while inteiro:
        grupos.insert(0, inteiro[-3:])
        inteiro = inteiro[:-3]
    return f"{milhar.join(grupos)},{centavos}"


def _fmt_cpf(c: str) -> str:
    return f"{c[:3]}.{c[3:6]}.{c[6:9]}-{c[9:]}"


def _fmt_cnpj(c: str) -> str:
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"


def _dv_errado(digitos: str) -> str:
    return digitos[:-1] + str((int(digitos[-1]) + 1) % 10)


def _reais(rng: random.Random, minimo: int, maximo: int) -> Decimal:
    return Decimal(rng.randint(minimo * 100, maximo * 100)) / 100


def _item(
    numero: str, rotulo: str, valor: Decimal, variante: int, largura: int = 70, milhar: str = "."
) -> list[str]:
    sep = {0: ".", 1: " -", 2: ")"}[variante % 3]
    texto_valor = ("R$ " if variante == 1 else "") + brl(valor, milhar)
    linha = f"{numero}{sep} {rotulo}"
    if variante == 2 and len(linha) > largura:  # rótulo quebrado: o valor vai na última linha
        partes = textwrap.wrap(linha, largura)
        return [*partes[:-1], f"{partes[-1]} {texto_valor}"]
    return [f"{linha} {texto_valor}"]


# ------------------------------------------------------------------ informe PJ


def informe_pj(rng: random.Random, i: int, ano: int, armadilha: str | None = None) -> DocSintetico:
    variante = rng.randrange(3)
    milhar = rng.choice(MILHARES)
    cnpj = cnpj_sintetico(f"extrator-fonte-{i}")
    cpf = cpf_sintetico(f"extrator-beneficiario-{i}")
    impresso_cnpj = _dv_errado(cnpj) if armadilha == "cnpj_dv" else cnpj
    impresso_cpf = _dv_errado(cpf) if armadilha == "cpf_dv" else cpf
    empresa = rng.choice(EMPRESAS)
    rend = _reais(rng, 30_000, 900_000)
    prev = min((rend * Decimal("0.11")).quantize(Decimal("0.01")), Decimal("10000.00"))
    compl = _reais(rng, 0, 20_000) if rng.random() < 0.5 else Decimal("0.00")
    pensao = _reais(rng, 0, 30_000) if rng.random() < 0.2 else Decimal("0.00")
    irrf = (rend * Decimal(rng.randint(5, 22)) / 100).quantize(Decimal("0.01"))
    if armadilha == "irrf_maior":
        irrf = rend + Decimal("1000.00")
    lucros = _reais(rng, 1_000, 400_000) if rng.random() < 0.4 else Decimal("0.00")
    decimo = (rend / 12).quantize(Decimal("0.01"))
    irrf13 = (decimo * Decimal(rng.randint(0, 20)) / 100).quantize(Decimal("0.01"))
    impresso_ano = ano - 1 if armadilha == "ano" else ano
    zero = Decimal("0.00")
    p1 = [
        "MINISTÉRIO DA FAZENDA",
        "SECRETARIA ESPECIAL DA RECEITA FEDERAL DO BRASIL",
        "IMPOSTO SOBRE A RENDA DA PESSOA FÍSICA",
        "COMPROVANTE DE RENDIMENTOS PAGOS E DE IMPOSTO SOBRE A RENDA RETIDO NA FONTE",
        f"Ano-calendário de {impresso_ano}",
        "1. FONTE PAGADORA PESSOA JURÍDICA",
        f"CNPJ: {_fmt_cnpj(impresso_cnpj)}" + (f" Nome Empresarial: {empresa}" if variante != 2 else ""),
        *(["Nome Empresarial:", empresa] if variante == 2 else []),
        "2. PESSOA FÍSICA BENEFICIÁRIA DOS RENDIMENTOS",
        f"CPF: {_fmt_cpf(impresso_cpf)} Nome Completo: Beneficiário Sintético {i}",
        "Natureza do Rendimento: Rendimento do trabalho assalariado",
        "3. RENDIMENTOS TRIBUTÁVEIS, DEDUÇÕES E IMPOSTO SOBRE A RENDA RETIDO NA FONTE",
        *_item("01", "Total dos rendimentos (inclusive férias)", rend, variante, milhar=milhar),
        *_item("02", "Contribuição previdenciária oficial", prev, variante, milhar=milhar),
        *_item("03", "Contribuições a entidades de previdência complementar, pública ou privada, "
               "e a fundos de aposentadoria programada individual (Fapi)", compl, variante, milhar=milhar),
        *_item("04", "Pensão alimentícia (preencher também o quadro 7)", pensao, variante, milhar=milhar),
        *_item("05", "Imposto sobre a renda retido na fonte", irrf, variante, milhar=milhar),
    ]  # fmt: skip
    p2 = [
        "4. RENDIMENTOS ISENTOS E NÃO TRIBUTÁVEIS",
        *_item("01", "Parcela isenta dos proventos de aposentadoria, reserva remunerada, "
               "reforma e pensão (65 anos ou mais)", zero, variante, milhar=milhar),
        *_item("02", "Parcela isenta do 13º salário de aposentadoria (65 anos ou mais)", zero, variante, milhar=milhar),
        *_item("03", "Diárias e ajudas de custo", zero, variante, milhar=milhar),
        *_item("04", "Pensão e proventos de aposentadoria ou reforma por moléstia grave", zero, variante, milhar=milhar),
        *_item("05", "Lucros e dividendos, apurados a partir de 1996, pagos por pessoa jurídica",
               lucros, variante, milhar=milhar),
        *_item("06", "Valores pagos ao titular ou sócio da microempresa ou empresa de pequeno "
               "porte, exceto pro labore, aluguéis ou serviços prestados", zero, variante, milhar=milhar),
        *_item("07", "Indenizações por rescisão de contrato de trabalho", zero, variante, milhar=milhar),
        *_item("08", "Juros de mora recebidos, devidos pelo atraso no pagamento", zero, variante, milhar=milhar),
        *_item("09", "Outros", zero, variante, milhar=milhar),
        "5. RENDIMENTOS SUJEITOS À TRIBUTAÇÃO EXCLUSIVA (RENDIMENTO LÍQUIDO)",
        *_item("01", "Décimo terceiro salário", decimo, variante, milhar=milhar),
        *_item("02", "Imposto sobre a renda retido na fonte sobre 13º salário", irrf13, variante, milhar=milhar),
        *_item("03", "Outros", zero, variante, milhar=milhar),
        "6. RENDIMENTOS RECEBIDOS ACUMULADAMENTE",
        "Sem informações.",
        "7. INFORMAÇÕES COMPLEMENTARES",
        f"Plano de saúde coletivo, operadora CNPJ {_fmt_cnpj(cnpj_sintetico('extrator-saude'))}",
        "8. RESPONSÁVEL PELAS INFORMAÇÕES",
        f"Nome: Responsável Sintético Data: 20/02/{ano + 1}",
    ]  # fmt: skip
    paginas = [p1, p2] if rng.random() < 0.6 else [p1 + p2]
    gabarito: dict[str, str | int | Decimal | date] = {
        "ano_calendario": impresso_ano, "fonte_cnpj": impresso_cnpj, "fonte_nome": empresa,
        "rendimentos_tributaveis": rend, "contribuicao_previdenciaria": prev,
        "previdencia_complementar": compl, "pensao_alimenticia": pensao, "imposto_retido": irrf,
        "lucros_dividendos": lucros, "decimo_terceiro": decimo, "irrf_decimo_terceiro": irrf13,
    }  # fmt: skip
    return DocSintetico(
        nome=f"informe-pj-{i:03d}",
        tipo="TD-INFORME-RENDIMENTOS-PJ",
        paginas=paginas,
        gabarito=gabarito,
        cpfs={"beneficiario": impresso_cpf},
        esperado="revisao" if armadilha else "ok",
        armadilha=armadilha,
        ano_calendario=ano,
        confianca_ocr=0.8 if armadilha == "ocr" else None,
        secoes=_secoes((True, 3), (True, 6), (irrf > 0 or irrf13 > 0, 8), (lucros > 0, 5)),
    )


# ------------------------------------------------------------------------ DARF


def _fim_do_mes(ano: int, mes: int) -> date:
    proximo = date(ano + (mes == 12), mes % 12 + 1, 1)
    return proximo - timedelta(days=1)


def d(x: date) -> str:
    return x.strftime("%d/%m/%Y")


def darf(rng: random.Random, i: int, ano: int, armadilha: str | None = None) -> DocSintetico:
    variante = rng.randrange(2)
    milhar = rng.choice(MILHARES)
    cpf = cpf_sintetico(f"extrator-contribuinte-{i}")
    impresso_cpf = _dv_errado(cpf) if armadilha == "cpf_dv" else cpf
    codigo = rng.choice(CODIGOS_DARF)
    mes = rng.randint(1, 12)
    periodo = _fim_do_mes(ano - 1 if armadilha == "periodo_fora" else ano, mes)
    vencimento = _fim_do_mes(periodo.year + (periodo.month == 12), periodo.month % 12 + 1)
    atrasado = rng.random() < 0.3
    pago = (
        vencimento + timedelta(days=rng.randint(3, 40))
        if atrasado
        else vencimento - timedelta(days=rng.randint(0, 10))
    )
    principal = _reais(rng, 100, 60_000)
    multa = (
        (principal * Decimal("0.0033") * rng.randint(1, 20)).quantize(Decimal("0.01"))
        if atrasado
        else Decimal("0.00")
    )
    juros = (principal * Decimal("0.01")).quantize(Decimal("0.01")) if atrasado else Decimal("0.00")
    total = principal + multa + juros
    impresso_total = total + Decimal("10.00") if armadilha == "total_soma" else total
    return darf_fixo(
        i, codigo=codigo, periodo=periodo, vencimento=vencimento, pago=pago,
        principal=principal, multa=multa, juros=juros, cpf=impresso_cpf, ano=ano,
        variante=variante, milhar=milhar, impresso_total=impresso_total, armadilha=armadilha,
    )  # fmt: skip


def darf_fixo(
    i: int, *, codigo: str, periodo: date, vencimento: date, pago: date, principal: Decimal,
    multa: Decimal, juros: Decimal, cpf: str, ano: int, variante: int = 0, milhar: str = ".",
    impresso_total: Decimal | None = None, armadilha: str | None = None, nome: str | None = None,
) -> DocSintetico:  # fmt: skip
    """DARF com os valores dados (o layout de ``darf``, sem sorteio): para casos controlados,
    como os da V10 no e-CAC sintético (#132)."""
    impresso_cpf = cpf
    total = principal + multa + juros
    impresso_total = total if impresso_total is None else impresso_total
    if variante == 0:
        corpo = [
            "01 NOME / TELEFONE Contribuinte Sintético " + str(i) + " / (11) 0000-0000",
            f"02 PERÍODO DE APURAÇÃO {d(periodo)}",
            f"03 NÚMERO DO CPF OU CNPJ {_fmt_cpf(impresso_cpf)}",
            f"04 CÓDIGO DA RECEITA {codigo}",
            "05 NÚMERO DE REFERÊNCIA",
            f"06 DATA DE VENCIMENTO {d(vencimento)}",
            f"07 VALOR DO PRINCIPAL {brl(principal, milhar)}",
            f"08 VALOR DA MULTA {brl(multa, milhar)}",
            f"09 VALOR DOS JUROS E/OU ENCARGOS DL - 1.025/69 {brl(juros, milhar)}",
            f"10 VALOR TOTAL {brl(impresso_total, milhar)}",
        ]
    else:
        corpo = [
            "01 - Nome/Telefone: Contribuinte Sintético " + str(i),
            f"02 - Período de Apuração: {d(periodo)}",
            f"03 - CPF ou CNPJ: {_fmt_cpf(impresso_cpf)}",
            f"04 - Código da Receita: {codigo}",
            "05 - Número de Referência:",
            f"06 - Data de Vencimento: {d(vencimento)}",
            f"07 - Valor do Principal: R$ {brl(principal, milhar)}",
            f"08 - Valor da Multa: R$ {brl(multa, milhar)}",
            "09 - Valor dos Juros e/ou Encargos",
            f"DL - 1.025/69: R$ {brl(juros, milhar)}",
            f"10 - Valor Total: R$ {brl(impresso_total, milhar)}",
        ]
    pagina = [
        "MINISTÉRIO DA FAZENDA",
        "SECRETARIA DA RECEITA FEDERAL DO BRASIL",
        "Documento de Arrecadação de Receitas Federais",
        "DARF",
        *corpo,
        "11 AUTENTICAÇÃO BANCÁRIA (Somente nas 1ª e 2ª vias)",
        f"Data de arrecadação: {d(pago)} Banco Sintético S.A. Agência 0001",
    ]
    gabarito: dict[str, str | int | Decimal | date] = {
        "periodo_apuracao": periodo, "codigo_receita": codigo, "data_vencimento": vencimento,
        "valor_principal": principal, "multa": multa, "juros": juros,
        "valor_total": impresso_total, "data_arrecadacao": pago,
    }  # fmt: skip
    return DocSintetico(
        nome=nome or f"darf-{i:03d}",
        tipo="TD-DARF",
        paginas=[pagina],
        gabarito=gabarito,
        cpfs={"contribuinte": impresso_cpf},
        esperado="revisao" if armadilha else "ok",
        armadilha=armadilha,
        ano_calendario=ano,
        confianca_ocr=0.8 if armadilha == "ocr" else None,
        secoes=_secoes_darf(codigo, periodo, pago),
    )


# -------------------------------------------------------- informe financeiro


def informe_financeiro(
    rng: random.Random, i: int, ano: int, armadilha: str | None = None
) -> DocSintetico:
    cnpj = cnpj_sintetico(f"extrator-banco-{i}")
    cpf = cpf_sintetico(f"extrator-titular-{i}")
    impresso_cnpj = _dv_errado(cnpj) if armadilha == "cnpj_dv" else cnpj
    impresso_cpf = _dv_errado(cpf) if armadilha == "cpf_dv" else cpf
    banco = rng.choice(BANCOS)
    rs = "R$ " if rng.random() < 0.5 else ""
    milhar = rng.choice(MILHARES)
    produtos = rng.sample(PRODUTOS, rng.randint(1, 4))
    saldos = {p: (_reais(rng, 0, 300_000), _reais(rng, 0, 300_000)) for p in produtos}
    total_ant = sum((a for a, _ in saldos.values()), Decimal(0))
    total_atu = sum((b for _, b in saldos.values()), Decimal(0))
    if armadilha == "total_saldos":
        total_atu += Decimal("100.00")
    isentos = {f"Rendimentos de {p.lower()}": _reais(rng, 10, 9_000)
               for p in produtos if p in ("Poupança", "LCI")}  # fmt: skip
    total_isentos = sum(isentos.values(), Decimal(0))
    tem_exclusivo = any(p in produtos for p in ("CDB", "Fundo DI", "Tesouro Direto"))
    liquido = _reais(rng, 50, 30_000) if tem_exclusivo else Decimal("0.00")
    irrf = (liquido * Decimal("0.2")).quantize(Decimal("0.01"))
    impresso_ano = ano - 1 if armadilha == "ano" else ano
    invertido = rng.random() < 0.5  # colunas na ordem do ano-calendário primeiro

    def par(a: Decimal, b: Decimal) -> str:
        x, y = (b, a) if invertido else (a, b)
        return f"{rs}{brl(x, milhar)} {rs}{brl(y, milhar)}"

    def rotulo(p: str) -> str:  # dado bancário no rótulo, entre parênteses: fica fora da chave
        if p == "Conta corrente" and rng.random() < 0.5:
            return f"{p} (Ag {rng.randint(1, 9999):04d} CC {rng.randint(10000, 99999)}-{rng.randint(0, 9)})"
        return p

    colunas = (ano, ano - 1) if invertido else (ano - 1, ano)
    p1 = [
        "INFORME DE RENDIMENTOS FINANCEIROS",
        f"Ano-calendário: {impresso_ano}",
        f"Instituição: {banco} CNPJ: {_fmt_cnpj(impresso_cnpj)}",
        f"Cliente: Titular Sintético {i} CPF: {_fmt_cpf(impresso_cpf)}",
        "1 - SALDOS EM 31/12 (BENS E DIREITOS)",
        f"Produto Saldo em 31/12/{colunas[0]} Saldo em 31/12/{colunas[1]}",
        *(f"{rotulo(p)} {par(a, b)}" for p, (a, b) in saldos.items()),
        *([] if armadilha == "sem_total" else [f"Total {par(total_ant, total_atu)}"]),
    ]
    p2 = [
        "2 - RENDIMENTOS ISENTOS E NÃO TRIBUTÁVEIS",
        *(f"{rotulo} {rs}{brl(v, milhar)}" for rotulo, v in isentos.items()),
        f"Total {rs}{brl(total_isentos, milhar)}",
        "3 - RENDIMENTOS SUJEITOS À TRIBUTAÇÃO EXCLUSIVA/DEFINITIVA",
        f"Rendimento líquido de aplicações financeiras {rs}{brl(liquido, milhar)}",
        f"Imposto de renda retido na fonte {rs}{brl(irrf, milhar)}",
    ]
    gabarito: dict[str, str | int | Decimal | date] = {
        "ano_calendario": impresso_ano, "fonte_cnpj": impresso_cnpj, "fonte_nome": banco,
        "rendimentos_isentos": total_isentos, "rendimentos_exclusivos": liquido, "irrf": irrf,
    }  # fmt: skip
    for p, (a, b) in saldos.items():
        k = chave_produto(p)
        gabarito[f"saldo:{k}:anterior"], gabarito[f"saldo:{k}:atual"] = a, b
    return DocSintetico(
        nome=f"informe-financeiro-{i:03d}",
        tipo="TD-INFORME-FINANCEIRO",
        paginas=[p1, p2] if rng.random() < 0.5 else [p1 + p2],
        gabarito=gabarito,
        cpfs={"beneficiario": impresso_cpf},
        esperado="revisao" if armadilha else "ok",
        armadilha=armadilha,
        ano_calendario=ano,
        confianca_ocr=0.8 if armadilha == "ocr" else None,
        secoes=_secoes((True, 11), (bool(isentos), 5), (liquido > 0, 6), (irrf > 0, 8)),
    )


# ----------------------------------------------------------------------- recibo


def recibo(rng: random.Random, i: int, ano: int, armadilha: str | None = None) -> DocSintetico:
    variante = rng.randrange(3) if armadilha != "cpf_dv" else 0  # cpf_dv: prestador pessoa
    cpf_pag = cpf_sintetico(f"extrator-pagador-{i}")
    cpf_benef = cpf_sintetico(f"extrator-paciente-{i}") if rng.random() < 0.6 else cpf_pag
    cpf_prest = cpf_sintetico(f"extrator-prestador-{i}")
    impresso_prest = _dv_errado(cpf_prest) if armadilha == "cpf_dv" else cpf_prest
    cnpj = cnpj_sintetico(f"extrator-prestadora-{i}")
    impresso_cnpj = _dv_errado(cnpj) if armadilha == "cnpj_dv" else cnpj
    if armadilha == "cnpj_dv":
        variante = 1
    valor = _reais(rng, 80, 9_000)
    milhar = rng.choice(MILHARES)
    quando = date(
        ano - 1 if armadilha == "data_fora" else ano, rng.randint(1, 12), rng.randint(1, 28)
    )
    referente = "serviços prestados" if armadilha == "sem_natureza" else None
    benef = (f", em favor do paciente Paciente Sintético {i}, CPF {_fmt_cpf(cpf_benef)}"
             if cpf_benef != cpf_pag else "")  # fmt: skip
    if variante == 0:
        linhas = [
            "RECIBO",
            f"Recebi de Pagador Sintético {i}, CPF {_fmt_cpf(cpf_pag)}, a importância de",
            f"R$ {brl(valor, milhar)}, referente a {referente or 'consulta médica'}{benef}.",
            f"São Paulo, {d(quando)}.",
            f"Dra. Prestadora Sintética {i} - CRM 12345/SP - CPF {_fmt_cpf(impresso_prest)}",
        ]
        cpfs = {"pagador": cpf_pag, "beneficiario": cpf_benef, "prestador": impresso_prest}
        prestador: dict[str, str | int | Decimal | date] = {}
    elif variante == 1:
        linhas = [
            f"RECIBO Nº {rng.randint(100, 999)}",
            f"Clínica Santa Aurora Ltda. (sintética) - CNPJ {_fmt_cnpj(impresso_cnpj)}",
            f"Recebemos de Pagador Sintético {i}, CPF {_fmt_cpf(cpf_pag)}, o valor de R$ {brl(valor, milhar)}",
            f"referente a {referente or 'tratamento odontológico'}.",
            *([f"Paciente: Paciente Sintético {i}, CPF {_fmt_cpf(cpf_benef)}"] if benef else []),
            f"Data: {d(quando)}",
        ]
        cpfs = {"pagador": cpf_pag, "beneficiario": cpf_benef}
        prestador = {"prestador": impresso_cnpj}
    else:
        linhas = [
            "RECIBO DE MENSALIDADE",
            f"Escola Sintética do Saber Ltda. (sintética) - CNPJ {_fmt_cnpj(impresso_cnpj)}",
            f"Recebemos de Responsável Sintético {i}, CPF {_fmt_cpf(cpf_pag)}, a quantia de",
            f"R$ {brl(valor, milhar)} referente à {referente or 'mensalidade escolar'} do aluno",
            f"Aluno Sintético {i}, CPF {_fmt_cpf(cpf_benef if benef else cpf_pag)}.",
            f"Data do pagamento: {d(quando)}",
        ]
        cpfs = {"pagador": cpf_pag, "beneficiario": cpf_benef}
        prestador = {"prestador": impresso_cnpj}
    natureza = "instrucao" if variante == 2 else "saude"
    paginas = [linhas]
    if armadilha == "vias_divergentes":  # segunda via com outro valor
        outro = brl(valor + Decimal("50.00"), milhar)
        paginas.append([linha.replace(brl(valor, milhar), outro) for linha in linhas])
    elif armadilha is None and rng.random() < 0.3:  # duas vias idênticas passam
        paginas.append(list(linhas))
    gabarito: dict[str, str | int | Decimal | date] = {"valor": valor, "data": quando,
                                                       "natureza": natureza, **prestador}  # fmt: skip
    return DocSintetico(
        nome=f"recibo-{i:03d}",
        tipo="TD-RECIBO-DESPESA-DEDUTIVEL",
        paginas=paginas,
        gabarito=gabarito,
        cpfs=cpfs,
        esperado="revisao" if armadilha else "ok",
        armadilha=armadilha,
        ano_calendario=ano,
        confianca_ocr=0.8 if armadilha == "ocr" else None,
        secoes=(9,),
    )


# ------------------------------------------------------------- consultas do e-CAC (#132)

COLUNAS_FONTES = ("rendimento", "irrf", "decimo_terceiro", "irrf_decimo_terceiro")


def pagina_fontes(
    ano: int,
    rotulo: str,
    cpf: str,
    linhas: list[tuple[str, tuple[Decimal, ...]]],
    totais: tuple[Decimal, ...] | None = None,
) -> list[str]:
    """Página do relatório de fontes pagadoras: ``linhas`` = (CNPJ, 4 valores) em ordem."""
    soma = tuple(sum((v[i] for _, v in linhas), Decimal(0)) for i in range(4))
    return [
        "Receita Federal do Brasil - e-CAC",
        "RENDIMENTOS INFORMADOS POR FONTES PAGADORAS",
        f"Ano-calendário: {ano}",
        f"Beneficiário: {rotulo} CPF {_fmt_cpf(cpf)}",
        "Linha CNPJ da fonte pagadora Rendimento tributável IRRF 13º salário IRRF sobre o 13º",
        *(f"{k:02d} {_fmt_cnpj(cnpj)} " + " ".join(brl(v) for v in valores)
          for k, (cnpj, valores) in enumerate(linhas, start=1)),
        "Total " + " ".join(brl(v) for v in (totais or soma)),
    ]  # fmt: skip


def pagina_darfs(
    ano: int,
    rotulo: str,
    cpf: str,
    linhas: list[tuple[str, str, date, date, Decimal]],
    total: Decimal | None = None,
) -> list[str]:
    """Página da relação de DARFs: ``linhas`` = (número, código, período, pago, valor)."""
    soma = sum((v for *_, v in linhas), Decimal(0))
    return [
        "Receita Federal do Brasil - e-CAC",
        "RELAÇÃO DE PAGAMENTOS - DOCUMENTOS DE ARRECADAÇÃO",
        f"Contribuinte: {rotulo} CPF {_fmt_cpf(cpf)}",
        f"Período de arrecadação: 01/01/{ano} a 31/12/{ano}",
        "Linha Número do documento Código Período de apuração Arrecadação Valor total",
        *(f"{k:02d} {numero} {codigo} {d(periodo)} {d(pago)} {brl(valor)}"
          for k, (numero, codigo, periodo, pago, valor) in enumerate(linhas, start=1)),
        f"Total {brl(total if total is not None else soma)}",
    ]  # fmt: skip


def relatorio_fontes(
    rng: random.Random, i: int, ano: int, armadilha: str | None = None
) -> DocSintetico:
    """Rendimentos informados por fontes pagadoras (e-CAC): uma linha por fonte e o total."""
    cpf = cpf_sintetico(f"extrator-ecac-beneficiario-{i}")
    impresso_cpf = _dv_errado(cpf) if armadilha == "cpf_dv" else cpf
    impresso_ano = ano - 1 if armadilha == "ano" else ano
    gabarito: dict[str, str | int | Decimal | date] = {"ano_calendario": impresso_ano}
    linhas: list[str] = []
    totais = [Decimal(0)] * 4
    for k in range(1, rng.randint(1, 4) + 1):
        cnpj = cnpj_sintetico(f"extrator-ecac-fonte-{i}-{k}")
        impresso = _dv_errado(cnpj) if armadilha == "cnpj_dv" and k == 1 else cnpj
        rend = _reais(rng, 1_000, 400_000)
        irrf = (rend * Decimal(rng.randint(0, 27)) / 100).quantize(Decimal("0.01"))
        if armadilha == "irrf_maior" and k == 1:
            irrf = rend + Decimal("10.00")
        decimo = (rend / 12).quantize(Decimal("0.01")) if rng.random() < 0.7 else Decimal("0.00")
        irrf13 = (decimo * Decimal(rng.randint(0, 20)) / 100).quantize(Decimal("0.01"))
        n = f"{k:02d}"
        valores = (rend, irrf, decimo, irrf13)
        linhas.append(f"{n} {_fmt_cnpj(impresso)} " + " ".join(brl(v) for v in valores))
        gabarito[f"fonte_cnpj:{n}"] = impresso
        for coluna, v in zip(("rendimento", "irrf", "decimo_terceiro", "irrf_decimo_terceiro"),
                             valores, strict=True):  # fmt: skip
            gabarito[f"{coluna}:{n}"] = v
        totais = [t + v for t, v in zip(totais, valores, strict=True)]
    impresso_totais = list(totais)
    if armadilha == "total":
        impresso_totais[0] += Decimal("100.00")
    for coluna, v in zip(("rendimento", "irrf", "decimo_terceiro", "irrf_decimo_terceiro"),
                         impresso_totais, strict=True):  # fmt: skip
        gabarito[f"total:{coluna}"] = v
    pagina = [
        "Receita Federal do Brasil - e-CAC",
        "RENDIMENTOS INFORMADOS POR FONTES PAGADORAS",
        f"Ano-calendário: {impresso_ano}",
        f"Beneficiário: Titular Sintético {i} CPF {_fmt_cpf(impresso_cpf)}",
        "Linha CNPJ da fonte pagadora Rendimento tributável IRRF 13º salário IRRF sobre o 13º",
        *linhas,
        "Total " + " ".join(brl(v) for v in impresso_totais),
    ]
    return DocSintetico(
        nome=f"ecac-fontes-{i:03d}", tipo="TD-RELATORIO-FONTES-PAGADORAS", paginas=[pagina],
        gabarito=gabarito, cpfs={"beneficiario": impresso_cpf},
        esperado="revisao" if armadilha else "ok", armadilha=armadilha, ano_calendario=ano,
        confianca_ocr=0.8 if armadilha == "ocr" else None, secoes=None,
    )  # fmt: skip


def numero_darf(rng: random.Random) -> str:
    """Número do documento de arrecadação (17 dígitos) que não tem cara de CPF."""
    while True:
        d = "".join(str(rng.randint(0, 9)) for _ in range(17))
        numero = f"{d[:2]}.{d[2:4]}.{d[4:9]}.{d[9:16]}-{d[16]}"
        if not contem_cpf(numero):
            return numero


def relacao_darfs(
    rng: random.Random, i: int, ano: int, armadilha: str | None = None
) -> DocSintetico:
    """Relação de DARFs pagos no ano (e-CAC): uma linha por DARF, só com o valor total."""
    cpf = cpf_sintetico(f"extrator-ecac-contribuinte-{i}")
    impresso_cpf = _dv_errado(cpf) if armadilha == "cpf_dv" else cpf
    gabarito: dict[str, str | int | Decimal | date] = {
        "ano_calendario": ano, "arrecadacao_inicio": date(ano, 1, 1),
        "arrecadacao_fim": date(ano, 12, 31),
    }  # fmt: skip
    linhas: list[str] = []
    total = Decimal(0)
    for k in range(1, rng.randint(1, 5) + 1):
        mes = rng.randint(1, 11)
        periodo = _fim_do_mes(ano, mes)
        pago = periodo + timedelta(days=rng.randint(5, 30))
        if armadilha == "arrecadacao_fora" and k == 1:
            pago = date(ano + 1, 1, 15)
        codigo = rng.choice(CODIGOS_DARF)
        valor = _reais(rng, 50, 80_000)
        numero = numero_darf(rng)
        n = f"{k:02d}"
        linhas.append(f"{n} {numero} {codigo} {d(periodo)} {d(pago)} {brl(valor)}")
        gabarito |= {
            f"numero_documento:{n}": numero.replace(".", "").replace("-", ""),
            f"codigo_receita:{n}": codigo, f"periodo_apuracao:{n}": periodo,
            f"data_arrecadacao:{n}": pago, f"valor_total:{n}": valor,
        }  # fmt: skip
        total += valor
    impresso_total = total + Decimal("100.00") if armadilha == "total" else total
    gabarito["total:valor_total"] = impresso_total
    pagina = [
        "Receita Federal do Brasil - e-CAC",
        "RELAÇÃO DE PAGAMENTOS - DOCUMENTOS DE ARRECADAÇÃO",
        f"Contribuinte: Contribuinte Sintético {i} CPF {_fmt_cpf(impresso_cpf)}",
        f"Período de arrecadação: 01/01/{ano} a 31/12/{ano}",
        "Linha Número do documento Código Período de apuração Arrecadação Valor total",
        *linhas,
        f"Total {brl(impresso_total)}",
    ]
    return DocSintetico(
        nome=f"ecac-darfs-{i:03d}", tipo="TD-RELACAO-DARFS", paginas=[pagina], gabarito=gabarito,
        cpfs={"contribuinte": impresso_cpf}, esperado="revisao" if armadilha else "ok",
        armadilha=armadilha, ano_calendario=ano,
        confianca_ocr=0.8 if armadilha == "ocr" else None, secoes=None,
    )  # fmt: skip


# ------------------------------------------------------------- ata de lucros (#222)

MESES = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro",
         "outubro", "novembro", "dezembro")  # fmt: skip
_ATE_VINTE = ("um", "dois", "três", "quatro", "cinco", "seis", "sete", "oito", "nove", "dez", "onze",
              "doze", "treze", "quatorze", "quinze", "dezesseis", "dezessete", "dezoito", "dezenove",
              "vinte")  # fmt: skip


def _numero_por_extenso(n: int) -> str:
    """De 1 a 39: o dia do mês e o fim do ano (dois mil e ...)."""
    if n <= 20:
        return _ATE_VINTE[n - 1]
    dezena = "vinte" if n < 30 else "trinta"
    return f"{dezena} e {_ATE_VINTE[n % 10 - 1]}" if n % 10 else dezena


def ata_lucros(rng: random.Random, i: int, ano: int, armadilha: str | None = None) -> DocSintetico:
    """Ata de ``ano`` que aprova lucros já apurados, em texto corrido: as frases quebram entre as
    linhas e, em duas páginas, no meio delas. Traz sempre o CNPJ de uma sócia, que não é o campo."""
    variante = rng.randrange(3)
    cnpj, socia = cnpj_sintetico(f"extrator-ata-{i}"), cnpj_sintetico(f"extrator-ata-socia-{i}")
    impresso = _dv_errado(cnpj) if armadilha == "cnpj_dv" else cnpj
    empresa = rng.choice(EMPRESAS)
    quando = date(ano, rng.randint(4, 12), rng.randint(1, 28))
    outra = quando + timedelta(days=1)
    periodo = ano + 1 if armadilha == "periodo_fora" else ano - rng.randint(0, 1)
    valor = _reais(rng, 20_000, 3_000_000)
    reais = f"R$ {brl(valor, rng.choice(MILHARES))}"
    aprovada = "rejeitada" if armadilha == "rejeitada" else "aprovada"
    forma, pagamento = rng.choice([
        ("parcela_unica", f"a pagar em parcela única em 30/05/{ano + 1}"),
        ("parcelado", f"em {rng.randint(2, 6)} parcelas semestrais, a primeira em junho de {ano + 1}"),
        (None, "na proporção das quotas de cada um"),
    ])  # fmt: skip
    extenso = f"{quando.day} de {MESES[quando.month - 1]} de {ano}"

    def inscrita(texto: str) -> str:  # a armadilha tira o CNPJ da empresa e deixa o da sócia
        return "" if armadilha == "cnpj_da_socia" else f"{texto} {_fmt_cnpj(impresso)}"

    def realizada(titulo: str) -> str:
        return f"{titulo} REALIZADA EM {d(outra)}" if armadilha == "datas_divergentes" else titulo

    # com muitos sócios qualificados, a decisão fica bem depois do título
    socios = "; ".join([
        *(f"Sócio Sintético {i}-{n}, brasileiro, casado, empresário, inscrito no CPF sob o nº"
          f" {_fmt_cpf(cpf_sintetico(f'extrator-ata-socio-{i}-{n}'))}, residente e domiciliado na Rua"
          f" Exemplo, {n}00, Cidade Exemplo, CEP 01000-000" for n in range(1, rng.choice((1, 4, 8)))),
        f"Sócio Sintético {i}, CPF {_fmt_cpf(cpf_sintetico(f'extrator-ata-socio-{i}'))}, e"
        f" Holding Sintética Ltda., CNPJ {_fmt_cnpj(socia)}",
    ])  # fmt: skip
    if variante == 0:
        paragrafos = [
            empresa.upper(),
            inscrita("NIRE 35.200.000.000 - CNPJ nº") or "NIRE 35.200.000.000",
            realizada("ATA DE REUNIÃO DE SÓCIOS"),
            f"Data, hora e local: {extenso}, às 10h, na sede social, Avenida Exemplo, 1500.",
            f"Presença: a totalidade do capital social: {socios}.",
            f"Ordem do dia: deliberar sobre a distribuição dos lucros acumulados até {periodo}.",
            f"Deliberação: {aprovada} por unanimidade a distribuição de {reais} de lucros apurados"
            f" nos exercícios de {periodo - 2} a {periodo}, {pagamento}.",
            "Nada mais havendo a tratar, lavrou-se a presente ata, lida por todos.",
            f"Cidade Exemplo, {extenso}.",
        ]
    elif variante == 1:
        dia = (
            "Ao primeiro dia" if quando.day == 1 else f"Aos {_numero_por_extenso(quando.day)} dias"
        )
        paragrafos = [
            realizada("ATA DE REUNIÃO DE SÓCIOS PARA DISTRIBUIÇÃO DE LUCROS"),
            f"{dia} do mês de {MESES[quando.month - 1]} do ano de dois mil e"
            f" {_numero_por_extenso(ano - 2000)}, às dez horas, na sede da empresa {empresa}, situada na"
            f" Avenida Exemplo, 1500, conjunto 12, CEP 01000-000{inscrita(', inscrita no CNPJ sob o nº')},"
            f" reuniram-se os sócios, representando a totalidade do capital social: {socios}.",
            f"Foi {aprovada}, sem ressalvas, a distribuição de lucros acumulados, conforme balanço"
            f" levantado em 31/03/{periodo}, no valor total de {reais}, {pagamento}.",
            "Nada mais havendo a tratar, foi encerrada a reunião e lavrada esta ata.",
        ]
    else:
        titulo = "ATA DA ASSEMBLEIA GERAL EXTRAORDINÁRIA"
        paragrafos = [
            f"{empresa.upper()} | NIRE 35.300.000.000{inscrita(' | CNPJ/MF nº')}",
            realizada(titulo)
            if armadilha == "datas_divergentes"
            else f"{titulo} DE {extenso.upper()}",
            f"1. Data, hora e local: realizada no dia {d(quando)}, às 10 horas, na sede da companhia.",
            f"2. Presença: acionistas com 100% do capital social: {socios}.",
            f"3. Deliberações: {aprovada} a distribuição de dividendos no montante de {reais}, à conta"
            f" de lucros apurados até 31/12/{periodo}, {pagamento}.",
            "4. Encerramento: lavrada a ata em forma de sumário, assinada pelos presentes.",
        ]
    largura = rng.randint(60, 110)
    linhas = [linha for p in paragrafos for linha in textwrap.wrap(p, largura)]
    corte = rng.randint(3, len(linhas) - 1) if rng.random() < 0.5 else len(linhas)
    gabarito: dict[str, str | int | Decimal | date] = {
        "cnpj_empresa": impresso, "data_ata": quando, "periodo_apuracao": periodo,
        "valor_aprovado": valor, **({"forma_pagamento": forma} if forma else {}),
    }  # fmt: skip
    return DocSintetico(
        nome=f"ata-lucros-{i:03d}", tipo="TD-ATA-APROVACAO-LUCROS",
        paginas=[p for p in (linhas[:corte], linhas[corte:]) if p], gabarito=gabarito,
        esperado="revisao" if armadilha else "ok", armadilha=armadilha, ano_calendario=ano,
        confianca_ocr=0.8 if armadilha == "ocr" else None,
        secoes=None,  # o Classificador já tem cenários próprios de ata (evals/classificador)
    )  # fmt: skip


def lote(n_por_tipo: int, semente: int = 7, ano: int = 2025) -> list[DocSintetico]:
    """``n_por_tipo`` documentos limpos de cada tipo e uma armadilha de cada espécie."""
    rng = random.Random(semente)  # noqa: S311  (dado sintético reprodutível, não criptografia)
    docs = [informe_pj(rng, i, ano) for i in range(n_por_tipo)]
    docs += [darf(rng, i, ano) for i in range(n_por_tipo)]
    docs += [informe_pj(rng, 900 + k, ano, a) for k, a in enumerate(ARMADILHAS_INFORME)]
    docs += [darf(rng, 900 + k, ano, a) for k, a in enumerate(ARMADILHAS_DARF)]
    docs += [informe_financeiro(rng, i, ano) for i in range(n_por_tipo)]
    docs += [recibo(rng, i, ano) for i in range(n_por_tipo)]
    docs += [informe_financeiro(rng, 900 + k, ano, a) for k, a in enumerate(ARMADILHAS_FINANCEIRO)]
    docs += [recibo(rng, 900 + k, ano, a) for k, a in enumerate(ARMADILHAS_RECIBO)]
    # consultas do e-CAC (#132): fora do conjunto do Classificador por enquanto (secoes None)
    docs += [relatorio_fontes(rng, i, ano) for i in range(n_por_tipo)]
    docs += [relacao_darfs(rng, i, ano) for i in range(n_por_tipo)]
    docs += [relatorio_fontes(rng, 900 + k, ano, a) for k, a in enumerate(ARMADILHAS_FONTES)]
    docs += [relacao_darfs(rng, 900 + k, ano, a) for k, a in enumerate(ARMADILHAS_RELACAO)]
    # no fim: um tipo novo não muda o sorteio dos outros
    docs += [ata_lucros(rng, i, ano) for i in range(n_por_tipo)]
    docs += [ata_lucros(rng, 900 + k, ano, a) for k, a in enumerate(ARMADILHAS_ATA)]
    return docs
