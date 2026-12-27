"""Disjuntor do provedor de LLM (#88), compartilhado pela explicação gerada e pelo título (#100).

Uma instância por processo, montada no app e entregue aos dois: a cota esgotada vista por um
vale para o outro.

- **Fechado:** chama o LLM. Cota esgotada (ou configuração inválida) abre na hora; N falhas
  SEGUIDAS do provedor (timeout, rate limit, indisponível, requisição) abrem.
- **Aberto:** por `pausa_s`, ninguém chama o LLM; o agente responde só com os fatos.
- **Meio-aberto:** passada a pausa, UMA chamada (a sonda) é liberada. Sucesso fecha; qualquer
  falha do provedor reabre na hora. Enquanto a sonda roda, as outras seguem só com os fatos.

Cada abertura muda a GERAÇÃO. Quem vai chamar o LLM pede um bilhete (`permitir`) com a
geração atual e devolve o resultado com ele (`concluir`): o desfecho de uma chamada que
começou antes de uma abertura não mexe na pausa nova (um sucesso antigo não fecha a pausa
aberta por cota). Recusa e saída fora do esquema são problema da resposta do modelo, não do
provedor: não contam nem zeram a sequência (na sonda, mostram que o provedor respondeu). Quem não
tem o que dizer do provedor devolve o bilhete (`devolver`), e nada muda.

Estado em memória, por processo (a PoC roda uma instância da api por ambiente).
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from irpf_ai.core.logging import get_logger
from irpf_ai.llm.errors import (
    LLMConfigError,
    LLMError,
    LLMQuotaError,
    LLMRateLimitError,
    LLMRequestError,
    LLMTimeoutError,
    LLMUnavailableError,
)

if TYPE_CHECKING:
    from irpf_ai.core.config import Settings

log = get_logger("irpf_ai.llm")

# Abrem na hora: não adianta tentar de novo antes de alguém agir (crédito, configuração).
_ABREM_NA_HORA: tuple[type[LLMError], ...] = (LLMQuotaError, LLMConfigError)
# Falhas do provedor: N seguidas abrem (na sonda, uma basta).
_DO_PROVEDOR: tuple[type[LLMError], ...] = (
    LLMTimeoutError,
    LLMRateLimitError,
    LLMUnavailableError,
    LLMRequestError,
)


@dataclass(frozen=True)
class Bilhete:
    geracao: int
    sonda: bool


def disjuntor_do_provedor(settings: "Settings", relogio: Callable[[], float]) -> "Disjuntor":
    """O disjuntor com a pausa e o limite de falhas configurados (EXPLICACAO_DISJUNTOR_*)."""
    return Disjuntor(
        pausa_s=settings.explicacao_disjuntor_s,
        falhas_para_abrir=settings.explicacao_disjuntor_falhas,
        relogio=relogio,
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
        self._sondando = False
        self._geracao = 0

    def aberto(self) -> bool:
        """Em pausa, ou com a sonda do meio-aberto em andamento."""
        if self._aberto_ate is None:
            return False
        return self._sondando or self._relogio() < self._aberto_ate

    def permitir(self) -> Bilhete | None:
        """Bilhete para chamar o LLM agora, ou None (responda só com os fatos)."""
        if self._aberto_ate is None:
            return Bilhete(self._geracao, sonda=False)
        if self._sondando or self._relogio() < self._aberto_ate:
            return None
        self._sondando = True  # meio-aberto: esta é a única chamada liberada
        return Bilhete(self._geracao, sonda=True)

    def valido(self, bilhete: Bilhete) -> bool:
        """O bilhete ainda vale (nenhuma abertura desde que foi emitido)?"""
        return bilhete.geracao == self._geracao

    def devolver(self, bilhete: Bilhete) -> None:
        """Sem desfecho: a chamada não aconteceu, foi cancelada, ou o defeito foi nosso. Nada se
        aprende do provedor. A sequência de falhas fica como está, e a sonda passa para a próxima
        pergunta."""
        if bilhete.sonda and bilhete.geracao == self._geracao:
            self._sondando = False

    def concluir(
        self, bilhete: Bilhete, *, chamou: bool, erro: type[LLMError] | None = None
    ) -> None:
        """Desfecho da chamada. `chamou=False`: o LLM nem foi chamado (sem tempo, cancelada)."""
        if not chamou:
            self.devolver(bilhete)
            return
        if bilhete.geracao != self._geracao:
            return  # começou antes de uma abertura: não mexe na pausa nova
        if bilhete.sonda:
            self._sondando = False
            if erro is not None and issubclass(erro, _ABREM_NA_HORA + _DO_PROVEDOR):
                self._abrir(f"sonda falhou ({erro.__name__})")
            else:
                self._fechar()
            return
        if erro is None:
            self._falhas = 0
        elif issubclass(erro, _ABREM_NA_HORA):
            self._abrir(erro.__name__)
        elif issubclass(erro, _DO_PROVEDOR):
            self._falhas += 1
            if self._falhas >= self._falhas_para_abrir:
                self._abrir(f"{self._falhas} falhas seguidas ({erro.__name__})")

    def _abrir(self, motivo: str) -> None:
        self._aberto_ate = self._relogio() + self._pausa_s
        self._sondando = False
        self._falhas = 0
        self._geracao += 1
        log.warning("explicacao_disjuntor_aberto", motivo=motivo, pausa_s=self._pausa_s)

    def _fechar(self) -> None:
        self._aberto_ate = None
        self._falhas = 0
        log.info("explicacao_disjuntor_fechado")
