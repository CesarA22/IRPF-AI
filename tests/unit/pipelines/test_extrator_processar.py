"""Ponto de entrada da fila do Extrator (#91, ADR 0009): recusas antes de tocar banco ou grafo."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
import structlog
from pydantic import SecretStr

from irpf_ai.core.config import Settings
from irpf_ai.core.security import pseudonimizar_cpf, pseudonimizar_texto
from irpf_ai.db import documentos
from irpf_ai.graph.membros import Membros
from irpf_ai.pipelines import extrator_processar
from irpf_ai.pipelines.documentos_sinteticos import lote
from tests.conftest import TEST_ENV


@pytest.fixture(autouse=True)
def _restaura_logging() -> Iterator[None]:
    """O ponto de entrada configura o logging do processo; o teste devolve o estado para os
    demais (o CLI de pipelines reconfigura o structlog só em parte)."""
    config_structlog = structlog.get_config()
    raiz = logging.getLogger()
    handlers, nivel = list(raiz.handlers), raiz.level
    yield
    structlog.configure(**config_structlog)
    raiz.handlers[:] = handlers
    raiz.setLevel(nivel)


def test_recusa_ambiente_diferente_do_container(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(_env_file=None, **TEST_ENV)  # type: ignore[arg-type]
    monkeypatch.setattr("irpf_ai.core.config.get_settings", lambda: settings)
    chamado: list[object] = []
    monkeypatch.setattr(extrator_processar, "rodar", lambda *a: chamado.append(a))
    assert extrator_processar.main(["--env", "development"]) == 2  # APP_ENV é "test"
    assert chamado == []


@pytest.mark.parametrize(
    "argv", [["--env", "production"], ["--env", "development", "--limite", "0"]]
)
def test_recusa_production_e_limite_invalido(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        extrator_processar.main(argv)


# ------------------------------------------------------- rodada 1 do Lince no #128


CHAVE = SecretStr("chave-de-teste-do-worker-do-extrator-" + "w" * 32)
DARF = next(d for d in lote(2, semente=7) if d.tipo == "TD-DARF" and d.esperado == "ok")
MARCADOR = "MARCADOR-SINTETICO-QX7"


def _gravado(documento_id: str) -> documentos.DocumentoGravado:
    paginas = [documentos.Pagina(n, pseudonimizar_texto("\n".join(p), CHAVE), None)
               for n, p in enumerate(DARF.paginas, start=1)]  # fmt: skip
    return documentos.DocumentoGravado(
        id=documento_id, hash_sha256="cd" * 32, dossie_id="SINT-CT-900", origem="teste",
        mime="application/pdf", ano_calendario=2025, metadados={}, extracao_status="em_andamento",
        recebido_em=datetime.now(UTC), paginas=paginas,
    )  # fmt: skip


def _falsos(monkeypatch: pytest.MonkeyPatch, obter: Any, marcar: Any, ids: list[str]) -> None:
    async def reservar(_engine: Any, _limite: int) -> list[str]:
        return ids

    async def membros(_graph: Any, _hash: str) -> Membros:
        pseudo = pseudonimizar_cpf(DARF.cpfs["contribuinte"], CHAVE)
        return Membros("SINT-CT-900", 2025, True, frozenset({pseudo}))

    monkeypatch.setattr(documentos, "reservar_pendentes", reservar)
    monkeypatch.setattr(documentos, "obter", obter)
    monkeypatch.setattr(documentos, "marcar_extracao", marcar)

    async def nao_alheio(_graph: Any, _hash: str) -> bool:
        return False

    monkeypatch.setattr(extrator_processar, "membros_do_dossie", membros)
    monkeypatch.setattr(extrator_processar, "_lido_por_outra_carga", nao_alheio)


def test_falha_na_marcacao_nao_derruba_o_lote(monkeypatch: pytest.MonkeyPatch) -> None:  # item 6
    lidos: list[str] = []
    marcados: list[tuple[str, str]] = []

    async def obter(_engine: Any, documento_id: str) -> documentos.DocumentoGravado:
        lidos.append(documento_id)
        if documento_id == "id-1":
            raise RuntimeError(MARCADOR)
        return _gravado(documento_id)

    async def marcar(_engine: Any, documento_id: str, status: str) -> bool:
        if documento_id == "id-1":
            raise ConnectionError("falha transitória")
        marcados.append((documento_id, status))
        return True

    _falsos(monkeypatch, obter, marcar, ["id-1", "id-2"])
    planos: list[dict[str, Any]] = []
    resumo = asyncio.run(extrator_processar.processar(
        None, None, ambiente="test", executar_plano=planos.append, limite=5,  # type: ignore[arg-type]
    ))  # fmt: skip
    assert lidos == ["id-1", "id-2"]  # o segundo foi processado
    assert marcados == [("id-2", "concluida")]
    assert (resumo["ok"], resumo["a_recuperar"]) == (1, ["id-1"])
    assert len(planos) == 1


class _Fechavel:
    async def dispose(self) -> None:
        return None

    async def close(self) -> None:
        return None


def test_cli_loga_so_id_e_tipo_do_erro(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:  # item 3
    settings = Settings(_env_file=None, **{**TEST_ENV, "app_env": "development"})  # type: ignore[arg-type]
    monkeypatch.setattr("irpf_ai.core.config.get_settings", lambda: settings)
    monkeypatch.setattr(extrator_processar, "create_db_engine", lambda _s: _Fechavel())
    monkeypatch.setattr(extrator_processar.GraphClient, "from_settings",
                        classmethod(lambda _cls, _s: _Fechavel()))  # fmt: skip

    async def obter(_engine: Any, _documento_id: str) -> None:
        raise RuntimeError(f"{MARCADOR} 529.982.247-25 texto da página")

    async def marcar(_engine: Any, _documento_id: str, _status: str) -> bool:
        return True

    _falsos(monkeypatch, obter, marcar, ["id-x"])
    assert extrator_processar.main(["--env", "development"]) == 0
    saida = capsys.readouterr()
    tudo = saida.out + saida.err
    assert MARCADOR not in tudo
    assert "529.982.247-25" not in tudo  # o CPF sintético completo, nas duas formas (o
    assert "52998224725" not in tudo  # horário do log pode ter "529" nos microssegundos)
    assert "Traceback" not in tudo
    assert "RuntimeError" in tudo  # só o tipo do erro
    assert '"erro": 1' in saida.out


# ---------------------------------------------------------- gancho do Classificador (#92)


def test_rodar_liga_o_gancho_do_classificador(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    chamado: dict[str, Any] = {}

    class _Fechavel:
        async def close(self) -> None: ...

        async def dispose(self) -> None: ...

    async def processar(*_: Any, **kw: Any) -> dict[str, Any]:
        chamado.update(kw)
        return {"reservados": 0}

    monkeypatch.setattr(extrator_processar, "create_db_engine", lambda _s: _Fechavel())
    monkeypatch.setattr(
        extrator_processar.GraphClient, "from_settings", classmethod(lambda _c, _s: _Fechavel())
    )
    monkeypatch.setattr(extrator_processar, "processar", processar)
    assert asyncio.run(extrator_processar.rodar(settings, 5)) == {"reservados": 0}
    assert callable(chamado["classificar"])
    assert chamado["limite"] == 5
