"""Agente de respostas (ADR 0002): roteador por regras, ferramentas determinísticas e, para a
pergunta aberta que nenhuma regra reconhece, a rota vetorial.

Pipeline curto e previsível: PII na entrada → regras → ferramenta ou busca → resolvedor de refs →
camada 1 determinística → explicação, do cache ou gerada → eventos. Os fatos saem prontos do
código (`origem = codigo`): da consulta, na ferramenta; do texto literal da fonte, na rota
vetorial. O LLM só explica os fatos da ferramenta e aponta o texto da fonte. Quando a explicação
ainda vai ser gerada, os fatos saem antes dela (#198). Na dúvida, abstém-se com motivo tipado.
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
from dataclasses import replace
from typing import Any, get_args

from neo4j.exceptions import Neo4jError
from pydantic import BaseModel, JsonValue, SecretStr

from irpf_ai.agents.answer import ano
from irpf_ai.agents.answer import cache as cache_explicacao
from irpf_ai.agents.answer.cache import LEITURA_S, CacheExplicacao, ExplicacaoGuardada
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
    ha_tempo,
    omitida,
)
from irpf_ai.agents.answer.router import Decisao, cita_contribuinte, rotear
from irpf_ai.agents.answer.routes import vetorial
from irpf_ai.agents.answer.routes.ferramentas import FERRAMENTAS, declaracao
from irpf_ai.agents.answer.routes.ferramentas.comum import PROPOSTO
from irpf_ai.agents.answer.routes.tools import (
    Ferramenta,
    ParametroInvalidoError,
    ResultadoFerramenta,
)
from irpf_ai.agents.answer.schema import CONSULTA
from irpf_ai.agents.composicao import compor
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
    FactsEvent,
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
from irpf_ai.core.security import pseudonimizar_texto, resta_cpf_em_claro
from irpf_ai.llm import LLMError, LLMGateway, LLMTimeoutError, Usage, track_usage
from irpf_ai.llm.disjuntor import Bilhete, Disjuntor, disjuntor_do_provedor
from irpf_ai.pipelines.embeddings import TextoComCpfError

log = get_logger("irpf_ai.agents.answer")

# Suba em todo PR que mude roteamento ou verificação. O commit do build também entra na chave
# do cache, então um deploy nunca serve explicação escrita por código anterior.
AGENT_VERSION = "respostas-0.19"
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
    """`passos`: a trilha até ali. `propostas` e `citacoes`: o que se achou e não pode embasar."""

    def __init__(
        self,
        motivo: AbstentionReason,
        detalhe: str | None = None,
        *,
        passos: Sequence[VerificationStep] = (),
        propostas: Sequence[ClaimOut] = (),
        citacoes: Sequence[Citation] = (),
    ) -> None:
        super().__init__(motivo)
        self.motivo = motivo
        self.detalhe = detalhe
        self.passos = passos
        self.propostas = propostas
        self.citacoes = citacoes


class AgenteRespostas:
    """Implementa `AnswerAgent` (contrato do #6)."""

    def __init__(
        self,
        grafo: GraphReader,
        settings: Settings,
        *,
        cache: CacheExplicacao | None = None,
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
        cache = CacheInfo()
        nova: tuple[str, ExplicacaoGuardada] | None = None  # a explicação a guardar, com a chave
        adiantado = False  # os fatos já saíram, antes da explicação
        nota_do_ano: str | None = None  # o ano-calendário usado, que a abstenção também diz

        def marcar(etapa: str, desde: float) -> float:
            agora = self._relogio()
            latencia[etapa] = round((agora - desde) * 1000, 1)
            return agora

        try:
            # Na pergunta, o CPF mal digitado também conta: ele não vira pseudônimo e iria em claro ao
            # modelo. No histórico, não: a conversa ficaria presa por um erro de digitação antigo.
            if resta_cpf_em_claro(request.question) or any(
                contem_cpf(t.content) for t in request.history
            ):
                raise _Abstencao("entrada_com_pii")

            yield StatusEvent(stage="roteando")
            t = self._relogio()
            decisao = rotear(request.question)
            t = marcar("roteamento", t)
            filtros: list[FiltroNumerico] = []
            if decisao is None:
                # Nenhuma regra decidiu: daqui em diante quem responde é a rota vetorial. O limite
                # numérico da pergunta aberta é do caso, e não um filtro de consulta.
                if not self._usar_vetor(request.question):
                    raise _Abstencao("sem_contexto")
            elif decisao.fora_de_escopo:
                raise _Abstencao("fora_de_escopo")
            elif decisao.motivo is not None:
                raise _Abstencao("sem_contexto", decisao.motivo)
            elif decisao.ferramenta not in self._ferramentas:
                raise _Abstencao("sem_contexto")
            # Limite numérico que não virou filtro ("mais de alguns ativos"): prefere abster a
            # responder como se não houvesse limite.
            elif soltos := quantificadores_soltos(request.question):
                raise _Abstencao("nao_sustentada", f"{_LIMITE} (“{soltos[0]}”)")
            else:
                filtros = extrair_filtros(request.question)

            versao_carga = await self._com_prazo(self._ler_versao_carga(), request.deadline)
            rota = ["vetorial" if decisao is None else "ferramenta"]
            yield StatusEvent(stage="consultando_grafo", route=rota[0])
            busca: vetorial.ResultadoBusca | None = None
            if decisao is None:
                busca = await self._buscar(request, consultas, usos)
                resultado = busca.resultado
            else:
                resultado, nota_do_ano = await self._rodar(decisao, consultas, request)
            t = marcar(rota[0], t)
            if resultado.vazio:
                if busca is not None:
                    raise _Abstencao("sem_contexto", resultado.vazio_motivo, passos=busca.passos)
                raise _Abstencao("consulta_vazia", resultado.vazio_motivo)

            yield StatusEvent(stage="verificando")
            itens = await self._resolver(resultado, request.deadline)
            literal: VerificationStep | None = None
            if busca is not None:
                # A última leitura: daqui até a resposta não há mais espera.
                citadas = [t.ref for t in busca.citados]
                relidos = await self._com_prazo(
                    vetorial.reler(consultas, citadas), request.deadline
                )
                literal = vetorial.citacao_literal(busca, relidos)
            t = marcar("resolucao", t)
            claims, componentes = self._afirmacoes(resultado, itens)
            # Na rota vetorial, o proposto sai sinalizado e nunca é a base: só o aprovado conta.
            base = [c for c in claims if busca is None or PROPOSTO not in c.sinalizacoes]
            confianca = componentes["min"] = _menor_confianca(base)
            tabelas = [Tabela.model_validate(t.model_dump()) for t in resultado.tabelas]
            citacoes = self._citacoes(consultas.itens, itens, claims, tabelas)
            texto = compor(claims, tabelas)
            # CPF em QUALQUER campo que sairia (texto, afirmações, tabelas, citações), antes do
            # primeiro evento com conteúdo e da gravação no cache.
            com_cpf = _tem_cpf(texto, claims, tabelas, citacoes)
            passos, falha = self._camada_1(
                resultado, consultas.itens, itens, literal=literal, com_cpf=com_cpf
            )
            if filtros:
                passo, falha_limite = _conferir_limite(filtros, resultado, consultas.itens)
                passos.append(passo)
                if falha_limite is not None and falha is None:
                    marcar("verificacao", t)
                    raise falha_limite
            t = marcar("verificacao", t)
            if falha is not None:
                detalhe = _DADOS_COM_CPF if com_cpf else None
                if busca is not None and falha == "citacao_invalida":
                    detalhe = _FONTE_MUDOU
                raise _Abstencao(falha, detalhe, passos=passos)
            if busca is not None:
                passos += busca.passos
                if not base:
                    raise _Abstencao(
                        "fonte_nao_aprovada", passos=passos, propostas=claims, citacoes=citacoes
                    )
            if confianca < self._settings.agent_confidence_threshold:
                raise _Abstencao("nao_sustentada")
            # Última guarda antes de qualquer evento com conteúdo: a trilha também sai. Daqui em
            # diante a resposta não vira abstenção, porque os fatos podem já estar na tela.
            if _tem_cpf("", passos):
                raise _Abstencao("entrada_com_pii", _DADOS_COM_CPF)
            latencia["fatos"] = round((self._relogio() - inicio) * 1000, 1)

            # Explicação gerada (opcional): só depois que os fatos passaram na verificação. As
            # frases aprovadas pelas camadas 1 e 2 entram antes dos fatos; as reprovadas saem.
            # Na rota vetorial não há: a citação literal já é o texto da fonte. Também não há quando
            # a resposta precisa abrir com um aviso.
            prompt_versions = {} if busca is None else dict(vetorial.PROMPT_VERSIONS)
            if busca is None and not resultado.abre_com_aviso and self._usar_llm():
                explicaveis = [
                    c for c, f in zip(claims, resultado.fatos, strict=True) if f.explicavel
                ]
                chave = self._chave(request.question, explicaveis)
                guardada = await self._ler_explicacao(chave, request.deadline)
                t = marcar("cache", t)
                if guardada is not None:
                    cache = CacheInfo(hit=True, origin_request_id=guardada.request_id)
                    explicacao = ResultadoExplicacao(
                        guardada.claims, guardada.passos, guardada.componentes,
                        prompt_versions=dict(PROMPT_VERSIONS),
                    )  # fmt: skip
                else:
                    bilhete: Bilhete | None = None
                    if not self._disjuntor.aberto():
                        if ha_tempo(self._restante_para_o_llm(request)):
                            # Os fatos não esperam pela explicação. Se já não há tempo para ela, o
                            # `done` vem em seguida, e a tela não reserva o espaço do resumo.
                            for evento in _abertura(citacoes, passos, confianca, componentes):
                                yield evento
                            yield FactsEvent(claims=claims, tables=tabelas)
                            adiantado = True
                            yield StatusEvent(stage="gerando")
                        # O bilhete é pedido DEPOIS do yield: se o disjuntor abriu enquanto esta
                        # resposta estava suspensa, ela não chama o LLM.
                        bilhete = self._disjuntor.permitir()
                    explicacao = await self._explicar(request, explicaveis, bilhete)
                    if bilhete is not None:
                        marcar("explicacao", t)
                        latencia["camada_1_explicacao"] = round(explicacao.camada_1_ms, 2)
                usos, prompt_versions = explicacao.usos, explicacao.prompt_versions
                com_prosa = [*explicacao.claims, *claims]
                texto_com_prosa = compor(com_prosa, tabelas)
                if _tem_cpf(texto_com_prosa, com_prosa, explicacao.passos):
                    # Defesa: a camada 1 já reprova CPF na frase. Se escapar, sai a explicação
                    # inteira (sem copiar nada dela para a trilha) e ficam os fatos.
                    explicacao = replace(
                        explicacao, claims=[], passos=[_explicacao_descartada()], componentes={}
                    )
                else:
                    claims, texto = com_prosa, texto_com_prosa
                passos += explicacao.passos
                componentes |= explicacao.componentes
                # Cada frase que ficou já passou no limiar; o mínimo é recalculado com elas.
                confianca = componentes["min"] = _menor_confianca(claims)
                # O que faltou por causa passageira (LLM indisponível, disjuntor aberto, sem tempo)
                # não é guardado: a próxima pergunta tenta de novo. Frase reprovada é decisão.
                if guardada is None and not explicacao.transitoria:
                    nova = chave, ExplicacaoGuardada(
                        request_id=request.request_id, claims=explicacao.claims,
                        passos=explicacao.passos, componentes=explicacao.componentes,
                    )  # fmt: skip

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
                cache=cache,
            )
        except _Abstencao as abstencao:
            latencia["total"] = round((self._relogio() - inicio) * 1000, 1)
            result = self._abstencao(
                abstencao, consultas.itens, rota, latencia, versao_carga, usos, nota_do_ano
            )

        # Agendada ANTES de emitir: quem consome fecha o gerador ao receber o `done` (#43).
        if nova is not None and self._cache is not None:
            self._em_segundo_plano(self._cache.gravar(*nova))
        async for evento in self._emitir(result, adiantado=adiantado):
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

    def _restante_para_o_llm(self, request: AnswerRequest) -> float:
        return request.deadline - self._relogio() - _MARGEM_EMISSAO_S

    async def _rodar(
        self, decisao: Decisao, consultas: Consultas, request: AnswerRequest
    ) -> tuple[ResultadoFerramenta, str | None]:
        """O resultado e a frase que diz o ano-calendário, se a ferramenta usa um."""
        assert decisao.ferramenta is not None  # noqa: S101 - garantido pelo chamador
        restante = request.deadline - self._relogio()
        if restante <= 0:
            raise _Abstencao("prazo_esgotado")
        consultas.timeout_s = min(consultas.timeout_s, restante)
        try:
            async with asyncio.timeout(restante):
                if decisao.por_dossie:
                    return await self._comparar(decisao, consultas, request)
                return await ano.rodar(
                    self._ferramentas[decisao.ferramenta], consultas, decisao.params, request,
                    padrao=self._settings.ano_calendario_padrao,
                )  # fmt: skip
        except ParametroInvalidoError as exc:
            raise _Abstencao("sem_contexto", str(exc)) from exc
        except ano.AnoIndefinidoError as exc:
            raise _Abstencao("nao_sustentada", str(exc)) from exc
        except TimeoutError as exc:
            raise _Abstencao("prazo_esgotado") from exc

    async def _comparar(
        self, decisao: Decisao, consultas: Consultas, request: AnswerRequest
    ) -> tuple[ResultadoFerramenta, str | None]:
        """Uma chamada da ferramenta por dossiê, no máximo `_MAX_DOSSIES` (#353). O dossiê que não
        responde para a comparação: a resposta diz qual e por quê."""
        assert decisao.ferramenta is not None  # noqa: S101 - garantido pelo chamador
        if len(decisao.por_dossie) > _MAX_DOSSIES:
            raise _Abstencao(
                "sem_contexto", f"compare no máximo {_MAX_DOSSIES} dossiês por pergunta"
            )
        ferramenta = self._ferramentas[decisao.ferramenta]
        partes = []
        for dossie in decisao.por_dossie:
            parte, _ = await ano.rodar(
                ferramenta, consultas, {**decisao.params, "dossie": dossie}, request,
                padrao=self._settings.ano_calendario_padrao, um_dossie=False,
            )  # fmt: skip
            if parte.vazio:
                return parte, None
            partes.append(parte)
        return declaracao.comparar(partes, str(decisao.params.get("quadro", ""))), None

    async def _buscar(
        self, request: AnswerRequest, consultas: Consultas, usos: list[Usage]
    ) -> vetorial.ResultadoBusca:
        """A rota vetorial. O consumo vai para `usos` mesmo quando ela para no meio."""
        # Pedido depois do `yield`, como na explicação: o disjuntor pode ter aberto na espera.
        bilhete = self._disjuntor.permitir()
        if self._gateway is None or bilhete is None:
            raise _Abstencao("sem_contexto", _SEM_BUSCA)
        chave = self._settings.pseudonimo_key
        restante = request.deadline - self._relogio()
        consultas.timeout_s = min(consultas.timeout_s, max(restante, 0.0))
        erro: type[LLMError] | None = None
        terminou = False
        with track_usage() as uso:
            try:
                busca = await self._com_prazo(
                    vetorial.buscar(
                        self._gateway,
                        consultas,
                        pergunta=request.question,
                        pseudonimizar=lambda texto: pseudonimizar_texto(texto, chave),
                        restante_s=lambda: self._restante_para_o_llm(request),
                        pode_chamar=lambda: self._disjuntor.valido(bilhete),
                        cache_ttl_s=self._settings.rota_vetorial_cache_ttl_s,
                    ),
                    request.deadline,
                )
            except TextoComCpfError as exc:
                raise _Abstencao("entrada_com_pii") from exc
            except (LLMError, Neo4jError) as exc:
                # Neo4jError: índice vetorial ausente ou consulta lenta demais. Grafo fora do ar
                # segue como nas ferramentas: erro da requisição.
                log.warning("busca_vetorial_indisponivel", error_type=type(exc).__name__)
                erro = type(exc) if isinstance(exc, LLMError) else None
                if isinstance(exc, LLMTimeoutError):
                    raise _Abstencao("prazo_esgotado") from exc
                raise _Abstencao("sem_contexto", _SEM_BUSCA) from exc
            else:
                terminou = True
                return busca
            finally:
                usos.extend(uso.calls)
                if terminou or erro is not None:
                    # O que veio do cache (o vetor, as leituras) não diz nada do provedor.
                    chamou = any(not u.cached for u in uso.calls)
                    self._disjuntor.concluir(bilhete, chamou=chamou, erro=erro)
                else:  # parou por outro motivo: defeito nosso, grafo, prazo ou desistência
                    self._disjuntor.devolver(bilhete)

    async def _ler_explicacao(self, chave: str, deadline: float) -> ExplicacaoGuardada | None:
        if self._cache is None:
            return None
        restante = deadline - self._relogio()
        return await self._cache.ler(chave, timeout_s=min(LEITURA_S, restante))

    async def _explicar(
        self, request: AnswerRequest, fatos: Sequence[ClaimOut], bilhete: Bilhete | None
    ) -> ResultadoExplicacao:
        """Gera e confere a explicação. Sem bilhete, o disjuntor está aberto: nem tenta."""
        if self._gateway is None or bilhete is None:
            return ResultadoExplicacao(passos=[omitida("em_pausa")], transitoria=True)
        explicacao: ResultadoExplicacao | None = None
        try:
            explicacao = await explicar(
                self._gateway,
                pergunta=request.question,
                fatos=fatos,
                restante_s=lambda: self._restante_para_o_llm(request),
                limiar=self._settings.agent_confidence_threshold,
                pode_chamar=lambda: self._disjuntor.valido(bilhete),
            )
            return explicacao
        finally:
            # Sempre devolve o bilhete (inclusive se a resposta foi cancelada): a sonda do
            # meio-aberto não pode ficar presa.
            if explicacao is None or explicacao.defeito:
                self._disjuntor.devolver(bilhete)
            else:
                chamou = bool(explicacao.usos) or explicacao.erro is not None
                self._disjuntor.concluir(bilhete, chamou=chamou, erro=explicacao.erro)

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
        literal: VerificationStep | None,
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
            literal or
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
        elif literal is not None and not literal.ok:
            falha = "citacao_invalida"
        elif com_cpf:
            falha = "entrada_com_pii"
        return passos, falha

    @staticmethod
    def _afirmacoes(
        resultado: ResultadoFerramenta, itens: Mapping[str, ContextItem]
    ) -> tuple[list[ClaimOut], dict[str, float]]:
        """Fatos do código viram afirmações: s e f do fato (1,0 nas ferramentas), p = 0,9 se há
        proposta.

        Proposta é um item citado com status `proposto` OU a sinalização da própria ferramenta,
        que enxerga o status das relações (ex.: EXIGE proposta entre nós aprovados).
        """
        claims: list[ClaimOut] = []
        componentes: dict[str, float] = {}
        for i, fato in enumerate(resultado.fatos):
            citacoes = _unicos(fato.citacoes)
            proposto = PROPOSTO in fato.sinalizacoes or any(
                itens[r].status == PROPOSTO for r in citacoes if r in itens
            )
            p = 0.9 if proposto else 1.0
            sinais = sorted({*fato.sinalizacoes, *([PROPOSTO] if proposto else [])})
            claims.append(
                ClaimOut(texto=fato.texto, citacoes=citacoes,
                         natureza=fato.natureza or _natureza(citacoes), origem="codigo",
                         confianca=round(fato.s * fato.f * p, 4), sinalizacoes=sinais)
            )  # fmt: skip
            componentes |= {f"c{i}.s": fato.s, f"c{i}.f": fato.f, f"c{i}.p": p}
        return claims, componentes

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

    def _abstencao(
        self,
        abstencao: _Abstencao,
        executadas: Sequence[Consulta],
        rota: Sequence[Route],
        latencia: dict[str, float],
        versao_carga: str | None,
        usos: Sequence[Usage],
        nota: str | None = None,
    ) -> AnswerResult:
        texto = MENSAGENS[abstencao.motivo]
        if abstencao.detalhe:
            texto = f"{texto} Motivo: {abstencao.detalhe}."
        if nota is not None:
            texto = f"{texto} {nota}"
        # Sem markdown: a tela mostra a abstenção como texto corrido.
        texto = "\n\n".join([texto, *(f"{_NAO_APROVADO}: {c.texto}" for c in abstencao.propostas)])
        if _tem_cpf(texto, abstencao.passos, abstencao.propostas, abstencao.citacoes):
            # Nada do que se achou sai, nem a trilha: a ref que falhou leva o id do nó, e o CPF pode
            # estar nele.
            log.warning("abstencao_com_cpf", motivo=abstencao.motivo)
            segura = _Abstencao("entrada_com_pii", _DADOS_COM_CPF)
            return self._abstencao(segura, executadas, rota, latencia, versao_carga, usos)
        log.info("agente_abstencao", motivo=abstencao.motivo, rota=list(rota))
        return AnswerResult(
            answer=texto,
            claims=list(abstencao.propostas),
            citations=list(abstencao.citacoes)
            or [
                Citation(
                    ref=c.ref,
                    label=CONSULTA,
                    props={"ferramenta": c.ferramenta, "linhas": len(c.linhas)},
                )
                for c in executadas
            ],
            queries=[_query_run(c) for c in executadas],
            verification=list(abstencao.passos),
            confidence=0.0,
            route=list(rota),
            usage=_uso(usos),
            usage_calls=_chamadas(usos),
            latency_ms=latencia,
            # A abstenção também pode ser decisão do modelo: a auditoria diz de qual prompt.
            prompt_versions={u.prompt_id: u.prompt_version or "" for u in usos if u.prompt_id},
            versao_carga=versao_carga,
            agent_version=AGENT_VERSION,
            abstained=True,
            abstention_reason=abstencao.motivo,
        )

    # ------------------------------------------------------------------ eventos e cache

    async def _emitir(
        self, result: AnswerResult, *, adiantado: bool = False
    ) -> AsyncIterator[AgentEvent]:
        if not adiantado:
            for evento in _abertura(
                result.citations,
                result.verification,
                result.confidence,
                result.confidence_components,
            ):
                yield evento
        for i in range(0, len(result.answer), _PEDACO_TOKEN):
            yield TokenEvent(text=result.answer[i : i + _PEDACO_TOKEN])
        yield DoneEvent(result=result)

    def _usar_llm(self) -> bool:
        """Explicação gerada ligada: há gateway e EXPLICACAO_LLM=on."""
        return self._gateway is not None and self._settings.explicacao_llm == "on"

    def _usar_vetor(self, pergunta: str) -> bool:
        """Rota vetorial ligada, configurada, e a pergunta não é sobre um contribuinte."""
        return (
            self._gateway is not None
            and self._settings.rota_vetorial == "on"
            and bool(self._settings.openai_embedding_model)
            and not cita_contribuinte(pergunta)
        )

    def _chave(self, pergunta: str, fatos: Sequence[ClaimOut]) -> str:
        return cache_explicacao.chave(
            pergunta,
            fatos,
            modelo=self._settings.openai_model_fast,
            limiar=self._settings.agent_confidence_threshold,
            agent_version=AGENT_VERSION,
            prompt_versions=PROMPT_VERSIONS,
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
    """CPF em claro, mesmo com o dígito errado, no texto ou em qualquer string dos modelos que vão
    para eventos e cache."""
    return resta_cpf_em_claro(texto) or any(
        resta_cpf_em_claro(s)
        for parte in partes
        for m in parte
        for s in _strings(m.model_dump(mode="json"))
    )


_LIMITE = "não consegui interpretar o limite numérico da pergunta"
_MAX_DOSSIES = 4  # dossiês por comparação: uma chamada da ferramenta para cada (#353)
_SEM_BUSCA = "não consegui consultar os textos de orientação agora"
_FONTE_MUDOU = "a fonte mudou enquanto eu respondia; pergunte de novo"
_DADOS_COM_CPF = "os dados encontrados contêm um CPF em claro"
_NAO_APROVADO = "Texto proposto, que o escritório ainda não aprovou"


def _menor_confianca(claims: Sequence[ClaimOut]) -> float:
    return min((c.confianca or 0.0 for c in claims), default=0.0)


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


def _abertura(
    citacoes: list[Citation],
    passos: list[VerificationStep],
    confianca: float,
    componentes: dict[str, float],
) -> Iterator[AgentEvent]:
    """O que sai antes do conteúdo: as citações e a verificação."""
    if citacoes:
        yield CitationsEvent(citations=citacoes)
    yield VerificationEvent(steps=passos, confidence=confianca, confidence_components=componentes)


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
