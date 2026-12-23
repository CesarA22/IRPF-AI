"""Dados de teste das regras de fontes pagadoras do e-CAC (V01 e V08), sem banco."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, LiteralString

from irpf_ai.checks.verificador.regras import fontes

D = "SINT-T-001"
APROVADO: tuple[Any, ...] = ("aprovado",)
CNPJ_A, CNPJ_B = "11111111000191", "22222222000191"
TITULAR, CONJUGE = "pessoa-titular", "pessoa-conjuge"


def fato(
    id_: str, *, natureza: str = fontes.TRIBUTAVEL, valor: float = 1000.0,
    imposto: float | None = 100.0, cnpj: str | None = CNPJ_A, ano: int | None = 2026,
    documento: str = "a" * 64, pessoas: tuple[str, ...] = (TITULAR,),
) -> dict[str, Any]:  # fmt: skip
    return {"id": f"{D}/{id_}", "natureza": natureza, "valor": valor, "imposto": imposto,
            "ano": ano, "documento": documento, "cnpj": cnpj, "pessoas": list(pessoas)}  # fmt: skip


def dados(
    esperados: list[dict[str, Any]], recebidos: list[dict[str, Any]] | None = None,
    *, sem_fato: list[dict[str, Any]] | None = None, em_revisao: int = 0, ano: int | None = 2026,
) -> fontes.Dados:  # fmt: skip
    dados = fontes.ler([{
        "ano": ano, "esperados": esperados, "recebidos": recebidos or [],
        "informes_sem_fato": sem_fato or [], "relatorios_em_revisao": em_revisao,
    }])  # fmt: skip
    assert dados is not None
    return dados


def linha(n: str = "01", **kw: Any) -> dict[str, Any]:
    return fato(f"documento/rel/linha-{n}", documento="r" * 64, **kw)


def informe(chave: str = "salario", **kw: Any) -> dict[str, Any]:
    return fato(f"fato/{chave}", documento=kw.pop("documento", "i" * 64), **kw)


class Leitor:
    def __init__(self, respostas: Mapping[str, list[Any]]) -> None:
        self.respostas = respostas
        self.consultas: list[str] = []

    async def read(
        self, cypher: LiteralString, params: Mapping[str, Any] | None = None,
        *, timeout_s: float | None = None,
    ) -> list[Any]:  # fmt: skip
        self.consultas.append(cypher)
        return self.respostas.get(cypher, [])
