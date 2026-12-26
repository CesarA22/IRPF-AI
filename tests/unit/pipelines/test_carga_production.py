"""Entrada oficial de carga em production (#301), sem banco: o que ela recusa e o que ela não mostra."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import runpy
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from irpf_ai.pipelines import carga_production as entrada

VARIAVEIS = {
    "APP_ENV": "production",
    "NEO4J_URI": "neo4j+s://endereco-secreto.invalid",
    "NEO4J_USERNAME": "usuario-secreto",
    "NEO4J_PASSWORD": "senha-secreta",
    "NEO4J_DATABASE": "banco-secreto",
}
SECRETOS = [v for k, v in VARIAVEIS.items() if k != "APP_ENV"] + ["endereco-secreto"]


def _plano(**troca: Any) -> dict[str, Any]:
    comando = {"cypher": "MERGE (c:CargaControle {id: 'x'})", "params": {}, "guarda": False}
    return {
        "ambiente": "production",
        "versao_carga": "teste-1",
        "controle": "teste",
        "comandos": [comando],
        **troca,
    }


def _gravar(pasta: Path, plano: Any) -> list[str]:
    arquivo = pasta / "plano.json"
    arquivo.write_text(json.dumps(plano), encoding="utf-8")
    return ["--plano", str(arquivo), "--sha256", hashlib.sha256(arquivo.read_bytes()).hexdigest()]


@pytest.fixture
def production(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Variáveis de production e um banco de mentira, que só anota o que receberia."""
    for nome, valor in VARIAVEIS.items():
        monkeypatch.setenv(nome, valor)
    chamadas: list[dict[str, Any]] = []

    def aplicar(plano: dict[str, Any], **banco: str) -> dict[str, Any]:
        chamadas.append({"plano": plano, **banco})
        return {"contadores": {"nodes_created": 1}, "por_label": {}}

    monkeypatch.setattr(entrada, "aplicar", aplicar)
    return chamadas


def test_sem_carregar_confere_o_plano_e_nao_conecta(
    tmp_path: Path, production: list[dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    assert entrada.main(_gravar(tmp_path, _plano())) == 0
    saida = json.loads(capsys.readouterr().out)
    assert saida["versao_carga"] == "teste-1"
    assert saida["carregado"] is False
    assert production == []


def test_com_carregar_aplica_o_plano_nas_variaveis_de_production(
    tmp_path: Path, production: list[dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    assert entrada.main([*_gravar(tmp_path, _plano()), "--carregar"]) == 0
    assert production == [
        {
            "plano": _plano(),
            "uri": VARIAVEIS["NEO4J_URI"],
            "usuario": VARIAVEIS["NEO4J_USERNAME"],
            "senha": VARIAVEIS["NEO4J_PASSWORD"],
            "banco": VARIAVEIS["NEO4J_DATABASE"],
        }
    ]
    saida = capsys.readouterr()
    assert json.loads(saida.out)["carregado"] is True
    assert not [s for s in SECRETOS if s in saida.out + saida.err]


@pytest.mark.parametrize("abreviada", ["--c", "--carreg"])
def test_carregar_so_vale_por_extenso(
    tmp_path: Path, production: list[dict[str, Any]], abreviada: str
) -> None:
    with pytest.raises(SystemExit):
        entrada.main([*_gravar(tmp_path, _plano()), abreviada])
    assert production == []


def test_recusa_o_plano_que_nao_tem_o_hash_do_roteiro(
    tmp_path: Path, production: list[dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    argv = _gravar(tmp_path, _plano())
    (tmp_path / "plano.json").write_text(json.dumps(_plano(versao_carga="outra")), encoding="utf-8")
    assert entrada.main([*argv, "--carregar"]) == 2
    assert "SHA-256" in capsys.readouterr().err
    assert production == []


@pytest.mark.parametrize("sha256", ["", "abc", "g" * 64, "a" * 63, "a" * 65])
def test_exige_o_hash_inteiro(tmp_path: Path, sha256: str) -> None:
    with pytest.raises(SystemExit):
        entrada.main(["--plano", str(tmp_path / "plano.json"), "--sha256", sha256])


@pytest.mark.parametrize(
    "troca",
    [
        {"ambiente": "staging"},
        {"ambiente": None},
        {"modo": "consulta", "consultas": []},
        {"comandos": []},
    ],
)
def test_recusa_plano_que_nao_e_carga_de_production(
    tmp_path: Path, production: list[dict[str, Any]], troca: dict[str, Any]
) -> None:
    assert entrada.main([*_gravar(tmp_path, _plano(**troca)), "--carregar"]) == 2
    assert production == []


@pytest.mark.parametrize(
    ("nome", "valor"),
    [
        ("APP_ENV", "staging"),
        ("APP_ENV", None),
        ("NEO4J_URI", None),
        ("NEO4J_URI", "bolt://neo4j.railway.internal:7687"),
        ("NEO4J_USERNAME", None),
        ("NEO4J_PASSWORD", " "),
        ("NEO4J_DATABASE", None),
    ],
)
def test_recusa_variaveis_que_nao_sao_as_de_production(
    tmp_path: Path,
    production: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    nome: str,
    valor: str | None,
) -> None:
    if valor is None:
        monkeypatch.delenv(nome)
    else:
        monkeypatch.setenv(nome, valor)
    assert entrada.main([*_gravar(tmp_path, _plano()), "--carregar"]) == 2
    erro = capsys.readouterr().err
    assert nome in erro
    assert not [s for s in [*SECRETOS, "railway.internal"] if s in erro]
    assert production == []


def test_erro_do_driver_sai_so_com_o_tipo(tmp_path: Path) -> None:
    """O comando de verdade, num processo à parte, contra um endereço que não existe: nem a saída,
    nem o log do driver mostram o endereço, o usuário, a senha ou o banco."""
    argv = [*_gravar(tmp_path, _plano()), "--carregar"]
    r = subprocess.run(  # noqa: S603  (o próprio módulo, com argumentos fixos)
        [sys.executable, "-m", "irpf_ai.pipelines.carga_production", *argv],
        env={**os.environ, **VARIAVEIS},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert r.returncode == 1
    assert "ServiceUnavailable" in r.stderr
    assert not [s for s in SECRETOS if s in r.stdout + r.stderr]


@pytest.mark.parametrize(
    "erro", [entrada.RecusaError("apagaria 1 nó"), entrada.carga_remota.ColisaoError("guarda X")]
)
def test_carga_desfeita_sai_como_recusa(
    tmp_path: Path,
    production: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    erro: Exception,
) -> None:
    def aplicar(plano: dict[str, Any], **banco: str) -> dict[str, Any]:
        raise erro

    monkeypatch.setattr(entrada, "aplicar", aplicar)
    assert entrada.main([*_gravar(tmp_path, _plano()), "--carregar"]) == 2
    saida = capsys.readouterr()
    assert saida.out == ""
    assert saida.err == f"recusado, nada gravado: {erro}\n"


def test_commit_sem_resposta_nao_diz_que_nada_foi_gravado(
    tmp_path: Path,
    production: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def aplicar(plano: dict[str, Any], **banco: str) -> dict[str, Any]:
        raise entrada.IncompleteCommit(f"conexão perdida com {banco['uri']}")

    monkeypatch.setattr(entrada, "aplicar", aplicar)
    assert entrada.main([*_gravar(tmp_path, _plano()), "--carregar"]) == 1
    erro = capsys.readouterr().err
    assert "nada gravado" not in erro
    assert "CargaControle" in erro
    assert not [s for s in SECRETOS if s in erro]


def test_como_comando_nada_vai_ao_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """O driver escreve no log o endereço e o nome do banco."""
    monkeypatch.setattr(sys, "argv", ["carga_production", *_gravar(tmp_path, _plano())])
    try:
        with pytest.raises(SystemExit) as saida:
            runpy.run_path(entrada.__file__, run_name="__main__")
        assert saida.value.code == 0
        assert not logging.getLogger("neo4j").isEnabledFor(logging.CRITICAL)
    finally:
        logging.disable(logging.NOTSET)
