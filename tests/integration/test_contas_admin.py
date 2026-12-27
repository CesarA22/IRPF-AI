"""Gestão das contas pelo admin no Postgres e no Redis reais (#201, parte B)."""

import asyncio
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text

from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.core.config import Settings
from irpf_ai.db import migrate
from irpf_ai.db.contas import (
    Ator,
    AtorSemAcessoError,
    PostgresContas,
    UltimoAdminError,
    _travar_e_conferir,
)
from irpf_ai.db.engine import create_db_engine
from tests.integration.conftest import Pessoa, postgres_sql

pytestmark = pytest.mark.integration

ADMIN, SENHA, NOVA = "escritorio", "senha-de-teste-forte", "girafa azul no telhado 47"


@pytest.fixture
def config(postgres_isolado: Settings) -> Settings:
    migrate.upgrade(postgres_isolado)
    return postgres_isolado.model_copy(update={"app_user": ADMIN, "app_password": SecretStr(SENHA)})


@pytest.fixture
def clientes(config: Settings) -> Iterator[tuple[Pessoa, Pessoa]]:
    app = create_app(
        config, answer_agent=StubAnswerAgent(), chat_memory=NoMemory(), chat_audit=NoAudit()
    )
    peer = (f"teste-{uuid.uuid4().hex}", 50000)
    with TestClient(app, base_url="https://testserver", client=peer) as client:
        admin = Pessoa(client)
        assert admin.entrar(ADMIN, SENHA).status_code == 200
        yield admin, Pessoa(client)


def _criar(admin: Pessoa, usuario: str = "Consultor.Um", papel: str = "usuario") -> Any:
    return admin.post(
        "/v1/admin/usuarios", json={"usuario": usuario, "nome": " Consultor Um ", "papel": papel}
    )


def _codigo(resposta: Any) -> tuple[int, str]:
    return resposta.status_code, resposta.json()["error"]["code"]


def test_do_cadastro_a_desativacao(clientes: tuple[Pessoa, Pessoa], config: Settings) -> None:
    admin, pessoa = clientes
    criada = _criar(admin)

    assert criada.status_code == 201, criada.text
    assert criada.headers["cache-control"] == "no-store"
    corpo = criada.json()
    conta, temporaria = corpo["conta"], corpo["senha_temporaria"]
    assert (conta["usuario"], conta["nome"], conta["troca_de_senha_obrigatoria"]) == (
        "consultor.um", "Consultor Um", True
    )  # fmt: skip
    validade = datetime.fromisoformat(corpo["expira_em"]) - datetime.fromisoformat(
        conta["criada_em"]
    )
    assert validade == timedelta(hours=72)
    assert _codigo(_criar(admin, "CONSULTOR.UM")) == (409, "usuario_existente")

    # Primeiro login: só a troca; depois dela, tudo, menos a gestão.
    assert pessoa.entrar("consultor.um", temporaria).json()["troca_de_senha_obrigatoria"] is True
    assert _codigo(pessoa.get("/v1/conversas")) == (403, "troca_de_senha_obrigatoria")
    trocou = pessoa.post("/v1/sessao/senha", json={"senha_atual": temporaria, "senha_nova": NOVA})
    assert trocou.status_code == 200, trocou.text
    assert pessoa.get("/v1/conversas").status_code == 200
    assert _codigo(pessoa.get("/v1/admin/usuarios")) == (403, "papel_insuficiente")

    lista = admin.get("/v1/admin/usuarios")
    assert [c["usuario"] for c in lista.json()] == ["consultor.um", "escritorio"]
    assert lista.json()[0]["senha_temporaria_expira_em"] is None
    for segredo in (temporaria, NOVA, "argon2", "senha_hash"):
        assert segredo not in lista.text

    # Redefinir derruba a sessão aberta, e a senha antiga deixa de valer.
    url = f"/v1/admin/usuarios/{conta['id']}"
    redefinida = admin.post(f"{url}/senha")
    assert redefinida.status_code == 200, redefinida.text
    assert _codigo(pessoa.get("/v1/sessao")) == (401, "sessao_necessaria")
    assert pessoa.entrar("consultor.um", NOVA).status_code == 401
    outra = redefinida.json()["senha_temporaria"]
    assert outra != temporaria
    assert pessoa.entrar("consultor.um", outra).status_code == 200

    # Desativar também; reativar devolve o acesso.
    assert admin.patch(url, json={"ativa": False}).json()["ativa"] is False
    assert _codigo(pessoa.get("/v1/sessao")) == (401, "sessao_necessaria")
    assert _codigo(pessoa.entrar("consultor.um", outra)) == (401, "credenciais_invalidas")
    assert admin.patch(url, json={"ativa": True}).status_code == 200
    assert pessoa.entrar("consultor.um", outra).status_code == 200

    eventos = postgres_sql(
        config,
        "SELECT evento, campos FROM auditoria_contas WHERE alvo_id = :id AND ator_id <> :id ORDER BY id",
        {"id": conta["id"]},
    )
    assert eventos == [
        ("usuario_criado", None), ("senha_redefinida", None), ("sessoes_invalidadas", None),
        ("usuario_alterado", ["ativa"]), ("sessoes_invalidadas", None),
        ("usuario_alterado", ["ativa"]),
    ]  # fmt: skip


def test_promover_vale_no_login_seguinte_e_o_nome_na_hora(
    clientes: tuple[Pessoa, Pessoa],
) -> None:
    admin, pessoa = clientes
    corpo = _criar(admin).json()
    url = f"/v1/admin/usuarios/{corpo['conta']['id']}"
    pessoa.entrar("consultor.um", corpo["senha_temporaria"])

    assert admin.patch(url, json={"nome": "Outro Nome"}).status_code == 200
    assert pessoa.get("/v1/sessao").json()["nome"] == "Outro Nome"  # a sessão continua
    assert admin.patch(url, json={"papel": "admin"}).json()["papel"] == "admin"
    assert pessoa.get("/v1/sessao").status_code == 401


def test_o_admin_nao_se_desativa_nem_se_rebaixa_e_id_desconhecido_e_404(
    clientes: tuple[Pessoa, Pessoa],
) -> None:
    admin, _ = clientes
    proprio = f"/v1/admin/usuarios/{admin.get('/v1/sessao').json()['id']}"
    ninguem = f"/v1/admin/usuarios/{'0' * 32}"

    for corpo in ({"ativa": False}, {"papel": "usuario"}):
        assert _codigo(admin.patch(proprio, json=corpo)) == (409, "proprio_usuario")
    assert _codigo(admin.post(f"{proprio}/senha")) == (409, "proprio_usuario")
    assert admin.patch(proprio, json={"nome": "Escritório"}).status_code == 200
    assert _codigo(admin.patch(ninguem, json={"nome": "X"})) == (404, "usuario_nao_encontrado")
    assert _codigo(admin.post(f"{ninguem}/senha")) == (404, "usuario_nao_encontrado")


def test_dois_admins_ao_mesmo_tempo_nunca_deixam_o_sistema_sem_admin(config: Settings) -> None:
    async def cenario() -> list[str]:
        engine = create_db_engine(config)
        contas = PostgresContas(engine)
        try:
            await contas.garantir_admin(login="adm.um", nome="Um", senha_hash="x")
            um = await contas.por_login("adm.um")
            assert um is not None
            dois = await contas.criar(
                ator=Ator(um.id, 0), usuario="adm.dois", nome="Dois", papel="admin", senha_hash="x"
            )
            assert dois is not None

            async def desativar(ator: str, alvo: str) -> str:
                try:
                    await contas.alterar(
                        alvo, ator=Ator(ator, 0), nome=None, papel=None, ativa=False
                    )
                except AtorSemAcessoError:
                    return "sem_acesso"
                return "ok"

            resultados = await asyncio.gather(desativar(um.id, dois.id), desativar(dois.id, um.id))
            (restante,) = [c for c in await contas.listar() if c.ativa]
            with pytest.raises(UltimoAdminError):  # o último, também no próprio pedido
                await contas.alterar(
                    restante.id, ator=Ator(restante.id, 0), nome=None, papel="usuario", ativa=None
                )
            return sorted(resultados)
        finally:
            await engine.dispose()

    assert asyncio.run(cenario()) == ["ok", "sem_acesso"]


@pytest.mark.parametrize("mudanca", ["ativa = false", "papel = 'usuario'", "nome = nome"])
@pytest.mark.parametrize("pedido", ["criar", "alterar", "redefinir"])
def test_admin_que_perde_o_acesso_no_meio_nao_grava_nada(
    clientes: tuple[Pessoa, Pessoa],
    config: Settings,
    monkeypatch: pytest.MonkeyPatch,
    pedido: str,
    mudanca: str,
) -> None:
    """Rodada 1 do Lince no #319: a sessão já foi conferida quando a conta de quem pede muda de
    versão. A escrita confere de novo, sob a trava: 401, sem conta, temporária nem auditoria."""
    admin, _ = clientes
    alvo = _criar(admin).json()["conta"]["id"]
    ator = admin.get("/v1/sessao").json()["id"]
    metodo = {"criar": "criar", "alterar": "alterar", "redefinir": "redefinir_senha"}[pedido]
    original = getattr(PostgresContas, metodo)

    async def com_mudanca(self: PostgresContas, *args: Any, **kwargs: Any) -> Any:
        async with self._engine.begin() as conn:  # entre a sessão conferida e a escrita
            await conn.execute(
                text(f"UPDATE usuarios SET {mudanca}, versao_sessao = versao_sessao + 1 "  # noqa: S608
                     "WHERE id = :id"), {"id": ator},
            )  # fmt: skip
        return await original(self, *args, **kwargs)

    def retrato() -> list[Any]:
        contas = postgres_sql(config, "SELECT id, nome, ativa, senha_hash FROM usuarios WHERE id <> "
                              ":ator ORDER BY id", {"ator": ator})  # fmt: skip
        return [contas, postgres_sql(config, "SELECT count(*) FROM auditoria_contas")]

    antes = retrato()
    monkeypatch.setattr(PostgresContas, metodo, com_mudanca)
    url = f"/v1/admin/usuarios/{alvo}"
    resposta = {
        "criar": lambda: _criar(admin, "consultor.dois"),
        "alterar": lambda: admin.patch(url, json={"nome": "Outro"}),
        "redefinir": lambda: admin.post(f"{url}/senha"),
    }[pedido]()

    assert _codigo(resposta) == (401, "sessao_necessaria")
    assert "senha_temporaria" not in resposta.text
    assert retrato() == antes
    assert _codigo(admin.get("/v1/sessao")) == (401, "sessao_necessaria")


def test_a_gestao_e_a_troca_da_propria_senha_ficam_em_ordem(config: Settings) -> None:
    """Rodada 2 do Lince no #319: a linha de quem pede fica travada até o commit. Com a gestão
    aberta, a troca espera; com a troca aberta, a gestão espera e, depois dela, é recusada."""

    async def cenario() -> None:
        engine = create_db_engine(config)
        contas = PostgresContas(engine)
        try:
            await contas.garantir_admin(login=ADMIN, nome="Escritório", senha_hash="x")
            conta = await contas.por_login(ADMIN)
            assert conta is not None
            ator = Ator(conta.id, conta.versao_sessao)

            async with engine.begin() as gestao:
                await _travar_e_conferir(gestao, ator)
                troca = asyncio.create_task(contas.trocar_senha(conta, novo_hash="y"))
                assert not (await asyncio.wait({troca}, timeout=0.5))[0]
            nova = await troca
            assert nova is not None

            async with engine.begin() as outra:  # uma troca ainda sem commit
                await outra.execute(
                    text("UPDATE usuarios SET versao_sessao = versao_sessao + 1 WHERE id = :id"),
                    {"id": conta.id},
                )
                criar = asyncio.create_task(
                    contas.criar(
                        ator=Ator(conta.id, nova.versao_sessao), usuario="consultor.um",
                        nome="Um", papel="usuario", senha_hash="z",
                    )
                )  # fmt: skip
                assert not (await asyncio.wait({criar}, timeout=0.5))[0]
            with pytest.raises(AtorSemAcessoError):
                await criar
            assert [c.usuario for c in await contas.listar()] == [ADMIN]
        finally:
            await engine.dispose()

    asyncio.run(cenario())
