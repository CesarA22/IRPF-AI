"""Sessão do usuário único (#59): login, cookie, CSRF, limite de tentativas e CORS."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from irpf_ai.agents.stub import StubAnswerAgent
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoConversas, NoMemory
from irpf_ai.api.session import CSRF_HEADER, Sessao, get_session_store
from irpf_ai.core.config import Settings

USUARIO, SENHA = "escritorio", "senha-de-teste-forte"


class _MemoriaSessoes:
    """SessionStore em memória, com o mesmo comportamento do Redis para os testes."""

    def __init__(self, max_falhas: int = 3) -> None:
        self.sessoes: dict[str, Sessao] = {}
        self.falhas: dict[str, int] = {}
        self.max_falhas = max_falhas

    async def criar(self, usuario: str) -> Sessao:
        sessao = Sessao(
            usuario=usuario,
            csrf_token=f"csrf-{len(self.sessoes)}",
            token=f"tok-{len(self.sessoes)}",
        )
        self.sessoes[sessao.token] = sessao
        return sessao

    async def obter(self, token: str) -> Sessao | None:
        return self.sessoes.get(token)

    async def apagar(self, token: str) -> None:
        self.sessoes.pop(token, None)

    async def bloqueio_s(self, chave: str) -> int:
        return 42 if self.falhas.get(chave, 0) >= self.max_falhas else 0

    async def registrar_falha(self, chave: str) -> None:
        self.falhas[chave] = self.falhas.get(chave, 0) + 1

    async def limpar_falhas(self, chave: str) -> None:
        self.falhas.pop(chave, None)


def _app(settings: Settings, store: _MemoriaSessoes, **extra: object) -> FastAPI:
    config = settings.model_copy(
        update={"app_user": USUARIO, "app_password": SecretStr(SENHA), **extra}
    )
    app = create_app(
        config, answer_agent=StubAnswerAgent(), chat_memory=NoMemory(), chat_conversas=NoConversas()
    )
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
