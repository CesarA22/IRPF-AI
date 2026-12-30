"""Configuração 12-factor: tudo vem de variáveis de ambiente (ou de um `.env` local).

`Settings` falha rápido na criação se faltar variável obrigatória. Segredos são
`SecretStr`, então nunca aparecem em `repr`, logs ou tracebacks por acidente.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

AppEnv = Literal["local", "test", "development", "staging", "production"]

_PG_PREFIXES = ("postgresql+asyncpg://", "postgresql://", "postgres://")

# Texto obrigatório: sem espaços nas pontas e não vazio.
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ModelPrice(BaseModel):
    """Preço de um modelo em USD por 1 milhão de tokens."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    input: float = Field(ge=0)
    output: float = Field(default=0.0, ge=0)
    # Tokens de entrada servidos do cache do provedor; None = mesmo preço de `input`.
    cached_input: float | None = Field(default=None, ge=0)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        # `VAR=` (vazio) conta como ausente: obrigatória falha, opcional vira default/None.
        env_ignore_empty=True,
        # Erro de validação não pode ecoar o valor (pode ser segredo).
        hide_input_in_errors=True,
    )

    # --- aplicação
    app_env: AppEnv = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # None = automático: JSON fora de `local`, console colorido em `local`.
    log_json: bool | None = None
    git_commit: str = Field(
        default="unknown",
        validation_alias=AliasChoices("GIT_COMMIT", "RAILWAY_GIT_COMMIT_SHA"),
    )

    # --- Neo4j (obrigatório)
    neo4j_uri: NonBlank
    neo4j_username: NonBlank
    neo4j_password: SecretStr
    neo4j_database: NonBlank = "neo4j"
    neo4j_max_pool_size: int = Field(default=50, gt=0)
    neo4j_connection_timeout_s: float = Field(default=5.0, gt=0)
    neo4j_acquisition_timeout_s: float = Field(default=5.0, gt=0)
    neo4j_query_timeout_s: float = Field(default=15.0, gt=0)
    # Aplica as migrações de schema no startup da API (idempotente). Padrão: só pelo CLI
    # `python -m irpf_ai.graph.migrate` (pre-deploy do Railway).
    neo4j_migrate_on_startup: bool = False

    # --- Redis e Postgres (obrigatórios)
    redis_url: SecretStr
    database_url: SecretStr
    redis_socket_timeout_s: float = Field(default=2.0, gt=0)
    redis_max_connections: int = Field(default=50, gt=0)
    postgres_pool_size: int = Field(default=5, gt=0)
    postgres_max_overflow: int = Field(default=10, ge=0)
    postgres_connect_timeout_s: float = Field(default=5.0, gt=0)
    postgres_command_timeout_s: float = Field(default=15.0, gt=0)
    # Schema das tabelas do app (search_path de toda conexão). None: o padrão do banco.
    # Os testes usam um schema exclusivo por execução para não tocar em dados compartilhados.
    postgres_schema: str | None = Field(default=None, pattern=r"^[a-z_][a-z0-9_]{0,62}$")

    # --- /ready: timeout de cada dependência (checadas em paralelo)
    ready_timeout_s: float = Field(default=2.0, gt=0)

    # --- segurança (obrigatório): chave do HMAC de pseudonimização de CPF
    pseudonimo_key: SecretStr = Field(min_length=32)

    # --- OpenAI: opcional no boot (a API sobe sem LLM); quem usa valida.
    # Nomes de modelo nunca têm default no código.
    openai_api_key: SecretStr | None = None
    openai_model_fast: str | None = None
    openai_model_strong: str | None = None
    openai_model_vision: str | None = None
    openai_embedding_model: str | None = None
    openai_embedding_dimensions: int = Field(default=1536, gt=0)

    # --- gateway LLM (#12): limites, retries, cache e preços
    llm_timeout_s: float = Field(default=60.0, gt=0)
    llm_max_retries: int = Field(default=3, ge=0, le=10)
    llm_retry_base_s: float = Field(default=0.5, gt=0)
    llm_retry_max_s: float = Field(default=8.0, gt=0)
    llm_max_concurrency: int = Field(default=8, gt=0)
    llm_embedding_batch_size: int = Field(default=128, gt=0, le=2048)
    llm_cache_enabled: bool = True
    llm_cache_ttl_s: int = Field(default=30 * 24 * 3600, gt=0)
    # USD por 1 milhão de tokens, por nome de modelo, em JSON. Ex.:
    # LLM_PRICES='{"<modelo>": {"input": 0.4, "cached_input": 0.1, "output": 1.6}}'
    llm_prices: dict[str, ModelPrice] = Field(default_factory=dict)

    # --- chat (#6): prazos e limites. O agente tem um orçamento menor que o teto da
    # requisição, para sobrar tempo de emitir a abstenção (ADR 0002, seção 8).
    chat_timeout_s: float = Field(default=10.0, gt=0)
    agent_deadline_s: float = Field(default=8.0, gt=0)
    chat_max_question_chars: int = Field(default=2000, gt=0, le=20000)
    # Memória de conversa (Redis): últimos N turnos (pergunta e resposta contam 2) e TTL.
    chat_memory_turns: int = Field(default=10, gt=0, le=100)
    chat_memory_ttl_s: int = Field(default=24 * 3600, gt=0)

    # --- agente de respostas (#13, ADR 0002). `stub` (abstém sempre, sem grafo) só em local
    # e test: fora disso, a app não sobe com ele, para nunca responder com o stub sem querer.
    answer_agent: Literal["real", "stub"] = "real"
    # Explicação gerada pelo LLM sobre os fatos (#14). `off` deixa o agente 100% determinístico
    # (ex.: na demo). Com `on`, só liga com OPENAI_API_KEY e OPENAI_MODEL_FAST.
    explicacao_llm: Literal["on", "off"] = "on"
    # Busca nos textos de orientação para perguntas abertas (#200). `off`, ou sem
    # OPENAI_EMBEDDING_MODEL: a pergunta que nenhuma regra reconhece vira abstenção.
    rota_vetorial: Literal["on", "off"] = "on"
    # Prazo da escolha de textos guardada no cache do gateway (#284): o mesmo da explicação.
    rota_vetorial_cache_ttl_s: int = Field(default=7 * 24 * 3600, gt=0)
    # Ano-calendário de quem não diz o ano e não está falando de um dossiê (#291). Sem padrão no
    # código: vazia, a app sobe, e o agente pede o ano na pergunta.
    ano_calendario_padrao: int | None = Field(default=None, ge=1900, le=2100)
    # Título da conversa pelo LLM (#60/#100), decisão separada da explicação: `off` deixa o
    # título só na regra determinística (termos de assunto).
    titulo_llm: Literal["on", "off"] = "on"
    # Disjuntor do PROVEDOR (explicação e título, #88/#100): cota esgotada abre na hora; N falhas
    # seguidas abrem. Aberto, ninguém chama o LLM por esta pausa (resposta só com os fatos,
    # título provisório).
    explicacao_disjuntor_s: float = Field(default=600.0, gt=0)
    explicacao_disjuntor_falhas: int = Field(default=3, ge=1)
    agent_confidence_threshold: float = Field(default=0.7, ge=0, le=1)
    agent_query_timeout_s: float = Field(default=3.0, gt=0)
    # Explicação guardada no Redis, com a chave pela pergunta e pelos fatos (#277).
    agent_cache_enabled: bool = True
    agent_cache_ttl_s: int = Field(default=7 * 24 * 3600, gt=0)

    # --- contas (#201, ADR 0015), sessão e CORS
    # APP_USER/APP_PASSWORD são a semente do primeiro admin, lidas na subida e só quando não há
    # admin ativo: criam a conta, ou a reativam como admin. Trocar a APP_PASSWORD depois não muda
    # a senha gravada.
    app_user: str | None = None
    app_password: SecretStr | None = None
    session_ttl_s: int = Field(default=12 * 3600, gt=0)  # expiração deslizante
    login_max_falhas: int = Field(default=5, gt=0)  # por IP, dentro da janela
    login_janela_s: int = Field(default=60, gt=0)
    # Origens do serviço `web` (vírgula ou JSON). Vazio: sem CORS (o web faz proxy).
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # --- ingestão (#5): token de serviço do n8n. Sem ele, POST /v1/documents responde 503.
    ingest_token: SecretStr | None = None
    ingest_max_paginas: int = Field(default=2000, gt=0)

    # --- evals (#137): token de serviço que libera o `done` completo do /v1/chat (consultas,
    # custo, versões, latência). Sem ele, o `done` sai sempre no perfil público.
    evals_token: SecretStr | None = Field(default=None, min_length=32)

    # --- playground (Gradio): desligado se faltar usuário ou senha
    playground_user: str | None = None
    playground_password: SecretStr | None = None

    # --- pipelines locais de carga de conhecimento (opcional)
    knowledge_dir: Path | None = None

    @field_validator("neo4j_password", "redis_url", "database_url", "pseudonimo_key")
    @classmethod
    def _required_secret_not_blank(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            msg = "não pode ser vazio"
            raise ValueError(msg)
        return value

    @field_validator("app_user")
    @classmethod
    def _app_user_no_formato_do_login(cls, value: str | None) -> str | None:
        """A mensagem não repete o valor (decisão do Maestro na #201)."""
        from irpf_ai.core.security import login_canonico

        if value is not None and login_canonico(value) is None:
            msg = "APP_USER precisa ter de 3 a 64 caracteres de a-z, 0-9, '.', '_' e '-'"
            raise ValueError(msg)
        return value

    @field_validator("database_url")
    @classmethod
    def _check_database_url(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(_PG_PREFIXES):
            msg = "DATABASE_URL precisa começar com postgresql:// ou postgres://"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _stub_so_em_local_ou_teste(self) -> Self:
        if self.answer_agent == "stub" and self.app_env not in ("local", "test"):
            msg = "ANSWER_AGENT=stub só é permitido com APP_ENV local ou test"
            raise ValueError(msg)
        return self

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _origens(cls, value: object) -> object:
        if isinstance(value, str):
            texto = value.strip()
            if texto.startswith("["):
                return json.loads(texto)
            return [origem.strip() for origem in texto.split(",") if origem.strip()]
        return value

    @model_validator(mode="after")
    def _prazo_do_agente_cabe_no_timeout(self) -> Self:
        if self.agent_deadline_s >= self.chat_timeout_s:
            msg = "AGENT_DEADLINE_S precisa ser menor que CHAT_TIMEOUT_S"
            raise ValueError(msg)
        return self

    @property
    def use_json_logs(self) -> bool:
        if self.log_json is not None:
            return self.log_json
        return self.app_env != "local"

    @property
    def postgres_connect_args(self) -> dict[str, object]:
        """Argumentos de conexão do asyncpg: timeouts e, se houver, o `search_path`."""
        args: dict[str, object] = {
            "timeout": self.postgres_connect_timeout_s,
            "command_timeout": self.postgres_command_timeout_s,
        }
        if self.postgres_schema is not None:
            args["server_settings"] = {"search_path": self.postgres_schema}
        return args

    @property
    def database_url_async(self) -> str:
        """URL do Postgres para SQLAlchemy async (driver asyncpg).

        O Railway entrega `postgresql://` ou `postgres://`; trocamos só o esquema.
        """
        url = self.database_url.get_secret_value()
        for prefix in _PG_PREFIXES:
            if url.startswith(prefix):
                url = url.removeprefix(prefix)
                break
        return "postgresql+asyncpg://" + url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
