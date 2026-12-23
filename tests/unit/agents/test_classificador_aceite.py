"""Métrica de aceite do Classificador (#92): decisões do consultor contra a proposta."""

from __future__ import annotations

from typing import Any

from irpf_ai.agents.classificador.aceite import decisao, medir


def _r(status: str, camada: str | None = "regra_titulo", **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "status": status,
        "camada": camada,
        "tipo_codigo": "TD-DARF",
        "secoes": [8],
        "tipo_proposto": None,
        "secoes_propostas": None,
    }
    return {**base, **kw}


def test_confirmado_e_aceite_estrito_e_do_tipo() -> None:
    m = medir([decisao(_r("confirmado"))])
    assert (m.decididos, m.com_proposta, m.aceite_estrito, m.tipo_aceito) == (1, 1, 1, 1)
    assert m.taxa_estrita == 1.0
    assert m.por_camada == {"regra_titulo": (1, 1)}


def test_correcao_so_de_secao_aceita_o_tipo_e_nao_o_estrito() -> None:
    r = _r("corrigido", secoes=[8], tipo_proposto="TD-DARF", secoes_propostas=[8, 12])
    m = medir([decisao(r)])
    assert (m.aceite_estrito, m.tipo_aceito) == (0, 1)
    por_secao = {s.secao: s for s in m.por_secao}
    assert (por_secao[8].decididas, por_secao[8].propostas, por_secao[8].acertos) == (1, 1, 1)
    assert (por_secao[12].decididas, por_secao[12].propostas, por_secao[12].acertos) == (0, 1, 0)


def test_correcao_do_tipo_nao_conta_acerto_de_secao() -> None:
    r = _r(
        "corrigido",
        tipo_codigo="TD-RELACAO-DARFS",
        secoes=[8],
        tipo_proposto="TD-DARF",
        secoes_propostas=[8],
    )
    m = medir([decisao(r)])
    assert (m.aceite_estrito, m.tipo_aceito) == (0, 0)
    assert m.por_secao[0].acertos == 0  # mesma seção, tipo errado: não é acerto


def test_correcao_identica_a_proposta_conta_como_aceite() -> None:
    r = _r("corrigido", tipo_proposto="TD-DARF", secoes_propostas=[8])
    assert medir([decisao(r)]).aceite_estrito == 1


def test_abstencao_resolvida_e_pendentes_ficam_fora_do_aceite() -> None:
    m = medir(
        [
            decisao(_r("corrigido", camada="nenhuma")),
            decisao(_r("proposto")),
            decisao(_r("abstencao", camada="nenhuma", tipo_codigo=None, secoes=None)),
        ]
    )
    assert (m.pendentes, m.decididos, m.com_proposta, m.abstencoes_resolvidas) == (2, 1, 0, 1)
    assert m.taxa_estrita is None
    assert m.taxa_do_tipo is None
