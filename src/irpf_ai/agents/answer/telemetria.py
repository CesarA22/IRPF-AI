"""Telemetria por turno do agente de respostas (#202): o que a API de estatísticas do painel de
admin conta, SEM o texto da pergunta e da resposta.

Combinado com o Forja: `telemetria_do_turno(result)` é uma função pura sobre o `AnswerResult`;
ele a chama onde grava o turno (tabela `turno_telemetria`, um registro por turno, com o JSON
deste modelo). Nada aqui guarda texto livre:

- motivo da abstenção, omissão da prosa e erro das chamadas são conjuntos FECHADOS (`Literal`);
  o que o código não reconhece vira `outro`/`erro_desconhecido`, nunca o texto original;
- dos erros do provedor, só o NOME da classe, de uma lista fechada;
- o que não foi registrado é None, nunca zero nem lista vazia: turno anterior ao #215 não tem
  `usage_calls`, e zero pareceria medida (pedido do Forja no #202);
- das citações, só contagens por rótulo e por status, e as refs NORMATIVAS do Grafo 1
  (Dispositivo, Verificacao, TipoDocumento...: ids da ontologia, sem PII). Refs do Grafo 2
  (dossiês, documentos, itens) só entram nas contagens.
"""

import hashlib
from collections import Counter
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict

from irpf_ai.agents.answer.explicacao import (
    DETALHE_DESCARTADA,
    PREFIXO_OMISSAO,
    TEXTO_OMISSAO,
)
from irpf_ai.agents.answer.schema import ROTULOS
from irpf_ai.agents.contract import AbstentionReason, AnswerResult, CallUsage

VERSAO: Literal["telemetria-1"] = "telemetria-1"

# Erros do gateway pelo nome da classe (llm/errors.py). Um teste confere que a lista bate com as
# subclasses de LLMError: classe nova sem entrada aqui faz o teste falhar.
ErroLLM = Literal[
    "LLMError",
    "LLMConfigError",
    "LLMTimeoutError",
    "LLMRateLimitError",
    "LLMQuotaError",
    "LLMUnavailableError",
    "LLMRequestError",
    "LLMRefusalError",
    "LLMSchemaError",
    "LLMEmbeddingDimensionError",
    "LLMTruncatedError",
    "erro_desconhecido",
]
_ERROS: frozenset[str] = frozenset(get_args(ErroLLM))

# Por que a prosa (explicação gerada) não ficou: o CÓDIGO da origem (`explicacao.omitida`
# recebe o código e o texto sai de `TEXTO_OMISSAO`), lido de volta pelo texto fixo do passo.
OmissaoProsa = Literal[
    "sem_tempo",
    "sem_tempo_juiz",
    "nenhuma_passou_sem_retentativa",
    "nenhuma_passou",
    "cortada",
    "indisponivel",
    "falha_interna",
    "em_pausa",
    "modelo_absteve",
    "descartada_pii",
    "outro",
]
_OMISSOES: dict[str, OmissaoProsa] = {
    **{PREFIXO_OMISSAO + texto: codigo for codigo, texto in TEXTO_OMISSAO.items()},
    DETALHE_DESCARTADA: "descartada_pii",
}
# Até o #177, o texto de `indisponivel` trazia a classe do erro: "... (LLMQuotaError)". Só
# existe em turno gravado antes dele (o cache muda de chave a cada build).
_INDISPONIVEL_ANTIGO = PREFIXO_OMISSAO + TEXTO_OMISSAO["indisponivel"] + " ("
StatusCitado = Literal["aprovado", "proposto", "rejeitado"]


class _Modelo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ChamadaTelemetria(_Modelo):
    tipo: Literal["structured", "vision", "embedding"]
    modelo: str
    prompt_id: str | None
    prompt_version: str | None
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    custo_usd: float | None
    latencia_ms: float
    tentativas: int
    cache: bool
    erro: ErroLLM | None


class CitacoesTelemetria(_Modelo):
    por_rotulo: dict[str, int]
    por_status: dict[StatusCitado, int]
    normativas: tuple[str, ...]  # refs do Grafo 1 citadas (ids da ontologia, sem PII)


class ProsaTelemetria(_Modelo):
    geradas: int  # frases que passaram pela camada 1 (todas as tentativas)
    aprovadas_camada_1: int
    julgadas: int
    aprovadas_juiz: int
    ficaram: int  # afirmações do LLM na resposta (no acerto de cache, as da explicação guardada)
    # Chamadas de geração DESTE turno (0 no acerto de cache; None: não registradas).
    tentativas: int | None
    omitida: OmissaoProsa | None


class TelemetriaTurno(_Modelo):
    versao: Literal["telemetria-1"]
    agent_version: str
    prompt_versions: dict[str, str]
    # Resumo OPACO e estável da versão da carga: a versão do agente concatena os ids dos
    # controles de carga, que trazem id de dossiê e prefixo de hash de documento (revisão do
    # Coruja no #215). Muda quando a carga muda; None continua None.
    versao_carga: str | None
    rota: tuple[str, ...]
    ferramenta: str | None
    consultas: int
    cache_hit: bool
    abstencao: bool
    motivo_abstencao: AbstentionReason | None
    confianca: float
    latencia_ms: dict[str, float]
    chamadas: tuple[ChamadaTelemetria, ...] | None  # None: não registradas
    # Derivado das chamadas; None se não foram registradas ou se alguma não tem preço.
    custo_usd: float | None
    citacoes: CitacoesTelemetria
    prosa: ProsaTelemetria
    erros_provedor: tuple[ErroLLM, ...] | None  # None: chamadas não registradas


def erro_fechado(nome: str | None) -> ErroLLM | None:
    """O nome da classe do erro, da lista fechada; o que não está nela não vira texto."""
    if nome is None:
        return None
    return nome if nome in _ERROS else "erro_desconhecido"  # type: ignore[return-value]


def omissao(detalhe: str | None) -> OmissaoProsa | None:
    """O código da omissão pelo texto do passo; None se o passo não é de omissão. Omissão com
    texto que esta versão não conhece é `outro`: nunca some da contagem."""
    texto = detalhe or ""
    if codigo := _OMISSOES.get(texto):
        return codigo
    if texto.startswith(_INDISPONIVEL_ANTIGO):
        return "indisponivel"
    return "outro" if texto.startswith(PREFIXO_OMISSAO) else None


def versao_carga_opaca(versao_carga: str | None) -> str | None:
    """Um resumo estável da versão da carga, sem os ids que ela concatena."""
    if versao_carga is None:
        return None
    return "vc-" + hashlib.sha256(versao_carga.encode()).hexdigest()[:16]


PROMPT_DA_GERACAO = "agente.explicacao"


def _chamada(c: CallUsage) -> ChamadaTelemetria:
    return ChamadaTelemetria(
        tipo=c.kind, modelo=c.model, prompt_id=c.prompt_id, prompt_version=c.prompt_version,
        input_tokens=c.input_tokens, cached_input_tokens=c.cached_input_tokens,
        output_tokens=c.output_tokens, custo_usd=c.cost_usd, latencia_ms=c.latency_ms,
        tentativas=c.attempts, cache=c.cached, erro=erro_fechado(c.error),
    )  # fmt: skip


def _prosa(result: AnswerResult) -> ProsaTelemetria:
    """A prosa do turno. As contagens de geração são DESTE turno: no acerto de cache não houve
    geração (0), e `ficaram`/`omitida` descrevem a resposta mostrada."""
    passos = result.verification
    omissoes = [o for p in passos if p.regra == "explicacao" and (o := omissao(p.detalhe))]
    hit = result.cache.hit
    camada_1 = [] if hit else [p for p in passos if p.regra == "prosa_valores_e_citacoes"]
    juiz = [] if hit else [p for p in passos if p.regra == "juiz"]
    # Uma tentativa = uma chamada de geração paga (não os retries HTTP, que são `attempts`).
    tentativas = None if result.usage_calls is None else sum(
        1 for c in result.usage_calls if c.prompt_id == PROMPT_DA_GERACAO and not c.cached
    )  # fmt: skip
    return ProsaTelemetria(
        geradas=len(camada_1),
        aprovadas_camada_1=sum(1 for p in camada_1 if p.ok),
        julgadas=len(juiz),
        aprovadas_juiz=sum(1 for p in juiz if p.ok),
        ficaram=sum(1 for c in result.claims if c.origem == "llm"),
        tentativas=tentativas,
        omitida=omissoes[-1] if omissoes else None,
    )


def _citacoes(result: AnswerResult) -> CitacoesTelemetria:
    rotulos = Counter(c.label for c in result.citations)
    status: Counter[StatusCitado] = Counter(c.status for c in result.citations if c.status)
    normativas = sorted(
        {
            c.ref
            for c in result.citations
            if c.label in ROTULOS and ROTULOS[c.label].grafo == "normativo"
        }
    )
    return CitacoesTelemetria(
        por_rotulo=dict(sorted(rotulos.items())),
        por_status=dict(sorted(status.items())),
        normativas=tuple(normativas),
    )


def _custo(chamadas: tuple[ChamadaTelemetria, ...]) -> float | None:
    custos = [c.custo_usd for c in chamadas]
    return None if None in custos else round(sum(c or 0.0 for c in custos), 8)


def telemetria_do_turno(result: AnswerResult) -> TelemetriaTurno:
    """Os campos do agente para a telemetria do turno, sem nenhum texto livre."""
    chamadas = None
    if result.usage_calls is not None:
        chamadas = tuple(_chamada(c) for c in result.usage_calls)
    return TelemetriaTurno(
        versao=VERSAO,
        agent_version=result.agent_version,
        prompt_versions=dict(result.prompt_versions),
        versao_carga=versao_carga_opaca(result.versao_carga),
        rota=tuple(result.route),
        ferramenta=result.queries[0].ferramenta if result.queries else None,
        consultas=len(result.queries),
        cache_hit=result.cache.hit,
        abstencao=result.abstained,
        motivo_abstencao=result.abstention_reason,
        confianca=result.confidence,
        latencia_ms={k: float(v) for k, v in sorted(result.latency_ms.items())},
        chamadas=chamadas,
        custo_usd=None if chamadas is None else _custo(chamadas),
        citacoes=_citacoes(result),
        prosa=_prosa(result),
        erros_provedor=None
        if chamadas is None
        else tuple(c.erro for c in chamadas if c.erro is not None),
    )


__all__ = [
    "VERSAO",
    "ChamadaTelemetria",
    "CitacoesTelemetria",
    "ErroLLM",
    "OmissaoProsa",
    "ProsaTelemetria",
    "TelemetriaTurno",
    "erro_fechado",
    "omissao",
    "telemetria_do_turno",
    "versao_carga_opaca",
]
