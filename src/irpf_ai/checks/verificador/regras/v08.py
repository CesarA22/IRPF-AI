"""V08: informes contra fontes pagadoras (#132, ADR 0010).

"CNPJ, rendimento e imposto retido do informe precisam bater com o relatório de fontes
pagadoras." Só roda quando o dossiê tem relatório do e-CAC com fato (extração ok). Princípios
(Maestro, iguais aos da V01):

1. Relatório e informe só se cruzam no MESMO membro, e a citação traz só documentos dele.
2. Sem o ano do dossiê não há cruzamento: cada fonte fica `inconclusivo`, com o motivo. Ano do
   relatório diferente do ano do informe nunca se compara.
3. Informe sem beneficiário identificado (formato anterior ao #172, sem `BENEFICIARIO` nem
   `EM_NOME_DE`) não entra em soma de ninguém: fica fora e a fonte sai `inconclusivo`, com o
   motivo e o informe citado.

- **Valores:** para cada fonte do relatório coberta por informe legível do mesmo membro, compara
  em código, em `Decimal` e com `TOLERANCIA`, as somas dos dois lados: rendimento tributável,
  IRRF, 13º e IRRF sobre o 13º. O que falta de um lado vale zero (fato zerado não vira nó): o
  informe da fonte só com lucros tem rendimento tributável zero. Diferença acima da tolerância:
  `divergente`, com cada valor comparado e as suas refs. Com informe em dúvida que pode ser da
  fonte (`em_duvida`), a soma pode estar incompleta: `inconclusivo`.
- **CNPJ:** informe legível com rendimento tributável de um CNPJ que não está no relatório DO
  MESMO MEMBRO no ano é `divergente`, com alvo no fato recebido e só o relatório desse membro
  citado. Sem relatório do membro no ano, ou com relatório em revisão, a regra se abstém.

A fonte sem informe é da V01. Fonte de outro ano não é avaliada (o período é da V11).
"""

from __future__ import annotations

from decimal import Decimal
from typing import ClassVar

from irpf_ai.checks.verificador.contrato import (
    Achado,
    LeitorGrafo,
    Situacao,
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
SEM_ANO = "dossiê sem ano-calendário: o relatório do e-CAC e os informes não se cruzam"
SEM_BENEFICIARIO = (
    "há informe de rendimentos desta fonte sem o beneficiário identificado: ele fica fora da"
    " soma de qualquer membro, e a comparação não se decide"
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


def _achado(
    dossie: str,
    alvo: str,
    situacao: Situacao,
    explicacao: str,
    documentos: set[str],
    fatos: set[str],
    status: tuple[StatusGrafo1, ...],
    *,
    motivo: str | None = None,
    valores: tuple[ValorComparado, ...] = (),
) -> Achado:
    return Achado(
        verificacao=CODIGO,
        alvo=alvo,
        situacao=situacao,
        motivo=motivo,
        explicacao=explicacao,
        documentos=tuple(sorted(documentos)),
        refs=(*sorted(fatos), *TIPOS_REFS, f"Dossie:{dossie}"),
        valores=valores,
        status_grafo1=status,
    )


def _sem_ano(dados: fontes.Dados, dossie: str, status: tuple[StatusGrafo1, ...]) -> list[Achado]:
    """Sem o ano do dossiê, relatório e informe não se cruzam: cada fonte fica inconclusiva."""
    if not dados.informes:
        return []  # nada a cruzar: a falta do informe é da V01
    return [
        _achado(
            dossie, e.alvo.ref, "inconclusivo",
            "O dossiê não tem ano-calendário: o relatório de fontes pagadoras do e-CAC não é"
            " comparado com os informes.",
            set(e.documentos), {f.ref for f in e.fatos}, status, motivo=SEM_ANO,
        )
        for e in dados.esperadas
    ]  # fmt: skip


def _valores(dados: fontes.Dados, dossie: str, status: tuple[StatusGrafo1, ...]) -> list[Achado]:
    achados: list[Achado] = []
    for esperada in dados.esperadas:
        cobrem = dados.cobrem(esperada) if dados.do_ano(esperada) else []
        if not cobrem:
            continue  # sem informe da fonte: é a V01
        # Só se cruzam no MESMO membro: o informe sem beneficiário identificado (formato
        # anterior ao #172), ou o relatório sem pessoa, não entram em soma de ninguém.
        identificados = [i for i in cobrem if i.pessoas] if esperada.pessoas else []
        ambiguos = [i for i in cobrem if i not in identificados]
        recebidos = dados.recebidos(esperada, identificados)
        # Sem informe identificado, não há soma a comparar: nada de valor contra zero.
        divergentes = _comparar(esperada, recebidos, identificados) if identificados else []
        documentos = {*esperada.documentos, *(i.ref for i in cobrem)}
        fatos = {f.ref for f in esperada.fatos} | {f.ref for f in recebidos}
        if ambiguos:
            texto = (
                "Há informe de rendimentos desta fonte sem o beneficiário identificado: ele fica"
                " fora da soma, e a comparação com o relatório do e-CAC fica em aberto."
            )
            if divergentes:
                texto += " " + _explicacao(divergentes)
            achados.append(
                _achado(dossie, esperada.alvo.ref, "inconclusivo", texto, documentos, fatos,
                        status, motivo=SEM_BENEFICIARIO, valores=tuple(divergentes))
            )  # fmt: skip
            continue
        if not divergentes:
            continue
        duvida = dados.em_duvida(esperada)
        achados.append(
            _achado(
                dossie, esperada.alvo.ref, "inconclusivo" if duvida else "divergente",
                _explicacao(divergentes), documentos | {i.ref for i in duvida}, fatos, status,
                motivo=SOMA_INCOMPLETA if duvida else None, valores=tuple(divergentes),
            )
        )  # fmt: skip
    return achados


def _fora_do_relatorio(
    dados: fontes.Dados, dossie: str, status: tuple[StatusGrafo1, ...]
) -> list[Achado]:
    if dados.ano is None or dados.relatorios_em_revisao:
        return []
    achados: dict[str, Achado] = {}
    for informe in dados.informes:
        if not informe.legivel or not informe.no_periodo(dados.ano) or not informe.pessoas:
            continue
        # O relatório do MESMO membro, no ano do dossiê: o do titular não fala da dependente.
        do_membro = [
            e for e in dados.esperadas
            if dados.do_ano(e) and e.pessoas and e.pessoas & informe.pessoas
        ]  # fmt: skip
        if not do_membro:
            continue  # sem relatório do membro no ano: nada a afirmar
        relatorios = sorted({d for e in do_membro for d in e.documentos})
        tributaveis = [f for f in informe.fatos if f.natureza == fontes.TRIBUTAVEL and f.cnpj]
        for cnpj in sorted({str(f.cnpj) for f in tributaveis} - {e.cnpj for e in do_membro}):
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
                _achado(
                    dossie, alvo.ref, "divergente",
                    "Informe de rendimentos de fonte pagadora que não consta do relatório de"
                    " fontes pagadoras do e-CAC do mesmo beneficiário no ano (rendimento"
                    f" tributável de {fontes.reais(valor.no_documento)} no informe).",
                    {informe.ref, *relatorios}, {f.ref for f in fatos}, status,
                    valores=(valor,),
                ),
            )  # fmt: skip
    return list(achados.values())


def avaliar_dados(
    dados: fontes.Dados, dossie: str, status: tuple[StatusGrafo1, ...]
) -> list[Achado]:
    if dados.ano is None:
        return _sem_ano(dados, dossie, status)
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


__all__ = [
    "MEDIDAS",
    "NOMES",
    "SEM_ANO",
    "SEM_BENEFICIARIO",
    "SOMA_INCOMPLETA",
    "TOLERANCIA",
    "V08",
    "avaliar_dados",
]
