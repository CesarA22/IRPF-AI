"""Manifesto da pasta de conhecimento (``KNOWLEDGE_DIR``): o que há, o que mudou, o que falta carregar.

A pasta é viva: o Cesar coloca nela novos materiais e transcrições de reunião. O manifesto
classifica cada arquivo só pelo nome e caminho (nunca abre transcrição nem credencial) e
cruza com o registro de cargas para dizer o que está ``pendente``, ``carregado@<versao>``
ou ``ignorado``. Fica em ``data/cache/`` (gitignored): nomes de arquivo podem ser sensíveis.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from irpf_ai.pipelines.comum import agora, escrever_jsonl, ler_jsonl, sem_acento, sha256_bytes

Classificacao = Literal[
    "fonte_normativa",
    "caso_interno",
    "declaracao_anonimizada",
    "declaracao_nao_anonimizada",
    "transcricao_reuniao",
    "credencial",
    "documento_projeto",
    "outro",
]

ARQUIVO_MANIFESTO = Path("cache/manifesto.json")
ARQUIVO_CARGAS = Path("cache/cargas.jsonl")

# Ordem importa: a primeira regra que casa vence. Padrões sobre caminho relativo, sem acento e
# em minúsculas. O que nunca pode ser lido vem primeiro (credencial, transcrição, declaração
# real): na dúvida, o arquivo cai numa classe ignorada, nunca numa carregável.
_REGRAS: list[tuple[Classificacao, re.Pattern[str]]] = [
    (
        "credencial",
        re.compile(
            r"(^|/)\.env|\.(pem|key|p12|pfx|ppk|kdbx|jks)$|(^|/)id_(rsa|dsa|ecdsa|ed25519)\b"
            r"|credencia|credential|senha|password|passwd|secret|token|api[-_ ]?key"
            r"|(^|/)neo4j-[0-9a-f]+-created-"
        ),
    ),
    ("transcricao_reuniao", re.compile(r"reuni(ao|oes)|meeting|transcri")),
    # Declaração só entra com indicação POSITIVA de anonimização. Negativa ou pendente
    # ("não anonimizadas", "a anonimizar", "anonimização pendente"), ou declaração sem
    # indicação nenhuma, é dado real de cliente: ignorada e nunca lida.
    (
        "declaracao_nao_anonimizada",
        re.compile(
            r"(nao|sem|pendente)[ _-]*(de[ _-]*)?anonimiz|anonimizar|anonimiz\w*[ _-]+pendente"
            r"|^(?!.*anonimizad).*declarac"
        ),
    ),
    ("declaracao_anonimizada", re.compile(r"anonimizad")),
    ("caso_interno", re.compile(r"\.(eml|msg)$|e-?mails?\b|(^|/)casos?([ _-]|/|$)")),
    (
        "fonte_normativa",
        re.compile(
            r"(^|/)(conhecimento|legislacao)/|treinamento|manual|roteiro|perguntas? e respostas|\blei\b"
        ),
    ),
    ("documento_projeto", re.compile(r"proposta|arquitetura|grafos_de_conhecimento|nota tecnica")),
]

_CARREGAVEIS: set[Classificacao] = {"fonte_normativa", "caso_interno", "declaracao_anonimizada"}
# Nunca abertos, nem para calcular hash: a mudança é detectada por tamanho e data.
_NAO_LER: set[Classificacao] = {"credencial", "transcricao_reuniao", "declaracao_nao_anonimizada"}
_MOTIVO_IGNORADO: dict[Classificacao, str] = {
    "credencial": "credencial: nunca é lida pelo pipeline",
    "transcricao_reuniao": "transcrição de reunião: contexto do projeto, não vai ao grafo",
    "declaracao_nao_anonimizada": (
        "declaração sem indicação de anonimização: dado real, nunca é lida nem carregada"
    ),
    "documento_projeto": "documento do projeto (proposta, arquitetura, nota técnica): contexto",
    "outro": "não classificado: revisar e ajustar as regras do manifesto",
}


class RegistroCarga(BaseModel):
    """Uma linha de ``cache/cargas.jsonl``, gravada pela etapa de carga para cada arquivo."""

    caminho: str
    sha256: str
    versao_carga: str
    carregado_em: datetime


class ItemManifesto(BaseModel):
    caminho: str
    tamanho: int
    modificado_em: datetime
    tipo: str
    classificacao: Classificacao
    sha256: str | None = Field(default=None, description="ausente no que não é lido")
    assinatura: str = Field(description="sha256 ou, se o arquivo não é lido, tamanho e mtime")
    status: str
    motivo: str | None = None
    novidade: Literal["novo", "alterado", "sem_mudanca"] = "novo"


class Manifesto(BaseModel):
    gerado_em: datetime
    raiz: str
    itens: list[ItemManifesto]
    removidos: list[str] = Field(default_factory=list)


def classificar(caminho_relativo: str) -> Classificacao:
    alvo = sem_acento(caminho_relativo.replace("\\", "/")).lower()
    for classe, padrao in _REGRAS:
        if padrao.search(alvo):
            return classe
    return "outro"


def _tipo(caminho: Path) -> str:
    sufixos = [s.lower().lstrip(".") for s in caminho.suffixes[-2:]]
    # "Treinamento.pptx.pdf" é um PDF exportado do PowerPoint: vale o último sufixo.
    return sufixos[-1] if sufixos else "sem_extensao"


def _arquivos(raiz: Path) -> list[Path]:
    return sorted(
        p
        for p in raiz.rglob("*")
        if p.is_file()
        and not any(parte.startswith(".") for parte in p.relative_to(raiz).parts)
        and not p.name.startswith("~$")
    )


def ler_cargas(data_dir: Path) -> dict[str, RegistroCarga]:
    """Última carga de cada hash."""
    caminho = data_dir / ARQUIVO_CARGAS
    if not caminho.exists():
        return {}
    cargas: dict[str, RegistroCarga] = {}
    for r in ler_jsonl(caminho, RegistroCarga):
        cargas[r.sha256] = r
    return cargas


def registrar_carga(data_dir: Path, registros: list[RegistroCarga]) -> None:
    """Acrescenta registros de carga (usado pela etapa ``carga``)."""
    caminho = data_dir / ARQUIVO_CARGAS
    anteriores = list(ler_jsonl(caminho, RegistroCarga)) if caminho.exists() else []
    escrever_jsonl(caminho, [*anteriores, *registros])


def gerar_manifesto(raiz: Path, data_dir: Path) -> Manifesto:
    anterior = carregar_manifesto(data_dir)
    assinaturas = {i.caminho: i.assinatura for i in anterior.itens} if anterior else {}
    cargas = ler_cargas(data_dir)
    carga_por_caminho = {
        r.caminho: r for r in sorted(cargas.values(), key=lambda r: r.carregado_em)
    }

    itens: list[ItemManifesto] = []
    for arquivo in _arquivos(raiz):
        rel = arquivo.relative_to(raiz).as_posix()
        info = arquivo.stat()
        classe = classificar(rel)
        sha = None if classe in _NAO_LER else sha256_bytes(arquivo.read_bytes())
        item = ItemManifesto(
            caminho=rel,
            tamanho=info.st_size,
            modificado_em=datetime.fromtimestamp(info.st_mtime, tz=UTC),
            tipo=_tipo(arquivo),
            classificacao=classe,
            sha256=sha,
            assinatura=sha or f"tamanho={info.st_size};mtime_ns={info.st_mtime_ns}",
            status="ignorado",
            motivo=_MOTIVO_IGNORADO.get(classe),
        )
        if rel in assinaturas:
            item.novidade = "sem_mudanca" if assinaturas[rel] == item.assinatura else "alterado"
        if classe in _CARREGAVEIS:
            item.motivo = None
            if sha is not None and sha in cargas:
                item.status = f"carregado@{cargas[sha].versao_carga}"
            else:
                item.status = "pendente"
                if rel in carga_por_caminho:
                    item.motivo = f"alterado desde a carga {carga_por_caminho[rel].versao_carga}"
        itens.append(item)

    atuais = {i.caminho for i in itens}
    removidos = sorted(set(assinaturas) - atuais)
    return Manifesto(gerado_em=agora(), raiz=str(raiz), itens=itens, removidos=removidos)


def carregar_manifesto(data_dir: Path) -> Manifesto | None:
    caminho = data_dir / ARQUIVO_MANIFESTO
    if not caminho.exists():
        return None
    return Manifesto.model_validate_json(caminho.read_text(encoding="utf-8"))


def salvar_manifesto(data_dir: Path, manifesto: Manifesto) -> Path:
    caminho = data_dir / ARQUIVO_MANIFESTO
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(".json.tmp")
    tmp.write_text(manifesto.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(caminho)
    return caminho


def resumo(m: Manifesto) -> str:
    """Texto curto para o Maestro: o que há de novo e o que falta carregar."""
    por_status = Counter(i.status.split("@")[0] for i in m.itens)
    linhas = [
        f"Manifesto da pasta de conhecimento: {len(m.itens)} arquivos ({m.gerado_em:%d/%m/%Y %H:%M} UTC)",
        "Situação: " + ", ".join(f"{k} {v}" for k, v in sorted(por_status.items())),
    ]
    novidades = [i for i in m.itens if i.novidade != "sem_mudanca"]
    if novidades or m.removidos:
        linhas.append("Novidades desde o manifesto anterior:")
        linhas += [
            f"  {i.novidade}: {i.caminho} [{i.classificacao}] -> {i.status}" for i in novidades
        ]
        linhas += [f"  removido: {c}" for c in m.removidos]
    pendentes = [i for i in m.itens if i.status == "pendente"]
    if pendentes:
        linhas.append("Pendentes de carga:")
        linhas += [
            f"  {i.caminho} [{i.classificacao}]" + (f" ({i.motivo})" if i.motivo else "")
            for i in pendentes
        ]
    revisar = [i for i in m.itens if i.classificacao == "outro"]
    if revisar:
        linhas.append("Sem classificação (revisar regras):")
        linhas += [f"  {i.caminho}" for i in revisar]
    return "\n".join(linhas)
