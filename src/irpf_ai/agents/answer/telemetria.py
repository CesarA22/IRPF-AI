"""Telemetria por turno do agente de respostas (#202): o que a API de estatísticas do painel de
admin conta, SEM o texto da pergunta e da resposta.

Combinado com o Forja: `telemetria_do_turno(result)` é uma função pura sobre o `AnswerResult`;
ele a chama onde grava o turno (tabela `turno_telemetria`, um registro por turno, com o JSON
deste modelo). Nada aqui guarda texto livre:

- motivo da abstenção, omissão da prosa e erro das chamadas são conjuntos FECHADOS (`Literal`);
  o que o código não reconhece vira `outro`/`erro_desconhecido`, nunca o texto original;
- dos erros do provedor, só o NOME da classe, de uma lista fechada;
- das citações, só contagens por rótulo e por status, e as refs NORMATIVAS do Grafo 1
  (Dispositivo, Verificacao, TipoDocumento...: ids da ontologia, sem PII). Refs do Grafo 2
  (dossiês, documentos, itens) só entram nas contagens.
"""

from collections import Counter
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict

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

# Por que a prosa (explicação gerada) não ficou. Código fixo, a partir do texto FIXO do passo de
# verificação (`explicacao.omitida`); um teste confere que todo `omitida(...)` do código mapeia.
OmissaoProsa = Literal[
    "sem_tempo",
    "sem_tempo_juiz",
    "indisponivel",
    "em_pausa",
    "cortada",
    "nenhuma_passou",
    "modelo_absteve",
    "descartada_pii",
    "outro",
]
_OMISSOES: tuple[tuple[str, OmissaoProsa], ...] = (
    ("explicação omitida: sem tempo no prazo da resposta", "sem_tempo"),
    ("explicação omitida: sem tempo para o juiz conferir o sentido", "sem_tempo_juiz"),
    ("explicação omitida: serviço de IA indisponível", "indisponivel"),
    ("explicação omitida: serviço de IA em pausa", "em_pausa"),
    ("explicação omitida: a explicação não coube no limite de tamanho", "cortada"),
    ("explicação omitida: nenhuma frase passou na verificação", "nenhuma_passou"),
    ("explicação omitida: o modelo se absteve", "modelo_absteve"),
    ("explicação descartada: dado pessoal na prosa gerada", "descartada_pii"),
)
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
    ficaram: int  # afirmações do LLM na resposta
    tentativas: int  # 0 (não gerou), 1 ou 2 (com a retentativa)
    omitida: OmissaoProsa | None


class TelemetriaTurno(_Modelo):
    versao: Literal["telemetria-1"]
    agent_version: str
    prompt_versions: dict[str, str]
    versao_carga: str | None
    rota: tuple[str, ...]
    ferramenta: str | None
    consultas: int
    cache_hit: bool
    abstencao: bool
    motivo_abstencao: AbstentionReason | None
    confianca: float
    latencia_ms: dict[str, float]
    chamadas: tuple[ChamadaTelemetria, ...]
    custo_usd: float | None  # derivado das chamadas; None se alguma não tem preço
    citacoes: CitacoesTelemetria
    prosa: ProsaTelemetria
    erros_provedor: tuple[ErroLLM, ...]


def erro_fechado(nome: str | None) -> ErroLLM | None:
    """O nome da classe do erro, da lista fechada; o que não está nela não vira texto."""
    if nome is None:
        return None
    return nome if nome in _ERROS else "erro_desconhecido"  # type: ignore[return-value]


def omissao(detalhe: str | None) -> OmissaoProsa:
    """O código da omissão a partir do texto FIXO do passo de verificação."""
    texto = detalhe or ""
    return next((codigo for inicio, codigo in _OMISSOES if texto.startswith(inicio)), "outro")


def _chamada(c: CallUsage) -> ChamadaTelemetria:
    return ChamadaTelemetria(
        tipo=c.kind, modelo=c.model, prompt_id=c.prompt_id, prompt_version=c.prompt_version,
        input_tokens=c.input_tokens, cached_input_tokens=c.cached_input_tokens,
        output_tokens=c.output_tokens, custo_usd=c.cost_usd, latencia_ms=c.latency_ms,
        tentativas=c.attempts, cache=c.cached, erro=erro_fechado(c.error),
    )  # fmt: skip


def _prosa(result: AnswerResult) -> ProsaTelemetria:
    passos = result.verification
    camada_1 = [p for p in passos if p.regra == "prosa_valores_e_citacoes"]
    juiz = [p for p in passos if p.regra == "juiz"]
    explicacao = [p for p in passos if p.regra == "explicacao"]
    retentativa = any((p.detalhe or "").startswith("retentativa") for p in explicacao)
    omitidas = [p for p in explicacao if (p.detalhe or "").startswith(("explicação omitida",
                                                                       "explicação descartada"))]  # fmt: skip
    return ProsaTelemetria(
        geradas=len(camada_1),
        aprovadas_camada_1=sum(1 for p in camada_1 if p.ok),
        julgadas=len(juiz),
        aprovadas_juiz=sum(1 for p in juiz if p.ok),
        ficaram=sum(1 for c in result.claims if c.origem == "llm"),
        tentativas=2 if retentativa else (1 if camada_1 else 0),
        omitida=omissao(omitidas[-1].detalhe) if omitidas else None,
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


def telemetria_do_turno(result: AnswerResult) -> TelemetriaTurno:
    """Os campos do agente para a telemetria do turno, sem nenhum texto livre."""
    chamadas = tuple(_chamada(c) for c in result.usage_calls)
    custos = [c.custo_usd for c in chamadas]
    return TelemetriaTurno(
        versao=VERSAO,
        agent_version=result.agent_version,
        prompt_versions=dict(result.prompt_versions),
        versao_carga=result.versao_carga,
        rota=tuple(result.route),
        ferramenta=result.queries[0].ferramenta if result.queries else None,
        consultas=len(result.queries),
        cache_hit=result.cache.hit,
        abstencao=result.abstained,
        motivo_abstencao=result.abstention_reason,
        confianca=result.confidence,
        latencia_ms={k: float(v) for k, v in sorted(result.latency_ms.items())},
        chamadas=chamadas,
        custo_usd=None if None in custos else round(sum(c or 0.0 for c in custos), 8),
        citacoes=_citacoes(result),
        prosa=_prosa(result),
        erros_provedor=tuple(c.erro for c in chamadas if c.erro is not None),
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
]
