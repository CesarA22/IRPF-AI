"""O contrato de contas, estatísticas, fixar e exportar (ADR 0015), publicado no OpenAPI antes da
implementação (#201, #202, #203). Mudar um destes modelos é mudança de contrato com o web: este
teste falha antes de o Vitral descobrir.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from irpf_ai.core.config import Settings
from tests.unit.test_sessao import (
    SENHA,
    USUARIO,
    _app,
    _entrar,
    _MemoriaContas,
    _MemoriaSessoes,
)

ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"

# (caminho, método) -> respostas documentadas que o web trata
ROTAS: dict[tuple[str, str], set[str]] = {
    ("/v1/sessao/senha", "post"): {"200", "401", "403", "422", "429"},
    ("/v1/admin/usuarios", "get"): {"200", "401", "403"},
    ("/v1/admin/usuarios", "post"): {"201", "401", "403", "409", "422"},
    ("/v1/admin/usuarios/{usuario_id}", "patch"): {"200", "401", "403", "404", "409", "422"},
    ("/v1/admin/usuarios/{usuario_id}/senha", "post"): {
        "200",
        "401",
        "403",
        "404",
        "409",
        "422",
    },
    ("/v1/admin/estatisticas", "get"): {"200", "401", "403", "404", "422", "501"},
    ("/v1/conversas/{conversa_id}", "patch"): {"200", "401", "403", "404", "409", "422", "501"},
    ("/v1/conversas/{conversa_id}/exportacao", "get"): {"200", "401", "403", "404", "422", "501"},
}

# esquema -> campos obrigatórios
OBRIGATORIOS: dict[str, set[str]] = {
    "SessaoResponse": {"id", "usuario", "nome", "papel", "troca_de_senha_obrigatoria",
                       "csrf_token"},
    "ConversaResumo": {"id", "titulo", "arquivada", "compartilhada", "fixada"},
    "TrocaDeSenha": {"senha_atual", "senha_nova"},
    "Conta": {"id", "usuario", "nome", "papel", "ativa", "troca_de_senha_obrigatoria",
              "criada_em", "ultimo_acesso_em", "senha_alterada_em",
              "senha_temporaria_expira_em"},
    "NovaConta": {"usuario", "nome", "papel"},
    "SenhaTemporaria": {"senha_temporaria", "expira_em"},
    "ContaCriada": {"conta", "senha_temporaria", "expira_em"},
    "Estatisticas": {"periodo", "geral", "por_usuario", "por_dia"},
    "Indicadores": {"turnos", "conversas", "contas_com_uso", "turnos_sem_medicao", "abstencoes",
                    "motivos_de_abstencao", "acertos_de_cache", "confianca_mediana",
                    "latencia_ms", "tokens", "custo_usd", "chamadas_sem_preco",
                    "erros_do_provedor", "citacoes_por_status"},
    "IndicadoresDaConta": {"usuario_id", "usuario", "nome", "ultimo_uso_em", "turnos"},
    "IndicadoresDoDia": {"dia", "turnos"},
    "ConversaExportada": {"versao", "id", "titulo", "criada_em", "exportada_em", "mensagens"},
    "MensagemExportada": {"papel", "conteudo", "criada_em", "estado", "abstencao", "afirmacoes",
                          "citacoes"},
    "AfirmacaoExportada": {"texto", "citacoes"},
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


@pytest.mark.parametrize(("caminho", "metodo"), ROTAS)
def test_422_do_contrato_e_o_erro_padronizado(
    openapi: dict[str, Any], caminho: str, metodo: str
) -> None:
    """Revisão do Lince no #251: o 422 publicado é o `ErrorResponse` que a api entrega, nunca o
    `HTTPValidationError` padrão do FastAPI (o cliente gerado leria o campo errado)."""
    resposta = openapi["paths"][caminho][metodo]["responses"].get("422")
    if resposta is None:
        return
    esquema = resposta["content"]["application/json"]["schema"]

    assert esquema == {"$ref": "#/components/schemas/ErrorResponse"}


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
    for entrada in ("NovaConta", "AlteracaoDeConta", "TrocaDeSenha"):
        assert schemas[entrada]["additionalProperties"] is False, entrada
    exportacao = openapi["paths"]["/v1/conversas/{conversa_id}/exportacao"]["get"]
    assert set(exportacao["responses"]["200"]["content"]) == {"application/json", "text/plain"}


def test_politica_de_senha_publicada(openapi: dict[str, Any]) -> None:
    """Decisão do Maestro no #251: de 15 a 128 na senha nova (fator único, NIST SP 800-63B-4);
    a temporária é do sistema (o admin não digita senha); a senha atual não tem mínimo."""
    schemas = openapi["components"]["schemas"]
    troca = schemas["TrocaDeSenha"]["properties"]

    assert (troca["senha_nova"]["minLength"], troca["senha_nova"]["maxLength"]) == (15, 128)
    assert schemas["SenhaTemporaria"]["properties"]["senha_temporaria"]["minLength"] == 20
    assert troca["senha_atual"]["minLength"] == 1
    assert not [c for c in schemas["NovaConta"]["properties"] if "senha" in c]
    assert "requestBody" not in openapi["paths"]["/v1/admin/usuarios/{usuario_id}/senha"]["post"]
    senha = openapi["paths"]["/v1/sessao/senha"]["post"]["responses"]
    for codigo in ("senha_curta", "senha_longa", "senha_comum", "senha_igual_usuario",
                   "senha_igual_temporaria", "senha_igual_atual"):  # fmt: skip
        assert codigo in senha["422"]["description"]
    assert "Retry-After" in senha["429"]["headers"]
    login = openapi["paths"]["/v1/sessao"]["post"]["responses"]["401"]["description"]
    assert "senha_temporaria_expirada" in login


# ------------ as rotas respondem 501 até a implementação, com sessão, CSRF e papel conferidos


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    app = _app(settings, _MemoriaSessoes(), _MemoriaContas())
    with TestClient(app, base_url="https://testserver") as c:
        yield c


PEDIDOS: list[tuple[str, str, dict[str, Any] | None, int]] = [
    ("get", "/v1/admin/estatisticas?de=2026-12-01&ate=2026-12-26", None, 202),
    ("patch", f"/v1/conversas/{ID}", {"fixada": True}, 203),
    ("get", f"/v1/conversas/{ID}/exportacao?formato=json", None, 203),
]  # fmt: skip
# As implementadas (#201): a sessão, o CSRF e o papel valem igual.
CONTAS: list[tuple[str, str, dict[str, Any] | None, int]] = [
    ("get", "/v1/admin/usuarios", None, 201),
    ("post", "/v1/admin/usuarios", {"usuario": "consultor.um", "nome": "Um", "papel": "usuario"},
     201),
    ("patch", f"/v1/admin/usuarios/{ID}", {"ativa": False}, 201),
    ("post", f"/v1/admin/usuarios/{ID}/senha", None, 201),
    ("post", "/v1/sessao/senha", {"senha_atual": "a", "senha_nova": "b" * 15}, 201),
]  # fmt: skip
ADMIN = [p for p in [*PEDIDOS, *CONTAS] if "/v1/admin/" in p[1]]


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


@pytest.mark.parametrize(("metodo", "url", "corpo", "issue"), [*PEDIDOS, *CONTAS])
def test_rota_exige_sessao(
    client: TestClient, metodo: str, url: str, corpo: dict[str, Any] | None, issue: int
) -> None:
    del issue
    assert client.request(metodo, url, json=corpo).status_code == 401


@pytest.mark.parametrize(
    ("metodo", "url", "corpo", "issue"), [p for p in [*PEDIDOS, *CONTAS] if p[0] != "get"]
)
def test_mutacao_exige_csrf(
    client: TestClient, metodo: str, url: str, corpo: dict[str, Any] | None, issue: int
) -> None:
    del issue
    _entrar(client)

    resposta = client.request(metodo, url, json=corpo)

    assert resposta.status_code == 403
    assert resposta.json()["error"]["code"] == "csrf_invalido"


@pytest.mark.parametrize(("metodo", "url", "corpo", "issue"), ADMIN)
def test_rota_de_admin_recusa_o_usuario(
    settings: Settings,
    metodo: str,
    url: str,
    corpo: dict[str, Any] | None,
    issue: int,
) -> None:
    """Com o papel `usuario`, sessão e CSRF válidos, toda rota de admin dá 403
    `papel_insuficiente` (sugestão do Lince no #251)."""
    del issue
    contas = _MemoriaContas()
    contas.nova("consultor.um", SENHA)
    app = _app(settings, _MemoriaSessoes(), contas)
    with TestClient(app, base_url="https://testserver") as client:
        entrou = client.post("/v1/sessao", json={"usuario": "consultor.um", "senha": SENHA})
        csrf = entrou.json()["csrf_token"]
        resposta = client.request(metodo, url, json=corpo, headers={"X-CSRF-Token": csrf})

    assert resposta.status_code == 403
    assert resposta.json()["error"]["code"] == "papel_insuficiente"


@pytest.mark.parametrize(
    ("metodo", "url", "corpo"),
    [
        ("patch", f"/v1/admin/usuarios/{ID}", {}),
        ("patch", f"/v1/admin/usuarios/{ID}", {"nome": "   "}),  # strip e vazio: 422
        (
            "post",
            "/v1/admin/usuarios",
            {"usuario": "consultor.um", "nome": " ", "papel": "usuario"},
        ),
        # nome e login com cara de documento, e caractere de controle, nunca são gravados
        (
            "post",
            "/v1/admin/usuarios",
            {"usuario": "52998224725", "nome": "Um", "papel": "usuario"},
        ),
        (
            "post",
            "/v1/admin/usuarios",
            {"usuario": "consultor.um", "nome": "Um 529.982.247-25", "papel": "usuario"},
        ),
        ("patch", f"/v1/admin/usuarios/{ID}", {"nome": "Um\x00Dois"}),
        ("patch", f"/v1/conversas/{ID}", {}),
        ("get", f"/v1/conversas/{ID}/exportacao?formato=outro", None),
    ],
)
def test_requisicao_invalida_volta_o_erro_padronizado(
    client: TestClient, metodo: str, url: str, corpo: dict[str, Any] | None
) -> None:
    csrf = _entrar(client)

    resposta = client.request(metodo, url, json=corpo, headers={"X-CSRF-Token": csrf})

    assert resposta.status_code == 422
    assert resposta.json()["error"]["code"] == "validation_error"


def test_sessao_traz_nome_papel_e_troca_obrigatoria(client: TestClient) -> None:
    """O admin do bootstrap: o nome é o APP_USER, o papel é admin, sem troca obrigatória."""
    _entrar(client)

    corpo = client.get("/v1/sessao").json()

    assert {k: corpo[k] for k in ("usuario", "nome", "papel", "troca_de_senha_obrigatoria")} == {
        "usuario": USUARIO, "nome": USUARIO, "papel": "admin", "troca_de_senha_obrigatoria": False
    }  # fmt: skip
    assert len(corpo["id"]) == 32
    assert int(corpo["id"], 16) >= 0


def test_login_com_caixa_mista_sai_em_minusculas_nos_dois_endpoints(settings: Settings) -> None:
    """O login é gravado em minúsculas e aceito em qualquer caixa (#201); o `nome` da conta do
    bootstrap é o APP_USER como configurado."""
    app = _app(settings, _MemoriaSessoes(), app_user="Consultor.Um")
    with TestClient(app, base_url="https://testserver") as client:
        for digitado in ("consultor.um", "Consultor.Um"):
            entrou = client.post("/v1/sessao", json={"usuario": digitado, "senha": SENHA})
            lida = client.get("/v1/sessao")
            for resposta in (entrou, lida):
                assert resposta.status_code == 200, resposta.text
                corpo = resposta.json()
                assert (corpo["usuario"], corpo["nome"]) == ("consultor.um", "Consultor.Um")
            assert entrou.json()["id"] == lida.json()["id"]
