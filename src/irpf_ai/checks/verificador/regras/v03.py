"""V03: DARFs sem comprovante (#132).

"Todo DARF da relação do e-CAC (códigos da V03) precisa de comprovante de arrecadação." O
contrato foi combinado com o Garimpo (ADR 0010):

- **Esperado:** cada linha da relação do e-CAC, um ``FatoFiscal`` do dossiê com
  ``fonte_dado = 'ecac'`` e natureza ``imposto_pago_darf``, de um código da V03 (os
  ``codigos_receita`` do nó ``Verificacao`` no Grafo 1, sem código fixo aqui).
- **Âncora do esperado:** o CONFRONTA da V03 para a relação do e-CAC e o próprio
  ``TipoDocumento`` dela. Rejeitado em qualquer um dos dois, a V03 não aponta nada; ausente
  conta como proposto (o motor sinaliza).
- **Recebido:** o ``FatoFiscal`` ``imposto_pago_darf`` do dossiê que é ``EXTRAIDO_DE`` um
  ``Documento`` de tipo que a V03 CONFRONTA, fora a relação (o DARF), e que não é do e-CAC
  (``coalesce(fonte_dado, 'declaracao') <> 'ecac'``: vale o sintético sem ``fonte_dado`` e o
  da ingestão com ``'documento'``).
- **Casamento, em código, um a um** dentro de código + período (AAAA-MM): linha e comprovante
  são compatíveis quando o valor total difere em até 1 centavo (``Decimal``, quantizado em
  0,01). O casamento é um EMPARELHAMENTO MÁXIMO exato (critério do Maestro): primeiro a maior
  cobertura; só entre as soluções de cobertura máxima, a menor soma das distâncias entre as
  datas de pagamento desempata. Entre as soluções ótimas:
  - linha coberta em todas: tem comprovante;
  - linha coberta em nenhuma: ``pendente``;
  - linha coberta só em algumas (a escolha do comprovante não é decidida): ``inconclusivo``.
  Acima de ``LIMITE`` linhas ou comprovantes numa chave, a data não desempata (a enumeração é
  exata só até ali) e vale só a cobertura máxima. Linha sem valor legível: ``inconclusivo``.

Um achado por linha esperada (o alvo é o fato do e-CAC), citando a relação e, no inconclusivo,
só os comprovantes que sobraram como candidatos.

``conferir`` devolve o desfecho do casamento POR LINHA (coberta, com os comprovantes que a
cobrem; pendente; ambígua; sem valor; fora dos códigos da V03), ou ``None`` quando a V03 não
avalia o dossiê. Os achados saem daí, e o checklist do Orquestrador (#169) usa o mesmo
resultado, sem refazer o casamento: ausência de achado não basta para dizer que veio.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, Literal, LiteralString

from irpf_ai.checks.verificador.contrato import Achado, LeitorGrafo, StatusGrafo1, registrar
from irpf_ai.checks.verificador.regras.darfs import (
    CONSULTA_DARFS,
    LIMITE,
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

CONSULTA: LiteralString = CONSULTA_DARFS  # com $verificacao = 'V03' (comum à V10)


# ``redarf``: o mesmo pagamento com outro código ou período na relação (``darfs``): é da V10.
Desfecho = Literal["coberta", "pendente", "ambigua", "sem_valor", "fora_da_v03", "redarf"]


@dataclass(frozen=True)
class Conferencia:
    """O desfecho do casamento de uma linha da relação do e-CAC."""

    linha: Linha
    desfecho: Desfecho
    # coberta: os comprovantes que a cobrem nas soluções ótimas; ambígua: os candidatos
    comprovantes: tuple[Linha, ...] = ()

    @property
    def alvo(self) -> str:
        return f"FatoFiscal:{self.linha.id}"

    @property
    def documentos(self) -> tuple[str, ...]:
        """A relação do e-CAC e os comprovantes citados, como ``Documento:<hash>``."""
        hashes = {self.linha.documento, *(c.documento for c in self.comprovantes)}
        return tuple(sorted(f"Documento:{h}" for h in hashes if h))


@dataclass(frozen=True)
class Avaliacao:
    """O que a V03 conferiu num dossiê: uma conferência por linha da relação do e-CAC."""

    status_verificacao: StatusGrafo1
    status: tuple[StatusGrafo1, ...]  # da âncora e dos tipos confrontados (o motor junta a V03)
    tipos: tuple[str, ...]  # TipoDocumento de comprovante que a V03 CONFRONTA
    linhas: tuple[Conferencia, ...]

    def por_alvo(self) -> dict[str, Conferencia]:
        return {c.alvo: c for c in self.linhas}


async def conferir(leitor: LeitorGrafo, dossie: str) -> Avaliacao | None:
    """O casamento da V03 linha a linha. ``None`` quando a V03 não avalia o dossiê: rejeitada
    ou ausente no Grafo 1, âncora rejeitada, sem tipo de comprovante no CONFRONTA (ou dossiê
    inexistente)."""
    linhas = await leitor.read(
        CONSULTA,
        {
            "dossie": dossie,
            "relacao": RELACAO,
            "natureza": NATUREZA,
            "ecac": FONTE_ECAC,
            "verificacao": "V03",
        },
        timeout_s=10.0,
    )
    if not linhas:
        return None
    r = linhas[0]
    ancora = [list(s) for s in r["ancora"]] or [[PROPOSTO]]  # ausente: proposto
    if any(REJEITADO in s for s in ancora):
        return None  # a relação do e-CAC não sustenta o esperado: nada vira pendência
    tipos = {c["tipo"]: c["status"] for c in r["confrontados"]}
    if not tipos:
        return None  # sem tipo de comprovante aprovado ou proposto no CONFRONTA
    codigos = {str(c) for c in r["codigos"]}
    todas = [linha(e, e["relacao"]) for e in r["esperados"]]
    comprovantes = [
        linha(c, c["hash"])
        for c in r["recebidos"]
        if c["tipo"] in tipos and valor(c["valor"]) is not None
    ]
    # o casamento é de TODAS as linhas (o mesmo que a V10 lê, em ``darfs``); a V03 só
    # responde pelas dos códigos dela
    saida = [
        Conferencia(c.linha, c.desfecho if c.linha.codigo in codigos else "fora_da_v03",
                    c.comprovantes if c.linha.codigo in codigos else ())
        for c in casar(todas, comprovantes)
    ]  # fmt: skip
    bruto = str(r["status_verificacao"])
    status_v: StatusGrafo1 = "aprovado" if bruto == "aprovado" else "proposto"
    return Avaliacao(
        status_verificacao=status_v,
        status=status_dos([*ancora, *tipos.values()]),
        tipos=tuple(sorted(tipos)),
        linhas=tuple(sorted(saida, key=lambda c: c.alvo)),
    )


@registrar
class V03:
    codigo: ClassVar[str] = "V03"
    versao: ClassVar[str] = "v03-0.4"  # 0.4: estágio REDARF (a linha 'redarf' é da V10)

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        avaliacao = await conferir(leitor, dossie)
        if avaliacao is None:
            return []
        status = avaliacao.status
        achados: list[Achado] = []
        for c in avaliacao.linhas:
            if c.desfecho == "pendente":
                achados.append(self._pendente(c.linha, avaliacao.tipos, status))
            elif c.desfecho == "ambigua":
                achados.append(self._inconclusivo(c.linha, list(c.comprovantes), status))
            elif c.desfecho == "sem_valor":
                achados.append(self._sem_valor(c.linha, status))
        return achados

    @staticmethod
    def _comum(linha: Linha, status: tuple[StatusGrafo1, ...]) -> dict[str, Any]:
        documentos = (f"Documento:{linha.documento}",) if linha.documento else ()
        return {
            "verificacao": "V03",
            "alvo": f"FatoFiscal:{linha.id}",
            "documentos": documentos,
            "status_grafo1": status,
        }

    def _pendente(
        self, linha: Linha, tipos: tuple[str, ...], status: tuple[StatusGrafo1, ...]
    ) -> Achado:
        return Achado(
            situacao="pendente",
            explicacao=(
                f"DARF da relação do e-CAC (código {linha.codigo}, período {linha.periodo})"
                " sem comprovante de arrecadação recebido com o mesmo código, período e valor."
            ),
            refs=tuple(f"TipoDocumento:{t}" for t in sorted(tipos)),
            **self._comum(linha, status),
        )

    def _inconclusivo(
        self, linha: Linha, candidatos: list[Linha], status: tuple[StatusGrafo1, ...]
    ) -> Achado:
        comum = self._comum(linha, status)
        docs = {f"Documento:{c.documento}" for c in candidatos if c.documento}
        comum["documentos"] = tuple(sorted({*comum["documentos"], *docs}))
        return Achado(
            situacao="inconclusivo",
            # neutro de propósito: vale para o casamento por código e período e para o do
            # mesmo pagamento com outro código ou período (REDARF), sem afirmar o que bate
            motivo=(
                "há mais de um casamento possível entre as linhas e os comprovantes, e nada"
                " decide qual: casar seria chute"
            ),
            explicacao=(
                f"DARF da relação do e-CAC (código {linha.codigo}, período {linha.periodo}):"
                " há comprovante que pode ser o desta linha, mas não dá para decidir qual é."
            ),
            refs=tuple(f"FatoFiscal:{c.id}" for c in candidatos),
            **comum,
        )

    def _sem_valor(self, linha: Linha, status: tuple[StatusGrafo1, ...]) -> Achado:
        return Achado(
            situacao="inconclusivo",
            motivo="linha da relação sem valor total legível: não há como casar",
            explicacao=(
                f"DARF da relação do e-CAC (código {linha.codigo}, período {linha.periodo})"
                " sem valor total."
            ),
            **self._comum(linha, status),
        )


__all__ = [
    "CONSULTA", "LIMITE", "RELACAO", "V03", "Avaliacao", "Conferencia", "Desfecho", "conferir",
]  # fmt: skip
