"""Telemetria por turno do agente (#202), sem texto da pergunta nem da resposta."""

from __future__ import annotations

import inspect
import json
import re
from typing import Any, get_args

import pytest

import irpf_ai.llm.errors as erros_llm
from irpf_ai.agents.answer import agent, explicacao, telemetria
from irpf_ai.agents.answer.cache import CacheExplicacao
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


def test_todo_motivo_de_omissao_tem_codigo_na_origem() -> None:
    """Sugestão do Coruja (#215): o motivo tem CÓDIGO na origem. Toda chamada de `omitida` do
    código passa um código da tabela (o mypy recusa texto), e cada código volta pelo texto."""
    fontes = inspect.getsource(explicacao) + inspect.getsource(agent)
    chamadas = re.findall(r"omitida\(\s*([^)]*)\)", fontes)
    literais = [c.strip().strip('"') for c in chamadas if c.strip().startswith('"')]
    assert literais, chamadas
    assert set(literais) <= set(explicacao.TEXTO_OMISSAO)  # nenhum texto solto
    for codigo in explicacao.TEXTO_OMISSAO:
        assert telemetria.omissao(explicacao.omitida(codigo).detalhe) == codigo
    assert telemetria.omissao(explicacao.DETALHE_DESCARTADA) == "descartada_pii"
    assert telemetria.omissao("qualquer outro texto") is None  # não é passo de omissão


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
    ag = _agente(settings, fake, cache=CacheExplicacao(redis, ttl_s=60))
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


# ------------------------------------------------------------ rodada 1 do Coruja no #215


def test_versao_carga_opaca_sem_ids_de_dossie_nem_hash() -> None:
    from irpf_ai.agents.contract import AnswerResult

    bruto = ("contribuinte-sintetico=sint-1;declaracao:SINT-CT-999=dec-2;"
             "extrator:abcdef0123456789=extr-3;normativo-seed=seed-4")  # fmt: skip
    r = AnswerResult(answer="x", confidence=0.0, agent_version="t", versao_carga=bruto,
                     abstained=True, abstention_reason="consulta_vazia")  # fmt: skip
    t = telemetria.telemetria_do_turno(r)
    texto = _texto(t)
    for marcador in ("declaracao:", "SINT-CT-999", "extrator:", "abcdef0123456789"):
        assert marcador not in texto
    assert t.versao_carga is not None
    assert t.versao_carga.startswith("vc-")
    outra = r.model_copy(update={"versao_carga": bruto + ";normativo-x=y"})
    assert telemetria.telemetria_do_turno(outra).versao_carga != t.versao_carga  # carga mudou
    sem = r.model_copy(update={"versao_carga": None})
    assert telemetria.telemetria_do_turno(sem).versao_carga is None


async def test_tentativas_contam_a_geracao_paga_mesmo_com_abstencao_do_modelo(
    settings: Settings,
) -> None:
    fake = FakeLLMGateway(
        {"agente.explicacao": ExplicacaoGerada(afirmacoes=[], abstencao="não dá")}
    )
    r = resultado(await rodar(_agente(settings, fake), requisicao()))
    t = telemetria.telemetria_do_turno(r)
    assert (t.prosa.tentativas, t.prosa.geradas, t.prosa.omitida) == (1, 0, "modelo_absteve")


def test_tentativas_contam_a_primeira_chamada_que_falhou() -> None:
    """Com o gateway real, a chamada que falha (cota, corte) também gera o consumo."""
    from irpf_ai.agents.contract import AnswerResult, CallUsage

    r = AnswerResult(
        answer="x", confidence=0.0, agent_version="t", abstained=True,
        abstention_reason="consulta_vazia",
        usage_calls=[CallUsage(kind="structured", model="m", prompt_id="agente.explicacao",
                               error="LLMQuotaError")],
    )  # fmt: skip
    t = telemetria.telemetria_do_turno(r)
    assert (t.prosa.tentativas, t.erros_provedor) == (1, ("LLMQuotaError",))


async def test_cache_depois_da_retentativa_nao_conta_geracao(settings: Settings) -> None:
    def _gerada(texto: str) -> ExplicacaoGerada:
        return ExplicacaoGerada(afirmacoes=[AfirmacaoGerada(texto=texto, fatos=[2])],
                                abstencao=None)  # fmt: skip

    geracoes = [_gerada("O imóvel aparece em 3 dossiês."),
                _gerada("O imóvel aparece em {F2.v2} dossiê, o CT-001.")]  # fmt: skip
    fake = FakeLLMGateway({
        "agente.explicacao": lambda _: geracoes.pop(0) if len(geracoes) > 1 else geracoes[0],
        "agente.juiz": {"vereditos": [{"indice": 0, "veredito": "sustentada"}]},
    })  # fmt: skip
    ag = _agente(settings, fake, cache=CacheExplicacao(RedisFalso(), ttl_s=60))
    primeira = resultado(await rodar(ag, requisicao(rid="r1")))
    await ag.aguardar_segundo_plano()
    segunda = resultado(await rodar(ag, requisicao(rid="r2")))

    assert telemetria.telemetria_do_turno(primeira).prosa.tentativas == 2
    t = telemetria.telemetria_do_turno(segunda)
    assert t.cache_hit
    assert (t.prosa.tentativas, t.prosa.geradas, t.prosa.julgadas) == (0, 0, 0)
    assert t.prosa.ficaram == 1  # a prosa da resposta guardada continua na tela


# ------------------------------------------ turnos gravados por outra versão do agente


@pytest.mark.parametrize(
    ("detalhe", "esperado"),
    [
        # até o #177 o texto trazia a classe do erro (há turnos gravados assim)
        ("explicação omitida: serviço de IA indisponível (LLMQuotaError)", "indisponivel"),
        ("explicação omitida: motivo que esta versão desconhece", "outro"),
        ("retentativa da explicação com o feedback do verificador", None),  # não é omissão
        (None, None),
    ],
)
def test_omissao_antiga_nao_vira_ausencia_de_omissao(
    detalhe: str | None, esperado: str | None
) -> None:
    from irpf_ai.agents.contract import AnswerResult, VerificationStep

    r = AnswerResult(
        answer="x", confidence=0.0, agent_version="t", abstained=True,
        abstention_reason="consulta_vazia",
        verification=[VerificationStep(camada=2, regra="explicacao", ok=True, detalhe=detalhe)],
    )  # fmt: skip
    t = telemetria.telemetria_do_turno(r)
    assert t.prosa.omitida == esperado
    for trecho in ("LLMQuotaError", "desconhece", "retentativa"):
        assert trecho not in _texto(t)  # só o código sai, nunca o texto do passo


# ---------------------------------------- não registrado não parece medida (Forja, #202)


def _medidas(t: telemetria.TelemetriaTurno) -> tuple[object, ...]:
    return (t.chamadas, t.custo_usd, t.prosa.tentativas, t.erros_provedor)


def test_turno_sem_registro_de_chamadas_sai_none_e_nao_zero() -> None:
    from irpf_ai.agents.contract import AnswerResult

    antigo = AnswerResult.model_validate(  # como foi gravado antes do #215: sem `usage_calls`
        {"answer": "x", "confidence": 0.0, "agent_version": "t", "abstained": True,
         "abstention_reason": "consulta_vazia"}
    )  # fmt: skip
    assert _medidas(telemetria.telemetria_do_turno(antigo)) == (None, None, None, None)
    medido = antigo.model_copy(update={"usage_calls": []})  # nenhuma chamada: zero é medida
    assert _medidas(telemetria.telemetria_do_turno(medido)) == ((), 0.0, 0, ())


async def test_agente_sempre_registra_as_chamadas(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Abstenção antes do LLM registra que não houve chamada. Explicação descartada depois de
    paga (a guarda contra CPF) não perde o custo dela."""
    sem_llm = resultado(await rodar(_agente(settings, FakeLLMGateway({})),
                                    requisicao("Qual a cor do céu?")))  # fmt: skip
    assert sem_llm.abstained
    assert _medidas(telemetria.telemetria_do_turno(sem_llm)) == ((), 0.0, 0, ())

    fake = FakeLLMGateway(
        {"agente.explicacao": ExplicacaoGerada(afirmacoes=[], abstencao="não dá")}
    )
    guardas = iter([False, False, True])  # os fatos, a trilha deles e a explicação
    monkeypatch.setattr(agent, "_tem_cpf", lambda *_: next(guardas))
    pago = resultado(await rodar(_agente(settings, fake), requisicao()))
    assert telemetria.telemetria_do_turno(pago).prosa.omitida == "descartada_pii"
    assert [c.prompt_id for c in pago.usage_calls or []] == ["agente.explicacao"]
    assert pago.usage.calls == 1
