"""Contas no Postgres real (#201): bootstrap, login, troca de senha, versão e auditoria."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from redis import Redis
from sqlalchemy import insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.app import create_app
from irpf_ai.api.bootstrap import bootstrap_admin
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.core.config import Settings
from irpf_ai.core.security import id_opaco
from irpf_ai.core.senha import gerar_hash
from irpf_ai.db import migrate
from irpf_ai.db.contas import Adocao, Conta, PostgresContas
from irpf_ai.db.engine import create_db_engine
from irpf_ai.db.models import auditoria_contas, conversas, usuarios
from tests.integration.conftest import Pessoa, postgres_sql

pytestmark = pytest.mark.integration

LOGIN, SENHA, NOVA = "escritorio", "senha-de-teste-forte", "girafa azul no telhado 47"


@pytest.fixture
def config(postgres_isolado: Settings) -> Settings:
    migrate.upgrade(postgres_isolado)
    return postgres_isolado.model_copy(update={"app_user": LOGIN, "app_password": SecretStr(SENHA)})


@pytest.fixture
async def engine(config: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_db_engine(config)
    try:
        yield engine
    finally:
        await engine.dispose()


async def _conta(contas: PostgresContas) -> Conta:
    conta = await contas.por_login(LOGIN)
    assert conta is not None
    return conta


async def _eventos(engine: AsyncEngine) -> list[tuple[str, bool, Any]]:
    async with engine.connect() as conn:
        linhas = await conn.execute(select(auditoria_contas).order_by(auditoria_contas.c.id))
        return [(r.evento, r.ator_id is None, r.campos) for r in linhas]


async def test_bootstrap_concorrente_cria_um_admin_so(
    engine: AsyncEngine, config: Settings
) -> None:
    contas = PostgresContas(engine)

    resultados = await asyncio.gather(*(bootstrap_admin(contas, config) for _ in range(3)))

    assert sorted(resultados) == ["criado", "ja_ha_admin", "ja_ha_admin"]
    conta = await _conta(contas)
    assert (conta.papel, conta.ativa, conta.troca_de_senha_obrigatoria) == ("admin", True, False)
    assert await _eventos(engine) == [("usuario_criado", True, None)]


async def test_bootstrap_reativa_sem_tocar_na_senha(engine: AsyncEngine, config: Settings) -> None:
    contas = PostgresContas(engine)
    await bootstrap_admin(contas, config)
    antes = await _conta(contas)
    async with engine.begin() as conn:
        await conn.execute(update(usuarios).values(ativa=False, papel="usuario"))

    assert await bootstrap_admin(contas, config) == "reativado"

    depois = await _conta(contas)
    assert (depois.papel, depois.ativa, depois.senha_hash) == ("admin", True, antes.senha_hash)
    assert depois.versao_sessao == antes.versao_sessao + 1
    assert (await _eventos(engine))[1:] == [
        ("usuario_alterado", True, ["papel", "ativa"]),
        ("sessoes_invalidadas", True, None),
    ]


async def test_troca_grava_uma_vez_e_a_concorrente_perde(
    engine: AsyncEngine, config: Settings
) -> None:
    contas = PostgresContas(engine)
    await bootstrap_admin(contas, config)
    async with engine.begin() as conn:
        await conn.execute(
            update(usuarios).values(
                troca_de_senha_obrigatoria=True,
                senha_temporaria_expira_em=text("now() + interval '1 hour'"),
            )
        )
    conta = await _conta(contas)
    assert conta.temporaria_vencida is False
    novo = gerar_hash(NOVA)

    trocas = await asyncio.gather(*(contas.trocar_senha(conta, novo_hash=novo) for _ in range(3)))

    (nova,) = [t for t in trocas if t is not None]
    assert nova == await _conta(contas)
    assert (nova.senha_hash, nova.versao_sessao) == (novo, conta.versao_sessao + 1)
    assert (nova.troca_de_senha_obrigatoria, nova.temporaria_vencida) == (False, False)
    # O rehash de um login começado antes da troca não desfaz a senha nova.
    await contas.registrar_login(conta, novo_hash="hash-antigo")
    assert (await _conta(contas)).senha_hash == novo


async def test_temporaria_que_vence_durante_a_troca_nao_grava_nada(
    engine: AsyncEngine, config: Settings
) -> None:
    """Rodada 1 do Lince no #315: o prazo vale na escrita, pelo relógio do banco."""
    contas = PostgresContas(engine)
    await bootstrap_admin(contas, config)
    lida = await _conta(contas)  # lida ainda vigente
    async with engine.begin() as conn:
        await conn.execute(
            update(usuarios).values(
                troca_de_senha_obrigatoria=True,
                senha_temporaria_expira_em=text("now() - interval '1 second'"),
            )
        )

    assert await contas.trocar_senha(lida, novo_hash="novo") is None

    depois = await _conta(contas)
    assert (depois.senha_hash, depois.versao_sessao) == (lida.senha_hash, lida.versao_sessao)
    assert depois.temporaria_vencida is True
    assert await _eventos(engine) == [("usuario_criado", True, None)]


def test_login_troca_e_saida_pela_api(config: Settings) -> None:
    app = create_app(
        config, answer_agent=StubAnswerAgent(), chat_memory=NoMemory(), chat_audit=NoAudit()
    )
    peer = (f"teste-{uuid.uuid4().hex}", 50000)  # o limite de falhas é por peer
    with TestClient(app, base_url="https://testserver", client=peer) as client:
        entrou = client.post("/v1/sessao", json={"usuario": "Escritorio", "senha": SENHA})
        assert entrou.status_code == 200, entrou.text
        trocou = client.post(
            "/v1/sessao/senha",
            json={"senha_atual": SENHA, "senha_nova": NOVA},
            headers={"X-CSRF-Token": entrou.json()["csrf_token"]},
        )
        assert trocou.status_code == 200, trocou.text
        assert client.get("/v1/sessao").json() == trocou.json()
        csrf = {"X-CSRF-Token": trocou.json()["csrf_token"]}
        assert client.delete("/v1/sessao", headers=csrf).status_code == 204
        assert client.post("/v1/sessao", json={"usuario": LOGIN, "senha": SENHA}).status_code == 401
        assert client.post("/v1/sessao", json={"usuario": LOGIN, "senha": NOVA}).status_code == 200

    eventos = [
        e for (e,) in postgres_sql(config, "SELECT evento FROM auditoria_contas ORDER BY id")
    ]
    assert eventos == ["usuario_criado", "login", "senha_trocada", "sessoes_invalidadas", "logout",
                       "login_falhou", "login"]  # fmt: skip


# ----------------------------------------------------------------- isolamento por dono
def _perguntar(pessoa: Pessoa, **corpo: Any) -> Any:
    return pessoa.post("/v1/chat", json={"question": "quais ativos?", **corpo})


def _ids(pessoa: Pessoa) -> set[str]:
    itens = pessoa.get("/v1/conversas", params={"q": "ativos"}).json()["itens"]
    todas = pessoa.get("/v1/conversas").json()["itens"]
    assert {i["id"] for i in itens} == {i["id"] for i in todas}
    return {i["id"] for i in todas}


def test_cada_conta_so_alcanca_as_proprias_conversas(config: Settings) -> None:
    """Todas as rotas da conversa, nos dois sentidos: a de outra conta é 404, como a inexistente,
    também para o admin; e nada muda nela. O link público continua sem sessão."""
    postgres_sql(
        config,
        "INSERT INTO usuarios (id, usuario, nome, papel, senha_hash) "
        "VALUES (:id, 'consultor.um', 'Consultor Um', 'usuario', :hash)",
        {"id": id_opaco(), "hash": gerar_hash(SENHA)},
    )
    app = create_app(
        config, answer_agent=StubAnswerAgent(), chat_memory=NoMemory(), chat_audit=NoAudit()
    )
    peer = (f"teste-{uuid.uuid4().hex}", 50000)
    with TestClient(app, base_url="https://testserver", client=peer) as client:
        admin, consultor, publico = Pessoa(client), Pessoa(client), Pessoa(client)
        pessoas = (admin, consultor)
        donas = []
        for pessoa, usuario in zip(pessoas, (LOGIN, "consultor.um"), strict=True):
            assert pessoa.entrar(usuario, SENHA).status_code == 200
            resposta = _perguntar(pessoa)
            assert resposta.status_code == 200
            donas.append(resposta.headers["X-Conversation-ID"])
        for pessoa, propria in zip(pessoas, donas, strict=True):
            assert _ids(pessoa) == {propria}

        for pessoa, alheia in zip(pessoas, reversed(donas), strict=True):
            url = f"/v1/conversas/{alheia}"
            tentativas = {
                "ler": pessoa.get(url),
                "renomear": pessoa.patch(url, json={"titulo": "x"}),
                "arquivar": pessoa.patch(url, json={"arquivada": True}),
                "compartilhar": pessoa.post(f"{url}/compartilhar"),
                "revogar": pessoa.delete(f"{url}/compartilhar"),
                "excluir": pessoa.delete(url),
                "restaurar": pessoa.post(f"{url}/restaurar"),
                "perguntar": _perguntar(pessoa, conversation_id=alheia),
                "começar com o id": _perguntar(
                    pessoa, conversation_id=alheia, nova_conversa=True, turno_id=id_opaco()
                ),
            }
            for nome, resposta in tentativas.items():
                assert resposta.status_code == 404, (nome, resposta.text)
                assert resposta.json()["error"]["code"] == "conversa_nao_encontrada", nome
        for pessoa, propria in zip(pessoas, donas, strict=True):
            lida = pessoa.get(f"/v1/conversas/{propria}").json()
            assert (len(lida["mensagens"]), lida["arquivada"]) == (2, False)

        # O link abre sem sessão; a excluída por uma conta não é restaurada pela outra.
        url = f"/v1/conversas/{donas[1]}"
        link = consultor.post(f"{url}/compartilhar").json()
        assert publico.get("/v1/sessao").status_code == 401
        assert publico.get(f"/v1/compartilhados/{link['token']}").status_code == 200
        assert consultor.delete(url).status_code == 200
        assert admin.post(f"{url}/restaurar").status_code == 404
        assert consultor.post(f"{url}/restaurar").status_code == 200


async def test_conversas_de_antes_das_contas_passam_ao_admin(
    engine: AsyncEngine, config: Settings
) -> None:
    contas = PostgresContas(engine)
    async with engine.begin() as conn:
        for n in range(2):
            await conn.execute(insert(conversas).values(id=f"{n:032x}", titulo="t",
                                                        titulo_origem="provisorio"))  # fmt: skip

    await bootstrap_admin(contas, config)
    admin = await _conta(contas)
    # Uma conversa de outra conta não muda de dono nas subidas seguintes.
    async with engine.begin() as conn:
        outra = id_opaco()
        await conn.execute(insert(usuarios).values(id=outra, usuario="outra", nome="Outra",
                                                   papel="usuario", senha_hash="x"))  # fmt: skip
        await conn.execute(
            update(conversas).where(conversas.c.id == "0" * 32).values(dono_id=outra)
        )
    await bootstrap_admin(contas, config)

    async with engine.connect() as conn:
        donos = await conn.execute(select(conversas.c.dono_id).order_by(conversas.c.id))
        assert list(donos.scalars()) == [outra, admin.id]


async def test_sem_o_app_user_ativo_as_conversas_antigas_ficam_sem_dono(
    engine: AsyncEngine, config: Settings
) -> None:
    """Decisão do Maestro no #317: com o APP_USER inativo e outro admin ativo, as conversas sem
    dono não vão para ninguém. Quando ele volta a ser admin ativo, são dele."""
    contas = PostgresContas(engine)
    await bootstrap_admin(contas, config)
    async with engine.begin() as conn:
        await conn.execute(update(usuarios).values(ativa=False))
        await conn.execute(insert(usuarios).values(id=id_opaco(), usuario="outro.admin",
                                                   nome="Outro", papel="admin", senha_hash="x"))  # fmt: skip
        await conn.execute(insert(conversas).values(id="0" * 32, titulo="t",
                                                    titulo_origem="provisorio"))  # fmt: skip

    async def dono() -> str | None:
        async with engine.connect() as conn:
            return await conn.scalar(select(conversas.c.dono_id))

    assert await bootstrap_admin(contas, config) == "ja_ha_admin"
    assert await dono() is None
    assert await contas.adotar_conversas(LOGIN) == Adocao(adotadas=0, pendentes=1)

    async with engine.begin() as conn:
        await conn.execute(update(usuarios).where(usuarios.c.usuario == LOGIN).values(ativa=True))
    await bootstrap_admin(contas, config)
    assert await dono() == (await _conta(contas)).id


def test_a_memoria_do_chat_nao_passa_para_a_conta_que_reusa_o_id(config: Settings) -> None:
    """Rodada 1 do Lince no #317: o id é do cliente. Apagada a conversa, outra conta pode criar uma
    com o mesmo id, e a memória da primeira ainda está no Redis."""
    postgres_sql(
        config,
        "INSERT INTO usuarios (id, usuario, nome, papel, senha_hash) "
        "VALUES (:id, 'consultor.um', 'Consultor Um', 'usuario', :hash)",
        {"id": id_opaco(), "hash": gerar_hash(SENHA)},
    )
    historicos: list[list[str]] = []

    class Agente(StubAnswerAgent):
        async def answer(self, request: Any) -> Any:
            historicos.append([t.content for t in request.history])
            async for evento in super().answer(request):
                yield evento

    app = create_app(config, answer_agent=Agente(), chat_audit=NoAudit())  # a memória é a do Redis
    peer = (f"teste-{uuid.uuid4().hex}", 50000)
    conversa = id_opaco()
    with TestClient(app, base_url="https://testserver", client=peer) as client:
        admin, consultor = Pessoa(client), Pessoa(client)
        admin.entrar(LOGIN, SENHA)
        consultor.entrar("consultor.um", SENHA)
        inicio = {"conversation_id": conversa, "nova_conversa": True}
        assert _perguntar(admin, **inicio, turno_id=id_opaco()).status_code == 200
        assert _perguntar(admin, conversation_id=conversa).status_code == 200
        postgres_sql(config, "DELETE FROM conversas")  # a purga da excluída
        assert _perguntar(consultor, **inicio, turno_id=id_opaco()).status_code == 200

    assert [len(h) for h in historicos] == [0, 2, 0]
    with Redis.from_url(config.redis_url.get_secret_value()) as redis:
        assert redis.delete(*redis.scan_iter(f"chat:conv:*:{conversa}")) == 2  # uma por dono
