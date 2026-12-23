"""V08: informes contra fontes pagadoras (#132, ADR 0010).

"CNPJ, rendimento e imposto retido do informe precisam bater com o relatório de fontes
pagadoras." Só roda quando o dossiê tem relatório do e-CAC com fato (extração ok).

- **Valores:** para cada fonte do relatório coberta por informe legível (`fontes.Dados.cobrem`:
  o CNPJ dela, período compatível, a mesma pessoa), compara em código, em `Decimal` e com
  `TOLERANCIA`, as somas dos dois lados: rendimento tributável, IRRF, 13º e IRRF sobre o 13º.
  O que falta de um lado vale zero (fato zerado não vira nó): o informe da fonte só com lucros
  tem rendimento tributável zero. Diferença acima da tolerância: `divergente`, com cada valor
  comparado e as suas refs. Se o dossiê tem informe sem a fonte confirmada que pode ser desta
  (`em_duvida`), a soma do recebido pode estar incompleta: `inconclusivo`, nunca divergência.
- **CNPJ:** informe legível com rendimento tributável de um CNPJ que não está no relatório da
  mesma pessoa é `divergente`, com alvo no fato recebido. Só com o relatório sem nenhum em
  revisão e com a pessoa do informe conhecida e presente no relatório (o relatório é de um CPF:
  o informe do dependente não precisa estar no relatório do titular).

A fonte sem informe é da V01. Fonte de outro ano não é avaliada (o período é da V11).
"""

from __future__ import annotations

from decimal import Decimal
from typing import ClassVar

from irpf_ai.checks.verificador.contrato import (
    Achado,
    LeitorGrafo,
    StatusGrafo1,
    ValorComparado,
    registrar,
)
from irpf_ai.checks.verificador.regras import fontes
from irpf_ai.checks.verificador.regras.grafo1 import status_da_verificacao

CODIGO = "V08"
# Arredondamento de centavo entre o informe e o relatório: acima disso, não confere.
TOLERANCIA = Decimal("0.01")
SOMA_INCOMPLETA = (
    "há informe de rendimentos do dossiê em revisão ou sem a fonte identificada, que pode ser"
    " desta fonte: a soma do que foi recebido pode estar incompleta"
)
TIPOS_REFS = tuple(f"TipoDocumento:{t}" for t in fontes.TIPOS)

# (medida, natureza do fato, campo): o que a V08 compara, cada um somado por fonte. O 13º do
# relatório e do informe já chega filtrado (`rendimento_exclusivo_pj` com `codigo = '13o'`).
MEDIDAS = (
    ("rendimento", fontes.TRIBUTAVEL, "valor"),
    ("irrf", fontes.TRIBUTAVEL, "imposto"),
    ("decimo_terceiro", fontes.EXCLUSIVO, "valor"),
    ("irrf_decimo_terceiro", fontes.EXCLUSIVO, "imposto"),
)
NOMES = {
    "rendimento": "rendimento tributável",
    "irrf": "IRRF",
    "decimo_terceiro": "13º salário",
    "irrf_decimo_terceiro": "IRRF sobre o 13º",
}


def _primeiro(fatos: list[fontes.Fato], natureza: str) -> fontes.Fato | None:
    candidatos = [f for f in fatos if f.natureza == natureza]
    return min(candidatos, key=lambda f: f.id) if candidatos else None


def _comparar(
    esperada: fontes.Fonte, recebidos: list[fontes.Fato], cobrem: list[fontes.Informe]
) -> list[ValorComparado]:
    """Os valores que divergem, cada lado com a sua ref: o primeiro fato da natureza; sem ele,
    a linha-alvo do relatório e o informe que cobre a fonte."""
    divergentes: list[ValorComparado] = []
    for medida, natureza, campo in MEDIDAS:
        esperado_nat = _primeiro(esperada.fatos, natureza)
        recebido_nat = _primeiro(recebidos, natureza)
        if esperado_nat is None and recebido_nat is None:
            continue
        valor = ValorComparado(
            campo=medida,
            unidade="BRL",
            declarado=fontes.soma(esperada.fatos, natureza, campo),
            no_documento=fontes.soma(recebidos, natureza, campo),
            tolerancia=TOLERANCIA,
            ref_declarado=(esperado_nat or esperada.alvo).ref,
            ref_documento=recebido_nat.ref if recebido_nat else cobrem[0].ref,
        )
        if not valor.confere:
            divergentes.append(valor)
    return divergentes


def _explicacao(valores: list[ValorComparado]) -> str:
    partes = [
        f"{NOMES[v.campo]} ({fontes.reais(v.declarado)} no relatório do e-CAC;"
        f" {fontes.reais(v.no_documento)} no informe)"
        for v in valores
    ]
    return (
        "O informe de rendimentos não bate com o relatório de fontes pagadoras do e-CAC em: "
        + "; ".join(partes)
        + "."
    )


def _valores(dados: fontes.Dados, dossie: str, status: tuple[StatusGrafo1, ...]) -> list[Achado]:
    achados: list[Achado] = []
    for esperada in dados.esperadas:
        cobrem = dados.cobrem(esperada) if dados.do_ano(esperada) else []
        if not cobrem:
            continue  # sem informe da fonte: é a V01
        recebidos = dados.recebidos(esperada, cobrem)
        divergentes = _comparar(esperada, recebidos, cobrem)
        if not divergentes:
            continue
        duvida = dados.em_duvida(esperada)
        fatos = sorted({f.ref for f in esperada.fatos} | {f.ref for f in recebidos})
        documentos = {*esperada.documentos, *(i.ref for i in cobrem), *(i.ref for i in duvida)}
        achados.append(
            Achado(
                verificacao=CODIGO,
                alvo=esperada.alvo.ref,
                situacao="inconclusivo" if duvida else "divergente",
                motivo=SOMA_INCOMPLETA if duvida else None,
                explicacao=_explicacao(divergentes),
                documentos=tuple(sorted(documentos)),
                refs=(*fatos, *TIPOS_REFS, f"Dossie:{dossie}"),
                valores=tuple(divergentes),
                status_grafo1=status,
            )
        )
    return achados


def _fora_do_relatorio(
    dados: fontes.Dados, dossie: str, status: tuple[StatusGrafo1, ...]
) -> list[Achado]:
    if dados.relatorios_em_revisao or not dados.pessoas_do_relatorio:
        return []
    relatorios = sorted({d for e in dados.esperadas for d in e.documentos})
    achados: dict[str, Achado] = {}
    for informe in dados.informes:
        if (
            not informe.legivel
            or not informe.no_periodo(dados.ano)
            or not informe.pessoas & dados.pessoas_do_relatorio
        ):
            continue
        cnpjs_do_relatorio = {
            e.cnpj for e in dados.esperadas if fontes.mesma_pessoa(e.pessoas, informe.pessoas)
        }
        tributaveis = [f for f in informe.fatos if f.natureza == fontes.TRIBUTAVEL and f.cnpj]
        for cnpj in sorted({str(f.cnpj) for f in tributaveis} - cnpjs_do_relatorio):
            fatos = [f for f in tributaveis if f.cnpj == cnpj]
            alvo = min(fatos, key=lambda f: f.id)
            valor = ValorComparado(
                campo="rendimento",
                unidade="BRL",
                declarado=Decimal("0.00"),
                no_documento=fontes.soma(fatos, fontes.TRIBUTAVEL, "valor"),
                tolerancia=TOLERANCIA,
                ref_declarado=relatorios[0],
                ref_documento=alvo.ref,
            )
            achados.setdefault(
                alvo.ref,
                Achado(
                    verificacao=CODIGO,
                    alvo=alvo.ref,
                    situacao="divergente",
                    explicacao=(
                        "Informe de rendimentos de fonte pagadora que não consta do relatório"
                        " de fontes pagadoras do e-CAC do ano (rendimento tributável de"
                        f" {fontes.reais(valor.no_documento)} no informe)."
                    ),
                    documentos=tuple(sorted({informe.ref, *relatorios})),
                    refs=(*sorted(f.ref for f in fatos), *TIPOS_REFS, f"Dossie:{dossie}"),
                    valores=(valor,),
                    status_grafo1=status,
                ),
            )
    return list(achados.values())


def avaliar_dados(
    dados: fontes.Dados, dossie: str, status: tuple[StatusGrafo1, ...]
) -> list[Achado]:
    return [*_valores(dados, dossie, status), *_fora_do_relatorio(dados, dossie, status)]


@registrar
class V08:
    codigo: ClassVar[str] = CODIGO
    versao: ClassVar[str] = "v08-0.1"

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


__all__ = ["MEDIDAS", "NOMES", "SOMA_INCOMPLETA", "TOLERANCIA", "V08", "avaliar_dados"]
