"""Sessão das contas (#59, #201): login, cookie, CSRF, limite de tentativas, troca de senha e
CORS."""

from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoConversas, NoMemory
from irpf_ai.api.session import CSRF_HEADER, Sessao, SessaoGravada, get_session_store
from irpf_ai.core.config import Settings
from irpf_ai.core.security import id_opaco
from irpf_ai.core.senha import gerar_hash
from irpf_ai.db.contas import Adocao, Conta, ResultadoDoBootstrap

USUARIO, SENHA = "escritorio", "senha-de-teste-forte"


class _MemoriaSessoes:
    """SessionStore em memória, com o mesmo comportamento do Redis para os testes."""

    def __init__(self, max_falhas: int = 3) -> None:
        self.sessoes: dict[str, SessaoGravada] = {}
        self.criadas = 0
        self.falhas: dict[str, int] = {}
        self.max_falhas = max_falhas

    async def criar(self, conta: Conta) -> Sessao:
        self.criadas += 1
        token, csrf = f"tok-{self.criadas}", f"csrf-{self.criadas}"
        self.sessoes[token] = SessaoGravada(conta.id, csrf, conta.versao_sessao)
        return Sessao(
            usuario=conta.usuario,
            csrf_token=csrf,
            token=token,
            conta_id=conta.id,
            nome=conta.nome,
            papel=conta.papel,
            troca_de_senha_obrigatoria=conta.troca_de_senha_obrigatoria,
            versao=conta.versao_sessao,
        )

    async def obter(self, token: str) -> SessaoGravada | None:
        return self.sessoes.get(token)

    async def apagar(self, token: str) -> None:
        self.sessoes.pop(token, None)

    async def bloqueio_s(self, chave: str) -> int:
        return 42 if self.falhas.get(chave, 0) >= self.max_falhas else 0

    async def registrar_falha(self, chave: str) -> None:
        self.falhas[chave] = self.falhas.get(chave, 0) + 1

    async def limpar_falhas(self, chave: str) -> None:
        self.falhas.pop(chave, None)


class _MemoriaContas:
    """ContaStore em memória, com o mesmo comportamento do Postgres para os testes."""

    def __init__(self) -> None:
        self.contas: dict[str, Conta] = {}
        self.auditoria: list[tuple[str, str | None, str | None]] = []

    def nova(self, usuario: str, senha: str, **extra: Any) -> Conta:
        conta = Conta(
            **{
                "id": id_opaco(), "usuario": usuario, "nome": usuario.title(), "papel": "usuario",
                "ativa": True, "troca_de_senha_obrigatoria": False, "temporaria_vencida": False,
                "versao_sessao": 0, "senha_hash": gerar_hash(senha), **extra,
            }
        )  # fmt: skip
        self.contas[conta.id] = conta
        return conta

    def mudar(self, conta: Conta, **campos: Any) -> Conta:
        self.contas[conta.id] = replace(self.contas[conta.id], **campos)
        return self.contas[conta.id]

    async def por_login(self, login: str) -> Conta | None:
        return next((c for c in self.contas.values() if c.usuario == login), None)

    async def por_id(self, conta_id: str) -> Conta | None:
        return self.contas.get(conta_id)

    async def registrar_login(self, conta: Conta, *, novo_hash: str | None) -> None:
        if novo_hash is not None:
            self.mudar(conta, senha_hash=novo_hash)
        await self.auditar("login", ator_id=conta.id, alvo_id=conta.id)

    async def auditar(self, evento: str, *, ator_id: str | None, alvo_id: str | None) -> None:
        self.auditoria.append((evento, ator_id, alvo_id))

    async def trocar_senha(self, conta: Conta, *, novo_hash: str) -> Conta | None:
        atual = self.contas[conta.id]
        if (
            not atual.ativa
            or atual.temporaria_vencida
            or atual.versao_sessao != conta.versao_sessao
        ):
            return None
        await self.auditar("senha_trocada", ator_id=conta.id, alvo_id=conta.id)
        return self.mudar(
            conta, senha_hash=novo_hash, troca_de_senha_obrigatoria=False,
            versao_sessao=conta.versao_sessao + 1,
        )  # fmt: skip

    async def ha_admin_ativo(self) -> bool:
        return any(c.papel == "admin" and c.ativa for c in self.contas.values())

    async def garantir_admin(
        self, *, login: str, nome: str, senha_hash: str | None
    ) -> ResultadoDoBootstrap:
        if await self.ha_admin_ativo():
            return "ja_ha_admin"
        if (conta := await self.por_login(login)) is not None:
            self.mudar(conta, papel="admin", ativa=True, versao_sessao=conta.versao_sessao + 1)
            return "reativado"
        if senha_hash is None:
            return "sem_senha"
        conta = Conta(id_opaco(), login, nome, "admin", True, False, False, 0, senha_hash)
        self.contas[conta.id] = conta
        return "criado"

    async def adotar_conversas(self, login: str) -> Adocao:
        return Adocao(adotadas=0, pendentes=0)


def _app(
    settings: Settings,
    store: _MemoriaSessoes,
    contas: _MemoriaContas | None = None,
    **extra: object,
) -> FastAPI:
    config = settings.model_copy(
        update={"app_user": USUARIO, "app_password": SecretStr(SENHA), **extra}
    )
    app = create_app(
        config, answer_agent=StubAnswerAgent(), chat_memory=NoMemory(),
        chat_conversas=NoConversas(), conta_store=contas or _MemoriaContas(),
    )  # fmt: skip
    app.dependency_overrides[get_session_store] = lambda: store
    return app


@pytest.fixture
def store() -> _MemoriaSessoes:
    return _MemoriaSessoes()


@pytest.fixture
def client(settings: Settings, store: _MemoriaSessoes) -> Iterator[TestClient]:
    # https: o cookie é Secure e não volta numa conexão http.
    with TestClient(_app(settings, store), base_url="https://testserver") as test_client:
        yield test_client


def _entrar(client: TestClient) -> str:
    response = client.post("/v1/sessao", json={"usuario": USUARIO, "senha": SENHA})
    assert response.status_code == 200, response.text
    csrf: str = response.json()["csrf_token"]
    return csrf


def test_login_grava_cookie_seguro_e_devolve_csrf(client: TestClient) -> None:
    response = client.post("/v1/sessao", json={"usuario": USUARIO, "senha": SENHA})

    assert response.status_code == 200
    assert response.json()["usuario"] == USUARIO
    cookie = response.headers["set-cookie"].lower()
    for atributo in ("irpf_sessao=", "httponly", "secure", "samesite=lax", "path=/"):
        assert atributo in cookie
    # Cookie de sessão: sem Max-Age nem Expires; a validade é do servidor (TTL deslizante).
    assert "max-age" not in cookie
    assert "expires" not in cookie
    assert client.get("/v1/sessao").json()["csrf_token"] == response.json()["csrf_token"]


@pytest.mark.parametrize(
    "corpo", [{"usuario": USUARIO, "senha": "errada"}, {"usuario": "outro", "senha": SENHA}]
)
def test_credencial_errada_e_401_sem_cookie(client: TestClient, corpo: dict[str, str]) -> None:
    response = client.post("/v1/sessao", json=corpo)

    assert response.status_code == 401
    assert "set-cookie" not in response.headers
    assert SENHA not in response.text


def test_muitas_falhas_bloqueiam_com_retry_after(
    client: TestClient, store: _MemoriaSessoes
) -> None:
    for _ in range(store.max_falhas):
        assert client.post("/v1/sessao", json={"usuario": USUARIO, "senha": "x"}).status_code == 401

    bloqueado = client.post("/v1/sessao", json={"usuario": USUARIO, "senha": SENHA})

    assert bloqueado.status_code == 429
    assert bloqueado.headers["retry-after"] == "42"


def test_login_certo_zera_as_falhas(client: TestClient, store: _MemoriaSessoes) -> None:
    client.post("/v1/sessao", json={"usuario": USUARIO, "senha": "x"})
    _entrar(client)
    assert store.falhas == {}


def test_sem_app_user_ninguem_entra(settings: Settings, store: _MemoriaSessoes) -> None:
    app = _app(settings, store, app_user=None)
    with TestClient(app, base_url="https://testserver") as client:
        response = client.post("/v1/sessao", json={"usuario": USUARIO, "senha": SENHA})
    assert response.status_code == 401


def test_rotas_protegidas_exigem_sessao(client: TestClient) -> None:
    assert client.get("/v1/sessao").status_code == 401
    assert client.post("/v1/chat", json={"question": "oi"}).status_code == 401
    assert client.get("/health").status_code == 200  # liveness segue aberto


def test_mutacao_exige_csrf(client: TestClient) -> None:
    csrf = _entrar(client)

    sem = client.post("/v1/chat", json={"question": "oi"})
    errado = client.post("/v1/chat", json={"question": "oi"}, headers={CSRF_HEADER: "outro"})
    certo = client.post("/v1/chat", json={"question": "oi"}, headers={CSRF_HEADER: csrf})

    assert (sem.status_code, errado.status_code) == (403, 403)
    assert certo.status_code == 200
    assert certo.headers["content-type"].startswith("text/event-stream")


def test_logout_exige_csrf_e_encerra_a_sessao(client: TestClient) -> None:
    csrf = _entrar(client)

    assert client.delete("/v1/sessao").status_code == 403
    assert client.delete("/v1/sessao", headers={CSRF_HEADER: csrf}).status_code == 204
    assert client.get("/v1/sessao").status_code == 401


def test_cors_so_para_as_origens_do_web(settings: Settings, store: _MemoriaSessoes) -> None:
    web = "https://web-development.example"
    app = _app(settings, store, cors_origins=[web])
    with TestClient(app, base_url="https://testserver") as client:
        permitido = client.options(
            "/v1/chat",
            headers={"Origin": web, "Access-Control-Request-Method": "POST",
                     "Access-Control-Request-Headers": f"content-type,{CSRF_HEADER.lower()}"},
        )  # fmt: skip
        outro = client.options(
            "/v1/chat",
            headers={"Origin": "https://outro.example", "Access-Control-Request-Method": "POST"},
        )

    assert permitido.headers["access-control-allow-origin"] == web
    assert permitido.headers["access-control-allow-credentials"] == "true"
    assert "access-control-allow-origin" not in outro.headers


def test_cors_origins_aceita_virgula_ou_json(settings: Settings) -> None:
    dados = settings.model_dump()
    virgula = Settings(_env_file=None, **(dados | {"cors_origins": "https://a.x, https://b.x"}))  # type: ignore[arg-type]
    json_ = Settings(_env_file=None, **(dados | {"cors_origins": '["https://a.x"]'}))  # type: ignore[arg-type]
    assert virgula.cors_origins == ["https://a.x", "https://b.x"]
    assert json_.cors_origins == ["https://a.x"]


def test_codigos_de_erro_estaveis_para_o_web(client: TestClient, store: _MemoriaSessoes) -> None:
    def codigo(response: Any) -> str:
        resultado: str = response.json()["error"]["code"]
        return resultado

    assert codigo(client.get("/v1/sessao")) == "sessao_necessaria"
    errada = client.post("/v1/sessao", json={"usuario": USUARIO, "senha": "x"})
    assert codigo(errada) == "credenciais_invalidas"
    csrf = _entrar(client)
    assert codigo(client.post("/v1/chat", json={"question": "oi"})) == "csrf_invalido"
    assert csrf  # o token não muda durante a sessão
    assert client.get("/v1/sessao").json()["csrf_token"] == csrf
    client.delete("/v1/sessao", headers={CSRF_HEADER: csrf})
    for _ in range(store.max_falhas):
        client.post("/v1/sessao", json={"usuario": USUARIO, "senha": "x"})
    assert (
        codigo(client.post("/v1/sessao", json={"usuario": USUARIO, "senha": "x"}))
        == "muitas_tentativas"
    )


def test_toda_resposta_de_sessao_e_no_store(client: TestClient, store: _MemoriaSessoes) -> None:
    """#95: login, sessão atual, logout e os erros (401, 403, 422, 429) nunca vão para cache.

    O corpo do login e o do GET trazem o csrf_token; um cache intermediário não pode guardá-los.
    """
    respostas = {
        "GET sem sessão (401)": client.get("/v1/sessao"),
        "login inválido (422)": client.post("/v1/sessao", json={"usuario": USUARIO}),
        "login errado (401)": client.post("/v1/sessao", json={"usuario": USUARIO, "senha": "x"}),
    }
    respostas["login (200)"] = client.post("/v1/sessao", json={"usuario": USUARIO, "senha": SENHA})
    csrf = respostas["login (200)"].json()["csrf_token"]
    respostas["GET (200)"] = client.get("/v1/sessao")
    respostas["logout sem CSRF (403)"] = client.delete("/v1/sessao")
    respostas["logout (204)"] = client.delete("/v1/sessao", headers={"X-CSRF-Token": csrf})
    for _ in range(store.max_falhas):
        client.post("/v1/sessao", json={"usuario": USUARIO, "senha": "x"})
    respostas["bloqueado (429)"] = client.post(
        "/v1/sessao", json={"usuario": USUARIO, "senha": SENHA}
    )

    status = {nome: r.status_code for nome, r in respostas.items()}
    assert status == {
        "GET sem sessão (401)": 401,
        "login inválido (422)": 422,
        "login errado (401)": 401,
        "login (200)": 200,
        "GET (200)": 200,
        "logout sem CSRF (403)": 403,
        "logout (204)": 204,
        "bloqueado (429)": 429,
    }
    sem_no_store = [n for n, r in respostas.items() if r.headers.get("cache-control") != "no-store"]
    assert sem_no_store == []


def test_no_store_so_no_caminho_exato_da_sessao(client: TestClient) -> None:
    assert "cache-control" not in client.get("/health").headers
    assert "cache-control" not in client.get("/v1/sessao-x").headers  # 404, caminho parecido


def _errar(client: TestClient, **headers: str) -> int:
    resposta = client.post("/v1/sessao", json={"usuario": USUARIO, "senha": "x"}, headers=headers)
    return resposta.status_code


def test_limite_segue_o_x_real_ip_e_ignora_o_x_forwarded_for(
    client: TestClient, store: _MemoriaSessoes
) -> None:
    """#95: o X-Forwarded-For é do cliente (forjável); o X-Real-IP vem da borda do Railway
    ou do repasse do web, que o sobrescreve. Trocar o XFF a cada tentativa não escapa."""
    for i in range(store.max_falhas):
        assert (
            _errar(client, **{"X-Real-IP": "203.0.113.7", "X-Forwarded-For": f"198.51.100.{i}"})
            == 401
        )

    bloqueado = _errar(client, **{"X-Real-IP": "203.0.113.7", "X-Forwarded-For": "198.51.100.99"})
    outra_rede = client.post(
        "/v1/sessao",
        json={"usuario": USUARIO, "senha": SENHA},
        headers={"X-Real-IP": "203.0.113.8"},
    )

    assert bloqueado == 429
    assert outra_rede.status_code == 200  # o bloqueio de uma rede não atinge outra
    assert set(store.falhas) == {"203.0.113.7"}


@pytest.mark.parametrize(
    "valor", ["", "203.0.113.7, 198.51.100.1", "exemplo.invalid", "203.0.113.7:443", "999.1.1.1"]
)
def test_x_real_ip_invalido_cai_no_peer(
    client: TestClient, store: _MemoriaSessoes, valor: str
) -> None:
    _errar(client, **{"X-Real-IP": valor})

    assert set(store.falhas) == {"testclient"}  # o peer direto do TestClient


def test_x_real_ip_ipv6_e_normalizado(client: TestClient, store: _MemoriaSessoes) -> None:
    _errar(client, **{"X-Real-IP": "2001:DB8:0:0::1"})

    assert set(store.falhas) == {"2001:db8::1"}


def test_x_real_ip_repetido_cai_no_peer(client: TestClient, store: _MemoriaSessoes) -> None:
    """Duas linhas de X-Real-IP valem o mesmo que uma lista: o peer (revisão do #106)."""
    client.post(
        "/v1/sessao",
        json={"usuario": USUARIO, "senha": "x"},
        headers=[("X-Real-IP", "203.0.113.7"), ("X-Real-IP", "203.0.113.8")],
    )

    assert set(store.falhas) == {"testclient"}


# ----------------------------------------------------------------- contas (#201, ADR 0015)
NOVA = "girafa azul no telhado 47"


@pytest.fixture
def contas() -> _MemoriaContas:
    return _MemoriaContas()


@pytest.fixture
def cliente(
    settings: Settings, store: _MemoriaSessoes, contas: _MemoriaContas
) -> Iterator[TestClient]:
    app = _app(settings, store, contas)
    with TestClient(app, base_url="https://testserver") as test_client:
        yield test_client


def _codigo(resposta: Any) -> tuple[int, str]:
    return resposta.status_code, resposta.json()["error"]["code"]


def _login(cliente: TestClient, usuario: str, senha: str) -> Any:
    return cliente.post("/v1/sessao", json={"usuario": usuario, "senha": senha})


def _trocar(cliente: TestClient, csrf: str, atual: str, nova: str) -> Any:
    return cliente.post(
        "/v1/sessao/senha",
        json={"senha_atual": atual, "senha_nova": nova},
        headers={CSRF_HEADER: csrf},
    )


@pytest.mark.parametrize("usuario", ["529.982.247-25", "52998224725", "a b", "ab\x00c", "\u212aen"])
def test_login_fora_do_formato_nem_consulta_o_banco(
    cliente: TestClient, contas: _MemoriaContas, monkeypatch: pytest.MonkeyPatch, usuario: str
) -> None:
    async def falha(_login: str) -> None:
        pytest.fail("consultou o banco")

    monkeypatch.setattr(contas, "por_login", falha)

    assert _codigo(_login(cliente, usuario, SENHA)) == (401, "credenciais_invalidas")
    assert contas.auditoria == [("login_falhou", None, None)]


def test_conta_inativa_responde_como_senha_errada(
    cliente: TestClient, contas: _MemoriaContas
) -> None:
    conta = contas.nova("consultor.um", SENHA, ativa=False, temporaria_vencida=True)

    assert _codigo(_login(cliente, "consultor.um", SENHA)) == (401, "credenciais_invalidas")
    assert contas.auditoria == [("login_falhou", None, conta.id)]


def test_temporaria_vencida_so_aparece_com_a_senha_certa(
    cliente: TestClient, contas: _MemoriaContas, store: _MemoriaSessoes
) -> None:
    contas.nova("consultor.um", SENHA, troca_de_senha_obrigatoria=True, temporaria_vencida=True)

    assert _codigo(_login(cliente, "consultor.um", "errada")) == (401, "credenciais_invalidas")
    assert _codigo(_login(cliente, "consultor.um", SENHA)) == (401, "senha_temporaria_expirada")
    assert store.falhas == {"testclient": 2}  # as duas contam no limite


def test_troca_obrigatoria_so_libera_a_sessao_ate_a_senha_nova(
    cliente: TestClient, contas: _MemoriaContas
) -> None:
    contas.nova("consultor.um", SENHA, troca_de_senha_obrigatoria=True)
    entrou = _login(cliente, "consultor.um", SENHA).json()
    csrf = entrou["csrf_token"]

    assert entrou["troca_de_senha_obrigatoria"] is True
    assert cliente.get("/v1/sessao").status_code == 200
    for metodo, url in (("get", "/v1/conversas"), ("get", "/openapi.json"), ("post", "/v1/chat")):
        resposta = cliente.request(metodo, url, headers={CSRF_HEADER: csrf})
        assert _codigo(resposta) == (403, "troca_de_senha_obrigatoria"), url
    trocada = _trocar(cliente, csrf, SENHA, NOVA)

    assert trocada.status_code == 200, trocada.text
    assert trocada.headers["cache-control"] == "no-store"
    assert trocada.json()["troca_de_senha_obrigatoria"] is False
    assert trocada.json()["csrf_token"] != csrf
    chat = cliente.post(
        "/v1/chat", json={"question": "oi"}, headers={CSRF_HEADER: trocada.json()["csrf_token"]}
    )
    assert chat.status_code == 200
    assert _codigo(_login(cliente, "consultor.um", SENHA)) == (401, "credenciais_invalidas")
    assert _login(cliente, "consultor.um", NOVA).status_code == 200


def test_troca_derruba_as_outras_sessoes_da_conta(
    settings: Settings, store: _MemoriaSessoes, contas: _MemoriaContas
) -> None:
    app = _app(settings, store, contas)
    with (
        TestClient(app, base_url="https://testserver") as um,
        TestClient(app, base_url="https://testserver") as outro,
    ):
        csrf = _entrar(um)
        _entrar(outro)
        assert _trocar(um, csrf, SENHA, NOVA).status_code == 200

        assert um.get("/v1/sessao").status_code == 200
        assert _codigo(outro.get("/v1/sessao")) == (401, "sessao_necessaria")


@pytest.mark.parametrize(
    ("nova", "codigo"),
    [
        ("girafa azul", "senha_curta"),
        ("a" * 200, "senha_longa"),
        ("senha123senha123", "senha_comum"),
        ("meu login escritorio aqui", "senha_igual_usuario"),
        ("girafa\tazul no telhado", "validation_error"),
    ],
)
def test_troca_recusa_a_senha_fora_da_politica(cliente: TestClient, nova: str, codigo: str) -> None:
    resposta = _trocar(cliente, _entrar(cliente), SENHA, nova)

    assert _codigo(resposta) == (422, codigo)
    assert nova not in resposta.text


def test_troca_com_a_atual_errada_e_403_e_conta_no_limite(
    cliente: TestClient, store: _MemoriaSessoes
) -> None:
    csrf = _entrar(cliente)

    for _ in range(store.max_falhas):
        assert _codigo(_trocar(cliente, csrf, "x", NOVA)) == (403, "senha_atual_incorreta")
    assert _codigo(_trocar(cliente, csrf, SENHA, NOVA)) == (429, "muitas_tentativas")


@pytest.mark.parametrize("leitura", [2, 3])
@pytest.mark.parametrize("campos", [{"papel": "admin", "versao_sessao": 1}, {"ativa": False}])
def test_conta_que_muda_no_meio_da_troca_perde_a_sessao(
    cliente: TestClient,
    contas: _MemoriaContas,
    store: _MemoriaSessoes,
    monkeypatch: pytest.MonkeyPatch,
    leitura: int,
    campos: dict[str, Any],
) -> None:
    """Rodada 1 do Lince no #315: a versão conferida pela sessão vale até a escrita. A conta muda,
    com o MESMO hash, antes da releitura da rota (2) ou entre ela e a gravação (3)."""
    conta = contas.nova("consultor.um", SENHA)
    csrf = _login(cliente, "consultor.um", SENHA).json()["csrf_token"]
    leituras = 0
    por_id = contas.por_id

    async def com_mudanca(conta_id: str) -> Conta | None:
        nonlocal leituras
        leituras += 1
        if leituras == leitura:
            contas.mudar(conta, **campos)
        lida = await por_id(conta_id)
        if leituras + 1 == leitura == 3:
            contas.mudar(conta, **campos)
        return lida

    monkeypatch.setattr(contas, "por_id", com_mudanca)
    resposta = _trocar(cliente, csrf, SENHA, NOVA)

    assert _codigo(resposta) == (401, "sessao_necessaria")
    assert "set-cookie" not in resposta.headers
    assert (contas.contas[conta.id].senha_hash, store.sessoes) == (conta.senha_hash, {})
    assert "senha_trocada" not in [e for e, _, _ in contas.auditoria]


def test_a_nova_nao_repete_a_temporaria_nem_a_atual(
    cliente: TestClient, contas: _MemoriaContas
) -> None:
    assert _codigo(_trocar(cliente, _entrar(cliente), SENHA, SENHA)) == (422, "senha_igual_atual")
    contas.nova("consultor.um", SENHA, troca_de_senha_obrigatoria=True)
    csrf = _login(cliente, "consultor.um", SENHA).json()["csrf_token"]
    assert _codigo(_trocar(cliente, csrf, SENHA, SENHA)) == (422, "senha_igual_temporaria")


def test_conta_desativada_ou_com_outra_versao_perde_a_sessao_aberta(
    cliente: TestClient, contas: _MemoriaContas
) -> None:
    conta = contas.nova("consultor.um", SENHA)
    for campos in ({"ativa": False}, {"versao_sessao": 1}):
        contas.mudar(conta, ativa=True, versao_sessao=0)
        assert _login(cliente, "consultor.um", SENHA).status_code == 200
        contas.mudar(conta, **campos)
        assert _codigo(cliente.get("/v1/sessao")) == (401, "sessao_necessaria")


def test_bootstrap_cria_reativa_e_nao_troca_a_senha(
    settings: Settings, store: _MemoriaSessoes, contas: _MemoriaContas
) -> None:
    """Decisões do Maestro na #201: a APP_PASSWORD vale só na criação, e sem nenhum admin ativo a
    conta APP_USER volta como admin."""

    def subir(**extra: Any) -> None:
        app = _app(settings, store, contas, **extra)
        with TestClient(app, base_url="https://testserver") as c:
            assert _login(c, USUARIO, SENHA).status_code == 200

    subir()
    (admin,) = contas.contas.values()
    subir(app_password=SecretStr(NOVA))  # outra senha na variável: vale a gravada
    contas.mudar(admin, ativa=False, papel="usuario")
    subir()

    final = contas.contas[admin.id]
    assert list(contas.contas) == [admin.id]
    assert (final.papel, final.ativa, final.senha_hash) == ("admin", True, admin.senha_hash)


@pytest.mark.parametrize("valor", ["ab", "com espaço", "529.982.247-25", "52998224725", "x" * 65])
def test_app_user_invalido_falha_na_subida_sem_repetir_o_valor(
    settings: Settings, valor: str
) -> None:
    with pytest.raises(ValueError, match="APP_USER precisa ter") as erro:
        Settings(_env_file=None, **(settings.model_dump() | {"app_user": valor}))  # type: ignore[arg-type]
    assert valor not in str(erro.value)
