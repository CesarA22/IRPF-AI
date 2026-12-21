from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from irpf_ai.checks.complexidade import (
    METRICAS,
    ConfigComplexidade,
    calcular,
    carregar_config,
    score_ponderado,
)

LINHA = {
    "dossie": "CT-001",
    "itens": [
        {"id": "I1", "tipo_codigo": "TI-IMOVEL", "natureza": "ativo", "pais": "BR"},
        {"id": "I2", "tipo_codigo": "TI-IMOVEL", "natureza": "ativo", "pais": "BR"},
        {"id": "I3", "tipo_codigo": "TI-APLICACAO-EXTERIOR", "natureza": "ativo", "pais": "US"},
        {"id": "I4", "tipo_codigo": "TI-DIVIDA-FINANCIAMENTO", "natureza": "passivo",
         "pais": "BR"},
    ],
    "saldos": [{"id": "S1", "valor": 0.1}, {"id": "S2", "valor": 0.2}, {"id": "S3", "valor": 1e6}],
    "fatos": [{"id": "F1", "natureza": "doacao"}, {"id": "F2", "natureza": "doacao"},
              {"id": "F3", "natureza": None}],
    "operacoes_familiares": ["Movimento:M1", "FatoFiscal:F1"],
}  # fmt: skip


def test_metricas_com_refs_dos_nos_contados() -> None:
    m = calcular(LINHA)

    assert m["n_ativos_passivos"].valor == 4
    assert (m["n_ativos"].valor, m["n_passivos"].valor) == (3, 1)
    assert m["n_passivos"].refs == ("ItemPatrimonial:I4",)
    assert m["diversidade_tipos"].valor == 3
    assert m["naturezas_fatos"].valor == 1  # natureza nula não conta
    assert m["jurisdicoes"].valor == 2
    assert m["n_itens_exterior"].refs == ("ItemPatrimonial:I3",)
    # Decimal a partir do texto do float: 0,1 + 0,2 não vira 0,30000000000000004.
    assert m["volume_patrimonial"].valor == Decimal("1000000.30")
    assert m["operacoes_familiares"].refs == ("FatoFiscal:F1", "Movimento:M1")
    assert set(m) == set(METRICAS)


def test_dossie_vazio_zera_tudo() -> None:
    m = calcular({"dossie": "CT-9", "itens": [], "saldos": [], "fatos": [],
                  "operacoes_familiares": []})  # fmt: skip
    assert all(x.valor == 0 for x in m.values())


def test_score_ponderado_normaliza_pelo_maximo() -> None:
    config = ConfigComplexidade.model_validate(
        {"versao": "t", "criterios": [
            {"id": "n_ativos", "nome": "A", "descricao": "a", "peso": 2.0},
            {"id": "jurisdicoes", "nome": "J", "descricao": "j", "peso": 1.0},
            {"id": "n_passivos", "nome": "P", "descricao": "p", "peso": 0.0},
        ]}
    )  # fmt: skip
    a = calcular(LINHA)  # 3 ativos, 2 países
    b = calcular({**LINHA, "itens": LINHA["itens"][:1]})  # 1 ativo, 1 país

    assert score_ponderado([a, b], config) == [Decimal("3.0000"), Decimal("1.1667")]
    # Critério com máximo zero não divide por zero.
    vazio = calcular({"itens": []})
    assert score_ponderado([vazio, vazio], config) == [Decimal(0), Decimal(0)]


def test_config_padrao_carrega_e_cobre_todas_as_metricas() -> None:
    config = carregar_config()
    assert {c.id for c in config.criterios} == set(METRICAS)
    assert config.criterio("Ativos e passivos") is config.criterio("n_ativos_passivos")
    assert config.criterio("inexistente") is None


def test_config_rejeita_criterio_sem_metrica_e_repetido(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="sem métrica"):
        ConfigComplexidade.model_validate(
            {"versao": "t", "criterios": [{"id": "x", "nome": "X", "descricao": "x", "peso": 1}]}
        )
    with pytest.raises(ValidationError, match="repetido"):
        ConfigComplexidade.model_validate(
            {"versao": "t", "criterios": [
                {"id": "n_ativos", "nome": "A", "descricao": "a", "peso": 1},
                {"id": "n_ativos", "nome": "B", "descricao": "b", "peso": 1},
            ]}
        )  # fmt: skip
