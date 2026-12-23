"""Dados de teste das regras de fontes pagadoras do e-CAC (V01 e V08), sem banco."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, LiteralString

from irpf_ai.checks.verificador.regras import fontes

D = "SINT-T-001"
APROVADO: tuple[Any, ...] = ("aprovado",)
CNPJ_A, CNPJ_B = "11111111000191", "22222222000191"
TITULAR, DEPENDENTE = "pessoa-titular", "pessoa-dependente"
RELATORIO, INFORME = "r" * 64, "i" * 64


def fato(
    id_: str, *, natureza: str = fontes.TRIBUTAVEL, codigo: str | None = None,
    valor: float = 1000.0, imposto: float | None = 100.0, cnpj: str | None = CNPJ_A,
    ano: int | None = 2026, documento: str = RELATORIO, pessoas: tuple[str, ...] = (TITULAR,),
) -> dict[str, Any]:  # fmt: skip
    return {"id": f"{D}/{id_}", "natureza": natureza, "codigo": codigo, "valor": valor,
            "imposto": imposto, "ano": ano, "documento": documento, "cnpj": cnpj,
            "pessoas": list(pessoas)}  # fmt: skip


def linha(n: str = "01", **kw: Any) -> dict[str, Any]:
    """Uma linha do relatório do e-CAC (o esperado)."""
    return fato(f"documento/rel/linha-{n}", **kw)


def recebido(chave: str = "salario", **kw: Any) -> dict[str, Any]:
    """Um fato extraído de informe PJ (o recebido)."""
    kw.setdefault("documento", INFORME)
    kw.setdefault("ano", None)
    return fato(f"fato/{chave}", **kw)


def informe(
    fatos: list[dict[str, Any]] | None = None, *, hash_: str = INFORME, ok: bool = True,
    divergente: bool = False, ano: int | None = None, pessoas: tuple[str, ...] = (),
    emissores: tuple[str, ...] = (),
) -> dict[str, Any]:  # fmt: skip
    """Um informe PJ do dossiê, como documento. Sem `fatos`, um rendimento tributável."""
    if fatos is None:
        fatos = [recebido(documento=hash_)]
    return {"hash": hash_, "ok": ok, "divergente": divergente, "ano": ano,
            "pessoas": list(pessoas), "emissores": list(emissores), "fatos": fatos}  # fmt: skip


def dados(
    esperados: list[dict[str, Any]], informes: list[dict[str, Any]] | None = None,
    *, em_revisao: int = 0, ano: int | None = 2026,
) -> fontes.Dados:  # fmt: skip
    lidos = fontes.ler([{"ano": ano, "esperados": esperados, "informes": informes or [],
                         "relatorios_em_revisao": em_revisao}])  # fmt: skip
    assert lidos is not None
    return lidos


def bruto(esperados: list[dict[str, Any]], informes: list[dict[str, Any]] | None = None) -> Any:
    """A linha da consulta, para o leitor falso."""
    return {"ano": 2026, "esperados": esperados, "informes": informes or [],
            "relatorios_em_revisao": 0}  # fmt: skip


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
