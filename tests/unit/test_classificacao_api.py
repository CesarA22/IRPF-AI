"""Rotas de classificação do documento pelo consultor (#92), com o grafo falso."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from irpf_ai.agents.classificador import taxonomia
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.api.deps import get_graph
from irpf_ai.api.routers import classificacao as rotas
from irpf_ai.core.config import Settings
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed
from tests.conftest import SESSAO_DE_TESTE, liberar_sessao

DOC = "0123456789abcdef0123456789abcdef"
BASE = f"/v1/documents/{DOC}/classificacao"
LIDO: dict[str, Any] = {
    "status": "proposto",
    "tipo_codigo": "TD-DARF",
    "secoes": [8, 12],
    "pasta": None,
    "fora_do_escopo": False,
    "correcao_fontes": None,
    "camada": "extrator",
    "confianca": 0.95,
    "versao": "classificador-0.2",
    "justificativa": ["Frase fixa."],
    "fontes": ["TipoDocumento:TD-DARF"],
    "candidatos": [],
    "motivo": None,
    "tipo_proposto": None,
    "secoes_propostas": [],
    "confirmado_por": None,
    "confirmado_em": None,
    "classificado_em": "2026-12-22T10:00:00Z",
}


class _Grafo:
    def __init__(self) -> None:
        self.lido: dict[str, Any] | None = dict(LIDO)
        self.chamadas: list[tuple[str, Any]] = []


@pytest.fixture
def grafo(monkeypatch: pytest.MonkeyPatch) -> _Grafo:
    g = _Grafo()

    async def ler(_graph: Any, documento_id: str) -> dict[str, Any] | None:
        return g.lido

    async def confirmar(
        _graph: Any, documento_id: str, tipo: str, secoes: list[int], usuario: str
    ) -> tuple[bool, str] | None:
        g.chamadas.append(("confirmar", (tipo, secoes, usuario)))
        if g.lido is None:
            return None
        confere = (tipo, secoes) == (g.lido["tipo_codigo"], g.lido["secoes"])
        return confere, "confirmado" if confere else str(g.lido["status"])

    async def corrigir(_graph: Any, documento_id: str, **kw: Any) -> bool:
        g.chamadas.append(("corrigir", kw))
        return True

    async def decisoes(_graph: Any) -> list[dict[str, Any]]:
        return [
            {
                "status": "corrigido",
                "camada": "regra_titulo",
                "tipo_codigo": "TD-DARF",
                "secoes": [8],
                "tipo_proposto": "TD-DARF",
                "secoes_propostas": [8, 12],
            }
        ]

    async def do_grafo(_graph: Any) -> Any:
        return taxonomia.de_seed(carregar_seed(DIR_PADRAO), {"TD-DARF": "P-TESTE"})

    for nome, f in {
        "ler": ler,
        "confirmar": confirmar,
        "corrigir": corrigir,
        "decisoes": decisoes,
    }.items():
        monkeypatch.setattr(rotas.grafo, nome, f)
    monkeypatch.setattr(rotas.taxonomia, "do_grafo", do_grafo)
    return g


@pytest.fixture
def client(settings: Settings, grafo: _Grafo) -> Iterator[TestClient]:
    app = liberar_sessao(create_app(settings, chat_memory=NoMemory(), chat_audit=NoAudit()))
    app.dependency_overrides[get_graph] = lambda: object()
    with TestClient(app) as c:
        yield c


def test_le_a_classificacao(client: TestClient) -> None:
    r = client.get(BASE)
    assert r.status_code == 200
    corpo = r.json()
    assert (corpo["tipo_codigo"], corpo["secoes"], corpo["fora_do_escopo"]) == (
        "TD-DARF",
        [8, 12],
        False,
    )
    assert corpo["fontes"] == ["TipoDocumento:TD-DARF"]
    assert (corpo["proposta"]["tipo_codigo"], corpo["proposta"]["secoes"]) == ("TD-DARF", [8, 12])


def test_corrigido_mostra_as_refs_da_decisao_e_a_proposta_original(
    client: TestClient, grafo: _Grafo
) -> None:
    grafo.lido = {
        **LIDO,
        "status": "corrigido",
        "tipo_codigo": "TD-DOCUMENTO-ATIVIDADE-RURAL",
        "secoes": [14],
        "fora_do_escopo": True,
        "correcao_fontes": ["TipoDocumento:TD-DOCUMENTO-ATIVIDADE-RURAL", "SecaoDeclaracao:14"],
        "tipo_proposto": "TD-DARF",
        "secoes_propostas": [8, 12],
    }
    corpo = client.get(BASE).json()
    assert corpo["fora_do_escopo"] is True
    assert corpo["fontes"] == ["TipoDocumento:TD-DOCUMENTO-ATIVIDADE-RURAL", "SecaoDeclaracao:14"]
    assert corpo["proposta"]["tipo_codigo"] == "TD-DARF"
    assert corpo["proposta"]["secoes"] == [8, 12]
    assert corpo["proposta"]["fontes"] == ["TipoDocumento:TD-DARF"]


def test_documento_fora_da_ingestao_e_404(client: TestClient, grafo: _Grafo) -> None:
    grafo.lido = None
    assert client.get(BASE).status_code == 404
    corpo = {"tipo_codigo": "TD-DARF", "secoes": [8]}
    assert client.post(f"{BASE}/confirmacao", json=corpo).status_code == 404
    assert client.post(f"{BASE}/correcao", json=corpo).status_code == 404


def test_confirmacao_usa_o_usuario_da_sessao(client: TestClient, grafo: _Grafo) -> None:
    r = client.post(f"{BASE}/confirmacao", json={"tipo_codigo": "TD-DARF", "secoes": [12, 8]})
    assert r.status_code == 200
    assert r.json() == {"status": "confirmado"}
    assert grafo.chamadas == [("confirmar", ("TD-DARF", [8, 12], SESSAO_DE_TESTE.usuario))]


def test_confirmacao_de_outra_proposta_e_409(client: TestClient) -> None:
    r = client.post(f"{BASE}/confirmacao", json={"tipo_codigo": "TD-DARF", "secoes": [8]})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "proposta_nao_confere"


def test_correcao_leva_a_pasta_do_tipo_e_o_usuario(client: TestClient, grafo: _Grafo) -> None:
    r = client.post(f"{BASE}/correcao", json={"tipo_codigo": "TD-DARF", "secoes": [8]})
    assert r.status_code == 200
    assert grafo.chamadas == [
        (
            "corrigir",
            {
                "tipo_codigo": "TD-DARF",
                "secoes": [8],
                "pasta": "P-TESTE",
                "fora_do_escopo": False,
                "usuario": SESSAO_DE_TESTE.usuario,
            },
        )
    ]


def test_correcao_para_secao_fora_do_escopo_e_sinalizada(client: TestClient, grafo: _Grafo) -> None:
    corpo = {"tipo_codigo": "TD-DOCUMENTO-ATIVIDADE-RURAL", "secoes": [14]}
    assert client.post(f"{BASE}/correcao", json=corpo).status_code == 200
    assert grafo.chamadas[-1][1]["fora_do_escopo"] is True
    corpo = {"tipo_codigo": "TD-DARF", "secoes": [8]}
    assert client.post(f"{BASE}/correcao", json=corpo).status_code == 200
    assert grafo.chamadas[-1][1]["fora_do_escopo"] is False


def test_correcao_de_documento_nao_classificado_e_409(client: TestClient, grafo: _Grafo) -> None:
    grafo.lido = {**LIDO, "status": None}
    r = client.post(f"{BASE}/correcao", json={"tipo_codigo": "TD-DARF", "secoes": [8]})
    assert r.status_code == 409
    assert grafo.chamadas == []


def test_correcao_com_tipo_fora_da_taxonomia_e_422(client: TestClient, grafo: _Grafo) -> None:
    r = client.post(f"{BASE}/correcao", json={"tipo_codigo": "TD-INVENTADO", "secoes": [8]})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "tipo_desconhecido"
    assert grafo.chamadas == []


@pytest.mark.parametrize(
    "corpo",
    [
        {"tipo_codigo": "TD-DARF", "secoes": []},
        {"tipo_codigo": "TD-DARF", "secoes": [0]},
        {"tipo_codigo": "TD-DARF", "secoes": [15]},
        {"tipo_codigo": "TD-DARF", "secoes": [8, 8]},
        {"tipo_codigo": "TD-DARF", "secoes": [True]},
        {"tipo_codigo": "TD-DARF", "secoes": ["8"]},
        {"tipo_codigo": "TD-DARF", "secoes": [8.0]},
        {"tipo_codigo": "darf", "secoes": [8]},
        {"tipo_codigo": "TD-DARF", "secoes": [8], "pasta": "P-1"},
    ],
)
def test_corpo_invalido_e_422(client: TestClient, grafo: _Grafo, corpo: dict[str, Any]) -> None:
    assert client.post(f"{BASE}/correcao", json=corpo).status_code == 422
    assert client.post(f"{BASE}/confirmacao", json=corpo).status_code == 422
    assert grafo.chamadas == []


def test_id_que_nao_e_do_formato_e_422(client: TestClient) -> None:
    assert client.get("/v1/documents/nao-e-id/classificacao").status_code == 422


def test_metrica_de_aceite(client: TestClient) -> None:
    r = client.get("/v1/classificacao/aceite")
    assert r.status_code == 200
    corpo = r.json()
    assert (corpo["decididos"], corpo["aceite_estrito"], corpo["tipo_aceito"]) == (1, 0, 1)
    assert corpo["taxa_do_tipo"] == 1.0
    assert corpo["por_camada"] == {"regra_titulo": [0, 1]}
