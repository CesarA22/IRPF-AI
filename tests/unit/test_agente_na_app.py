"""Seleção e ciclo de vida do agente de respostas na app (ANSWER_AGENT)."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from irpf_ai.agents.answer.agent import AgenteRespostas
from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.app import create_app
from irpf_ai.api.readiness import agent_check
from irpf_ai.core.config import Settings
from tests.conftest import TEST_ENV


def test_padrao_e_o_agente_real(settings: Settings) -> None:
    assert settings.answer_agent == "real"
    with TestClient(create_app(settings)) as client:
        assert isinstance(client.app.state.answer_agent, AgenteRespostas)  # type: ignore[attr-defined]


def test_stub_so_quando_configurado_em_local_ou_teste(settings: Settings) -> None:
    stub = settings.model_copy(update={"answer_agent": "stub"})
    with TestClient(create_app(stub)) as client:
        assert isinstance(client.app.state.answer_agent, StubAnswerAgent)  # type: ignore[attr-defined]


@pytest.mark.parametrize("ambiente", ["development", "staging", "production"])
def test_stub_fora_de_local_e_teste_nao_sobe(ambiente: str) -> None:
    valores = {**TEST_ENV, "app_env": ambiente, "answer_agent": "stub"}
    with pytest.raises(ValidationError, match="ANSWER_AGENT=stub"):
        Settings(_env_file=None, **valores)  # type: ignore[arg-type]


def test_agente_injetado_vence_a_configuracao(settings: Settings) -> None:
    injetado = StubAnswerAgent()
    with TestClient(create_app(settings, answer_agent=injetado)) as client:
        assert client.app.state.answer_agent is injetado  # type: ignore[attr-defined]


def test_desligamento_espera_as_gravacoes_do_agente_real(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    esperas: list[str] = []

    async def aguardar(self: AgenteRespostas) -> None:
        esperas.append("ok")

    monkeypatch.setattr(AgenteRespostas, "aguardar_segundo_plano", aguardar)
    with TestClient(create_app(settings)):
        assert esperas == []
    assert esperas == ["ok"]


async def test_check_do_agente_no_ready(settings: Settings) -> None:
    await agent_check(StubAnswerAgent(), settings)()  # stub em teste: ok
    with pytest.raises(RuntimeError, match="não montado"):
        await agent_check(None, settings)()
    # Defesa extra: mesmo que a config deixasse passar, o /ready acusa o stub fora de teste.
    producao = settings.model_copy(update={"app_env": "production"})
    with pytest.raises(RuntimeError, match="fora de local/test"):
        await agent_check(StubAnswerAgent(), producao)()


def test_o_agente_so_tem_gateway_com_a_openai_configurada_e_algo_que_o_use(
    settings: Settings,
) -> None:
    from pydantic import SecretStr

    from irpf_ai.llm import OpenAIGateway

    with TestClient(create_app(settings)) as client:  # sem OPENAI_*
        assert client.app.state.answer_agent._gateway is None  # type: ignore[attr-defined]

    com_openai = settings.model_copy(update={"openai_api_key": SecretStr("sk-teste"),
                                             "openai_model_fast": "modelo-rapido"})  # fmt: skip
    with TestClient(create_app(com_openai)) as client:
        assert isinstance(client.app.state.answer_agent._gateway, OpenAIGateway)  # type: ignore[attr-defined]

    # A explicação e a rota vetorial dividem o gateway: ele só some com as duas desligadas.
    for explicacao, rota in (("off", "on"), ("on", "off"), ("off", "off")):
        campos = {"explicacao_llm": explicacao, "rota_vetorial": rota}
        with TestClient(create_app(com_openai.model_copy(update=campos))) as client:
            gateway = client.app.state.answer_agent._gateway  # type: ignore[attr-defined]
            assert (gateway is None) is (explicacao == rota)


def test_disjuntor_compartilhado_e_titulo_llm_independente(settings: Settings) -> None:
    """#100: o mesmo disjuntor no agente e no título; TITULO_LLM e EXPLICACAO_LLM separados."""
    from pydantic import SecretStr

    com_openai = settings.model_copy(update={"openai_api_key": SecretStr("sk-teste"),
                                             "openai_model_fast": "modelo-rapido"})  # fmt: skip
    with TestClient(create_app(com_openai)) as client:
        estado = client.app.state  # type: ignore[attr-defined]
        assert estado.answer_agent._disjuntor is estado.disjuntor_llm
        assert estado.chat._titulador._disjuntor is estado.disjuntor_llm
        assert estado.chat._titulador._gateway is not None

    sem_llm = com_openai.model_copy(update={"explicacao_llm": "off", "rota_vetorial": "off"})
    with TestClient(create_app(sem_llm)) as client:
        estado = client.app.state  # type: ignore[attr-defined]
        assert estado.answer_agent._gateway is None
        assert estado.chat._titulador._gateway is not None  # o título segue ligado

    sem_titulo = com_openai.model_copy(update={"titulo_llm": "off"})
    with TestClient(create_app(sem_titulo)) as client:
        estado = client.app.state  # type: ignore[attr-defined]
        assert estado.chat._titulador._gateway is None
        assert estado.answer_agent._gateway is not None  # a explicação segue ligada
