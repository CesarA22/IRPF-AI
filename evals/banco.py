"""Gravação das rodadas de evals no Postgres (#16, parte 2), pela API do `irpf_ai.db.evals`.

O runner converte o resumo e as avaliações nos registros do banco e grava numa transação só
(rodada + casos). Nada de endereço, credencial ou texto de resposta vai para o banco: só os
números da rodada, o veredito de cada caso, os CÓDIGOS neutros das falhas (metadados do
gabarito, enums e contagens; nunca o valor recebido) e o `request_id`, que cruza com a
auditoria do chat.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import asdict
from typing import Literal

from evals.avaliar import Avaliacao, Resumo
from irpf_ai.core.config import Settings
from irpf_ai.db.engine import create_db_engine
from irpf_ai.db.evals import EvalCaseRecord, EvalRunRecord, gravar_rodada_eval


def _unico(valores: Sequence[str | None]) -> str | None:
    """O valor comum às respostas; vários (deploy no meio da rodada) viram uma lista ordenada."""
    distintos = sorted({v for v in valores if v})
    return ",".join(distintos) if distintos else None


def registro_da_rodada(
    *,
    alvo: Literal["http", "offline"],
    ambiente: str,
    golden: str,
    resumo: Resumo,
    avaliacoes: Sequence[Avaliacao],
) -> EvalRunRecord:
    resultados = [a.execucao.result for a in avaliacoes if a.execucao.result is not None]
    return EvalRunRecord(
        alvo=alvo,
        ambiente=ambiente,
        golden=golden,
        total=resumo.total,
        acertos=resumo.acertos,
        cobertura_citacao=resumo.cobertura_citacao,
        numeros_divergentes=resumo.numeros_divergentes,
        abstencoes_corretas=resumo.abstencoes_corretas,
        abstencoes_esperadas=resumo.abstencoes_esperadas,
        abstencoes_indevidas=resumo.abstencoes_indevidas,
        p50_ms=resumo.p50_ms,
        p95_ms=resumo.p95_ms,
        custo_usd=resumo.custo_usd,
        resumo=asdict(resumo),
        agent_version=_unico([r.agent_version for r in resultados]),
        versao_carga=_unico([r.versao_carga for r in resultados]),
        casos=tuple(
            EvalCaseRecord(
                caso_id=a.caso.id,
                acerto=a.acerto,
                abstencao=a.abstencao,
                latencia_ms=a.execucao.latencia_ms,
                falhas=tuple(a.codigos),  # só códigos neutros: nada do que a resposta trouxe
                erro=a.execucao.erro,
                abstention_reason=a.execucao.result.abstention_reason
                if a.execucao.result
                else None,
                confidence=a.execucao.result.confidence if a.execucao.result else None,
                request_id=a.execucao.request_id,
            )
            for a in avaliacoes
        ),
    )


async def _gravar(settings: Settings, registro: EvalRunRecord) -> int:
    engine = create_db_engine(settings)
    try:
        return await gravar_rodada_eval(engine, registro)
    finally:
        await engine.dispose()


def gravar_no_banco(settings: Settings, registro: EvalRunRecord) -> int:
    """Grava a rodada e devolve o id (`eval_run.id`). Fecha o pool ao terminar."""
    return asyncio.run(_gravar(settings, registro))
