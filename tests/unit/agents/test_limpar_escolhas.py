"""O comando que limpa as escolhas (#284). O que ele apaga num Redis de verdade está em
`tests/integration/test_escolhas_em_cache.py`."""

from collections.abc import Iterable
from typing import Any

import pytest
from pydantic import SecretStr

from irpf_ai.agents.answer import limpar_escolhas
from irpf_ai.agents.answer.limpar_escolhas import main
from irpf_ai.core.config import Settings
from irpf_ai.core.security import pseudonimizar_texto
from tests.unit.agents.test_agente import CPF_SINTETICO


@pytest.fixture
def pedidos(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """As marcas de cada limpeza que chegou ao Redis, onde só a pergunta tem leituras guardadas."""
    feitos: list[tuple[str, ...]] = []

    class Cache:
        async def purge(self, group: str, tags: Iterable[str]) -> int:
            feitos.append((group, *tags))
            return 3 * any(tag.startswith("pergunta:") for tag in feitos[-1])

        async def aclose(self) -> None: ...

    def from_url(*_: Any) -> Cache:
        return Cache()

    monkeypatch.setattr(limpar_escolhas.RedisLLMCache, "from_url", from_url)
    monkeypatch.setattr(limpar_escolhas, "get_settings", lambda: settings)
    return feitos


@pytest.mark.parametrize(
    "argumentos",
    [
        [],
        ["--pergunta", ""],
        ["--trecho", " "],
        ["--pergunta", "Qual?", "--trecho", ""],
        ["--todas", "--pergunta", ""],
        ["--todas", "--trecho", "rfb:q1"],
    ],
)
def test_pedido_em_branco_ou_ambiguo_nao_apaga_nada(
    pedidos: list[tuple[str, ...]], argumentos: list[str]
) -> None:
    """Uma variável vazia no shell não pode virar "apague tudo"."""
    with pytest.raises(SystemExit) as erro:
        main(argumentos)

    assert (erro.value.code, pedidos) == (2, [])


def test_a_pergunta_com_cpf_e_procurada_como_o_modelo_a_leu(
    settings: Settings, pedidos: list[tuple[str, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    pergunta = f"O CPF {CPF_SINTETICO} pode abater?"

    assert main(["--pergunta", f" {pergunta} "]) == 0

    lida = pseudonimizar_texto(pergunta, settings.pseudonimo_key)
    assert pedidos == [("escolha", f"pergunta:{lida}")]
    assert capsys.readouterr().out == "3 leituras apagadas\n"


def test_so_o_filtro_que_nao_achou_nada_pede_para_conferir(
    pedidos: list[tuple[str, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    saidas = []
    for argumentos in (["--todas"], ["--trecho", "rfb:q1"]):
        main(argumentos)
        saidas.append(capsys.readouterr().out.splitlines())

    assert pedidos == [("escolha",), ("escolha", "texto:Dispositivo:rfb:q1")]
    assert [(s[0], len(s) > 1) for s in saidas] == [
        ("0 leituras apagadas", False), ("0 leituras apagadas", True),
    ]  # fmt: skip


def test_pergunta_que_nunca_chegou_ao_modelo_e_recusada_sem_repetir_o_cpf(
    pedidos: list[tuple[str, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    errado = CPF_SINTETICO[:-1] + str((int(CPF_SINTETICO[-1]) + 1) % 10)

    with pytest.raises(SystemExit):
        main(["--pergunta", f"O CPF {errado} pode abater?"])

    assert (pedidos, errado in capsys.readouterr().err) == ([], False)


def test_redis_fora_do_ar_e_dito_sem_o_endereco(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fora = SecretStr("redis://:senha-sintetica@127.0.0.1:1/0")
    ajustes = settings.model_copy(update={"redis_url": fora})
    monkeypatch.setattr(limpar_escolhas, "get_settings", lambda: ajustes)

    assert main(["--todas"]) == 1

    erro = capsys.readouterr().err
    assert erro.startswith("não consegui falar com o Redis")
    assert "127.0.0.1" not in erro
    assert "senha" not in erro
