"""V10: DARFs, duplicidade, atraso, código e período (#132).

"Cada DARF da relação confere com o comprovante sem duplicidade, pagamento em atraso, código ou
período de apuração divergente." A V10 lê o MESMO casamento da V03 (``darfs.casar``, sem
refazê-lo) e só responde pelas linhas que TÊM comprovante: a linha sem comprovante é da V03, a
ambígua também (inconclusiva lá), e nenhum alvo cai nas duas.

- **Âncora e tipos:** o CONFRONTA da V10 para a relação do e-CAC e os tipos de comprovante que
  ela confronta (consulta comum, ``darfs.CONSULTA_DARFS``). Âncora rejeitada ou sem tipo: nada.
- **Duplicidade:** a linha coberta (ou REDARF) tem, na relação, outra linha do mesmo código,
  período e valor: pago duas vezes. Cita as outras linhas.
- **Atraso:** o pagamento (a data da relação; sem ela, a do comprovante) é depois do vencimento
  do comprovante. Pagar no dia do vencimento confere. Sem vencimento, não há como saber: nada.
  Se a linha é coberta por mais de um comprovante e eles discordam sobre o atraso,
  ``inconclusivo``.
- **Código ou período divergente:** a linha REDARF (o mesmo pagamento, valor e data, com outro
  código ou período no comprovante).

Comparações em código (datas ISO e ``Decimal``). Um achado por linha (o alvo é o fato do
e-CAC), ``divergente`` com todas as causas na explicação, que cita as datas e os valores do
comprovante; o valor total da linha contra o do comprovante vai em ``valores``.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any, ClassVar

from irpf_ai.checks.verificador.contrato import (
    Achado,
    LeitorGrafo,
    StatusGrafo1,
    ValorComparado,
    registrar,
)
from irpf_ai.checks.verificador.regras.darfs import (
    CONSULTA_DARFS,
    TOLERANCIA,
    Casado,
    Linha,
    casar,
    linha,
    status_dos,
    valor,
)

RELACAO = "TD-RELACAO-DARFS"
NATUREZA = "imposto_pago_darf"
FONTE_ECAC = "ecac"
PROPOSTO = "proposto"
REJEITADO = "rejeitado"
MOTIVO_ATRASO = (
    "os comprovantes que cobrem a linha discordam sobre o pagamento depois do vencimento"
)


def _atraso(x: Linha, comprovante: Linha) -> bool | None:
    """Pago depois do vencimento? ``None`` sem data de pagamento ou sem vencimento."""
    pagamento = x.data or comprovante.data
    if pagamento is None or comprovante.vencimento is None:
        return None
    return pagamento > comprovante.vencimento  # AAAA-MM-DD: a ordem do texto é a da data


def _brl(v: Decimal | None) -> str:
    return (
        "?" if v is None else f"R$ {v:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    )


def _mesma_guia(a: Linha, b: Linha) -> bool:
    """Duas linhas com o mesmo número de arrecadação são a mesma guia (segunda via ou outra
    relação), não um pagamento em duplicidade (ADR 0010)."""
    return a.numero is not None and a.numero == b.numero


def _guias(c: Casado, irmas: list[Casado]) -> int:
    """Guias distintas no grupo: as cópias do mesmo número (segunda via, outra relação) contam
    uma vez; linha sem número conta sozinha (não há como dizer que é a mesma guia)."""
    linhas = [c.linha, *(y.linha for y in irmas)]
    numeros = {x.numero for x in linhas if x.numero is not None}
    return len(numeros) + sum(1 for x in linhas if x.numero is None)


def _problemas(c: Casado, irmas: list[Casado]) -> tuple[list[str], bool]:
    """As causas (frases montadas em código) e se o atraso ficou indeciso.

    Atraso só é afirmado se TODOS os comprovantes que podem ser o da linha o comprovam; se um
    indica atraso e outro não permite decidir (ou confere), é indeciso. A data só é citada
    quando a evidência é uma só (o mesmo pagamento e o mesmo vencimento em todos)."""
    x, partes = c.linha, []
    if irmas:
        partes.append(
            f"duplicidade: {_guias(c, irmas)} guias distintas do código {x.codigo}, período"
            f" {x.periodo} e valor {_brl(x.valor)} na relação do e-CAC"
        )
    if c.desfecho == "redarf":
        comp = c.comprovantes[0]
        if comp.codigo != x.codigo:
            partes.append(f"código divergente: relação {x.codigo}, comprovante {comp.codigo}")
        if comp.periodo != x.periodo:
            partes.append(
                f"período de apuração divergente: relação {x.periodo}, comprovante {comp.periodo}"
            )
    atrasos = [_atraso(x, comp) for comp in c.comprovantes]
    indeciso = any(a is True for a in atrasos) and not all(a is True for a in atrasos)
    if atrasos and all(a is True for a in atrasos):
        datas = {(x.data or comp.data, comp.vencimento) for comp in c.comprovantes}
        if len(datas) == 1:
            ((pago, vencimento),) = datas
            partes.append(
                f"pagamento depois do vencimento: pago em {pago}, vencimento em {vencimento}"
            )
        else:
            partes.append("pagamento depois do vencimento em todos os comprovantes possíveis")
    return partes, indeciso


@registrar
class V10:
    codigo: ClassVar[str] = "V10"
    versao: ClassVar[str] = "v10-0.1"  # primeira versão (a revisão do #190 entra antes do merge)

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        linhas = await leitor.read(
            CONSULTA_DARFS,
            {
                "dossie": dossie,
                "relacao": RELACAO,
                "natureza": NATUREZA,
                "ecac": FONTE_ECAC,
                "verificacao": "V10",
            },
            timeout_s=10.0,
        )
        if not linhas:
            return []  # V10 rejeitada ou ausente no Grafo 1, ou dossiê inexistente
        r = linhas[0]
        ancora = [list(s) for s in r["ancora"]] or [[PROPOSTO]]  # ausente: proposto
        if any(REJEITADO in s for s in ancora):
            return []
        tipos = {c["tipo"]: c["status"] for c in r["confrontados"]}
        if not tipos:
            return []
        todas = [linha(e, e["relacao"]) for e in r["esperados"]]
        comprovantes = [
            linha(c, c["hash"])
            for c in r["recebidos"]
            if c["tipo"] in tipos and valor(c["valor"]) is not None
        ]
        status = status_dos([*ancora, *tipos.values()])
        casados = casar(todas, comprovantes)
        grupos: dict[tuple[str, str, Decimal], list[Casado]] = defaultdict(list)
        for c in casados:
            if c.linha.valor is not None:
                grupos[(c.linha.codigo, c.linha.periodo, c.linha.valor)].append(c)
        achados: list[Achado] = []
        for c in casados:
            if c.desfecho not in ("coberta", "redarf") or c.linha.valor is None:
                continue  # sem comprovante, ambígua ou sem valor: é da V03
            chave = (c.linha.codigo, c.linha.periodo, c.linha.valor)
            irmas = [y for y in grupos[chave] if y is not c and not _mesma_guia(y.linha, c.linha)]
            partes, indeciso = _problemas(c, irmas)
            if partes:  # o atraso indeciso nunca é causa: a duplicidade comprovada basta
                achados.append(self._achado(c, irmas, partes, tuple(tipos), status))
            elif indeciso:
                achados.append(self._inconclusivo(c, tuple(tipos), status))
        return sorted(achados, key=lambda a: a.alvo)

    @staticmethod
    def _comum(
        c: Casado, tipos: tuple[str, ...], status: tuple[StatusGrafo1, ...],
        irmas: list[Casado] | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """Documentos citados (viram FUNDAMENTADO_EM): a relação da linha, os comprovantes e,
        na duplicidade, a relação de cada linha irmã, sem repetição."""
        hashes = {c.linha.documento, *(x.documento for x in c.comprovantes)}
        hashes |= {y.linha.documento for y in irmas or []}
        return {
            "verificacao": "V10",
            "alvo": f"FatoFiscal:{c.linha.id}",
            "documentos": tuple(sorted(f"Documento:{h}" for h in hashes if h)),
            "status_grafo1": status,
        }

    def _achado(
        self, c: Casado, irmas: list[Casado], partes: list[str], tipos: tuple[str, ...],
        status: tuple[StatusGrafo1, ...],
    ) -> Achado:  # fmt: skip
        valores: tuple[ValorComparado, ...] = ()
        if len(c.comprovantes) == 1 and c.linha.documento and c.comprovantes[0].documento:
            comp = c.comprovantes[0]
            if comp.valor is not None and c.linha.valor is not None:
                valores = (
                    ValorComparado(
                        campo="valor_total", unidade="BRL", declarado=c.linha.valor,
                        no_documento=comp.valor, tolerancia=TOLERANCIA,
                        ref_declarado=f"Documento:{c.linha.documento}",
                        ref_documento=f"Documento:{comp.documento}",
                    ),
                )  # fmt: skip
        return Achado(
            situacao="divergente",
            explicacao=(
                f"DARF da relação do e-CAC (código {c.linha.codigo}, período {c.linha.periodo},"
                f" {_brl(c.linha.valor)}): " + "; ".join(partes) + "."
            ),
            refs=(
                *(f"TipoDocumento:{t}" for t in sorted(tipos)),
                *(f"FatoFiscal:{x.id}" for x in c.comprovantes),
                *(f"FatoFiscal:{y.linha.id}" for y in irmas),
            ),
            valores=valores,
            **self._comum(c, tipos, status, irmas),
        )

    def _inconclusivo(
        self, c: Casado, tipos: tuple[str, ...], status: tuple[StatusGrafo1, ...]
    ) -> Achado:
        return Achado(
            situacao="inconclusivo",
            motivo=MOTIVO_ATRASO,
            explicacao=(
                f"DARF da relação do e-CAC (código {c.linha.codigo}, período {c.linha.periodo}):"
                " não dá para dizer se foi pago depois do vencimento."
            ),
            refs=(
                *(f"TipoDocumento:{t}" for t in sorted(tipos)),
                *(f"FatoFiscal:{x.id}" for x in c.comprovantes),
            ),
            **self._comum(c, tipos, status),
        )


__all__ = ["MOTIVO_ATRASO", "V10"]
