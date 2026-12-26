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
    for i, p in enumerate(planos):
        guarda, grava, *fecho = p["comandos"]
        assert guarda["guarda"] is True
        assert "db.create.setNodeVectorProperty" in grava["cypher"]
        assert "n.versao_carga" not in grava["cypher"]
        assert "n.carga" not in grava["cypher"]
        assert all(len(linha["vetor"]) == DIM for linha in grava["params"]["linhas"])
        # só o ÚLTIMO plano fecha o CargaControle (revisão do Lince no #195, sugestão)
        assert ["CargaControle" in c["cypher"] for c in fecho] == ([True] if i == 3 else [])
    with pytest.raises(ValueError, match="1 ou mais"):
        emb.planos_gravacao(pares, ambiente="development", modelo=MODELO, dimensoes=DIM, lote=0)


def test_leitura_e_rota_sao_so_leitura() -> None:
    leitura = emb.plano_leitura("development")
    assert leitura["modo"] == "consulta"
    assert {c["nome"] for c in leitura["consultas"]} == {
        "indices", "Trecho", "TipoDocumento", "TipoItem"
    }  # fmt: skip
    rota = emb.plano_rota("development", [0.1] * DIM, k=3)
    assert rota["modo"] == "consulta"
    assert "db.index.vector.queryNodes('trecho_embedding'" in rota["consultas"][0]["cypher"]
    assert "texto" not in rota["consultas"][0]["cypher"]  # nunca o texto no relatório


INDICES = [{"name": a.indice, "state": "ONLINE", "dimensoes": DIM} for a in emb.ALVOS]


def _cli(monkeypatch: pytest.MonkeyPatch, *, app_env: str = "development",
         indices: list[dict[str, Any]] | None = None, gateway: Any = None,
         texto: str = "Um trecho de texto qualquer.") -> tuple[Any, list[Any], list[Any]]:  # fmt: skip
    """O CLI com as configurações de teste, o executor e o gateway falsos."""
    from irpf_ai.core.config import Settings
    from irpf_ai.pipelines import __main__ as cli
    from tests.conftest import TEST_ENV

    env = {**TEST_ENV, "app_env": app_env, "openai_embedding_model": MODELO,
           "openai_embedding_dimensions": DIM, "pseudonimo_key": CHAVE.get_secret_value(),
           "llm_prices": {MODELO: {"input": 0.02, "output": 0}}}  # fmt: skip
    settings = Settings(_env_file=None, **env)  # type: ignore[arg-type]
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    planos: list[Any] = []
    criados: list[Any] = []

    def executor(plano: dict[str, Any], ambiente: str) -> dict[str, Any]:
        planos.append(plano)
        if plano.get("modo") == "consulta" and plano["consultas"][0]["nome"] == "indices":
            return {"resultados": {**_registros(t1=texto),
                                   "indices": INDICES if indices is None else indices}}  # fmt: skip
        if plano.get("modo") == "consulta":
            return {"resultados": {"trechos": []}}
        return {"contadores": {"properties_set": 1}}

    monkeypatch.setattr(cli, "executar_no_railway", executor)

    def fabrica(*_: Any, **__: Any) -> Any:
        if gateway is None:
            raise AssertionError("não pode criar o gateway aqui")
        criados.append(gateway)
        return gateway

    import irpf_ai.llm.gateway as gw

    monkeypatch.setattr(gw, "get_gateway", fabrica)
    return cli, planos, criados


def _escritas(planos: list[Any]) -> list[Any]:
    return [p for p in planos if p.get("modo") != "consulta"]


def test_cli_sem_carregar_so_estima_e_nao_chama_o_provedor(monkeypatch: pytest.MonkeyPatch) -> None:
    cli, planos, criados = _cli(monkeypatch)
    assert cli.main(["embeddings", "--env", "development"]) == 0
    assert ([p["modo"] for p in planos], criados) == (["consulta"], [])


def test_pergunta_com_cpf_em_claro_aborta_sem_chamar_nem_gravar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # revisão do Lince (#195, item 1): CPF no formato canônico com DV errado não é trocado
    # pela pseudonimização e chegaria ao provedor em claro
    gateway = FakeLLMGateway(embedding_dimensions=DIM)
    cli, planos, _ = _cli(monkeypatch, gateway=gateway)
    with pytest.raises(SystemExit, match="pergunta"):
        cli.main(["embeddings", "--env", "development", "--carregar",
                  "--pergunta", "O CPF 123.456.789-00 declara poupança?"])  # fmt: skip
    assert (gateway.calls, _escritas(planos)) == ([], [])
    # o controle: um CPF válido vira pseudônimo e segue
    cpf = cpf_sintetico("pessoa-da-pergunta")
    cli, planos, _ = _cli(monkeypatch, gateway=FakeLLMGateway(embedding_dimensions=DIM))
    assert cli.main(["embeddings", "--env", "development", "--carregar",
                     "--pergunta", f"O CPF {cpf} declara poupança?"]) == 0  # fmt: skip


class _GatewayQueFalha:
    """Gateway que falha com um erro do SDK que repete o texto enviado (o marcador)."""

    def __init__(self, na_chamada: int) -> None:
        self.na_chamada, self.chamadas = na_chamada, 0

    async def embed(self, texts: Any, **_: Any) -> Any:
        from irpf_ai.llm.errors import LLMRequestError

        self.chamadas += 1
        if self.chamadas == self.na_chamada:
            try:
                raise RuntimeError(f"400 Bad Request: input={list(texts)!r}")
            except RuntimeError as sdk:
                raise LLMRequestError("erro do provedor") from sdk
        return await FakeLLMGateway(embedding_dimensions=DIM).embed(texts)

    async def aclose(self) -> None:
        return None


@pytest.mark.parametrize("na_chamada", [1, 2])  # nos nós e na pergunta
def test_falha_do_provedor_nao_encadeia_o_erro_do_sdk(
    monkeypatch: pytest.MonkeyPatch, na_chamada: int
) -> None:
    # item 2: o traceback encadeado mostraria o corpo do erro, com o texto (o Treinamento)
    marcador = "MARCADOR-CONFIDENCIAL-DO-TREINAMENTO"
    cli, planos, _ = _cli(monkeypatch, gateway=_GatewayQueFalha(na_chamada), texto=marcador)
    with pytest.raises(SystemExit) as erro:
        cli.main(["embeddings", "--env", "development", "--carregar"])
    assert marcador not in str(erro.value)
    assert erro.value.__cause__ is None
    assert erro.value.__suppress_context__ is True
    assert _escritas(planos) == []


def test_ambiente_ou_indice_divergente_aborta_antes_do_provedor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # item 4: variáveis de staging com --env development nem leem o grafo
    cli, planos, _ = _cli(monkeypatch, app_env="staging")
    with pytest.raises(SystemExit, match="staging"):
        cli.main(["embeddings", "--env", "development", "--carregar"])
    assert planos == []
    # índice do destino com outra dimensão: aborta depois da leitura, antes do provedor
    for errado in ([{**INDICES[0], "dimensoes": 1536}, *INDICES[1:]], INDICES[1:],
                   [{**INDICES[0], "state": "POPULATING"}, *INDICES[1:]]):  # fmt: skip
        cli, planos, criados = _cli(monkeypatch, indices=errado)
        with pytest.raises(SystemExit, match="índice"):
            cli.main(["embeddings", "--env", "development", "--carregar"])
        assert ([p["modo"] for p in planos], criados) == (["consulta"], [])


@pytest.mark.parametrize("lote", ["0", "-1"])
def test_lote_nao_positivo_e_recusado_antes_de_qualquer_acesso(
    monkeypatch: pytest.MonkeyPatch, lote: str
) -> None:
    # item 5: antes, --lote -1 consumia o gateway, não gravava e dizia carregado=true
    cli, planos, criados = _cli(monkeypatch, gateway=FakeLLMGateway(embedding_dimensions=DIM))
    with pytest.raises(SystemExit):
        cli.main(["embeddings", "--env", "development", "--carregar", "--lote", lote])
    assert (planos, criados) == ([], [])


async def test_dimensao_errada_do_provedor_chega_com_lote_e_dimensoes() -> None:
    from irpf_ai.llm.errors import LLMEmbeddingDimensionError

    class _Dim:
        async def embed(self, texts: Any, **_: Any) -> Any:
            raise LLMEmbeddingDimensionError(lote=2, esperado=DIM, recebido=(DIM - 1,))

    lista, _ = emb.pendentes(_registros(t1="Um trecho."), modelo=MODELO, dimensoes=DIM,
                             pseudonimizar=_pseudo)  # fmt: skip
    with pytest.raises(emb.DimensaoError) as erro:
        await emb.vetorizar(_Dim(), lista, dimensoes=DIM)  # type: ignore[arg-type]
    assert (erro.value.lote, erro.value.esperado, erro.value.recebido) == (2, DIM, (DIM - 1,))
    assert erro.value.__cause__ is None


@pytest.mark.parametrize("pendente", [True, False])
def test_dimensao_errada_na_pergunta_da_rota_diz_lote_e_dimensoes(
    monkeypatch: pytest.MonkeyPatch, pendente: bool
) -> None:
    """Revisão do Lince (#195, rodada 2): a dimensão errada na pergunta da rota chega ao
    diagnóstico com o lote e as dimensões, também sem nó pendente, e nada é gravado."""
    from irpf_ai.llm.errors import LLMEmbeddingDimensionError

    class _PerguntaErrada:
        def __init__(self) -> None:
            self.chamadas = 0

        async def embed(self, texts: Any, **_: Any) -> Any:
            self.chamadas += 1
            if len(texts) == 1 and texts[0] == emb.PERGUNTA_PADRAO:
                raise LLMEmbeddingDimensionError(lote=1, esperado=DIM, recebido=(DIM - 1,))
            return await FakeLLMGateway(embedding_dimensions=DIM).embed(texts)

        async def aclose(self) -> None:
            return None

    cli, planos, _ = _cli(monkeypatch, gateway=_PerguntaErrada())
    if not pendente:
        monkeypatch.setattr(emb, "pendentes", lambda *_a, **_k: ([], {}))
    with pytest.raises(SystemExit) as erro:
        cli.main(["embeddings", "--env", "development", "--carregar"])
    assert f"lote 1, esperado {DIM}, recebido [{DIM - 1}]" in str(erro.value)
    assert "pergunta" in str(erro.value)
    assert erro.value.__cause__ is None
    assert _escritas(planos) == []
