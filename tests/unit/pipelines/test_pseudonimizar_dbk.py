"""Pseudonimização local do DBK (#338). Só DBK SINTÉTICO, com nomes e CPFs inventados."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import SecretStr

from irpf_ai.core.security import pseudonimizar_cpf
from irpf_ai.pipelines.declaracao.pseudonimizar import (
    NOME_DEPENDENTE,
    ChaveAusenteError,
    gravar_saida,
    pseudonimizar_dbk,
    residuos,
    textos,
)
from irpf_ai.pipelines.declaracao.sintetica import completa

DEV, PROD = SecretStr("chave-sintetica-dev"), SecretStr("chave-sintetica-prod")
TITULAR, DEPENDENTE, MEDICA = "529.982.247-25", "111.444.777-35", "123.456.789-09"


def _dbk() -> bytes:
    dec = completa()
    dec.pagamentos.append(
        ("10", "Dra Aurora Ficticia Lima", MEDICA, [Decimal("800.00"), Decimal("0.00")])
    )
    grupo, codigo, _, pais, ant, atual = dec.bens[0]
    disc = (
        "Apartamento de Contribuinte Sintético e de Pedro Ficticio Souza; contato "
        "contribuinte@exemplo.invalid, (11) 98765-4321, CEP 01234-567, CPF 111.444.777-35; "
        "consulta com Dra Aurora Ficticia Lima"
    )
    dec.bens[0] = (grupo, codigo, disc, pais, ant, atual)
    linhas = dec.dbk().decode("latin-1").split("\r\n")
    i = next(n for n, x in enumerate(linhas) if x[:2] == "25")
    a = NOME_DEPENDENTE.inicio - 1
    linhas[i] = linhas[i][:a] + "PEDRO FICTICIO SOUZA".ljust(60) + linhas[i][a + 60 :]
    return "\r\n".join(linhas).encode("latin-1")


def test_cpfs_viram_hmac_do_destino_e_nomes_viram_rotulo() -> None:
    s, _ = pseudonimizar_dbk(_dbk(), DEV, "D99")
    assert s.status == "ok", s.divergencias
    assert s.cpf == pseudonimizar_cpf(TITULAR, DEV)
    assert s.nome == "TITULAR-D99"
    assert s.nascimento is None
    assert [(x.cpf, x.nascimento) for x in s.dependentes] == [
        (pseudonimizar_cpf(DEPENDENTE, DEV), "")
    ]
    pf = s.pagamentos[-1]
    assert (pf.documento, pf.beneficiario) == (pseudonimizar_cpf(MEDICA, DEV), "BENEFICIARIO-1")
    assert s.pagamentos[0].documento == "11.222.333/0001-81"  # CNPJ de PJ fica
    assert s.rendimentos_pj[0].cnpj == "11.222.333/0001-81"


def test_texto_livre_fica_sem_nada_detectavel() -> None:
    s, dic = pseudonimizar_dbk(_dbk(), DEV, "D99")
    disc = s.bens[0].discriminacao
    for marca in (
        "TITULAR-D99",
        "DEPENDENTE-1",
        "BENEFICIARIO-1",
        "<EMAIL>",
        "<TELEFONE>",
        "<CEP>",
    ):
        assert marca in disc
    assert f"<cpf:{pseudonimizar_cpf(DEPENDENTE, DEV)}>" in disc
    assert sum((residuos(t, dic) for t in textos(s)), start=residuos("", dic)) == residuos("", dic)


def test_residuos_acham_o_que_sobrou_em_claro() -> None:
    _, dic = pseudonimizar_dbk(_dbk(), DEV, "D99")
    sobra = residuos(
        "contribuinte sintetico e Pedro Souza, cpf 52998224725, a@b.com, 01234-567", dic
    )
    assert sobra["nome"] == 2  # nome completo e primeiro + último
    assert sobra["cpf"] == 1
    assert sobra["cpf_do_dossie"] == 1
    assert (sobra["email"], sobra["cep"]) == (1, 1)


def test_chave_do_destino_decide_o_pseudonimo() -> None:
    dev, _ = pseudonimizar_dbk(_dbk(), DEV, "D99")
    prod, _ = pseudonimizar_dbk(_dbk(), PROD, "D99")
    de_novo, _ = pseudonimizar_dbk(_dbk(), DEV, "D99")
    assert dev.cpf != prod.cpf
    assert dev.cpf == de_novo.cpf


def test_sem_chave_nao_ha_pseudonimo() -> None:
    with pytest.raises(ChaveAusenteError):
        pseudonimizar_dbk(_dbk(), SecretStr(""), "D99")


def test_dicionario_nao_aparece_no_repr() -> None:
    _, dic = pseudonimizar_dbk(_dbk(), DEV, "D99")
    assert "52998224725" not in repr(dic)
    assert "SINTETICO" not in repr(dic)


def test_saida_so_e_gravada_fora_de_repositorio(tmp_path: Path) -> None:
    s, _ = pseudonimizar_dbk(_dbk(), DEV, "D99")
    destino = tmp_path / "D99.json"
    gravar_saida(s, destino)
    gravado = destino.read_text(encoding="utf-8")
    for original in (
        TITULAR,
        "52998224725",
        "CONTRIBUINTE SINTETICO",
        "Sintético",
        "PEDRO FICTICIO",
        "AURORA FICTICIA",
    ):
        assert original not in gravado
    assert json.loads(gravado)["cpf"] == pseudonimizar_cpf(TITULAR, DEV)
    with pytest.raises(ValueError, match="repositório"):
        gravar_saida(s, Path(__file__).parent / "nao_pode.json")
