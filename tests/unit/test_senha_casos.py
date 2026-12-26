"""A fixture compartilhada da política de senha (#201, ADR 0015): a API e o web leem os mesmos
casos (a entrada, a forma reduzida, os úteis e o código). A verdade é a da API
(`data/seed/senha/politica_de_senha_casos.json`); a cópia do web
(`web/src/test/politica-de-senha.casos.json`, lida pelas telas do #204) é idêntica byte a byte."""

import json
from pathlib import Path
from typing import Any, get_args

import pytest

from irpf_ai.core import senha as modulo
from irpf_ai.core.senha import (
    ErroDeSenha,
    SenhaMalformadaError,
    SenhaRecusadaError,
    conferir_politica,
)

_RAIZ = Path(__file__).resolve().parents[2]
_DA_API = _RAIZ / "data" / "seed" / "senha" / "politica_de_senha_casos.json"
_DO_WEB = _RAIZ / "web" / "src" / "test" / "politica-de-senha.casos.json"
_DADOS: dict[str, Any] = json.loads(_DA_API.read_text(encoding="utf-8"))
_CASOS: list[dict[str, Any]] = _DADOS["casos"]
_CONTEXTO = ("usuario", "nome", "temporaria", "atual")


def test_a_copia_do_web_e_identica() -> None:
    assert _DO_WEB.read_bytes() == _DA_API.read_bytes()


def test_os_casos_cobrem_todos_os_codigos() -> None:
    codigos = {caso["codigo"] for caso in _CASOS}
    assert codigos == {None, "validation_error", *get_args(ErroDeSenha)}


def test_ids_unicos_e_versao() -> None:
    ids = [caso["id"] for caso in _CASOS]
    assert len(ids) == len(set(ids))
    assert _DADOS["versao"]


@pytest.mark.parametrize("caso", _CASOS, ids=[caso["id"] for caso in _CASOS])
def test_caso_compartilhado(caso: dict[str, Any]) -> None:
    contexto = {**_DADOS["padrao"], **{k: caso[k] for k in _CONTEXTO if k in caso}}
    if caso["codigo"] == "validation_error":
        assert caso["reduzida"] is None
        assert caso["uteis"] is None
        with pytest.raises(SenhaMalformadaError):
            conferir_politica(caso["entrada"], **contexto)
        return
    reduzida = modulo._reduzida(caso["entrada"])
    assert reduzida == caso["reduzida"]
    assert len(reduzida) == caso["uteis"]
    try:
        conferir_politica(caso["entrada"], **contexto)
    except SenhaRecusadaError as erro:
        codigo: str | None = erro.codigo
    else:
        codigo = None
    assert codigo == caso["codigo"]
