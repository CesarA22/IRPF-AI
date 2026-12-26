"""A app sobe com o agente real e responde uma pergunta do catálogo pelo /v1/chat."""

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoConversas
from irpf_ai.core.config import Settings
from tests.conftest import liberar_sessao
from tests.integration.conftest import Neo4jConn
from tests.integration.test_ferramentas_grafo import grafo_carregado  # noqa: F401 (fixture)

pytestmark = pytest.mark.integration


def _eventos(corpo: str) -> list[dict[str, object]]:
    return [json.loads(linha[len("data: "):]) for linha in corpo.splitlines()
            if linha.startswith("data: ")]  # fmt: skip


@pytest.mark.usefixtures("grafo_carregado")
def test_app_responde_pelo_agente_real_e_ready_acusa_o_agente(
    integration_settings: Settings, neo4j_exclusivo: Neo4jConn
) -> None:
    assert integration_settings.answer_agent == "real"
    # O cache de respostas fica no Redis compartilhado: com um build só do teste, a chave (que
    # inclui o build) não é a de mais ninguém, e o TTL curto a tira logo (#289).
    # O grafo do teste fica no Neo4j exclusivo do módulo (o do `grafo_carregado`), e a app lê ele.
    settings = integration_settings.model_copy(
        update={
            "neo4j_uri": neo4j_exclusivo.uri,
            "neo4j_username": neo4j_exclusivo.username,
            "neo4j_password": SecretStr(neo4j_exclusivo.password),
            "git_commit": f"teste-{uuid.uuid4().hex}",
            "agent_cache_ttl_s": 60,
        }
    )
    # Nada injetado além da sessão (o teste é do agente, não do login).
    # Sem auditoria: o Postgres da sessão pode ser compartilhado, e o teste não é dela (#289).
    app = create_app(settings, chat_conversas=NoConversas(), chat_audit=NoAudit())
    with TestClient(liberar_sessao(app)) as client:
        resposta = client.post(
            "/v1/chat",
            json={"question": "Quais tipos de ativo existem e quais contribuintes os usam?"},
        )
        ready = client.get("/ready")

    assert resposta.status_code == 200
    eventos = _eventos(resposta.text)
    final = eventos[-1]
    assert final["type"] == "done"
    result = final["result"]
    assert isinstance(result, dict)
    assert result["abstained"] is False
    assert "“Imóvel” (TI-IMOVEL): 2 itens em 2 dossiês: CT-001 e CT-002." in result["answer"]
    assert "agent_version" not in result  # perfil público do done (#137)
    assert next(e["stage"] for e in eventos if e["type"] == "status") == "roteando"
    assert ready.json()["checks"]["agente"] == "ok"
