"""A rota vetorial ligada ao agente (#200): só pergunta aberta chega nela, o proposto nunca embasa e
nenhuma falha dela vira erro para o usuário. Textos sintéticos."""

import asyncio
import time
from collections.abc import Mapping, Sequence
from typing import Any, LiteralString

import pytest
from neo4j import Record
from neo4j.exceptions import ClientError

from irpf_ai.agents.answer import agent
from irpf_ai.agents.answer.agent import AgenteRespostas
from irpf_ai.agents.answer.cache import CacheRespostas
from irpf_ai.agents.answer.routes import vetorial
from irpf_ai.agents.contract import AnswerResult, StatusEvent
from irpf_ai.agents.interno import OMITIDO, sem_texto_interno
from irpf_ai.core.config import Settings
from irpf_ai.core.security import pseudonimizar_texto
from irpf_ai.llm import (
    EmbeddingResult,
    LLMError,
    LLMQuotaError,
    LLMSchemaError,
    LLMTimeoutError,
    Usage,
)
from irpf_ai.llm.fake import FakeLLMGateway, FakeResponse
from irpf_ai.llm.usage import record_usage
from tests.unit.agents.test_agente import (
    CPF_SINTETICO,
    PERGUNTA,
    FerramentaFalsa,
    GrafoFalso,
    RedisFalso,
    requisicao,
    resultado,
    rodar,
)
from tests.unit.agents.test_vetorial import JUIZ, SELECAO, aprova_tudo, no, pareceres, selecao

ABERTA = "Posso deduzir a despesa sintética?"
RECEITA = "Dispositivo:rfb:perguntao-2026:q375"
INTERNO = "Dispositivo:cp:manual:q8"
SEM_BUSCA = "não consegui consultar os textos de orientação agora"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"openai_embedding_model": "modelo-de-vetores"})


def interno(**campos: Any) -> dict[str, Any]:
    """Um texto do manual do escritório, ainda proposto."""
    base = {"id": "cp:manual:q8", "tipo": "manual_interno", "titulo": "Manual do escritório",
            "versao": None, "elos": ["aprovado", "proposto"], "score": 0.88}  # fmt: skip
    linha = no(8, "Peça o recibo sintético.", **{**base, **campos})
    linha["fonte"]["id"] = "cp:manual"
    return linha


class GrafoVetorial(GrafoFalso):
    """A busca devolve `nos`; o resolvedor relê os mesmos nós, salvo o que `depois` trocar."""

    def __init__(
        self,
        nos: Sequence[dict[str, Any]],
        *,
        depois: Mapping[str, Mapping[str, Any]] | None = None,
        falha: Exception | None = None,
        **kw: Any,
    ) -> None:
        props: dict[str, dict[str, Any]] = {}
        status: dict[str, str] = {}
        for linha in nos:
            for label, campo in (("Dispositivo", "dispositivo"), ("Fonte", "fonte")):
                props[f"{label}:{linha[campo]['id']}"] = linha[campo]
            status[f"Dispositivo:{linha['dispositivo']['id']}"] = (
                "proposto" if "proposto" in linha["elos"] else "aprovado"
            )
        for ref, campos in (depois or {}).items():
            props[ref] = {**props[ref], **campos}
        super().__init__(props_extra=props, status={**status, **kw.pop("status", {})}, **kw)
        self.nos = list(nos)
        self.falha = falha
        self.buscas = 0
        self.prazos: list[float] = []  # o limite que cada busca levou ao banco

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Record]:
        if "trecho_embedding" not in cypher:
            return await super().read(cypher, params, timeout_s=timeout_s)
        self.buscas += 1
        self.prazos.append(timeout_s or 0.0)
        if self.falha is not None:
            raise self.falha
        return [Record(linha.items()) for linha in self.nos]


class Gateway(FakeLLMGateway):
    """Como o de verdade: a chamada que falha também registra o consumo, com a classe do erro."""

    async def generate_structured(self, **args: Any) -> Any:
        try:
            return await super().generate_structured(**args)
        except LLMError as exc:
            uso = {"prompt_id": args["prompt"].id, "error": type(exc).__name__}
            record_usage(Usage(kind="structured", model="fake", cost_usd=0.0, **uso))
            raise


def fake(escolha: FakeResponse | None = None, juiz: FakeResponse = aprova_tudo) -> Gateway:
    escolha = selecao("A") if escolha is None else escolha
    return Gateway({SELECAO: escolha, JUIZ: juiz}, embedding_dimensions=8)


def montar(settings: Settings, grafo: GrafoFalso, gateway: Any, **kw: Any) -> AgenteRespostas:
    f = FerramentaFalsa()
    return AgenteRespostas(grafo, settings, ferramentas={f.nome: f}, gateway=gateway, **kw)


async def perguntar(
    settings: Settings,
    nos: Sequence[dict[str, Any]],
    gateway: FakeLLMGateway | None = None,
    pergunta: str = ABERTA,
    **grafo: Any,
) -> AnswerResult:
    ag = montar(settings, GrafoVetorial(nos, **grafo), gateway or fake())
    return resultado(await rodar(ag, requisicao(pergunta)))


def regras(r: AnswerResult) -> list[tuple[int, str, bool]]:
    return [(p.camada, p.regra, p.ok) for p in r.verification]


# --------------------------------------------------------------------------- a resposta


async def test_pergunta_aberta_responde_com_a_citacao_literal(settings: Settings) -> None:
    gateway = fake()
    eventos = await rodar(montar(settings, GrafoVetorial([no()]), gateway), requisicao(ABERTA))

    r = resultado(eventos)
    assert not r.abstained
    assert r.answer == (
        "- Manual da Receita (IRPF 2026), pergunta 375, “Deduções > Título 375?”:  \n"
        "  “Sim, com recibo.”"
    )
    [claim] = r.claims
    assert (claim.origem, claim.natureza, claim.sinalizacoes) == ("codigo", "orientacao_receita", [])  # fmt: skip
    assert claim.citacoes == ["Consulta:1", RECEITA, "Fonte:rfb:manual"]
    assert {c.ref for c in r.citations} == set(claim.citacoes)
    assert (r.route, r.queries[0].rota, r.confidence) == (["vetorial"], "vetorial", 0.9)
    assert r.confidence_components == {"c0.s": 0.9, "c0.f": 1.0, "c0.p": 1.0, "min": 0.9}
    assert regras(r) == [
        (1, "citacao_existe", True), (1, "status_citavel", True), (1, "citacao_literal", True),
        (1, "cpf_em_claro", True), (2, "pertinencia", True),
    ]  # fmt: skip
    # O consumo é o das três chamadas, e a prosa da explicação não entra nesta rota.
    assert r.prompt_versions == vetorial.PROMPT_VERSIONS
    assert [c.prompt_id for c in r.usage_calls or []] == [None, SELECAO, JUIZ]
    assert len(gateway.calls) == 3
    assert {"vetorial", "resolucao", "verificacao", "total"} <= r.latency_ms.keys()
    assert [(e.stage, e.route) for e in eventos if isinstance(e, StatusEvent)] == [
        ("roteando", None), ("consultando_grafo", "vetorial"), ("verificando", None)
    ]  # fmt: skip


async def test_o_limite_numerico_da_pergunta_e_do_caso_e_nao_filtro_da_consulta(
    settings: Settings,
) -> None:
    pergunta = "Ganhei mais de alguns reais com a venda: preciso guardar o recibo sintético?"
    r = await perguntar(settings, [no()], pergunta=pergunta)
    assert not r.abstained


async def test_nota_media_da_busca_baixa_a_confianca(settings: Settings) -> None:
    r = await perguntar(settings, [no(score=0.75)])
    assert (r.abstained, r.confidence, r.confidence_components["c0.f"]) == (False, 0.72, 0.8)


# ---------------------------------------------------------------- aprovado e proposto


async def test_proposto_sai_sinalizado_e_nao_conta_na_confianca(settings: Settings) -> None:
    r = await perguntar(settings, [interno(score=0.75), no()])

    assert not r.abstained
    assert [(c.citacoes[1], c.sinalizacoes) for c in r.claims] == [
        (RECEITA, []), (INTERNO, ["proposto"])
    ]  # fmt: skip
    # O proposto valeria 0,648, abaixo do limiar: como não é a base, não derruba a resposta.
    assert (r.confidence, r.claims[1].confianca) == (0.9, 0.648)
    assert "\n- _(proposto)_ Manual do escritório, pergunta 8" in r.answer
    assert r.answer.endswith("ainda não foram aprovados pelo escritório._")


async def test_so_proposto_abstem_e_mostra_o_texto_sinalizado(settings: Settings) -> None:
    redis = RedisFalso()
    ag = montar(settings, GrafoVetorial([interno()]), fake(), cache=CacheRespostas(redis, ttl_s=60))
    r = resultado(await rodar(ag, requisicao(ABERTA)))
    await ag.aguardar_segundo_plano()

    assert (r.abstained, r.abstention_reason, r.confidence) == (True, "fonte_nao_aprovada", 0.0)
    assert r.answer.endswith(
        "Texto proposto, que o escritório ainda não aprovou: Manual do escritório, pergunta 8, "
        "“Deduções > Título 8?”:\n“Peça o recibo sintético.”"
    )
    [claim] = r.claims
    assert (claim.natureza, claim.sinalizacoes) == ("interpretacao_escritorio", ["proposto"])
    assert {c.ref for c in r.citations} == {"Consulta:1", INTERNO, "Fonte:cp:manual"}
    assert (1, "citacao_literal", True) in regras(r)
    assert redis.dados == {}  # abstenção não vai para o cache
    # Fora do chat privado, o texto do escritório não sai nem dentro da abstenção.
    publico = sem_texto_interno(r.model_dump(mode="json"))
    assert publico["answer"] == OMITIDO
    assert "recibo sintético" not in str(publico)


async def test_aprovado_que_virou_proposto_depois_da_busca_nao_embasa(settings: Settings) -> None:
    r = await perguntar(settings, [no()], status={RECEITA: "proposto"})
    assert r.abstention_reason == "fonte_nao_aprovada"
    assert r.claims[0].sinalizacoes == ["proposto"]


# -------------------------------------------------------------------- a verificação


@pytest.mark.parametrize(
    ("grafo", "motivo", "falhou"),
    [
        ({"depois": {RECEITA: {"texto": "375 — Título 375?\nNão, sem recibo."}}},
         "citacao_invalida", "citacao_literal"),
        ({"depois": {"Fonte:rfb:manual": {"titulo": "Manual REVOGADO"}}},
         "citacao_invalida", "citacao_literal"),
        ({"inexistentes": {RECEITA}}, "citacao_invalida", "citacao_existe"),
        ({"status": {RECEITA: "rejeitado"}}, "fonte_nao_aprovada", "status_citavel"),
        ({"status": {"Fonte:rfb:manual": "rejeitado"}}, "fonte_nao_aprovada", "status_citavel"),
    ],
)  # fmt: skip
async def test_o_que_mudou_no_grafo_depois_da_busca_derruba_a_resposta(
    settings: Settings, grafo: dict[str, Any], motivo: str, falhou: str
) -> None:
    r = await perguntar(settings, [no()], **grafo)

    assert (r.abstained, r.abstention_reason) == (True, motivo)
    assert (1, falhou, False) in regras(r)  # a trilha diz o que reprovou
    assert "Sim, com recibo." not in r.answer
    assert r.claims == []


async def test_cpf_no_texto_da_fonte_nao_sai(settings: Settings) -> None:
    corpo = f"Exemplo: o CPF {CPF_SINTETICO} da pessoa sintética."
    r = await perguntar(settings, [no(corpo=corpo)])
    assert r.abstention_reason == "entrada_com_pii"
    assert CPF_SINTETICO not in r.model_dump_json()


# ----------------------------------------------------------------- quando não responde


@pytest.mark.parametrize(
    ("escolha", "juiz", "detalhe", "passos"),
    [
        (selecao("A"), pareceres(("A", False)), True, [(2, "pertinencia", False)]),
        (selecao(situacao="mesmo_assunto"), {}, True, []),
        (selecao(situacao="outro_assunto"), {}, False, []),
        (selecao(situacao="dados_de_contribuinte"), {}, False, []),
    ],
)
async def test_sem_regra_do_caso_abstem_com_o_consumo_e_a_trilha(
    settings: Settings, escolha: Any, juiz: Any, detalhe: bool, passos: list[Any]
) -> None:
    r = await perguntar(settings, [no()], fake(escolha, juiz))

    assert (r.abstained, r.abstention_reason, r.route) == (True, "sem_contexto", ["vetorial"])
    assert ("não dão a regra do caso perguntado" in r.answer) is detalhe
    assert regras(r) == passos
    # A decisão foi do modelo: a auditoria guarda com quais prompts.
    lidos = [vetorial.PROMPT_SELECAO, *([vetorial.PROMPT_PERTINENCIA] if passos else [])]
    assert r.prompt_versions == dict(lidos)
    assert [c.prompt_id for c in r.usage_calls or []][:2] == [None, SELECAO]
    assert [q.ferramenta for q in r.queries] == ["busca_vetorial"]


@pytest.mark.parametrize(
    "pergunta",
    [
        "Quem é o contador do dossiê CT-001?",
        "Quais bens declarou a pessoa <cpf:" + "ab" * 32 + ">?",
    ],
)
async def test_pergunta_sobre_um_contribuinte_nao_chama_o_modelo(
    settings: Settings, pergunta: str
) -> None:
    gateway, grafo = fake(), GrafoVetorial([no()])
    r = resultado(await rodar(montar(settings, grafo, gateway), requisicao(pergunta)))
    assert (r.abstention_reason, r.route) == ("sem_contexto", [])
    assert (gateway.calls, grafo.buscas) == ([], 0)


async def test_cpf_mal_digitado_na_pergunta_nao_vai_ao_provedor(settings: Settings) -> None:
    """Com o dígito errado ele não vira pseudônimo: a guarda do embedding pega pelo formato."""
    gateway, grafo = fake(), GrafoVetorial([no()])
    ag = montar(settings, grafo, gateway)
    r = resultado(await rodar(ag, requisicao("Posso deduzir a despesa de 111.222.333-00?")))
    assert (r.abstention_reason, gateway.calls, grafo.buscas) == ("entrada_com_pii", [], 0)


async def test_a_pergunta_vai_pseudonimizada_mesmo_sem_a_guarda_da_entrada(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent, "contem_cpf", lambda _: False)
    gateway = fake()
    await perguntar(settings, [no()], gateway, f"Posso deduzir a despesa de {CPF_SINTETICO}?")
    pseudonimo = pseudonimizar_texto(CPF_SINTETICO, settings.pseudonimo_key)
    vetor, *leituras = gateway.calls
    assert vetor.texts == (f"Posso deduzir a despesa de {pseudonimo}?",)
    assert len(leituras) == 2
    assert CPF_SINTETICO not in str(gateway.calls)


@pytest.mark.parametrize("campo", ["rota_vetorial", "openai_embedding_model", "gateway"])
async def test_rota_desligada_ou_sem_configuracao_abstem_como_antes(
    settings: Settings, campo: str
) -> None:
    gateway, grafo = fake(), GrafoVetorial([no()])
    valor = "off" if campo == "rota_vetorial" else None
    ag = montar(settings.model_copy(update={campo: valor}), grafo,
                None if campo == "gateway" else gateway)  # fmt: skip
    r = resultado(await rodar(ag, requisicao(ABERTA)))
    assert (r.abstention_reason, r.route, r.usage_calls) == ("sem_contexto", [], [])
    assert (gateway.calls, grafo.buscas) == ([], 0)


async def test_a_ferramenta_continua_na_frente(settings: Settings) -> None:
    gateway, grafo = fake(), GrafoVetorial([no()])
    desligada = settings.model_copy(update={"explicacao_llm": "off"})
    r = resultado(await rodar(montar(desligada, grafo, gateway), requisicao(PERGUNTA)))
    assert (r.route, r.confidence) == (["ferramenta"], 1.0)
    assert (gateway.calls, grafo.buscas) == ([], 0)


async def test_a_rota_funciona_com_a_explicacao_desligada(settings: Settings) -> None:
    r = await perguntar(settings.model_copy(update={"explicacao_llm": "off"}), [no()])
    assert not r.abstained


# ---------------------------------------------------- falhas: provedor, grafo e prazo


@pytest.mark.parametrize(
    ("etapa", "erro", "motivo"),
    [
        (SELECAO, LLMTimeoutError("lento"), "prazo_esgotado"),
        (JUIZ, LLMTimeoutError("lento"), "prazo_esgotado"),
        (JUIZ, LLMSchemaError("fora do formato"), "sem_contexto"),
        (SELECAO, LLMQuotaError("sem crédito"), "sem_contexto"),
    ],
)
async def test_falha_do_provedor_vira_abstencao_com_o_consumo(
    settings: Settings, etapa: str, erro: LLMError, motivo: str
) -> None:
    gateway = fake()
    gateway.responses[etapa] = erro
    r = await perguntar(settings, [no()], gateway)

    assert (r.abstained, r.abstention_reason, r.route) == (True, motivo, ["vetorial"])
    assert (SEM_BUSCA in r.answer) is (motivo == "sem_contexto")
    assert (r.usage_calls or [])[-1].error == type(erro).__name__


async def test_cota_esgotada_abre_o_disjuntor_e_a_proxima_nem_chama(settings: Settings) -> None:
    gateway = fake(LLMQuotaError("sem crédito"))
    ag = montar(settings, GrafoVetorial([no()]), gateway)
    await rodar(ag, requisicao(ABERTA))
    chamadas = len(gateway.calls)

    r = resultado(await rodar(ag, requisicao(ABERTA)))

    assert ag._disjuntor.aberto()
    assert len(gateway.calls) == chamadas
    assert (r.abstention_reason, r.usage_calls) == ("sem_contexto", [])
    assert SEM_BUSCA in r.answer


async def test_disjuntor_conta_as_falhas_da_rota_e_o_sucesso_zera(settings: Settings) -> None:
    lenta = LLMTimeoutError("lento")
    gateway = fake(lenta)
    ag = montar(settings, GrafoVetorial([no()]), gateway)
    for escolha in (lenta, lenta, selecao("A"), lenta, lenta):
        gateway.responses[SELECAO] = escolha
        await rodar(ag, requisicao(ABERTA))
    assert not ag._disjuntor.aberto()  # 2 falhas, um sucesso, 2 falhas: nunca 3 seguidas
    await rodar(ag, requisicao(ABERTA))
    assert ag._disjuntor.aberto()


async def test_vetor_do_cache_nao_conta_como_resposta_do_provedor(settings: Settings) -> None:
    """Vetor do cache e sem saldo para a seleção: ninguém falou com o provedor, e a sequência de
    falhas não zera."""
    salto = [0.0]

    class ComCache(Gateway):
        async def embed(self, texts: Sequence[str], **_: Any) -> EmbeddingResult:
            salto[0] = 100.0  # o prazo acaba logo depois do vetor
            uso = Usage(kind="embedding", model="fake", cached=True, attempts=0, cost_usd=0.0)
            record_usage(uso)
            vetores = [self._vector(t) for t in texts]
            return EmbeddingResult(vectors=vetores, model="fake", dimensions=8, usage=uso)

    lenta = {SELECAO: LLMTimeoutError("lento")}
    ag = montar(settings, GrafoVetorial([no()]), Gateway(lenta, embedding_dimensions=8),
                relogio=lambda: time.monotonic() + salto[0])  # fmt: skip
    for _ in range(2):
        await rodar(ag, requisicao(ABERTA))
    ag._gateway = ComCache(embedding_dimensions=8)
    r = resultado(await rodar(ag, requisicao(ABERTA)))
    assert r.abstention_reason == "prazo_esgotado"
    assert ag._disjuntor._falhas == 2


async def test_indice_vetorial_ausente_abstem_em_vez_de_quebrar(settings: Settings) -> None:
    gateway = fake()
    r = await perguntar(settings, [], gateway, falha=ClientError("índice ausente"))
    assert (r.abstained, r.abstention_reason) == (True, "sem_contexto")
    assert SEM_BUSCA in r.answer
    assert "índice ausente" not in r.model_dump_json()
    assert [c.kind for c in r.usage_calls or []] == ["embedding"]


async def test_grafo_fora_do_ar_continua_sendo_erro(settings: Settings) -> None:
    with pytest.raises(ConnectionError):
        await perguntar(settings, [], falha=ConnectionError("fora do ar"))


async def test_prazo_da_requisicao_vale_para_a_rota(settings: Settings) -> None:
    gateway = fake()
    ag = montar(settings, GrafoVetorial([no()]), gateway)
    r = resultado(await rodar(ag, requisicao(ABERTA, prazo_s=0.6)))
    assert (r.abstention_reason, gateway.calls) == ("prazo_esgotado", [])


async def test_a_busca_no_banco_nao_passa_do_prazo_da_requisicao(settings: Settings) -> None:
    grafo = GrafoVetorial([no()])
    await rodar(montar(settings, grafo, fake()), requisicao(ABERTA, prazo_s=2.0))
    assert len(grafo.prazos) == 1
    assert 1.0 < grafo.prazos[0] <= 2.0 < settings.agent_query_timeout_s


async def test_disjuntor_que_abre_no_meio_impede_a_chamada_seguinte(settings: Settings) -> None:
    """Outra pergunta esgota a cota enquanto esta espera o vetor: a seleção nem começa."""

    class CotaAcaba(Gateway):
        async def embed(self, texts: Sequence[str], **args: Any) -> EmbeddingResult:
            outra = ag._disjuntor.permitir()
            assert outra is not None
            ag._disjuntor.concluir(outra, chamou=True, erro=LLMQuotaError)
            return await super().embed(texts, **args)

    gateway = CotaAcaba({SELECAO: selecao("A"), JUIZ: aprova_tudo}, embedding_dimensions=8)
    ag = montar(settings, GrafoVetorial([no()]), gateway)
    r = resultado(await rodar(ag, requisicao(ABERTA)))
    assert (r.abstention_reason, gateway.calls_for(SELECAO)) == ("sem_contexto", [])
    assert SEM_BUSCA in r.answer


async def test_quem_desiste_no_meio_devolve_o_bilhete_da_sonda(settings: Settings) -> None:
    """O cliente fecha a conexão com a sonda no ar: a próxima pergunta tem de poder sondar."""
    entrou = asyncio.Event()

    class Preso(Gateway):
        async def embed(self, texts: Sequence[str], **_: Any) -> EmbeddingResult:
            entrou.set()
            await asyncio.Event().wait()
            raise AssertionError

    ag = montar(settings.model_copy(update={"explicacao_disjuntor_s": 0.01}),
                GrafoVetorial([no()]), fake(LLMQuotaError("sem crédito")))  # fmt: skip
    await rodar(ag, requisicao(ABERTA))
    await asyncio.sleep(0.02)  # passou a pausa: a próxima é a sonda
    ag._gateway = Preso()
    async with asyncio.timeout(5):
        sonda = asyncio.create_task(rodar(ag, requisicao(ABERTA)))
        await entrou.wait()
        assert ag._disjuntor.permitir() is None
        sonda.cancel()
        with pytest.raises(asyncio.CancelledError):
            await sonda
    ag._gateway = fake()
    assert not resultado(await rodar(ag, requisicao(ABERTA))).abstained
    assert not ag._disjuntor.aberto()


# ------------------------------------------------------------------------------- cache


async def test_a_segunda_vez_sai_do_cache_sem_chamar_o_modelo(settings: Settings) -> None:
    gateway = fake()
    ag = montar(settings, GrafoVetorial([no()]), gateway,
                cache=CacheRespostas(RedisFalso(), ttl_s=60))  # fmt: skip
    primeira = resultado(await rodar(ag, requisicao(ABERTA, rid="r1")))
    await ag.aguardar_segundo_plano()
    chamadas = len(gateway.calls)
    segunda = resultado(await rodar(ag, requisicao(ABERTA, rid="r2")))

    assert (segunda.cache.hit, segunda.cache.origin_request_id) == (True, "r1")
    assert (segunda.answer, segunda.usage_calls) == (primeira.answer, [])
    assert len(gateway.calls) == chamadas


async def test_prompt_novo_ou_rota_desligada_muda_a_chave_do_cache(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    ag = montar(settings, GrafoVetorial([no()]), fake())
    antes = ag._chave(ABERTA, "v1")
    monkeypatch.setitem(vetorial.PROMPT_VERSIONS, SELECAO, "v99")
    outra = ag._chave(ABERTA, "v1")
    ag._settings = settings.model_copy(update={"rota_vetorial": "off"})
    assert len({antes, outra, ag._chave(ABERTA, "v1")}) == 3
