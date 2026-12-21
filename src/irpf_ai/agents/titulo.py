"""Título automático da conversa pelo assunto (#60).

- `titulo_provisorio`: regra determinística, sem LLM. Palavras-chave da 1ª pergunta já
  pseudonimizada (até 6), sem tokens de CPF, números de documento nem palavras vazias.
  Serve enquanto o LLM não responde (ou está sem crédito) e é marcado como provisório.
- `gerar_titulo`: modelo rápido via gateway, prompt versionado e `reasoning_effort="none"`.
  No 3º turno, só troca se o assunto mudou. Título inválido (tamanho, PII) é descartado.
  Erro do LLM (inclusive `LLMQuotaError`) nunca sobe: cai no provisório ou mantém o atual.
- Título manual (renomeado pelo usuário) nunca é sobrescrito: `gerar_titulo` devolve None.

Quem guarda o título e emite o evento SSE `title` é o chat (#59/#6); aqui só se decide o texto.
"""

import re
import unicodedata
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from irpf_ai.core.logging import get_logger
from irpf_ai.core.security import parece_documento, pseudonimizar_texto
from irpf_ai.llm import LLMError, LLMGateway, load_prompt

log = get_logger("irpf_ai.agents.titulo")

PROMPT_TITULO = ("agente.titulo", "v1")
MIN_PALAVRAS, MAX_PALAVRAS, MAX_CARACTERES = 3, 6, 60
TITULO_VAZIO = "Nova conversa"

# Palavras sem conteúdo para um título: interrogativos, artigos, preposições e verbos
# genéricos de pergunta. Comparação sem acento e em minúsculas.
_VAZIAS = frozenset(
    [
        "a",
        "o",
        "as",
        "os",
        "um",
        "uma",
        "uns",
        "umas",
        "de",
        "da",
        "do",
        "das",
        "dos",
        "em",
        "na",
        "no",
        "nas",
        "nos",
        "para",
        "por",
        "pelo",
        "pela",
        "com",
        "sem",
        "e",
        "ou",
        "que",
        "qual",
        "quais",
        "quem",
        "como",
        "quando",
        "onde",
        "quanto",
        "quantos",
        "quantas",
        "porque",
        "por",
        "que",
        "me",
        "nos",
        "se",
        "ja",
        "mais",
        "menos",
        "muito",
        "sao",
        "e",
        "eh",
        "esta",
        "estao",
        "existe",
        "existem",
        "tem",
        "tenho",
        "ha",
        "sobre",
        "ate",
        "entre",
        "diga",
        "liste",
        "mostre",
        "mostra",
        "quero",
        "queria",
        "pode",
        "poderia",
        "preciso",
        "precisa",
        "precisamos",
        "favor",
        "voce",
        "vocês",
        "voces",
    ]
)
_PSEUDONIMO = re.compile(r"<cpf:[0-9a-f]+>|PessoaFisica:[0-9a-f]+", re.IGNORECASE)
_PALAVRA = re.compile(r"[\w][\w./-]*", re.UNICODE)
_CHAVE_DETECCAO = SecretStr("deteccao-de-cpf-no-titulo-descartada")


class Titulo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    texto: str = Field(min_length=1, max_length=MAX_CARACTERES)
    provisorio: bool
    origem: Literal["regra", "llm"]


class TituloGerado(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    titulo: str = Field(max_length=120)
    mudou_assunto: bool = True


def _sem_acento(palavra: str) -> str:
    return unicodedata.normalize("NFKD", palavra).encode("ascii", "ignore").decode().lower()


def _seguro(texto: str) -> bool:
    """Sem CPF em claro, sem pseudônimo e sem número com cara de documento."""
    if _PSEUDONIMO.search(texto) or parece_documento(texto):
        return False
    return pseudonimizar_texto(texto, _CHAVE_DETECCAO).count("<cpf:") == 0


def titulo_provisorio(pergunta: str) -> Titulo:
    """Palavras-chave da pergunta (já pseudonimizada), até 6, sem PII."""
    limpa = _PSEUDONIMO.sub(" ", pergunta)
    palavras = []
    for palavra in _PALAVRA.findall(limpa):
        palavra = palavra.strip("./-")
        if not palavra or _sem_acento(palavra) in _VAZIAS or not _seguro(palavra):
            continue
        palavras.append(palavra)
        if len(palavras) == MAX_PALAVRAS:
            break
    texto = " ".join(palavras)[:MAX_CARACTERES].strip() or TITULO_VAZIO
    texto = texto[0].upper() + texto[1:]
    return Titulo(texto=texto, provisorio=True, origem="regra")


def validar(titulo: str) -> str | None:
    """Título do LLM normalizado, ou None se não serve (tamanho ou PII)."""
    texto = " ".join(titulo.strip().strip("\"'“”.").split())
    palavras = texto.split()
    if not (MIN_PALAVRAS <= len(palavras) <= MAX_PALAVRAS) or len(texto) > MAX_CARACTERES:
        return None
    if not _seguro(texto):
        return None
    return texto[0].upper() + texto[1:]


def deve_gerar(turno: int, *, manual: bool) -> bool:
    """Gera no 1º turno completo e reavalia no 3º; título manual nunca é tocado."""
    return not manual and turno in (1, 3)


async def gerar_titulo(
    gateway: LLMGateway | None,
    *,
    perguntas: Sequence[str],
    atual: Titulo | None,
    manual: bool = False,
    timeout_s: float = 3.0,
) -> Titulo | None:
    """Novo título, ou None para manter o atual. Nunca levanta erro do LLM.

    `perguntas` já chegam pseudonimizadas (o chat sanitiza antes de tudo).
    """
    if manual or not perguntas:
        return None
    provisorio = titulo_provisorio(perguntas[0])
    if gateway is None:
        return provisorio if atual is None else None
    try:
        gerado = await gateway.generate_structured(
            prompt=load_prompt(*PROMPT_TITULO),
            variables={
                "titulo_atual": atual.texto if atual else "(nenhum)",
                "perguntas": "\n".join(f"- {p}" for p in perguntas[-3:]),
            },
            schema=TituloGerado,
            tier="fast",
            max_output_tokens=40,
            timeout_s=timeout_s,
            reasoning_effort="none",
        )
    except LLMError as exc:
        log.warning("titulo_llm_indisponivel", error_type=type(exc).__name__)
        return provisorio if atual is None else None
    valor = gerado.value
    if atual is not None and not atual.provisorio and not valor.mudou_assunto:
        return None  # assunto igual: mantém o título do LLM já dado
    texto = validar(valor.titulo)
    if texto is None:
        log.info("titulo_llm_descartado")
        return provisorio if atual is None else None
    if atual is not None and texto == atual.texto and not atual.provisorio:
        return None
    return Titulo(texto=texto, provisorio=False, origem="llm")


class TituladorAgente:
    """Titulador que o chat (#59) injeta: provisório por regra e geração pelo LLM.

    Satisfaz o Protocol `Titulador` do ChatService: `provisorio(pergunta)` e
    `await gerar(perguntas, atual)`. Sem gateway (ou sem crédito), só a regra.
    """

    def __init__(self, gateway: LLMGateway | None, *, timeout_s: float = 3.0) -> None:
        self._gateway = gateway
        self._timeout_s = timeout_s

    def provisorio(self, pergunta: str) -> Titulo:
        return titulo_provisorio(pergunta)

    async def gerar(self, perguntas: Sequence[str], atual: Titulo | None) -> Titulo | None:
        """Chamar só quando a origem não for manual (quem guarda sabe)."""
        return await gerar_titulo(
            self._gateway, perguntas=perguntas, atual=atual, timeout_s=self._timeout_s
        )
