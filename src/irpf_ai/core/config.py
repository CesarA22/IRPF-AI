"""Configuração 12-factor: tudo vem de variáveis de ambiente (ou de um `.env` local).

`Settings` falha rápido na criação se faltar variável obrigatória. Segredos são
`SecretStr`, então nunca aparecem em `repr`, logs ou tracebacks por acidente.
"""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, SecretStr, StringConstraints, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["local", "test", "development", "staging", "production"]

_PG_PREFIXES = ("postgresql+asyncpg://", "postgresql://", "postgres://")

# Texto obrigatório: sem espaços nas pontas e não vazio.
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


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

    @field_validator("database_url")
    @classmethod
    def _check_database_url(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(_PG_PREFIXES):
            msg = "DATABASE_URL precisa começar com postgresql:// ou postgres://"
            raise ValueError(msg)
        return value

    @property
    def use_json_logs(self) -> bool:
        if self.log_json is not None:
            return self.log_json
        return self.app_env != "local"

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
