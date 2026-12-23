"""Consultas SINTÉTICAS do e-CAC dos SINT-CT e o gabarito do Verificador (#132, ADR 0010)."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

import pytest
from pydantic import SecretStr

from irpf_ai.agents.extrator.grafo import mapear
from irpf_ai.core.security import contem_cpf, pseudonimizar_cpf, pseudonimizar_texto
from irpf_ai.pipelines import ecac_sinteticos as ecac
from irpf_ai.pipelines.sinteticos import SPEC_PADRAO, carregar_spec

CHAVE = SecretStr("chave-de-teste-ecac-sinteticos-" + "q" * 32)
OUTRA = SecretStr("outra-chave-de-teste-ecac-sinteticos-" + "r" * 32)
SPEC, CASOS = carregar_spec(SPEC_PADRAO), ecac.carregar_ecac()


def _feitas(chave: SecretStr) -> list[Any]:
    _, feitas = ecac.planos_ecac(
        SPEC, CASOS, "development",
        pseudonimizar_texto=lambda t: pseudonimizar_texto(t, chave),
        pseudonimizar_cpf=lambda c: pseudonimizar_cpf(c, chave),
    )  # fmt: skip
    return feitas


@pytest.fixture(scope="module")
def feitas() -> list[Any]:
    return _feitas(CHAVE)


def test_gabarito_versionado_em_dia_e_sem_depender_da_chave() -> None:
    gerado = ecac.gabarito_yaml(ecac.gabarito(ecac.gerar_consultas(SPEC, CASOS), CASOS))
    assert ecac.GABARITO_ECAC.read_text(encoding="utf-8") == gerado, (
        "gabarito_ecac.yaml desatualizado: rode `pipelines ecac-sinteticos`"
    )
    texto = ecac.GABARITO_ECAC.read_text(encoding="utf-8")
    assert not contem_cpf(texto)
    assert not re.search(r"(?<![0-9a-f])\d{14}(?![0-9a-f])", texto)  # nenhum CNPJ


def test_casos_por_verificacao_e_situacao() -> None:
    casos = ecac.gabarito(ecac.gerar_consultas(SPEC, CASOS), CASOS)["casos"]
    contagem = Counter((c["verificacao"], c["situacao"]) for c in casos)
    assert contagem == {
        ("V01", "pendente"): 2, ("V01", "inconclusivo"): 1, ("V08", "divergente"): 1,
        ("V03", "pendente"): 2, ("V03", "inconclusivo"): 2,
    }  # fmt: skip


def test_cada_consulta_passa_pelo_extrator_e_cada_alvo_e_um_fato_esperado(
    feitas: list[Any],
) -> None:
    alvos = {c["alvo"] for c in ecac.gabarito([f[0] for f in feitas], CASOS)["casos"]}
    ids: set[str] = set()
    for consulta, ext, membros in feitas:
        revisao = consulta.doc.nome.startswith("ecac-informe-revisao")
        assert ext.status == ("revisao" if revisao else "ok"), (consulta.doc.nome, ext.motivos)
        m = mapear(ext, documento=consulta.hash, membros=membros)
        assert {n.props["fonte_dado"] for n in m.nos} <= {"ecac"}
        ids |= {f"FatoFiscal:{n.chave}" for n in m.nos}
    assert alvos <= ids


def test_planos_mudam_com_a_chave_mas_os_ids_nao(feitas: list[Any]) -> None:
    outras = _feitas(OUTRA)
    assert [c.hash for c, _, _ in feitas] == [c.hash for c, _, _ in outras]
    a = {m.pseudonimos for _, _, m in feitas}
    b = {m.pseudonimos for _, _, m in outras}
    assert a != b
