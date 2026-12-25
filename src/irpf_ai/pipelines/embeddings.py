"""Embeddings do Grafo 1 (#10 parte 2) nos índices vetoriais da migração do Forja.

Alvos: ``Trecho`` (``texto``), ``TipoDocumento`` e ``TipoItem`` (``nome. descricao``), nos
índices ``trecho_embedding``, ``tipo_documento_embedding`` e ``tipo_item_embedding``
(``OPENAI_EMBEDDING_DIMENSIONS``, cosseno). Modelo só pela variável ``OPENAI_EMBEDDING_MODEL``.

- **PII:** o texto é pseudonimizado (``pseudonimizar_texto``) ANTES de ir ao provedor e a etapa
  aborta se sobrar CPF em claro (``resta_cpf_em_claro``). O hash e o vetor são do texto
  pseudonimizado: é ele que vai à OpenAI.
- **Idempotência:** ``embedding_hash`` = sha256 de modelo, dimensões e texto enviado. Hash
  igual e vetor gravado: o nó não vai ao gateway. Texto mudou (ou modelo, ou dimensão): vetor
  novo. Trocar de modelo revetoriza tudo.
- **Dimensão:** tudo é vetorizado ANTES do primeiro lote de gravação; o gateway aborta se a
  dimensão vier diferente, e esta etapa confere de novo: nada parcial é gravado.
- **Gravação:** ``db.create.setNodeVectorProperty`` em lotes, por chave estável (``id`` ou
  ``codigo``), com guarda de existência; não toca ``versao_carga`` nem ``carga`` dos nós (são
  de outra carga). Controle ``embeddings`` com a versão do conjunto.
- **Rota vetorial:** ``db.index.vector.queryNodes`` com o vetor de uma pergunta de teste; o
  relatório traz ids, fonte e score, nunca o texto (o do Treinamento é confidencial).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from irpf_ai.core.security import resta_cpf_em_claro
from irpf_ai.llm.errors import LLMEmbeddingDimensionError
from irpf_ai.llm.gateway import LLMGateway
from irpf_ai.pipelines.carga import Comando, plano

CONTROLE = "embeddings"
LOTE = 200  # nós por plano de gravação (cada vetor tem OPENAI_EMBEDDING_DIMENSIONS floats)
PERGUNTA_PADRAO = "Como declarar o saldo da conta poupança na declaração?"


@dataclass(frozen=True)
class Alvo:
    label: str
    chave: str
    texto: str  # expressão Cypher sobre ``n``
    indice: str


_NOME_DESCRICAO = "coalesce(n.nome, '') + '. ' + coalesce(n.descricao, '')"
ALVOS: tuple[Alvo, ...] = (
    Alvo("Trecho", "id", "n.texto", "trecho_embedding"),
    Alvo("TipoDocumento", "codigo", _NOME_DESCRICAO, "tipo_documento_embedding"),
    Alvo("TipoItem", "codigo", _NOME_DESCRICAO, "tipo_item_embedding"),
)


class TextoComCpfError(ValueError):
    """Sobrou CPF em claro depois da pseudonimização: nada vai ao provedor. Sem o valor."""


class DimensaoError(ValueError):
    """O provedor devolveu vetores de outra dimensão: nada é gravado. Só números (o lote do
    provedor, a dimensão esperada e as recebidas), nunca texto."""

    def __init__(self, msg: str, *, lote: int | None = None, esperado: int | None = None,
                 recebido: tuple[int, ...] = ()) -> None:  # fmt: skip
        super().__init__(msg)
        self.lote, self.esperado, self.recebido = lote, esperado, recebido


class IndiceError(ValueError):
    """Os índices vetoriais do destino não batem com a configuração local: nada é lido nem
    gravado (um vetor de outra dimensão substituiria os que já estão lá)."""


@dataclass(frozen=True)
class Pendente:
    label: str
    chave: str
    texto: str  # pseudonimizado: o que vai ao provedor
    hash: str


def hash_texto(texto: str, modelo: str, dimensoes: int) -> str:
    return hashlib.sha256(f"{modelo}|{dimensoes}|{texto}".encode()).hexdigest()


def plano_leitura(ambiente: str) -> dict[str, Any]:
    """Só leitura: os índices vetoriais (nome, estado e dimensão) e a chave, o texto e o hash
    já gravado de cada nó dos alvos."""
    indices = {
        "nome": "indices",
        "cypher": (
            "SHOW VECTOR INDEXES YIELD name, state, options "
            "RETURN name, state, options.indexConfig['vector.dimensions'] AS dimensoes"
        ),
    }
    consultas = [indices] + [
        {
            "nome": a.label,
            "cypher": (
                f"MATCH (n:{a.label}:Normativo) RETURN n.{a.chave} AS chave, {a.texto} AS texto,"
                " n.embedding_hash AS hash, n.embedding IS NOT NULL AS tem ORDER BY chave"
            ),
        }
        for a in ALVOS
    ]
    return {"ambiente": ambiente, "modo": "consulta", "consultas": consultas}


def conferir_indices(linhas: Sequence[Mapping[str, Any]], dimensoes: int) -> None:
    """Os três índices existem, estão ONLINE e têm a dimensão configurada; senão aborta antes
    do provedor e de qualquer escrita (como a verificação da migração)."""
    por_nome = {str(r["name"]): r for r in linhas}
    for a in ALVOS:
        r = por_nome.get(a.indice)
        if r is None or r.get("state") != "ONLINE":
            raise IndiceError(f"índice {a.indice} ausente ou fora do ar no destino")
        if int(r.get("dimensoes") or 0) != dimensoes:
            raise IndiceError(
                f"índice {a.indice} com {r.get('dimensoes')} dimensões; a configuração tem"
                f" {dimensoes}"
            )


def pergunta_segura(texto: str, pseudonimizar: Callable[[str], str]) -> str:
    """A pergunta do teste da rota passa pela mesma guarda dos nós."""
    enviado = pseudonimizar(texto).strip()
    if not enviado or resta_cpf_em_claro(enviado):
        raise TextoComCpfError("pergunta vazia ou com CPF em claro depois da pseudonimização")
    return enviado


def pendentes(
    registros: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    modelo: str,
    dimensoes: int,
    pseudonimizar: Callable[[str], str],
) -> tuple[list[Pendente], dict[str, dict[str, int]]]:
    """Os nós a vetorizar (hash novo ou sem vetor) e a contagem por label."""
    saida: list[Pendente] = []
    contagem: dict[str, dict[str, int]] = {}
    for a in ALVOS:
        c = contagem.setdefault(a.label, {"nos": 0, "vazios": 0, "em_dia": 0, "pendentes": 0})
        for r in registros.get(a.label, []):
            c["nos"] += 1
            texto = pseudonimizar(str(r.get("texto") or "")).strip()
            if not texto or texto == ".":
                c["vazios"] += 1
                continue
            if resta_cpf_em_claro(texto):
                raise TextoComCpfError(
                    f"{a.label}: texto com CPF em claro depois da pseudonimização"
                )
            h = hash_texto(texto, modelo, dimensoes)
            if r.get("hash") == h and r.get("tem"):
                c["em_dia"] += 1
                continue
            c["pendentes"] += 1
            saida.append(Pendente(a.label, str(r["chave"]), texto, h))
    return saida, contagem


async def vetorizar(
    gateway: LLMGateway, lista: Sequence[Pendente], *, dimensoes: int
) -> tuple[list[tuple[Pendente, list[float]]], dict[str, Any]]:
    """Vetoriza TUDO antes de qualquer gravação; confere quantidade e dimensão."""
    if not lista:
        return [], {"input_tokens": 0, "cost_usd": 0.0, "model": None}
    try:
        resultado = await gateway.embed([p.texto for p in lista])
    except LLMEmbeddingDimensionError as e:
        raise DimensaoError(
            f"lote {e.lote} do provedor com dimensão {list(e.recebido)}, esperado {e.esperado}",
            lote=e.lote, esperado=e.esperado, recebido=e.recebido,
        ) from None  # fmt: skip
    vetores = resultado.vectors
    if (
        len(vetores) != len(lista)
        or resultado.dimensions != dimensoes
        or any(len(v) != dimensoes for v in vetores)
    ):
        raise DimensaoError(
            f"esperado {len(lista)} vetores de {dimensoes} dimensões; veio"
            f" {len(vetores)} de {resultado.dimensions}",
            esperado=dimensoes,
            recebido=tuple(sorted({len(v) for v in vetores})),
        )
    uso = {
        "input_tokens": resultado.usage.input_tokens,
        "cost_usd": resultado.usage.cost_usd,
        "model": resultado.model,
    }
    return list(zip(lista, vetores, strict=True)), uso


def versao(pares: Sequence[tuple[Pendente, list[float]]], modelo: str, dimensoes: int) -> str:
    conteudo = json.dumps([modelo, dimensoes, sorted((p.label, p.chave, p.hash) for p, _ in pares)])
    return "emb-" + hashlib.sha256(conteudo.encode()).hexdigest()[:12]


def planos_gravacao(
    pares: Sequence[tuple[Pendente, list[float]]],
    *,
    ambiente: str,
    modelo: str,
    dimensoes: int,
    lote: int = LOTE,
) -> list[dict[str, Any]]:
    """Um plano por lote (uma transação cada), com guarda de existência das chaves. Só o
    ÚLTIMO plano fecha o ``CargaControle``: se um lote do meio falhar, o controle anterior
    fica (a rodada não se anuncia completa)."""
    if lote < 1:
        raise ValueError("o lote precisa ser 1 ou mais")
    v = versao(pares, modelo, dimensoes)
    planos: list[dict[str, Any]] = []
    for a in ALVOS:
        do_label = [(p, vetor) for p, vetor in pares if p.label == a.label]
        for i in range(0, len(do_label), lote):
            parte = do_label[i : i + lote]
            linhas = [{"chave": p.chave, "hash": p.hash, "vetor": vetor} for p, vetor in parte]
            guarda = Comando(
                f"UNWIND $chaves AS c OPTIONAL MATCH (n:{a.label}:Normativo {{{a.chave}: c}}) "
                "WITH c, n WHERE n IS NULL RETURN count(c) AS colisoes",
                {"chaves": [p.chave for p, _ in parte], "alvo": f"{a.label} ausente"},
                guarda=True,
            )
            grava = Comando(
                f"UNWIND $linhas AS l MATCH (n:{a.label}:Normativo {{{a.chave}: l.chave}}) "
                "CALL db.create.setNodeVectorProperty(n, 'embedding', l.vetor) "
                "SET n.embedding_hash = l.hash, n.embedding_modelo = $modelo, "
                "n.embedding_dimensoes = $dimensoes, n.embedding_em = datetime()",
                {"linhas": linhas, "modelo": modelo, "dimensoes": dimensoes},
            )
            planos.append(
                plano(
                    [grava],
                    ambiente=ambiente,
                    versao_carga=v,
                    controle=CONTROLE,
                    varredura=[],
                    antes=[guarda],
                )
            )
    for p in planos[:-1]:  # o fechamento (CargaControle) é o último comando de cada plano
        if "CargaControle" not in p["comandos"][-1]["cypher"]:
            raise RuntimeError("plano() mudou: o fechamento não é mais o último comando")
        p["comandos"] = p["comandos"][:-1]
    return planos


def plano_rota(ambiente: str, vetor: Sequence[float], k: int = 5) -> dict[str, Any]:
    """A rota vetorial: os ``k`` trechos mais próximos da pergunta (ids, fonte e score)."""
    return {
        "ambiente": ambiente,
        "modo": "consulta",
        "consultas": [
            {
                "nome": "trechos",
                "cypher": (
                    "CALL db.index.vector.queryNodes('trecho_embedding', $k, $vetor) "
                    "YIELD node, score RETURN node.id AS id, node.fonte_id AS fonte, score "
                    "ORDER BY score DESC"
                ),
                "params": {"k": k, "vetor": list(vetor)},
            }
        ],
    }


__all__ = [
    "ALVOS",
    "CONTROLE",
    "DimensaoError",
    "IndiceError",
    "Pendente",
    "TextoComCpfError",
    "conferir_indices",
    "hash_texto",
    "pendentes",
    "pergunta_segura",
    "plano_leitura",
    "plano_rota",
    "planos_gravacao",
    "vetorizar",
]
