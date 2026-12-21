"""Erros do gateway LLM. Mensagens nunca carregam conteúdo de prompt ou de resposta."""


class LLMError(Exception):
    """Base de todos os erros do gateway.

    `public_code` e `user_message` são o que pode chegar ao usuário (SSE do /v1/chat,
    playground): sem detalhe interno, sem conteúdo.
    """

    public_code = "ia_erro"
    user_message = "Não foi possível consultar o serviço de IA agora. Tente novamente."


class LLMConfigError(LLMError):
    """Configuração ausente ou inválida (chave, nome de modelo, prompt)."""


class LLMTimeoutError(LLMError):
    """O provedor não respondeu no prazo, mesmo após as retentativas."""


class LLMRateLimitError(LLMError):
    """Limite de taxa (429) persistiu após as retentativas."""


class LLMQuotaError(LLMError):
    """Conta do provedor sem crédito ou sem cota (429 `insufficient_quota`,
    `credit_balance_exhausted`). Nunca é retentado: nada muda até alguém recarregar a conta.
    Pipelines em lote devem abortar ao recebê-lo.
    """

    public_code = "ia_indisponivel"
    user_message = "O serviço de IA está indisponível no momento. Tente novamente mais tarde."


class LLMUnavailableError(LLMError):
    """Erro 5xx ou de conexão persistiu após as retentativas."""


class LLMRequestError(LLMError):
    """Erro não transitório do provedor (4xx): não adianta repetir."""


class LLMRefusalError(LLMError):
    """O modelo recusou responder."""


class LLMSchemaError(LLMError):
    """A resposta não veio no schema pedido (incompleta ou inválida)."""
