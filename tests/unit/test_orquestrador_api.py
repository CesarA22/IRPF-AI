"""Rota do checklist do Orquestrador (#169), com o domínio falso."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from irpf_ai.agents.orquestrador import checklist
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.api.deps import get_graph
from irpf_ai.api.routers import orquestrador as rotas
from irpf_ai.checks.verificador.motor import DossieInexistenteError
from irpf_ai.core.config import Settings
from tests.conftest import liberar_sessao

ITEM = checklist.ItemChecklist(
    origem="patrimonio", alvo="ItemPatrimonial:SINT-CT-001/quotas-beta",
    tipo="TI-PARTICIPACAO-SOCIETARIA", grupo="G2", condicao="houve alteração societária no ano",
    exigido=True, tipos_aceitos=("TD-ATO-SOCIETARIO",), situacao="faltando", documentos=(),
    refs=("TipoItem:TI-PARTICIPACAO-SOCIETARIA",), status_grafo1=("aprovado",),
)  # fmt: skip


@pytest.fixture
def client(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    async def montar(_graph: Any, dossie: str) -> checklist.Checklist:
        if dossie != "SINT-CT-001":
            raise DossieInexistenteError(dossie)
        return checklist.Checklist(dossie=dossie, ano_calendario=2026, itens=(ITEM,))

    monkeypatch.setattr(rotas.checklist, "montar", montar)
    app = liberar_sessao(create_app(settings, chat_memory=NoMemory(), chat_audit=NoAudit()))
    app.dependency_overrides[get_graph] = lambda: object()
    with TestClient(app) as c:
        yield c


def test_le_o_checklist(client: TestClient) -> None:
    r = client.get("/v1/dossies/SINT-CT-001/checklist")
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["dossie"] == "SINT-CT-001"
    assert corpo["itens"][0]["situacao"] == "faltando"
    assert corpo["itens"][0]["tipos_aceitos"] == ["TD-ATO-SOCIETARIO"]


def test_dossie_inexistente_e_404(client: TestClient) -> None:
    r = client.get("/v1/dossies/SINT-CT-999/checklist")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "dossie_nao_encontrado"


def test_id_fora_do_formato_e_422(client: TestClient) -> None:
    assert client.get("/v1/dossies/-x/checklist").status_code == 422
