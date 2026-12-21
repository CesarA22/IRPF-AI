"""Contrato entre o `/v1/chat` (#6) e o agente de respostas (#13). ADR 0002, seção 1.

O agente recebe a pergunta já sanitizada (CPF pseudonimizado pelo #7) e o histórico pronto,
e devolve eventos. Ele não conhece HTTP, a memória em Redis nem a auditoria: o evento `done`
carrega o `AnswerResult` inteiro, que é tudo o que a auditoria grava.

Regras da sequência de eventos (o `/v1/chat` confere):
- termina com exatamente um `done` ou um `error`, e nada vem depois;
- `token` só sai depois da verificação (texto já verificado).

As invariantes que cabem no tipo ficam no tipo: citação `rejeitado` não existe, resposta sem
abstenção tem afirmações, e afirmações e linhas de tabela só citam refs de `citations`.
"""

from collections.abc import AsyncIterator, Iterable
from typing import Annotated, Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, model_validator

Stage = Literal["roteando", "consultando_grafo", "gerando", "verificando", "revisando"]
Route = Literal["ferramenta", "text2cypher", "vetorial"]
Natureza = Literal["fato_grafo", "norma", "orientacao_receita", "interpretacao_escritorio"]
# `rejeitado` nunca é citado (regra de produto 5), então não existe aqui.
StatusCitavel = Literal["aprovado", "proposto"]
OrigemElemento = Literal["manual", "llm", "embedding", "cypher"]
AbstentionReason = Literal[
    "sem_contexto",
    "citacao_invalida",
    "numero_divergente",
    "nao_sustentada",
    "fonte_nao_aprovada",
    "consulta_vazia",
    "fora_de_escopo",
    "entrada_com_pii",
    "prazo_esgotado",
]

Score = Annotated[float, Field(ge=0.0, le=1.0)]
NonNegative = Annotated[float, Field(ge=0.0)]
Count = Annotated[int, Field(ge=0)]
# `Label:chave`, com a chave estável do ADR 0001, ou `Consulta:<n>`.
Ref = Annotated[str, Field(pattern=r"^[A-Z][A-Za-z]*:\S.*$", max_length=300)]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# ----------------------------------------------------------------- entrada


class Turn(_Model):
    """Um turno da conversa, já sanitizado."""

    role: Literal["user", "assistant"]
    content: str


class AnswerRequest(_Model):
    question: str = Field(min_length=1)  # já sanitizada pelo /v1/chat
    conversation_id: str | None = None
    history: list[Turn] = Field(default_factory=list)  # últimos N turnos, do mais antigo
    request_id: str
    deadline: float  # instante limite em `time.monotonic()` para o orçamento do agente


# ----------------------------------------------------------------- resultado


class Citation(_Model):
    ref: Ref
    label: str
    # None: nó sem ciclo de aprovação (Grafo 2, `Consulta:<n>`).
    status: StatusCitavel | None = None
    origem: OrigemElemento | None = None
    texto: str | None = None  # trecho, quando o item é texto
    props: dict[str, JsonValue] = Field(default_factory=dict)


class ClaimOut(_Model):
    texto: str = Field(min_length=1)
    citacoes: list[Ref] = Field(min_length=1)
    natureza: Natureza
    origem: Literal["codigo", "llm"]  # fato renderizado por ferramenta ou prosa do LLM
    confianca: Score | None = None
    sinalizacoes: list[str] = Field(default_factory=list)  # ex.: proposto, fora_de_vigencia


class Tabela(_Model):
    """Tabela renderizada pelo código (relatório da demo, #19). Cada linha cita suas refs."""

    titulo: str
    colunas: list[str] = Field(min_length=1)
    linhas: list[list[str]] = Field(default_factory=list)
    citacoes_por_linha: list[list[Ref]] = Field(default_factory=list)

    @model_validator(mode="after")
    def _forma(self) -> Self:
        if len(self.citacoes_por_linha) != len(self.linhas):
            msg = "citacoes_por_linha precisa ter uma lista por linha"
            raise ValueError(msg)
        if any(len(linha) != len(self.colunas) for linha in self.linhas):
            msg = "toda linha precisa ter o número de colunas"
            raise ValueError(msg)
        if any(not refs for refs in self.citacoes_por_linha):
            msg = "toda linha precisa citar ao menos uma ref"
            raise ValueError(msg)
        return self


class QueryRun(_Model):
    """Consulta executada no grafo (`Consulta:<n>`). Parâmetros nunca levam CPF em claro.

    `filtros` e `derivacao` registram o que a ferramenta fez em código depois do Cypher
    (ex.: casar termo sem acento, calcular métricas em `checks/`), para a auditoria guardar
    o que de fato fundamentou as linhas.
    """

    ref: Ref
    rota: Route
    ferramenta: str | None = None
    cypher: str
    params: dict[str, JsonValue] = Field(default_factory=dict)
    filtros: dict[str, JsonValue] = Field(default_factory=dict)
    derivacao: str | None = None
    linhas: Count
    truncado: bool = False
    latency_ms: NonNegative


class VerificationStep(_Model):
    camada: Annotated[int, Field(ge=1, le=3)]
    regra: str  # ex.: citacao_existe, valor_bate, filtro_bate, cpf_em_claro, juiz
    ok: bool
    detalhe: str | None = None
    refs: list[Ref] = Field(default_factory=list)


class ModelUsage(_Model):
    """Consumo somado de um modelo. `cost_usd` None: modelo sem preço em `LLM_PRICES`."""

    model: str
    calls: Count
    input_tokens: Count = 0
    cached_input_tokens: Count = 0
    output_tokens: Count = 0
    cost_usd: NonNegative | None = None


class UsageSummary(_Model):
    """Consumo por modelo e o total. Use `UsageSummary.of(...)` para os totais baterem."""

    by_model: list[ModelUsage] = Field(default_factory=list)
    calls: Count = 0
    input_tokens: Count = 0
    cached_input_tokens: Count = 0
    output_tokens: Count = 0

    @classmethod
    def of(cls, by_model: Iterable[ModelUsage]) -> Self:
        modelos = list(by_model)
        return cls(by_model=modelos, **_somar(modelos))

    @model_validator(mode="after")
    def _totais(self) -> Self:
        totais = _somar(self.by_model)
        if any(getattr(self, campo) != valor for campo, valor in totais.items()):
            msg = "totais de usage não batem com a soma por modelo"
            raise ValueError(msg)
        return self


def _somar(modelos: list[ModelUsage]) -> dict[str, int]:
    return {
        "calls": sum(m.calls for m in modelos),
        "input_tokens": sum(m.input_tokens for m in modelos),
        "cached_input_tokens": sum(m.cached_input_tokens for m in modelos),
        "output_tokens": sum(m.output_tokens for m in modelos),
    }


class CacheInfo(_Model):
    hit: bool = False
    origin_request_id: str | None = None  # request de origem da resposta em cache


class AnswerResult(_Model):
    """Tudo o que a auditoria precisa. Vai no `done`."""

    answer: str  # texto final (ou a explicação da abstenção)
    claims: list[ClaimOut] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    tables: list[Tabela] = Field(default_factory=list)
    queries: list[QueryRun] = Field(default_factory=list)
    verification: list[VerificationStep] = Field(default_factory=list)
    confidence: Score
    confidence_components: dict[str, float] = Field(default_factory=dict)
    route: list[Route] = Field(default_factory=list)  # mais de uma quando rodam em paralelo
    usage: UsageSummary = Field(default_factory=UsageSummary)
    # Desta requisição (em hit de cache, só a leitura). None: algum modelo sem preço; um
    # custo desconhecido nunca vira zero na auditoria nem nos evals.
    cost_usd: NonNegative | None = 0.0
    latency_ms: dict[str, NonNegative] = Field(default_factory=dict)  # por etapa
    prompt_versions: dict[str, str] = Field(default_factory=dict)  # id do prompt -> versão
    versao_carga: str | None = None
    agent_version: str
    abstained: bool = False
    abstention_reason: AbstentionReason | None = None
    cache: CacheInfo = Field(default_factory=CacheInfo)

    @model_validator(mode="after")
    def _invariantes(self) -> Self:
        if self.abstained != (self.abstention_reason is not None):
            msg = "abstained e abstention_reason precisam andar juntos"
            raise ValueError(msg)
        if self.cost_usd is not None and any(m.cost_usd is None for m in self.usage.by_model):
            msg = "cost_usd precisa ser None quando algum modelo não tem preço"
            raise ValueError(msg)
        if not self.abstained and not self.claims:
            msg = "resposta sem abstenção precisa de ao menos uma afirmação citada"
            raise ValueError(msg)
        citaveis = {c.ref for c in self.citations}
        citadas = [ref for claim in self.claims for ref in claim.citacoes]
        citadas += [ref for t in self.tables for refs in t.citacoes_por_linha for ref in refs]
        if any(ref not in citaveis for ref in citadas):
            msg = "afirmação ou linha de tabela cita ref ausente de citations"
            raise ValueError(msg)
        return self


# ----------------------------------------------------------------- eventos


class StatusEvent(_Model):
    type: Literal["status"] = "status"
    stage: Stage
    route: Route | None = None


class CitationsEvent(_Model):
    type: Literal["citations"] = "citations"
    citations: list[Citation]


class VerificationEvent(_Model):
    type: Literal["verification"] = "verification"
    steps: list[VerificationStep]
    confidence: Score
    confidence_components: dict[str, float] = Field(default_factory=dict)


class TokenEvent(_Model):
    type: Literal["token"] = "token"
    text: str = Field(min_length=1)


class DoneEvent(_Model):
    type: Literal["done"] = "done"
    result: AnswerResult


class ErrorEvent(_Model):
    """Falha não recuperável. `message` sem PII nem detalhe interno."""

    type: Literal["error"] = "error"
    code: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    message: str


AgentEvent = Annotated[
    StatusEvent | CitationsEvent | VerificationEvent | TokenEvent | DoneEvent | ErrorEvent,
    Field(discriminator="type"),
]
AGENT_EVENT_ADAPTER: TypeAdapter[AgentEvent] = TypeAdapter(AgentEvent)


class AnswerAgent(Protocol):
    """Implementado como gerador assíncrono (`async def answer(...)` com `yield`)."""

    def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]: ...
