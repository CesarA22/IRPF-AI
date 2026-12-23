"""V01: fontes pagadoras sem informe (#132, ADR 0010).

"Toda fonte pagadora do relatório de fontes pagadoras do e-CAC precisa de um informe de
rendimentos recebido." Para cada fonte do relatório (CNPJ + ano + pessoa, ver `fontes`):

- **coberta:** há informe PJ legível do dossiê com o CNPJ dela, período compatível e a mesma
  pessoa, mesmo que só com lucros (é a presença; os valores são da V08). Nada a apontar;
- **inconclusivo:** sem informe que a cubra, mas o dossiê tem informe sem a fonte confirmada
  (em revisão, ou legível sem CNPJ nenhum) que pode ser dela: emissor desconhecido ou o mesmo,
  período compatível e a mesma pessoa, quando conhecida. O que é de outro CNPJ, de outro
  período ou de outro membro não deixa em dúvida;
- **pendente:** nenhum informe dessa fonte no dossiê.

Fonte de outro ano não é avaliada (o período é da V11). Sem o ano do dossiê, nada se cruza:
cada fonte sai `inconclusivo`, com o motivo. Alvo: a linha do rendimento tributável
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
SEM_ANO = "dossiê sem ano-calendário: o relatório do e-CAC e os informes não se cruzam"
EM_DUVIDA = (
    "há informe de rendimentos do dossiê em revisão ou sem a fonte identificada, que pode ser"
    " desta fonte: não dá para dizer se o informe falta"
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
        if dados.ano is None:  # sem o ano do dossiê, não se cruza nada (Maestro)
            achados.append(
                _achado(
                    dossie, esperada, esperada.documentos, status, "inconclusivo",
                    "O dossiê não tem ano-calendário: não dá para dizer se falta o informe"
                    " desta fonte pagadora do relatório do e-CAC.",
                    motivo=SEM_ANO,
                )
            )  # fmt: skip
            continue
        if not dados.do_ano(esperada) or dados.cobrem(esperada):
            continue
        em_duvida = dados.em_duvida(esperada)
        if em_duvida:
            documentos = (*esperada.documentos, *(i.ref for i in em_duvida))
            achados.append(
                _achado(
                    dossie, esperada, documentos, status, "inconclusivo",
                    "Fonte pagadora do relatório do e-CAC sem informe de rendimentos confirmado"
                    " no dossiê; há informe em revisão ou sem a fonte identificada que pode ser"
                    " dela.",
                    motivo=EM_DUVIDA,
                )
            )  # fmt: skip
            continue
        rendimento = fontes.soma(esperada.fatos, fontes.TRIBUTAVEL, "valor")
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
    versao: ClassVar[str] = "v01-0.3"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        dados = fontes.ler(
            await leitor.read(
                fontes.CONSULTA, {"dossie": dossie, **fontes.PARAMETROS}, timeout_s=10.0
            )
        )
        if dados is None or not dados.esperadas:
            return []
        status = await status_da_verificacao(leitor, CODIGO, fontes.TIPOS)
        return avaliar_dados(dados, dossie, status)


__all__ = ["EM_DUVIDA", "SEM_ANO", "V01", "avaliar_dados"]
