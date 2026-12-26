"""Título automático da conversa pelo assunto (#60).

O título é montado (ou aceito) por LISTA PERMITIDA: só palavras do léxico de assunto do IRPF
(`titulo_lexico.yaml`), conectivos e códigos permitidos (dossiê CT-001, verificação V04,
tipos TI-/TD-, ano). Nome de pessoa, telefone, e-mail e número de documento não têm formato
fixo para um filtro reconhecer; com a lista permitida eles ficam de fora por construção. O
texto completo ainda passa por uma checagem conservadora antes de sair.

- `titulo_provisorio`: regra determinística, sem LLM. Termos de assunto da 1ª pergunta, até 6;
  sem nenhum, "Nova conversa". Marcado como provisório.
- `gerar_titulo`: modelo rápido via gateway, prompt versionado e `reasoning_effort="none"`.
  Título fora da lista permitida é descartado. No 3º turno, só troca se o assunto mudou.
  Erro do LLM (inclusive `LLMQuotaError`) nunca sobe: cai no provisório ou mantém o atual.
- Título manual (renomeado pelo usuário) nunca é sobrescrito: `gerar_titulo` devolve None.

Quem guarda o título e emite o evento SSE `title` é o chat (#59); aqui só se decide o texto.
"""

import re
import unicodedata
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from irpf_ai.core.logging import get_logger
from irpf_ai.core.security import parece_documento, pseudonimizar_texto
from irpf_ai.llm import LLMError, LLMGateway, load_prompt
from irpf_ai.llm.disjuntor import Disjuntor

log = get_logger("irpf_ai.agents.titulo")

PROMPT_TITULO = ("agente.titulo", "v2")
MIN_PALAVRAS, MAX_PALAVRAS, MAX_CARACTERES = 3, 6, 60
TITULO_VAZIO = "Nova conversa"

LEXICO = Path(__file__).with_name("titulo_lexico.yaml")

# Códigos que podem aparecer: dossiê, verificação, tipo de item/documento e ano.
_CODIGO = re.compile(
    r"(?:SINT-)?CT-\d{3}|V\d{2}|T[ID]-[A-Z]+(?:-[A-Z]+)*"
    r"|(?:19|20)\d{2}[-/](?:19|20)\d{2}|(?:19|20)\d{2}"
)
_NUMERO_PEQUENO = re.compile(r"[1-9]")  # "Top 3 ..." no título do LLM (no máximo um)
# "2025/2026" (exercício/ano-calendário) é um token só; o resto quebra na barra.
_TOKEN = re.compile(r"(?:19|20)\d{2}/(?:19|20)\d{2}|[\w@.+-]+", re.UNICODE)
_PONTUACAO_DE_BORDA = ".,;:!?()[]{}\"'\u201c\u201d\u2018\u2019\u00ab\u00bb"
# Aspas não entram no título (nem aos pares, nem soltas): saem de qualquer posição.
_SEM_ASPAS = str.maketrans("", "", "\"'\u201c\u201d\u2018\u2019\u00ab\u00bb")
# Redigidos ANTES de qualquer extração ou chamada (a pergunta chega só com o CPF pseudonimizado).
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_TELEFONE = re.compile(r"(?:\+?55\s*)?\(?\b\d{2}\)?\s*9?\d{4}[-.\s]?\d{4}\b")
# Telefone local, sem DDD: dois blocos de 4 dígitos (o 1º pode ter o 9 do celular) colados ou
# separados por espaço, ponto ou hífen. "2020 2025" é telefone, não dois anos. Fica de fora só a
# faixa de anos consecutivos com hífen ("2024-2025"); "2025/2026" nem casa (barra).
_TELEFONE_LOCAL = re.compile(r"(?<![\d/-])(9?\d{4})([\s.-]*)(\d{4})(?![\d/-])")
# Pista de contato na pergunta: aí QUALQUER sequência com 8+ dígitos é telefone (inclusive a
# que pareceria faixa de anos, "Ligue para 2024-2025").
_PISTA_DE_CONTATO = re.compile(
    r"\b(?:lig\w*|telefon\w*|tel|fone|celular|cel|whats\w*|zap|contat\w*|ramal|n[uú]mero)\b",
    re.IGNORECASE,
)
_DIGITOS_DE_CONTATO = re.compile(r"\+?\(?\d[\d\s().-]{6,}\d")
_PSEUDONIMO = re.compile(r"<cpf:[0-9a-f]+>|PessoaFisica:[0-9a-f]+", re.IGNORECASE)
_CONTATO = re.compile(r"@|https?:|www\.|\.(?:com|br|net|org|invalid)\b", re.IGNORECASE)
_CHAVE_DETECCAO = SecretStr("deteccao-de-cpf-no-titulo-descartada")


@cache
def _lexico() -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """(assunto, conectivos, siglas), sem acento e em minúsculas."""
    dados = yaml.safe_load(LEXICO.read_text(encoding="utf-8"))
    return (
        frozenset(dados["assunto"].split()),
        frozenset(dados["conectivos"].split()),
        frozenset(dados["siglas"].split()),
    )


class Titulo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    texto: str = Field(min_length=1, max_length=MAX_CARACTERES)
    provisorio: bool
    origem: Literal["regra", "llm"]


class TituloGerado(BaseModel):
    """Saída do LLM. Sem `default` e sem limite de tamanho em texto (o modo estrito de
    structured outputs pode recusar); o tamanho é conferido em `validar`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    titulo: str
    mudou_assunto: bool


def _sem_acento(palavra: str) -> str:
    return unicodedata.normalize("NFKD", palavra).encode("ascii", "ignore").decode().lower()


def _codigo(token: str) -> str | None:
    """O código normalizado (maiúsculas), se o token for um código permitido."""
    maiusculo = token.upper()
    return maiusculo if _CODIGO.fullmatch(maiusculo) else None


def _texto_seguro(texto: str) -> bool:
    """Checagem conservadora do título pronto: sem contato, pseudônimo, CPF ou documento.

    Fora dos códigos permitidos, aceita no máximo um dígito (o "3" de "Top 3"): fragmentos de
    telefone ou de CNPJ separado por espaços não passam nem somados.
    """
    if _CONTATO.search(texto) or _PSEUDONIMO.search(texto) or parece_documento(texto):
        return False
    if _sem_telefone_local(texto) != texto:  # "2020 2025" passaria como dois anos
        return False
    if pseudonimizar_texto(texto, _CHAVE_DETECCAO).count("<cpf:") > 0:
        return False
    sem_codigos = _CODIGO.sub(" ", texto.upper())
    return sum(ch.isdigit() for ch in sem_codigos) <= 1


def _primeira_maiuscula(texto: str) -> str:
    return texto[0].upper() + texto[1:]


def _na_caixa(token: str) -> str:
    """Caixa de frase uniforme (contrato com o Vitral): códigos e siglas em maiúsculas, o resto
    em minúsculas. A primeira letra do título sobe depois, em `_primeira_maiuscula`."""
    if codigo := _codigo(token):
        return codigo
    return token.upper() if _sem_acento(token) in _lexico()[2] else token.lower()


def _ate_o_limite(palavras: Sequence[str]) -> str:
    """Junta as palavras até `MAX_CARACTERES`, sem cortar palavra no meio."""
    texto = ""
    for palavra in palavras:
        candidato = f"{texto} {palavra}" if texto else palavra
        if len(candidato) > MAX_CARACTERES:
            break
        texto = candidato
    return texto


def _faixa_de_anos(m: re.Match[str]) -> bool:
    inicio, separador, fim = m.groups()
    return (
        separador == "-"
        and len(inicio) == 4
        and inicio[:2] in ("19", "20")
        and int(fim) == int(inicio) + 1
    )


def _sem_telefone_local(texto: str) -> str:
    return _TELEFONE_LOCAL.sub(lambda m: m.group(0) if _faixa_de_anos(m) else " ", texto)


def _sem_digitos_de_contato(texto: str) -> str:
    return _DIGITOS_DE_CONTATO.sub(
        lambda m: " " if sum(ch.isdigit() for ch in m.group(0)) >= 8 else m.group(0), texto
    )


def redigir(pergunta: str) -> str:
    """Tira pseudônimo, e-mail e telefone da pergunta (antes de extrair termos ou chamar o LLM).

    Com pista de contato ("ligue", "telefone", "whatsapp"...), a indicação de contato prevalece:
    toda sequência com 8 dígitos ou mais sai, mesmo que pareça faixa de anos.
    """
    sem_contato = _TELEFONE.sub(" ", _EMAIL.sub(" ", _PSEUDONIMO.sub(" ", pergunta)))
    if _PISTA_DE_CONTATO.search(sem_contato):
        sem_contato = _sem_digitos_de_contato(sem_contato)
    return _sem_telefone_local(sem_contato)


def termos_de_assunto(pergunta: str, *, limite: int | None = None) -> list[str]:
    """Só os termos do léxico de assunto e os códigos permitidos da pergunta, em ordem, sem
    repetir. É a ÚNICA coisa da pergunta que sai deste módulo (para o título e para o LLM)."""
    assunto = _lexico()[0]
    termos: list[str] = []
    for bruto in _TOKEN.findall(redigir(pergunta)):
        token = bruto.strip(_PONTUACAO_DE_BORDA + "-")
        if not (_codigo(token) or _sem_acento(token) in assunto):
            continue
        termo = _na_caixa(token)
        if termo.lower() in (t.lower() for t in termos):
            continue
        termos.append(termo)
        if limite is not None and len(termos) == limite:
            break
    return termos


def _e_ano(termo: str) -> bool:
    return bool(re.fullmatch(r"(?:19|20)\d{2}", termo))


def _com_separador_entre_anos(termos: Sequence[str]) -> list[str]:
    """Anos vizinhos ganham um " e " ("IRPF 2024 e 2025"): juntos, "2024 2025" teria cara de
    telefone e o título seria descartado pela checagem final."""
    saida: list[str] = []
    for termo in termos:
        if saida and _e_ano(termo) and _e_ano(saida[-1]):
            saida.append("e")
        saida.append(termo)
    return saida


def titulo_provisorio(pergunta: str) -> Titulo:
    """Termos de assunto e códigos da pergunta (já pseudonimizada), até 6; senão genérico."""
    termos = _com_separador_entre_anos(termos_de_assunto(pergunta, limite=MAX_PALAVRAS))
    texto = _ate_o_limite(termos[:MAX_PALAVRAS])
    if not texto or not _texto_seguro(texto):
        texto = TITULO_VAZIO
    return Titulo(texto=_primeira_maiuscula(texto), provisorio=True, origem="regra")


def validar(titulo: str) -> str | None:
    """Título do LLM normalizado, ou None se não serve.

    Cada palavra tem de ser do léxico de assunto, conectivo, código permitido ou um único
    número pequeno; 3 a 6 palavras; texto completo seguro. Depois de validado e formatado, é
    cortado por palavra inteira em `MAX_CARACTERES` (sem terminar em conectivo nem pontuação);
    o que sobra precisa ter ao menos 3 palavras e um termo de assunto.
    """
    assunto, conectivos, _ = _lexico()
    texto = " ".join(titulo.translate(_SEM_ASPAS).strip().strip(_PONTUACAO_DE_BORDA).split())
    palavras = texto.split()
    if not (MIN_PALAVRAS <= len(palavras) <= MAX_PALAVRAS):
        return None
    numeros = 0
    for palavra in palavras:
        token = palavra.strip(_PONTUACAO_DE_BORDA)
        normal = _sem_acento(token)
        if normal in assunto or normal in conectivos or _codigo(token):
            continue
        if _NUMERO_PEQUENO.fullmatch(token) and numeros == 0:
            numeros += 1
            continue
        return None
    if not _texto_seguro(texto):
        return None
    cortado = _ate_o_limite([_recaixa(p) for p in palavras]).split()
    while cortado and _sem_acento(cortado[-1].strip(_PONTUACAO_DE_BORDA)) in conectivos:
        cortado.pop()  # "Documentos necessários para" não é título
    de_assunto = sum(_sem_acento(p.strip(_PONTUACAO_DE_BORDA)) in assunto for p in cortado)
    if len(cortado) < MIN_PALAVRAS or de_assunto == 0:
        return None
    return _primeira_maiuscula(" ".join(cortado).rstrip(",;:"))


def _recaixa(palavra: str) -> str:
    """Caixa de frase no miolo da palavra, mantendo a pontuação de borda (ex.: vírgula)."""
    miolo = palavra.strip(_PONTUACAO_DE_BORDA)
    if not miolo:
        return palavra
    inicio = palavra.index(miolo)
    return palavra[:inicio] + _na_caixa(miolo) + palavra[inicio + len(miolo) :]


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

    `perguntas` já chegam com o CPF pseudonimizado (o chat sanitiza antes de tudo). Ao modelo
    vão só os termos de assunto e os códigos permitidos de cada uma, nunca a pergunta.
    """
    titulo, _, _ = await _gerar(
        gateway, perguntas=perguntas, atual=atual, manual=manual, timeout_s=timeout_s
    )
    return titulo


async def _gerar(
    gateway: LLMGateway | None,
    *,
    perguntas: Sequence[str],
    atual: Titulo | None,
    manual: bool,
    timeout_s: float,
) -> tuple[Titulo | None, type[LLMError] | None, bool]:
    """(título ou None, erro do LLM, se o LLM foi chamado): o desfecho vai para o disjuntor."""
    if manual or not perguntas:
        return None, None, False
    provisorio = titulo_provisorio(perguntas[0])
    # As 3 perguntas mais recentes QUE TÊM termos de assunto (continuações como "e daí?" não
    # apagam o assunto da conversa). Termos separados por vírgula: anos vizinhos não formam
    # algo com cara de telefone.
    linhas = [", ".join(t) for t in map(termos_de_assunto, perguntas) if t][-3:]
    if gateway is None or not linhas:  # sem assunto reconhecível, nem chama o modelo
        return (provisorio if atual is None else None), None, False
    try:
        gerado = await gateway.generate_structured(
            prompt=load_prompt(*PROMPT_TITULO),
            variables={
                "titulo_atual": atual.texto if atual else "(nenhum)",
                "termos": "\n".join(f"- {linha}" for linha in linhas),
            },
            schema=TituloGerado,
            tier="fast",
            max_output_tokens=40,
            timeout_s=timeout_s,
            reasoning_effort="none",
        )
    except LLMError as exc:
        log.warning("titulo_llm_indisponivel", error_type=type(exc).__name__)
        return (provisorio if atual is None else None), type(exc), True
    # Acerto de cache do gateway não falou com o provedor: não serve de sonda nem de sucesso
    # para o disjuntor.
    chamou = not gerado.usage.cached and gerado.usage.attempts > 0
    valor = gerado.value
    if atual is not None and not atual.provisorio and not valor.mudou_assunto:
        return None, None, chamou  # assunto igual: mantém o título do LLM já dado
    texto = validar(valor.titulo)
    if texto is None:
        log.info("titulo_llm_descartado")
        return (provisorio if atual is None else None), None, chamou
    if atual is not None and texto == atual.texto and not atual.provisorio:
        return None, None, chamou
    return Titulo(texto=texto, provisorio=False, origem="llm"), None, chamou


class TituladorAgente:
    """Titulador que o chat (#59) injeta: provisório por regra e geração pelo LLM.

    Satisfaz o Protocol `Titulador` do ChatService: `provisorio(pergunta)` e
    `await gerar(perguntas, atual)`. Sem gateway (TITULO_LLM=off, sem OpenAI), só a regra.

    Com `disjuntor` (o MESMO da explicação, #100): aberto, nenhuma chamada ao provedor, e o
    título fica provisório; o chat volta a pedir enquanto ele for provisório, e o definitivo
    sai quando o disjuntor fecha. O desfecho de cada chamada (cota, falha, sucesso) o alimenta.
    """

    def __init__(
        self,
        gateway: LLMGateway | None,
        *,
        timeout_s: float = 3.0,
        disjuntor: Disjuntor | None = None,
    ) -> None:
        self._gateway = gateway
        self._timeout_s = timeout_s
        self._disjuntor = disjuntor

    def provisorio(self, pergunta: str) -> Titulo:
        return titulo_provisorio(pergunta)

    async def gerar(self, perguntas: Sequence[str], atual: Titulo | None) -> Titulo | None:
        """Chamar só quando a origem não for manual (quem guarda sabe)."""
        bilhete = None
        gateway = self._gateway
        if gateway is not None and self._disjuntor is not None:
            bilhete = self._disjuntor.permitir()
            if bilhete is None:
                gateway = None  # disjuntor aberto: só a regra, sem chamar o provedor
        titulo, erro, chamou = None, None, False
        try:
            titulo, erro, chamou = await _gerar(
                gateway, perguntas=perguntas, atual=atual, manual=False, timeout_s=self._timeout_s
            )
        finally:
            if bilhete is not None and self._disjuntor is not None:
                self._disjuntor.concluir(bilhete, chamou=chamou, erro=erro)
        return titulo
