"""Disjuntor da explicação gerada pelo LLM (#14, prioridade da demo de 28/12).

Depois de cota esgotada (ou configuração inválida), ou de N falhas SEGUIDAS do provedor, o
agente para de chamar o LLM por `pausa_s` e responde só com os fatos, sem tentar a cada
pergunta. Passada a pausa, a próxima pergunta tenta de novo (meio-aberto): sucesso fecha,
falha reabre. Recusa e saída fora do esquema são problema da resposta do modelo, não do
provedor: não contam nem zeram a sequência.

Estado em memória, por processo (a PoC roda uma instância da api por ambiente).
"""

from collections.abc import Callable

from irpf_ai.core.logging import get_logger
from irpf_ai.llm import (
    LLMConfigError,
    LLMError,
    LLMQuotaError,
    LLMRateLimitError,
    LLMRequestError,
    LLMTimeoutError,
    LLMUnavailableError,
)

log = get_logger("irpf_ai.agents.answer")

# Abrem na hora: não adianta tentar de novo antes de alguém agir (crédito, configuração).
_ABREM_NA_HORA: tuple[type[LLMError], ...] = (LLMQuotaError, LLMConfigError)
# Falhas do provedor: N seguidas abrem.
_DO_PROVEDOR: tuple[type[LLMError], ...] = (
    LLMTimeoutError,
    LLMRateLimitError,
    LLMUnavailableError,
    LLMRequestError,
)


class Disjuntor:
    def __init__(
        self, *, pausa_s: float, falhas_para_abrir: int, relogio: Callable[[], float]
    ) -> None:
        self._pausa_s = pausa_s
        self._falhas_para_abrir = falhas_para_abrir
        self._relogio = relogio
        self._falhas = 0
        self._aberto_ate: float | None = None

    def aberto(self) -> bool:
        return self._aberto_ate is not None and self._relogio() < self._aberto_ate

    def registrar_sucesso(self) -> None:
        self._falhas = 0
        self._aberto_ate = None

    def registrar_falha(self, erro: type[LLMError]) -> None:
        if issubclass(erro, _ABREM_NA_HORA):
            self._abrir(erro.__name__)
        elif issubclass(erro, _DO_PROVEDOR):
            self._falhas += 1
            if self._falhas >= self._falhas_para_abrir:
                self._abrir(f"{self._falhas} falhas seguidas ({erro.__name__})")

    def _abrir(self, motivo: str) -> None:
        self._aberto_ate = self._relogio() + self._pausa_s
        self._falhas = 0
        log.warning("explicacao_disjuntor_aberto", motivo=motivo, pausa_s=self._pausa_s)
