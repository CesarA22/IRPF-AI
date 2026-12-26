"""As escolhas da rota vetorial num Redis de verdade (#284): o prazo, a limpeza, a concorrência e o que
fica gravado. O provedor e o grafo são falsos, e os textos, sintéticos.

O Redis é um container só deste módulo, e as chaves de cada teste têm um prefixo único: o comando de
limpeza não alcança nada de outra execução.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from pydantic import SecretStr
from redis.asyncio import Redis

from irpf_ai.agents.answer import limpar_escolhas
from irpf_ai.core.config import Settings
from irpf_ai.llm import RedisLLMCache
from irpf_ai.llm import cache as cache_do_gateway
from tests.unit.agents.test_escolha_estavel import SIM, Indeciso, Rota
from tests.unit.agents.test_vetorial import citacoes, no, selecao

pytestmark = pytest.mark.integration

P1, P2 = "Posso abater a despesa sintética?", "E a despesa sem recibo?"
Q1, Q2, Q3 = (f"rfb:perguntao-2026:q{n}" for n in (1, 2, 3))


@pytest.fixture
def ajustes(settings: Settings, redis_exclusivo: str) -> Settings:
    return settings.model_copy(update={"redis_url": SecretStr(redis_exclusivo)})


@pytest.fixture
def prefixo(monkeypatch: pytest.MonkeyPatch) -> str:
    """Começam por ele todas as chaves deste teste, as do gateway e as que o comando procura."""
    unico = f"teste:{uuid.uuid4().hex}:"
    monkeypatch.setattr(cache_do_gateway, "KEY_PREFIX", unico + cache_do_gateway.KEY_PREFIX)
    return unico


@pytest.fixture
async def redis(ajustes: Settings, prefixo: str) -> AsyncIterator[Redis]:
    cliente = Redis.from_url(ajustes.redis_url.get_secret_value())
    yield cliente
    if minhas := await cliente.keys(f"{prefixo}*"):
        await cliente.delete(*minhas)
    assert await cliente.keys("*") == [], "o teste gravou fora do prefixo dele"
    await cliente.aclose()


async def test_a_escolha_vence_no_prazo_configurado(
    ajustes: Settings, redis: Redis, prefixo: str
) -> None:
    curto = ajustes.model_copy(update={"rota_vetorial_cache_ttl_s": 2})
    rota = Rota(curto, Indeciso([selecao("A"), selecao("B")], [SIM]), RedisLLMCache(redis))

    assert [citacoes(await rota.perguntar()) for _ in range(2)] == [["Um."]] * 2
    escolhas = await redis.keys(f"{prefixo}irpf:llm:v1:escolha:*")
    [vetor] = set(await redis.keys("*")) - set(escolhas)
    assert [0 < await redis.pttl(chave) <= 2000 for chave in escolhas] == [True, True]
    assert await redis.ttl(vetor) > 29 * 24 * 3600  # o prazo geral do gateway não mudou

    async with asyncio.timeout(10):
        while await redis.exists(*escolhas):  # noqa: ASYNC110 - quem apaga é o Redis
            await asyncio.sleep(0.05)
    assert citacoes(await rota.perguntar()) == ["Dois."]  # o modelo leu de novo
    await rota.fechar()


@pytest.mark.parametrize(
    ("argumentos", "saem"),
    [
        (["--pergunta", P1], ["P1 seleção", "P1 juiz"]),
        (["--trecho", f"Dispositivo:{Q2}"], ["P1 seleção", "P2 seleção", "P2 juiz"]),
        (["--trecho", Q1], ["P1 seleção", "P1 juiz"]),
        (["--pergunta", P1, "--trecho", Q1], ["P1 seleção", "P1 juiz"]),
        (["--pergunta", P1, "--trecho", Q2], ["P1 seleção"]),
        (["--pergunta", P1, "--trecho", Q3], []),
        (["--pergunta", P1.rstrip("?")], []),
        (["--trecho", Q1[:-1]], []),
        (["--todas"], ["P1 seleção", "P1 juiz", "P2 seleção", "P2 juiz"]),
    ],
)
async def test_a_limpeza_apaga_so_o_que_foi_pedido_e_vale_na_pergunta_seguinte(
    ajustes: Settings, redis: Redis, prefixo: str, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str], argumentos: list[str], saem: list[str],
) -> None:  # fmt: skip
    monkeypatch.setattr(limpar_escolhas, "get_settings", lambda: ajustes)
    rota = Rota(ajustes, Indeciso([selecao("A")], [SIM]), RedisLLMCache(redis))
    um, dois, tres = no(1, "Um."), no(2, "Dois."), no(3, "Três.")
    # O modelo lê dois textos em cada pergunta, e o juiz, só o primeiro. O segundo de P1 é o de P2.
    perguntas = [("P1", P1, [um, dois]), ("P2", P2, [dois, tres])]
    nomes = [
        "irpf:explicacao:v1:x",
        "chat:conv:x",
        f"irpf:llm:v1:{'0' * 64}",
        "irpf:llm:v1:escolha2:x",
    ]
    outras = [prefixo + nome for nome in nomes]
    await redis.mset(dict.fromkeys(outras, "x"))
    chaves: dict[str, bytes] = {}
    for nome, pergunta, rota.nos in perguntas:
        antes = set(await redis.keys("*"))
        await rota.perguntar(pergunta)
        for chave in set(await redis.keys("*")) - antes:
            valor = await redis.get(chave)
            tipo = {b'{"situ': "seleção", b'{"pare': "juiz"}.get(valor[:6], "vetor")
            chaves[f"{nome} {tipo}"] = chave
    assert len(chaves) == 6
    capsys.readouterr()  # os logs das perguntas

    assert await asyncio.to_thread(limpar_escolhas.main, argumentos) == 0

    assert set(await redis.keys("*")) == {k.encode() for k in outras} | {
        chave for nome, chave in chaves.items() if nome not in saem
    }
    contagem, *dica = capsys.readouterr().out.splitlines()
    assert contagem == (f"{len(saem)} leituras apagadas" if len(saem) != 1 else "1 leitura apagada")
    assert bool(dica) == (not saem)
    # No mesmo processo, sem reiniciar: o modelo lê de novo só o que saiu.
    rota.provedor.leituras.clear()
    for _, pergunta, rota.nos in perguntas:
        await rota.perguntar(pergunta)
    tipos = ["Selecao" if "seleção" in nome else "Pareceres" for nome in saem]
    assert sorted(rota.provedor.leituras) == sorted(tipos)
    await rota.fechar()


async def test_de_gravacoes_simultaneas_vale_uma_so(redis: Redis, prefixo: str) -> None:
    chave, nova = f"{prefixo}x", f"{prefixo}y"
    gravacoes = [RedisLLMCache(redis).add_many({chave: b"%d" % i}, 60) for i in range(20)]

    achados = await asyncio.gather(*gravacoes)

    vale = await redis.get(chave)
    assert sorted(achados, key=len) == [{}] + [{chave: vale}] * 19
    assert await RedisLLMCache(redis).add_many({chave: b"outra", nova: b"nova"}, 9999) == {
        chave: vale
    }
    assert (await redis.get(nova), await redis.ttl(chave) <= 60) == (b"nova", True)


async def test_a_pergunta_e_os_textos_nao_vao_para_o_cache_do_gateway(
    ajustes: Settings, redis: Redis
) -> None:
    rota = Rota(ajustes, Indeciso([selecao("A")], [SIM]), RedisLLMCache(redis))
    rota.nos = [no(1, "Norma sigilosa.", tipo="manual_interno", id="cp:treinamento:s1")]

    assert citacoes(await rota.perguntar(P1)) == ["Norma sigilosa."]

    chaves = await redis.keys("*")
    assert len(chaves) == 3  # o vetor, a seleção e o juiz
    gravado = b"\n".join([*chaves, *await redis.mget(chaves)]).lower()
    # O que o modelo leu (a pergunta, o rótulo e o texto), o que ele escreveu e o id do texto.
    lido = f"{P1} Manual da Receita Deduções Título 1? Norma sigilosa. palavras do modelo"
    palavras = [x.strip("?.") for x in lido.lower().split() if len(x) > 4] + ["cp:treinamento"]
    assert [x for x in palavras if x.encode() in gravado] == []
    await rota.fechar()
