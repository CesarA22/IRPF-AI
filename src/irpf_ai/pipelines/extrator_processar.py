"""Fila da ingestão (#5) → Extrator (#91) → Grafo 2 (ADR 0009).

Roda DENTRO do container da ``api`` (``railway ssh -e <ambiente> -s api -- python -m
irpf_ai.pipelines.extrator_processar --env <ambiente>``), portanto sempre com o código mesclado
da imagem. Ponto de entrada próprio, e não o CLI de ``irpf_ai.pipelines``, porque a imagem só
tem as dependências principais (o CLI importa as de desenvolvimento). Por documento reservado (``reservar_pendentes``, com ``FOR UPDATE SKIP LOCKED``):

1. lê as páginas já pseudonimizadas (``obter``) e os membros do dossiê no grafo;
2. extrai (o ano esperado é só o informado na ingestão);
3. documento já lido por outra carga especializada (a declaração, #113) ou pessoa fora do
   dossiê → revisão, sem fatos; documento de outro ano que o do dossiê → ``:Documento``
   com ``divergencia_periodo = true`` e sem fatos (decisão do Maestro, para a V11);
4. gancho do Classificador (#92, ADR 0008): chamado no mesmo laço, com a ``Extracao`` e os
   membros (``agents.classificador.gravacao.gancho``). Ele grava a proposta ou a abstenção
   no ``:Documento``; um erro dele fica no gancho e não derruba a extração;
5. grava no Grafo 2 numa transação (``plano_extracao``) e marca ``concluida``. Uma falha
   marca ``erro`` e o lote continua; se nem a marcação der certo, o id sai em ``a_recuperar``
   (ficou ``em_andamento``). O log leva só o id e o tipo do erro: sem mensagem, traceback,
   texto, CPF ou valor.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.agents.classificador.gravacao import gancho
from irpf_ai.agents.extrator import informe_financeiro
from irpf_ai.agents.extrator.extrator import extrair
from irpf_ai.agents.extrator.grafo import (
    DONO,
    TIPO_ALHEIO,
    ExecutarPlano,
    divergencia_periodo,
    fora_do_dossie,
    mapear,
    plano_extracao,
)
from irpf_ai.agents.extrator.modelos import DocumentoEntrada, Extracao, PaginaEntrada
from irpf_ai.agents.extrator.saldos import ITENS_DO_BENEFICIARIO, ItemDoDossie, itens_de
from irpf_ai.core.config import Settings
from irpf_ai.db import documentos
from irpf_ai.db.engine import create_db_engine
from irpf_ai.graph.client import GraphClient
from irpf_ai.graph.membros import DossieAmbiguoError, Membros, membros_do_dossie

log = structlog.get_logger(__name__)

Classificar = Callable[[Extracao, Membros | None], Awaitable[None]]


class DocumentoNaoEncontradoError(LookupError):
    """O id reservado não existe mais no Postgres."""


def _entrada(doc: documentos.DocumentoGravado) -> DocumentoEntrada:
    # Só o ano da ingestão: o do dossiê é conferido depois (divergencia_periodo), sem revisão.
    paginas = [PaginaEntrada(p.numero, p.texto, p.confianca_ocr) for p in doc.paginas]
    return DocumentoEntrada(doc.id, doc.hash_sha256, paginas, doc.ano_calendario)


async def _lido_por_outra_carga(graph: GraphClient, hash_sha256: str) -> bool:
    registros = await graph.read(TIPO_ALHEIO, {"hash": hash_sha256, "dono": DONO})
    return bool(registros and registros[0]["alheio"])


async def _marcar(
    engine: AsyncEngine, documento_id: str, status: documentos.ExtracaoStatus
) -> bool:
    """Marca o status; uma falha aqui não derruba o lote (o id vai para ``a_recuperar``)."""
    try:
        await documentos.marcar_extracao(engine, documento_id, status)
    except Exception as erro:
        log.error("extracao_marcacao_falhou", documento_id=documento_id, status=status,
                  erro=type(erro).__name__)  # fmt: skip
        return False
    return True


async def processar_um(
    engine: AsyncEngine,
    graph: GraphClient,
    documento_id: str,
    *,
    ambiente: str,
    executar_plano: ExecutarPlano,
    classificar: Classificar | None = None,
) -> str:
    """``ok``, ``revisao``, ``divergencia_periodo``, ``erro`` ou ``a_recuperar`` (nem o
    ``erro`` foi gravado: o documento ficou ``em_andamento``)."""
    try:
        doc = await documentos.obter(engine, documento_id)
        if doc is None:
            raise DocumentoNaoEncontradoError
        try:
            membros = await membros_do_dossie(graph, doc.hash_sha256)
        except DossieAmbiguoError:
            membros = None
        # CPU: fora do laço de eventos (a orquestração do #169 roda o lote dentro da api)
        ext = await asyncio.to_thread(extrair, _entrada(doc))
        if membros is None:
            ext.revisar("documento sem um dossiê único no grafo")
        elif ext.status == "ok" and await _lido_por_outra_carga(graph, doc.hash_sha256):
            ext.revisar("documento lido por outra carga especializada")
        elif ext.status == "ok" and fora_do_dossie(ext, membros):
            ext.revisar("pessoa fora do dossiê")
        if classificar is not None:
            await classificar(ext, membros)
        itens: tuple[ItemDoDossie, ...] = ()
        if ext.status == "ok" and ext.tipo_codigo == informe_financeiro.TIPO:
            registros = await graph.read(
                ITENS_DO_BENEFICIARIO,
                {"hash": doc.hash_sha256, "beneficiario": str(ext.valor("beneficiario"))},
            )
            itens = itens_de([dict(r) for r in registros])
        mapeados = mapear(ext, documento=doc.hash_sha256, membros=membros, itens=itens)
        plano_carga = plano_extracao(mapeados, ambiente)
        await asyncio.to_thread(executar_plano, plano_carga)
    except Exception as erro:  # um documento com problema não derruba o lote
        log.error("extracao_falhou", documento_id=documento_id, erro=type(erro).__name__)
        return "erro" if await _marcar(engine, documento_id, "erro") else "a_recuperar"
    if not await _marcar(engine, documento_id, "concluida"):
        return "a_recuperar"
    if ext.status == "ok" and divergencia_periodo(ext, membros):
        return "divergencia_periodo"
    return ext.status


async def processar(
    engine: AsyncEngine,
    graph: GraphClient,
    *,
    ambiente: str,
    executar_plano: ExecutarPlano,
    limite: int = 20,
    classificar: Classificar | None = None,
    dossie: str | None = None,
) -> dict[str, Any]:
    """Um lote da fila (com ``dossie``, só os documentos dele). Saída sem PII: contagens por
    status e os ids (opacos) que ficaram ``em_andamento`` por falha na marcação."""
    ids = await documentos.reservar_pendentes(engine, limite, dossie=dossie)
    contagem: Counter[str] = Counter()
    a_recuperar: list[str] = []
    for documento_id in ids:
        status = await processar_um(engine, graph, documento_id, ambiente=ambiente,
                                    executar_plano=executar_plano,
                                    classificar=classificar)  # fmt: skip
        contagem[status] += 1
        if status == "a_recuperar":
            a_recuperar.append(documento_id)
    resumo: dict[str, Any] = {
        "reservados": len(ids),
        **{k: contagem.get(k, 0) for k in ("ok", "revisao", "divergencia_periodo", "erro")},
        "a_recuperar": a_recuperar,
    }
    log.info("extracao_lote", **resumo)
    return resumo


def executor_local(settings: Settings) -> ExecutarPlano:
    """Executa o plano no Neo4j das configurações, numa transação (o mesmo executor das
    outras cargas: guardas abortam antes de escrever)."""
    from irpf_ai.pipelines import carga_remota

    def executar(plano_carga: dict[str, Any]) -> Any:
        return carga_remota.executar(
            plano_carga,
            uri=settings.neo4j_uri,
            usuario=settings.neo4j_username,
            senha=settings.neo4j_password.get_secret_value(),
            banco=settings.neo4j_database,
        )

    return executar


async def rodar(settings: Settings, limite: int) -> dict[str, Any]:
    engine = create_db_engine(settings)
    graph = GraphClient.from_settings(settings)
    try:
        return await processar(engine, graph, ambiente=settings.app_env,
                               executar_plano=executor_local(settings), limite=limite,
                               classificar=gancho(engine, graph))  # fmt: skip
    finally:
        await graph.close()
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    """Um lote da fila. Só no container do ``--env`` e nunca em production."""
    from irpf_ai.core.config import get_settings
    from irpf_ai.core.logging import configure_logging

    parser = argparse.ArgumentParser(prog="python -m irpf_ai.pipelines.extrator_processar")
    parser.add_argument("--env", required=True, choices=["development", "staging"])
    parser.add_argument("--limite", type=int, default=20)
    args = parser.parse_args(argv)
    if args.limite < 1:
        parser.error("--limite precisa ser 1 ou mais")
    settings = get_settings()
    configure_logging(level=settings.log_level, json_logs=settings.use_json_logs)
    if settings.app_env != args.env:
        sys.stderr.write(
            f"recusado: APP_ENV é {settings.app_env!r}, rode no container de {args.env}\n"
        )
        return 2
    resumo = asyncio.run(rodar(settings, args.limite))
    sys.stdout.write(json.dumps({"env": args.env, **resumo}, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
