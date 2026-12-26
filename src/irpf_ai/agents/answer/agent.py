"""Agente de respostas v0 (ADR 0002): roteador por regras + ferramentas determinísticas.

Pipeline curto e previsível: PII na entrada → regras → cache → ferramenta → resolvedor de
refs → camada 1 determinística → eventos. Os fatos e tabelas saem prontos das ferramentas
(`origem = codigo`), então esta versão responde sem chamar o LLM; o roteador LLM, a
explicação gerada e o juiz entram nos PRs seguintes (#13/#14). Na dúvida, abstém-se com
motivo tipado.
"""

import asyncio
import time
from collections.abc import (
    AsyncIterator,
    Callable,
    Coroutine,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from typing import Any, get_args

from pydantic import BaseModel, JsonValue, SecretStr

from irpf_ai.agents.answer import cache as cache_respostas
from irpf_ai.agents.answer.cache import CacheRespostas, EntradaCache
from irpf_ai.agents.answer.context import (
    Consulta,
    Consultas,
    ContextItem,
    GraphReader,
    resolver_refs,
)
from irpf_ai.agents.answer.explicacao import (
    DETALHE_DESCARTADA,
    PROMPT_VERSIONS,
    ResultadoExplicacao,
    explicar,
    omitida,
)
from irpf_ai.agents.answer.router import Decisao, rotear
from irpf_ai.agents.answer.routes.ferramentas import FERRAMENTAS
from irpf_ai.agents.answer.routes.tools import (
    Ferramenta,
    ParametroInvalidoError,
    ResultadoFerramenta,
)
from irpf_ai.agents.answer.schema import CONSULTA
from irpf_ai.agents.contract import (
    AbstentionReason,
    AgentEvent,
    AnswerRequest,
    AnswerResult,
    CacheInfo,
    CallUsage,
    Citation,
    CitationsEvent,
    ClaimOut,
    DoneEvent,
    ModelUsage,
    Natureza,
    OrigemElemento,
    QueryRun,
    Route,
    StatusEvent,
    Tabela,
    TokenEvent,
    UsageSummary,
    VerificationEvent,
    VerificationStep,
)
from irpf_ai.checks.filtros import (
    FiltroNumerico,
    conferir,
    extrair_filtros,
    quantificadores_soltos,
)
from irpf_ai.core.config import Settings
from irpf_ai.core.logging import get_logger
from irpf_ai.core.security import pseudonimizar_texto
from irpf_ai.llm import LLMGateway, Usage
from irpf_ai.llm.disjuntor import Bilhete, Disjuntor, disjuntor_do_provedor

log = get_logger("irpf_ai.agents.answer")

# Suba em todo PR que mude roteamento ou verificação. O commit do build também entra na chave
# do cache, então um deploy nunca serve resposta gravada por código anterior.
AGENT_VERSION = "respostas-0.8"
_PEDACO_TOKEN = 400  # caracteres por evento `token`
_VERSAO_CARGA_TTL_S = 60.0
_ORIGENS: frozenset[str] = frozenset(get_args(OrigemElemento))

# Só para DETECTAR CPF (comparando contagens de `<cpf:`); o pseudônimo gerado é descartado.
_CHAVE_DETECCAO = SecretStr("deteccao-de-cpf-pseudonimo-descartado")

MENSAGENS: dict[AbstentionReason, str] = {
    "entrada_com_pii": "A pergunta parece conter um CPF em claro. Por segurança, não processo "
    "dados pessoais assim: reformule sem o CPF.",
    "fora_de_escopo": "Não calculo imposto nem preencho ou transmito a declaração: verifico a "
    "documentação e a ontologia. Precisa de revisão humana.",
    "sem_contexto": "Ainda não sei responder esse tipo de pergunta com segurança. Pergunte, por "
    "exemplo, sobre os tipos de ativo e quem os usa, o ranking de complexidade, os documentos "
    "exigidos por tipo de item, as seções, as verificações ou as pendências de um dossiê "
    "(como CT-001). Precisa de revisão humana.",
    "consulta_vazia": "Não encontrei registros para responder. Precisa de revisão humana.",
    "prazo_esgotado": "Não consegui concluir a consulta no tempo previsto. Precisa de revisão "
    "humana.",
    "citacao_invalida": "A verificação encontrou citação que não existe no grafo; prefiro não "
    "responder. Precisa de revisão humana.",
    "fonte_nao_aprovada": "A resposta dependeria de fonte não aprovada; prefiro não responder. "
    "Precisa de revisão humana.",
    "numero_divergente": "Um número da resposta não bateu com a fonte. Precisa de revisão humana.",
    "nao_sustentada": "Não consegui sustentar a resposta com as fontes. Precisa de revisão humana.",
}


def contem_cpf(texto: str) -> bool:
    """CPF válido em claro no texto (tokens `<cpf:HEX>` já pseudonimizados não contam)."""
    return pseudonimizar_texto(texto, _CHAVE_DETECCAO).count("<cpf:") > texto.count("<cpf:")


def _unicos(refs: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(refs))


class _Abstencao(Exception):  # noqa: N818 - controle de fluxo interno, não erro
    def __init__(self, motivo: AbstentionReason, detalhe: str | None = None) -> None:
        super().__init__(motivo)
        self.motivo = motivo
        self.detalhe = detalhe


class AgenteRespostas:
    """Implementa `AnswerAgent` (contrato do #6)."""

    def __init__(
        self,
        grafo: GraphReader,
        settings: Settings,
        *,
        cache: CacheRespostas | None = None,
        ferramentas: Mapping[str, Ferramenta[Any]] = FERRAMENTAS,
        relogio: Callable[[], float] = time.monotonic,
        gateway: LLMGateway | None = None,
        disjuntor: Disjuntor | None = None,
    ) -> None:
        self._gateway = gateway  # None: sem explicação gerada (resposta só com os fatos)
        # O app entrega o disjuntor do provedor, o mesmo do título (#100); sozinho, cria o seu.
        self._disjuntor = disjuntor or disjuntor_do_provedor(settings, relogio)
        self._grafo = grafo
        self._settings = settings
        self._cache = cache if settings.agent_cache_enabled else None
        self._ferramentas = ferramentas
        self._relogio = relogio
        self._versao_carga: tuple[float, str | None] | None = None
        self._tarefas: set[asyncio.Task[None]] = set()

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        inicio = self._relogio()
        latencia: dict[str, float] = {}
        consultas = Consultas(self._grafo, timeout_s=self._settings.agent_query_timeout_s)
        rota: list[Route] = []
        usos: list[Usage] = []
        versao_carga: str | None = None
        chave: str | None = None
        explicacao_omitida = False

        def marcar(etapa: str, desde: float) -> float:
            agora = self._relogio()
            latencia[etapa] = round((agora - desde) * 1000, 1)
            return agora

        try:
            if contem_cpf(request.question) or any(contem_cpf(t.content) for t in request.history):
                raise _Abstencao("entrada_com_pii")

            yield StatusEvent(stage="roteando")
            t = self._relogio()
            decisao = rotear(request.question)
            t = marcar("roteamento", t)
            if decisao is not None and decisao.fora_de_escopo:
                raise _Abstencao("fora_de_escopo")
            if decisao is None or decisao.ferramenta not in self._ferramentas:
                # O roteador LLM (próximo PR) entra aqui; até lá, abstenção honesta.
                raise _Abstencao("sem_contexto")
            # Limite numérico que não virou filtro ("mais de alguns ativos"): prefere abster a
            # responder como se não houvesse limite.
            if soltos := quantificadores_soltos(request.question):
                raise _Abstencao("nao_sustentada", f"{_LIMITE} (“{soltos[0]}”)")
            filtros = extrair_filtros(request.question)

            versao_carga = await self._com_prazo(self._ler_versao_carga(), request.deadline)
            chave = self._chave(request.question, versao_carga)
            if chave is not None and self._cache is not None:
                entrada = await self._com_prazo(self._cache.ler(chave), request.deadline)
                t = marcar("cache", t)
                # O limiar vale na hora de servir, não só na de gravar: se subiu, recalcula.
                if (
                    entrada is not None
                    # Segunda barreira: só serve o que ESTE código e ESTE build gravaram.
                    and entrada.result.agent_version == AGENT_VERSION
                    and entrada.build == self._settings.git_commit
                    and not entrada.result.abstained
                    and entrada.result.confidence >= self._settings.agent_confidence_threshold
                    # Só com os fatos por falta do LLM, e ele já voltou: recalcula.
                    and not (entrada.explicacao_omitida and self._explicacao_disponivel())
                ):
                    latencia["total"] = round((self._relogio() - inicio) * 1000, 1)
                    async for evento in self._reemitir(entrada, latencia):
                        yield evento
                    return

            yield StatusEvent(stage="consultando_grafo", route="ferramenta")
            rota = ["ferramenta"]
            resultado = await self._rodar(decisao, consultas, request.deadline)
            t = marcar("ferramenta", t)
            if resultado.vazio:
                raise _Abstencao("consulta_vazia", resultado.vazio_motivo)

            yield StatusEvent(stage="verificando")
            itens = await self._resolver(resultado, request.deadline)
            t = marcar("resolucao", t)
            claims, componentes, confianca = self._afirmacoes(resultado, itens)
            tabelas = [Tabela.model_validate(t.model_dump()) for t in resultado.tabelas]
            citacoes = self._citacoes(consultas.itens, itens, claims, tabelas)
            texto = self._texto(claims, resultado.tabelas)
            # CPF em QUALQUER campo que sairia (texto, afirmações, tabelas, citações), antes do
            # primeiro evento com conteúdo e da gravação no cache.
            com_cpf = _tem_cpf(texto, claims, tabelas, citacoes)
            passos, falha = self._camada_1(resultado, consultas.itens, itens, com_cpf=com_cpf)
            if filtros:
                passo, falha_limite = _conferir_limite(filtros, resultado, consultas.itens)
                passos.append(passo)
                if falha_limite is not None and falha is None:
                    marcar("verificacao", t)
                    raise falha_limite
            marcar("verificacao", t)
            if falha is not None:
                detalhe = "os dados encontrados contêm um CPF em claro" if com_cpf else None
                raise _Abstencao(falha, detalhe)
            if confianca < self._settings.agent_confidence_threshold:
                raise _Abstencao("nao_sustentada")

            # Explicação gerada (opcional): só depois que os fatos passaram na verificação. As
            # frases aprovadas pelas camadas 1 e 2 entram antes dos fatos; as reprovadas saem.
            prompt_versions: dict[str, str] = {}
            bilhete: Bilhete | None = None
            pausa = self._usar_llm() and self._disjuntor.aberto()
            if not pausa and self._gateway is not None and self._usar_llm():
                yield StatusEvent(stage="gerando")
                # O bilhete é pedido DEPOIS do yield: se o disjuntor abriu enquanto esta resposta
                # estava suspensa, ela não chama o LLM.
                bilhete = self._disjuntor.permitir()
                pausa = bilhete is None
            if pausa:
                passos.append(omitida("em_pausa"))
                explicacao_omitida = True
            elif self._gateway is not None and self._usar_llm() and bilhete is not None:
                explicacao: ResultadoExplicacao | None = None
                try:
                    explicacao = await explicar(
                        self._gateway,
                        pergunta=request.question,
                        fatos=claims,
                        restante_s=lambda: request.deadline - self._relogio() - _MARGEM_EMISSAO_S,
                        limiar=self._settings.agent_confidence_threshold,
                        pode_chamar=lambda: self._disjuntor.valido(bilhete),
                    )
                finally:
                    # Sempre devolve o bilhete (inclusive se a resposta foi cancelada): a sonda do
                    # meio-aberto não pode ficar presa.
                    self._disjuntor.concluir(
                        bilhete,
                        chamou=explicacao is not None
                        and (bool(explicacao.usos) or explicacao.erro is not None),
                        erro=explicacao.erro if explicacao is not None else None,
                    )
                t = marcar("explicacao", t)
                latencia["camada_1_explicacao"] = round(explicacao.camada_1_ms, 2)
                usos, prompt_versions = explicacao.usos, explicacao.prompt_versions
                explicacao_omitida = explicacao.transitoria
                com_prosa = [*explicacao.claims, *claims]
                texto_com_prosa = self._texto(com_prosa, resultado.tabelas)
                if _tem_cpf(texto_com_prosa, com_prosa, explicacao.passos):
                    # Defesa: a camada 1 já reprova CPF na frase. Se escapar, sai a explicação
                    # inteira (sem copiar nada dela para a trilha) e ficam os fatos.
                    passos.append(_explicacao_descartada())
                else:
                    claims, texto = com_prosa, texto_com_prosa
                    passos += explicacao.passos
                    componentes |= explicacao.componentes
                    # Cada frase que ficou já passou no limiar; o mínimo é recalculado com elas.
                    confianca = min((c.confianca or 0.0 for c in claims), default=0.0)
                    componentes["min"] = confianca

            # Última guarda antes de qualquer evento com conteúdo e da gravação no cache: CPF em
            # QUALQUER campo que sai, inclusive a trilha de verificação.
            if _tem_cpf(texto, claims, tabelas, citacoes, passos):
                raise _Abstencao("entrada_com_pii", "os dados encontrados contêm um CPF em claro")
            if confianca < self._settings.agent_confidence_threshold:
                raise _Abstencao("nao_sustentada")

            latencia["total"] = round((self._relogio() - inicio) * 1000, 1)
            result = AnswerResult(
                answer=texto,
                claims=claims,
                citations=citacoes,
                tables=tabelas,
                queries=[_query_run(c) for c in consultas.itens],
                verification=passos,
                confidence=confianca,
                confidence_components=componentes,
                route=list(rota),
                usage=_uso(usos),
                usage_calls=_chamadas(usos),
                latency_ms=latencia,
                prompt_versions=prompt_versions,
                versao_carga=versao_carga,
                agent_version=AGENT_VERSION,
            )
        except _Abstencao as abstencao:
            latencia["total"] = round((self._relogio() - inicio) * 1000, 1)
            result = self._abstencao(abstencao, consultas.itens, rota, latencia, versao_carga, usos)

        # Agendada ANTES de emitir: quem consome fecha o gerador ao receber o `done` (#43).
        # A resposta sem a explicação por causa passageira (LLM indisponível, disjuntor aberto,
        # sem tempo) também vai, MARCADA: é servida enquanto o LLM estiver fora e recalculada
        # quando ele voltar. Frase reprovada pelas camadas 1/2 é decisão: vai sem marca.
        if not result.abstained and chave is not None and self._cache is not None:
            entrada = EntradaCache(
                request_id=request.request_id,
                result=result,
                build=self._settings.git_commit,
                explicacao_omitida=explicacao_omitida,
            )
            self._em_segundo_plano(self._cache.gravar(chave, entrada))
        async for evento in self._emitir(result):
            yield evento

    # ------------------------------------------------------------------ etapas

    async def _com_prazo[T](self, coro: Coroutine[Any, Any, T], deadline: float) -> T:
        """Espera `coro` só até o prazo da requisição; esgotado, abstém com `prazo_esgotado`."""
        restante = deadline - self._relogio()
        if restante <= 0:
            coro.close()
            raise _Abstencao("prazo_esgotado")
        try:
            async with asyncio.timeout(restante):
                return await coro
        except TimeoutError as exc:
            raise _Abstencao("prazo_esgotado") from exc

    async def _rodar(
        self, decisao: Decisao, consultas: Consultas, deadline: float
    ) -> ResultadoFerramenta:
        assert decisao.ferramenta is not None  # noqa: S101 - garantido pelo chamador
        restante = deadline - self._relogio()
        if restante <= 0:
            raise _Abstencao("prazo_esgotado")
        consultas.timeout_s = min(consultas.timeout_s, restante)
        try:
            async with asyncio.timeout(restante):
                return await self._ferramentas[decisao.ferramenta].rodar(consultas, decisao.params)
        except ParametroInvalidoError as exc:
            raise _Abstencao("sem_contexto", str(exc)) from exc
        except TimeoutError as exc:
            raise _Abstencao("prazo_esgotado") from exc

    async def _resolver(
        self, resultado: ResultadoFerramenta, deadline: float
    ) -> dict[str, ContextItem]:
        refs = [r for r in _refs_usadas(resultado) if not r.startswith(f"{CONSULTA}:")]
        restante = deadline - self._relogio()
        if restante <= 0:
            raise _Abstencao("prazo_esgotado")
        try:
            async with asyncio.timeout(restante):
                return await resolver_refs(
                    self._grafo, refs, timeout_s=min(self._settings.agent_query_timeout_s,
                                                     restante)
                )  # fmt: skip
        except TimeoutError as exc:
            raise _Abstencao("prazo_esgotado") from exc

    @staticmethod
    def _camada_1(
        resultado: ResultadoFerramenta,
        executadas: Sequence[Consulta],
        itens: Mapping[str, ContextItem],
        *,
        com_cpf: bool,
    ) -> tuple[list[VerificationStep], AbstentionReason | None]:
        """Checagens determinísticas sobre os fatos renderizados (ADR 0002, seção 6)."""
        refs = _refs_usadas(resultado)
        consultas = {c.ref for c in executadas}
        inexistentes = [r for r in refs if r not in itens and r not in consultas]
        rejeitadas = [r for r in refs if r in itens and itens[r].status == "rejeitado"]
        nao_aprovadas = (
            [r for r in refs if r in itens and itens[r].status not in (None, "aprovado")]
            if resultado.gera_apontamento
            else []
        )
        passos = [
            VerificationStep(camada=1, regra="citacao_existe", ok=not inexistentes,
                             detalhe=f"{len(refs)} refs conferidas no grafo",
                             refs=inexistentes[:20]),
            VerificationStep(camada=1, regra="status_citavel", ok=not rejeitadas,
                             detalhe="nenhum item rejeitado citado" if not rejeitadas
                             else "item rejeitado citado", refs=rejeitadas[:20]),
            VerificationStep(camada=1, regra="valores_do_codigo", ok=True,
                             detalhe="números, datas e códigos renderizados pela ferramenta "
                             f"{resultado.ferramenta} a partir da consulta"),
            VerificationStep(camada=1, regra="cpf_em_claro", ok=not com_cpf,
                             detalhe="texto, afirmações, tabelas e citações"),
        ]  # fmt: skip
        if resultado.gera_apontamento:
            passos.append(
                VerificationStep(camada=1, regra="apontamento_so_com_aprovado",
                                 ok=not nao_aprovadas, refs=nao_aprovadas[:20])
            )  # fmt: skip
        falha: AbstentionReason | None = None
        if inexistentes:
            falha = "citacao_invalida"
        elif rejeitadas or nao_aprovadas:
            falha = "fonte_nao_aprovada"
        elif com_cpf:
            falha = "entrada_com_pii"
        return passos, falha

    @staticmethod
    def _afirmacoes(
        resultado: ResultadoFerramenta, itens: Mapping[str, ContextItem]
    ) -> tuple[list[ClaimOut], dict[str, float], float]:
        """Fatos do código viram afirmações: s = 1,0, f = 1,0, p = 0,9 se há proposta.

        Proposta é um item citado com status `proposto` OU a sinalização da própria ferramenta,
        que enxerga o status das relações (ex.: EXIGE proposta entre nós aprovados).
        """
        claims: list[ClaimOut] = []
        componentes: dict[str, float] = {}
        for i, fato in enumerate(resultado.fatos):
            citacoes = _unicos(fato.citacoes)
            proposto = "proposto" in fato.sinalizacoes or any(
                itens[r].status == "proposto" for r in citacoes if r in itens
            )
            p = 0.9 if proposto else 1.0
            sinais = sorted({*fato.sinalizacoes, *(["proposto"] if proposto else [])})
            claims.append(
                ClaimOut(texto=fato.texto, citacoes=citacoes, natureza=_natureza(citacoes),
                         origem="codigo", confianca=p, sinalizacoes=sinais)
            )  # fmt: skip
            componentes |= {f"c{i}.s": 1.0, f"c{i}.f": 1.0, f"c{i}.p": p}
        confianca = min((c.confianca or 0.0 for c in claims), default=0.0)
        componentes["min"] = confianca
        return claims, componentes, confianca

    @staticmethod
    def _citacoes(
        executadas: Sequence[Consulta],
        itens: Mapping[str, ContextItem],
        claims: Sequence[ClaimOut],
        tabelas: Iterable[Any],
    ) -> list[Citation]:
        usadas = _unicos(
            [r for c in claims for r in c.citacoes]
            + [r for t in tabelas for refs in t.citacoes_por_linha for r in refs]
        )
        citacoes: list[Citation] = []
        for consulta in executadas:
            props: dict[str, JsonValue] = {"ferramenta": consulta.ferramenta,
                                           "linhas": len(consulta.linhas)}  # fmt: skip
            if consulta.derivacao:
                props["derivacao"] = consulta.derivacao
            citacoes.append(Citation(ref=consulta.ref, label=CONSULTA, props=props))
        for ref in usadas:
            item = itens.get(ref)
            if item is None:
                continue
            citacoes.append(
                Citation(
                    ref=ref,
                    label=item.label,
                    status=item.status if item.status in ("aprovado", "proposto") else None,
                    origem=item.origem if item.origem in _ORIGENS else None,  # type: ignore[arg-type]
                    texto=item.texto,
                    props=item.props,
                )
            )
        return citacoes

    @staticmethod
    def _texto(claims: Sequence[ClaimOut], tabelas: Sequence[Any]) -> str:
        prosa = " ".join(c.texto for c in claims if c.origem == "llm")
        linhas = [
            f"- {c.texto}" + (" _(proposto)_" if "proposto" in c.sinalizacoes else "")
            for c in claims
            if c.origem == "codigo"
        ]
        partes = ([f"**Resumo:** {prosa}"] if prosa else []) + ["\n".join(linhas)]
        partes += [t.markdown() for t in tabelas]
        if any("proposto" in c.sinalizacoes for c in claims):
            partes.append(
                "_Itens marcados como proposto ainda não foram aprovados pelo escritório._"
            )
        return "\n\n".join(partes)

    def _abstencao(
        self,
        abstencao: _Abstencao,
        executadas: Sequence[Consulta],
        rota: Sequence[Route],
        latencia: dict[str, float],
        versao_carga: str | None,
        usos: Sequence[Usage],
    ) -> AnswerResult:
        texto = MENSAGENS[abstencao.motivo]
        if abstencao.detalhe:
            texto = f"{texto} Motivo: {abstencao.detalhe}."
        log.info("agente_abstencao", motivo=abstencao.motivo, rota=list(rota))
        return AnswerResult(
            answer=texto,
            citations=[
                Citation(
                    ref=c.ref,
                    label=CONSULTA,
                    props={"ferramenta": c.ferramenta, "linhas": len(c.linhas)},
                )
                for c in executadas
            ],
            queries=[_query_run(c) for c in executadas],
            confidence=0.0,
            route=list(rota),
            usage=_uso(usos),
            usage_calls=_chamadas(usos),
            latency_ms=latencia,
            versao_carga=versao_carga,
            agent_version=AGENT_VERSION,
            abstained=True,
            abstention_reason=abstencao.motivo,
        )

    # ------------------------------------------------------------------ eventos e cache

    async def _emitir(self, result: AnswerResult) -> AsyncIterator[AgentEvent]:
        if result.citations:
            yield CitationsEvent(citations=result.citations)
        yield VerificationEvent(
            steps=result.verification,
            confidence=result.confidence,
            confidence_components=result.confidence_components,
        )
        for i in range(0, len(result.answer), _PEDACO_TOKEN):
            yield TokenEvent(text=result.answer[i : i + _PEDACO_TOKEN])
        yield DoneEvent(result=result)

    def _usar_llm(self) -> bool:
        """Explicação gerada ligada: há gateway e EXPLICACAO_LLM=on."""
        return self._gateway is not None and self._settings.explicacao_llm == "on"

    def _explicacao_disponivel(self) -> bool:
        return self._usar_llm() and not self._disjuntor.aberto()

    async def _reemitir(
        self, entrada: EntradaCache, latencia: dict[str, float]
    ) -> AsyncIterator[AgentEvent]:
        """Acerto de cache: a evidência vale (a chave inclui `versao_carga`); consumo é o atual.

        Sem chamada nova ao LLM no acerto, o `usage` é zero (ADR 0002, seção 7): o consumo da
        resposta original fica na auditoria da requisição de origem (`origin_request_id`).
        """
        result = entrada.result.model_copy(
            update={
                "cache": CacheInfo(hit=True, origin_request_id=entrada.request_id),
                "latency_ms": dict(latencia),
                "usage": UsageSummary(),
                "usage_calls": [],
            }
        )
        async for evento in self._emitir(result):
            yield evento

    def _chave(self, pergunta: str, versao_carga: str | None) -> str | None:
        # Sem versão de carga não há como invalidar: não usa cache.
        if versao_carga is None:
            return None
        return cache_respostas.chave(
            pergunta,
            versao_carga=versao_carga,
            agent_version=AGENT_VERSION,
            prompt_versions=PROMPT_VERSIONS if self._usar_llm() else {},
            build=self._settings.git_commit,
        )

    async def _ler_versao_carga(self) -> str | None:
        """`versao_carga` dos nós de controle (um por grafo), lida no máximo a cada 60 s."""
        agora = self._relogio()
        if self._versao_carga is not None and agora - self._versao_carga[0] < _VERSAO_CARGA_TTL_S:
            return self._versao_carga[1]
        try:
            registros = await self._grafo.read(
                "MATCH (c:CargaControle) RETURN c.id AS id, c.versao_carga AS versao ORDER BY id",
                timeout_s=self._settings.agent_query_timeout_s,
            )
        except Exception as exc:
            log.warning("versao_carga_indisponivel", error_type=type(exc).__name__)
            return None
        partes = [f"{r['id']}={r['versao']}" for r in registros if r["versao"]]
        versao = ";".join(partes) or None
        self._versao_carga = (agora, versao)
        return versao

    def _em_segundo_plano(self, coro: Any) -> None:
        tarefa: asyncio.Task[None] = asyncio.create_task(coro)
        self._tarefas.add(tarefa)
        tarefa.add_done_callback(self._tarefas.discard)

    async def aguardar_segundo_plano(self) -> None:
        """Para testes e desligamento: espera gravações pendentes."""
        if self._tarefas:
            await asyncio.gather(*self._tarefas, return_exceptions=True)


def _strings(valor: object) -> Iterator[str]:
    if isinstance(valor, str):
        yield valor
    elif isinstance(valor, Mapping):
        for k, v in valor.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(valor, list | tuple):
        for v in valor:
            yield from _strings(v)


def _tem_cpf(texto: str, *partes: Sequence[BaseModel]) -> bool:
    """CPF em claro no texto ou em qualquer string dos modelos que vão para eventos e cache."""
    return contem_cpf(texto) or any(
        contem_cpf(s)
        for parte in partes
        for m in parte
        for s in _strings(m.model_dump(mode="json"))
    )


_LIMITE = "não consegui interpretar o limite numérico da pergunta"


def _linhas_mostradas(
    resultado: ResultadoFerramenta, executadas: Sequence[Consulta]
) -> list[Mapping[str, JsonValue]]:
    """Linhas das consultas que os fatos mostram (pelos valores citados com `linha`)."""
    por_ref = {c.ref: c for c in executadas}
    vistas: dict[tuple[str, int], Mapping[str, JsonValue]] = {}
    for fato in resultado.fatos:
        for v in fato.valores:
            consulta = por_ref.get(v.ref)
            if v.linha is not None and consulta is not None and v.linha < len(consulta.linhas):
                vistas.setdefault((v.ref, v.linha), consulta.linhas[v.linha])
    return list(vistas.values())


def _conferir_limite(
    filtros: Sequence[FiltroNumerico],
    resultado: ResultadoFerramenta,
    executadas: Sequence[Consulta],
) -> tuple[VerificationStep, "_Abstencao | None"]:
    """Cada linha mostrada satisfaz cada limite da pergunta? Senão, abstenção (nunca ranking)."""
    conferencias = conferir(filtros, _linhas_mostradas(resultado, executadas))
    violadas = [c for c in conferencias if c.coluna is not None and c.violacoes]
    sem_coluna = [c for c in conferencias if c.coluna is None]
    trechos = ", ".join(f"“{c.filtro.trecho}”" for c in conferencias)
    if violadas:
        c = violadas[0]
        detalhe = (f"{len(c.violacoes)} linha(s) não atendem {c.filtro.trecho!r} "
                   f"({', '.join(c.violacoes[:5])})")  # fmt: skip
        passo = VerificationStep(camada=1, regra="limite_da_pergunta", ok=False, detalhe=detalhe)
        return passo, _Abstencao("numero_divergente", f"{_LIMITE} ({detalhe})")
    if sem_coluna:
        detalhe = (f"não tenho uma métrica de {sem_coluna[0].filtro.substantivo} para aplicar "
                   f"esse limite ({sem_coluna[0].filtro.trecho!r})")  # fmt: skip
        passo = VerificationStep(camada=1, regra="limite_da_pergunta", ok=False, detalhe=detalhe)
        return passo, _Abstencao("nao_sustentada", f"{_LIMITE} ({detalhe})")
    passo = VerificationStep(camada=1, regra="limite_da_pergunta", ok=True,
                             detalhe=f"todas as linhas atendem {trechos}")  # fmt: skip
    return passo, None


_MARGEM_EMISSAO_S = 0.3  # tempo reservado para emitir a resposta depois da explicação


def _explicacao_descartada() -> VerificationStep:
    return VerificationStep(
        camada=1, regra="explicacao", ok=True,
        detalhe=DETALHE_DESCARTADA,
    )  # fmt: skip


def _chamadas(usos: Sequence[Usage]) -> list[CallUsage]:
    """As chamadas desta resposta, uma a uma e sem conteúdo (telemetria do #202)."""
    return [
        CallUsage(
            kind=u.kind, model=u.model, prompt_id=u.prompt_id, prompt_version=u.prompt_version,
            input_tokens=u.input_tokens, cached_input_tokens=u.cached_input_tokens,
            output_tokens=u.output_tokens, cost_usd=u.cost_usd, latency_ms=u.latency_ms,
            cached=u.cached, attempts=u.attempts, error=u.error,
        )
        for u in usos
    ]  # fmt: skip


def _uso(usos: Sequence[Usage]) -> UsageSummary:
    """Consumo das chamadas de LLM desta resposta, somado por modelo (custo None se sem preço)."""
    por_modelo: dict[str, list[Usage]] = {}
    for u in usos:
        por_modelo.setdefault(u.model, []).append(u)
    return UsageSummary.of(
        ModelUsage(
            model=modelo,
            calls=sum(1 for u in lista if not u.cached),
            input_tokens=sum(u.input_tokens for u in lista),
            cached_input_tokens=sum(u.cached_input_tokens for u in lista),
            output_tokens=sum(u.output_tokens for u in lista),
            cost_usd=None if any(u.cost_usd is None for u in lista)
            else sum(u.cost_usd or 0.0 for u in lista),
        )
        for modelo, lista in por_modelo.items()
    )  # fmt: skip


def _refs_usadas(resultado: ResultadoFerramenta) -> list[str]:
    return _unicos(
        [r for f in resultado.fatos for r in f.citacoes]
        + [r for t in resultado.tabelas for refs in t.citacoes_por_linha for r in refs]
    )


def _natureza(citacoes: Sequence[str]) -> Natureza:
    labels = {r.split(":", 1)[0] for r in citacoes}
    if "Interpretacao" in labels:
        return "interpretacao_escritorio"
    if "Dispositivo" in labels:
        return "norma"
    return "fato_grafo"


def _query_run(consulta: Consulta) -> QueryRun:
    return QueryRun(
        ref=consulta.ref,
        rota=consulta.rota,
        ferramenta=consulta.ferramenta,
        cypher=consulta.cypher,
        params=consulta.params,
        filtros=consulta.filtros,
        derivacao=consulta.derivacao,
        linhas=len(consulta.linhas),
        truncado=consulta.truncado,
        latency_ms=consulta.latency_ms,
    )
