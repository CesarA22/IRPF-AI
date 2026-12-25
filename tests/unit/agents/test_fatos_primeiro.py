"""Fatos primeiro no stream, explicação depois (#198): o que sai, em que ordem, e o que a tela
pode supor sobre o `done` depois de um `facts`."""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from irpf_ai.agents.answer import agent, explicacao
from irpf_ai.agents.answer.agent import AgenteRespostas
from irpf_ai.agents.answer.cache import CacheExplicacao
from irpf_ai.agents.answer.explicacao import (
    MAX_AFIRMACOES,
    PREFIXO_OMISSAO,
    TEXTO_OMISSAO,
    AfirmacaoGerada,
    ExplicacaoGerada,
)
from irpf_ai.agents.answer.telemetria import telemetria_do_turno
from irpf_ai.agents.contract import AgentEvent, AnswerResult, VerificationStep
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoConversas, NoMemory
from irpf_ai.core.config import Settings
from irpf_ai.llm import FakeLLMGateway, LLMQuotaError, LLMTimeoutError
from tests.conftest import liberar_sessao
from tests.unit.agents.test_agente import (
    PERGUNTA,
    FerramentaFalsa,
    GrafoFalso,
    RedisFalso,
    requisicao,
    resultado,
    rodar,
)  # fmt: skip
from tests.unit.agents.test_explicacao import CPF_SINTETICO, FATO_IMOVEL, _agente, _fake, _fato
from tests.unit.test_chat_done_publico import _frames

PROSA = "O imóvel aparece em {F2.v2} dossiê, o CT-001."
ANTES = ["status", "status", "status", "citations", "verification"]


def _tipos(eventos: list[AgentEvent]) -> list[str]:
    """Os tipos, com os pedaços de texto seguidos contados como um."""
    tipos = [e.type for e in eventos]
    return [t for i, t in enumerate(tipos) if not (t == "token" and tipos[i - 1] == "token")]


def _um(eventos: list[AgentEvent], tipo: str) -> Any:
    [evento] = [e for e in eventos if e.type == tipo]
    return evento


def _texto(eventos: list[AgentEvent]) -> str:
    return "".join(e.text for e in eventos if e.type == "token")


async def test_fatos_saem_antes_da_primeira_chamada_ao_llm(settings: Settings) -> None:
    fake = _fake(PROSA, [2])
    chamadas: dict[str, int] = {}
    eventos = []
    async for evento in _agente(settings, fake).answer(requisicao()):
        eventos.append(evento)
        chamadas[evento.type] = len(fake.calls)

    assert _tipos(eventos) == [*ANTES, "facts", "status", "token", "done"]
    assert [e.stage for e in eventos if e.type == "status"][-1] == "gerando"
    assert chamadas["facts"] == 0  # nada esperou pelo LLM
    assert chamadas["token"] == chamadas["done"] == 2  # explicação e juiz


async def test_done_so_acrescenta_a_explicacao_acima_dos_fatos(settings: Settings) -> None:
    eventos = await rodar(_agente(settings, _fake(PROSA, [2])), requisicao())

    r, fatos = resultado(eventos), _um(eventos, "facts")
    assert [c.origem for c in r.claims] == ["llm", "codigo", "codigo"]
    assert r.claims[1:] == fatos.claims
    assert r.tables == fatos.tables
    assert r.citations == _um(eventos, "citations").citations  # a numeração das fontes não muda
    assert r.answer.startswith(f"**Resumo:** {r.claims[0].texto}\n\n- ")
    assert _texto(eventos) == r.answer  # os `token` somados continuam dando a resposta
    # A verificação que saiu com os fatos é a deles; a do `done` ganha os passos do juiz.
    dos_fatos = _um(eventos, "verification")
    assert dos_fatos.confidence == 1.0
    assert dos_fatos.confidence_components == {
        k: 1.0 for k in r.confidence_components if not k.startswith("e")
    }
    assert {p.camada for p in dos_fatos.steps} == {1}
    assert r.confidence == 0.9
    assert r.verification[: len(dos_fatos.steps)] == dos_fatos.steps
    assert any(p.regra == "juiz" for p in r.verification)
    assert 0 <= r.latency_ms["fatos"] <= r.latency_ms["total"]


def _sem_llm(settings: Settings) -> Any:
    return _agente(settings, None)


def _desligada(settings: Settings) -> Any:
    return _agente(settings.model_copy(update={"explicacao_llm": "off"}), _fake(PROSA, [2]))


def _em_pausa(settings: Settings) -> Any:
    ag = _agente(settings, _fake(PROSA, [2]))
    bilhete = ag._disjuntor.permitir()
    ag._disjuntor.concluir(bilhete, chamou=True, erro=LLMQuotaError)
    assert ag._disjuntor.aberto()
    return ag


@pytest.mark.parametrize("montar", [_sem_llm, _desligada, _em_pausa])
async def test_sem_explicacao_a_gerar_a_sequencia_e_a_de_sempre(
    settings: Settings, montar: Callable[[Settings], Any]
) -> None:
    eventos = await rodar(montar(settings), requisicao())

    assert _tipos(eventos) == [*ANTES, "token", "done"]
    assert _texto(eventos) == resultado(eventos).answer


@pytest.mark.parametrize("frase", [PROSA, "O imóvel aparece em 3 dossiês."])
async def test_explicacao_guardada_sai_de_uma_vez(settings: Settings, frase: str) -> None:
    """Prosa aprovada ou decisão de não explicar: o `done` vem em seguida, e a tela não precisa
    reservar o espaço do resumo."""
    ag = _agente(settings, _fake(frase, [2]), cache=CacheExplicacao(RedisFalso(), ttl_s=60))
    primeira = await rodar(ag, requisicao(rid="r1"))
    await ag.aguardar_segundo_plano()

    segunda = await rodar(ag, requisicao(rid="r2"))

    assert "facts" in _tipos(primeira)
    assert resultado(segunda).cache.hit
    assert _tipos(segunda) == [*ANTES, "token", "done"]
    assert _texto(segunda) == resultado(primeira).answer


async def test_abstencao_nao_tem_fatos(settings: Settings) -> None:
    eventos = await rodar(_agente(settings, _fake(PROSA, [2])), requisicao("Qual a cor do céu?"))

    assert resultado(eventos).abstained
    assert _tipos(eventos) == ["status", "verification", "token", "done"]


def _gerada(texto: str) -> ExplicacaoGerada:
    return ExplicacaoGerada(afirmacoes=[AfirmacaoGerada(texto=texto, fatos=[2])], abstencao=None)


@pytest.mark.parametrize(
    "explicacao",
    [LLMQuotaError("sem crédito"), LLMTimeoutError("demorou"), RuntimeError("defeito nosso"),
     ExplicacaoGerada(afirmacoes=[], abstencao="não dá"),
     _gerada("O imóvel aparece em 3 dossiês."),
     _gerada(f"O titular {CPF_SINTETICO[0]} tem {{F2.v1}} item.")],
)  # fmt: skip
async def test_sem_frase_aprovada_o_done_repete_os_fatos(
    settings: Settings, explicacao: Any
) -> None:
    fake = _fake("", [2], explicacao=explicacao)
    eventos = await rodar(_agente(settings, fake), requisicao())

    r, fatos = resultado(eventos), _um(eventos, "facts")
    assert not r.abstained
    assert (r.claims, r.tables) == (fatos.claims, fatos.tables)
    assert r.answer == _texto(eventos)
    assert "Resumo" not in r.answer
    assert r.confidence == _um(eventos, "verification").confidence
    assert "defeito nosso" not in r.model_dump_json()  # o texto do erro fica só no log


async def test_defeito_no_meio_da_explicacao_nao_vira_erro_nem_esconde_o_custo(
    settings: Settings,
) -> None:
    """A tela conta com isto (#198): depois do `facts`, falha da explicação termina em `done`."""
    gerada = _gerada(PROSA)
    fake, redis = (
        FakeLLMGateway({"agente.explicacao": gerada, "agente.juiz": RuntimeError("defeito nosso")}),
        RedisFalso(),
    )
    ag = _agente(settings, fake, cache=CacheExplicacao(redis, ttl_s=60))
    r = resultado(await rodar(ag, requisicao()))
    await ag.aguardar_segundo_plano()

    assert [c.origem for c in r.claims] == ["codigo", "codigo"]
    assert r.verification[-1].detalhe == PREFIXO_OMISSAO + TEXTO_OMISSAO["falha_interna"]
    assert next(c.prompt_id for c in r.usage_calls or []) == "agente.explicacao"
    assert telemetria_do_turno(r).prosa.omitida == "falha_interna"
    assert redis.dados == {}  # passageira: a próxima pergunta tenta de novo
    assert not ag._disjuntor.aberto()  # o provedor respondeu


async def test_defeito_depois_de_uma_frase_aprovada_nao_deixa_parte_da_explicacao(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def quebra(*args: Any) -> None:
        r = args[5]
        r.claims.append(_fato(FATO_IMOVEL, "Consulta:1"))
        r.componentes["e0.s"] = 0.9
        raise RuntimeError("defeito nosso")

    monkeypatch.setattr(explicacao, "_camada_2", quebra)
    r = await explicacao.explicar(
        _fake("O imóvel aparece em {F1.v2} dossiê, o CT-001.", [1]),
        pergunta="p", fatos=[_fato(FATO_IMOVEL, "Consulta:1")],
        restante_s=lambda: 10.0, limiar=0.7,
    )  # fmt: skip
    assert (r.claims, r.componentes, r.transitoria, len(r.usos)) == ([], {}, True, 1)
    assert r.erro is None  # não é do provedor: o disjuntor não conta


def test_teto_de_frases_e_contrato_com_a_tela() -> None:
    """A tela reserva o espaço do resumo por este número; mudar pede aviso ao web (#198)."""
    assert MAX_AFIRMACOES == 4


@pytest.mark.parametrize("onde", ["célula da tabela", "trilha"])
async def test_cpf_no_que_ia_sair_abstem_antes_de_qualquer_conteudo(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, onde: str
) -> None:
    ferramenta = FerramentaFalsa()
    if onde == "trilha":  # nenhum passo escreve CPF hoje: a guarda pega o que passar a escrever
        original = AgenteRespostas._camada_1

        def com_cpf(*args: Any, **kw: Any) -> Any:
            passos, falha = original(*args, **kw)
            detalhe = f"lido: {CPF_SINTETICO[0]}"
            return [*passos, VerificationStep(camada=1, regra="r", ok=True, detalhe=detalhe)], falha

        monkeypatch.setattr(AgenteRespostas, "_camada_1", staticmethod(com_cpf))
    else:
        ferramenta.celula = f"titular {CPF_SINTETICO[0]}"
    fake = _fake(PROSA, [2])
    ag = AgenteRespostas(
        GrafoFalso(), settings, ferramentas={ferramenta.nome: ferramenta}, gateway=fake
    )
    eventos = await rodar(ag, requisicao())

    r = resultado(eventos)
    assert (r.abstention_reason, fake.calls) == ("entrada_com_pii", [])
    assert "facts" not in _tipos(eventos)
    assert _texto(eventos) == r.answer  # só a mensagem da abstenção
    assert not any(CPF_SINTETICO[0] in e.model_dump_json() for e in eventos)


async def test_cpf_na_explicacao_tira_a_explicacao_e_nunca_vira_abstencao(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pessoa já viu os fatos: o `done` não pode trocá-los por um "não sei"."""
    respostas = iter([False, False, True])  # os fatos, a trilha deles e a explicação
    monkeypatch.setattr(agent, "_tem_cpf", lambda *_: next(respostas))
    eventos = await rodar(_agente(settings, _fake(PROSA, [2])), requisicao())

    r = resultado(eventos)
    assert not r.abstained
    assert r.claims == _um(eventos, "facts").claims
    assert r.answer == _texto(eventos)
    assert r.usage.calls == 2  # a chamada paga continua registrada


def test_sse_leva_os_fatos_antes_da_explicacao(settings: Settings) -> None:
    """O contrato como o web o recebe: pelo `/v1/chat`, no perfil público."""
    app = create_app(
        settings,
        answer_agent=_agente(settings, _fake(PROSA, [2])),
        chat_memory=NoMemory(),
        chat_audit=NoAudit(),
        chat_conversas=NoConversas(),
    )
    with TestClient(liberar_sessao(app)) as cliente:
        corpo = cliente.post("/v1/chat", json={"question": PERGUNTA}).text
    eventos = _frames(corpo)

    assert [e["type"] for e in eventos if e["type"] != "token"] == [
        "title", *ANTES, "facts", "status", "done",
    ]  # fmt: skip
    [fatos] = [e for e in eventos if e["type"] == "facts"]
    assert set(fatos) == {"type", "claims", "tables"}
    final = eventos[-1]["result"]
    assert final["claims"][-len(fatos["claims"]) :] == fatos["claims"]
    assert len(final["claims"]) == len(fatos["claims"]) + 1
    assert final["tables"] == fatos["tables"]
    assert "".join(e["text"] for e in eventos if e["type"] == "token") == final["answer"]


async def test_quem_sai_depois_dos_fatos_nao_paga_llm_nem_grava_no_cache(
    settings: Settings,
) -> None:
    fake, redis = _fake(PROSA, [2]), RedisFalso()
    ag = _agente(settings, fake, cache=CacheExplicacao(redis, ttl_s=60))
    eventos = ag.answer(requisicao())
    async for evento in eventos:
        if evento.type == "facts":
            break
    await eventos.aclose()
    await ag.aguardar_segundo_plano()

    assert fake.calls == []
    assert redis.dados == {}
    # O disjuntor não ficou com bilhete preso: a próxima resposta tem explicação.
    r: AnswerResult = resultado(await rodar(ag, requisicao(rid="r2")))
    assert r.claims[0].origem == "llm"
