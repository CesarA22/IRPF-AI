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
        ("V01", "pendente"): 2, ("V01", "inconclusivo"): 1, ("V08", "divergente"): 2,
        ("V03", "pendente"): 2, ("V03", "inconclusivo"): 2, ("V10", "divergente"): 4,
    }  # fmt: skip


def test_cada_consulta_passa_pelo_extrator_e_cada_alvo_e_um_fato_esperado(
    feitas: list[Any],
) -> None:
    casos = ecac.gabarito([f[0] for f in feitas], CASOS)["casos"]
    # fonte ausente do relatório: sem esperado, o alvo é o fato recebido do #11
    recebidos = {c["alvo"] for c in casos if "/fato/" in c["alvo"]}
    assert recebidos == {"FatoFiscal:SINT-CT-005/fato/salario-vertice"}
    alvos = {c["alvo"] for c in casos} - recebidos
    ids: set[str] = set()
    for consulta, ext, membros in feitas:
        revisao = consulta.doc.nome.startswith("ecac-informe-revisao")
        assert ext.status == ("revisao" if revisao else "ok"), (consulta.doc.nome, ext.motivos)
        m = mapear(ext, documento=consulta.hash, membros=membros)
        # o comprovante de DARF da V10 é recebido (documento); o resto é o esperado do e-CAC
        fonte = "documento" if consulta.doc.tipo == "TD-DARF" else "ecac"
        assert {n.props["fonte_dado"] for n in m.nos} <= {fonte}
        ids |= {f"FatoFiscal:{n.chave}" for n in m.nos}
    assert alvos <= ids


def test_planos_mudam_com_a_chave_mas_os_ids_nao(feitas: list[Any]) -> None:
    outras = _feitas(OUTRA)
    assert [c.hash for c, _, _ in feitas] == [c.hash for c, _, _ in outras]
    a = {m.pseudonimos for _, _, m in feitas}
    b = {m.pseudonimos for _, _, m in outras}
    assert a != b


def test_fonte_omitida_fica_fora_do_relatorio_e_e_validada() -> None:
    from irpf_ai.pipelines.sinteticos import cnpj_sintetico

    consultas = ecac.gerar_consultas(SPEC, CASOS)
    relatorio = next(c for c in consultas if c.doc.nome == "ecac-fontes-CT-005")
    texto = "\n".join("\n".join(p) for p in relatorio.doc.paginas)
    digitos = re.sub(r"\D", "", texto)
    assert cnpj_sintetico("vertice") not in digitos  # a fonte do informe recebido some
    assert cnpj_sintetico("omega") in digitos  # o relatório segue pela outra fonte

    def com_omitida(dossie: str, fato: str) -> Any:
        bruto = CASOS.model_dump()
        bruto["fontes"]["omitidas"] = [{"dossie": dossie, "fato": fato, "nota": "teste"}]
        return type(CASOS).model_validate(bruto)

    with pytest.raises(ValueError, match="informe recebido"):  # o informe dele é suprimido
        ecac.gerar_consultas(SPEC, com_omitida("CT-007", "freela-vertice"))
    with pytest.raises(ValueError, match="sem relatório"):  # a única fonte do CT-001
        ecac.gerar_consultas(SPEC, com_omitida("CT-001", "prolabore-beta"))


def test_comprovantes_da_v10_saem_do_extrator_com_os_valores_do_caso(feitas: list[Any]) -> None:
    """Os DARFs dos casos da V10 (#132) são lidos pelo Extrator com o código, o período, o
    vencimento e o pagamento do ecac.yaml; a relação mostra o que o caso diz."""
    darfs = {c.doc.nome: (ext, c) for c, ext, _ in feitas if c.doc.tipo == "TD-DARF"}
    assert len(darfs) == len(CASOS.darfs.v10)
    for x in CASOS.darfs.v10:
        ext, _ = darfs[f"ecac-darf-{x.caso}-{x.dossie}"]
        assert ext.status == "ok", ext.motivos
        assert ext.valor("codigo_receita") == x.codigo
        assert ext.valor("periodo_apuracao").strftime("%Y-%m") == x.periodo  # type: ignore[union-attr]
        assert (ext.valor("data_vencimento"), ext.valor("data_arrecadacao")) == (
            x.vencimento, x.data_pagamento
        )  # fmt: skip
        assert ext.valor("valor_total") == x.principal + x.multa + x.juros
