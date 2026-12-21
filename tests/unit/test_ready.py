"""`/ready`: checagens em paralelo, com timeout por dependência e sem detalhe de erro."""

import asyncio
import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from irpf_ai.api.app import create_app
from irpf_ai.api.deps import get_ready_checks
from irpf_ai.api.readiness import Check, run_checks
from irpf_ai.core.config import Settings

SEGREDO = "senha-secreta@host-interno:7687"


async def _ok() -> None:
    return None


async def _falha() -> None:
    raise ConnectionError(SEGREDO)


def _lenta(segundos: float) -> Check:
    async def check() -> None:
        await asyncio.sleep(segundos)

    return check


async def test_resultados_por_dependencia() -> None:
    resultado = await run_checks({"a": _ok, "b": _falha, "c": _lenta(5)}, timeout_s=0.1)
    assert resultado == {"a": "ok", "b": "falha", "c": "timeout"}


async def test_checagens_rodam_em_paralelo() -> None:
    inicio = time.perf_counter()
    checks = {nome: _lenta(0.2) for nome in ("neo4j", "redis", "postgres")}

    resultado = await run_checks(checks, timeout_s=1)

    assert set(resultado.values()) == {"ok"}
    assert time.perf_counter() - inicio < 0.5  # em série seriam 0,6 s


@pytest.fixture
def app_com_checks(settings: Settings) -> Iterator[tuple[TestClient, dict[str, Check]]]:
    checks: dict[str, Check] = {"neo4j": _ok, "redis": _ok, "postgres": _ok}
    app = create_app(settings)
    app.dependency_overrides[get_ready_checks] = lambda: checks
    with TestClient(app) as client:
        yield client, checks


def test_ready_200_quando_tudo_responde(
    app_com_checks: tuple[TestClient, dict[str, Check]],
) -> None:
    client, _ = app_com_checks

    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "checks": {"neo4j": "ok", "redis": "ok", "postgres": "ok"},
    }


def test_ready_503_diz_so_o_nome_da_dependencia(
    app_com_checks: tuple[TestClient, dict[str, Check]],
) -> None:
    client, checks = app_com_checks
    checks["redis"] = _falha

    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "checks": {"neo4j": "ok", "redis": "falha", "postgres": "ok"},
    }
    assert "senha" not in response.text
    assert "host-interno" not in response.text


def test_health_nao_toca_em_dependencias(
    app_com_checks: tuple[TestClient, dict[str, Check]],
) -> None:
    client, checks = app_com_checks
    checks.update(neo4j=_falha, redis=_falha, postgres=_falha)

    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 503
