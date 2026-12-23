"""Etapa de embeddings do Grafo 1 (#10 parte 2), com o gateway FALSO. Dados SINTÉTICOS."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import SecretStr

from irpf_ai.core.security import pseudonimizar_texto, resta_cpf_em_claro
from irpf_ai.llm.fake import FakeLLMGateway
from irpf_ai.pipelines import embeddings as emb
from irpf_ai.pipelines.sinteticos import cpf_sintetico

MODELO, DIM = "modelo-teste", 8
CHAVE = SecretStr("chave-de-teste-dos-embeddings-" + "k" * 32)


def _pseudo(texto: str) -> str:
    return pseudonimizar_texto(texto, CHAVE)


def _registros(**textos: str) -> dict[str, list[dict[str, Any]]]:
    return {
        "Trecho": [{"chave": k, "texto": v, "hash": None, "tem": False} for k, v in textos.items()]
    }


def _gravado(registros: dict[str, list[dict[str, Any]]], pares: list[Any]) -> None:
    """Simula o grafo depois da gravação: o hash e o vetor ficam no nó."""
    por_chave = {(p.label, p.chave): p.hash for p, _ in pares}
    for label, linhas in registros.items():
        for r in linhas:
            if (label, r["chave"]) in por_chave:
                r["hash"], r["tem"] = por_chave[(label, r["chave"])], True


async def test_texto_igual_nao_chama_o_gateway_e_texto_alterado_gera_vetor_novo() -> None:
    registros = _registros(t1="Poupança é declarada pelo saldo em 31/12.", t2="Outro trecho.")
    gateway = FakeLLMGateway(embedding_dimensions=DIM)
    lista, contagem = emb.pendentes(registros, modelo=MODELO, dimensoes=DIM, pseudonimizar=_pseudo)
    assert contagem["Trecho"]["pendentes"] == 2
    pares, _ = await emb.vetorizar(gateway, lista, dimensoes=DIM)
    _gravado(registros, pares)
    assert len(gateway.calls) == 1
    # mesmo texto, mesmo modelo e dimensão: nada a vetorizar, e o gateway não é chamado
    lista, contagem = emb.pendentes(registros, modelo=MODELO, dimensoes=DIM, pseudonimizar=_pseudo)
    assert (lista, contagem["Trecho"]["em_dia"]) == ([], 2)
    pares, uso = await emb.vetorizar(gateway, lista, dimensoes=DIM)
    assert (pares, len(gateway.calls), uso["input_tokens"]) == ([], 1, 0)
    # o texto de um trecho mudou: só ele ganha vetor novo
    registros["Trecho"][1]["texto"] = "Outro trecho, revisto."
    lista, _ = emb.pendentes(registros, modelo=MODELO, dimensoes=DIM, pseudonimizar=_pseudo)
    assert [p.chave for p in lista] == ["t2"]
    # trocar de modelo revetoriza tudo
    lista, _ = emb.pendentes(registros, modelo="outro", dimensoes=DIM, pseudonimizar=_pseudo)
    assert len(lista) == 2


async def test_nenhum_cpf_em_claro_vai_ao_provedor() -> None:
    cpf = cpf_sintetico("pessoa-do-teste-de-embeddings")
    registros = _registros(t1=f"Exemplo com o CPF {cpf} no meio do texto.")
    gateway = FakeLLMGateway(embedding_dimensions=DIM)
    lista, _ = emb.pendentes(registros, modelo=MODELO, dimensoes=DIM, pseudonimizar=_pseudo)
    await emb.vetorizar(gateway, lista, dimensoes=DIM)
    (enviado,) = gateway.calls[0].texts
    assert cpf not in enviado
    assert "<cpf:" in enviado
    assert not resta_cpf_em_claro(enviado)
    # pseudonimização falhou (texto devolvido como veio): aborta antes do gateway
    gateway = FakeLLMGateway(embedding_dimensions=DIM)
    with pytest.raises(emb.TextoComCpfError):
        emb.pendentes(registros, modelo=MODELO, dimensoes=DIM, pseudonimizar=lambda t: t)
    assert gateway.calls == []


async def test_dimensao_errada_aborta_antes_de_qualquer_plano() -> None:
    registros = _registros(t1="Um trecho.")
    lista, _ = emb.pendentes(registros, modelo=MODELO, dimensoes=DIM, pseudonimizar=_pseudo)
    with pytest.raises(emb.DimensaoError):
        await emb.vetorizar(FakeLLMGateway(embedding_dimensions=DIM + 1), lista, dimensoes=DIM)


async def test_planos_em_lotes_com_guarda_e_sem_tocar_a_carga_dos_nos() -> None:
    textos = {f"t{i:02d}": f"Trecho número {i}." for i in range(5)}
    registros = _registros(**textos)
    registros["TipoItem"] = [
        {"chave": "TI-X", "texto": "Conta. Aplicação", "hash": None, "tem": False}
    ]
    lista, _ = emb.pendentes(registros, modelo=MODELO, dimensoes=DIM, pseudonimizar=_pseudo)
    pares, _ = await emb.vetorizar(FakeLLMGateway(embedding_dimensions=DIM), lista, dimensoes=DIM)
    planos = emb.planos_gravacao(
        pares, ambiente="development", modelo=MODELO, dimensoes=DIM, lote=2
    )
    assert len(planos) == 4  # 5 trechos em lotes de 2, mais 1 tipo de item
    assert {p["versao_carga"] for p in planos} == {emb.versao(pares, MODELO, DIM)}
    for p in planos:
        guarda, grava, fecho = p["comandos"]
        assert guarda["guarda"] is True
        assert "db.create.setNodeVectorProperty" in grava["cypher"]
        assert "n.versao_carga" not in grava["cypher"]
        assert "n.carga" not in grava["cypher"]
        assert all(len(linha["vetor"]) == DIM for linha in grava["params"]["linhas"])
        assert "CargaControle" in fecho["cypher"]


def test_leitura_e_rota_sao_so_leitura() -> None:
    leitura = emb.plano_leitura("development")
    assert leitura["modo"] == "consulta"
    assert {c["nome"] for c in leitura["consultas"]} == {"Trecho", "TipoDocumento", "TipoItem"}
    rota = emb.plano_rota("development", [0.1] * DIM, k=3)
    assert rota["modo"] == "consulta"
    assert "db.index.vector.queryNodes('trecho_embedding'" in rota["consultas"][0]["cypher"]
    assert "texto" not in rota["consultas"][0]["cypher"]  # nunca o texto no relatório


def test_cli_sem_carregar_so_estima_e_nao_chama_o_provedor(monkeypatch: pytest.MonkeyPatch) -> None:
    from irpf_ai.core.config import Settings
    from irpf_ai.pipelines import __main__ as cli
    from tests.conftest import TEST_ENV

    env = {**TEST_ENV, "openai_embedding_model": MODELO, "openai_embedding_dimensions": DIM,
           "pseudonimo_key": CHAVE.get_secret_value(),
           "llm_prices": {MODELO: {"input": 0.02, "output": 0}}}  # fmt: skip
    settings = Settings(_env_file=None, **env)  # type: ignore[arg-type]
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    leituras: list[Any] = []

    def falso(plano: dict[str, Any], ambiente: str) -> dict[str, Any]:
        leituras.append(plano)
        return {"resultados": _registros(t1="Um trecho de " + "texto " * 100)}

    monkeypatch.setattr(cli, "executar_no_railway", falso)

    def proibido(*_: Any, **__: Any) -> Any:
        raise AssertionError("o dry-run não pode criar o gateway")

    import irpf_ai.llm.gateway as gw

    monkeypatch.setattr(gw, "get_gateway", proibido)
    assert cli.main(["embeddings", "--env", "development"]) == 0
    assert [p["modo"] for p in leituras] == ["consulta"]
