"""PDF SINTÉTICO no layout da impressão da Declaração de Ajuste Anual (programa da Receita).

Dados inventados, CPFs sintéticos. Paginação com cabeçalho e rodapé repetidos, discriminação
longa quebrada em várias linhas e totais impressos por ficha (que podem ser adulterados para
testar a validação). ``de_spec`` gera a declaração do exercício ANTERIOR de cada dossiê
sintético do #11 (mesmas pessoas e empresas), para o Verificador conferir saldos de abertura.

``reportlab`` é dependência de desenvolvimento: este módulo não entra na imagem da api.
"""

from __future__ import annotations

import io
import textwrap
from dataclasses import dataclass, field
from decimal import Decimal

from reportlab.pdfgen import canvas  # type: ignore[import-untyped]

from irpf_ai.pipelines.declaracao.dbk import (
    CAMPOS,
    CPF_DO_REGISTRO,
    LARGURAS,
    QT_T9,
    QT_TOTAL,
    campo_t9,
)
from irpf_ai.pipelines.sinteticos import Spec, cnpj_sintetico, cpf_sintetico

_A4 = (595.0, 842.0)


def brl(v: Decimal) -> str:
    inteiro, centavos = f"{v:.2f}".split(".")
    sinal = "-" if inteiro.startswith("-") else ""
    inteiro = inteiro.lstrip("-")
    grupos: list[str] = []
    while inteiro:
        grupos.insert(0, inteiro[-3:])
        inteiro = inteiro[:-3]
    return f"{sinal}{'.'.join(grupos)},{centavos}"


@dataclass
class DeclaracaoSintetica:
    nome: str = "Contribuinte Sintético"
    cpf: str = "529.982.247-25"
    nascimento: str = "01/01/1970"
    exercicio: int = 2026
    ano_calendario: int = 2025
    dependentes: list[tuple[str, str, str, str]] = field(default_factory=list)
    rendimentos_pj: list[tuple[str, str, list[Decimal]]] = field(default_factory=list)
    pagamentos: list[tuple[str, str, str, list[Decimal]]] = field(default_factory=list)
    bens: list[tuple[str, str, str, str, Decimal, Decimal]] = field(default_factory=list)
    dividas: list[tuple[str, str, Decimal, Decimal, Decimal]] = field(default_factory=list)
    totais_adulterados: dict[str, list[Decimal]] = field(default_factory=dict)
    sem_total: set[str] = field(default_factory=set)

    def _total(self, ficha: str, colunas: list[list[Decimal]]) -> list[str]:
        if ficha in self.sem_total:
            return []
        valores = self.totais_adulterados.get(ficha) or [
            sum(c, Decimal("0")) for c in zip(*colunas, strict=True)
        ]
        return ["TOTAL " + " ".join(brl(v) for v in valores)]

    def linhas(self) -> list[str]:
        ac, ant = self.ano_calendario, self.ano_calendario - 1
        saida = [
            "DECLARAÇÃO DE AJUSTE ANUAL",
            f"EXERCÍCIO {self.exercicio} ANO-CALENDÁRIO {ac}",
            "IDENTIFICAÇÃO DO CONTRIBUINTE",
            f"Nome: {self.nome}",
            f"CPF: {self.cpf}",
            f"Data de Nascimento: {self.nascimento}",
        ]
        if self.dependentes:
            saida += ["DEPENDENTES", "CÓDIGO RELAÇÃO DATA DE NASCIMENTO CPF"]
            saida += [f"{c} {r} {n} {cpf}" for c, r, n, cpf in self.dependentes]
        if self.rendimentos_pj:
            saida += [
                "RENDIMENTOS TRIBUTÁVEIS RECEBIDOS DE PESSOA JURÍDICA PELO TITULAR",
                "NOME DA FONTE PAGADORA CNPJ RENDIMENTOS CONTRIB. PREV. IMPOSTO RETIDO 13º IRRF 13º",
            ]
            saida += [f"{f} {c} {' '.join(brl(v) for v in vs)}" for f, c, vs in self.rendimentos_pj]
            saida += self._total("rendimentos_pj", [vs for _, _, vs in self.rendimentos_pj])
        if self.pagamentos:
            saida += [
                "PAGAMENTOS EFETUADOS",
                "CÓDIGO NOME DO BENEFICIÁRIO CPF/CNPJ VALOR PAGO PARC. NÃO DEDUTÍVEL",
            ]
            saida += [
                f"{c} {n} {d} {' '.join(brl(v) for v in vs)}" for c, n, d, vs in self.pagamentos
            ]
            saida += self._total("pagamentos", [vs for *_, vs in self.pagamentos])
        if self.bens:
            saida += [
                "DECLARAÇÃO DE BENS E DIREITOS",
                f"GRUPO CÓDIGO DISCRIMINAÇÃO SITUAÇÃO EM 31/12/{ant} SITUAÇÃO EM 31/12/{ac}",
            ]
            for g, c, disc, pais, a, b in self.bens:
                partes = textwrap.wrap(disc, 60) or [""]
                saida.append(f"{g} {c} {partes[0]} {brl(a)} {brl(b)}")
                saida += partes[1:]
                saida.append(f"Localização (País): {pais}")
            saida += self._total("bens", [[a, b] for *_, a, b in self.bens])
        if self.dividas:
            saida += [
                "DÍVIDAS E ÔNUS REAIS",
                f"CÓDIGO DISCRIMINAÇÃO SITUAÇÃO EM 31/12/{ant} SITUAÇÃO EM 31/12/{ac} VALOR PAGO",
            ]
            for c, disc, a, b, p in self.dividas:
                partes = textwrap.wrap(disc, 60) or [""]
                saida.append(f"{c} {partes[0]} {brl(a)} {brl(b)} {brl(p)}")
                saida += partes[1:]
            saida += self._total("dividas", [[a, b, p] for _, _, a, b, p in self.dividas])
        saida.append("RESUMO DA DECLARAÇÃO")
        return saida

    def dbk(self) -> bytes:
        """O mesmo conteúdo no arquivo do programa (.DBK), pelo leiaute de ``dbk.py``."""
        cpf = "".join(ch for ch in self.cpf if ch.isdigit())

        def reg(registro: str, /, **valores: str | Decimal) -> str:
            linha = registro.ljust(LARGURAS[registro])
            if registro != "IR":
                valores = {"_cpf": cpf, **valores}
            for nome, v in valores.items():
                campo = CPF_DO_REGISTRO if nome == "_cpf" else CAMPOS[registro][nome]
                if isinstance(v, Decimal):
                    txt = str(int(v.scaleb(campo.decimais or 0))).zfill(campo.tamanho)
                else:
                    txt = v.ljust(campo.tamanho)[: campo.tamanho]
                i = campo.inicio - 1
                linha = linha[:i] + txt + linha[i + campo.tamanho :]
            return linha

        def dig(texto: str) -> str:
            return "".join(ch for ch in texto if ch.isdigit())

        linhas = [
            reg(
                "IR",
                sistema="IRPF",
                exercicio=str(self.exercicio),
                ano_base=str(self.ano_calendario),
                cpf=cpf,
            ),
            reg("16", nome=self.nome, nascimento=dig(self.nascimento)),
        ]
        if "bens" not in self.sem_total:
            soma = [sum((b[i] for b in self.bens), Decimal("0")) for i in (4, 5)]
            somd = [sum((x[i] for x in self.dividas), Decimal("0")) for i in (2, 3)]
            ba, bt = self.totais_adulterados.get("bens", soma)[:2]
            da, dt = self.totais_adulterados.get("dividas", somd)[:2]
            linhas.append(
                reg("20", bens_anterior=ba, bens_atual=bt, dividas_anterior=da, dividas_atual=dt)
            )
        for fonte, cnpj, (r, prev, irrf, dec, irrf13) in self.rendimentos_pj:
            linhas.append(
                reg(
                    "21",
                    cnpj=dig(cnpj),
                    fonte=fonte,
                    rendimentos=r,
                    previdencia=prev,
                    imposto_retido=irrf,
                    decimo_terceiro=dec,
                    irrf_decimo_terceiro=irrf13,
                )
            )
        for codigo, _relacao, nasc, cpf_dep in self.dependentes:
            linhas.append(reg("25", codigo=codigo, nascimento=dig(nasc), cpf=dig(cpf_dep)))
        for codigo, benef, doc, (pago, nao_ded) in self.pagamentos:
            linhas.append(
                reg(
                    "26",
                    codigo=codigo,
                    documento=dig(doc),
                    beneficiario=benef,
                    tipo_documento="1" if len(dig(doc)) == 11 else "2",
                    valor_pago=pago,
                    parcela_nao_dedutivel=nao_ded,
                )
            )
        for grupo, codigo, disc, pais, ant, atual in self.bens:
            cod_pais = pais.split(" - ")[0]
            linhas.append(
                reg(
                    "27",
                    codigo=codigo,
                    exterior="0" if cod_pais == "105" else "1",
                    pais=cod_pais,
                    discriminacao=disc,
                    saldo_anterior=ant,
                    saldo_atual=atual,
                    grupo=grupo,
                )
            )
        for codigo, disc, ant, atual, pago in self.dividas:
            linhas.append(
                reg(
                    "28",
                    codigo=codigo,
                    discriminacao=disc,
                    saldo_anterior=ant,
                    saldo_atual=atual,
                    pago_no_ano=pago,
                )
            )
        trailer = reg("T9")
        i = QT_TOTAL.inicio - 1
        trailer = (
            trailer[:i] + str(len(linhas)).zfill(QT_TOTAL.tamanho) + trailer[i + QT_TOTAL.tamanho :]
        )
        for codigo in QT_T9:
            c = campo_t9(codigo)
            q = str(sum(1 for x in linhas if x[:2] == codigo)).zfill(c.tamanho)
            trailer = trailer[: c.inicio - 1] + q + trailer[c.inicio - 1 + c.tamanho :]
        linhas.append(trailer)
        return ("\r\n".join(linhas) + "\r\n").encode("latin-1")

    def pdf(self, linhas_por_pagina: int = 40) -> bytes:
        linhas = self.linhas()
        paginas = [
            linhas[i : i + linhas_por_pagina] for i in range(0, len(linhas), linhas_por_pagina)
        ]
        buffer = io.BytesIO()
        c = canvas.Canvas(buffer, pagesize=_A4, invariant=True)  # bytes estáveis: mesmo hash
        for n, pagina in enumerate(paginas, start=1):
            c.setFont("Helvetica", 8)
            c.drawString(40, _A4[1] - 30, "IMPOSTO SOBRE A RENDA - PESSOA FÍSICA")
            c.drawString(40, _A4[1] - 42, f"NOME: {self.nome} CPF: {self.cpf}")
            y = _A4[1] - 70
            for linha in pagina:
                c.drawString(40, y, linha)
                y -= 17
            c.drawString(250, 25, f"Página {n} de {len(paginas)}")
            c.showPage()
        c.save()
        return buffer.getvalue()


def completa() -> DeclaracaoSintetica:
    """Uma declaração com todas as fichas lidas e discriminação longa."""
    dec = Decimal
    return DeclaracaoSintetica(
        dependentes=[("21", "Filho(a) ou enteado(a) até 21 anos", "01/02/2012", "111.444.777-35")],
        rendimentos_pj=[
            (
                "Lúmen Tecnologia Ltda",
                "11.222.333/0001-81",
                [
                    dec("120000.00"),
                    dec("9000.00"),
                    dec("18000.50"),
                    dec("10000.00"),
                    dec("1200.00"),
                ],
            ),
            (
                "Vértice Serviços Ltda",
                "11.444.777/0001-61",
                [dec("24000.00"), dec("0.00"), dec("360.00"), dec("0.00"), dec("0.00")],
            ),
        ],
        pagamentos=[
            ("10", "Clínica Santa Aurora", "11.222.333/0001-81", [dec("3200.00"), dec("0.00")])
        ],
        bens=[
            (
                "01",
                "11",
                "Apartamento residencial na Rua Sintética, 100, apto 51, São Paulo/SP, adquirido em 2015 com recursos próprios, matrícula 12345",
                "105 - BRASIL",
                dec("850000.00"),
                dec("850000.00"),
            ),
            (
                "04",
                "02",
                "Conta corrente e CDB no Banco Aurora",
                "105 - BRASIL",
                dec("62400.00"),
                dec("78150.40"),
            ),
            (
                "07",
                "01",
                "Conta em corretora nos Estados Unidos",
                "249 - ESTADOS UNIDOS",
                dec("410000.00"),
                dec("455300.00"),
            ),
        ],
        dividas=[
            (
                "11",
                "Financiamento imobiliário junto à Austral Crédito, contrato sintético 999",
                dec("410000.00"),
                dec("382500.00"),
                dec("41000.00"),
            )
        ],
    )


# ------------------------------------------------- declaração anterior dos dossiês do #11


def _cpf(chave: str) -> str:
    c = cpf_sintetico(chave)
    return f"{c[:3]}.{c[3:6]}.{c[6:9]}-{c[9:]}"


def _cnpj(chave: str) -> str:
    c = cnpj_sintetico(chave)
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"


# TipoItem do #11 -> (grupo, código) na ficha de bens; país ISO -> código e nome impressos.
_BEM = {
    "TI-IMOVEL": ("01", "11"),
    "TI-ACOES-CUSTODIA": ("03", "01"),
    "TI-PARTICIPACAO-SOCIETARIA": ("03", "02"),
    "TI-ENTIDADE-CONTROLADA-EXTERIOR": ("03", "02"),
    "TI-CONTA-APLICACAO": ("04", "02"),
    "TI-EMPRESTIMO-CONCEDIDO": ("05", "01"),
    "TI-APLICACAO-EXTERIOR": ("06", "01"),
}
_PAIS = {"BR": "105 - BRASIL", "US": "249 - ESTADOS UNIDOS", "KY": "137 - CAYMAN, ILHAS",
         "PT": "607 - PORTUGAL", "CH": "767 - SUICA", "UY": "845 - URUGUAI",
         "VG": "863 - VIRGENS, ILHAS (BRITANICAS)", "LU": "445 - LUXEMBURGO"}  # fmt: skip
_DEPENDENTE = {"filho": ("21", "Filho(a) ou enteado(a) até 21 anos"), "conjuge": ("11", "Cônjuge")}


def de_spec(spec: Spec) -> dict[str, DeclaracaoSintetica]:
    """Declaração do exercício anterior de cada dossiê sintético (chave: id do dossiê).

    Situação em 31/12 do ano-calendário anterior = saldo do ano anterior na especificação
    (o saldo de abertura do dossiê); a do ano antes dele repete o valor. Item sem saldo
    no ano anterior não existia e fica fora. Rendimentos de PJ e pagamentos repetem os do
    dossiê (inventados, como todo o resto).
    """
    ac = spec.ano_calendario - 1
    graus = {(p.de, p.para): p.grau for p in spec.parentescos}
    saida: dict[str, DeclaracaoSintetica] = {}
    for d in spec.dossies:
        dec = DeclaracaoSintetica(
            nome=spec.pessoas[d.titular],
            cpf=_cpf(d.titular),
            exercicio=spec.exercicio - 1,
            ano_calendario=ac,
        )
        for dep in d.dependentes:
            codigo, relacao = _DEPENDENTE[graus[(dep, d.titular)]]
            dec.dependentes.append((codigo, relacao, "01/01/2010", _cpf(dep)))
        for it in d.itens:
            saldo = Decimal(str(it.saldos.get(ac, 0)))
            if not saldo:
                continue
            if it.tipo == "TI-DIVIDA-FINANCIAMENTO":
                dec.dividas.append(("11", it.identificador, saldo, saldo, Decimal("0")))
                continue
            grupo, codigo = _BEM[it.tipo]
            dec.bens.append((grupo, codigo, it.identificador, _PAIS[it.pais], saldo, saldo))
        for f in d.fatos:
            if f.natureza == "rendimento_tributavel_pj" and f.contraparte:
                valores = [Decimal(str(f.valor)), Decimal("0"), Decimal(str(f.imposto or 0))]
                dec.rendimentos_pj.append(
                    (
                        spec.pessoas_juridicas[f.contraparte],
                        _cnpj(f.contraparte),
                        [*valores, Decimal("0"), Decimal("0")],
                    )
                )
            elif f.natureza == "pagamento_dedutivel" and f.contraparte:
                dec.pagamentos.append(
                    (
                        "10",
                        spec.pessoas_juridicas[f.contraparte],
                        _cnpj(f.contraparte),
                        [Decimal(str(f.valor)), Decimal("0")],
                    )
                )
        saida[d.id] = dec
    return saida
