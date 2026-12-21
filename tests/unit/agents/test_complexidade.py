from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from irpf_ai.checks.complexidade import (
    METRICAS,
    ConfigComplexidade,
    calcular,
    carregar_config,
    normalizar,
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
    "operacoes_familiares": [
        # A mesma doação como FatoFiscal e como Movimento: um evento só (#47).
        {"ref": "FatoFiscal:F1", "contraparte": "pf-filho", "data": "2026-04-10"},
        {"ref": "Movimento:M1", "contraparte": "pf-filho", "data": "2026-04-10"},
        {"ref": "Movimento:M2", "contraparte": "pf-irmao", "data": "2026-02-01"},
        {"ref": "FatoFiscal:F9", "contraparte": "pf-filho", "data": None},  # sem data: separado
    ],
}  # fmt: skip


def test_metricas_com_refs_dos_nos_contados() -> None:
    m = calcular(LINHA)

    assert m["n_ativos_passivos"].valor == 4
    assert (m["n_ativos"].valor, m["n_passivos"].valor) == (3, 1)
    assert m["n_passivos"].refs == ("ItemPatrimonial:I4",)
    assert m["diversidade_tipos"].valor == 3
    assert m["naturezas_fatos"].valor == 1  # natureza nula não conta
    assert m["jurisdicoes"].valor == 1  # só país estrangeiro conta (#47)
    assert m["jurisdicoes"].refs == ("ItemPatrimonial:I3",)
    assert m["n_itens_exterior"].refs == ("ItemPatrimonial:I3",)
    # Decimal a partir do texto do float: 0,1 + 0,2 não vira 0,30000000000000004.
    assert m["volume_patrimonial"].valor == Decimal("1000000.30")
    assert m["operacoes_familiares"].valor == 3  # F1 e M1 são o mesmo evento
    assert m["operacoes_familiares"].refs == (
        "FatoFiscal:F1", "FatoFiscal:F9", "Movimento:M1", "Movimento:M2"
    )  # fmt: skip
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
    a = calcular(LINHA)  # 3 ativos, 1 país estrangeiro
    b = calcular({**LINHA, "itens": LINHA["itens"][:1]})  # 1 ativo, nenhum estrangeiro

    assert score_ponderado([a, b], config) == [Decimal("3.0000"), Decimal("0.6667")]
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


def test_escala_log_nao_deixa_a_cauda_achatar_o_meio() -> None:
    maximo = Decimal("11215400")
    assert normalizar(Decimal("19870"), maximo, "log").quantize(Decimal("0.01")) == Decimal("0.61")
    assert normalizar(Decimal("1787300"), maximo, "log").quantize(Decimal("0.01")) == Decimal(
        "0.89"
    )
    assert normalizar(maximo, maximo, "log") == 1
    assert normalizar(Decimal(0), maximo, "log") == 0
    assert normalizar(Decimal("19870"), maximo, "linear") < Decimal("0.002")


def test_config_padrao_da_peso_1_ao_eixo_exterior_e_volume_em_log() -> None:
    config = carregar_config()
    pesos = {c.id: c.peso for c in config.criterios}
    assert pesos["jurisdicoes"] + pesos["n_itens_exterior"] == 1.0
    assert config.criterio("volume_patrimonial").escala == "log"  # type: ignore[union-attr]
    assert config.versao != "2026-12-21.1"


def _sintetico(
    nome: str,
    *,
    tipos: int,
    itens_br: int,
    exterior: list[str],
    naturezas: int,
    volume: float,
    familiares: int,
) -> dict[str, object]:
    """Linha de CYPHER_DADOS com as contagens da análise do Garimpo no #38 (development)."""
    itens = [
        {"id": f"{nome}-BR{i}", "tipo_codigo": f"T{i % tipos}", "natureza": "ativo", "pais": "BR"}
        for i in range(itens_br)
    ]
    itens += [
        {
            "id": f"{nome}-EX{i}",
            "tipo_codigo": f"T{(itens_br + i) % tipos}",
            "natureza": "ativo",
            "pais": pais,
        }
        for i, pais in enumerate(exterior)
    ]
    return {
        "dossie": nome, "itens": itens,
        "saldos": [{"id": f"{nome}-S", "valor": volume}],
        "fatos": [{"id": f"{nome}-F{i}", "natureza": f"n{i}"} for i in range(naturezas)],
        "operacoes_familiares": [
            {"ref": f"FatoFiscal:{nome}-O{i}", "contraparte": f"p{i}", "data": "2026-01-01"}
            for i in range(familiares)
        ],
    }  # fmt: skip


SINTETICOS = [
    _sintetico("SINT-CT-006", tipos=6, itens_br=5, exterior=["US", "KY", "CH"], naturezas=4,
               volume=11_215_400.0, familiares=0),
    _sintetico("SINT-CT-004", tipos=4, itens_br=3, exterior=["PT"], naturezas=3,
               volume=1_721_980.0, familiares=2),
    _sintetico("SINT-CT-002", tipos=4, itens_br=2, exterior=["US", "VG"], naturezas=3,
               volume=1_787_300.0, familiares=0),
    _sintetico("SINT-CT-008", tipos=4, itens_br=3, exterior=["US"], naturezas=3,
               volume=253_200.0, familiares=0),
    _sintetico("SINT-CT-001", tipos=3, itens_br=3, exterior=[], naturezas=3,
               volume=1_078_150.4, familiares=1),
    _sintetico("SINT-CT-005", tipos=3, itens_br=3, exterior=[], naturezas=2,
               volume=162_650.0, familiares=1),
    _sintetico("SINT-CT-003", tipos=3, itens_br=3, exterior=[], naturezas=2,
               volume=642_950.0, familiares=0),
    _sintetico("SINT-CT-007", tipos=1, itens_br=1, exterior=[], naturezas=2,
               volume=19_870.0, familiares=0),
]  # fmt: skip


def test_ranking_dos_sinteticos_com_os_criterios_da_47() -> None:
    config = carregar_config()
    metricas = [calcular(linha) for linha in SINTETICOS]
    scores = score_ponderado(metricas, config)

    ordem = [n for _, n in sorted(zip(scores, [x["dossie"] for x in SINTETICOS], strict=True),
                                  key=lambda par: (-par[0], par[1]))]  # fmt: skip
    assert ordem == [
        "SINT-CT-006", "SINT-CT-004", "SINT-CT-002", "SINT-CT-008",
        "SINT-CT-001", "SINT-CT-005", "SINT-CT-003", "SINT-CT-007",
    ]  # fmt: skip
    por_nome = dict(zip([x["dossie"] for x in SINTETICOS], scores, strict=True))
    # 006: 1 + 1 + 1 + 0,5 + 0,5 + 1 (volume máximo) + 0 = 5.
    assert por_nome["SINT-CT-006"] == Decimal("5.0000")
    # Doméstico não pontua no eixo exterior.
    assert metricas[4]["jurisdicoes"].valor == 0
