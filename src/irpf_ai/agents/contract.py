"""Contrato entre o `/v1/chat` (#6) e o agente de respostas (#13). ADR 0002, seção 1.

O agente recebe a pergunta já sanitizada (CPF pseudonimizado pelo #7) e o histórico pronto,
e devolve eventos. Ele não conhece HTTP, a memória em Redis nem a auditoria: o evento `done`
carrega o `AnswerResult` inteiro, que é tudo o que a auditoria grava.

Regras da sequência de eventos (o `/v1/chat` confere):
- termina com exatamente um `done` ou um `error`, e nada vem depois;
- `token` só sai depois da verificação (texto já verificado);
- `facts` sai no máximo uma vez por tentativa, só quando ainda falta gerar a explicação (#198).
  Depois dele, o `done` nunca é abstenção, traz as mesmas tabelas e citações, e as últimas
  afirmações são as do `facts`; as da explicação, no máximo 4, ficam acima. O turno interrompido
  e reenviado é outra tentativa: o que saiu na anterior não vale mais.

As invariantes que cabem no tipo ficam no tipo:
- citação `rejeitado` não existe; a ref começa pelo label da citação;
- resposta sem abstenção tem afirmações; afirmações e linhas de tabela só citam refs de
  `citations`, e cada `Consulta:<n>` citada tem exatamente uma execução em `queries`;
- totais de consumo e custo são derivados da soma por modelo; custo desconhecido é `None`;
- acerto de cache aponta a requisição de origem e nunca é abstenção;
- nenhum número não finito (NaN e infinito não existem em JSON).
"""

import math
from collections import Counter
from collections.abc import AsyncIterator, Iterable
from typing import Annotated, Any, Literal, Protocol, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    computed_field,
    model_validator,
)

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

CONSULTA = "Consulta"

Score = Annotated[float, Field(ge=0.0, le=1.0)]
NonNegative = Annotated[float, Field(ge=0.0)]
Count = Annotated[int, Field(ge=0)]
NonEmpty = Annotated[str, Field(min_length=1)]
# `Label:chave`, com a chave estável do ADR 0001, ou `Consulta:<n>`.
Ref = Annotated[str, Field(pattern=r"^[A-Z][A-Za-z]*:\S.*$", max_length=300)]
ConsultaRef = Annotated[str, Field(pattern=r"^Consulta:[0-9]+$")]


def label_da_ref(ref: str) -> str:
    return ref.split(":", 1)[0]


def _repetidas(refs: Iterable[str]) -> list[str]:
    return sorted(ref for ref, n in Counter(refs).items() if n > 1)


class _Model(BaseModel):
    # NaN e infinito viram `null` no JSON e quebram a releitura do `done` (auditoria, cache).
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


# ----------------------------------------------------------------- entrada


class Turn(_Model):
    """Um turno da conversa, já sanitizado."""

    role: Literal["user", "assistant"]
    content: str


class AnswerRequest(_Model):
    question: NonEmpty  # já sanitizada pelo /v1/chat
    conversation_id: str | None = None
    history: list[Turn] = Field(default_factory=list)  # últimos N turnos, do mais antigo
    request_id: NonEmpty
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

    @model_validator(mode="after")
    def _coerencia(self) -> Self:
        if label_da_ref(self.ref) != self.label:
            msg = "a ref precisa começar pelo label da citação"
            raise ValueError(msg)
        if self.label == CONSULTA and self.status is not None:
            msg = "Consulta não tem status de aprovação"
            raise ValueError(msg)
        return self


class ClaimOut(_Model):
    texto: NonEmpty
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
    """Consulta executada no grafo. Parâmetros nunca levam CPF em claro.

    `filtros` e `derivacao` registram o que a ferramenta fez em código depois do Cypher
    (ex.: casar termo sem acento, calcular métricas em `checks/`), para a auditoria guardar
    o que de fato fundamentou as linhas.
    """

    ref: ConsultaRef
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


class CallUsage(_Model):
    """Uma chamada ao LLM desta resposta, SEM conteúdo (telemetria do #202). `error` é só o nome
    da classe do erro do gateway (nunca a mensagem). O Forja tira este campo do resultado que
    vai à conversa e ao `done`: ele serve à telemetria por turno."""

    kind: Literal["structured", "vision", "embedding"]
    model: str
    prompt_id: str | None = None
    prompt_version: str | None = None
    input_tokens: Count = 0
    cached_input_tokens: Count = 0
    output_tokens: Count = 0
    cost_usd: NonNegative | None = None
    latency_ms: NonNegative = 0.0
    cached: bool = False
    attempts: Count = 1
    error: str | None = None


_TOTAIS = ("calls", "input_tokens", "cached_input_tokens", "output_tokens", "cost_usd")


def _mesmo_total(informado: Any, derivado: float | None) -> bool:
    if informado is None or derivado is None:
        return informado is derivado
    return isinstance(informado, int | float) and math.isclose(informado, derivado, abs_tol=1e-9)


class UsageSummary(_Model):
    """Consumo por modelo. Os totais (inclusive o custo) são DERIVADOS de `by_model`.

    Eles saem no JSON, mas nunca são informados à parte: na releitura (auditoria, cache), um
    total presente só é aceito se for igual ao derivado. O custo total é None se algum modelo
    não tem preço, para um custo desconhecido nunca virar zero.
    """

    by_model: list[ModelUsage] = Field(default_factory=list)

    @classmethod
    def of(cls, by_model: Iterable[ModelUsage]) -> Self:
        return cls(by_model=list(by_model))

    @computed_field  # type: ignore[prop-decorator]
    @property
    def calls(self) -> int:
        return sum(m.calls for m in self.by_model)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def input_tokens(self) -> int:
        return sum(m.input_tokens for m in self.by_model)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cached_input_tokens(self) -> int:
        return sum(m.cached_input_tokens for m in self.by_model)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def output_tokens(self) -> int:
        return sum(m.output_tokens for m in self.by_model)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cost_usd(self) -> float | None:
        custos = [m.cost_usd for m in self.by_model]
        return None if None in custos else sum(c for c in custos if c is not None)

    @model_validator(mode="before")
    @classmethod
    def _totais_derivados(cls, data: Any) -> Any:
        """Aceita os totais do JSON só se baterem com a soma; nunca os usa como fonte."""
        if not isinstance(data, dict) or not any(campo in data for campo in _TOTAIS):
            return data
        data = dict(data)
        informados = {campo: data.pop(campo) for campo in _TOTAIS if campo in data}
        derivado = cls(**data)
        for campo, valor in informados.items():
            if not _mesmo_total(valor, getattr(derivado, campo)):
                msg = f"{campo} é derivado da soma por modelo e não bate com o informado"
                raise ValueError(msg)
        return data


class CacheInfo(_Model):
    """Só a explicação gerada é reaproveitada (#277): os fatos são sempre desta requisição."""

    hit: bool = False
    origin_request_id: NonEmpty | None = None  # requisição que gerou a explicação

    @model_validator(mode="after")
    def _origem(self) -> Self:
        if self.hit != (self.origin_request_id is not None):
            msg = "acerto de cache exige origin_request_id, e só acerto o tem"
            raise ValueError(msg)
        return self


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
    usage: UsageSummary = Field(default_factory=UsageSummary)  # inclui o custo total derivado
    # Por chamada (#202). None: não registrado (turno anterior ao #215). Lista vazia é medida:
    # nenhuma chamada (acerto de cache ou resposta sem LLM).
    usage_calls: list[CallUsage] | None = None
    latency_ms: dict[str, NonNegative] = Field(default_factory=dict)  # por etapa
    prompt_versions: dict[str, str] = Field(default_factory=dict)  # id do prompt -> versão
    versao_carga: str | None = None
    agent_version: NonEmpty
    abstained: bool = False
    abstention_reason: AbstentionReason | None = None
    cache: CacheInfo = Field(default_factory=CacheInfo)

    @property
    def cost_usd(self) -> float | None:
        """Custo desta requisição (em acerto de cache, só a leitura). None: desconhecido."""
        return self.usage.cost_usd

    @model_validator(mode="after")
    def _invariantes(self) -> Self:
        if self.abstained != (self.abstention_reason is not None):
            msg = "abstained e abstention_reason precisam andar juntos"
            raise ValueError(msg)
        if not self.abstained and not self.claims:
            msg = "resposta sem abstenção precisa de ao menos uma afirmação citada"
            raise ValueError(msg)
        if self.cache.hit and self.abstained:
            msg = "abstenção não entra no cache, então não pode ser acerto de cache"
            raise ValueError(msg)
        self._refs_resolviveis()
        return self

    def _refs_resolviveis(self) -> None:
        refs_citadas = [c.ref for c in self.citations]
        refs_consultas = [q.ref for q in self.queries]
        if repetidas := _repetidas(refs_citadas) + _repetidas(refs_consultas):
            msg = f"refs ambíguas (repetidas): {repetidas}"
            raise ValueError(msg)
        executadas = set(refs_consultas)
        if orfas := sorted(
            c.ref for c in self.citations if c.label == CONSULTA and c.ref not in executadas
        ):
            msg = f"Consulta citada sem execução em queries: {orfas}"
            raise ValueError(msg)
        citaveis = set(refs_citadas)
        usadas = [ref for claim in self.claims for ref in claim.citacoes]
        usadas += [ref for t in self.tables for refs in t.citacoes_por_linha for ref in refs]
        if ausentes := sorted({ref for ref in usadas if ref not in citaveis}):
            msg = f"afirmação ou linha de tabela cita ref ausente de citations: {ausentes}"
            raise ValueError(msg)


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


class FactsEvent(_Model):
    """Os fatos já verificados, sem esperar pela explicação (#198). As citações deles saem
    antes, no `citations`."""

    type: Literal["facts"] = "facts"
    claims: list[ClaimOut] = Field(min_length=1)
    tables: list[Tabela] = Field(default_factory=list)

    @model_validator(mode="after")
    def _so_do_codigo(self) -> Self:
        if any(c.origem != "codigo" for c in self.claims):
            msg = "facts só leva afirmação escrita pelo código"
            raise ValueError(msg)
        return self


class TokenEvent(_Model):
    type: Literal["token"] = "token"
    text: NonEmpty


class DoneEvent(_Model):
    type: Literal["done"] = "done"
    result: AnswerResult


class TitleEvent(_Model):
    """Título da conversa (#60). Emitido só pelo ChatService, nunca pelo agente, e nunca
    depois do done: o provisório (regra) no 1º turno, como primeiro evento; o definitivo
    (LLM) se ficar pronto antes do evento final."""

    type: Literal["title"] = "title"
    title: NonEmpty
    provisional: bool
    source: Literal["regra", "llm"]


class ErrorEvent(_Model):
    """Falha não recuperável. `message` sem PII nem detalhe interno."""

    type: Literal["error"] = "error"
    code: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    message: str


AgentEvent = Annotated[
    StatusEvent
    | CitationsEvent
    | VerificationEvent
    | FactsEvent
    | TokenEvent
    | DoneEvent
    | ErrorEvent
    | TitleEvent,
    Field(discriminator="type"),
]
AGENT_EVENT_ADAPTER: TypeAdapter[AgentEvent] = TypeAdapter(AgentEvent)


class AnswerAgent(Protocol):
    """Implementado como gerador assíncrono (`async def answer(...)` com `yield`)."""

    def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]: ...
