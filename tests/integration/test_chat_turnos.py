"""O /v1/chat grava os turnos nas conversas (#59): Postgres real, schema exclusivo."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from irpf_ai.agents.contract import (
    AgentEvent,
    AnswerRequest,
    AnswerResult,
    Citation,
    ClaimOut,
    DoneEvent,
    ErrorEvent,
    VerificationStep,
)
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.core.config import Settings
from irpf_ai.core.security import pseudonimizar_cpf, pseudonimizar_normalizando
from tests.conftest import liberar_sessao
from tests.integration.conftest import migrar_com_conta, postgres_sql
from tests.integration.test_chat_audit import _esperar_linhas

pytestmark = pytest.mark.integration

CPF = "529.982.247-25"
REF = "TipoItem:01-11"


class _Agente:
    """Responde com um done citado; com `falhar`, termina em error. Conta as chamadas."""

    def __init__(self) -> None:
        self.chamadas = 0
        self.falhar = False

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        self.chamadas += 1
        if self.falhar:
            yield ErrorEvent(code="llm_indisponivel", message="Indisponível.")
            return
        yield DoneEvent(
            result=AnswerResult(
                answer=f"Para {CPF}: existe 1 tipo de ativo.",
                claims=[
                    ClaimOut(
                        texto="Existe 1 tipo de ativo.",
                        citacoes=[REF],
                        natureza="fato_grafo",
                        origem="codigo",
                    )
                ],
                citations=[Citation(ref=REF, label="TipoItem", status="aprovado")],
                confidence=0.9,
                agent_version="teste",
            )
        )


@pytest.fixture
def banco(postgres_isolado: Settings) -> Settings:
    migrar_com_conta(postgres_isolado)
    return postgres_isolado


@pytest.fixture
def agente() -> _Agente:
    return _Agente()


@pytest.fixture
def client(banco: Settings, agente: _Agente) -> Iterator[TestClient]:
    app = create_app(banco, answer_agent=agente, chat_memory=NoMemory(), chat_audit=NoAudit())
    with TestClient(liberar_sessao(app)) as test_client:
        yield test_client


def _eventos(resposta: Any) -> list[tuple[str, dict[str, Any]]]:
    saida = []
    for frame in resposta.text.split("\n\n"):
        if frame:
            evento, dados = frame.split("\n", 1)
            saida.append((evento.removeprefix("event: "), json.loads(dados.removeprefix("data: "))))
    return saida


def test_primeiro_turno_cria_a_conversa_e_grava_as_duas_mensagens(
    client: TestClient, banco: Settings
) -> None:
    resposta = client.post("/v1/chat", json={"question": f"Quais ativos do {CPF}?"})
    conversa = resposta.headers["x-conversation-id"]

    detalhe = client.get(f"/v1/conversas/{conversa}").json()

    assert detalhe["titulo_origem"] == "provisorio"
    # Título provisório da regra do #60 (sem LLM nos testes): sem CPF e sem pseudônimo.
    assert detalhe["titulo"]
    assert CPF not in detalhe["titulo"]
    assert "<cpf:" not in detalhe["titulo"]
    user, assistant = detalhe["mensagens"]
    assert (user["papel"], user["estado"]) == ("user", "respondida")
    assert user["turno_id"] == assistant["turno_id"] == resposta.headers["x-turno-id"]
    assert assistant["afirmacoes"][0]["citacoes"] == [REF]
    assert assistant["citacoes"][0]["ref"] == REF
    assert assistant["confianca"] == 0.9
    bruto = postgres_sql(banco, "SELECT conteudo, resultado::text FROM mensagens")
    assert CPF not in repr(bruto)
    assert "52998224725" not in repr(bruto)


def test_segundo_turno_sobe_a_conversa_e_id_inexistente_e_404(
    client: TestClient, banco: Settings
) -> None:
    primeira = client.post("/v1/chat", json={"question": "primeira"})
    conversa = primeira.headers["x-conversation-id"]
    antes = client.get(f"/v1/conversas/{conversa}").json()["atualizada_em"]

    client.post("/v1/chat", json={"question": "segunda", "conversation_id": conversa})

    detalhe = client.get(f"/v1/conversas/{conversa}").json()
    assert [m["conteudo"] for m in detalhe["mensagens"] if m["papel"] == "user"] == [
        "primeira",
        "segunda",
    ]
    assert detalhe["atualizada_em"] > antes
    inexistente = client.post("/v1/chat", json={"question": "x", "conversation_id": "a" * 32})
    assert inexistente.status_code == 404
    assert inexistente.json()["error"]["code"] == "conversa_nao_encontrada"


def test_reenvio_do_mesmo_turno_reemite_sem_chamar_o_agente(
    client: TestClient, agente: _Agente, banco: Settings
) -> None:
    turno = "b" * 32
    primeira = client.post("/v1/chat", json={"question": "oi", "turno_id": turno})
    conversa = primeira.headers["x-conversation-id"]

    reenvio = client.post(
        "/v1/chat", json={"question": "oi", "conversation_id": conversa, "turno_id": turno}
    )

    assert agente.chamadas == 1
    assert [nome for nome, _ in _eventos(reenvio)] == ["citations", "verification", "token", "done"]
    assert _eventos(reenvio)[-1][1]["result"]["claims"][0]["citacoes"] == [REF]
    # A resposta gravada é reemitida no perfil público, como a original (#137).
    assert "agent_version" not in _eventos(reenvio)[-1][1]["result"]
    assert postgres_sql(banco, "SELECT count(*) FROM mensagens") == [(2,)]


def test_turno_com_erro_roda_de_novo_no_reenvio(
    client: TestClient, agente: _Agente, banco: Settings
) -> None:
    turno = "c" * 32
    agente.falhar = True
    primeira = client.post("/v1/chat", json={"question": "oi", "turno_id": turno})
    conversa = primeira.headers["x-conversation-id"]
    user = client.get(f"/v1/conversas/{conversa}").json()["mensagens"][0]
    assert (user["estado"], user["erro_codigo"]) == ("erro", "llm_indisponivel")

    agente.falhar = False
    client.post("/v1/chat", json={"question": "oi", "conversation_id": conversa, "turno_id": turno})

    mensagens = client.get(f"/v1/conversas/{conversa}").json()["mensagens"]
    assert [(m["papel"], m["estado"]) for m in mensagens] == [
        ("user", "respondida"),
        ("assistant", None),
    ]
    assert agente.chamadas == 2


def test_turno_pendente_da_409_e_vencido_e_retomado(
    client: TestClient, agente: _Agente, banco: Settings
) -> None:
    primeira = client.post("/v1/chat", json={"question": "abre a conversa"})
    conversa = primeira.headers["x-conversation-id"]
    turno = "d" * 32
    postgres_sql(
        banco,
        "INSERT INTO mensagens (conversa_id, turno_id, papel, conteudo, estado) "
        "VALUES (:c, :t, 'user', 'em curso', 'pendente')",
        {"c": conversa, "t": turno},
    )
    corpo = {"question": "em curso", "conversation_id": conversa, "turno_id": turno}

    em_andamento = client.post("/v1/chat", json=corpo)
    assert em_andamento.status_code == 409
    assert em_andamento.json()["error"]["code"] == "turno_em_andamento"

    postgres_sql(
        banco,
        "UPDATE mensagens SET criada_em = now() - interval '1 hour' WHERE turno_id = :t",
        {"t": turno},
    )
    retomado = client.post("/v1/chat", json=corpo)
    assert retomado.status_code == 200
    assert _eventos(retomado)[-1][0] == "done"


class _Titulador:
    def provisorio(self, pergunta: str) -> Any:
        from irpf_ai.agents.titulo import Titulo

        return Titulo(texto="Pergunta sobre ativos", provisorio=True, origem="regra")

    async def gerar(self, perguntas: Any, atual: Any) -> Any:
        from irpf_ai.agents.titulo import Titulo

        return Titulo(texto="Ativos do titular", provisorio=False, origem="llm")


def test_titulo_automatico_e_gravado_e_manual_nao_e_sobrescrito(
    banco: Settings, agente: _Agente
) -> None:
    app = create_app(
        banco,
        answer_agent=agente,
        chat_memory=NoMemory(),
        chat_audit=NoAudit(),
        chat_titulador=_Titulador(),
    )
    with TestClient(liberar_sessao(app)) as client:
        resposta = client.post("/v1/chat", json={"question": "quais ativos?"})
        conversa = resposta.headers["x-conversation-id"]
        titulos = [d for nome, d in _eventos(resposta) if nome == "title"]
        assert titulos[0] == {  # perfil público: sem a origem do título (#162)
            "type": "title",
            "title": "Pergunta sobre ativos",
            "provisional": True,
        }
        # O definitivo pode ficar pronto só depois do done: aí é gravado em segundo plano e o
        # cliente o vê ao reler a conversa (como o web faz depois de cada done).
        limite = time.monotonic() + 5
        titulo = client.get(f"/v1/conversas/{conversa}").json()["titulo"]
        while titulo != "Ativos do titular" and time.monotonic() < limite:
            time.sleep(0.05)
            titulo = client.get(f"/v1/conversas/{conversa}").json()["titulo"]
        assert titulo == "Ativos do titular"

        client.patch(f"/v1/conversas/{conversa}", json={"titulo": "Meu título"})
        for pergunta in ("segunda", "terceira"):  # o 3º turno reavalia, mas manual fica
            client.post("/v1/chat", json={"question": pergunta, "conversation_id": conversa})
        detalhe = client.get(f"/v1/conversas/{conversa}").json()

    assert (detalhe["titulo"], detalhe["titulo_origem"]) == ("Meu título", "manual")


# ------------------------------------------- correções da revisão do #82 (Coruja)


def test_reenvio_com_outra_pergunta_e_409_e_nao_mistura_respostas(
    client: TestClient, agente: _Agente
) -> None:
    turno = "e" * 32
    agente.falhar = True
    primeira = client.post("/v1/chat", json={"question": "pergunta A", "turno_id": turno})
    conversa = primeira.headers["x-conversation-id"]
    agente.falhar = False

    for pergunta in ("pergunta B", "pergunta A "):  # B diverge; A com espaço é a mesma (strip)
        corpo = {"question": pergunta, "conversation_id": conversa, "turno_id": turno}
        resposta = client.post("/v1/chat", json=corpo)
        if pergunta == "pergunta B":
            assert resposta.status_code == 409
            assert resposta.json()["error"]["code"] == "turno_divergente"
            assert agente.chamadas == 1  # o agente nem foi chamado
        else:
            assert _eventos(resposta)[-1][0] == "done"

    # Depois de respondida, outra pergunta no mesmo turno também não reemite a resposta de A.
    corpo = {"question": "pergunta C", "conversation_id": conversa, "turno_id": turno}
    assert client.post("/v1/chat", json=corpo).status_code == 409
    mensagens = client.get(f"/v1/conversas/{conversa}").json()["mensagens"]
    assert [(m["papel"], m["conteudo"][:10]) for m in mensagens] == [
        ("user", "pergunta A"),
        ("assistant", "Para <cpf:"),
    ]


def test_tentativa_vencida_nao_sobrescreve_a_retomada(banco: Settings) -> None:
    from sqlalchemy import text

    from irpf_ai.db.conversas import abrir_turno, concluir_turno
    from irpf_ai.db.engine import create_db_engine

    conversa, turno = "f" * 32, "a" * 32
    comum = {"conversa_id": conversa, "turno_id": turno, "pergunta": "p", "titulo_provisorio": "t",
             "dono_id": None}  # fmt: skip
    fim = {"conversa_id": conversa, "turno_id": turno, "request_id": "r"}

    async def cenario() -> list[bool]:
        engine = create_db_engine(banco)
        try:
            a = await abrir_turno(engine, nova=True, request_id="r", pendente_vence_s=3600, **comum)
            async with engine.begin() as conn:  # A venceu (o servidor "caiu" no meio)
                await conn.execute(
                    text("UPDATE mensagens SET criada_em = now() - interval '1 hour'")
                )
            # Mesmo request_id externo: só a tentativa distingue A de B.
            b = await abrir_turno(engine, nova=False, request_id="r", pendente_vence_s=60, **comum)
            assert a.tentativa is not None
            assert b.tentativa is not None
            assert a.tentativa != b.tentativa
            return [
                await concluir_turno(
                    engine, tentativa=b.tentativa, estado="respondida", erro_codigo=None,
                    resultado={"answer": "resposta de B"}, **fim,
                ),
                # A acorda tarde: nem o estado da pergunta nem a resposta de B mudam.
                await concluir_turno(
                    engine, tentativa=a.tentativa, estado="erro", erro_codigo="tempo_esgotado",
                    resultado=None, **fim,
                ),
                await concluir_turno(
                    engine, tentativa=a.tentativa, estado="respondida", erro_codigo=None,
                    resultado={"answer": "resposta de A"}, **fim,
                ),
                # A própria B também não conclui duas vezes.
                await concluir_turno(
                    engine, tentativa=b.tentativa, estado="erro", erro_codigo="x",
                    resultado=None, **fim,
                ),
            ]  # fmt: skip
        finally:
            await engine.dispose()

    assert asyncio.run(cenario()) == [True, False, False, False]
    assert postgres_sql(
        banco,
        "SELECT papel, estado, erro_codigo, conteudo FROM mensagens WHERE turno_id = :t "
        "ORDER BY id",
        {"t": turno},
    ) == [("user", "respondida", None, "p"), ("assistant", None, None, "resposta de B")]


def test_titulo_de_geracao_antiga_nao_substitui_o_mais_recente(banco: Settings) -> None:
    from irpf_ai.db.conversas import abrir_turno, atualizar, gravar_titulo
    from irpf_ai.db.engine import create_db_engine

    conversa = "9" * 31 + "a"

    async def cenario() -> list[bool]:
        engine = create_db_engine(banco)
        try:
            await abrir_turno(
                engine, conversa_id=conversa, dono_id=None, nova=True, turno_id="b" * 32,
                pergunta="p",
                request_id="r", titulo_provisorio="Provisório", pendente_vence_s=60,
            )  # fmt: skip
            gravados = [
                await gravar_titulo(
                    engine, conversa, "Assunto do 3º", "automatico", turno=3, dono_id=None
                ),
                # A geração do 1º turno, retida, termina depois: não vale mais.
                await gravar_titulo(
                    engine, conversa, "Assunto do 1º", "automatico", turno=1, dono_id=None
                ),
                # Uma nova geração do mesmo turno (retomada) ainda pode gravar.
                await gravar_titulo(
                    engine, conversa, "Assunto do 3º, v2", "automatico", turno=3, dono_id=None
                ),
            ]
            await atualizar(engine, conversa, dono_id=None, titulo="Meu", arquivada=None)
            gravados.append(
                await gravar_titulo(engine, conversa, "Depois", "automatico", turno=5, dono_id=None)
            )
            return gravados
        finally:
            await engine.dispose()

    assert asyncio.run(cenario()) == [True, False, True, False]
    assert postgres_sql(banco, "SELECT titulo, titulo_origem, titulo_turno FROM conversas") == [
        ("Meu", "manual", 3)
    ]


# ------------------------------------- conversa com id gerado pelo cliente (#141)

CONVERSA_DO_CLIENTE = "f1e2d3c4b5a6f1e2d3c4b5a6f1e2d3c4"  # gerado pelo navegador (hex de 32)
TURNO_INICIAL = "c" * 32


def _primeira(client: TestClient, **extra: Any) -> Any:
    corpo = {"question": "oi", "conversation_id": CONVERSA_DO_CLIENTE, "nova_conversa": True,
             "turno_id": TURNO_INICIAL} | extra  # fmt: skip
    return client.post("/v1/chat", json=corpo)


def _conversas(banco: Settings) -> list[Any]:
    return postgres_sql(banco, "SELECT id FROM conversas ORDER BY id")


def test_primeira_pergunta_cria_a_conversa_com_o_id_do_cliente(
    client: TestClient, banco: Settings
) -> None:
    resposta = _primeira(client)

    assert resposta.status_code == 200
    assert resposta.headers["x-conversation-id"] == CONVERSA_DO_CLIENTE
    assert resposta.headers["x-turno-id"] == TURNO_INICIAL
    assert _conversas(banco) == [(CONVERSA_DO_CLIENTE,)]
    seguinte = client.post(
        "/v1/chat", json={"question": "e agora?", "conversation_id": CONVERSA_DO_CLIENTE}
    )
    assert seguinte.status_code == 200
    assert postgres_sql(banco, "SELECT count(*) FROM mensagens WHERE papel = 'user'") == [(2,)]


def test_reenvio_da_primeira_depois_da_queda_nao_duplica_a_conversa(
    client: TestClient, agente: _Agente, banco: Settings
) -> None:
    """A rede cai antes dos cabeçalhos: o servidor respondeu, o navegador não soube. O
    reenvio com o mesmo id e o mesmo turno reemite a resposta, sem outra conversa."""
    _primeira(client)

    reenvio = _primeira(client)

    assert reenvio.status_code == 200
    assert agente.chamadas == 1
    assert _eventos(reenvio)[-1][0] == "done"
    assert _conversas(banco) == [(CONVERSA_DO_CLIENTE,)]
    assert postgres_sql(banco, "SELECT count(*) FROM mensagens") == [(2,)]


def test_reenvio_da_primeira_que_falhou_responde_de_novo_no_mesmo_lugar(
    client: TestClient, agente: _Agente, banco: Settings
) -> None:
    agente.falhar = True
    assert _eventos(_primeira(client))[-1][0] == "error"
    agente.falhar = False

    reenvio = _primeira(client)

    assert _eventos(reenvio)[-1][0] == "done"
    assert agente.chamadas == 2
    assert _conversas(banco) == [(CONVERSA_DO_CLIENTE,)]
    assert postgres_sql(banco, "SELECT count(*) FROM mensagens WHERE papel = 'user'") == [(1,)]


def test_id_do_cliente_ja_usado_com_outro_turno_inicial_e_409(
    client: TestClient, agente: _Agente, banco: Settings
) -> None:
    _primeira(client)

    outro_turno = _primeira(client, turno_id="d" * 32)
    outra_pergunta = _primeira(client, question="outra")

    assert outro_turno.status_code == 409
    assert outro_turno.json()["error"]["code"] == "conversa_existente"
    assert outra_pergunta.status_code == 409
    assert outra_pergunta.json()["error"]["code"] == "turno_divergente"
    assert agente.chamadas == 1
    assert postgres_sql(banco, "SELECT count(*) FROM mensagens") == [(2,)]


def test_id_do_cliente_de_conversa_excluida_e_404(client: TestClient, banco: Settings) -> None:
    _primeira(client)
    assert client.delete(f"/v1/conversas/{CONVERSA_DO_CLIENTE}").status_code in (200, 204)

    resposta = _primeira(client)

    assert resposta.status_code == 404
    assert resposta.json()["error"]["code"] == "conversa_nao_encontrada"


# ------------------------- resposta gravada antes da #162 (passo com a classe do erro)

LEGADO = "explicação omitida: serviço de IA indisponível (LLMQuotaError)"


class _AgenteLegado(_Agente):
    """Responde como antes da #162: o passo da explicação com a classe do erro."""

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        self.chamadas += 1
        yield DoneEvent(
            result=AnswerResult(
                answer="Existe 1 tipo de ativo.",
                claims=[
                    ClaimOut(
                        texto="Existe 1 tipo de ativo.",
                        citacoes=[REF],
                        natureza="fato_grafo",
                        origem="codigo",
                    )
                ],
                citations=[Citation(ref=REF, label="TipoItem", status="aprovado")],
                verification=[
                    VerificationStep(camada=2, regra="explicacao", ok=True, detalhe=LEGADO)
                ],
                confidence=0.9,
                agent_version="teste",
            )
        )


def test_reenvio_de_resposta_gravada_antes_da_162_sai_neutro_e_completo_com_token(
    banco: Settings,
) -> None:
    token = "token-dos-evals-de-teste-com-32-caracteres"
    agente = _AgenteLegado()
    com_token = banco.model_copy(update={"evals_token": SecretStr(token)})
    app = create_app(com_token, answer_agent=agente, chat_memory=NoMemory(), chat_audit=NoAudit())
    turno = "e" * 32
    with TestClient(liberar_sessao(app)) as client:
        primeira = client.post("/v1/chat", json={"question": "oi", "turno_id": turno})
        conversa = primeira.headers["x-conversation-id"]
        corpo = {"question": "oi", "conversation_id": conversa, "turno_id": turno}
        reenvio = client.post("/v1/chat", json=corpo)
        completo = client.post("/v1/chat", json=corpo, headers={"X-Evals-Token": token})
        detalhe = client.get(f"/v1/conversas/{conversa}").json()

    assert agente.chamadas == 1  # os dois reenvios reemitem o gravado, sem o agente
    for resposta, esperado in ((reenvio, "explicação omitida: serviço de IA indisponível"),
                               (completo, LEGADO)):  # fmt: skip
        eventos = dict(_eventos(resposta))
        assert [p["detalhe"] for p in eventos["verification"]["steps"]] == [esperado]
        assert [p["detalhe"] for p in eventos["done"]["result"]["verification"]] == [esperado]
    assert "LLMQuotaError" not in reenvio.text
    [assistant] = [m for m in detalhe["mensagens"] if m["papel"] == "assistant"]
    assert [p["detalhe"] for p in assistant["verificacao"]] == [
        "explicação omitida: serviço de IA indisponível"
    ]
    bruto = postgres_sql(banco, "SELECT resultado::text FROM mensagens WHERE papel = 'assistant'")
    assert "LLMQuotaError" in repr(bruto)  # o gravado não é reescrito


# --------------------------------------------- ordem por turno, com duas abas (#182)


def test_conversa_e_retrato_publico_saem_por_turno_com_duas_abas(
    client: TestClient, agente: _Agente
) -> None:
    """1ª pergunta interrompida (aba 1), outra respondida (aba 2), a 1ª retomada: a resposta da
    1ª sai logo depois dela, não depois da 2ª. Pela ordem do id, saía A, B, resposta B, resposta A."""
    turno_a, turno_b = "a1" * 16, "b2" * 16
    agente.falhar = True
    primeira = client.post("/v1/chat", json={"question": "pergunta A", "turno_id": turno_a})
    conversa = primeira.headers["x-conversation-id"]
    agente.falhar = False
    client.post("/v1/chat", json={"question": "pergunta B", "conversation_id": conversa,
                                  "turno_id": turno_b})  # fmt: skip
    retomada = client.post("/v1/chat", json={"question": "pergunta A", "conversation_id": conversa,
                                             "turno_id": turno_a})  # fmt: skip
    assert _eventos(retomada)[-1][0] == "done"

    mensagens = client.get(f"/v1/conversas/{conversa}").json()["mensagens"]
    token = client.post(f"/v1/conversas/{conversa}/compartilhar").json()["token"]
    retrato = client.get(f"/v1/compartilhados/{token}").json()

    assert [(m["turno_id"], m["papel"]) for m in mensagens] == [
        (turno_a, "user"), (turno_a, "assistant"), (turno_b, "user"), (turno_b, "assistant"),
    ]  # fmt: skip
    assert [m["papel"] for m in retrato["mensagens"]] == ["user", "assistant", "user", "assistant"]


# ------------------------------- ordinais gravados como vieram (#253)

ORDINAIS = "1º: SINT-CT-006; Lei nº 9.250/1995, art. 16-A, § 1º; 2ª fonte; área de 120 m²."
CPF_LARGURA_TOTAL = "".join(chr(ord(c) + 0xFEE0) for c in CPF)  # só a forma NFKC o revela


class _AgenteOrdinais:
    """Responde com ordinais, nº, § 1º e m², e um CPF de largura total no meio."""

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        del request
        yield DoneEvent(
            result=AnswerResult(
                answer=f"{ORDINAIS} CPF {CPF_LARGURA_TOTAL} no 3º item.",
                claims=[
                    ClaimOut(texto=ORDINAIS, citacoes=[REF], natureza="fato_grafo", origem="codigo")
                ],
                citations=[Citation(ref=REF, label="TipoItem", status="aprovado")],
                confidence=0.9,
                agent_version="teste",
            )
        )


def test_resposta_com_ordinais_e_relida_e_auditada_como_veio(banco: Settings) -> None:
    """A conversa relida e a auditoria trazem "1º", "nº", "§ 1º" e "m²" como a resposta ao
    vivo; o CPF de largura total, que só a forma normalizada revela, sai trocado."""
    app = create_app(banco, answer_agent=_AgenteOrdinais(), chat_memory=NoMemory())
    with TestClient(liberar_sessao(app)) as client:
        resposta = client.post("/v1/chat", json={"question": "Quais os mais complexos?"})
        conversa = resposta.headers["x-conversation-id"]
        detalhe = client.get(f"/v1/conversas/{conversa}").json()
        auditoria = _esperar_linhas(
            banco,
            "SELECT answer FROM chat_audit WHERE request_id = :r",
            {"r": resposta.headers["x-request-id"]},
            1,
        )

    assert len(detalhe["mensagens"]) == 2, [e for e in _eventos(resposta) if e[0] == "error"]
    assert detalhe["mensagens"][1]["afirmacoes"][0]["texto"] == ORDINAIS
    gravada = detalhe["mensagens"][1]["conteudo"]
    assert gravada.startswith(ORDINAIS)
    assert gravada.endswith(" no 3º item.")
    assert "<cpf:" in gravada
    assert auditoria, "a auditoria não foi gravada"
    assert auditoria[0][0] == gravada
    bruto = repr(postgres_sql(banco, "SELECT conteudo, resultado::text FROM mensagens"))
    assert "52998224725" not in bruto
    assert CPF_LARGURA_TOTAL[:3] not in bruto


# ------------------------------- a pergunta gravada como veio (#265) e o CPF de travessão (#254)


def _com_dv(base: str) -> str:
    def digito(parcial: str) -> str:
        resto = sum(int(d) * (len(parcial) + 1 - i) for i, d in enumerate(parcial)) % 11
        return "0" if resto < 2 else str(11 - resto)

    primeiro = digito(base)
    return base + primeiro + digito(base + primeiro)


_TEL = _com_dv("119876543")  # DV de CPF válido, de propósito (aceite da #254)
CELULAR = f"({_TEL[:2]}) {_TEL[2:7]}-{_TEL[7:]}"
NIRE = "353.0000000-0"  # também com DV de CPF válido
PERGUNTA_SINAIS = (
    f"Pelo art. 8º da Lei nº 9.250, o imóvel de 85 m² do CPF 529.982.247\u201425 entra? "
    f"Ligue {CELULAR}, NIRE {NIRE}."
)


class _AgenteQueGuarda(_Agente):
    def __init__(self) -> None:
        super().__init__()
        self.perguntas: list[str] = []

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        self.perguntas.append(request.question)
        async for evento in super().answer(request):
            yield evento


def test_pergunta_com_sinais_e_relida_e_auditada_como_veio(banco: Settings) -> None:
    """#265: a pergunta relida e a auditada trazem "8º", "nº" e "m²" como vieram; o agente
    recebe a forma normalizada de sempre. #254: o CPF de travessão sai trocado nos três lugares,
    e o celular e o NIRE com DV válido ficam intactos."""
    agente = _AgenteQueGuarda()
    app = create_app(banco, answer_agent=agente, chat_memory=NoMemory())
    with TestClient(liberar_sessao(app)) as client:
        resposta = client.post("/v1/chat", json={"question": PERGUNTA_SINAIS})
        conversa = resposta.headers["x-conversation-id"]
        detalhe = client.get(f"/v1/conversas/{conversa}").json()
        auditoria = _esperar_linhas(
            banco,
            "SELECT question FROM chat_audit WHERE request_id = :r",
            {"r": resposta.headers["x-request-id"]},
            1,
        )

    token = f"<cpf:{pseudonimizar_cpf(CPF, banco.pseudonimo_key)}>"
    gravada = PERGUNTA_SINAIS.replace("529.982.247\u201425", token)
    assert detalhe["mensagens"][0]["conteudo"] == gravada
    assert auditoria, "a auditoria não foi gravada"
    assert auditoria[0][0] == gravada
    assert agente.perguntas == [pseudonimizar_normalizando(PERGUNTA_SINAIS, banco.pseudonimo_key)]
    assert "art. 8o" in agente.perguntas[0]
    assert token in agente.perguntas[0]
    assert CELULAR in gravada
    assert NIRE in gravada
    bruto = repr(postgres_sql(banco, "SELECT conteudo, resultado::text FROM mensagens")) + repr(
        postgres_sql(banco, "SELECT question, answer FROM chat_audit")
    )
    assert "52998224725" not in bruto
    assert "529.982.247" not in bruto


def test_unidade_de_area_com_invisivel_e_gravada_inteira_e_achada_pelo_cpf(
    banco: Settings,
) -> None:
    """Rodada 2 do Lince no PR #288: "85 m²" + o CPF com U+200B antes do último algarismo. A
    conversa, a auditoria e o agente recebem o token do CPF, a unidade fica, e a busca pelos 11
    algarismos acha a conversa."""
    n = _com_dv("100000004")
    pergunta = f"O imóvel de 85 m²{n[:-1]}\u200b{n[-1]} entra?"
    token = f"<cpf:{pseudonimizar_cpf(n, banco.pseudonimo_key)}>"
    agente = _AgenteQueGuarda()
    app = create_app(banco, answer_agent=agente, chat_memory=NoMemory())
    with TestClient(liberar_sessao(app)) as client:
        resposta = client.post("/v1/chat", json={"question": pergunta})
        conversa = resposta.headers["x-conversation-id"]
        detalhe = client.get(f"/v1/conversas/{conversa}").json()
        busca = client.get("/v1/conversas", params={"q": n}).json()
        auditoria = _esperar_linhas(
            banco,
            "SELECT question FROM chat_audit WHERE request_id = :r",
            {"r": resposta.headers["x-request-id"]},
            1,
        )

    gravada = f"O imóvel de 85 m²{token} entra?"
    assert detalhe["mensagens"][0]["conteudo"] == gravada
    assert auditoria, "a auditoria não foi gravada"
    assert auditoria[0][0] == gravada
    assert [item["id"] for item in busca["itens"]] == [conversa]
    assert len(agente.perguntas) == 1
    assert token in agente.perguntas[0]
    bruto = repr(postgres_sql(banco, "SELECT conteudo, resultado::text FROM mensagens")) + repr(
        postgres_sql(banco, "SELECT question, answer FROM chat_audit")
    )
    assert n[:-1] not in bruto


def test_reenvio_do_turno_aberto_antes_da_265_nao_diverge(
    client: TestClient, agente: _Agente, banco: Settings
) -> None:
    """O turno aberto com a pergunta normalizada (antes da #265) e reenviado como veio, com o
    mesmo turno_id, é o mesmo turno: não é 409."""
    turno = "f" * 32
    agente.falhar = True
    primeira = client.post("/v1/chat", json={"question": "art. 8º e nº 12", "turno_id": turno})
    conversa = primeira.headers["x-conversation-id"]
    postgres_sql(
        banco,
        "UPDATE mensagens SET conteudo = :c WHERE turno_id = :t AND papel = 'user'",
        {"c": "art. 8o e no 12", "t": turno},
    )
    agente.falhar = False

    corpo = {"question": "art. 8º e nº 12", "conversation_id": conversa, "turno_id": turno}
    resposta = client.post("/v1/chat", json=corpo)

    assert resposta.status_code == 200
    assert _eventos(resposta)[-1][0] == "done"
