"""Telemetria por turno do agente (#202), sem texto da pergunta nem da resposta."""

from __future__ import annotations

import inspect
import json
import re
from typing import Any, get_args

import pytest

import irpf_ai.llm.errors as erros_llm
from irpf_ai.agents.answer import agent, explicacao, telemetria
from irpf_ai.agents.answer.cache import CacheRespostas
from irpf_ai.agents.answer.explicacao import AfirmacaoGerada, ExplicacaoGerada
from irpf_ai.core.config import Settings
from irpf_ai.llm import FakeLLMGateway, LLMQuotaError
from tests.unit.agents.test_agente import RedisFalso, requisicao, resultado, rodar
from tests.unit.agents.test_explicacao import _agente


def test_erros_sao_um_conjunto_fechado_igual_as_classes_do_gateway() -> None:
    classes = {
        nome
        for nome, c in inspect.getmembers(erros_llm, inspect.isclass)
        if issubclass(c, erros_llm.LLMError)
    }
    assert set(get_args(telemetria.ErroLLM)) == classes | {"erro_desconhecido"}
    assert telemetria.erro_fechado("ValueError: texto qualquer") == "erro_desconhecido"
    assert telemetria.erro_fechado(None) is None


def test_todo_motivo_de_omissao_do_codigo_tem_codigo_fechado() -> None:
    """Falha se aparecer um `omitida("...")` novo sem código: nunca texto livre na telemetria."""
    fontes = inspect.getsource(explicacao) + inspect.getsource(agent)
    literais = re.findall(r'omitida\(\s*"([^"]+)"', fontes)
    literais += [  # os montados em variável (`motivo`)
        "nenhuma frase passou na verificação e não havia tempo para uma retentativa",
        "nenhuma frase passou na verificação, nem depois da retentativa com o feedback",
    ]
    assert len(literais) >= 7
    for motivo in literais:
        assert telemetria.omissao(f"explicação omitida: {motivo}") != "outro", motivo
    descartada = agent._explicacao_descartada().detalhe
    assert telemetria.omissao(descartada) == "descartada_pii"
    assert telemetria.omissao("qualquer outro texto") == "outro"


def _texto(t: telemetria.TelemetriaTurno) -> str:
    return json.dumps(t.model_dump(mode="json"), ensure_ascii=False)


async def test_turno_com_prosa_tem_as_contagens_e_nenhum_texto(settings: Settings) -> None:
    gerada = ExplicacaoGerada(
        afirmacoes=[AfirmacaoGerada(texto="O imóvel aparece em 3 dossiês.", fatos=[2]),
                    AfirmacaoGerada(texto="O imóvel aparece em {F2.v2} dossiê, o CT-001.",
                                    fatos=[2])],
        abstencao=None,
    )  # fmt: skip
    fake = FakeLLMGateway({
        "agente.explicacao": gerada,
        "agente.juiz": {"vereditos": [{"indice": 0, "veredito": "sustentada"}]},
    })  # fmt: skip
    pergunta = requisicao()
    r = resultado(await rodar(_agente(settings, fake), pergunta))

    t = telemetria.telemetria_do_turno(r)

    assert t.versao == "telemetria-1"
    assert (t.prosa.geradas, t.prosa.aprovadas_camada_1, t.prosa.aprovadas_juiz) == (2, 1, 1)
    assert (t.prosa.ficaram, t.prosa.tentativas, t.prosa.omitida) == (1, 1, None)
    assert [c.prompt_id for c in t.chamadas] == ["agente.explicacao", "agente.juiz"]
    assert t.erros_provedor == ()
    assert t.citacoes.por_rotulo["TipoItem"] >= 1
    assert "TipoItem:TI-IMOVEL" in t.citacoes.normativas
    assert all(not ref.startswith("Dossie:") for ref in t.citacoes.normativas)
    texto = _texto(t)
    assert pergunta.question not in texto
    assert r.answer not in texto
    assert "imóvel aparece" not in texto  # nada da prosa


async def test_turno_com_llm_fora_tem_o_erro_fechado_e_a_omissao(settings: Settings) -> None:
    fake = FakeLLMGateway({"agente.explicacao": LLMQuotaError("sem crédito: detalhe do provedor")})
    r = resultado(await rodar(_agente(settings, fake), requisicao()))

    t = telemetria.telemetria_do_turno(r)

    assert t.prosa.omitida == "indisponivel"
    assert "sem crédito" not in _texto(t)  # a mensagem do erro nunca entra


async def test_acerto_de_cache_nao_tem_chamadas(settings: Settings) -> None:
    redis = RedisFalso()
    fake = FakeLLMGateway({
        "agente.explicacao": ExplicacaoGerada(
            afirmacoes=[AfirmacaoGerada(texto="O imóvel aparece em {F2.v2} dossiê, o CT-001.",
                                        fatos=[2])], abstencao=None),
        "agente.juiz": {"vereditos": [{"indice": 0, "veredito": "sustentada"}]},
    })  # fmt: skip
    ag = _agente(settings, fake, cache=CacheRespostas(redis, ttl_s=60))
    primeira = resultado(await rodar(ag, requisicao(rid="r1")))
    await ag.aguardar_segundo_plano()
    segunda = resultado(await rodar(ag, requisicao(rid="r2")))

    assert len(telemetria.telemetria_do_turno(primeira).chamadas) == 2
    t = telemetria.telemetria_do_turno(segunda)
    assert (t.cache_hit, t.chamadas, t.custo_usd) == (True, (), 0.0)


@pytest.mark.parametrize("campo", ["motivo_abstencao", "erros_provedor"])
def test_campos_fechados_recusam_texto_livre(campo: str) -> None:
    base: dict[str, Any] = telemetria.TelemetriaTurno.model_json_schema()["properties"][campo]
    assert "enum" in json.dumps(base)  # Literal: o esquema só aceita os valores da lista
