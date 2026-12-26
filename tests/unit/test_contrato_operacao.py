"""O contrato de contas, estatísticas, fixar e exportar (ADR 0015), publicado no OpenAPI antes da
implementação (#201, #202, #203). Mudar um destes modelos é mudança de contrato com o web: este
teste falha antes de o Vitral descobrir.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from irpf_ai.core.config import Settings
from tests.unit.test_sessao import USUARIO, _app, _entrar, _MemoriaSessoes

ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"

# (caminho, método) -> respostas documentadas que o web trata
ROTAS: dict[tuple[str, str], set[str]] = {
    ("/v1/sessao/senha", "post"): {"200", "401", "403", "422", "429", "501"},
    ("/v1/admin/usuarios", "get"): {"200", "401", "403", "501"},
    ("/v1/admin/usuarios", "post"): {"201", "401", "403", "409", "422", "501"},
    ("/v1/admin/usuarios/{usuario_id}", "patch"): {"200", "401", "403", "404", "409", "501"},
    ("/v1/admin/usuarios/{usuario_id}/senha", "post"): {"204", "401", "403", "404", "422", "501"},
    ("/v1/admin/estatisticas", "get"): {"200", "401", "403", "422", "501"},
    ("/v1/conversas/{conversa_id}", "patch"): {"200", "401", "403", "404", "409", "501"},
    ("/v1/conversas/{conversa_id}/exportacao", "get"): {"200", "401", "404", "501"},
}

# esquema -> campos obrigatórios
OBRIGATORIOS: dict[str, set[str]] = {
    "SessaoResponse": {"usuario", "nome", "papel", "troca_de_senha_obrigatoria", "csrf_token"},
    "TrocaDeSenha": {"senha_atual", "senha_nova"},
    "Conta": {"id", "usuario", "nome", "papel", "ativa", "troca_de_senha_obrigatoria",
              "criada_em", "ultimo_acesso_em", "senha_alterada_em"},
    "NovaConta": {"usuario", "nome", "papel", "senha_provisoria"},
    "RedefinicaoDeSenha": {"senha_provisoria"},
    "Estatisticas": {"periodo", "geral", "por_usuario", "por_dia"},
    "Indicadores": {"turnos", "conversas", "contas_com_uso", "abstencoes", "motivos_de_abstencao",
                    "acertos_de_cache", "latencia_ms", "tokens", "custo_usd",
                    "erros_do_provedor", "citacoes_por_status"},
    "IndicadoresDaConta": {"usuario_id", "usuario", "nome", "ultimo_uso_em", "turnos"},
    "IndicadoresDoDia": {"dia", "turnos"},
    "ConversaExportada": {"versao", "id", "titulo", "criada_em", "exportada_em", "mensagens"},
    "MensagemExportada": {"papel", "conteudo", "criada_em", "citacoes"},
}  # fmt: skip


@pytest.fixture
def openapi(settings: Settings) -> dict[str, Any]:
    return _app(settings, _MemoriaSessoes()).openapi()


@pytest.mark.parametrize(("caminho", "metodo"), ROTAS)
def test_rota_do_contrato_esta_no_openapi(
    openapi: dict[str, Any], caminho: str, metodo: str
) -> None:
    respostas = set(openapi["paths"][caminho][metodo]["responses"])

    assert ROTAS[(caminho, metodo)] <= respostas


@pytest.mark.parametrize("esquema", OBRIGATORIOS)
def test_campos_obrigatorios_do_contrato(openapi: dict[str, Any], esquema: str) -> None:
    schema = openapi["components"]["schemas"][esquema]

    assert OBRIGATORIOS[esquema] <= set(schema.get("required", []))


def test_papeis_e_campos_novos(openapi: dict[str, Any]) -> None:
    schemas = openapi["components"]["schemas"]

    papel = schemas["SessaoResponse"]["properties"]["papel"]
    assert papel["enum"] == ["admin", "usuario"]
    assert "fixada" in schemas["ConversaResumo"]["properties"]
    assert "fixada" in schemas["AtualizarConversa"]["properties"]
    assert set(schemas["AlteracaoDeConta"]["properties"]) == {"nome", "papel", "ativa"}
    for entrada in ("NovaConta", "AlteracaoDeConta", "RedefinicaoDeSenha", "TrocaDeSenha"):
        assert schemas[entrada]["additionalProperties"] is False, entrada
    exportacao = openapi["paths"]["/v1/conversas/{conversa_id}/exportacao"]["get"]
    assert set(exportacao["responses"]["200"]["content"]) == {"application/json", "text/plain"}


# ------------ as rotas respondem 501 até a implementação, com sessão e CSRF conferidos


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(_app(settings, _MemoriaSessoes()), base_url="https://testserver") as c:
        yield c


PEDIDOS: list[tuple[str, str, dict[str, Any] | None, int]] = [
    ("post", "/v1/sessao/senha", {"senha_atual": "a", "senha_nova": "b" * 12}, 201),
    ("get", "/v1/admin/usuarios", None, 201),
    ("post", "/v1/admin/usuarios",
     {"usuario": "consultor.um", "nome": "Um", "papel": "usuario", "senha_provisoria": "x" * 12},
     201),
    ("patch", f"/v1/admin/usuarios/{ID}", {"ativa": False}, 201),
    ("post", f"/v1/admin/usuarios/{ID}/senha", {"senha_provisoria": "x" * 12}, 201),
    ("get", "/v1/admin/estatisticas?de=2026-12-01&ate=2026-12-26", None, 202),
    ("patch", f"/v1/conversas/{ID}", {"fixada": True}, 203),
    ("get", f"/v1/conversas/{ID}/exportacao?formato=json", None, 203),
]  # fmt: skip


@pytest.mark.parametrize(("metodo", "url", "corpo", "issue"), PEDIDOS)
def test_rota_responde_nao_implementado_com_sessao(
    client: TestClient, metodo: str, url: str, corpo: dict[str, Any] | None, issue: int
) -> None:
    csrf = _entrar(client)

    resposta = client.request(metodo, url, json=corpo, headers={"X-CSRF-Token": csrf})

    assert resposta.status_code == 501, resposta.text
    erro = resposta.json()["error"]
    assert erro["code"] == "nao_implementado"
    assert f"#{issue}" in erro["message"]


@pytest.mark.parametrize(("metodo", "url", "corpo", "issue"), PEDIDOS)
def test_rota_exige_sessao(
    client: TestClient, metodo: str, url: str, corpo: dict[str, Any] | None, issue: int
) -> None:
    del issue
    assert client.request(metodo, url, json=corpo).status_code == 401


@pytest.mark.parametrize(("metodo", "url", "corpo", "issue"), [p for p in PEDIDOS if p[0] != "get"])
def test_mutacao_exige_csrf(
    client: TestClient, metodo: str, url: str, corpo: dict[str, Any] | None, issue: int
) -> None:
    del issue
    _entrar(client)

    resposta = client.request(metodo, url, json=corpo)

    assert resposta.status_code == 403
    assert resposta.json()["error"]["code"] == "csrf_invalido"


def test_sessao_traz_nome_papel_e_troca_obrigatoria(client: TestClient) -> None:
    """Com o usuário único de hoje: o nome é o login, o papel é admin, sem troca obrigatória."""
    _entrar(client)

    corpo = client.get("/v1/sessao").json()

    assert {k: corpo[k] for k in ("usuario", "nome", "papel", "troca_de_senha_obrigatoria")} == {
        "usuario": USUARIO, "nome": USUARIO, "papel": "admin", "troca_de_senha_obrigatoria": False
    }  # fmt: skip
