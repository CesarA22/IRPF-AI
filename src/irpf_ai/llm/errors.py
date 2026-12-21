"""Erros do gateway LLM. Mensagens nunca carregam conteúdo de prompt ou de resposta."""


class LLMError(Exception):
    """Base de todos os erros do gateway."""


class LLMConfigError(LLMError):
    """Configuração ausente ou inválida (chave, nome de modelo, prompt)."""


class LLMTimeoutError(LLMError):
    """O provedor não respondeu no prazo, mesmo após as retentativas."""


class LLMRateLimitError(LLMError):
    """Limite de taxa (429) persistiu após as retentativas, ou a cota acabou."""


class LLMUnavailableError(LLMError):
    """Erro 5xx ou de conexão persistiu após as retentativas."""


class LLMRequestError(LLMError):
    """Erro não transitório do provedor (4xx): não adianta repetir."""


class LLMRefusalError(LLMError):
    """O modelo recusou responder."""


class LLMSchemaError(LLMError):
    """A resposta não veio no schema pedido (incompleta ou inválida)."""
