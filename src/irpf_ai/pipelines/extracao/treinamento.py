"""Extração do "Treinamento DIRPF" do escritório (PDF de slides, CONFIDENCIAL).

Lido do caminho local (``KNOWLEDGE_DIR``); a saída vai só para ``data/raw`` (gitignored)
e depois para o Neo4j. Slides com pouco texto e imagem relevante (prints de tela)
passam pelo modelo de visão com prompt versionado.

Proteção determinística (#25), que não depende do prompt nem do modelo: CPF e CNPJ são
mascarados no texto nativo, no que vai ao prompt, na leitura devolvida e no cache (ao
gravar e ao reaproveitar). Slide de print com identificador no texto nativo não manda o
PNG (a imagem não tratada teria o mesmo dado) e fica para revisão humana. A leitura nunca
passa pelo cache Redis do gateway (``cache=False``).
"""

from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pdfplumber
import structlog
from pdfplumber.page import Page
from pydantic import BaseModel, ValidationError

from irpf_ai.core.security import CNPJ_MASK, CPF_MASK, mascarar_pii
from irpf_ai.llm import (
    ImageInput,
    LLMConfigError,
    LLMError,
    LLMGateway,
    LLMQuotaError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
    PromptRef,
)
from irpf_ai.pipelines.comum import Unidade, agora, sha256_bytes, sha256_texto

log = structlog.get_logger(__name__)

PROMPT_VISAO = ("extracao.leitura_slide", "v1")


@dataclass(frozen=True)
class ConfigTreinamento:
    fonte_id: str = "cp:manual-interno"
    id_prefixo: str = "cp:treinamento-dirpf-2026"
    padrao_arquivo: str = "conhecimento/Treinamento DIRPF 2026*.pdf"
    # Imagens menores que esta fração da página (logos, ícones) não contam.
    area_min_imagem: float = 0.05
    # Slide vai para visão se as imagens relevantes cobrem ao menos esta fração da página...
    limiar_area_imagem: float = 0.20
    # ...e o texto nativo tem menos que isto (prints carregam a informação na imagem).
    max_chars_para_visao: int = 800
    dpi: int = 110
    # Chamadas de visão em paralelo: o gateway tem retry, mas rajada de 30+ estoura o rate limit.
    max_visao_simultanea: int = 4
    # Falhas transitórias (rate limit além dos retries do gateway) têm uma segunda rodada,
    # sem paralelismo, depois desta pausa.
    espera_retentativa_s: float = 30.0


class LeituraSlide(BaseModel):
    """Saída estruturada do modelo de visão para um slide."""

    titulo: str
    texto_visivel: str
    descricao: str
    itens: list[str]


@dataclass
class Slide:
    numero: int
    texto: str
    area_imagem: float
    png: bytes | None = None


@dataclass
class RelatorioTreinamento:
    slides: int = 0
    via_visao: int = 0
    pendentes_visao: int = 0
    falhas_visao: list[int] = field(default_factory=list)
    leituras_em_cache: int = 0
    revisao_identificador: list[int] = field(default_factory=list)


def localizar_arquivo(knowledge_dir: Path, cfg: ConfigTreinamento) -> Path:
    achados = sorted(knowledge_dir.glob(cfg.padrao_arquivo))
    if not achados:
        raise FileNotFoundError(f"nenhum arquivo casa com {cfg.padrao_arquivo!r} em KNOWLEDGE_DIR")
    return achados[-1]


def precisa_visao(slide: Slide, cfg: ConfigTreinamento) -> bool:
    return (
        slide.area_imagem >= cfg.limiar_area_imagem and len(slide.texto) < cfg.max_chars_para_visao
    )


def _fracao_imagens(pagina: Page, cfg: ConfigTreinamento) -> float:
    """Fração da página coberta por imagens relevantes (recortadas à página; logos não contam)."""
    largura, altura = float(pagina.width), float(pagina.height)
    area_pagina = (largura * altura) or 1.0
    total = 0.0
    for img in pagina.images:
        x0, x1 = max(float(img["x0"]), 0.0), min(float(img["x1"]), largura)
        topo, base = max(float(img["top"]), 0.0), min(float(img["bottom"]), altura)
        fracao = max(x1 - x0, 0.0) * max(base - topo, 0.0) / area_pagina
        if fracao >= cfg.area_min_imagem:
            total += fracao
    return min(total, 1.0)


def _png(pagina: Page, dpi: int) -> bytes:
    # pdfplumber renderiza com pypdfium2 (Apache/BSD); sem PyMuPDF (AGPL), decisão do Maestro no #23.
    buffer = io.BytesIO()
    pagina.to_image(resolution=dpi).original.save(buffer, format="PNG")
    return buffer.getvalue()


def ler_slides(pdf: bytes, cfg: ConfigTreinamento) -> list[Slide]:
    slides: list[Slide] = []
    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        for indice, pagina in enumerate(doc.pages):
            texto = pagina.extract_text() or ""
            linhas = [ln.strip() for ln in texto.splitlines() if ln.strip()]
            slide = Slide(
                numero=indice + 1,
                texto="\n".join(linhas),
                area_imagem=_fracao_imagens(pagina, cfg),
            )
            if precisa_visao(slide, cfg):
                slide.png = _png(pagina, cfg.dpi)
            slides.append(slide)
    return slides


# Só estes se repetem na segunda rodada; estes abortam o lote inteiro.
_TRANSITORIOS = (LLMTimeoutError, LLMRateLimitError, LLMUnavailableError)
_ABORTAM = (LLMConfigError, LLMQuotaError)


def _mascaras(texto: str) -> int:
    return texto.count(CPF_MASK) + texto.count(CNPJ_MASK)


def _tem_identificador(texto: str) -> bool:
    """CPF ou CNPJ no texto (o mascaramento do #25 acrescentou alguma máscara)."""
    return _mascaras(mascarar_pii(texto)) > _mascaras(texto)


def _mascarar_leitura(leitura: LeituraSlide) -> LeituraSlide:
    return LeituraSlide(
        titulo=mascarar_pii(leitura.titulo),
        texto_visivel=mascarar_pii(leitura.texto_visivel),
        descricao=mascarar_pii(leitura.descricao),
        itens=[mascarar_pii(i) for i in leitura.itens],
    )


def _texto_com_visao(nativo: str, leitura: LeituraSlide) -> str:
    partes = [nativo, "[Leitura da imagem do slide]", leitura.descricao]
    # O modelo costuma transcrever também o texto nativo do slide: não repete o que já está.
    nativas = {ln.strip() for ln in nativo.splitlines() if ln.strip()}
    visivel = "\n".join(
        ln for ln in leitura.texto_visivel.splitlines() if ln.strip() not in nativas
    ).strip()
    if visivel:
        partes.append(visivel)
    partes.extend(f"- {i}" for i in leitura.itens)
    return "\n".join(p for p in partes if p).strip()


class _LeituraEmCache(BaseModel):
    modelo: str
    leitura: LeituraSlide


@dataclass(frozen=True)
class CacheLeituras:
    """Leituras de visão já pagas, em ``data/cache/visao`` (gitignored; o conteúdo é confidencial).

    Chave: hash do PNG + id, versão e hash do prompt. O modelo fica gravado junto: com
    ``modelo`` informado e diferente, a leitura é refeita; sem ``modelo`` (``--sem-visao``),
    qualquer leitura serve. Reexecutar não paga de novo, e uma falha não apaga leitura boa.
    Grava e devolve sempre a leitura mascarada.
    """

    pasta: Path

    @staticmethod
    def chave(png: bytes, prompt: PromptRef) -> str:
        return sha256_texto(
            f"{sha256_bytes(png)}|{prompt.id}|{prompt.version}|{prompt.content_hash}"
        )

    def ler(self, chave: str, modelo: str) -> LeituraSlide | None:
        arquivo = self.pasta / f"{chave}.json"
        if not arquivo.is_file():
            return None
        try:
            registro = _LeituraEmCache.model_validate_json(arquivo.read_bytes())
        except (ValidationError, ValueError, OSError):
            # Registro incompatível ou corrompido: vira miss. O erro do Pydantic traria o
            # conteúdo (input_value), então não é registrado nem encadeado.
            log.warning("extracao.cache_visao_invalido", chave=chave[:12])
            return None
        if modelo and registro.modelo != modelo:
            return None
        return _mascarar_leitura(registro.leitura)

    def gravar(self, chave: str, modelo: str, leitura: LeituraSlide) -> None:
        self.pasta.mkdir(parents=True, exist_ok=True)
        tmp = self.pasta / f"{chave}.json.tmp"
        registro = _LeituraEmCache(modelo=modelo, leitura=_mascarar_leitura(leitura))
        tmp.write_text(registro.model_dump_json(), "utf-8")
        tmp.replace(self.pasta / f"{chave}.json")


class _InterrompidoError(Exception):
    """O lote parou (cota ou configuração) antes de este slide começar."""


async def _ler_com_visao(
    gateway: LLMGateway,
    prompt: PromptRef,
    slide: Slide,
    limite: asyncio.Semaphore,
    parar: asyncio.Event,
) -> LeituraSlide:
    if slide.png is None:
        raise ValueError(f"slide {slide.numero} sem imagem renderizada")
    async with limite:
        if parar.is_set():
            raise _InterrompidoError
        try:
            resultado = await gateway.vision(
                prompt=prompt,
                variables={"numero_slide": slide.numero, "texto_slide": mascarar_pii(slide.texto)},
                # "high": prints de tela têm campos e códigos em letra pequena.
                images=[ImageInput(data=slide.png, mime="image/png", detail="high")],
                schema=LeituraSlide,
                cache=False,  # a leitura é confidencial: nunca no Redis do gateway
            )
        except _ABORTAM:
            parar.set()
            raise
    return _mascarar_leitura(resultado.value)


class CotaEsgotadaError(LLMQuotaError):
    """Conta sem crédito: o lote parou. ``pendentes`` = prints ainda sem leitura persistida
    (descontados os do cache e os lidos antes de a cota acabar, que ficam no cache)."""

    def __init__(self, pendentes: int) -> None:
        super().__init__(f"conta sem crédito; {pendentes} slide(s) de print pendente(s)")
        self.pendentes = pendentes


class _AbortoLoteError(Exception):
    """Cota ou configuração pararam a rodada; leva as leituras já pagas para o cache."""

    def __init__(self, erro: LLMError, lidas: dict[int, LeituraSlide]) -> None:
        super().__init__(type(erro).__name__)
        self.erro = erro
        self.lidas = lidas


async def _rodada(
    gateway: LLMGateway, prompt: PromptRef, slides: list[Slide], simultaneas: int
) -> tuple[dict[int, LeituraSlide], set[int], dict[int, LLMError]]:
    """Lê os slides. Devolve (lidas, falhas transitórias, falhas definitivas).

    Cota esgotada ou configuração ausente param o lote (os slides na fila nem começam) e
    sobem; exceção que não é do gateway sobe também.
    """
    limite = asyncio.Semaphore(simultaneas)
    parar = asyncio.Event()
    resultados = await asyncio.gather(
        *(_ler_com_visao(gateway, prompt, s, limite, parar) for s in slides),
        return_exceptions=True,
    )
    for r in resultados:
        if isinstance(r, BaseException) and not isinstance(r, LLMError | _InterrompidoError):
            raise r
    lidas: dict[int, LeituraSlide] = {}
    transitorias: set[int] = set()
    definitivas: dict[int, LLMError] = {}
    for s, r in zip(slides, resultados, strict=True):
        if isinstance(r, LeituraSlide):
            lidas[s.numero] = r
        elif isinstance(r, _TRANSITORIOS):
            transitorias.add(s.numero)
        elif isinstance(r, LLMError) and not isinstance(r, _ABORTAM):
            definitivas[s.numero] = r
    abortar = next((r for r in resultados if isinstance(r, _ABORTAM)), None)
    if abortar is not None:
        raise _AbortoLoteError(abortar, lidas)
    return lidas, transitorias, definitivas


async def extrair_treinamento(
    arquivo: Path,
    cfg: ConfigTreinamento,
    *,
    gateway: LLMGateway | None = None,
    prompt: PromptRef | None = None,
    cache: CacheLeituras | None = None,
    modelo: str = "",
    capturado_em: datetime | None = None,
) -> tuple[list[Unidade], RelatorioTreinamento]:
    """Uma unidade por slide. Slide de print sem leitura (nem no ``cache``) fica ``pendente_visao``.

    Falha transitória (timeout, rate limit, indisponibilidade depois dos retries do
    gateway) ganha uma segunda rodada após ``espera_retentativa_s``; definitiva (requisição
    inválida, recusa, schema) não se repete. Se persistir, o slide fica pendente.
    ``LLMConfigError`` e ``LLMQuotaError`` abortam o lote: não são transitórias, e marcar
    tudo como pendente esconderia o problema. Exceção fora do gateway sobe.
    """
    if gateway is not None and prompt is None:
        raise ValueError("gateway de visão sem prompt")
    pdf = await asyncio.to_thread(arquivo.read_bytes)
    hash_origem = sha256_bytes(pdf)
    momento = capturado_em or agora()
    slides = ler_slides(pdf, cfg)
    rel = RelatorioTreinamento(slides=len(slides))

    revisao = {s.numero for s in slides if s.png is not None and _tem_identificador(s.texto)}
    rel.revisao_identificador = sorted(revisao)
    alvo = [s for s in slides if s.png is not None and s.numero not in revisao]
    leituras: dict[int, LeituraSlide] = {}
    chaves: dict[int, str] = {}
    if prompt is not None:
        for s in alvo:
            if s.png is None:
                continue
            chaves[s.numero] = CacheLeituras.chave(s.png, prompt)
            lida = cache.ler(chaves[s.numero], modelo) if cache else None
            if lida is not None:
                leituras[s.numero] = lida
                rel.leituras_em_cache += 1
    faltam = [s for s in alvo if s.numero not in leituras]
    falhas: dict[int, LLMError] = {}
    lidas: dict[int, LeituraSlide] = {}

    def persistir(novas: dict[int, LeituraSlide]) -> None:
        for numero, nova in novas.items():
            leituras[numero] = nova
            if cache is not None:
                cache.gravar(chaves[numero], modelo, nova)

    if gateway is not None and prompt is not None and faltam:
        try:
            lidas, transitorias, falhas = await _rodada(
                gateway, prompt, faltam, cfg.max_visao_simultanea
            )
            if transitorias:
                log.warning("extracao.visao_retentativa", slides=len(transitorias))
                await asyncio.sleep(cfg.espera_retentativa_s)
                segunda = [s for s in faltam if s.numero in transitorias]
                novas, ainda, definitivas = await _rodada(gateway, prompt, segunda, 1)
                lidas.update(novas)
                falhas.update(definitivas)
                falhas.update({n: LLMTimeoutError("transitória persistente") for n in ainda})
        except _AbortoLoteError as aborto:
            # O que já foi pago vai para o cache (não é saída parcial: o JSONL não é gravado).
            persistir({**lidas, **aborto.lidas})
            if isinstance(aborto.erro, LLMQuotaError):
                pendentes = sum(1 for s in alvo if s.numero not in leituras)
                log.warning("extracao.cota_esgotada", pendentes=pendentes)
                raise CotaEsgotadaError(pendentes) from None
            raise aborto.erro from None
        persistir(lidas)
        for numero in sorted(falhas):
            rel.falhas_visao.append(numero)
            log.warning("extracao.visao_falhou", slide=numero, erro=type(falhas[numero]).__name__)

    unidades: list[Unidade] = []
    for s in slides:
        nativo = mascarar_pii(s.texto)
        leitura = leituras.get(s.numero)
        texto = _texto_com_visao(nativo, leitura) if leitura else nativo
        pendente = s.png is not None and leitura is None
        rel.via_visao += leitura is not None
        rel.pendentes_visao += pendente
        if not texto and not pendente:
            continue  # página vazia de verdade; a pendente fica, mesmo sem texto
        motivo = None
        if pendente:
            motivo = (
                "identificador_no_slide"
                if s.numero in revisao
                else "falha_visao"
                if s.numero in falhas
                else "sem_visao"
            )
        primeira = nativo.splitlines()[0] if nativo else ""
        unidades.append(
            Unidade(
                id=f"{cfg.id_prefixo}:s{s.numero:02d}",
                fonte_id=cfg.fonte_id,
                tipo="slide",
                titulo=(leitura.titulo if leitura else primeira) or f"Slide {s.numero}",
                texto=texto,
                hierarquia=[],
                pagina=s.numero,
                slide=s.numero,
                capturado_em=momento,
                hash_origem=hash_origem,
                metodo="pdf_texto+visao" if leitura else "pdf_texto",
                pendente_visao=pendente,
                motivo_pendencia=motivo,
            )
        )
    return unidades, rel
