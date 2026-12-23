"""Gravação da proposta do Classificador no :Documento e o gancho do pipeline (#92)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from structlog.testing import capture_logs

from irpf_ai.agents.classificador import gravacao, taxonomia
from irpf_ai.agents.classificador.modelos import Classificacao
from irpf_ai.agents.extrator.modelos import Campo, Extracao
from irpf_ai.db.documentos import DocumentoGravado, Pagina
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed

PSEUDONIMO = "a1" * 32
DARF = (
    "Receita Federal\nDARF\nDocumento de Arrecadação de Receitas Federais\n"
    f"03 CPF <cpf:{PSEUDONIMO}>\n04 Código 0190\n"
)


@dataclass(frozen=True)
class _Membros:
    pseudonimos: frozenset[str]


def _proposta(**kw: Any) -> Classificacao:
    base: dict[str, Any] = {
        "documento_id": "d",
        "tipo_codigo": "TD-DARF",
        "secoes": (8,),
        "pasta": "P-1",
        "camada": "extrator",
        "confianca": 0.95,
        "justificativa": ("Frase fixa.",),
        "fontes": ("TipoDocumento:TD-DARF", "SecaoDeclaracao:8"),
    }
    return Classificacao(**{**base, **kw})


def test_propriedades_da_proposta_sem_texto_do_documento() -> None:
    props = gravacao.propriedades(_proposta())
    assert props["classificacao_status"] == "proposto"
    assert props["tipo_codigo"] == "TD-DARF"
    assert props["secoes"] == [8]
    assert props["pasta"] == "P-1"
    assert props["classificacao_fontes"] == ["TipoDocumento:TD-DARF", "SecaoDeclaracao:8"]
    assert props["classificacao_candidatos"] is None  # sai do nó se havia de uma abstenção
    assert props["classificacao_motivo"] is None
    assert set(props) == {
        "tipo_codigo",
        "secoes",
        "pasta",
        "classificacao_status",
        "classificacao_camada",
        "classificacao_confianca",
        "classificacao_versao",
        "classificacao_justificativa",
        "classificacao_fontes",
        "classificacao_candidatos",
        "classificacao_motivo",
        "classificacao_fora_do_escopo",
    }


def test_propriedades_da_abstencao_tiram_tipo_secoes_e_pasta() -> None:
    c = _proposta(
        tipo_codigo=None,
        secoes=(),
        pasta=None,
        camada="nenhuma",
        confianca=0.0,
        candidatos=("TD-ESCRITURA", "TD-INSTRUMENTO-DOACAO"),
        abstencao="mais de um tipo de documento casou: precisa revisão humana",
    )
    props = gravacao.propriedades(c)
    assert props["classificacao_status"] == "abstencao"
    assert (props["tipo_codigo"], props["secoes"], props["pasta"]) == (None, None, None)
    assert props["classificacao_candidatos"] == ["TD-ESCRITURA", "TD-INSTRUMENTO-DOACAO"]


def test_para_classificar_leva_os_campos_e_os_membros() -> None:
    ext = Extracao("d", "TD-DARF", campos={"codigo_receita": Campo("0190", 1, "c", 1.0)})
    doc = gravacao.para_classificar("d", ("p1",), ext, _Membros(frozenset({PSEUDONIMO})))
    assert (doc.tipo_extraido, doc.extracao_status) == ("TD-DARF", "ok")
    assert doc.campos == {"codigo_receita": "0190"}
    assert doc.membros == frozenset({PSEUDONIMO})
    sem = gravacao.para_classificar("d", ("p1",), None, None)
    assert (sem.tipo_extraido, sem.campos, sem.membros) == (None, {}, frozenset())


def _gravado(paginas: tuple[str, ...] = (DARF,)) -> DocumentoGravado:
    return DocumentoGravado(
        id="d1",
        hash_sha256="h" * 64,
        dossie_id="SINT-CT-001",
        origem="teste",
        mime="application/pdf",
        ano_calendario=2025,
        metadados={},
        extracao_status="em_andamento",
        recebido_em=datetime(2026, 1, 5, tzinfo=UTC),
        paginas=[Pagina(n, t, None) for n, t in enumerate(paginas, start=1)],
    )


@pytest.fixture
def ambiente(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    gravados: dict[str, Any] = {"propostas": [], "taxonomias": 0}

    async def obter(_engine: Any, documento_id: str) -> DocumentoGravado | None:
        return _gravado() if documento_id == "d1" else None

    async def do_grafo(_graph: Any) -> Any:
        gravados["taxonomias"] += 1
        return taxonomia.de_seed(carregar_seed(DIR_PADRAO))

    async def propor(_graph: Any, hash_sha256: str, props: dict[str, Any]) -> bool:
        gravados["propostas"].append((hash_sha256, props))
        return True

    monkeypatch.setattr(gravacao.documentos, "obter", obter)
    monkeypatch.setattr(gravacao.taxonomia_do_grafo, "do_grafo", do_grafo)
    monkeypatch.setattr(gravacao.grafo, "propor", propor)
    return gravados


async def test_gancho_classifica_e_grava_pelo_hash(ambiente: dict[str, Any]) -> None:
    classificar = gravacao.gancho(engine=None, graph=None)  # type: ignore[arg-type]
    ext = Extracao(
        "d1",
        "TD-DARF",
        campos={
            "codigo_receita": Campo("0190", 1, "c", 1.0),
            "valor_total": Campo(Decimal("10.00"), 1, "v", 1.0),
        },
    )
    await classificar(ext, _Membros(frozenset({PSEUDONIMO})))
    await classificar(ext, None)
    ((hash_, props), _) = ambiente["propostas"]
    assert hash_ == "h" * 64
    assert (props["tipo_codigo"], props["secoes"]) == ("TD-DARF", [8])
    assert props["classificacao_camada"] == "extrator"
    assert ambiente["taxonomias"] == 1  # a taxonomia é lida uma vez por lote


async def test_erro_no_gancho_nao_derruba_a_extracao(
    ambiente: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def falha(*_: Any) -> bool:
        raise RuntimeError("grafo fora")

    monkeypatch.setattr(gravacao.grafo, "propor", falha)
    classificar = gravacao.gancho(engine=None, graph=None)  # type: ignore[arg-type]
    await classificar(Extracao("d1", "TD-DARF"), None)  # não levanta
    await classificar(Extracao("inexistente", None), None)  # documento sumiu: nada a fazer


async def test_gravacao_ignorada_nao_vira_evento_de_gravada(
    ambiente: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def recusa(*_: Any) -> bool:
        return False  # decisão do consultor preservada

    monkeypatch.setattr(gravacao.grafo, "propor", recusa)
    classificar = gravacao.gancho(engine=None, graph=None)  # type: ignore[arg-type]
    with capture_logs() as logs:
        await classificar(Extracao("d1", "TD-DARF"), None)
    eventos = [e["event"] for e in logs]
    assert "classificacao_gravada" not in eventos
    assert "classificacao_ignorada" in eventos
