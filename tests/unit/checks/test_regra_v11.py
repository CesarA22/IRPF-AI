"""V11 (#132): titularidade e período, com o leitor falso."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any, LiteralString

import pytest

from irpf_ai.checks.verificador.regras.v11 import PESSOA_FORA, V11

H = "a" * 64


def _doc(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "hash": H,
        "tipo": "TD-INFORME-FINANCEIRO",
        "ano_documento": 2026,
        "ano": 2026,
        "divergencia_periodo": False,
        "motivos": [],
        "com_pessoa": 1,
        "de_fora": 0,
        "itens": [{"id": "SINT-CT-003/poupanca", "tem_dono": True, "do_dono": True}],
        "fatos": [],
    }
    return {**base, **kw}


class _Leitor:
    def __init__(self, linhas: list[dict[str, Any]]) -> None:
        self.linhas = linhas

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Any]:
        return self.linhas


async def _avaliar(*docs: dict[str, Any]) -> list[Any]:
    return await V11().avaliar(_Leitor(list(docs)), "SINT-CT-003")


async def test_documento_do_dossie_e_do_ano_nao_tem_achado() -> None:
    assert await _avaliar(_doc()) == []


async def test_em_nome_de_quem_nao_e_do_dossie_e_divergente() -> None:
    (a,) = await _avaliar(_doc(de_fora=1))
    assert (a.situacao, a.alvo) == ("divergente", "ItemPatrimonial:SINT-CT-003/poupanca")
    assert a.documentos == (f"Documento:{H}",)
    assert a.valores == ()


async def test_pessoa_fora_do_dossie_pelo_extrator_e_divergente() -> None:
    (a,) = await _avaliar(
        _doc(
            motivos=[PESSOA_FORA], itens=[], fatos=[{"id": "f1", "tem_dono": True, "do_dono": True}]
        )
    )
    assert a.alvo == "FatoFiscal:f1"


async def test_ano_diferente_compara_em_codigo() -> None:
    (a,) = await _avaliar(_doc(ano_documento=2025))
    (v,) = a.valores
    assert (v.declarado, v.no_documento, v.diferenca, v.confere) == (
        Decimal(2026),
        Decimal(2025),
        Decimal(-1),
        False,
    )
    assert (v.ref_declarado, v.ref_documento) == ("Dossie:SINT-CT-003", f"Documento:{H}")


async def test_declaracao_anterior_e_do_ano_anterior() -> None:
    assert await _avaliar(_doc(tipo="TD-DECLARACAO-ANTERIOR", ano_documento=2025)) == []
    (a,) = await _avaliar(_doc(tipo="TD-DECLARACAO-ANTERIOR", ano_documento=2026))
    assert a.valores[0].declarado == Decimal(2025)


@pytest.mark.parametrize(
    "tipo",
    ["TD-ESCRITURA", "TD-MATRICULA", "TD-CONTRATO-MUTUO", "TD-ATA-APROVACAO-LUCROS"],
)
async def test_documento_atemporal_nao_tem_periodo(tipo: str) -> None:
    assert await _avaliar(_doc(tipo=tipo, ano_documento=2019)) == []
    assert await _avaliar(_doc(tipo=tipo, divergencia_periodo=True)) == []


async def test_divergencia_marcada_pelo_extrator_sem_ano_no_documento() -> None:
    (a,) = await _avaliar(_doc(ano_documento=None, divergencia_periodo=True))
    assert a.situacao == "divergente"
    assert a.valores == ()


async def test_dois_documentos_do_mesmo_alvo_viram_um_achado() -> None:
    (a,) = await _avaliar(_doc(ano_documento=2025), _doc(hash="b" * 64, de_fora=1))
    assert a.documentos == (f"Documento:{H}", f"Documento:{'b' * 64}")
    assert "titular nem dependente" in a.explicacao
    assert "ano-calendário" in a.explicacao


async def test_dependente_que_nao_e_dona_do_item_diverge() -> None:
    # a poupança é do titular; o informe veio em nome da cônjuge, que é dependente
    (a,) = await _avaliar(
        _doc(itens=[{"id": "SINT-CT-003/poupanca", "tem_dono": True, "do_dono": False}])
    )
    assert a.situacao == "divergente"
    assert "dona do item" in a.explicacao


async def test_sem_pessoa_no_documento_nao_ha_titularidade() -> None:
    assert (
        await _avaliar(_doc(com_pessoa=0, itens=[{"id": "i", "tem_dono": True, "do_dono": False}]))
        == []
    )


async def test_documento_de_varios_itens_aponta_o_documento() -> None:
    (a,) = await _avaliar(
        _doc(
            de_fora=1,
            itens=[
                {"id": "i1", "tem_dono": True, "do_dono": True},
                {"id": "i2", "tem_dono": True, "do_dono": True},
            ],
        )
    )
    assert a.alvo == f"Documento:{H}"


# ---------------------------------------------------------- rodada 1 do Coruja (#143)


async def test_declaracao_anterior_em_nome_do_titular_com_bem_do_dependente_nao_diverge() -> None:
    declaracao = _doc(
        tipo="TD-DECLARACAO-ANTERIOR",
        ano_documento=2025,
        itens=[{"id": "SINT-CT-003/conta-do-filho", "tem_dono": True, "do_dono": False}],
    )
    # e, no mesmo dossiê, o informe da poupança do titular em nome da cônjuge diverge
    informe = _doc(
        hash="b" * 64, itens=[{"id": "SINT-CT-003/poupanca", "tem_dono": True, "do_dono": False}]
    )
    (a,) = await _avaliar(declaracao, informe)
    assert a.alvo == "ItemPatrimonial:SINT-CT-003/poupanca"
    assert "dona do item" in a.explicacao
    # pessoa de fora do dossiê continua divergindo, também na declaração anterior
    (b,) = await _avaliar(_doc(tipo="TD-DECLARACAO-ANTERIOR", ano_documento=2025, de_fora=1))
    assert b.situacao == "divergente"


async def test_dono_desconhecido_nao_e_divergencia() -> None:
    sem_dono = _doc(itens=[], fatos=[{"id": "f1", "tem_dono": False, "do_dono": False}])
    assert await _avaliar(sem_dono) == []
    item_sem_dono = _doc(itens=[{"id": "i", "tem_dono": False, "do_dono": False}])
    assert await _avaliar(item_sem_dono) == []
