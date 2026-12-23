"""V01: fontes pagadoras sem informe (#132, ADR 0010).

"Toda fonte pagadora do relatório de fontes pagadoras do e-CAC precisa de um informe de
rendimentos recebido." Para cada fonte do relatório (CNPJ + ano + pessoa, ver `fontes`):

- **casada:** há fato recebido de informe PJ do dossiê com o mesmo CNPJ, ano compatível e a
  mesma pessoa. Nada a apontar (os valores são da V08);
- **inconclusivo:** sem informe casado, mas o dossiê tem informe PJ sem fato (extração em
  revisão ou nada extraído) que pode ser dessa fonte (emissor desconhecido ou o mesmo CNPJ). Não
  dá para dizer se o informe que falta é aquele;
- **pendente:** nenhum informe dessa fonte no dossiê.

Fonte de outro ano não é avaliada (o período é da V11). Alvo: a linha do rendimento tributável
da fonte no relatório. A explicação não traz CNPJ nem nome: eles estão nos nós citados.
"""

from __future__ import annotations

from typing import ClassVar

from irpf_ai.checks.verificador.contrato import (
    Achado,
    LeitorGrafo,
    Situacao,
    StatusGrafo1,
    registrar,
)
from irpf_ai.checks.verificador.regras import fontes
from irpf_ai.checks.verificador.regras.grafo1 import status_da_verificacao

CODIGO = "V01"
EM_REVISAO = (
    "há informe de rendimentos do dossiê em revisão ou sem nada extraído, que pode ser desta"
    " fonte: não dá para dizer se o informe falta"
)


def _achado(
    dossie: str,
    esperada: fontes.Fonte,
    documentos: tuple[str, ...],
    status: tuple[StatusGrafo1, ...],
    situacao: Situacao,
    explicacao: str,
    motivo: str | None = None,
) -> Achado:
    return Achado(
        verificacao=CODIGO,
        alvo=esperada.alvo.ref,
        situacao=situacao,
        explicacao=explicacao,
        motivo=motivo,
        documentos=tuple(sorted(set(documentos))),
        refs=(
            *(f.ref for f in sorted(esperada.fatos, key=lambda f: f.id)),
            *(f"TipoDocumento:{t}" for t in fontes.TIPOS),
            f"Dossie:{dossie}",
        ),
        status_grafo1=status,
    )


def avaliar_dados(
    dados: fontes.Dados, dossie: str, status: tuple[StatusGrafo1, ...]
) -> list[Achado]:
    achados: list[Achado] = []
    for esperada in dados.esperadas:
        if not dados.do_ano(esperada) or dados.recebidas_de(esperada):
            continue
        ilegiveis = dados.ilegiveis_de(esperada.cnpj)
        if ilegiveis:
            documentos = (*esperada.documentos, *(f"Documento:{i.hash}" for i in ilegiveis))
            achados.append(
                _achado(
                    dossie, esperada, documentos, status, "inconclusivo",
                    "Fonte pagadora do relatório do e-CAC sem informe de rendimentos legível no"
                    " dossiê; há informe em revisão que pode ser dela.",
                    motivo=EM_REVISAO,
                )
            )  # fmt: skip
            continue
        rendimento = esperada.soma(fontes.TRIBUTAVEL, "valor")
        achados.append(
            _achado(
                dossie, esperada, esperada.documentos, status, "pendente",
                "Fonte pagadora do relatório de fontes pagadoras do e-CAC, com rendimento"
                f" tributável de {fontes.reais(rendimento)}, sem informe de rendimentos no"
                " dossiê.",
            )
        )  # fmt: skip
    return achados


@registrar
class V01:
    codigo: ClassVar[str] = CODIGO
    versao: ClassVar[str] = "v01-0.1"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        dados = fontes.ler(
            await leitor.read(
                fontes.CONSULTA, {"dossie": dossie, **fontes.PARAMETROS}, timeout_s=10.0
            )
        )
        if dados is None or not dados.esperadas:
            return []
        status = await status_da_verificacao(leitor, CODIGO, dossie, fontes.TIPOS)
        return avaliar_dados(dados, dossie, status)


__all__ = ["EM_REVISAO", "V01", "avaliar_dados"]
