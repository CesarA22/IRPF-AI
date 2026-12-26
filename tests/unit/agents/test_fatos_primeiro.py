"""Fatos primeiro no stream, explicação depois (#198): o que sai, em que ordem, e o que a tela
pode supor sobre o `done` depois de um `facts`."""

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from irpf_ai.agents.answer import agent, explicacao
from irpf_ai.agents.answer.agent import AgenteRespostas, _Abstencao
from irpf_ai.agents.answer.cache import CacheExplicacao
from irpf_ai.agents.answer.explicacao import (
    MAX_AFIRMACOES,
    PREFIXO_OMISSAO,
    TEXTO_OMISSAO,
    AfirmacaoGerada,
    ExplicacaoGerada,
)
from irpf_ai.agents.answer.telemetria import telemetria_do_turno
from irpf_ai.agents.contract import (
    AgentEvent,
    AnswerResult,
    Citation,
    ClaimOut,
    VerificationStep,
)
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoConversas, NoMemory
from irpf_ai.core.config import Settings
from irpf_ai.llm import FakeLLMGateway, LLMQuotaError, LLMTimeoutError, LLMUnavailableError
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
from tests.unit.agents.test_explicacao import (
    CPF_SINTETICO,
    FATO_IMOVEL,
    Relogio,
    _agente,
    _fake,
    _fato,
    _req,
    _sem_cpf,
)  # fmt: skip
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


async def test_defeito_nosso_nao_zera_a_sequencia_de_falhas_do_provedor(
    settings: Settings,
) -> None:
    """503, 503, geração que responde seguida de um defeito nosso, 503: são 3 falhas seguidas do
    provedor, e a pausa abre (Coruja no #300)."""
    fora = LLMUnavailableError("503")
    fake = FakeLLMGateway({"agente.explicacao": fora, "agente.juiz": RuntimeError("defeito nosso")})
    ag = _agente(settings, fake)
    abertos = []
    for resposta in (fora, fora, _gerada(PROSA), fora):
        fake.responses["agente.explicacao"] = resposta
        r = resultado(await rodar(ag, requisicao()))
        assert not r.abstained
        abertos.append(ag._disjuntor.aberto())
    assert abertos == [False, False, False, True]
    chamadas = len(fake.calls)

    await rodar(ag, requisicao())

    assert len(fake.calls) == chamadas


async def test_defeito_nosso_na_sonda_nao_a_da_por_boa_nem_a_prende(settings: Settings) -> None:
    relogio = Relogio()
    fake = FakeLLMGateway({"agente.explicacao": LLMQuotaError("sem crédito"),
                           "agente.juiz": RuntimeError("defeito nosso")})  # fmt: skip
    ag = _agente(settings, fake, relogio=relogio)
    await rodar(ag, _req(relogio))
    relogio.agora += settings.explicacao_disjuntor_s + 1
    fake.responses["agente.explicacao"] = _gerada(PROSA)
    r = resultado(await rodar(ag, _req(relogio)))  # a sonda, com o defeito
    assert telemetria_do_turno(r).prosa.omitida == "falha_interna"
    assert not ag._disjuntor.aberto()  # a próxima pergunta pode sondar

    fake.responses["agente.explicacao"] = LLMTimeoutError("demorou")
    await rodar(ag, _req(relogio))

    assert ag._disjuntor.aberto()  # uma falha bastou: a pausa não tinha fechado


async def test_quem_sai_durante_a_sonda_devolve_o_bilhete(settings: Settings) -> None:
    """A pessoa fecha a página com a explicação no ar, e ela era a sonda: a próxima pode sondar."""
    relogio, entrou = Relogio(), asyncio.Event()

    class Preso(FakeLLMGateway):
        async def generate_structured(self, **_: Any) -> Any:
            entrou.set()
            await asyncio.Event().wait()

    ag = _agente(settings, FakeLLMGateway({"agente.explicacao": LLMQuotaError("sem crédito")}),
                 relogio=relogio)  # fmt: skip
    await rodar(ag, _req(relogio))
    relogio.agora += settings.explicacao_disjuntor_s + 1
    ag._gateway = Preso({})
    async with asyncio.timeout(5):
        sonda = asyncio.create_task(rodar(ag, _req(relogio)))
        await entrou.wait()
        assert ag._disjuntor.permitir() is None
        sonda.cancel()
        with pytest.raises(asyncio.CancelledError):
            await sonda
    ag._gateway = _fake(PROSA, [2])

    r = resultado(await rodar(ag, _req(relogio)))

    assert r.claims[0].origem == "llm"
    assert not ag._disjuntor.aberto()


@pytest.mark.parametrize("quando", ["antes dos fatos", "na espera"])
async def test_sem_tempo_para_a_explicacao(settings: Settings, quando: str) -> None:
    """Quando já se sabe que ela não cabe, a tela não reserva o espaço do resumo."""
    relogio, fake = Relogio(), _fake(PROSA, [2])
    ag = _agente(settings, fake, relogio=relogio)
    req = _req(relogio)
    if quando == "antes dos fatos":
        relogio.agora += 7.0  # de 8 s: não cabem a geração e o juiz
    eventos = []
    async for evento in ag.answer(req):
        eventos.append(evento)
        if evento.type == "facts":
            relogio.agora += 7.0

    r = resultado(eventos)
    assert ("facts" in _tipos(eventos)) == (quando == "na espera")
    assert ("gerando" in [e.stage for e in eventos if e.type == "status"]) == (
        quando == "na espera"
    )
    assert telemetria_do_turno(r).prosa.omitida == "sem_tempo"
    assert [c.origem for c in r.claims] == ["codigo", "codigo"]
    assert fake.calls == []
    assert ag._disjuntor.permitir() is not None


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
    assert (r.erro, r.defeito) == (None, True)  # não é do provedor: o disjuntor não conta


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


@pytest.mark.parametrize("cpf", CPF_SINTETICO)
@pytest.mark.parametrize("falha", ["ausente", "rejeitada", "não aprovada", "consulta vazia"])
def test_cpf_no_que_falhou_nao_chega_ao_navegador(settings: Settings, falha: str, cpf: str) -> None:
    """A trilha da abstenção diz qual ref falhou, e a ref leva o id do nó (Coruja no #300)."""
    ferramenta = FerramentaFalsa(apontamento=falha == "não aprovada")
    ferramenta.citado = f"TipoItem:TI-{cpf}"
    grafo = GrafoFalso()
    if falha == "ausente":
        grafo.inexistentes = {ferramenta.citado}
    elif falha == "consulta vazia":

        async def vazia(consultas: Any, _: Any) -> Any:
            c = consultas.registrar(rota="ferramenta", ferramenta="f", cypher="MATCH", params={},
                                    linhas=[], refs_por_linha=[], latency_ms=1.0)  # fmt: skip
            return ferramenta.resultado([c], vazio_motivo=f"não há tipo “{cpf}”")

        ferramenta.executar = vazia  # type: ignore[method-assign]
    else:
        grafo.status = {ferramenta.citado: "rejeitado" if falha == "rejeitada" else "proposto"}
    fake = _fake(PROSA, [2])
    corpo = _sse(settings, AgenteRespostas(
        grafo, settings, ferramentas={ferramenta.nome: ferramenta}, gateway=fake
    ))  # fmt: skip

    assert _sem_cpf(corpo)
    final = _frames(corpo)[-1]["result"]
    assert (final["abstention_reason"], final["verification"]) == ("entrada_com_pii", [])
    assert "Motivo: os dados encontrados contêm um CPF em claro." in final["answer"]
    assert '"facts"' not in corpo
    assert fake.calls == []


@pytest.mark.parametrize("onde", ["detalhe", "detalhe do passo", "ref do passo", "proposta",
                                  "citação"])  # fmt: skip
def test_a_abstencao_nunca_leva_cpf_venha_de_onde_vier(settings: Settings, onde: str) -> None:
    def se(campo: str, limpo: str = "limpo") -> str:
        return f"lido: {CPF_SINTETICO[0]}" if campo == onde else limpo

    ref = "TipoItem:TI-IMOVEL"
    refs = [f"TipoItem:TI-{CPF_SINTETICO[1]}"] if onde == "ref do passo" else []
    abstencao = _Abstencao(
        "fonte_nao_aprovada",
        se("detalhe"),
        passos=[VerificationStep(camada=1, regra="r", ok=False, detalhe=se("detalhe do passo"),
                                 refs=refs)],
        propostas=[ClaimOut(texto=se("proposta"), citacoes=[ref], natureza="fato_grafo",
                            origem="codigo", sinalizacoes=["proposto"])],
        citacoes=[Citation(ref=ref, label="TipoItem", status="proposto", texto=se("citação"))],
    )  # fmt: skip
    r = _agente(settings, None)._abstencao(abstencao, [], [], {}, None, [])

    assert _sem_cpf(r.model_dump_json())
    assert (r.abstained, r.abstention_reason) == (True, "entrada_com_pii")
    assert (r.verification, r.claims, r.citations) == ([], [], [])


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


def _sse(settings: Settings, ag: AgenteRespostas) -> str:
    """O corpo que o navegador recebe do `/v1/chat`, no perfil público."""
    app = create_app(
        settings,
        answer_agent=ag,
        chat_memory=NoMemory(),
        chat_audit=NoAudit(),
        chat_conversas=NoConversas(),
    )
    with TestClient(liberar_sessao(app)) as cliente:
        return cliente.post("/v1/chat", json={"question": PERGUNTA}).text


def test_sse_leva_os_fatos_antes_da_explicacao(settings: Settings) -> None:
    eventos = _frames(_sse(settings, _agente(settings, _fake(PROSA, [2]))))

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
