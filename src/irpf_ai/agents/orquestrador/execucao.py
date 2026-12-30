"""Execução encadeada e idempotente de um dossiê (#169, parte 2).

Uma chamada leva o dossiê adiante na cadeia **fila da ingestão → Extrator → Classificador →
Verificador** e devolve o estado de cada etapa, para o cliente chamar de novo até
`chamar_de_novo = False` (combinado com o Forja: limite de documentos por chamada e estado por
etapa, sem trabalho longo preso numa requisição):

1. **Extrator e Classificador:** até `limite` documentos PENDENTES do dossiê saem da fila (a
   reserva do Postgres é `FOR UPDATE SKIP LOCKED`, então duas chamadas ao mesmo tempo nunca
   pegam o mesmo documento). O Classificador roda no mesmo laço do Extrator (o gancho do #92).
2. **Verificador:** só quando o dossiê não tem documento pendente nem em andamento (antes
   disso, a rodada sairia incompleta). Roda o motor e grava os apontamentos, que é idempotente
   (`MERGE` pelo id estável; o que a rodada não repete é encerrado). Se outra rodada gravou
   enquanto esta lia, o relatório é velho: não grava nada e pede nova chamada.
3. **Reexecução segura:** chamar de novo sem nada pendente não reprocessa documento e só refaz
   a rodada do Verificador, com o mesmo resultado. Documento `em_andamento` por mais de
   `ABANDONO_S` que ninguém está processando (a chamada que o reservou morreu) volta à fila:
   sem isso, o cliente chamaria para sempre. Reextrair é seguro (ADR 0009).
4. **Production é recusada** (`AmbienteRecusadoError`), como no comando do Extrator (ADR 0009).

Nada aqui leva CPF nem texto de documento: só ids opacos, códigos e contagens.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Literal, LiteralString

from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncEngine

from irpf_ai.agents.extrator.grafo import ExecutarPlano
from irpf_ai.checks.verificador import apontamentos, consultas, motor
from irpf_ai.checks.verificador import regras as _regras  # noqa: F401  (registra as regras)
from irpf_ai.checks.verificador.motor import DossieInexistenteError
from irpf_ai.db import documentos
from irpf_ai.graph.client import GraphClient
from irpf_ai.pipelines import extrator_processar

Estado = Literal[
    "concluida", "pendente", "em_andamento", "com_erro", "aguardando", "sem_documentos"
]
NomeEtapa = Literal["ingestao", "extrator", "classificador", "verificador"]

# A reserva marca a hora do lote inteiro, então o prazo cobre o maior lote com folga: 50
# documentos levaram 30 s (medido em 25/12, com Neo4j e Postgres em contêiner local). O que está
# sendo processado não volta à fila nem vencido (`documentos.posse`).
ABANDONO_S = 15 * 60
SEM_CLASSIFICACAO = "sem_classificacao"
_FEITAS = ("concluida", "sem_documentos")

# Só os da ingestão: a declaração e o e-CAC já nascem tipados pela própria carga.
CONSULTA_CLASSIFICACAO: LiteralString = """
MATCH (d:Dossie:Contribuinte {id: $dossie})<-[:INTEGRA]-(doc:Documento)
WHERE doc.recebido_via = 'ingestao'
RETURN doc.hash AS hash, coalesce(doc.classificacao_status, 'sem_classificacao') AS status
"""

ProcessarLote = Callable[..., Awaitable[dict[str, Any]]]
LerFila = Callable[[AsyncEngine, str], Awaitable[dict[str, str]]]
DevolverAbandonados = Callable[[AsyncEngine, str, int], Awaitable[int]]


class AmbienteRecusadoError(RuntimeError):
    """A cadeia grava pelo Extrator, que não roda em production (ADR 0009)."""


class _Modelo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Etapa(_Modelo):
    nome: NomeEtapa
    estado: Estado
    contagem: dict[str, int]  # só contagens, por status


class ResumoVerificador(_Modelo):
    versao_motor: str
    gravados: int
    encerrados: int
    apontamentos: int
    sinalizados: int  # destino: elemento do Grafo 1 só proposto (ADR 0012)
    rejeitados: int
    inconclusivos: int
    # false: o dossiê ainda não tem documentos carregados e a completude não foi avaliada item a
    # item; o Verificador devolveu o resultado único do dossiê (#347).
    documentos_carregados: bool = True


class Orquestracao(_Modelo):
    dossie: str
    etapas: tuple[Etapa, ...]
    verificador: ResumoVerificador | None  # None: nada gravado nesta chamada
    completa: bool  # fila vazia, tudo extraído e classificado sem erro, e o Verificador rodou
    # há documento pendente ou em andamento, ou outra rodada do Verificador ultrapassou esta
    chamar_de_novo: bool


def _ingestao(fila: Mapping[str, int]) -> Etapa:
    total = sum(fila.values())
    aguardando = fila.get("aguardando_grafo", 0)
    estado: Estado
    if total == 0:
        estado = "sem_documentos"
    elif aguardando:
        estado = "em_andamento"
    else:
        estado = "concluida"
    return Etapa(nome="ingestao", estado=estado,
                 contagem={"recebidos": total, "aguardando_grafo": aguardando})  # fmt: skip


def _extrator(fila: Mapping[str, int], lote: Mapping[str, Any], retomados: int) -> Etapa:
    pendentes, andando, erros = (fila.get(s, 0) for s in ("pendente", "em_andamento", "erro"))
    estado: Estado
    if sum(fila.values()) == 0:
        estado = "sem_documentos"
    elif pendentes:
        estado = "pendente"
    elif andando:
        estado = "em_andamento"
    elif erros:
        estado = "com_erro"
    else:
        estado = "concluida"
    contagem = {
        "pendentes": pendentes,
        "em_andamento": andando,
        "concluidos": fila.get("concluida", 0),
        "com_erro": erros,
        "retomados_nesta_chamada": retomados,
        "processados_nesta_chamada": int(lote.get("reservados", 0)),
        **{f"nesta_chamada_{k}": int(lote.get(k, 0))
           for k in ("ok", "revisao", "divergencia_periodo", "erro", "devolvidos", "perdidos")},
        "a_recuperar": len(lote.get("a_recuperar") or ()),
    }  # fmt: skip
    return Etapa(nome="extrator", estado=estado, contagem=contagem)


def _classificador(
    classes: Mapping[str, str], situacao: Mapping[str, str], falta_extrair: bool
) -> Etapa:
    """`classes` e `situacao`: o status de cada documento no grafo e na fila, pelo hash. Eles se
    cruzam documento a documento, porque a contagem de um esconderia a falha de outro."""
    sem_classe = [h for h, status in classes.items() if status == SEM_CLASSIFICACAO]
    estado: Estado
    if not classes:
        estado = "sem_documentos"
    elif falta_extrair:
        estado = "pendente"  # o Classificador roda no laço do Extrator
    elif any(situacao.get(h) != "aguardando_grafo" for h in sem_classe):
        estado = "com_erro"  # saiu da fila (ou nunca entrou nela) sem proposta nem abstenção
    elif sem_classe:
        estado = "aguardando"  # só o que a ingestão ainda não confirmou no grafo
    else:
        estado = "concluida"
    contagem = dict(sorted(Counter(classes.values()).items()))
    return Etapa(nome="classificador", estado=estado, contagem=contagem)


def _verificador(resumo: ResumoVerificador | None, ultrapassada: bool) -> Etapa:
    if resumo is None:
        return Etapa(nome="verificador", estado="pendente" if ultrapassada else "aguardando",
                     contagem={})  # fmt: skip
    contagem = {"apontamentos": resumo.apontamentos, "gravados": resumo.gravados,
                "encerrados": resumo.encerrados}  # fmt: skip
    return Etapa(nome="verificador", estado="concluida", contagem=contagem)


async def orquestrar(
    engine: AsyncEngine,
    graph: GraphClient,
    dossie: str,
    *,
    limite: int,
    ambiente: str,
    executar_plano: ExecutarPlano,
    classificar: extrator_processar.Classificar,
    devolver_abandonados: DevolverAbandonados = documentos.devolver_abandonados,
    processar_lote: ProcessarLote = extrator_processar.processar,
    ler_fila: LerFila = documentos.situacao_extracao,
    rodar: Callable[..., Awaitable[motor.Relatorio]] = motor.rodar,
    gravar: Callable[..., Awaitable[apontamentos.Gravacao]] = apontamentos.gravar,
) -> Orquestracao:
    """Um passo da cadeia para o dossiê.

    Levanta `AmbienteRecusadoError` em production e `DossieInexistenteError` se ele não está no
    Grafo 2, sem tocar na fila, e `PoolInsuficienteError` sem reservar documento.
    `EvidenciaForaDoDossieError` e `RegraInvalidaError` do Verificador sobem: a rodada anterior
    fica como estava, e o que o lote extraiu também."""
    if ambiente == "production":
        raise AmbienteRecusadoError(ambiente)
    if not await graph.read(consultas.DOSSIE, {"dossie": dossie}, timeout_s=10.0):
        raise DossieInexistenteError(dossie)
    retomados = await devolver_abandonados(engine, dossie, ABANDONO_S)
    lote = await processar_lote(
        engine, graph, ambiente=ambiente, executar_plano=executar_plano, limite=limite,
        classificar=classificar, dossie=dossie,
    )  # fmt: skip
    situacao = await ler_fila(engine, dossie)
    linhas = await graph.read(CONSULTA_CLASSIFICACAO, {"dossie": dossie}, timeout_s=10.0)
    classes = {str(r["hash"]): str(r["status"]) for r in linhas}
    if classes.keys() - situacao.keys():  # chegou documento entre as duas leituras
        situacao = {**await ler_fila(engine, dossie), **situacao}
    fila = Counter(situacao.values())
    falta_extrair = bool(fila["pendente"] or fila["em_andamento"])

    resumo: ResumoVerificador | None = None
    ultrapassada = False
    if not falta_extrair:
        relatorio = await rodar(graph, dossie)
        try:
            gravacao = await gravar(graph, relatorio)
        except apontamentos.RodadaUltrapassadaError:
            ultrapassada = True
        else:
            resumo = ResumoVerificador(
                versao_motor=relatorio.versao_motor,
                gravados=gravacao.gravados,
                encerrados=gravacao.encerrados,
                apontamentos=len(relatorio.apontamentos),
                sinalizados=len(relatorio.sinalizados),
                rejeitados=len(relatorio.rejeitados),
                inconclusivos=len(relatorio.inconclusivos),
                documentos_carregados=relatorio.documentos_nao_carregados is None,
            )
    ingestao = _ingestao(fila)
    extrator = _extrator(fila, lote, retomados)
    classificador = _classificador(classes, situacao, falta_extrair)
    verificador = _verificador(resumo, ultrapassada)
    return Orquestracao(
        dossie=dossie,
        etapas=(ingestao, extrator, classificador, verificador),
        verificador=resumo,
        completa=resumo is not None
        and extrator.estado in _FEITAS
        and classificador.estado in _FEITAS
        and ingestao.estado != "em_andamento",
        chamar_de_novo=falta_extrair or ultrapassada,
    )


__all__ = [
    "ABANDONO_S",
    "CONSULTA_CLASSIFICACAO",
    "AmbienteRecusadoError",
    "Etapa",
    "Orquestracao",
    "ResumoVerificador",
    "orquestrar",
]
