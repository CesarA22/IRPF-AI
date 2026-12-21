"""`/ready` contra Neo4j, Redis e Postgres reais."""

import time

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from irpf_ai.api.app import create_app
from irpf_ai.core.config import Settings

pytestmark = pytest.mark.integration


def test_ready_200_com_os_servicos_no_ar(integration_settings: Settings) -> None:
    with TestClient(create_app(integration_settings)) as client:
        response = client.get("/ready")

    assert response.status_code == 200, response.text
    assert response.json()["checks"] == {
        "neo4j": "ok", "redis": "ok", "postgres": "ok", "agente": "ok"
    }  # fmt: skip


def test_ready_503_com_redis_fora_do_ar_e_responde_no_prazo(
    integration_settings: Settings,
) -> None:
    # Porta 1: nada escuta (model_copy não valida: o segredo vai como SecretStr). O /ready precisa responder dentro do timeout por dependência.
    fora = integration_settings.model_copy(
        update={"redis_url": SecretStr("redis://127.0.0.1:1/0"), "ready_timeout_s": 1.0}
    )
    with TestClient(create_app(fora)) as client:
        inicio = time.perf_counter()
        response = client.get("/ready")
        duracao = time.perf_counter() - inicio

    assert response.status_code == 503
    checks = response.json()["checks"]
    assert checks["redis"] in {"falha", "timeout"}
    assert (checks["neo4j"], checks["postgres"]) == ("ok", "ok")
    assert duracao < 3
