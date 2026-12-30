"""Arquivo da declaração do programa IRPF (.DBK/.DEC/.BAK) → ``DeclaracaoExtraida``.

DETERMINÍSTICO, sem LLM (#18). O arquivo é texto ASCII de largura fixa: cada linha é um
registro, e os 2 primeiros caracteres dão o código (``IR`` header, ``16`` identificação,
``27`` bem, ``T9`` trailer...). O LEIAUTE (posições) vem do programa IRPF 2026 público
(v1.5, ``irpf.jar`` → ``mapeamentoTxt.xml``, bloco ``ARQ_IRPF``; ADR 0016). A largura de
cada registro é a soma dos campos desse leiaute; só os campos lidos estão em ``CAMPOS``.

A validação usa o que o próprio arquivo declara: largura de cada registro, o CPF do header
repetido em todo registro, as quantidades por registro do trailer ``T9`` e os totais de
bens e de dívidas do registro ``20``. Qualquer falha deixa a declaração em ``revisao``.
Divergências citam código de registro e campo, nunca CPF, nome ou valor.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from irpf_ai.core.security import cpf_valido
from irpf_ai.pipelines.declaracao.parser import (
    Bem,
    DeclaracaoExtraida,
    Dependente,
    Divida,
    Pagamento,
    RendimentoPJ,
)


@dataclass(frozen=True)
class Campo:
    inicio: int  # 1-based, como no leiaute
    tamanho: int
    decimais: int | None = None  # numérico com casas decimais implícitas

    def fatia(self, linha: str) -> str:
        return linha[self.inicio - 1 : self.inicio - 1 + self.tamanho]


# Largura de cada registro do bloco ARQ_IRPF (soma dos campos no leiaute).
LARGURAS: dict[str, int] = {
    "IR": 1244, "16": 930, "17": 361, "18": 744, "19": 346, "20": 926, "21": 170, "22": 167,
    "23": 40, "24": 40, "25": 224, "26": 671, "27": 1251, "28": 576, "30": 164, "31": 179,
    "32": 181, "33": 127, "34": 110, "35": 331, "36": 46, "37": 103, "38": 468, "39": 193,
    "40": 641, "41": 153, "42": 170, "43": 114, "45": 216, "46": 48, "47": 227, "48": 48,
    "49": 71, "50": 178, "51": 52, "52": 181, "53": 85, "54": 567, "55": 575, "56": 78,
    "57": 103, "58": 102, "59": 38, "60": 299, "61": 926, "62": 644, "63": 876, "64": 881,
    "65": 121, "66": 116, "67": 190, "68": 335, "69": 151, "70": 185, "71": 444, "72": 235,
    "73": 152, "74": 299, "75": 243, "76": 135, "80": 123, "81": 134, "82": 127, "83": 52,
    "84": 144, "85": 178, "86": 191, "87": 53, "88": 131, "89": 186, "90": 126, "91": 93,
    "92": 93, "93": 127, "94": 127, "95": 127, "96": 127, "97": 188, "98": 127, "99": 127,
    "T9": 449,
}  # fmt: skip

_C = Campo


def _V(inicio: int) -> Campo:  # noqa: N802 - valor monetário: 13 dígitos, 2 casas implícitas
    return Campo(inicio, 13, 2)


CAMPOS: dict[str, dict[str, Campo]] = {
    "IR": {"sistema": _C(1, 8), "exercicio": _C(9, 4), "ano_base": _C(13, 4), "cpf": _C(22, 11)},
    "16": {"nome": _C(14, 60), "nascimento": _C(361, 8)},
    "20": {
        "bens_anterior": _V(405),
        "bens_atual": _V(418),
        "dividas_anterior": _V(431),
        "dividas_atual": _V(444),
    },
    "21": {
        "cnpj": _C(14, 14),
        "fonte": _C(28, 60),
        "rendimentos": _V(88),
        "previdencia": _V(101),
        "decimo_terceiro": _V(114),
        "imposto_retido": _V(127),
        "irrf_decimo_terceiro": _V(148),
    },
    "25": {"codigo": _C(19, 2), "nascimento": _C(81, 8), "cpf": _C(89, 11)},
    "26": {
        "codigo": _C(14, 2),
        "documento": _C(21, 14),
        "beneficiario": _C(35, 60),
        "valor_pago": _V(106),
        "parcela_nao_dedutivel": _V(119),
    },
    "27": {
        "codigo": _C(14, 2),
        "exterior": _C(16, 1),
        "pais": _C(17, 3),
        "discriminacao": _C(20, 512),
        "saldo_anterior": _V(532),
        "saldo_atual": _V(545),
        "grupo": _C(1101, 2),
    },
    "28": {
        "codigo": _C(14, 2),
        "discriminacao": _C(16, 512),
        "saldo_anterior": _V(528),
        "saldo_atual": _V(541),
        "pago_no_ano": _V(554),
    },
}
CPF_DO_REGISTRO = Campo(3, 11)  # todo registro, menos o header, repete o CPF do declarante
# Trailer T9: QT_Rnn (5 dígitos) em 20 + 5*(nn-16); os códigos abaixo têm quantidade.
QT_T9 = (  # noqa: SIM905 - lista longa de códigos fica legível numa string
    "16 17 18 19 20 21 22 23 24 25 26 27 28 30 32 34 35 36 37 38 39 40 41 42 43 45 46 47 48 49 "
    "50 51 52 53 54 55 56 57 58 59 60 61 62 63 64 65 66 67 68 69 70 71 72 73 74 75 76 80 81 83 "
    "84 85 86 87 88 89 90 91 92"
).split()


def campo_t9(codigo: str) -> Campo:
    return Campo(20 + 5 * (int(codigo) - 16), 5)


LIDOS = frozenset({"IR", "16", "20", "21", "25", "26", "27", "28", "T9"})


def _data(ddmmaaaa: str) -> str:
    return f"{ddmmaaaa[:2]}/{ddmmaaaa[2:4]}/{ddmmaaaa[4:]}"


def _cpf(d: str) -> str:
    return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"


def _cnpj(d: str) -> str:
    return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"


def _documento(bruto: str) -> str:
    d = bruto.strip()
    return _cpf(d) if len(d) == 11 else _cnpj(d) if len(d) == 14 else ""


class _Leitor:
    def __init__(self, d: DeclaracaoExtraida) -> None:
        self.d = d

    def texto(self, reg: str, nome: str, linha: str) -> str:
        return CAMPOS[reg][nome].fatia(linha).strip()

    def valor(self, reg: str, nome: str, linha: str) -> Decimal:
        bruto = CAMPOS[reg][nome].fatia(linha).strip() or "0"
        if not bruto.isdigit():
            self.d.divergencias.append(f"registro {reg}: campo {nome} não numérico")
            return Decimal("0")
        return Decimal(int(bruto)).scaleb(-(CAMPOS[reg][nome].decimais or 0))


def ler_dbk(conteudo: bytes) -> DeclaracaoExtraida:
    d = DeclaracaoExtraida()
    linhas = [x for x in conteudo.decode("latin-1").splitlines() if x]
    if not linhas or linhas[0][:2] != "IR" or linhas[0][:8].strip() != "IRPF":
        d.divergencias.append("header IRPF ausente")
        d.status = "revisao"
        return d
    lr = _Leitor(d)
    cab = linhas[0]
    if lr.texto("IR", "exercicio", cab).isdigit() and lr.texto("IR", "ano_base", cab).isdigit():
        d.exercicio = int(lr.texto("IR", "exercicio", cab))
        d.ano_calendario = int(lr.texto("IR", "ano_base", cab))
    cpf = lr.texto("IR", "cpf", cab)
    d.cpf = _cpf(cpf) if len(cpf) == 11 else None

    contagem: Counter[str] = Counter()
    largura_errada: Counter[str] = Counter()
    cpf_diferente: Counter[str] = Counter()
    totais: dict[str, Decimal] = {}
    trailer: str | None = None
    for n, linha in enumerate(linhas, start=1):
        reg = linha[:2]
        if reg not in LARGURAS:
            d.divergencias.append(f"linha {n}: registro desconhecido")
            continue
        contagem[reg] += 1
        if len(linha) != LARGURAS[reg]:
            largura_errada[reg] += 1
            continue
        if reg != "IR" and CPF_DO_REGISTRO.fatia(linha) != cpf:
            cpf_diferente[reg] += 1
        if reg not in LIDOS:
            d.registros_ignorados[reg] = d.registros_ignorados.get(reg, 0) + 1
        elif reg == "16":
            d.nome = lr.texto("16", "nome", linha)
            d.nascimento = _data(lr.texto("16", "nascimento", linha))
        elif reg == "20":
            totais = {k: lr.valor("20", k, linha) for k in CAMPOS["20"]}
        elif reg == "21":
            d.rendimentos_pj.append(
                RendimentoPJ(
                    fonte=lr.texto("21", "fonte", linha),
                    cnpj=_cnpj(lr.texto("21", "cnpj", linha)),
                    rendimentos=lr.valor("21", "rendimentos", linha),
                    previdencia=lr.valor("21", "previdencia", linha),
                    imposto_retido=lr.valor("21", "imposto_retido", linha),
                    decimo_terceiro=lr.valor("21", "decimo_terceiro", linha),
                    irrf_decimo_terceiro=lr.valor("21", "irrf_decimo_terceiro", linha),
                    pagina=n,
                )
            )
        elif reg == "25":
            d.dependentes.append(
                Dependente(
                    codigo=lr.texto("25", "codigo", linha),
                    relacao="",  # o arquivo só traz o código da relação
                    nascimento=_data(lr.texto("25", "nascimento", linha)),
                    cpf=_cpf(lr.texto("25", "cpf", linha)),
                    pagina=n,
                )
            )
        elif reg == "26":
            d.pagamentos.append(
                Pagamento(
                    codigo=lr.texto("26", "codigo", linha),
                    beneficiario=lr.texto("26", "beneficiario", linha),
                    documento=_documento(CAMPOS["26"]["documento"].fatia(linha)),
                    valor_pago=lr.valor("26", "valor_pago", linha),
                    parcela_nao_dedutivel=lr.valor("26", "parcela_nao_dedutivel", linha),
                    pagina=n,
                )
            )
        elif reg == "27":
            d.bens.append(
                Bem(
                    grupo=lr.texto("27", "grupo", linha),
                    codigo=lr.texto("27", "codigo", linha),
                    discriminacao=lr.texto("27", "discriminacao", linha),
                    saldo_anterior=lr.valor("27", "saldo_anterior", linha),
                    saldo_atual=lr.valor("27", "saldo_atual", linha),
                    pagina=n,
                    pais_codigo=lr.texto("27", "pais", linha) or None,
                )
            )
        elif reg == "28":
            d.dividas.append(
                Divida(
                    codigo=lr.texto("28", "codigo", linha),
                    discriminacao=lr.texto("28", "discriminacao", linha),
                    saldo_anterior=lr.valor("28", "saldo_anterior", linha),
                    saldo_atual=lr.valor("28", "saldo_atual", linha),
                    pago_no_ano=lr.valor("28", "pago_no_ano", linha),
                    pagina=n,
                )
            )
        elif reg == "T9":
            trailer = linha
    for reg, q in sorted(largura_errada.items()):
        d.divergencias.append(f"registro {reg}: {q} linha(s) com largura fora do leiaute")
    for reg, q in sorted(cpf_diferente.items()):
        d.divergencias.append(f"registro {reg}: {q} linha(s) com CPF diferente do header")
    _validar(d, contagem, trailer, totais)
    return d


def _validar(
    d: DeclaracaoExtraida, contagem: Counter[str], trailer: str | None, totais: dict[str, Decimal]
) -> None:
    if trailer is None:
        d.divergencias.append("trailer T9 ausente")
    else:
        for reg in QT_T9:
            q = campo_t9(reg).fatia(trailer)
            if not q.isdigit() or int(q) != contagem.get(reg, 0):
                d.divergencias.append(f"T9: quantidade do registro {reg} difere do arquivo")
    if (d.bens or d.dividas) and not totais:
        d.divergencias.append("registro 20 ausente: totais de bens e dívidas não conferidos")
    elif totais:
        for ficha, itens in (("bens", d.bens), ("dividas", d.dividas)):
            for campo, total in (("saldo_anterior", "anterior"), ("saldo_atual", "atual")):
                soma = sum((getattr(i, campo) for i in itens), Decimal("0"))
                if soma != totais[f"{ficha}_{total}"]:
                    d.divergencias.append(f"{ficha}.{campo}: soma dos itens difere do registro 20")
        d.totais["bens"] = [totais["bens_anterior"], totais["bens_atual"]]
        d.totais["dividas"] = [totais["dividas_anterior"], totais["dividas_atual"]]
    cpfs_pagamento = [p.documento for p in d.pagamentos if len(p.documento) == 14]
    for c in [d.cpf, *(x.cpf for x in d.dependentes), *cpfs_pagamento]:
        if c is None or not cpf_valido(c):
            d.divergencias.append("CPF ausente ou com dígito verificador inválido")
    if d.divergencias:
        d.status = "revisao"
