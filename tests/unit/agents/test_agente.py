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
    ) -> None:
        self.status = dict(status or {})
        self.inexistentes = inexistentes or set()
        self.versao = versao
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
            if self.versao is None:
                return []
            return [Record({"id": "contribuinte", "versao": self.versao}.items())]
        params = dict(params or {})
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
                    "props": [[ROTULOS[label].chave, chave]],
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

    def __init__(self, *, vazia: bool = False, apontamento: bool = False) -> None:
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
            Fato(texto="«Imóvel» (TI-IMOVEL): 1 item em 1 dossiê: CT-001.",
                 citacoes=[c.ref, "TipoItem:TI-IMOVEL", "Dossie:CT-001"]),
        ]  # fmt: skip
        tabela = Tabela(
            titulo="Tipos", colunas=["Tipo", "Dossiês"], linhas=[["Imóvel", "CT-001"]],
            citacoes_por_linha=[[c.ref, "TipoItem:TI-IMOVEL", "Dossie:CT-001"]],
        )  # fmt: skip
        return self.resultado([c], fatos, [tabela])


class RedisFalso:
    def __init__(self) -> None:
        self.dados: dict[str, bytes] = {}
        self.ttls: dict[str, int | None] = {}

    async def get(self, name: str) -> bytes | None:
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


async def test_item_rejeitado_citado_abstem(settings: Settings) -> None:
    grafo = GrafoFalso(status={"TipoItem:TI-IMOVEL": "rejeitado"})

    r = resultado(await rodar(agente(settings, grafo), requisicao()))

    assert r.abstention_reason == "fonte_nao_aprovada"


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
    redis = RedisFalso()
    ag = agente(settings, GrafoFalso(versao=None), cache=CacheRespostas(redis, ttl_s=60))

    resultado(await rodar(ag, requisicao()))
    await ag.aguardar_segundo_plano()

    assert redis.dados == {}


async def test_abstencao_nunca_entra_no_cache(settings: Settings) -> None:
    redis = RedisFalso()
    ag = agente(settings, ferramenta=FerramentaFalsa(vazia=True),
                cache=CacheRespostas(redis, ttl_s=60))  # fmt: skip

    resultado(await rodar(ag, requisicao()))
    await ag.aguardar_segundo_plano()

    assert redis.dados == {}
