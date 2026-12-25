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
from irpf_ai.checks.verificador.motor import DossieInexistenteError, RegraInvalidaError
from irpf_ai.core.config import Settings
from irpf_ai.db.documentos import PoolInsuficienteError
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


# ------------------------------------------------------------ orquestração (#169, parte 2)


@pytest.fixture
def chamadas(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    from irpf_ai.agents.orquestrador import execucao

    feitas: list[dict[str, Any]] = []

    async def orquestrar(_engine: Any, _graph: Any, dossie: str, **kw: Any) -> Any:
        feitas.append({"dossie": dossie, "limite": kw["limite"], "ambiente": kw["ambiente"]})
        if dossie == "SINT-CT-REGRA":
            raise RegraInvalidaError("V01")
        if dossie == "SINT-CT-POOL":
            raise PoolInsuficienteError
        if dossie != "SINT-CT-001":
            raise DossieInexistenteError(dossie)
        return execucao.Orquestracao(
            dossie=dossie,
            etapas=(execucao.Etapa(nome="extrator", estado="pendente", contagem={"pendentes": 2}),),
            verificador=None, completa=False, chamar_de_novo=True,
        )  # fmt: skip

    monkeypatch.setattr(rotas.execucao, "orquestrar", orquestrar)
    return feitas


@pytest.fixture
def cliente_orq(
    settings: Settings, chamadas: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    from irpf_ai.api.deps import get_db

    monkeypatch.setattr(rotas, "gancho", lambda db, graph: None)
    app = liberar_sessao(create_app(settings, chat_memory=NoMemory(), chat_audit=NoAudit()))
    app.dependency_overrides[get_graph] = lambda: object()
    app.dependency_overrides[get_db] = lambda: object()
    with TestClient(app) as c:
        yield c


def test_orquestracao_devolve_o_estado_das_etapas(
    cliente_orq: TestClient, chamadas: list[dict[str, Any]], settings: Settings
) -> None:
    r = cliente_orq.post("/v1/dossies/SINT-CT-001/orquestracao", json={"limite": 3})
    assert r.status_code == 200
    corpo = r.json()
    assert (corpo["chamar_de_novo"], corpo["etapas"][0]["estado"]) == (True, "pendente")
    assert chamadas == [{"dossie": "SINT-CT-001", "limite": 3, "ambiente": settings.app_env}]


def test_orquestracao_limite_padrao_e_fora_da_faixa(
    cliente_orq: TestClient, chamadas: list[dict[str, Any]]
) -> None:
    assert cliente_orq.post("/v1/dossies/SINT-CT-001/orquestracao", json={}).status_code == 200
    assert chamadas[-1]["limite"] == 10
    for corpo in ({"limite": 0}, {"limite": 51}, {"limite": 2, "extra": 1}):
        assert (
            cliente_orq.post("/v1/dossies/SINT-CT-001/orquestracao", json=corpo).status_code == 422
        )


def test_orquestracao_dossie_inexistente_e_404(cliente_orq: TestClient) -> None:
    r = cliente_orq.post("/v1/dossies/SINT-CT-999/orquestracao", json={})
    assert (r.status_code, r.json()["error"]["code"]) == (404, "dossie_nao_encontrado")


def test_orquestracao_em_production_e_503_sem_tocar_nos_bancos(settings: Settings) -> None:
    """Sem falso no domínio: a rota passa o `app_env` dela e a guarda recusa antes de ler."""
    from irpf_ai.api.deps import get_db

    producao = settings.model_copy(update={"app_env": "production"})
    app = liberar_sessao(create_app(producao, chat_memory=NoMemory(), chat_audit=NoAudit()))
    app.dependency_overrides[get_graph] = lambda: object()  # qualquer uso daria AttributeError
    app.dependency_overrides[get_db] = lambda: object()
    with TestClient(app) as c:
        r = c.post("/v1/dossies/SINT-CT-001/orquestracao", json={})
    assert (r.status_code, r.json()["error"]["code"]) == (503, "orquestracao_indisponivel")


def test_orquestracao_com_uma_conexao_so_no_pool_e_503(cliente_orq: TestClient) -> None:
    r = cliente_orq.post("/v1/dossies/SINT-CT-POOL/orquestracao", json={})
    erro = r.json()["error"]
    assert (r.status_code, erro["code"]) == (503, "orquestracao_indisponivel")
    assert "2 conexões" in erro["message"]  # quem opera sabe o que ajustar


def test_orquestracao_com_regra_fora_do_contrato_nao_diz_que_nada_foi_gravado(
    cliente_orq: TestClient,
) -> None:
    """A extração do lote já foi gravada nesta chamada: só a rodada do Verificador não foi."""
    r = cliente_orq.post("/v1/dossies/SINT-CT-REGRA/orquestracao", json={})
    erro = r.json()["error"]
    assert (r.status_code, erro["code"]) == (500, "verificador_inconsistente")
    assert "nada foi gravado" not in erro["message"]
    assert "a rodada do Verificador não foi gravada" in erro["message"]


def test_orquestracao_exige_sessao(settings: Settings, chamadas: list[dict[str, Any]]) -> None:
    app = create_app(settings, chat_memory=NoMemory(), chat_audit=NoAudit())
    app.dependency_overrides[get_graph] = lambda: object()
    with TestClient(app) as c:
        assert c.post("/v1/dossies/SINT-CT-001/orquestracao", json={}).status_code == 401
    assert chamadas == []
