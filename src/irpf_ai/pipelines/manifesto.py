"""Manifesto da pasta de conhecimento (``KNOWLEDGE_DIR``): o que há, o que mudou, o que falta carregar.

A pasta é viva: o Cesar coloca nela novos materiais e transcrições de reunião. O manifesto
classifica cada arquivo só pelo nome e caminho (nunca abre transcrição nem credencial) e
pergunta ao grafo do ambiente quais ele já tem, pelo sha256: ``carregado@<versao>``,
``pendente``, ``ignorado`` ou, sem acesso ao grafo, ``desconhecido``. Fica em ``data/cache/``
(gitignored: nomes de arquivo podem ser sensíveis), um por ambiente.
"""

from __future__ import annotations

import re
import subprocess
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import structlog
from pydantic import BaseModel, Field

from irpf_ai.pipelines.carga import executar_no_railway
from irpf_ai.pipelines.comum import agora, sem_acento, sha256_bytes

log = structlog.get_logger(__name__)

Classificacao = Literal[
    "fonte_normativa",
    "caso_interno",
    "declaracao_anonimizada",
    "declaracao_nao_anonimizada",
    "transcricao_reuniao",
    "credencial",
    "recurso_de_pagina",
    "documento_projeto",
    "outro",
]

# Toda carga grava o sha256 do arquivo de origem: a do Grafo 1 em cada ``Dispositivo`` (e, a das
# leis, na ``Fonte``), e a das declarações no ``Documento``. Se este chegou antes pela ingestão, a
# versão está só nos vínculos da carga. Não conta o nó que saiu da carga e ficou sem dono; o que
# voltou a ela conta, mesmo com a marca antiga.
CONSULTA_CARGAS = """
MATCH (n:Fonte|Dispositivo|Documento)
WHERE coalesce(n.hash_origem, n.hash) IN $hashes
  AND (n.carga IS NOT NULL OR n.retirado_da_carga IS NULL)
UNWIND [n.versao_carga]
  + [(n:Documento)-[r {carga: 'declaracao'}]-() | r.versao_carga] AS versao
WITH n, versao WHERE versao IS NOT NULL
RETURN coalesce(n.hash_origem, n.hash) AS sha256, max(versao) AS versao
"""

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
    # A pasta que o navegador cria ao salvar uma página: imagens, estilos e scripts, com nomes
    # quaisquer. Um documento numa pasta com esse nome continua sendo o que é.
    (
        "recurso_de_pagina",
        re.compile(r"_(files|arquivos)/(?!.*\.(eml|msg|pdf|docx?|pptx?|xlsx?|csv)$)"),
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
    "recurso_de_pagina": "imagem, estilo ou script salvo junto com uma página: não é fonte",
    "documento_projeto": "documento do projeto (proposta, arquitetura, nota técnica): contexto",
    "outro": "não classificado: revisar e ajustar as regras do manifesto",
}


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
    carga: str | None = Field(default=None, description="a última em que o grafo tinha o arquivo")
    novidade: Literal["novo", "alterado", "sem_mudanca"] = "novo"


class Manifesto(BaseModel):
    ambiente: str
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


def cargas_do_grafo(hashes: list[str], ambiente: str) -> dict[str, str] | None:
    """A versão de carga de cada arquivo que o grafo do ambiente já tem (só leitura); ``None``,
    sem acesso a ele ou sem resposta válida. O log só leva o tipo do erro: a mensagem traz o fim
    da saída do processo remoto."""
    consulta = {"nome": "cargas", "cypher": CONSULTA_CARGAS, "params": {"hashes": hashes}}
    plano = {"ambiente": ambiente, "modo": "consulta", "consultas": [consulta]}
    try:
        linhas = executar_no_railway(plano, ambiente)["resultados"]["cargas"]
        return {x["sha256"]: x["versao"] for x in linhas}
    except (OSError, subprocess.SubprocessError, ValueError, LookupError, TypeError) as e:
        log.warning("manifesto_sem_grafo", ambiente=ambiente, erro=type(e).__name__)
        return None


def gerar_manifesto(
    raiz: Path,
    data_dir: Path,
    ambiente: str,
    consultar: Callable[[list[str], str], Mapping[str, str] | None] = cargas_do_grafo,
) -> Manifesto:
    anterior = carregar_manifesto(data_dir, ambiente)
    antes = {i.caminho: i for i in anterior.itens} if anterior else {}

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
        if rel in antes:
            igual = antes[rel].assinatura == item.assinatura
            item.novidade = "sem_mudanca" if igual else "alterado"
            item.carga = antes[rel].carga
        itens.append(item)

    carregaveis = [i for i in itens if i.classificacao in _CARREGAVEIS]
    cargas = consultar([i.sha256 for i in carregaveis if i.sha256], ambiente)
    for item in carregaveis:
        if cargas is None:
            item.status, item.motivo = "desconhecido", f"sem acesso ao grafo de {ambiente}"
        elif versao := cargas.get(item.sha256 or ""):
            item.status, item.carga = f"carregado@{versao}", versao
        else:
            item.status = "pendente"
            item.motivo = f"última carga: {item.carga}" if item.carga else None

    return Manifesto(
        ambiente=ambiente,
        gerado_em=agora(),
        raiz=str(raiz),
        itens=itens,
        removidos=sorted(set(antes) - {i.caminho for i in itens}),
    )


def _arquivo(data_dir: Path, ambiente: str) -> Path:
    return data_dir / "cache" / f"manifesto-{ambiente}.json"


def carregar_manifesto(data_dir: Path, ambiente: str) -> Manifesto | None:
    caminho = _arquivo(data_dir, ambiente)
    if not caminho.exists():
        return None
    return Manifesto.model_validate_json(caminho.read_text(encoding="utf-8"))


def salvar_manifesto(data_dir: Path, manifesto: Manifesto) -> Path:
    caminho = _arquivo(data_dir, manifesto.ambiente)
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
        f"Situação em {m.ambiente}: "
        + ", ".join(f"{k} {v}" for k, v in sorted(por_status.items())),
    ]
    novidades = [i for i in m.itens if i.novidade != "sem_mudanca"]
    if novidades or m.removidos:
        linhas.append("Novidades desde o manifesto anterior:")
        linhas += [
            f"  {i.novidade}: {i.caminho} [{i.classificacao}] -> {i.status}" for i in novidades
        ]
        linhas += [f"  removido: {c}" for c in m.removidos]
    for status, titulo in (
        ("pendente", "Pendentes de carga:"),
        ("desconhecido", "Não se sabe se já foram carregados:"),
    ):
        if do_status := [i for i in m.itens if i.status == status]:
            linhas.append(titulo)
            linhas += [
                f"  {i.caminho} [{i.classificacao}]" + (f" ({i.motivo})" if i.motivo else "")
                for i in do_status
            ]
    revisar = [i for i in m.itens if i.classificacao == "outro"]
    if revisar:
        linhas.append("Sem classificação (revisar regras):")
        linhas += [f"  {i.caminho}" for i in revisar]
    return "\n".join(linhas)
