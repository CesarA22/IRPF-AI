"""V09: saldos de abertura (#132). Linhas da consulta montadas à mão, dados SINTÉTICOS."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from irpf_ai.checks.verificador.regras.v09 import (
    MOTIVO_BASE,
    MOTIVO_DECLARADOS,
    MOTIVO_SEM_ANTERIOR,
    TOLERANCIA,
    _avaliar,
)

DOSSIE = "SINT-CT-900"
ANTERIOR = "aa" * 32
INFORME = "bb" * 32
CUSTODIA = "cc" * 32


def _decl(valor: float, base: str = "custo", moeda: str | None = "BRL",
          docs: tuple[str, ...] = (ANTERIOR,),
          sid: str = "x/saldo/2025-12-31/declaracao") -> dict[str, Any]:  # fmt: skip
    return {"id": sid, "valor": valor, "base": base, "moeda": moeda, "documentos": list(docs)}


def _doc(valor: float, base: str | None = "custo", moeda: str | None = "BRL", doc: str = INFORME,
         tipo: str = "TD-INFORME-FINANCEIRO", status: str = "aprovado") -> dict[str, Any]:  # fmt: skip
    return {"id": f"x/saldo/2025-12-31/documento/{tipo}", "valor": valor, "base": base,
            "moeda": moeda, "documento": doc, "tipo": tipo, "status": status}  # fmt: skip


def _linha(declarados: list[Any], documentados: list[Any], *, tem_anterior: bool = True,
           anterior: tuple[str, ...] = (ANTERIOR,),
           status_anterior: str = "aprovado") -> dict[str, Any]:  # fmt: skip
    return {"item": f"{DOSSIE}/conta", "declarados": declarados, "documentados": documentados,
            "tem_anterior": tem_anterior, "anterior": list(anterior),
            "status_anterior": status_anterior}  # fmt: skip


def _um(linha: dict[str, Any]) -> Any:
    achados = _avaliar([linha], DOSSIE)
    assert len(achados) <= 1
    return achados[0] if achados else None


def test_mesma_base_que_confere_nao_aponta() -> None:
    assert _um(_linha([_decl(62400.00)], [_doc(62400.00)])) is None
    assert _um(_linha([_decl(62400.00)], [_doc(62400.01)])) is None  # dentro da tolerância
    assert Decimal("0.01") == TOLERANCIA


def test_mesma_base_que_difere_e_divergente_com_citacoes() -> None:
    a = _um(_linha([_decl(62400.00)], [_doc(62400.02)]))
    assert (a.verificacao, a.situacao, a.alvo) == (
        "V09",
        "divergente",
        f"ItemPatrimonial:{DOSSIE}/conta",
    )
    (v,) = a.valores
    assert (v.declarado, v.no_documento, v.tolerancia, v.confere) == (
        Decimal("62400.0"), Decimal("62400.02"), TOLERANCIA, False
    )  # fmt: skip
    assert (v.ref_declarado, v.ref_documento) == (f"Documento:{ANTERIOR}", f"Documento:{INFORME}")
    assert set(a.documentos) == {f"Documento:{ANTERIOR}", f"Documento:{INFORME}"}
    assert "TipoDocumento:TD-INFORME-FINANCEIRO" in a.refs
    assert a.status_grafo1 == ("aprovado",)


def test_base_diferente_nunca_vira_divergencia() -> None:
    a = _um(_linha([_decl(240000.00)], [_doc(201340.00, base="mercado", doc=CUSTODIA,
                                             tipo="TD-POSICAO-CUSTODIA")]))  # fmt: skip
    assert (a.situacao, a.motivo, a.valores) == ("inconclusivo", MOTIVO_BASE, ())
    usd = _um(_linha([_decl(1000.00)], [_doc(200.00, moeda="USD")]))
    assert (usd.situacao, usd.motivo) == ("inconclusivo", MOTIVO_BASE)


def test_base_igual_e_outra_base_no_mesmo_item_compara_so_a_igual() -> None:
    linha = _linha([_decl(5000.00)], [_doc(5000.00), _doc(9999.00, base="mercado", doc=CUSTODIA,
                                                         tipo="TD-POSICAO-CUSTODIA")])  # fmt: skip
    assert _um(linha) is None


def test_saldo_ausente_na_declaracao_anterior() -> None:
    a = _um(_linha([], [_doc(35200.00, tipo="TD-EXTRATO-BANCARIO")]))
    assert a.situacao == "divergente"
    (v,) = a.valores
    assert (v.declarado, v.no_documento) == (Decimal(0), Decimal("35200.0"))
    assert v.ref_declarado == f"Documento:{ANTERIOR}"  # a declaração anterior que não o traz
    assert _um(_linha([], [_doc(0.0)])) is None  # o documento mostra zero: nada a apontar
    sem_doc = _um(_linha([], [_doc(35200.00)], anterior=()))
    assert sem_doc.valores[0].ref_declarado == f"Dossie:{DOSSIE}"


@pytest.mark.parametrize(
    ("linha", "motivo"),
    [
        (_linha([], [_doc(35200.00)], tem_anterior=False), MOTIVO_SEM_ANTERIOR),
        (_linha([], [_doc(35200.00, base="mercado")]), MOTIVO_BASE),
        (_linha([_decl(10.0), _decl(20.0, sid="y")], [_doc(10.0)]), MOTIVO_DECLARADOS),
    ],
)
def test_inconclusivos(linha: dict[str, Any], motivo: str) -> None:
    a = _um(linha)
    assert (a.situacao, a.motivo) == ("inconclusivo", motivo)


def test_sem_saldo_de_abertura_no_documento_nao_ha_achado() -> None:
    assert _um(_linha([_decl(100.0)], [])) is None  # a falta do documento é da V02/V04


def test_vinculo_proposto_vai_no_status_do_grafo1() -> None:
    a = _um(_linha([_decl(100.0)], [_doc(150.0, status="proposto")]))
    assert a.status_grafo1 == ("aprovado", "proposto")  # o motor só aponta com tudo aprovado


def test_declarado_sem_documento_de_origem_cita_o_saldo() -> None:
    a = _um(_linha([_decl(100.0, docs=(), sid="s1")], [_doc(150.0)]))
    assert a.valores[0].ref_declarado == "Saldo:s1"
    assert a.documentos == (f"Documento:{INFORME}",)


@pytest.mark.parametrize("status", ["proposto", "rejeitado"])
def test_lado_da_declaracao_anterior_entra_no_status(status: str) -> None:
    """Review do Coruja no #176: o CONFRONTA da declaração anterior (e o tipo) também conta;
    proposto só sinaliza e rejeitado não aponta. O tipo é citado (o motor resolve o status)."""
    a = _um(_linha([_decl(100.0)], [_doc(150.0)], status_anterior=status))
    assert status in a.status_grafo1
    assert "TipoDocumento:TD-DECLARACAO-ANTERIOR" in a.refs
    ausente = _um(_linha([], [_doc(150.0)], status_anterior=status))
    assert status in ausente.status_grafo1
    assert "TipoDocumento:TD-DECLARACAO-ANTERIOR" in ausente.refs


def test_divergente_cita_so_o_que_foi_comparado() -> None:
    """A custódia a mercado com vínculo proposto não entra na divergência de custo aprovada."""
    custodia = _doc(201340.0, base="mercado", doc=CUSTODIA, tipo="TD-POSICAO-CUSTODIA",
                    status="proposto")  # fmt: skip
    a = _um(_linha([_decl(62400.0)], [_doc(81234.56), custodia]))
    assert a.situacao == "divergente"
    assert a.status_grafo1 == ("aprovado",)
    assert f"Documento:{CUSTODIA}" not in a.documentos
    assert "TipoDocumento:TD-POSICAO-CUSTODIA" not in a.refs
    ausente = _um(_linha([], [_doc(500.0), custodia]))
    assert (ausente.status_grafo1, f"Documento:{CUSTODIA}" in ausente.documentos) == (
        ("aprovado",), False
    )  # fmt: skip
    so_base = _um(_linha([_decl(62400.0)], [custodia]))  # o inconclusivo guarda a evidência
    assert f"Documento:{CUSTODIA}" in so_base.documentos


def test_declaracao_do_dossie_e_do_ano_sem_escolher_pelo_hash() -> None:
    # duas declarações candidatas: nenhuma é escolhida, a ref é o Saldo/Dossie e as duas citadas
    outra = "dd" * 32
    a = _um(_linha([_decl(100.0, docs=(ANTERIOR, outra))], [_doc(150.0)]))
    assert a.valores[0].ref_declarado == "Saldo:x/saldo/2025-12-31/declaracao"
    assert {f"Documento:{ANTERIOR}", f"Documento:{outra}"} <= set(a.documentos)
    ausente = _um(_linha([], [_doc(150.0)], anterior=(ANTERIOR, outra)))
    assert ausente.valores[0].ref_declarado == f"Dossie:{DOSSIE}"


@pytest.mark.parametrize("faltando", [{"moeda": None}, {"base": None}])
def test_sem_moeda_ou_base_nao_compara(faltando: dict[str, Any]) -> None:
    a = _um(_linha([_decl(100.0)], [_doc(150.0, **faltando)]))
    assert (a.situacao, a.motivo) == ("inconclusivo", MOTIVO_BASE)
