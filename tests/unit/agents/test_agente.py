import asyncio
import re
import time
from collections.abc import Mapping
from typing import Any, LiteralString

import pytest
from neo4j import Record
from pydantic import BaseModel, ConfigDict

from irpf_ai.agents.answer.agent import AGENT_VERSION, AgenteRespostas, contem_cpf
from irpf_ai.agents.answer.cache import CacheRespostas
from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes.tools import (
    Fato,
    Ferramenta,
    ParametroInvalidoError,
    ResultadoFerramenta,
    Tabela,
)
from irpf_ai.agents.answer.schema import ROTULOS
from irpf_ai.agents.contract import (
    AgentEvent,
    AnswerRequest,
    AnswerResult,
    DoneEvent,
    StatusEvent,
    TokenEvent,
)
from irpf_ai.core.config import Settings

CPF_SINTETICO = "123.456.789-09"  # DV válido, número obviamente fictício
PERGUNTA = "Quais tipos de ativo existem e quais contribuintes os usam?"


class GrafoFalso:
    """Responde ao resolvedor (todo nó existe, status configurável) e ao `CargaControle`."""

    def __init__(
        self,
        *,
        status: Mapping[str, str] | None = None,
        inexistentes: set[str] | None = None,
        versao: str | None = "20261221T120000Z-abc",
        props_extra: Mapping[str, Mapping[str, Any]] | None = None,
        atraso_carga: float = 0.0,
        dossies: list[dict[str, Any]] | None = None,
    ) -> None:
        self.dossies = dossies or []
        self.props_extra = dict(props_extra or {})
        self.atraso_carga = atraso_carga
        self.status = dict(status or {})
        self.inexistentes = inexistentes or set()
        self.versao = versao
        self.nao_aprovados: dict[str, list[str]] | None = {}  # status -> elementos; None: falha
        self.cyphers: list[str] = []

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Record]:
        self.cyphers.append(cypher)
        if "CargaControle" in cypher:
            await asyncio.sleep(self.atraso_carga)
            if self.versao is None:
                return []
            return [Record({"id": "contribuinte", "versao": self.versao}.items())]
        if "<> 'aprovado'" in cypher:
            if self.nao_aprovados is None:
                raise TimeoutError
            linhas = [{"status": s, "ids": ids} for s, ids in self.nao_aprovados.items()]
            return [Record(linha.items()) for linha in linhas]
        params = dict(params or {})
        if "MATCH (d:Dossie:Contribuinte)" in cypher:  # CYPHER_DADOS do ranking
            return [Record(d.items()) for d in self.dossies]
        registros = []
        for indice, label in re.findall(r"UNWIND \$k(\d+) AS k MATCH \(n:(\w+) ", cypher):
            for chave in params[f"k{indice}"]:
                ref = f"{label}:{chave}"
                if ref in self.inexistentes:
                    continue
                normativo = ROTULOS[label].grafo == "normativo"
                linha = {
                    "label": label,
                    "chave": chave,
                    "status": self.status.get(ref, "aprovado") if normativo else None,
                    "origem": "manual" if normativo else None,
                    "props": [
                        [ROTULOS[label].chave, chave],
                        *([k, v] for k, v in self.props_extra.get(ref, {}).items()),
                    ],
                }
                registros.append(Record(linha.items()))
        return registros


class ParamsFalsos(BaseModel):
    model_config = ConfigDict(extra="forbid")
    natureza: str | None = None


class FerramentaFalsa(Ferramenta[ParamsFalsos]):
    nome = "tipos_de_ativo_e_contribuintes"
    descricao = "falsa"
    parametros = ParamsFalsos

    def __init__(
        self,
        *,
        vazia: bool = False,
        apontamento: bool = False,
        celula: str = "CT-001",
        sinal_proposto: bool = False,
    ) -> None:
        self.celula = celula
        self.sinal_proposto = sinal_proposto
        self.vazia = vazia
        self.gera_apontamento = apontamento
        self.chamadas = 0

    async def executar(self, consultas: Consultas, params: ParamsFalsos) -> ResultadoFerramenta:
        self.chamadas += 1
        c = consultas.registrar(
            rota="ferramenta", ferramenta=self.nome, cypher="MATCH ...", params={},
            linhas=[] if self.vazia else [{"tipo_codigo": "TI-IMOVEL"}],
            refs_por_linha=[] if self.vazia else [["TipoItem:TI-IMOVEL", "Dossie:CT-001"]],
            latency_ms=1.0,
        )  # fmt: skip
        if self.vazia:
            return self.resultado([c], vazio_motivo="não há tipos de item na ontologia")
        fatos = [
            Fato(texto="A ontologia tem 1 tipo de ativo; 1 aparece em ao menos um dossiê.",
                 citacoes=[c.ref]),
            Fato(texto="“Imóvel” (TI-IMOVEL): 1 item em 1 dossiê: CT-001.",
                 citacoes=[c.ref, "TipoItem:TI-IMOVEL", "Dossie:CT-001"],
                 sinalizacoes=["proposto"] if self.sinal_proposto else []),
        ]  # fmt: skip
        tabela = Tabela(
            titulo="Tipos", colunas=["Tipo", "Dossiês"], linhas=[["Imóvel", self.celula]],
            citacoes_por_linha=[[c.ref, "TipoItem:TI-IMOVEL", "Dossie:CT-001"]],
        )  # fmt: skip
        return self.resultado([c], fatos, [tabela])


class RedisFalso:
    def __init__(self, *, atraso_get: float = 0.0) -> None:
        self.atraso_get = atraso_get
        self.dados: dict[str, bytes] = {}
        self.ttls: dict[str, int | None] = {}

    async def get(self, name: str) -> bytes | None:
        await asyncio.sleep(self.atraso_get)
        return self.dados.get(name)

    async def set(self, name: str, value: bytes, ex: int | None = None) -> bool:
        self.dados[name] = value
        self.ttls[name] = ex
        return True


def requisicao(pergunta: str = PERGUNTA, *, prazo_s: float = 8.0, rid: str = "r1") -> AnswerRequest:
    return AnswerRequest(question=pergunta, request_id=rid, deadline=time.monotonic() + prazo_s)


async def rodar(agente: AgenteRespostas, req: AnswerRequest) -> list[AgentEvent]:
    return [e async for e in agente.answer(req)]


def resultado(eventos: list[AgentEvent]) -> AnswerResult:
    assert isinstance(eventos[-1], DoneEvent)
    assert sum(isinstance(e, DoneEvent) for e in eventos) == 1
    return eventos[-1].result


def agente(
    settings: Settings,
    grafo: GrafoFalso | None = None,
    ferramenta: Ferramenta[Any] | None = None,
    cache: CacheRespostas | None = None,
) -> AgenteRespostas:
    ferramenta = ferramenta or FerramentaFalsa()
    return AgenteRespostas(
        grafo or GrafoFalso(), settings, cache=cache, ferramentas={ferramenta.nome: ferramenta}
    )


async def test_pergunta_da_demo_responde_com_fatos_do_codigo(settings: Settings) -> None:
    eventos = await rodar(agente(settings), requisicao())

    tipos = [e.type for e in eventos]
    assert tipos[:3] == ["status", "status", "status"]
    assert [e.stage for e in eventos[:3] if isinstance(e, StatusEvent)] == [
        "roteando", "consultando_grafo", "verificando"
    ]  # fmt: skip
    assert tipos[3:5] == ["citations", "verification"]
    r = resultado(eventos)
    assert not r.abstained
    assert r.confidence == 1.0
    assert r.route == ["ferramenta"]
    assert [c.origem for c in r.claims] == ["codigo", "codigo"]
    assert {c.ref for c in r.citations} == {"Consulta:1", "TipoItem:TI-IMOVEL", "Dossie:CT-001"}
    assert r.queries[0].ref == "Consulta:1"
    assert r.tables[0].linhas == [["Imóvel", "CT-001"]]
    assert r.versao_carga == "contribuinte=20261221T120000Z-abc"
    assert r.agent_version == AGENT_VERSION
    assert all(p.ok for p in r.verification)
    assert "".join(e.text for e in eventos if isinstance(e, TokenEvent)) == r.answer
    assert "| Imóvel | CT-001 |" in r.answer
    assert r.usage.calls == 0  # nenhuma chamada de LLM nesta rota


async def test_cpf_em_claro_abstem_antes_de_qualquer_consulta(settings: Settings) -> None:
    grafo = GrafoFalso()

    r = resultado(
        await rodar(agente(settings, grafo), requisicao(f"documentos do {CPF_SINTETICO}"))
    )

    assert (r.abstained, r.abstention_reason) == (True, "entrada_com_pii")
    assert CPF_SINTETICO not in r.answer
    assert grafo.cyphers == []


def test_deteccao_de_cpf_ignora_pseudonimo_e_dv_invalido() -> None:
    assert contem_cpf(f"cpf {CPF_SINTETICO}")
    assert contem_cpf("12345678909")
    assert not contem_cpf("123.456.789-00")  # DV inválido
    assert not contem_cpf("<cpf:" + "1234567890" * 6 + "abcd>")
    assert not contem_cpf("PessoaFisica:" + "12345678909" * 5 + "abcdefghi")


@pytest.mark.parametrize(
    ("pergunta", "motivo"),
    [
        ("Calcule o imposto devido do CT-001", "fora_de_escopo"),
        ("Qual a cor do céu?", "sem_contexto"),
    ],
)
async def test_fora_de_escopo_e_sem_regra_abstem(
    settings: Settings, pergunta: str, motivo: str
) -> None:
    r = resultado(await rodar(agente(settings), requisicao(pergunta)))

    assert (r.abstained, r.abstention_reason, r.confidence) == (True, motivo, 0.0)
    assert "revisão humana" in r.answer
    assert r.claims == []


async def test_consulta_vazia_abstem_com_motivo_e_consulta_auditavel(settings: Settings) -> None:
    r = resultado(
        await rodar(agente(settings, ferramenta=FerramentaFalsa(vazia=True)), requisicao())
    )

    assert r.abstention_reason == "consulta_vazia"
    assert "não há tipos de item na ontologia" in r.answer
    assert [q.ref for q in r.queries] == ["Consulta:1"]
    assert [c.ref for c in r.citations] == ["Consulta:1"]


async def test_parametro_invalido_abstem_com_mensagem_segura(settings: Settings) -> None:
    class Quebrada(FerramentaFalsa):
        async def executar(self, consultas: Consultas, params: ParamsFalsos) -> ResultadoFerramenta:
            raise ParametroInvalidoError("critério desconhecido; use um destes: score")

    r = resultado(await rodar(agente(settings, ferramenta=Quebrada()), requisicao()))

    assert r.abstention_reason == "sem_contexto"
    assert "critério desconhecido" in r.answer


async def test_citacao_que_nao_existe_no_grafo_abstem(settings: Settings) -> None:
    grafo = GrafoFalso(inexistentes={"TipoItem:TI-IMOVEL"})

    r = resultado(await rodar(agente(settings, grafo), requisicao()))

    assert r.abstention_reason == "citacao_invalida"
    assert reprovadas(r) == [("citacao_existe", ["TipoItem:TI-IMOVEL"])]


def reprovadas(r: AnswerResult) -> list[tuple[str, list[str]]]:
    """O que a trilha da abstenção diz que falhou."""
    return [(p.regra, p.refs) for p in r.verification if not p.ok]


async def test_item_rejeitado_citado_abstem(settings: Settings) -> None:
    grafo = GrafoFalso(status={"TipoItem:TI-IMOVEL": "rejeitado"})

    r = resultado(await rodar(agente(settings, grafo), requisicao()))

    assert r.abstention_reason == "fonte_nao_aprovada"
    assert reprovadas(r) == [("status_citavel", ["TipoItem:TI-IMOVEL"])]


async def test_proposto_sinalizado_e_reduz_confianca(settings: Settings) -> None:
    grafo = GrafoFalso(status={"TipoItem:TI-IMOVEL": "proposto"})

    r = resultado(await rodar(agente(settings, grafo), requisicao()))

    assert not r.abstained
    assert r.confidence == 0.9
    assert r.claims[1].sinalizacoes == ["proposto"]
    assert r.claims[0].sinalizacoes == []
    assert "_(proposto)_" in r.answer
    citacao = next(c for c in r.citations if c.ref == "TipoItem:TI-IMOVEL")
    assert citacao.status == "proposto"


async def test_apontamento_com_fonte_proposta_abstem(settings: Settings) -> None:
    grafo = GrafoFalso(status={"TipoItem:TI-IMOVEL": "proposto"})
    ferramenta = FerramentaFalsa(apontamento=True)

    r = resultado(await rodar(agente(settings, grafo, ferramenta), requisicao()))

    assert r.abstention_reason == "fonte_nao_aprovada"
    assert reprovadas(r) == [("apontamento_so_com_aprovado", ["TipoItem:TI-IMOVEL"])]


async def test_prazo_esgotado_abstem_sem_consultar(settings: Settings) -> None:
    ferramenta = FerramentaFalsa()

    r = resultado(await rodar(agente(settings, ferramenta=ferramenta), requisicao(prazo_s=-1)))

    assert r.abstention_reason == "prazo_esgotado"
    assert ferramenta.chamadas == 0


async def test_cache_de_resposta_por_pergunta_normalizada_e_versao_da_carga(
    settings: Settings,
) -> None:
    redis = RedisFalso()
    ferramenta = FerramentaFalsa()
    ag = agente(settings, ferramenta=ferramenta, cache=CacheRespostas(redis, ttl_s=60))

    primeira = resultado(await rodar(ag, requisicao(rid="r1")))
    await ag.aguardar_segundo_plano()
    segunda = resultado(await rodar(ag, requisicao("  quais TIPOS de ativo existem e quais "
                                                    "contribuintes os usam  ", rid="r2")))  # fmt: skip

    assert ferramenta.chamadas == 1
    assert list(redis.ttls.values()) == [60]
    assert (primeira.cache.hit, segunda.cache.hit) == (False, True)
    assert segunda.cache.origin_request_id == "r1"
    assert segunda.claims == primeira.claims


async def test_sem_versao_de_carga_nao_usa_cache(settings: Settings) -> None:
    redis, grafo = RedisFalso(), GrafoFalso(versao=None)
    grafo.nao_aprovados = {"proposto": ["a"]}  # quem não está aprovado não faz as vezes da carga
    ag = agente(settings, grafo, cache=CacheRespostas(redis, ttl_s=60))

    resultado(await rodar(ag, requisicao()))
    await ag.aguardar_segundo_plano()

    assert redis.dados == {}


async def test_decisao_gravada_no_grafo_invalida_o_cache(settings: Settings) -> None:
    """O escritório aprova e rejeita no próprio nó ou relação, sem carga nova: a versão lida também
    diz quem não está aprovado (#200)."""
    agora = [0.0]
    grafo, ferramenta = GrafoFalso(), FerramentaFalsa()
    ag = AgenteRespostas(
        grafo, settings, cache=CacheRespostas(RedisFalso(), ttl_s=60),
        ferramentas={ferramenta.nome: ferramenta}, relogio=lambda: agora[0],
    )  # fmt: skip

    async def veio_do_cache(nao_aprovados: dict[str, list[str]] | None) -> bool:
        grafo.nao_aprovados = nao_aprovados
        agora[0] += 61  # a versão é lida no máximo a cada 60 s
        r = resultado(await rodar(ag, requisicao()))
        await ag.aguardar_segundo_plano()
        return r.cache.hit

    assert [await veio_do_cache({}), await veio_do_cache({})] == [False, True]
    assert not await veio_do_cache({"proposto": ["a", "b"]})
    assert await veio_do_cache({"proposto": ["b", "a"]})  # a ordem do banco não importa
    assert not await veio_do_cache({"proposto": ["a"], "rejeitado": ["b"]})
    assert not await veio_do_cache({"proposto": ["b"], "rejeitado": ["a"]})  # mesma contagem
    assert not await veio_do_cache({"proposto": ["a", "c"]})
    assert await veio_do_cache({})  # tudo aprovado de novo: a primeira resposta volta a valer
    # Sem saber das decisões, não há como confiar no que está guardado.
    assert [await veio_do_cache(None), await veio_do_cache(None)] == [False, False]
    assert ferramenta.chamadas == 7


async def test_abstencao_nunca_entra_no_cache(settings: Settings) -> None:
    redis = RedisFalso()
    ag = agente(settings, ferramenta=FerramentaFalsa(vazia=True),
                cache=CacheRespostas(redis, ttl_s=60))  # fmt: skip

    resultado(await rodar(ag, requisicao()))
    await ag.aguardar_segundo_plano()

    assert redis.dados == {}


# ---------------------------------------------------------------------- revisão do #46


def _json(eventos: list[AgentEvent]) -> str:
    return "".join(e.model_dump_json() for e in eventos)


DIGITOS_CPF = CPF_SINTETICO.replace(".", "").replace("-", "")


async def test_cpf_em_tabela_nao_sai_em_evento_nem_no_cache(settings: Settings) -> None:
    redis = RedisFalso()
    ag = agente(settings, ferramenta=FerramentaFalsa(celula=f"titular {CPF_SINTETICO}"),
                cache=CacheRespostas(redis, ttl_s=60))  # fmt: skip

    eventos = await rodar(ag, requisicao())
    await ag.aguardar_segundo_plano()

    r = resultado(eventos)
    assert r.abstention_reason == "entrada_com_pii"
    assert CPF_SINTETICO not in _json(eventos)
    assert DIGITOS_CPF not in _json(eventos)
    assert redis.dados == {}


async def test_cpf_em_propriedade_citada_nao_sai_em_evento_nem_no_cache(settings: Settings) -> None:
    redis = RedisFalso()
    grafo = GrafoFalso(props_extra={"TipoItem:TI-IMOVEL": {"descricao": f"cpf {CPF_SINTETICO}"}})
    ag = agente(settings, grafo, cache=CacheRespostas(redis, ttl_s=60))

    eventos = await rodar(ag, requisicao())
    await ag.aguardar_segundo_plano()

    assert resultado(eventos).abstention_reason == "entrada_com_pii"
    assert CPF_SINTETICO not in _json(eventos)
    assert redis.dados == {}


async def test_fechar_o_gerador_no_done_ainda_grava_o_cache(settings: Settings) -> None:
    redis = RedisFalso()
    ferramenta = FerramentaFalsa()
    ag = agente(settings, ferramenta=ferramenta, cache=CacheRespostas(redis, ttl_s=60))

    for rid in ("r1", "r2"):
        gerador = ag.answer(requisicao(rid=rid))
        async for evento in gerador:
            if isinstance(evento, DoneEvent):
                break  # como o ChatService do #43: para no terminal e fecha o gerador
        await gerador.aclose()
        await ag.aguardar_segundo_plano()

    assert len(redis.dados) == 1
    assert ferramenta.chamadas == 1  # a segunda veio do cache


async def test_proposta_sinalizada_pela_ferramenta_baixa_a_confianca(settings: Settings) -> None:
    # Nós aprovados, mas a ferramenta viu uma relação proposta (ex.: EXIGE).
    r = resultado(await rodar(agente(settings, ferramenta=FerramentaFalsa(sinal_proposto=True)),
                              requisicao()))  # fmt: skip

    assert r.confidence == 0.9
    assert r.claims[1].sinalizacoes == ["proposto"]


async def test_acerto_de_cache_revalida_o_limiar_atual(settings: Settings) -> None:
    redis = RedisFalso()
    a = agente(settings, ferramenta=FerramentaFalsa(sinal_proposto=True),
               cache=CacheRespostas(redis, ttl_s=60))  # fmt: skip
    resultado(await rodar(a, requisicao(rid="r1")))
    await a.aguardar_segundo_plano()
    exigente = settings.model_copy(update={"agent_confidence_threshold": 0.95})
    ferramenta = FerramentaFalsa(sinal_proposto=True)
    b = agente(exigente, ferramenta=ferramenta, cache=CacheRespostas(redis, ttl_s=60))

    r = resultado(await rodar(b, requisicao(rid="r2")))

    assert not r.cache.hit
    assert ferramenta.chamadas == 1  # recalculou em vez de servir a resposta de 0,9
    assert r.abstention_reason == "nao_sustentada"


async def test_leitura_lenta_da_versao_respeita_o_prazo(settings: Settings) -> None:
    ag = agente(settings, GrafoFalso(atraso_carga=0.3))
    inicio = time.monotonic()

    r = resultado(await rodar(ag, requisicao(prazo_s=0.02)))

    assert r.abstention_reason == "prazo_esgotado"
    assert time.monotonic() - inicio < 0.2


async def test_get_lento_do_cache_frio_respeita_o_prazo(settings: Settings) -> None:
    ag = agente(settings, cache=CacheRespostas(RedisFalso(atraso_get=0.3), ttl_s=60))

    r = resultado(await rodar(ag, requisicao(prazo_s=0.05)))

    assert r.abstention_reason == "prazo_esgotado"


async def test_cache_quente_nao_serve_pedido_com_prazo_vencido(settings: Settings) -> None:
    redis = RedisFalso()
    ag = agente(settings, cache=CacheRespostas(redis, ttl_s=60))
    resultado(await rodar(ag, requisicao(rid="r1")))
    await ag.aguardar_segundo_plano()

    r = resultado(await rodar(ag, requisicao(prazo_s=-1, rid="r2")))

    assert r.abstention_reason == "prazo_esgotado"
    assert not r.cache.hit


# ---------------------------------------------------------------------- limite numérico (#52)


def _dossie_jur(nome: str, paises: list[str], ativos: int) -> dict[str, Any]:
    itens = [
        {
            "id": f"{nome}-I{i}",
            "tipo_codigo": "TI-IMOVEL",
            "natureza": "ativo",
            "pais": paises[i] if i < len(paises) else "BR",
        }
        for i in range(ativos)
    ]
    return {"dossie": nome, "ano_calendario": 2026, "rotulo": [nome], "itens": itens,
            "saldos": [], "fatos": [], "operacoes_familiares": []}  # fmt: skip


DOSSIES = [_dossie_jur("SINT-CT-001", ["US", "BR", "BR"], 3),   # 1 jurisdição, 3 ativos
           _dossie_jur("SINT-CT-002", ["KY", "BR"], 2),         # 1 jurisdição, 2 ativos
           _dossie_jur("SINT-CT-003", [], 0)]  # 0 e 0  # fmt: skip


def _agente_ranking(settings: Settings) -> AgenteRespostas:
    from irpf_ai.agents.answer.routes.ferramentas import FERRAMENTAS

    return agente(settings, GrafoFalso(dossies=DOSSIES), FERRAMENTAS["ranking_complexidade"])


@pytest.mark.parametrize(
    "pergunta",
    [
        # A pergunta do review do Lince, forçada para o ranking pela palavra "ranking".
        "Ranking de complexidade de quem tem mais que três jurisdições",
        "Ranking de complexidade de quem tem mais de 10 ativos",
        "Ranking de complexidade de quem tem menos de 2 ativos",
    ],
)
async def test_linha_que_viola_o_limite_vira_abstencao_nunca_ranking(
    settings: Settings, pergunta: str
) -> None:
    r = resultado(await rodar(_agente_ranking(settings), requisicao(pergunta)))

    assert r.abstained
    assert r.abstention_reason == "numero_divergente"
    assert "não consegui interpretar o limite numérico" in r.answer
    assert r.confidence == 0.0
    assert r.claims == []


async def test_limite_satisfeito_por_todas_as_linhas_responde(settings: Settings) -> None:
    pergunta = "Ranking de complexidade de quem tem pelo menos 0 ativos"
    r = resultado(await rodar(_agente_ranking(settings), requisicao(pergunta)))

    assert not r.abstained
    passo = next(p for p in r.verification if p.regra == "limite_da_pergunta")
    assert passo.ok


async def test_quantificador_solto_abstem_sem_consultar(settings: Settings) -> None:
    grafo = GrafoFalso(dossies=DOSSIES)
    from irpf_ai.agents.answer.routes.ferramentas import FERRAMENTAS

    ag = agente(settings, grafo, FERRAMENTAS["ranking_complexidade"])
    r = resultado(
        await rodar(ag, requisicao("Ranking de complexidade de quem tem mais de alguns ativos"))
    )

    assert (r.abstention_reason, r.queries) == ("nao_sustentada", [])
    assert "limite numérico" in r.answer


async def test_limite_sem_coluna_para_conferir_abstem(settings: Settings) -> None:
    r = resultado(await rodar(_agente_ranking(settings),
                              requisicao("Ranking de complexidade de quem tem mais de 7 coisas")))  # fmt: skip
    assert r.abstention_reason == "nao_sustentada"


async def test_limite_por_tipo_nao_e_conferido_pelo_total_de_ativos(settings: Settings) -> None:
    # Caso misto do review: cada dossiê tem 1 imóvel mas 2 ou 3 ativos no total. "Pelo menos 2
    # imóveis" não pode passar medido pelo total de ativos: sem coluna, abstém.
    for pergunta in ("Ranking de complexidade de quem tem pelo menos 2 imóveis",
                     # A pergunta do review do Lince (rodada 3 do #52).
                     "os 2 contribuintes mais complexos com pelo menos 2 imóveis"):  # fmt: skip
        r = resultado(await rodar(_agente_ranking(settings), requisicao(pergunta)))

        assert (r.abstained, r.abstention_reason, r.confidence) == (True, "nao_sustentada", 0.0)
        assert "não tenho uma métrica de imóveis para aplicar esse limite" in r.answer
        assert r.claims == []


# ---------------------------------------------------------------------- cache x versão (#52)


async def test_cache_gravado_por_outro_build_nao_e_servido(settings: Settings) -> None:
    redis = RedisFalso()
    antigo = settings.model_copy(update={"git_commit": "build-antigo"})
    novo = settings.model_copy(update={"git_commit": "build-novo"})
    a = agente(antigo, cache=CacheRespostas(redis, ttl_s=60))
    resultado(await rodar(a, requisicao(rid="r1")))
    await a.aguardar_segundo_plano()
    ferramenta = FerramentaFalsa()
    b = agente(novo, ferramenta=ferramenta, cache=CacheRespostas(redis, ttl_s=60))

    r = resultado(await rodar(b, requisicao(rid="r2")))

    assert not r.cache.hit
    assert ferramenta.chamadas == 1


async def test_entrada_de_versao_anterior_do_agente_nao_e_servida(settings: Settings) -> None:
    """Mesmo com a chave casando, resultado gravado por outra versão do agente é ignorado."""
    from irpf_ai.agents.answer import cache as cache_respostas
    from irpf_ai.agents.answer.cache import EntradaCache

    redis = RedisFalso()
    ag = agente(settings, cache=CacheRespostas(redis, ttl_s=60))
    primeira = resultado(await rodar(ag, requisicao(rid="r1")))
    await ag.aguardar_segundo_plano()
    [chave] = redis.dados
    velha = primeira.model_copy(update={"agent_version": "respostas-0.1"})
    redis.dados[chave] = EntradaCache(request_id="r0", result=velha,
                                      build=settings.git_commit).model_dump_json().encode()  # fmt: skip
    ferramenta = FerramentaFalsa()
    ag2 = agente(settings, ferramenta=ferramenta, cache=CacheRespostas(redis, ttl_s=60))

    r = resultado(await rodar(ag2, requisicao(rid="r2")))

    assert not r.cache.hit
    assert ferramenta.chamadas == 1
    assert cache_respostas.chave("p", versao_carga="v", agent_version="a", prompt_versions={},
                                 build="x") != cache_respostas.chave(
        "p", versao_carga="v", agent_version="a", prompt_versions={}, build="y")  # fmt: skip
