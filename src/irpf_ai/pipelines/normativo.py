"""Grafo 1 a partir das unidades extraídas (#10, parte 1): ``Dispositivo`` e ``Trecho``.

Cada unidade citável (seção de página, pergunta do Perguntão, slide) vira um
``Dispositivo``; o texto dela vira um ou mais ``Trecho`` (o modelo léxico da nota técnica,
figura 2):

    (Dispositivo)-[:PERTENCE_A]->(Fonte)
    (Dispositivo)-[:FROM_CHUNK]->(Trecho)-[:FROM_DOCUMENT]->(Fonte)
    (Trecho)-[:NEXT_CHUNK]->(Trecho)            # ordem do documento, dentro da fonte
    (Dispositivo)-[:TRATA_DE]->(SecaoDeclaracao) # proposta, do mapa capítulo → seções

Origem e status (ADR 0001): texto copiado literalmente da fonte (HTML, texto do PDF) entra
``manual``/``aprovado``; texto que passou pelo modelo de visão entra ``llm``/``proposto``; o
``TRATA_DE`` vindo do mapa de capítulos é heurístico e entra ``proposto``.

Chunks (ADR 0004): alvo de ``TAMANHO_ALVO`` caracteres, sempre cortando em fronteira de
parágrafo (e, num parágrafo maior que o alvo, em fim de frase). Trechos de continuação
repetem a referência do dispositivo na primeira linha, para o vetor não perder o assunto.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from typing import Any

from irpf_ai.pipelines.carga import (
    Comando,
    No,
    Ponta,
    Rel,
    comandos_merge,
    guardas_dono,
    guardas_existencia,
    plano,
)
from irpf_ai.pipelines.comum import Unidade

TAMANHO_ALVO = 1500
TAMANHO_MINIMO = 300  # abaixo disso o prefixo de continuação não cabe e o corte degenera
VERSAO_GERADOR = "2"
CONTROLE = "normativo-unidades"
# Dono explícito (como no seed): as varreduras só tocam o que tem esta marca.
CARGA = "normativo-unidades"
_FRASE = re.compile(r"(?<=[.;:!?])\s+")


def _quebrar(frase: str, alvo: int) -> list[str]:
    """Frase maior que o alvo (raro: tabela ou lista sem pontuação): corta em espaço."""
    saida: list[str] = []
    while len(frase) > alvo:
        corte = frase.rfind(" ", 0, alvo)
        corte = corte if corte > alvo // 2 else alvo
        saida.append(frase[:corte].strip())
        frase = frase[corte:].strip()
    return [*saida, frase] if frase else saida


def _atomos(texto: str, alvo: int) -> list[tuple[str, str]]:
    """(separador, átomo): linhas inteiras; linha maior que o alvo vira frases."""
    atomos: list[tuple[str, str]] = []
    for linha in (ln.strip() for ln in texto.splitlines()):
        if not linha:
            continue
        if len(linha) <= alvo:
            atomos.append(("\n", linha))
            continue
        frases = [p for f in _FRASE.split(linha) for p in _quebrar(f, alvo)]
        atomos += [("\n" if i == 0 else " ", f) for i, f in enumerate(frases)]
    return atomos


def validar_alvo(alvo: int) -> int:
    if alvo < TAMANHO_MINIMO:
        raise ValueError(f"tamanho de chunk {alvo} inválido: o mínimo é {TAMANHO_MINIMO}")
    return alvo


def fatiar(texto: str, alvo: int = TAMANHO_ALVO) -> list[str]:
    """Empacota átomos (linhas; frases das linhas longas) em chunks de até ``alvo``.

    Linha que cabe nunca é partida; a longa só é partida em fim de frase, e as frases
    continuam o chunk corrente (o enunciado de uma pergunta fica com o começo da resposta).
    """
    if alvo <= 0:  # o corte por espaço nunca encolheria a frase
        raise ValueError(f"tamanho de chunk {alvo} inválido")
    chunks: list[str] = []
    atual = ""
    for sep, atomo in _atomos(texto, alvo):
        if atual and len(atual) + len(sep) + len(atomo) > alvo:
            chunks.append(atual)
            atual = atomo
        else:
            atual = f"{atual}{sep}{atomo}" if atual else atomo
    if atual:
        chunks.append(atual)
    return chunks


def _sha(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()


def _origem_status(u: Unidade) -> dict[str, str]:
    if u.metodo == "pdf_texto+visao":
        return {"origem": "llm", "status": "proposto", "carga": CARGA}
    if u.pendente_visao:
        return {"origem": "manual", "status": "proposto", "carga": CARGA}
    return {"origem": "manual", "status": "aprovado", "carga": CARGA}


def _props_dispositivo(u: Unidade) -> dict[str, Any]:
    props: dict[str, Any] = {
        "id": u.id,
        "fonte_id": u.fonte_id,
        "tipo": u.tipo,
        "referencia": u.titulo,
        "texto": u.texto,
        "hierarquia": u.hierarquia,
        "url": u.url,
        "ancora": u.ancora,
        "pagina": u.pagina,
        "slide": u.slide,
        "numero": u.numero,
        "capitulo": u.capitulo,
        "ano_inicio": u.ano_calendario,
        "metodo": u.metodo,
        "hash_origem": u.hash_origem,
        "capturado_em": u.capturado_em.isoformat(),
        "pendente_visao": u.pendente_visao,
        "retirado_da_carga": None,  # de volta à carga: deixa de ser retirado
        **_origem_status(u),
    }
    # null (não omissão) nos opcionais: com SET +=, um campo que deixou de existir (ex.:
    # página) precisa ser removido. Lista vazia também vira null.
    return {k: (None if v == [] else v) for k, v in props.items()}


def _prefixo(u: Unidade) -> str:
    return f"{u.titulo[:200]} (continuação)\n"


def grafo(unidades: Iterable[Unidade], alvo: int = TAMANHO_ALVO) -> tuple[list[No], list[Rel]]:
    validar_alvo(alvo)
    nos: list[No] = []
    rels: list[Rel] = []
    anterior: dict[str, str] = {}  # último trecho de cada fonte (NEXT_CHUNK)
    ordem: dict[str, int] = {}
    for u in unidades:
        marca = _origem_status(u)
        nos.append(No("Dispositivo", u.id, _props_dispositivo(u)))
        rels.append(Rel("PERTENCE_A", ("Dispositivo", u.id), ("Fonte", u.fonte_id), marca))
        for secao in u.secoes_sugeridas:
            rels.append(
                Rel(
                    "TRATA_DE",
                    ("Dispositivo", u.id),
                    ("SecaoDeclaracao", secao),
                    {
                        "origem": "manual",
                        "status": "proposto",
                        "base": "mapa_capitulo",
                        "carga": CARGA,
                    },
                )
            )
        prefixo = _prefixo(u)
        pedacos = fatiar(u.texto, alvo)
        if len(pedacos) > 1:  # o alvo vale para o trecho inteiro, prefixo incluído
            pedacos = fatiar(u.texto, alvo - len(prefixo))
        for i, pedaco in enumerate(pedacos):
            texto = pedaco if i == 0 else prefixo + pedaco
            n = ordem.get(u.fonte_id, 0)
            ordem[u.fonte_id] = n + 1
            tid = _sha(f"{u.fonte_id}|{u.id}|{i}")
            props = {
                "id": tid,
                "texto": texto,
                "hash": _sha(texto),
                "ordem": n,
                "fonte_id": u.fonte_id,
                "dispositivo_id": u.id,
                "retirado_da_carga": None,
                **marca,
            }
            nos.append(No("Trecho", tid, props))
            rels.append(Rel("FROM_CHUNK", ("Dispositivo", u.id), ("Trecho", tid), marca))
            rels.append(Rel("FROM_DOCUMENT", ("Trecho", tid), ("Fonte", u.fonte_id), marca))
            if u.fonte_id in anterior:
                rels.append(
                    Rel("NEXT_CHUNK", ("Trecho", anterior[u.fonte_id]), ("Trecho", tid), marca)
                )
            anterior[u.fonte_id] = tid
    return nos, rels


def varredura(fonte: str, chaves: dict[str, list[str]]) -> list[Comando]:
    """Depois dos merges, só o que é desta carga e desta fonte (como no seed, #41):

    1. relações desta carga não regravadas nesta versão (as de outra carga ficam);
    2. Dispositivo/Trecho desta carga que saíram das unidades e ficaram sem vínculo: saem;
    3. os que saíram mas ainda têm vínculo de outra carga (ex.: FUNDAMENTA curado) ficam,
       perdem a marca e registram ``retirado_da_carga``.
    """
    comandos = [
        Comando(
            "MATCH (n:Normativo)-[r]-() WHERE n.fonte_id = $fonte AND r.carga = $carga "
            "AND r.versao_carga <> $versao_carga DELETE r",
            {"fonte": fonte, "carga": CARGA},
        )
    ]
    for label in ("Dispositivo", "Trecho"):
        filtro = (
            f"MATCH (n:{label}:Normativo {{carga: $carga}}) WHERE n.fonte_id = $fonte "
            "AND NOT n.id IN $chaves "
        )
        params = {"fonte": fonte, "chaves": chaves[label], "carga": CARGA}
        comandos.append(Comando(filtro + "AND NOT EXISTS { (n)--() } DELETE n", dict(params)))
        comandos.append(
            Comando(
                filtro + "SET n.carga = null, n.retirado_da_carga = $versao_carga", dict(params)
            )
        )
    return comandos


def versao_carga(unidades: list[Unidade], alvo: int) -> str:
    conteudo = json.dumps(
        [u.model_dump(mode="json") for u in unidades], sort_keys=True, ensure_ascii=False
    )
    return "g1-" + _sha(f"{VERSAO_GERADOR}|{alvo}|{conteudo}")[:12]


def controle(fonte: str) -> str:
    return f"{CONTROLE}:{fonte}"


def plano_fonte(
    fonte: str, unidades: list[Unidade], ambiente: str, alvo: int = TAMANHO_ALVO
) -> dict[str, Any]:
    """Plano de UMA fonte, numa transação, com o seu ``CargaControle`` (``controle(fonte)``) e
    a sua versão: recarregar a Receita muda só a versão da Receita, e o conjunto de versões
    lido pelo agente sempre reflete o que está no grafo.

    Fonte e SecaoDeclaracao são do seed (#9): só referenciadas, com guarda que aborta se
    faltarem; nó do plano que já tem outro dono também aborta.
    """
    if any(u.fonte_id != fonte for u in unidades):
        raise ValueError(f"unidades de outra fonte no plano de {fonte}")
    nos, rels = grafo(unidades, alvo)
    internos = {(n.label, n.chave) for n in nos}
    externos: list[Ponta] = sorted(
        {p for r in rels for p in (r.de, r.para) if p not in internos}, key=str
    )
    chaves = {
        label: [str(n.chave) for n in nos if n.label == label]
        for label in ("Dispositivo", "Trecho")
    }
    return plano(
        comandos_merge(nos, rels, extras={}, substituir=False, externos=externos, dono=CARGA),
        ambiente=ambiente,
        versao_carga=versao_carga(unidades, alvo),
        controle=controle(fonte),
        antes=[*guardas_existencia(externos), *guardas_dono(nos, CARGA)],
        varredura=varredura(fonte, chaves),
    )


def planos_unidades(
    unidades: list[Unidade], ambiente: str, alvo: int = TAMANHO_ALVO
) -> list[dict[str, Any]]:
    """Um plano por fonte, na ordem em que as fontes aparecem."""
    por_fonte: dict[str, list[Unidade]] = {}
    for u in unidades:
        por_fonte.setdefault(u.fonte_id, []).append(u)
    return [plano_fonte(f, us, ambiente, alvo) for f, us in por_fonte.items()]
