"""Gravação da proposta do Classificador no ``:Documento`` (#92, ADR 0008 seção 6).

``gancho(engine, graph)`` é o que o pipeline do Extrator (#91, ADR 0009) chama no mesmo laço,
logo depois da extração: relê as páginas pseudonimizadas da ingestão, classifica com os
membros do dossiê e grava a proposta. Um erro aqui não derruba a extração: o documento fica sem
proposta (``classificacao_status`` ausente) e o log não leva texto, CPF nem valor. A exceção é
a falta de conexão com o Postgres (``SemConexaoError``), que sobe: não é defeito do documento, e
quem chamou o devolve à fila.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.agents.classificador import taxonomia as taxonomia_do_grafo
from irpf_ai.agents.classificador.classificador import Classificador
from irpf_ai.agents.classificador.modelos import Classificacao, DocumentoParaClassificar
from irpf_ai.agents.extrator.modelos import Extracao
from irpf_ai.core.logging import get_logger
from irpf_ai.db import documentos
from irpf_ai.db.engine import SemConexaoError
from irpf_ai.graph import classificacao as grafo
from irpf_ai.graph.client import GraphClient

log = get_logger("irpf_ai.agents.classificador")


class ComPseudonimos(Protocol):
    """Os membros do dossiê (``graph.membros.Membros``, #91): só os pseudônimos importam."""

    @property
    def pseudonimos(self) -> frozenset[str]: ...


def propriedades(c: Classificacao) -> dict[str, Any]:
    """O mapa do ``SET +=``. Na abstenção, tipo, seções e pasta vão como nulo (saem do nó)."""
    return {
        "tipo_codigo": c.tipo_codigo,
        "secoes": list(c.secoes) if c.proposta else None,
        "pasta": c.pasta,
        "classificacao_status": "proposto" if c.proposta else "abstencao",
        "classificacao_camada": c.camada,
        "classificacao_confianca": c.confianca,
        "classificacao_versao": c.versao,
        "classificacao_justificativa": list(c.justificativa),
        "classificacao_fontes": list(c.fontes),
        "classificacao_candidatos": list(c.candidatos) or None,
        "classificacao_motivo": c.abstencao,
        "classificacao_fora_do_escopo": c.fora_do_escopo,
    }


def para_classificar(
    documento_id: str,
    paginas: tuple[str, ...],
    extracao: Extracao | None,
    membros: ComPseudonimos | None,
) -> DocumentoParaClassificar:
    if extracao is None:
        return DocumentoParaClassificar(documento_id, paginas, membros=_membros(membros))
    return DocumentoParaClassificar(
        id=documento_id,
        paginas=paginas,
        tipo_extraido=extracao.tipo_codigo,
        extracao_status=extracao.status,
        campos={nome: campo.valor for nome, campo in extracao.campos.items()},
        membros=_membros(membros),
    )


def _membros(membros: ComPseudonimos | None) -> frozenset[str]:
    return membros.pseudonimos if membros is not None else frozenset()


Gancho = Callable[[Extracao, Any], Awaitable[None]]


def gancho(engine: AsyncEngine, graph: GraphClient) -> Gancho:
    """O ``classificar`` do pipeline do Extrator. A taxonomia aprovada vem do Grafo 1, lida
    uma vez por lote (na primeira chamada)."""
    classificador: Classificador | None = None

    async def classificar(extracao: Extracao, membros: Any) -> None:
        nonlocal classificador
        try:
            doc = await documentos.obter(engine, extracao.documento_id)
            if doc is None:
                return
            if classificador is None:
                classificador = Classificador(await taxonomia_do_grafo.do_grafo(graph))
            paginas = tuple(p.texto for p in doc.paginas)
            c = classificador.classificar(para_classificar(doc.id, paginas, extracao, membros))
            if await grafo.propor(graph, doc.hash_sha256, propriedades(c)):
                log.info(
                    "classificacao_gravada",
                    documento_id=doc.id,
                    status="proposto" if c.proposta else "abstencao",
                    camada=c.camada,
                )
            else:  # decisão do consultor preservada, ou documento fora da ingestão
                log.info("classificacao_ignorada", documento_id=doc.id)
        except SemConexaoError:
            raise
        except Exception:  # a extração segue; o documento fica sem proposta
            log.exception("classificacao_falhou", documento_id=extracao.documento_id)

    return classificar
