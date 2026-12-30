import asyncio
import json
import re
import time
import unicodedata
from typing import Any

import pytest

from irpf_ai.agents.answer.agent import AGENT_VERSION
from irpf_ai.agents.answer.cache import CacheExplicacao
from irpf_ai.agents.answer.explicacao import (
    PROMPT_VERSIONS,
    AfirmacaoGerada,
    ExplicacaoGerada,
    Vereditos,
    checar_camada_1,
)
from irpf_ai.agents.contract import AnswerResult, ClaimOut, StatusEvent
from irpf_ai.core.config import Settings
from irpf_ai.llm import FakeLLMGateway, LLMQuotaError, LLMTruncatedError
from tests.unit.agents.test_agente import (
    FerramentaFalsa,
    GrafoFalso,
    RedisFalso,
    requisicao,
    resultado,
    rodar,
)

# Fatos da FerramentaFalsa: F1 = contagem da ontologia, F2 = imóvel em CT-001.
FATO_IMOVEL = "“Imóvel” (TI-IMOVEL): 1 item em 1 dossiê: CT-001."
CPF_SINTETICO = ("529.982.247-25", "52998224725")  # válido, sintético


def _agente(settings: Settings, gateway: Any, **kw: Any) -> Any:
    from irpf_ai.agents.answer.agent import AgenteRespostas

    f = FerramentaFalsa()
    return AgenteRespostas(GrafoFalso(), settings, ferramentas={f.nome: f}, gateway=gateway, **kw)


def _fake(
    texto: str, fatos: list[int], veredito: str = "sustentada", **extra: Any
) -> FakeLLMGateway:
    gerada = ExplicacaoGerada(afirmacoes=[AfirmacaoGerada(texto=texto, fatos=fatos)],
                              abstencao=None)  # fmt: skip
    return FakeLLMGateway({
        "agente.explicacao": extra.get("explicacao", gerada),
        "agente.juiz": {"vereditos": [{"indice": 0, "veredito": veredito}]},
    })  # fmt: skip


def _fato(texto: str, *refs: str) -> ClaimOut:
    return ClaimOut(texto=texto, citacoes=list(refs), natureza="fato_grafo", origem="codigo")


def _sem_cpf(texto: str) -> bool:
    return not any(c in texto for c in CPF_SINTETICO)


# ---------------------------------------------------------------- camada 1 (código)


@pytest.mark.parametrize(
    ("texto", "fatos", "problema"),
    [
        # F2 = FATO_IMOVEL: {F2.v1} = 1 (item), {F2.v2} = 1 (dossiê)
        ("O imóvel aparece em {F2.v2} dossiê, o CT-001.", [2], None),
        ("O imóvel tem {F2.v1} item.", [2], None),
        ("O imóvel aparece em {F2.v1} dossiê.", [2], None),  # o "1 dossiê" é verdade no fato
        ("O imóvel aparece em 1 dossiê.", [2], "algarismo escrito"),  # número só por marcador
        ("O imóvel aparece em 3 dossiês.", [2], "algarismo escrito"),
        ("O imóvel aparece em {F2.v2}0 dossiês.", [2], "algarismo escrito"),  # "10" montado
        ("O imóvel aparece em {F2.v2} lugar.", [2], "contexto do fato"),  # grandeza diferente
        ("Há {F2.v1} lugar com imóvel.", [2], "contexto do fato"),
        ("O imóvel aparece em {F2.v2}.", [2], "contexto do fato"),  # contagem sem grandeza
        ("O imóvel aparece em {F2.v9} dossiês.", [2], "marcador inexistente"),
        ("O imóvel aparece em {F7.v1} dossiês.", [2], "marcador inexistente"),
        ("O imóvel aparece no CT-00.", [2], "código fora"),
        ("O imóvel aparece no CT-002.", [2], "código fora"),
        ("O imóvel aparece em três dossiês.", [2], "por extenso"),
        ("Há quatrocentos imóveis.", [2], "por extenso"),
        ("O imóvel aparece em um dossiê, o CT-001.", [2], None),  # "um" é também artigo
        ("O imóvel aparece em {F2.v2} dossiê.", [99], "fato inexistente"),
        ("O imóvel aparece em {F2.v2} dossiê.", [1, 2], None),  # aponta mais um fato: pode
        ("O imóvel aparece em {F1.v1} tipo e {F2.v2} dossiê.", [1, 2], "de quem"),  # o total não
        ("O CT-001 tem {F1.v1} tipo e {F2.v2} dossiê.", [1, 2], "único fato"),  # com código
        ("Há {F1.v1} tipo; o CT-001 tem {F2.v1} item.", [1, 2], None),  # um fato por trecho
        ("O titular 529.982.247-25 tem {F2.v1} item.", [2], "dado pessoal"),
        ("O titular x52998224725 tem {F2.v1} item.", [2], "algarismo escrito"),
    ],
)  # fmt: skip
def test_camada_1_da_prosa(texto: str, fatos: list[int], problema: str | None) -> None:
    base = [_fato("A ontologia tem 1 tipo de ativo.", "Consulta:1"),
            _fato(FATO_IMOVEL, "Consulta:1", "TipoItem:TI-IMOVEL", "Dossie:CT-001")]  # fmt: skip
    problemas = checar_camada_1(AfirmacaoGerada(texto=texto, fatos=fatos), base)
    if problema is None:
        assert problemas == []
    else:
        assert any(problema in p for p in problemas), problemas
    assert all(_sem_cpf(p) for p in problemas)  # diagnóstico neutro, sem valores


def test_marcador_vira_o_valor_do_fato_e_o_fato_entra_nas_citacoes() -> None:
    from irpf_ai.agents.answer.explicacao import conferir_frase, valores_do_fato

    base = [_fato("A ontologia tem 7 tipos de ativo.", "Consulta:1"),
            _fato("“Imóvel” (TI-IMOVEL): 6 itens em 5 dossiês: SINT-CT-001.", "Consulta:1")]  # fmt: skip
    assert valores_do_fato(base[1].texto) == ["6", "5"]  # o código não é valor
    c = conferir_frase(AfirmacaoGerada(texto="O TI-IMOVEL tem {F2.v1} itens.", fatos=[1]), base)
    assert (c.texto, c.fatos, c.problemas) == ("O TI-IMOVEL tem 6 itens.", (1, 2), ())


@pytest.mark.parametrize(
    ("texto", "fatos"),
    [("O CT-001 tem {F2.v1} ativos.", [1]),  # valor de outra linha da mesma consulta
     ("O CT-001 tem {F2.v1} ativos.", [1, 2]),
     ("O CT-002 tem {F1.v1} ativo.", [2])],  # código de uma linha, número de outra
)  # fmt: skip
def test_linhas_da_mesma_consulta_nao_se_misturam(texto: str, fatos: list[int]) -> None:
    """Revisão do Lince (#73): Consulta:1 compartilhada não junta as linhas."""
    base = [_fato("CT-001: 1 ativo.", "Consulta:1", "Dossie:CT-001"),
            _fato("CT-002: 10 ativos.", "Consulta:1", "Dossie:CT-002")]  # fmt: skip
    assert checar_camada_1(AfirmacaoGerada(texto=texto, fatos=fatos), base)
    ok = AfirmacaoGerada(texto="O CT-001 tem {F1.v1} ativo.", fatos=[1])
    assert not checar_camada_1(ok, base)


@pytest.mark.parametrize(
    "texto",
    ["O pagamento foi em 03/02/2025.",  # dia e mês trocados, digitados
     "O pagamento foi de -{F1.v1} em {F1.v2}.",  # sinal digitado em volta do marcador
     "O pagamento foi de {F1.v1} em 2025.",  # data parcial digitada
     "Foram {F1.v3}% dos itens.",  # unidade
     "Foi o {F1.v3}º item.",
     "Foram {F1.v3} mil itens."],
)  # fmt: skip
def test_data_sinal_e_unidade_fazem_parte_do_valor(texto: str) -> None:
    base = [_fato("O pagamento foi de R$ 42,00 em 02/03/2025; foram 10 itens.", "Consulta:1")]
    assert checar_camada_1(AfirmacaoGerada(texto=texto, fatos=[1]), base)
    ok = "O pagamento foi de {F1.v1} em {F1.v2}."
    assert checar_camada_1(AfirmacaoGerada(texto=ok, fatos=[1]), base) == []


# ------------------------------------------------------------------ agente com a prosa


async def test_explicacao_aprovada_entra_antes_dos_fatos(settings: Settings) -> None:
    fake = _fake("O imóvel aparece em {F2.v2} dossiê, o CT-001.", [2])
    eventos = await rodar(_agente(settings, fake), requisicao())

    r = resultado(eventos)
    assert [e.stage for e in eventos if isinstance(e, StatusEvent)][-1] == "gerando"
    assert r.claims[0].origem == "llm"
    assert r.claims[0].citacoes == ["Consulta:1", "TipoItem:TI-IMOVEL", "Dossie:CT-001"]
    assert r.claims[0].confianca == 0.9
    assert r.confidence == 0.9
    assert r.answer.startswith("**Resumo:** O imóvel aparece em 1 dossiê, o CT-001.")
    assert r.prompt_versions == PROMPT_VERSIONS
    assert r.usage.calls == 2  # explicação + juiz
    assert fake.calls[1].reasoning_effort == "none"  # juiz rápido
    assert all(not c.cache for c in fake.calls)  # saída bruta não vai ao cache do gateway
    assert any(p.regra == "juiz" and p.ok for p in r.verification)
    # O juiz recebe só o fato apontado (F2), não o F1 da mesma consulta.
    juiz = str(fake.calls[1].variables["afirmacoes"])
    assert FATO_IMOVEL in juiz
    assert "ontologia" not in juiz


@pytest.mark.parametrize(
    ("texto", "fatos", "veredito"),
    [("O imóvel aparece em 3 dossiês.", [2], "sustentada"),  # número inventado
     ("O imóvel aparece em 1 dossiê.", [99], "sustentada"),  # fato inventado
     ("O imóvel é o ativo mais valioso do CT-001.", [2], "parcial")],  # sentido
)  # fmt: skip
async def test_frase_reprovada_sai_e_os_fatos_ficam(
    settings: Settings, texto: str, fatos: list[int], veredito: str
) -> None:
    r = resultado(await rodar(_agente(settings, _fake(texto, fatos, veredito)), requisicao()))

    assert not r.abstained
    assert all(c.origem == "codigo" for c in r.claims)
    assert r.confidence == 1.0
    assert "**Resumo:**" not in r.answer


@pytest.mark.parametrize(
    "explicacao",
    [
        # texto reprovado com o CPF só em dígitos
        ExplicacaoGerada(afirmacoes=[AfirmacaoGerada(texto="O titular 52998224725 tem 1 item.",
                                                     fatos=[2])], abstencao=None),
        # fato inventado, com o CPF formatado no texto
        ExplicacaoGerada(afirmacoes=[AfirmacaoGerada(texto="Imóvel de 529.982.247-25.",
                                                     fatos=[99])], abstencao=None),
        # motivo de abstenção do modelo com o CPF
        ExplicacaoGerada(afirmacoes=[], abstencao="não há dados do CPF 529.982.247-25"),
    ],
)  # fmt: skip
async def test_cpf_do_modelo_nunca_vai_para_trilha_eventos_ou_cache(
    settings: Settings, explicacao: ExplicacaoGerada
) -> None:
    """Revisão do Lince (#73): a trilha não copia texto do modelo."""
    redis = RedisFalso()
    fake = FakeLLMGateway({"agente.explicacao": explicacao})
    ag = _agente(settings, fake, cache=CacheExplicacao(redis, ttl_s=60))

    eventos = await rodar(ag, requisicao())
    await ag.aguardar_segundo_plano()

    assert all(_sem_cpf(e.model_dump_json()) for e in eventos)
    [gravado] = redis.dados.values()  # a decisão de não explicar
    assert _sem_cpf(gravado.decode())
    assert all(not c.cache for c in fake.calls)
    assert not resultado(eventos).abstained  # os fatos seguem


def test_veredito_do_juiz_nao_tem_texto_livre() -> None:
    """A justificativa do juiz (texto livre do modelo) não existe mais: só o veredito."""
    assert set(Vereditos.model_json_schema()["$defs"]["Veredito"]["properties"]) == {
        "indice", "veredito"
    }  # fmt: skip


async def test_prosa_abaixo_do_limiar_sai_e_o_score_e_dos_fatos(settings: Settings) -> None:
    """Revisão do Lince (#73): limiar 0,95 e prosa de 0,9 não podem dar resposta de 0,9."""
    redis = RedisFalso()
    exigente = settings.model_copy(update={"agent_confidence_threshold": 0.95})
    fake = _fake("O imóvel aparece em {F2.v2} dossiê, o CT-001.", [2])
    ag = _agente(exigente, fake, cache=CacheExplicacao(redis, ttl_s=60))

    r = resultado(await rodar(ag, requisicao()))
    await ag.aguardar_segundo_plano()

    assert all(c.origem == "codigo" for c in r.claims)
    assert r.confidence == 1.0
    assert not any(k.startswith("e0.") for k in r.confidence_components)
    assert any("abaixo do limiar" in (p.detalhe or "") for p in r.verification)
    [gravado] = redis.dados.values()
    assert json.loads(gravado)["claims"] == []


async def test_sem_credito_responde_com_os_fatos_e_nao_guarda_nada(settings: Settings) -> None:
    redis = RedisFalso()
    fake = FakeLLMGateway({"agente.explicacao": LLMQuotaError("sem crédito")})
    ag = _agente(settings, fake, cache=CacheExplicacao(redis, ttl_s=60))

    r = resultado(await rodar(ag, requisicao()))
    await ag.aguardar_segundo_plano()

    assert not r.abstained
    assert all(c.origem == "codigo" for c in r.claims)
    passo = next(p for p in r.verification if p.regra == "explicacao")
    # Texto fixo, sem o nome da classe do erro (#162): ele chega ao navegador.
    assert passo.detalhe == "explicação omitida: serviço de IA indisponível"
    assert "LLMQuotaError" not in json.dumps([p.model_dump() for p in r.verification])
    assert redis.dados == {}  # a próxima pergunta tenta de novo


async def test_frase_reprovada_pelo_juiz_vai_para_o_cache(settings: Settings) -> None:
    """Reprovar é decisão, não acaso: a pergunta seguinte não paga outra geração."""
    redis = RedisFalso()
    fake = _fake("O imóvel é o ativo mais valioso do CT-001.", [2], "parcial")
    ag = _agente(settings, fake, cache=CacheExplicacao(redis, ttl_s=60))

    r = resultado(await rodar(ag, requisicao()))
    await ag.aguardar_segundo_plano()

    pagas = len(fake.calls)
    de_novo = resultado(await rodar(ag, requisicao(rid="r2")))

    assert all(c.origem == "codigo" for c in r.claims)
    assert len(redis.dados) == 1
    assert (de_novo.cache.hit, len(fake.calls)) == (True, pagas)
    assert (de_novo.claims, de_novo.verification) == (r.claims, r.verification)


async def test_sem_tempo_nem_chama_o_llm(settings: Settings) -> None:
    fake = _fake("O imóvel aparece em {F2.v2} dossiê.", [2])

    r = resultado(await rodar(_agente(settings, fake), requisicao(prazo_s=1.0)))

    assert fake.calls == []
    assert not r.abstained
    assert any(p.regra == "explicacao" and "sem tempo" in (p.detalhe or "")
               for p in r.verification)  # fmt: skip


async def test_sem_gateway_nada_muda(settings: Settings) -> None:
    r = resultado(await rodar(_agente(settings, None), requisicao()))
    assert r.prompt_versions == {}
    assert r.agent_version == AGENT_VERSION
    assert isinstance(r, AnswerResult)


@pytest.mark.parametrize("modelo", [ExplicacaoGerada, Vereditos])
def test_esquemas_de_saida_aceitos_no_modo_estrito(modelo: type[Any]) -> None:
    """Sem `default` nem limite de tamanho em texto no JSON Schema estrito que o SDK envia."""
    from openai.lib._pydantic import to_strict_json_schema

    texto = json.dumps(to_strict_json_schema(modelo))
    for proibido in ('"default"', '"minLength"', '"maxLength"'):
        assert proibido not in texto


@pytest.mark.parametrize(
    ("texto", "ok"),
    [("O tipo Imóvel aparece em {F1.v2} itens.", False),  # caso do Lince: "em" não basta
     ("O tipo Imóvel aparece em {F1.v1} dossiês.", False),
     ("O tipo Imóvel tem {F1.v2} itens.", False),
     ("O tipo Imóvel tem 6 itens em 5 dossiês.", False),  # digitado: nunca
     ("O tipo Imóvel tem {F1.v1} itens em {F1.v2} dossiês.", True),
     ("O tipo Imóvel aparece em {F1.v2} dossiês.", True)],
)  # fmt: skip
def test_contagem_confere_a_grandeza(texto: str, ok: bool) -> None:
    """Revisão do Lince (#73, rodada 2): valor e grandeza em código, antes do juiz."""
    base = [_fato("“Imóvel” (TI-IMOVEL): 6 itens em 5 dossiês: SINT-CT-001.", "Consulta:1")]
    assert (checar_camada_1(AfirmacaoGerada(texto=texto, fatos=[1]), base) == []) is ok


async def test_grandeza_trocada_nao_chega_ao_resumo_nem_ao_cache(settings: Settings) -> None:
    redis = RedisFalso()
    fake = _fake("O imóvel aparece em {F2.v2} lugar.", [2])  # juiz diria "sustentada"
    ag = _agente(settings, fake, cache=CacheExplicacao(redis, ttl_s=60))

    r = resultado(await rodar(ag, requisicao()))
    await ag.aguardar_segundo_plano()

    assert "**Resumo:**" not in r.answer
    assert fake.calls_for("agente.juiz") == []  # reprovada na camada 1: o juiz nem é chamado
    [gravado] = redis.dados.values()
    assert "1 lugar" not in gravado.decode()


# --------------------------------------------- disjuntor e EXPLICACAO_LLM (prioridade da demo)


class Relogio:
    def __init__(self) -> None:
        self.agora = 1000.0

    def __call__(self) -> float:
        return self.agora


def _req(relogio: Relogio, rid: str = "r1") -> Any:
    from irpf_ai.agents.contract import AnswerRequest

    return AnswerRequest(question=PERGUNTA_DEMO, request_id=rid, deadline=relogio() + 8.0)


PERGUNTA_DEMO = "Quais tipos de ativo existem e quais contribuintes os usam?"
JUIZ_SUSTENTADA = {"vereditos": [{"indice": 0, "veredito": "sustentada"}]}


def _gerada_ok() -> ExplicacaoGerada:
    return ExplicacaoGerada(
        afirmacoes=[
            AfirmacaoGerada(texto="O imóvel aparece em {F2.v2} dossiê, o CT-001.", fatos=[2])
        ],
        abstencao=None,
    )


async def test_cota_esgotada_abre_o_disjuntor_e_a_proxima_nao_chama_o_gateway(
    settings: Settings,
) -> None:
    relogio = Relogio()
    fake = FakeLLMGateway({"agente.explicacao": LLMQuotaError("sem crédito")})
    ag = _agente(settings, fake, relogio=relogio)

    resultado(await rodar(ag, _req(relogio, "r1")))
    segunda = resultado(await rodar(ag, _req(relogio, "r2")))

    assert len(fake.calls) == 1  # a 2ª resposta nem tenta
    assert not segunda.abstained
    assert any("em pausa" in (p.detalhe or "") for p in segunda.verification)
    assert segunda.usage.calls == 0

    relogio.agora += settings.explicacao_disjuntor_s + 1  # passada a pausa, tenta de novo
    resultado(await rodar(ag, _req(relogio, "r3")))
    assert len(fake.calls) == 2


async def test_a_explicacao_volta_com_o_llm(settings: Settings) -> None:
    relogio = Relogio()
    sem_credito = {"ativo": True}

    def explicacao(_: Any) -> Any:
        if sem_credito["ativo"]:
            raise LLMQuotaError("sem crédito")
        return _gerada_ok()

    fake = FakeLLMGateway({"agente.explicacao": explicacao, "agente.juiz": JUIZ_SUSTENTADA})
    ag = _agente(settings, fake, relogio=relogio, cache=CacheExplicacao(RedisFalso(), ttl_s=600))

    resultado(await rodar(ag, _req(relogio, "r1")))
    await ag.aguardar_segundo_plano()
    enquanto_fora = resultado(await rodar(ag, _req(relogio, "r2")))
    await ag.aguardar_segundo_plano()
    assert all(c.origem == "codigo" for c in enquanto_fora.claims)
    assert len(fake.calls) == 1  # disjuntor aberto: só os fatos, sem espera

    sem_credito["ativo"] = False
    relogio.agora += settings.explicacao_disjuntor_s + 1
    depois = resultado(await rodar(ag, _req(relogio, "r3")))
    assert (depois.cache.hit, depois.claims[0].origem) == (False, "llm")


def _falhar(d: Any, erro: Any) -> None:
    bilhete = d.permitir()
    assert bilhete is not None
    d.concluir(bilhete, chamou=True, erro=erro)


def test_falhas_seguidas_do_provedor_abrem_e_recusa_nao_conta() -> None:
    from irpf_ai.llm import LLMRefusalError, LLMSchemaError, LLMTimeoutError
    from irpf_ai.llm.disjuntor import Disjuntor

    relogio = Relogio()
    d = Disjuntor(pausa_s=60, falhas_para_abrir=3, relogio=relogio)
    for erro in (LLMTimeoutError, LLMSchemaError, LLMTimeoutError, LLMRefusalError):
        _falhar(d, erro)
    assert not d.aberto()  # 2 do provedor; esquema e recusa não contam
    _falhar(d, LLMTimeoutError)
    assert d.aberto()
    assert d.permitir() is None


def test_meio_aberto_libera_uma_sonda_e_a_falha_dela_reabre_na_hora() -> None:
    """Revisão do Lince (#88): uma tentativa só depois da pausa; uma falha basta para reabrir."""
    from irpf_ai.llm import LLMTimeoutError
    from irpf_ai.llm.disjuntor import Disjuntor

    relogio = Relogio()
    d = Disjuntor(pausa_s=60, falhas_para_abrir=3, relogio=relogio)
    _falhar(d, LLMQuotaError)
    relogio.agora += 61

    sonda = d.permitir()
    assert sonda is not None
    assert sonda.sonda
    assert d.permitir() is None  # a segunda, simultânea, segue só com os fatos
    assert d.aberto()
    d.concluir(sonda, chamou=True, erro=LLMTimeoutError)
    assert d.aberto()  # reabriu com UMA falha, sem esperar N
    relogio.agora += 61
    sonda = d.permitir()
    assert sonda is not None
    d.concluir(sonda, chamou=True)  # sucesso fecha
    assert not d.aberto()
    assert d.permitir() is not None


def test_sonda_que_nao_chamou_libera_a_proxima() -> None:
    from irpf_ai.llm.disjuntor import Disjuntor

    relogio = Relogio()
    d = Disjuntor(pausa_s=60, falhas_para_abrir=3, relogio=relogio)
    _falhar(d, LLMQuotaError)
    relogio.agora += 61
    sonda = d.permitir()
    assert sonda is not None
    d.concluir(sonda, chamou=False)  # sem tempo ou cancelada: nada aprendido
    assert d.permitir() is not None


def test_bilhete_devolvido_nao_muda_nada_no_disjuntor() -> None:
    from irpf_ai.llm import LLMTimeoutError
    from irpf_ai.llm.disjuntor import Disjuntor

    relogio = Relogio()
    d = Disjuntor(pausa_s=60, falhas_para_abrir=2, relogio=relogio)
    _falhar(d, LLMTimeoutError)
    bilhete = d.permitir()
    assert bilhete is not None
    d.devolver(bilhete)  # defeito nosso: nem sucesso nem falha
    _falhar(d, LLMTimeoutError)
    assert d.aberto()
    relogio.agora += 61
    antiga = d.permitir()
    assert antiga is not None
    d.concluir(antiga, chamou=True, erro=LLMTimeoutError)  # a sonda falhou: outra pausa
    relogio.agora += 61
    sonda = d.permitir()
    assert sonda is not None
    d.devolver(antiga)  # o bilhete de outra pausa não solta a sonda desta
    assert d.permitir() is None
    d.devolver(sonda)
    assert d.permitir() is not None


def test_sucesso_antigo_nao_fecha_a_pausa_nova() -> None:
    """Revisão do Lince (#88): a chamada começou antes da abertura por cota de outra."""
    from irpf_ai.llm.disjuntor import Disjuntor

    d = Disjuntor(pausa_s=60, falhas_para_abrir=3, relogio=Relogio())
    antiga = d.permitir()
    assert antiga is not None
    _falhar(d, LLMQuotaError)  # outra resposta esgota a cota e abre
    d.concluir(antiga, chamou=True)  # a antiga termina com sucesso
    assert d.aberto()
    assert d.permitir() is None  # C, durante a pausa, segue só com os fatos


async def test_resposta_suspensa_no_gerando_nao_chama_depois_da_abertura(
    settings: Settings,
) -> None:
    """Revisão do Lince (#88): o disjuntor abre enquanto a 1ª resposta está no `gerando`."""
    relogio = Relogio()
    fake = FakeLLMGateway({"agente.explicacao": LLMQuotaError("sem crédito")})
    ag = _agente(settings, fake, relogio=relogio)

    primeira = ag.answer(_req(relogio, "r1"))
    eventos = []
    async for evento in primeira:
        eventos.append(evento)
        if isinstance(evento, StatusEvent) and evento.stage == "gerando":
            break  # suspensa no yield
    resultado(await rodar(ag, _req(relogio, "r2")))  # esta esgota a cota e abre
    eventos += [e async for e in primeira]

    assert len(fake.calls) == 1  # só a segunda chamou
    assert any("em pausa" in (p.detalhe or "") for p in resultado(eventos).verification)


async def test_explicacao_llm_off_nunca_chama_o_gateway(settings: Settings) -> None:
    desligada = settings.model_copy(update={"explicacao_llm": "off"})
    fake = _fake("O imóvel aparece em {F2.v2} dossiê, o CT-001.", [2])

    r = resultado(await rodar(_agente(desligada, fake), requisicao()))

    assert fake.calls == []
    assert all(c.origem == "codigo" for c in r.claims)
    assert r.prompt_versions == {}


async def test_sonda_que_falha_reabre_a_pausa_inteira(settings: Settings) -> None:
    """Revisão do Coruja (#88): cota em t=0 e sonda que falha depois da pausa. A pergunta seguinte
    não chama o LLM."""
    relogio = Relogio()
    fake = FakeLLMGateway({"agente.explicacao": LLMQuotaError("sem crédito")})
    ag = _agente(settings, fake, relogio=relogio)

    resultado(await rodar(ag, _req(relogio, "r1")))
    relogio.agora += settings.explicacao_disjuntor_s + 1
    resultado(await rodar(ag, _req(relogio, "r2")))  # a sonda, que falha
    relogio.agora += 1
    seguinte = resultado(await rodar(ag, _req(relogio, "r3")))

    assert any("em pausa" in (p.detalhe or "") for p in seguinte.verification)
    assert len(fake.calls) == 2


# ------------------------------------------------- retentativa com feedback (#14, parte 2)


def _sequencia(*geradas: ExplicacaoGerada) -> Any:
    """Resposta do cliente falso que muda a cada chamada (a última se repete)."""
    restantes = list(geradas)

    def responder(_: Any) -> ExplicacaoGerada:
        return restantes.pop(0) if len(restantes) > 1 else restantes[0]

    return responder


def _gerada(texto: str, fatos: list[int]) -> ExplicacaoGerada:
    return ExplicacaoGerada(afirmacoes=[AfirmacaoGerada(texto=texto, fatos=fatos)], abstencao=None)


JUIZ_OK = {"vereditos": [{"indice": 0, "veredito": "sustentada"}]}


async def test_retentativa_com_feedback_recupera_a_explicacao(settings: Settings) -> None:
    fake = FakeLLMGateway({
        "agente.explicacao": _sequencia(_gerada("O imóvel aparece em 3 dossiês.", [2]),
                                        _gerada("O imóvel aparece em {F2.v2} dossiê.", [2])),
        "agente.juiz": JUIZ_OK,
    })  # fmt: skip

    r = resultado(await rodar(_agente(settings, fake), requisicao()))

    geracoes = fake.calls_for("agente.explicacao")
    assert len(geracoes) == 2
    assert geracoes[0].variables["feedback"] == "(nenhum)"
    feedback = str(geracoes[1].variables["feedback"])
    assert "algarismo escrito pelo modelo" in feedback
    assert "3 dossiês" in feedback  # o texto reprovado volta só ao MODELO
    assert r.claims[0].origem == "llm"
    assert any("retentativa" in (p.detalhe or "") for p in r.verification)
    assert all("3 dossiês" not in (p.detalhe or "") for p in r.verification)  # nunca na trilha
    assert "t2.e0.s" in r.confidence_components
    assert r.usage.calls == 3  # geração, nova geração e juiz


async def test_retentativa_que_falha_de_novo_omite_a_explicacao(settings: Settings) -> None:
    fake = _fake("O imóvel aparece em 3 dossiês.", [2])

    r = resultado(await rodar(_agente(settings, fake), requisicao()))

    assert len(fake.calls_for("agente.explicacao")) == 2  # só UMA retentativa
    assert all(c.origem == "codigo" for c in r.claims)
    assert any("nem depois da retentativa" in (p.detalhe or "") for p in r.verification)


@pytest.mark.parametrize(
    "primeira",
    [ExplicacaoGerada(afirmacoes=[], abstencao="não dá"),  # o modelo se absteve
     ExplicacaoGerada(afirmacoes=[AfirmacaoGerada(texto="O imóvel aparece em {F2.v2} dossiê.",
                                                  fatos=[2]),
                                  AfirmacaoGerada(texto="O imóvel aparece em 3 dossiês.",
                                                  fatos=[2])],
                      abstencao=None)],  # uma frase ficou
)  # fmt: skip
async def test_sem_retentativa_quando_abstem_ou_algo_ficou(
    settings: Settings, primeira: ExplicacaoGerada
) -> None:
    fake = FakeLLMGateway({"agente.explicacao": primeira, "agente.juiz": JUIZ_OK})

    await rodar(_agente(settings, fake), requisicao())

    assert len(fake.calls_for("agente.explicacao")) == 1


async def test_sem_retentativa_quando_falta_tempo(settings: Settings) -> None:
    def lenta(_: Any) -> ExplicacaoGerada:
        time.sleep(0.35)  # consome o folga: depois dela não cabem geração + juiz
        return _gerada("O imóvel aparece em 3 dossiês.", [2])

    fake = FakeLLMGateway({"agente.explicacao": lenta, "agente.juiz": JUIZ_OK})

    r = resultado(await rodar(_agente(settings, fake), requisicao(prazo_s=4.5)))

    assert len(fake.calls_for("agente.explicacao")) == 1
    assert any("não havia tempo para uma retentativa" in (p.detalhe or "")
               for p in r.verification)  # fmt: skip


async def test_frase_com_cpf_nao_volta_nem_ao_modelo(settings: Settings) -> None:
    fake = FakeLLMGateway({
        "agente.explicacao": _sequencia(_gerada("O titular 529.982.247-25 tem 1 item.", [2]),
                                        _gerada("O imóvel aparece em {F2.v2} dossiê.", [2])),
        "agente.juiz": JUIZ_OK,
    })  # fmt: skip

    await rodar(_agente(settings, fake), requisicao())

    feedback = str(fake.calls_for("agente.explicacao")[1].variables["feedback"])
    assert _sem_cpf(feedback)
    assert "dado pessoal" in feedback


# ------------------------------------------------------ overhead da camada 1 (meta < 50 ms)


async def test_latencia_da_camada_1_da_prosa_e_medida(settings: Settings) -> None:
    fake = _fake("O imóvel aparece em {F2.v2} dossiê, o CT-001.", [2])

    r = resultado(await rodar(_agente(settings, fake), requisicao()))

    assert 0 <= r.latency_ms["camada_1_explicacao"] < 50


def test_camada_1_com_muitos_fatos_fica_abaixo_de_50_ms() -> None:
    """Tempo de CPU do processo: no relógio, o resultado dependia do que mais roda na máquina."""
    fatos = [_fato(f"“Tipo {i}” (TI-T{i}): {i} itens em {i % 7 + 1} dossiês: SINT-CT-{i:03d}.",
                   "Consulta:1", f"Dossie:SINT-CT-{i:03d}") for i in range(1, 301)]  # fmt: skip
    frases = [
        AfirmacaoGerada(texto=f"O tipo tem {{F{i}.v2}} itens.", fatos=[i]) for i in (1, 150, 300)
    ]

    inicio = time.process_time()
    for _ in range(10):
        for frase in frases:
            checar_camada_1(frase, fatos)
    media_ms = (time.process_time() - inicio) * 1000 / 10

    assert media_ms < 50


def test_o_custo_de_achar_o_que_liga_o_ano_cresce_com_o_texto_e_nao_com_o_quadrado() -> None:
    longo = "palavra comum da norma " * 2_000
    fatos = [_fato(f"{longo}, lucros apurados até 2025.", "Consulta:1")]

    inicio = time.process_time()
    conferida = _conferida("A regra trata de lucros apurados até {F1.v1}.", fatos)

    assert conferida.problemas == ()
    assert time.process_time() - inicio < 5  # leva décimos, e já levou mais de um minuto


# ------------------------------------------- revisão do Coruja (#94): feedback, prazo, disjuntor

PII = ("529.982.247-25", "52998224725", "fulano@example.invalid", "98765-4321", "98765")


@pytest.mark.parametrize(
    "primeira",
    [
        _gerada("O titular 529.982.247-25 tem 1 item.", [99]),  # fato inválido antes do CPF
        _gerada("O imóvel aparece em 1 dossiê. " * 30 + "CPF 529.982.247-25", [2]),  # longa
        _gerada("Fale com fulano@example.invalid ou (11) 98765-4321: 3 itens.", [2]),
        _gerada("O imóvel aparece em 3 dossiês.", [52998224725]),  # CPF no índice
    ],
)  # fmt: skip
async def test_dado_pessoal_nunca_volta_ao_modelo_no_feedback(
    settings: Settings, primeira: ExplicacaoGerada
) -> None:
    fake = FakeLLMGateway({
        "agente.explicacao": _sequencia(primeira, _gerada("O imóvel aparece em {F2.v2} dossiê.", [2])),
        "agente.juiz": JUIZ_OK,
    })  # fmt: skip

    await rodar(_agente(settings, fake), requisicao())

    segunda = fake.calls_for("agente.explicacao")[1]
    enviado = repr(segunda.variables) + (segunda.rendered.user if segunda.rendered else "")
    assert not any(p in enviado for p in PII)
    assert "não pode voltar ao modelo" in str(segunda.variables["feedback"]) or (
        "fatos [" in str(segunda.variables["feedback"])
    )


async def test_sem_tempo_para_retentar_nao_guarda_e_a_proxima_recupera(settings: Settings) -> None:
    relogio = Relogio()
    respostas = [_gerada("O imóvel aparece em 3 dossiês.", [2]),
                 _gerada("O imóvel aparece em {F2.v2} dossiê.", [2])]  # fmt: skip

    def explicacao(_: Any) -> ExplicacaoGerada:
        if len(respostas) == 2:
            relogio.agora += 4.0  # a 1ª geração demora: não cabe outra geração + juiz
        return respostas.pop(0)

    redis = RedisFalso()
    fake = FakeLLMGateway({"agente.explicacao": explicacao, "agente.juiz": JUIZ_OK})
    ag = _agente(settings, fake, relogio=relogio, cache=CacheExplicacao(redis, ttl_s=600))

    primeira = resultado(await rodar(ag, _req(relogio, "r1")))
    await ag.aguardar_segundo_plano()
    guardado = dict(redis.dados)
    segunda = resultado(await rodar(ag, _req(relogio, "r2")))  # prazo cheio

    assert any("não havia tempo para uma retentativa" in (p.detalhe or "")
               for p in primeira.verification)  # fmt: skip
    assert guardado == {}
    assert segunda.claims[0].origem == "llm"


class GatewayComBarreira(FakeLLMGateway):
    """Segura a 1ª chamada de geração até `liberar`; as outras passam."""

    def __init__(self, respostas: Any) -> None:
        super().__init__(respostas)
        self.segurou = asyncio.Event()
        self.liberar = asyncio.Event()
        self.geracoes = 0

    async def generate_structured(self, **kw: Any) -> Any:
        if kw["prompt"].id == "agente.explicacao":
            self.geracoes += 1
            if self.geracoes == 1:
                self.segurou.set()
                await self.liberar.wait()
        return await super().generate_structured(**kw)


async def test_retentativa_e_juiz_nao_saem_depois_que_outra_resposta_abre_o_disjuntor(
    settings: Settings,
) -> None:
    """A está na 1ª geração; B esgota a cota e abre; A volta com frase reprovada e para."""
    relogio = Relogio()
    avaliacoes: list[Any] = [LLMQuotaError("sem crédito"),  # B (A está segurada)
                             _gerada("O imóvel aparece em 3 dossiês.", [2]),  # A, reprovada
                             _gerada("O imóvel aparece em {F2.v2} dossiê.", [2])]  # fmt: skip

    def explicacao(_: Any) -> Any:
        valor = avaliacoes.pop(0)
        if isinstance(valor, Exception):
            raise valor
        return valor

    barreira = GatewayComBarreira({"agente.explicacao": explicacao, "agente.juiz": JUIZ_OK})
    ag = _agente(settings, barreira, relogio=relogio)

    tarefa_a = asyncio.create_task(rodar(ag, _req(relogio, "a")))
    await barreira.segurou.wait()
    resultado(await rodar(ag, _req(relogio, "b")))  # abre por cota
    barreira.liberar.set()
    a = resultado(await tarefa_a)

    assert barreira.geracoes == 2  # A não retentou
    assert barreira.calls_for("agente.juiz") == []
    assert any("em pausa" in (p.detalhe or "") for p in a.verification)
    assert all(c.origem == "codigo" for c in a.claims)


async def test_recupera_depois_que_o_primeiro_juiz_reprova(settings: Settings) -> None:
    """Sugestão do Coruja (#94): o máximo são 4 chamadas (geração e juiz nas 2 tentativas)."""
    vereditos = ["parcial", "sustentada"]
    fake = FakeLLMGateway({
        "agente.explicacao": _sequencia(_gerada("O imóvel aparece em {F2.v2} dossiê.", [2]),
                                        _gerada("O imóvel aparece em {F2.v2} dossiê, o CT-001.", [2])),
        "agente.juiz": lambda _: {"vereditos": [{"indice": 0, "veredito": vereditos.pop(0)}]},
    })  # fmt: skip

    r = resultado(await rodar(_agente(settings, fake), requisicao()))

    assert len(fake.calls) == 4
    assert r.usage.calls == 4
    assert r.claims[0].origem == "llm"


@pytest.mark.parametrize(
    "frase",
    ["Ligue (11) 98765 - 4321: 3 itens.", "Ligue 98765  4321: 3 itens.",
     "Ligue 9 8 7 6 5 4 3 2 1: 3 itens.", "Ligue 11.98765.4321: 3 itens.",
     "Ligue TEL-98765-4321: 3 itens.", "Ligue FONE-98765-4321: 3 itens.",
     "Ligue CT-98765-4321: 3 itens."],
)  # fmt: skip
async def test_telefone_sem_email_com_qualquer_pontuacao_nao_volta(
    settings: Settings, frase: str
) -> None:
    """Revisão do Coruja (#94, rodada 2): conta os dígitos sem depender da pontuação."""
    fake = FakeLLMGateway({
        "agente.explicacao": _sequencia(_gerada(frase, [2]),
                                        _gerada("O imóvel aparece em {F2.v2} dossiê.", [2])),
        "agente.juiz": JUIZ_OK,
    })  # fmt: skip

    await rodar(_agente(settings, fake), requisicao())

    segunda = fake.calls_for("agente.explicacao")[1]
    enviado = repr(segunda.variables) + (segunda.rendered.user if segunda.rendered else "")
    assert not any(p in enviado for p in ("98765", "4321", "9 8 7 6"))
    assert "não pode voltar ao modelo" in str(segunda.variables["feedback"])


def test_codigos_permitidos_nao_contam_como_digitos_de_contato() -> None:
    from irpf_ai.agents.answer.explicacao import _tem_dado_pessoal

    assert not _tem_dado_pessoal("SINT-CT-001, SINT-CT-002 e SINT-CT-003 têm 3 itens (V04).")
    assert _tem_dado_pessoal("O CT-001 tem o telefone 98765 4321.")
    # Revisão do Coruja (#94, rodada 3): prefixo em maiúsculas não vira código permitido.
    assert _tem_dado_pessoal("Ligue TEL-90000-0000.")
    assert _tem_dado_pessoal("Ligue FONE-90000-0000.")
    assert _tem_dado_pessoal("Ligue CT-90000000.")


@pytest.mark.parametrize("prefixo", ["TEL", "FONE", "CEL", "WHATS", "tel", "Whats"])
@pytest.mark.parametrize(
    "numero",
    ["90000-0000", "11-90000-0000", "(11)-90000-0000", "1190000-0000", "11 90000 0000",
     "9000-0000", "11-9000-0000"],
)  # fmt: skip
def test_prefixo_de_contato_com_telefone_nunca_e_codigo_permitido(
    prefixo: str, numero: str
) -> None:
    """Decisão do Maestro (#94): na dúvida entre código e telefone, mascarar."""
    from irpf_ai.agents.answer.explicacao import _tem_dado_pessoal

    assert _tem_dado_pessoal(f"Ligue {prefixo}-{numero}: 3 itens.")
    assert _tem_dado_pessoal(f"O {prefixo} {numero} tem 3 itens.")


# ------------------------------- muitos fatos, JSON cortado e marcadores (demo de 28/12, #19)


async def test_json_cortado_nao_e_passageiro_vai_ao_cache_e_nao_abre_o_disjuntor(
    settings: Settings,
) -> None:
    """Smoke do Farol (eval_run 9): a saída cortada no limite virava omissão passageira, e o
    usuário esperava a cada vez. Agora a decisão de não explicar vai ao cache."""
    redis = RedisFalso()
    relogio = Relogio()
    fake = FakeLLMGateway({"agente.explicacao": LLMTruncatedError("resposta incompleta")})
    ag = _agente(settings, fake, cache=CacheExplicacao(redis, ttl_s=60), relogio=relogio)

    r = resultado(await rodar(ag, _req(relogio, "r1")))
    await ag.aguardar_segundo_plano()

    assert all(c.origem == "codigo" for c in r.claims)
    passo = next(p for p in r.verification if p.regra == "explicacao")
    assert passo.detalhe == "explicação omitida: a explicação não coube no limite de tamanho"
    assert not ag._disjuntor.aberto()  # o provedor está no ar

    de_novo = resultado(await rodar(ag, _req(relogio, "r2")))
    assert (de_novo.cache.hit, de_novo.verification) == (True, r.verification)
    assert len(fake.calls) == 1  # não gera de novo


def test_orcamento_de_tokens_proporcional_aos_fatos_com_teto() -> None:
    from irpf_ai.agents.answer import explicacao as e

    assert e.orcamento_tokens(2) == e.BASE_TOKENS + 2 * e.POR_FATO_TOKENS
    assert e.orcamento_tokens(10) > e.orcamento_tokens(2)
    assert e.orcamento_tokens(500) == e.TETO_TOKENS
    assert e.modo(e.LIMITE_ITEM_A_ITEM) == e.MODO_POUCOS
    assert e.modo(e.LIMITE_ITEM_A_ITEM + 1) == e.MODO_CONJUNTO


async def test_geracao_leva_o_orcamento_o_esforco_e_os_marcadores(settings: Settings) -> None:
    from irpf_ai.agents.answer import explicacao as e

    fake = _fake("O imóvel aparece em {F2.v2} dossiê, o CT-001.", [2])
    r = resultado(await rodar(_agente(settings, fake), requisicao()))

    [geracao] = fake.calls_for("agente.explicacao")
    assert geracao.max_output_tokens == e.orcamento_tokens(2)
    assert geracao.reasoning_effort == e.ESFORCO_GERACAO
    fatos = str(geracao.variables["fatos"])
    assert "{F2.v1} = 1; {F2.v2} = 1" in fatos  # os marcadores do fato, com o valor
    assert geracao.variables["modo"] == e.MODO_POUCOS
    # O número da tela é o do fato, inserido pelo código.
    assert r.answer.startswith("**Resumo:** O imóvel aparece em 1 dossiê, o CT-001.")
    assert "{F2" not in r.answer


def test_ate_quatro_frases_quando_os_fatos_sao_muitos() -> None:
    from pydantic import ValidationError

    frase = {"texto": "O conjunto tem tipos.", "fatos": [1]}
    ExplicacaoGerada.model_validate({"afirmacoes": [frase] * 4, "abstencao": None})
    with pytest.raises(ValidationError):
        ExplicacaoGerada.model_validate({"afirmacoes": [frase] * 5, "abstencao": None})


@pytest.mark.parametrize(
    ("texto", "ok"),
    [("A seção tem {F1.v2} tipos de documento.", True),  # plural do fato, singular aqui: igual
     ("A Seção {F1.v1} é a de identificação.", True),  # rótulo antes do número
     ("Há {F1.v2} seções.", False),  # outra grandeza
     ("São {F1.v2}.", False),  # verbo antes: não diz a grandeza
     ("Ela tem {F1.v2}.", False)],
)  # fmt: skip
def test_grandeza_aceita_plural_e_rotulo_mas_nao_verbo(texto: str, ok: bool) -> None:
    base = [_fato("Seção 1, “Identificação do contribuinte”: subsidiada por 2 tipos de documento.",
                  "Consulta:1")]  # fmt: skip
    assert (checar_camada_1(AfirmacaoGerada(texto=texto, fatos=[1]), base) == []) is ok


@pytest.mark.parametrize(
    ("texto", "ok"),
    [
        # código e número de fatos diferentes no mesmo trecho, mesmo com parênteses: na dúvida,
        # sai (decisão do Maestro no #197)
        ("Há imóvel ({F1.v1} itens em {F1.v2} dossiês: SINT-CT-001) e conta"
         " ({F2.v1} itens em {F2.v2} dossiês: SINT-CT-005).", False),
        ("Há imóvel ({F1.v1} itens em {F1.v2} dossiês: SINT-CT-001); e conta"
         " ({F2.v1} itens em {F2.v2} dossiês: SINT-CT-005).", True),  # um fato por trecho
        # o código de um fato dentro do parêntese do outro
        ("Há imóvel ({F1.v1} itens em {F1.v2} dossiês: SINT-CT-005).", False),
        ("A V14 trata de lucros acima de {F3.v1} no mês.", True),  # já leva "R$ 50 mil"
        ("A V14 trata de lucros acima de {F3.v1} mil no mês.", False),  # grandeza colada
        ("A V14 trata de lucros acima de {F3.v1} milhões no mês.", False),
        ("O SINT-CT-006 está em {F4.v1} lugar.", True),  # ordinal: o valor diz o que é
        ("A V14 vale para lucros apurados até {F3.v2}.", True),  # ano como tempo
        ("A V14 vale até {F3.v2} entram.", False),  # palavra que o fato não traz: na dúvida
    ],
)  # fmt: skip
def test_casos_do_diagnostico_em_development(texto: str, ok: bool) -> None:
    """Frases que o modelo escreveu em development (dados sintéticos), com as regras da v3."""
    base = [
        _fato("“Imóvel” (TI-IMOVEL): 6 itens em 5 dossiês: SINT-CT-001.", "Consulta:1"),
        _fato("“Conta” (TI-CONTA-APLICACAO): 5 itens em 5 dossiês: SINT-CT-005.", "Consulta:1"),
        _fato(
            "V14: lucros acima de R$ 50 mil no mês exigem ata que aprove lucros apurados até 2025.",
            "Consulta:2",
        ),
        _fato("1º: SINT-CT-006, score ponderado 5,0000.", "Consulta:3"),
    ]
    fatos = sorted({int(n) for n in re.findall(r"\{F(\d+)\.", texto)})
    assert (checar_camada_1(AfirmacaoGerada(texto=texto, fatos=fatos), base) == []) is ok


@pytest.mark.parametrize(
    ("texto", "ok"),
    [
        ("O SINT-CT-006 ocupa a {F1.v1} posição, com score ponderado de {F1.v2}.", True),
        ("O SINT-CT-006 tem {F1.v2} pontos.", False),  # grandeza inventada
        ("O SINT-CT-006 tem volume de {F2.v1}.", True),  # um só valor em R$ no fato
        ("O imóvel tem {F3.v2} itens.", False),  # dois números no fato: grandeza em conflito
        ("O imóvel aparece em {F3.v2}.", False),  # dois números, sem grandeza: ambíguo
    ],
)  # fmt: skip
def test_grandeza_sem_palavra_vizinha_so_quando_nao_ha_com_o_que_trocar(
    texto: str, ok: bool
) -> None:
    base = [_fato("1º: SINT-CT-006, com score ponderado igual a 5,0000.", "Consulta:1"),
            _fato("1º: SINT-CT-006, com R$ 11.215.400,00.", "Consulta:2"),
            _fato("“Imóvel” (TI-IMOVEL): 6 itens em 5 dossiês: SINT-CT-001.", "Consulta:3")]  # fmt: skip
    fatos = sorted({int(n) for n in re.findall(r"\{F(\d+)\.", texto)})
    assert (checar_camada_1(AfirmacaoGerada(texto=texto, fatos=fatos), base) == []) is ok


# ----------------------------------------- marcador tipado (rodada 1 do Coruja no #197, Maestro)

FATOS_DEMO = [
    _fato("A ontologia tem 7 tipos de ativo; 7 aparecem em ao menos um dossiê.", "Consulta:1"),
    _fato("“Imóvel” (TI-IMOVEL): 6 itens em 5 dossiês: SINT-CT-001 e SINT-CT-003.", "Consulta:1"),
    _fato("“Conta” (TI-CONTA-APLICACAO): 5 itens em 5 dossiês: SINT-CT-005.", "Consulta:1"),
]
FATOS_V14 = [
    _fato("V14 (consistencia), “Lucros acima de R$ 50 mil no mês sem retenção nem ata”:"
          " ata que aprove lucros apurados até 2025.", "Consulta:1"),
    _fato("V15 (completude): rendimentos totais acima de R$ 600 mil no ano.", "Consulta:1"),
]  # fmt: skip
FATOS_RANKING = [
    _fato("1º: SINT-CT-006, com 8 ativos e passivos.", "Consulta:1"),
    _fato("2º: SINT-CT-002, com 4 ativos e passivos.", "Consulta:1"),
]


def _conferida(texto: str, fatos: list[ClaimOut]) -> Any:
    from irpf_ai.agents.answer.explicacao import conferir_frase

    apontados = sorted({int(n) for n in re.findall(r"\{F(\d+)\.", texto)}) or [1]
    return conferir_frase(AfirmacaoGerada(texto=texto, fatos=apontados), fatos)


@pytest.mark.parametrize(
    ("texto", "fatos", "final"),
    [
        ("A V14 considera lucros acima de {F1.v1} no mês.", FATOS_V14,
         "A V14 considera lucros acima de R$ 50 mil no mês."),
        ("A V15 olha rendimentos acima de {F2.v1} no ano.", FATOS_V14,
         "A V15 olha rendimentos acima de R$ 600 mil no ano."),
        ("A V14 vale para lucros apurados até {F1.v2}.", FATOS_V14,
         "A V14 vale para lucros apurados até 2025."),
        ("O TI-IMOVEL tem {F2.v1} itens.", FATOS_DEMO, "O TI-IMOVEL tem 6 itens."),
        ("{F2.v1} itens (TI-IMOVEL).", FATOS_DEMO, "6 itens (TI-IMOVEL)."),  # código no parêntese
    ],
)  # fmt: skip
def test_marcador_tipado_aceita_o_uso_do_tipo(
    texto: str, fatos: list[ClaimOut], final: str
) -> None:
    c = _conferida(texto, fatos)
    assert (c.problemas, c.texto) == ((), final)  # o valor completo, uma única vez


@pytest.mark.parametrize(
    ("texto", "fatos", "problema"),
    [
        # 1. o multiplicador é do valor: repetido ou trocado, sai
        ("A V14 considera lucros acima de {F1.v1} mil no mês.", FATOS_V14, "grandeza ou unidade"),
        ("A V15 olha rendimentos acima de {F2.v1} milhões.", FATOS_V14, "grandeza ou unidade"),
        ("A V15 olha rendimentos acima de R$ {F2.v1}.", FATOS_V14, "grandeza ou unidade"),
        ("Foram {F2.v1}% dos itens.", FATOS_DEMO, "grandeza ou unidade"),
        ("Foram {F2.v1} reais.", FATOS_DEMO, "grandeza ou unidade"),
        # 2. ano nunca como quantidade
        ("A V14 envolve {F1.v2} dossiês.", FATOS_V14, "contexto do fato"),
        ("Há {F2.v1} {F1.v2} lucros.", FATOS_V14, "contexto do fato"),
        # 3. código e valor de fatos diferentes no mesmo trecho, inclusive com parênteses
        ("TI-IMOVEL ({F3.v1} itens) e TI-CONTA-APLICACAO ({F2.v1} itens).", FATOS_DEMO,
         "único fato"),
        ("TI-IMOVEL ({F2.v1} itens) e TI-CONTA-APLICACAO ({F3.v1} itens).", FATOS_DEMO,
         "único fato"),  # a ordem certa também sai: na dúvida, descarta
        ("SINT-CT-006 ({F2.v2}) e SINT-CT-002 ({F1.v2}).", FATOS_RANKING, "único fato"),
        ("{F3.v1} itens (TI-IMOVEL).", FATOS_DEMO, "código fora"),  # formato inverso, trocado
    ],
)  # fmt: skip
def test_marcador_tipado_reprova_o_uso_fora_do_tipo(
    texto: str, fatos: list[ClaimOut], problema: str
) -> None:
    c = _conferida(texto, fatos)
    assert any(problema in p for p in c.problemas), c.problemas


def test_gerativo_todo_valor_que_sai_e_o_do_fato_com_a_grandeza_do_fato() -> None:
    """Para cada marcador dos fatos e cada vizinhança (unidade, multiplicador, grandeza certa,
    errada ou nenhuma): ou a frase sai, ou cada número do texto final é um valor do próprio fato,
    do mesmo tipo e com o multiplicador do fato, e nada de unidade foi colado ao marcador."""
    import itertools

    from irpf_ai.agents.answer.explicacao import tokens, valores_do_fato

    fatos = [*FATOS_DEMO, *FATOS_V14, *FATOS_RANKING]
    antes = ["", "R$ ", "-", "acima de ", "em ", "até ", "Seção "]
    depois = ["", " mil", " milhões", "%", " reais", " itens", " dossiês", " lucros", " no mês",
              " ativos e passivos", "º"]  # fmt: skip
    aceitas = 0
    for fato in fatos:
        do_fato = tokens(fato.texto)[0]
        for v, (a, d) in itertools.product(range(1, len(valores_do_fato(fato.texto)) + 1),
                                           itertools.product(antes, depois)):  # fmt: skip
            # Só o fato na resposta: aqui se prova o valor, não de quem ele é.
            c = conferir(f"O texto {a}{{F1.v{v}}}{d} conferido.", [1], [fato])
            if c.problemas:
                continue
            aceitas += 1
            assert d.strip() not in {"mil", "milhões", "%", "reais", "º"}, c.texto
            assert a.strip() not in {"R$", "-"}, c.texto
            for t in tokens(c.texto)[0]:
                if t.tipo != "codigo":
                    assert any(t.tipo == u.tipo and t.valor == u.valor for u in do_fato), c.texto
    assert aceitas > 0  # o teste também exercita o caminho que aceita


def test_corte_nao_zera_a_sequencia_de_falhas_do_disjuntor(settings: Settings) -> None:
    """Coruja (#197, 4): 503, 503, corte, 503 abre com o limiar 3."""
    from irpf_ai.llm import LLMUnavailableError
    from irpf_ai.llm.disjuntor import Disjuntor

    relogio = Relogio()
    d = Disjuntor(falhas_para_abrir=3, pausa_s=60, relogio=relogio)
    for erro in (LLMUnavailableError, LLMUnavailableError, LLMTruncatedError, LLMUnavailableError):
        bilhete = d.permitir()
        assert bilhete is not None
        d.concluir(bilhete, chamou=True, erro=erro)
    assert d.aberto()


async def test_corte_informa_o_erro_sem_marcar_passageira(settings: Settings) -> None:
    from irpf_ai.agents.answer.explicacao import explicar

    fake = FakeLLMGateway({"agente.explicacao": LLMTruncatedError("resposta incompleta")})
    r = await explicar(fake, pergunta="p", fatos=[_fato(FATO_IMOVEL, "Consulta:1")],
                       restante_s=lambda: 10.0, limiar=0.7)  # fmt: skip
    assert (r.erro, r.transitoria, r.claims) == (LLMTruncatedError, False, [])


@pytest.mark.parametrize(
    "texto",
    ["Na V14, o número de dossiês é {F1.v2}.", "Dossiês: {F1.v2}.", "Seção {F1.v2}."],
)
def test_ano_com_rotulo_antes_nao_vira_quantidade(texto: str) -> None:
    """Coruja (#197, rodada 2): sem pista temporal logo antes, o marcador de ano sai."""
    c = _conferida(texto, FATOS_V14)
    assert any("contexto do fato" in p for p in c.problemas), (c.texto, c.problemas)
    assert _conferida("A V14 vale para lucros apurados até {F1.v2}.", FATOS_V14).problemas == ()


# O nome e a regra da V14, como estão no seed.
V14 = _fato("V14 (consistencia), “Lucros acima de R$ 50 mil no mês sem retenção nem ata”: Lucros"
            " pagos pela mesma empresa à mesma pessoa física acima de R$ 50 mil no mês exigem"
            " retenção de 10% ou ata que aprove lucros apurados até 2025.", "Consulta:1")  # fmt: skip


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        ("A V14 trata de lucros apurados até {F1.v4}.", True),
        ("Lucros pagos acima de {F1.v2} no mês exigem retenção de {F1.v3} ou ata que aprove lucros"
         " apurados até {F1.v4}.", True),
        ("Para lucros apurados até {F1.v4}, a V14 exige a ata.", True),
        ("Se os lucros foram apurados até {F1.v4}, a V14 exige a ata.", True),
        ("A V14 trata do lucro apurado até {F1.v4}.", True),
        ("A V14 considera os lucros apurados até {F1.v4}.", True),
        ("A V14 trata de lucros apurados até o ano-calendário de {F1.v4}.", True),
        # O modelo escreveu estas em development. Antes do ano, as palavras são livres.
        ("A V14 confere se os lucros pagos pela mesma empresa à mesma pessoa física acima de {F1.v2} no"
         " mês tiveram retenção de {F1.v3} ou ata que aprove lucros apurados até {F1.v4}.", True),
        ("A regra V14 indica retenção de {F1.v3} sobre lucros pagos pela mesma empresa acima de"
         " {F1.v2} no mês, salvo se houver ata que aprove lucros apurados até {F1.v4}.", True),
        # O ano dos lucros não é o da entrega da declaração (Coruja no #308).
        ("A V14 trata da DIRPF entregue em {F1.v4}.", False),
        ("A DIRPF é entregue em {F1.v4}, e a V14 trata de lucros.", False),
        ("A V14 trata de lucros declarados até {F1.v4}.", False),
        ("A V14 trata de lucros apurados até {F1.v4}, quando a DIRPF é entregue.", False),
        ("A V14 trata de lucros apurados até {F1.v4}, ano da entrega da DIRPF.", False),
        ("A V14 trata de lucros apurados até {F1.v4}; a DIRPF é do mesmo ano.", False),
        ("O ano da entrega da DIRPF é o dos lucros apurados até {F1.v4}.", False),
        ("No calendário da DIRPF, estão os lucros apurados até {F1.v4}.", False),
        # Nem o da vigência da regra, que começa justamente no seguinte.
        ("A V14 vale até {F1.v4}.", False),
        ("A V14 vale a partir de {F1.v4}.", False),
        ("Até {F1.v4}, a V14 trata de lucros apurados.", False),
        # Nem o de outra coisa que o fato diz.
        ("A V14 trata de lucros pagos até {F1.v4}.", False),
        ("A V14 confere a retenção até {F1.v4}.", False),
        ("A V14 exige a ata em {F1.v4}.", False),
        ("A V14 trata de lucros não apurados até {F1.v4}.", False),
        ("A V14 trata de lucros nem apurados até {F1.v4}.", False),
        ("A V14 trata de lucros apurados até {F1.v4}, o da retenção.", False),
        ("A V14 trata de lucros apurados até {F1.v4}, que é o da ata.", False),
        ("A V14 trata de lucros apurados até {F1.v4}, com a entrega da DIRPF.", False),
        ("A V14 trata de lucros apurados até {F1.v4}, com a DIRPF, e apurados até {F1.v4}.", False),
        ("A V14 trata de lucros apurados até {F1.v4} pessoas físicas.", False),
        # O corte esconde do que é o ano, e a frase sai mesmo quando ele é o certo (Coruja no #308).
        ("A V14 trata dos impostos apurados até {F1.v4}.", False),
        ("A V14 trata dos impostos, apurados até {F1.v4}.", False),
        ("A V14 trata dos prejuízos, apurados até {F1.v4}.", False),
        ("A V14 trata dos impostos; apurados até {F1.v4}, exigem ata.", False),
        ("A V14 trata dos impostos \u2014 apurados até {F1.v4}.", False),
        ("A V14 trata dos impostos (apurados até {F1.v4}).", False),
        ("Apurados até {F1.v4}, os lucros exigem ata.", False),
        ("A V14 trata dos lucros, apurados até {F1.v4}.", False),
        ("A V14 trata dos lucros que foram apurados até {F1.v4}.", False),
        ("A V14 trata dos lucros e apurados até {F1.v4}.", False),
        # Em "impostos e lucros apurados", o ano é dos dois.
        ("A V14 trata de impostos e lucros apurados até {F1.v4}.", False),
        ("A V14 trata de impostos ou de lucros apurados até {F1.v4}.", False),
        ("A V14 trata da retenção e os lucros apurados até {F1.v4}.", False),
        ("A V14 trata de impostos, bem como lucros apurados até {F1.v4}.", False),
        ("A V14 trata de impostos, lucros apurados até {F1.v4}.", False),
        ("A V14 trata de impostos/lucros apurados até {F1.v4}.", False),
        ("A V14 trata de impostos (lucros apurados até {F1.v4}).", False),
        ("A V14 trata de impostos mais os lucros apurados até {F1.v4}.", False),
        ("A V14 trata de impostos além de lucros apurados até {F1.v4}.", False),
        # Nem sem vírgula, que é como a quebra de linha chega aqui. O verbo colado no nome vale.
        ("A V14 trata de impostos lucros apurados até {F1.v4}.", False),
        ("A V14 trata de:\nimpostos\nlucros apurados até {F1.v4}.", False),
        ("A V14 analisa lucros apurados até {F1.v4}.", True),
        ("A V14 trata do sócio com seus lucros apurados até {F1.v4}.", True),
        ("A V14 trata de todos os lucros apurados até {F1.v4}.", True),
        ("A V14 trata de impostos e de seus lucros apurados até {F1.v4}.", False),
        ("A V14 trata de impostos e todos os lucros apurados até {F1.v4}.", False),
        # Nem quando outro nome antes dele também pode ter sido apurado até 2025.
        ("A V14 trata dos impostos dos lucros apurados até {F1.v4}.", False),
        ("A V14 trata dos impostos sobre os lucros apurados até {F1.v4}.", False),
        ("A V14 trata dos impostos sobre a retenção de lucros apurados até {F1.v4}.", False),
        ("A V14 trata dos impostos junto com os lucros apurados até {F1.v4}.", False),
        ("A V14 trata dos impostos incluindo os lucros apurados até {F1.v4}.", False),
        ("A V14 trata dos impostos x lucros apurados até {F1.v4}.", False),
        ("A V14 trata dos impostos versus lucros apurados até {F1.v4}.", False),
        ("A V14 trata do imposto sobre lucros apurados até {F1.v4}.", True),
        ("A V14 trata do imposto sobre lucros apurado até {F1.v4}.", False),
        ("A V14 é de lucros apurados até {F1.v4}.", True),
        ("A V14 exige a retenção e a ata de lucros apurados até {F1.v4}.", True),
        ("A V14 pede a ata de aprovação de lucros apurados até {F1.v4}.", True),
        ("Os sócios aprovam lucros apurados até {F1.v4}.", True),
        ("Os casos tratam de lucros apurados até {F1.v4}.", True),
        # Dizer que eles SÃO apurados até o ano é outra regra.
        ("Na V14, os lucros são apurados até {F1.v4}.", False),
        # Nem em outra direção, nem com um mês que o fato não diz.
        ("A V14 trata de lucros apurados em {F1.v4}.", False),
        ("A V14 trata de lucros apurados desde {F1.v4}.", False),
        ("A V14 trata de lucros apurados a partir de {F1.v4}.", False),
        ("A V14 trata de lucros a partir dos apurados até {F1.v4}.", False),
        ("A V14 trata de lucros apurados até janeiro de {F1.v4}.", False),
    ],
)  # fmt: skip
def test_o_ano_so_sai_com_as_palavras_que_ele_tem_no_fato(texto: str, passa: bool) -> None:
    c = _conferida(texto, [V14])
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


def test_o_ano_sem_numero_que_o_fato_diz_cabe_na_frase_com_ano() -> None:
    fatos = [_fato("No ano, acima de R$ 600 mil, há lucros apurados até 2025.", "Consulta:1")]
    for texto, passa in (("Acima de {F1.v1} no ano, há lucros apurados até {F1.v2}.", True),
                         ("Há lucros apurados até {F1.v2} no ano.", True),
                         ("Acima de {F1.v1} por ano, há lucros apurados até {F1.v2}.", False)):  # fmt: skip
        assert (_conferida(texto, fatos).problemas == ()) is passa, texto


@pytest.mark.parametrize(
    ("fato", "frases"),
    [
        # O nome é o que concorda com a palavra ligada ao ano, e não o que está entre eles.
        ("Se houve pagamento de lucros apurados até {}.",
         {"Há pagamento de lucros apurados até {}.": True,
          "É exigida a ata de aprovação de lucros apurados até {}.": True,
          "Há pagamento de impostos apurados até {}.": False}),
        ("Pede os lucros do mês apurados até {}.", {"Há lucros do mês apurados até {}.": True,
                                                    "Há lucros apurados até {}.": False,
                                                    "Há impostos do mês apurados até {}.": False}),
        ("Pede os lucros à vista apurados até {}.",
         {"Há lucros à vista apurados até {}.": True, "Há impostos à vista apurados até {}.": False}),
        ("Pede os lucros acumulados apurados até {}.",
         {"Há lucros acumulados apurados até {}.": True,
          "Há impostos acumulados apurados até {}.": False}),
        ("Há ata aprovada em {}.", {"Pede uma ata aprovada em {}.": True,
                                          "Pede uma declaração aprovada em {}.": False}),
        ("Confere a sua retenção apurada até {}.",
         {"Há retenção apurada até {}.": True, "Há sua retenção apurada até {}.": True,
          "Há toda retenção apurada até {}.": True, "Há sua multa apurada até {}.": False}),
        # Entre um nome e o complemento dele, é o primeiro.
        ("Pede a posição de custódia em {}.", {"É exigida a posição de custódia em {}.": True,
                                               "Há imposto da posição de custódia em {}.": False,
                                               "Há uma posição de custódia em {}.": True,
                                               "Há a custódia em {}.": False,
                                               "Há um imposto de custódia em {}.": False}),
        ("Pede os saldos de custódia em {}.", {"Há saldos de custódia em {}.": True,
                                               "São exigidos saldos de custódia em {}.": True,
                                               "Há impostos de custódia em {}.": False,
                                               "Há impostos dos saldos de custódia em {}.": False}),
        ("Pede a posição de custódia de ações em {}.",
         {"Há a posição de custódia de ações em {}.": True,
          "Há imposto de custódia de ações em {}.": False}),
        ("Há multa de base vigente em {}.", {"Há imposto de base vigente em {}.": False}),
        ("Há lucros pagos a partir de {}.", {"Pede os lucros pagos desde {}.": True,
                                             "Pede os lucros pagos até {}.": False,
                                             "Pede os lucros pagos em {}.": False}),
        ("Pede a posição consolidada de custódia em {}.",
         {"Há posição consolidada de custódia em {}.": True,
          "Há declaração consolidada de custódia em {}.": False}),
        ("Pede as doações recebidas em {}.", {"Há doações recebidas em {}.": True,
                                              "Há heranças recebidas em {}.": False}),
        # O fato que não diz, na mesma oração, do que é o ano não o empresta a frase nenhuma.
        ("Os lucros, apurados até {}.", {"Os lucros apurados até {}.": False,
                                         "Os impostos, apurados até {}.": False}),
        ("Os lucros que foram apurados até {}.", {"Os lucros apurados até {}.": False,
                                                  "Há os lucros que foram apurados até {}.": False,
                                                  "Os impostos que foram apurados até {}.": False}),
        ("Os lucros já apurados até {}.", {"Os impostos já apurados até {}.": False,
                                           "Há os lucros já apurados até {}.": False}),
        ("Os lucros não apurados até {}.", {"Os impostos não apurados até {}.": False}),
        ("Os lucros devidamente apurados até {}.",
         {"Os impostos devidamente apurados até {}.": False}),
        ("Os lucros apurados pela empresa até {}.",
         {"Os impostos apurados pela empresa até {}.": False}),
        ("Os lucros acima de 50 mil até {}.", {"Os impostos acima de 50 mil até {}.": False}),
        ("Os lucros depois apurados até {}.", {"Os impostos depois apurados até {}.": False}),
        # A não ser que a frase repita o fato, palavra por palavra, do começo ao ano.
        ("Os lucros, já apurados até {}.", {"Os lucros, já apurados até {}.": True,
                                            "Os lucros, apurados até {}.": False,
                                            "Há os lucros, já apurados até {}.": False}),
        ("A V14 vale até {}.", {"A V14 vale até {}.": True, "A V15 vale até {}.": False}),
        ("Até {}.", {"Até {}.": False}),
        # Só palavra e espaço ligam: a quebra de linha e o hífen solto começam outra coisa.
        ("Há lucros apurados até {}.", {"Pede os lucros apurados\u00a0até {}.": True,
                                        "Pede os lucros apurados - até {}.": False,
                                        "Pede os lucros apurados -até {}.": False,
                                        "Pede os lucros apurados- até {}.": False,
                                        "Pede os lucros apurados, até {}.": False}),
    ],
)  # fmt: skip
def test_o_que_liga_o_ano_ao_que_ele_qualifica(fato: str, frases: dict[str, bool]) -> None:
    for forma in ("NFC", "NFD"):
        dito = [_fato(unicodedata.normalize(forma, fato.format(2025)), "Consulta:1")]
        for frase, passa in frases.items():
            c = _conferida(unicodedata.normalize(forma, frase.format("{F1.v1}")), dito)
            assert (c.problemas == ()) is passa, (forma, c.texto, c.problemas)


def test_o_mesmo_ano_em_dois_lugares_do_fato_vale_com_as_palavras_de_cada_um() -> None:
    fatos = [_fato("Há lucros apurados até 2025; há lucros pagos em 2025.", "Consulta:1")]
    for texto, passa in (("Lucros apurados até {F1.v1}.", True), ("Lucros pagos em {F1.v2}.", True),
                         ("Lucros pagos em {F1.v1}.", True), ("Lucros pagos até {F1.v1}.", False),
                         ("Lucros apurados em {F1.v2}.", False)):  # fmt: skip
        assert (_conferida(texto, fatos).problemas == ()) is passa, texto


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        ("Para o saldo de abertura, é exigida a Declaração do exercício anterior.", True),
        ("Para o saldo de abertura, é exigida a Declaração do próximo exercício.", False),
        ("Para o saldo de abertura, é exigida a Declaração do ano seguinte.", False),
        ("Para o saldo de abertura, é exigida a Declaração deste ano.", False),
        ("Para o saldo de abertura, é exigida a última Declaração.", False),
    ],
)
def test_ano_relativo_so_o_que_o_fato_diz(texto: str, passa: bool) -> None:
    """ "O ano seguinte" é uma conta do modelo: o ano vem do fato, também quando não tem número."""
    fatos = [_fato("Para o saldo de abertura, é exigido: Declaração do exercício anterior"
                   " (TD-DECLARACAO-ANTERIOR).", "Consulta:1")]  # fmt: skip
    c = _conferida(texto, fatos)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


def _fato_igual(frase: str) -> list[ClaimOut]:
    """O fato diz o mesmo que a frase, com o ano no lugar do marcador: o que passa ou reprova é só a
    forma dela, e não o que ela diz."""
    return [_fato(frase.replace("{F1.v1}", "2025"), "Consulta:1")]


def test_gerativo_ano_so_depois_de_pista_temporal_e_quantidade_nunca_depois_de_ano() -> None:
    """Lista POSITIVA (Maestro no #197): para cada rótulo, o ano passa só depois das pistas
    temporais; a quantidade nunca passa depois de "ano", "exercício" ou "ano-calendário"."""
    from irpf_ai.agents.answer.explicacao import PISTAS_TEMPORAIS, ROTULOS_DE_ANO

    pistas = ["em", "no", "ano", "ano-calendário", "exercício", "até", "desde", "entre"]
    assert len(pistas) == len(PISTAS_TEMPORAIS)  # pista nova no código entra aqui também
    outros = ["é", "Dossiês:", "Seção", "número", "total:", "com", "tem", "são", "valor"]
    for rotulo in (*pistas, *outros):
        frase = f"Lucros {rotulo} {{F1.v1}}."
        assert (_conferida(frase, _fato_igual(frase)).problemas == ()) is (rotulo in pistas), rotulo
    quantidade = [_fato("“Imóvel” (TI-IMOVEL): 6 itens.", "Consulta:1")]
    for rotulo in ("ano", "exercício", "ano-calendário"):
        assert {"ano", "exercicio", "calendario"} == ROTULOS_DE_ANO
        assert _conferida(f"Imóvel no {rotulo} {{F1.v1}} itens.", quantidade).problemas, rotulo


MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
         "setembro", "outubro", "novembro", "dezembro"]  # fmt: skip
ANTES_DO_DE = {
    # substantivo de tempo: o ano é tempo
    "tempo": ["ano", "anos", "ano-calendário", "exercício", "exercícios", "mês", "meses", "período",
              "períodos", "competência", "competências", *MESES],
    # qualquer outra palavra: o ano poderia ser lido como quantidade
    "outra": ["total", "número", "quantidade", "valor", "soma", "limite", "média", "acima",
              "cerca", "mais", "menos", "lucros", "itens", "dossiês", "declaração", "partir",
              "humano", "engano", "semanas", "dias"],
}  # fmt: skip


@pytest.mark.parametrize("preposicao", ["de", "do"])
@pytest.mark.parametrize("molde", ["Lucros no {0} {1} {{F1.v1}}.",
                                   "Lucros apurados no {0} {1} {{F1.v1}}.",
                                   "Lucros no {0}  {1}  {{F1.v1}}."])  # fmt: skip
def test_gerativo_de_antes_do_ano_so_depois_de_substantivo_de_tempo(
    molde: str, preposicao: str
) -> None:
    """Coruja no #197, issue #206: "o total de 2025" passava, porque "de" sozinho contava como
    pista temporal, para cobrir "a partir de"."""
    for palavra in ANTES_DO_DE["tempo"]:
        for forma in (palavra, palavra.capitalize()):
            frase = molde.format(forma, preposicao)
            c = _conferida(frase, _fato_igual(frase))
            assert c.problemas == (), c.texto
    for palavra in ANTES_DO_DE["outra"]:
        frase = molde.format(palavra, preposicao)
        c = _conferida(frase, _fato_igual(frase))
        assert any("contexto do fato" in p for p in c.problemas), c.texto


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        ("A V14 vale a partir de {F1.v1}.", True),
        ("A partir de {F1.v1}, a V14 vale.", False),  # sem palavra antes: na dúvida, sai
        ("A V14 vale desde dezembro de {F1.v1}.", True),
        ("Na V14, o total de {F1.v1}.", False),
        ("Na V14, o total do {F1.v1}.", False),
        ("Na V14, o valor é de {F1.v1}.", False),
        ("De {F1.v1} em diante, a V14 vale.", False),  # sem substantivo antes: na dúvida, sai
        ("O total por mês: de {F1.v1}.", False),  # a pontuação separa
        ("O total, a partir, de {F1.v1}.", False),
        ("O total do mês é de {F1.v1}.", False),
        ("A V14 vale a partir do {F1.v1}.", False),  # só "a partir de"
        # Coruja no #225: a normalização apagava o travessão, e o ano virava o limite do mês
        ("A V14 prevê um limite por mês — de {F1.v1} — para os lucros.", False),
        ("A V14 prevê um limite por mês \u2013 de {F1.v1} \u2013 para os lucros.", False),
        ("A V14 prevê um limite por mês - de {F1.v1} - para os lucros.", False),
        ("A V14 prevê um limite por ano — {F1.v1} — para os lucros.", False),
        ("A V14 prevê um limite por ano: {F1.v1}.", False),
        ("Na V14, o limite é o nº {F1.v1}.", False),  # "nº" não é "no"
        ("A V14 vale para o mês de {F1.v1}.", True),
        ("A V14 vale para o mês\u00a0de\u00a0{F1.v1}.", True),  # espaço que não quebra
        # Coruja, rodada 2: a normalização fazia de "\u2116", "nº" e "nó" a pista "no"
        ("A V14 se baseia na Lei \u2116 {F1.v1}.", False),
        ("A V14 se baseia na Lei nº {F1.v1}.", False),
        ("Na V14, a base é o nó {F1.v1}.", False),
        ("A V14 vale no {F1.v1}.", True),
        ("A V14 vale ATÉ {F1.v1}.", True),
    ],
)  # fmt: skip
def test_de_antes_do_ano_na_frase_inteira(texto: str, passa: bool) -> None:
    c = _conferida(texto, _fato_igual(texto))
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


@pytest.mark.parametrize(
    "separador",
    [" \u2014 ", "\u2014", " \u2013 ", "\u2013", " \u2015 ", " \u2011 ", " \u2212 ", " - ", ": ",
     ", ", "; ", ". ", "\u2026 ", " (", " \u201c", " / ", " \u2022 "],
)  # fmt: skip
def test_gerativo_so_espaco_separa_a_pista_do_ano(separador: str) -> None:
    """Qualquer sinal entre a pista e o ano quebra a leitura de tempo: "um limite por ano — 2025"
    põe o ano no lugar do limite. Vale para toda pista e para as duas pontas do "de"."""
    pistas = ["em", "no", "ano", "ano-calendário", "ano-calendario", "exercício", "exercicio",
              "até", "ate", "desde", "entre"]  # fmt: skip
    frases = [f"Um limite por {p}{{0}}{{{{F1.v1}}}}." for p in pistas]
    for palavra in ["a partir", *ANTES_DO_DE["tempo"]]:
        frases += [f"Um limite por {palavra}{{0}}de {{{{F1.v1}}}}.",
                   f"Um limite por {palavra} de{{0}}{{{{F1.v1}}}}."]  # fmt: skip
    for frase in frases:
        ano = _fato_igual(frase.format(" "))
        assert _conferida(frase.format(" "), ano).problemas == (), frase  # com espaço, passa
        c = _conferida(frase.format(separador), ano)
        assert c.problemas, c.texto


def test_nenhum_caractere_se_passa_por_pista_ou_por_espaco() -> None:
    """Todo caractere que alguma normalização troca por outro, em quatro posições: sozinho como
    palavra, completando o "no", entre "mês" e "de" e entre a pista e o ano."""
    from irpf_ai.agents.answer.explicacao import _pista_temporal

    suspeitos = [c for c in map(chr, range(0x80, 0x110000))
                 if c.isspace() or unicodedata.normalize("NFKD", c) != c]  # fmt: skip
    assert "\u2116" in suspeitos
    assert len(suspeitos) > 10_000
    # Outra linha: o `$` do padrão aceitava a última quebra.
    assert not any(map(_pista_temporal, ("por ano\n", "por ano \n", "por mês de \n", "por ano\t")))
    for c in suspeitos:
        assert not _pista_temporal(f"Lei {c} "), hex(ord(c))
        assert not _pista_temporal(f"Lei n{c} "), hex(ord(c))
        espaco = c in "\u00a0\u202f"  # os que não quebram linha
        assert _pista_temporal(f"limite por mês{c}de ") is espaco, hex(ord(c))
        assert _pista_temporal(f"limite por ano{c}") is espaco, hex(ord(c))


@pytest.mark.parametrize(
    "texto",
    ["O imóvel aparece em três—e só três—dossiês.", "O imóvel aparece em três\u2013dossiês.",
     "O imóvel aparece em “três”dossiês.", "O imóvel aparece em tr\u200bês dossiês.",
     "O imóvel soma seis…itens."],
)  # fmt: skip
def test_numero_por_extenso_colado_em_pontuacao_tambem_reprova(texto: str) -> None:
    """A mesma raiz: sem o travessão, "três—e" virava "trese" e o número escapava."""
    problemas = checar_camada_1(AfirmacaoGerada(texto=texto, fatos=[1]), FATOS_DEMO)
    assert any("por extenso" in p for p in problemas), problemas


# ------------------------------------- prosa nas pendências e nos rankings (#209)

FATOS_RANKING_SCORE = [
    _fato("1º: SINT-CT-006 (Zilda (sintética)), com score ponderado de 5,0000.", "Consulta:1"),
    _fato("2º: SINT-CT-004 (Débora (sintética)), com score ponderado de 4,1346.", "Consulta:1"),
    _fato("3º: SINT-CT-002 (Bruna (sintética)), com score ponderado de 3,4702.", "Consulta:1"),
]
FATOS_PENDENCIA = [
    _fato("No dossiê SINT-CT-006, o item “Carteira de ações” (Ações) está sem o documento"
          " exigido: Posição de custódia em 31/12 (TD-POSICAO-CUSTODIA).", "Consulta:1"),
    _fato("No dossiê SINT-CT-002, o item “100% de holding nas Ilhas Cayman” (Entidade) está sem"
          " o documento exigido: Demonstrações (TD-DEMONSTRACOES-CONTROLADA).", "Consulta:1"),
    _fato("Para “Imóvel” (TI-IMOVEL) basta um destes documentos (grupo G1): Escritura"
          " (TD-ESCRITURA) e Matrícula (TD-MATRICULA).", "Consulta:1"),
]  # fmt: skip


def conferir(texto: str, apontados: list[int], fatos: list[ClaimOut]) -> Any:
    from irpf_ai.agents.answer.explicacao import conferir_frase

    return conferir_frase(AfirmacaoGerada(texto=texto, fatos=apontados), fatos)


def test_o_modelo_le_o_fato_com_os_marcadores_no_lugar_dos_numeros() -> None:
    """Com os algarismos no texto do fato, o modelo às vezes os copiava ("com R$ 11.215.400,00")
    em vez de usar o marcador, e a frase reprovava."""
    from irpf_ai.agents.answer.explicacao import _fatos_numerados

    fatos = [_fato("2º: SINT-CT-002, com volume patrimonial de R$ 50 mil.", "Consulta:1"),
             _fato("Consulta sem valor nenhum.", "Consulta:1")]  # fmt: skip
    assert _fatos_numerados(fatos).splitlines() == [
        "[F1] {F1.v1}: SINT-CT-002, com volume patrimonial de {F1.v2}.",
        "     valores: {F1.v1} = 2º; {F1.v2} = R$ 50 mil",
        "[F2] Consulta sem valor nenhum.",
    ]


def test_gerativo_o_fato_copiado_com_os_marcadores_passa_e_volta_igual() -> None:
    """Copiar o fato como o modelo o recebe nunca pode reprovar, e o texto final é o do fato."""
    from irpf_ai.agents.answer.explicacao import _fatos_numerados

    totais = [_fato("A declaração tem 14 seções.", "Consulta:1"),
              _fato("Há 8 verificações de completude (1 proposta, ainda não aprovada).",
                    "Consulta:1")]  # fmt: skip
    fatos = [*FATOS_DEMO, *FATOS_V14, *FATOS_RANKING, *FATOS_RANKING_SCORE, *FATOS_PENDENCIA,
             *totais]  # fmt: skip
    lidos = [x for x in _fatos_numerados(fatos).splitlines() if x.startswith("[F")]
    assert len(lidos) == len(fatos)
    for n, (lido, fato) in enumerate(zip(lidos, fatos, strict=True), start=1):
        c = conferir(lido.removeprefix(f"[F{n}] "), [n], fatos)
        assert (c.texto, c.problemas) == (fato.texto, ())


@pytest.mark.parametrize(
    ("texto", "problema"),
    [
        ("Para TI-IMOVEL, basta um documento do grupo G1.", None),
        ("Para TI-IMOVEL, basta um documento do grupo G2.", "código fora"),
        ("Para TI-IMOVEL, basta um documento do grupo {F3.v1}.", "marcador inexistente"),
        ("Para TI-IMOVEL, bastam G11 documentos.", "código fora"),
    ],
)
def test_grupo_da_exigencia_e_codigo_do_fato(texto: str, problema: str | None) -> None:
    """O "1" de "grupo G1" não tinha marcador nem era código: toda frase que citava o grupo
    reprovava por algarismo digitado."""
    problemas = conferir(texto, [3], FATOS_PENDENCIA).problemas
    assert problemas == () if problema is None else any(problema in p for p in problemas)


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        ("Falta a posição de custódia em {F1.v1} (TD-POSICAO-CUSTODIA).", True),
        ("Falta a posição de custódia de {F1.v1} para a carteira de ações.", True),
        ("Falta a posição de custódia em {F1.v1}/2025.", False),  # ano digitado
        ("Falta a posição de custódia em 31/12.", False),  # data digitada
        ("Falta a posição de custódia em {F1.v2}.", False),  # não há segundo valor
    ],
)
def test_dia_e_mes_sem_ano_sao_uma_data_so(texto: str, passa: bool) -> None:
    from irpf_ai.agents.answer.explicacao import valores_do_fato

    assert valores_do_fato(FATOS_PENDENCIA[0].texto) == ["31/12"]
    assert (conferir(texto, [1], FATOS_PENDENCIA[:1]).problemas == ()) is passa


def test_dia_e_mes_com_ano_colado_por_marcador_reprova() -> None:
    fatos = [_fato("Saldo em 31/12 do ano-calendário 2025.", "Consulta:1")]
    assert conferir("O saldo é de {F1.v1}.", [1], fatos).problemas == ()
    assert conferir("O saldo é de {F1.v1}/{F1.v2}.", [1], fatos).problemas  # "31/12/2025"


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        # o prompt manda separar os fatos com ";": o código da linha seguinte não é a grandeza
        ("O SINT-CT-004 fica em {F2.v1} lugar, com score de {F2.v2}; SINT-CT-002, em"
         " {F3.v1}, com score de {F3.v2}.", True),
        ("O SINT-CT-004 tem score de {F2.v2}; itens no exterior não entram.", True),
        ("O SINT-CT-004 tem {F2.v2} itens; o score é outro.", False),  # grandeza inventada
        ("O SINT-CT-004 tem score de {F3.v2}; SINT-CT-002, de {F2.v2}.", False),  # trocados
    ],
)  # fmt: skip
def test_palavra_vizinha_nao_atravessa_o_ponto_e_virgula(texto: str, passa: bool) -> None:
    c = conferir(texto, [2, 3], FATOS_RANKING_SCORE)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


@pytest.mark.parametrize(
    "texto",
    [
        "O TI-IMOVEL soma {F2.v2}; itens no total.",  # "5; itens": eram 5 dossiês
        "No TI-IMOVEL há itens; {F2.v2} no total.",  # "itens; 5": a palavra é do outro trecho
        "No TI-IMOVEL há dossiês; {F2.v1} no total.",
    ],
)
def test_ponto_e_virgula_nao_deixa_o_numero_trocar_de_grandeza(texto: str) -> None:
    c = conferir(texto, [2], FATOS_DEMO)
    assert any("contexto do fato" in p for p in c.problemas), (c.texto, c.problemas)


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        ("O SINT-CT-004 ocupa o {F2.v1} lugar.", True),
        ("O SINT-CT-004 é o segundo.", False),
        ("O segundo é o SINT-CT-004.", False),
        ("O SINT-CT-004 fica em terceiro lugar.", False),
        ("Segundo lugar: SINT-CT-004.", False),
        ("Primeira posição: SINT-CT-004.", False),
        ("Na décima posição está o SINT-CT-004.", False),
        ("O SINT-CT-004, no segundo—e não no terceiro—lugar.", False),
        # Coruja no #226: depois do verbo, sem artigo e sem "lugar"
        ("O SINT-CT-004 aparece primeiro no ranking.", False),
        ("O SINT-CT-004 vem primeiro, com score de {F2.v2}.", False),
        ("O SINT-CT-004 vem segundo no ranking.", False),
        ("O SINT-CT-004 ficou segundo.", False),
        ("O SINT-CT-004 (terceiro) tem score de {F2.v2}.", False),
        ("Primeiro, o SINT-CT-004.", False),
        ("O SINT-CT-004 é o segundo o ranking todo.", False),
        ("O SINT-CT-004 está entre os terceiros colocados.", False),
        ("O SINT-CT-004 aparece por último.", False),
        ("O SINT-CT-004 é o penúltimo.", False),
        # "segundo" preposição e "terceiros" pessoas não são posição
        ("Segundo o score ponderado, o SINT-CT-004 tem {F2.v2}.", True),
        ("O SINT-CT-004, segundo o critério, tem score de {F2.v2}.", True),
        ("O SINT-CT-004 está em {F2.v1} lugar segundo o critério.", True),
        ("O SINT-CT-004 é o número um.", False),
        ("O SINT-CT-004 aparece primeiramente.", False),
        ("O SINT-CT-004 declara bens de terceiros.", True),
    ],
)
def test_posicao_por_extenso_nao_e_conferivel(texto: str, passa: bool) -> None:
    """ "O segundo é..." é número que o modelo digitou: a posição sai do marcador ("2º")."""
    problemas = conferir(texto, [2], FATOS_RANKING_SCORE).problemas
    assert (problemas == ()) is passa, problemas
    if not passa:
        assert any("por extenso" in p for p in problemas), problemas


@pytest.mark.parametrize(
    ("texto", "apontados", "passa"),
    [
        ("O SINT-CT-006 lidera o ranking.", [1], True),  # o fato dele é o "1º"
        ("O líder do ranking é o SINT-CT-006.", [1], True),
        ("Zilda está no topo do ranking.", [1], True),
        ("O SINT-CT-006 é o mais complexo.", [1], True),
        ("O SINT-CT-006 lidera; SINT-CT-004 tem score de {F2.v2}.", [1, 2], True),
        ("O SINT-CT-006 tem score de {F1.v2}; lidera o ranking.", [1], True),
        ("O SINT-CT-004 lidera o ranking.", [2], False),
        ("O SINT-CT-004 encabeça o ranking.", [2], False),
        ("O SINT-CT-004 está no topo.", [2], False),
        ("Débora está à frente.", [2], False),
        ("O SINT-CT-004 é o mais complexo.", [2], False),
        ("O SINT-CT-004 tem o maior score.", [2], False),
        ("O SINT-CT-002 tem o menor score.", [3], False),
        ("O SINT-CT-006 aparece; SINT-CT-004 lidera.", [1, 2], False),
        # quem fala do ranking diz a posição, pelo marcador
        ("O SINT-CT-004 está em {F2.v1} lugar no ranking.", [2], True),
        ("O SINT-CT-004 está em {F2.v1} lugar entre os mais complexos.", [2], True),
        ("O SINT-CT-004 está em {F2.v1} lugar entre os dossiês mais complexos.", [2], True),
        ("O SINT-CT-004 está entre os mais complexos.", [2], False),
        ("O SINT-CT-004 é o mais complexo, em {F2.v1} lugar.", [2], False),
        ("O SINT-CT-004 abre o ranking.", [2], False),
        ("O SINT-CT-004 aparece no início da lista.", [2], False),
        ("O SINT-CT-004 é o campeão do ranking.", [2], False),
        # comparar valores é do código, nunca do modelo
        ("O SINT-CT-006 tem score maior que o SINT-CT-004.", [1, 2], False),
        # a ordem relativa depende de outro dossiê, e a frase dele pode cair
        ("O SINT-CT-004 aparece logo atrás.", [2], False),
        ("Em seguida, o SINT-CT-004 tem score de {F2.v2}.", [2], False),
        ("Na sequência vem o SINT-CT-004.", [2], False),
        ("O SINT-CT-006 aparece, seguido do SINT-CT-004.", [1, 2], False),
        ("O SINT-CT-004 fica abaixo do SINT-CT-006.", [1, 2], False),
        ("O SINT-CT-004 fica para trás.", [2], False),
        ("O SINT-CT-004 é o vice.", [2], False),
        ("O SINT-CT-004 vem depois.", [2], False),
        ("O SINT-CT-004 tem o mesmo score.", [2], False),
        ("O SINT-CT-004 supera todos.", [2], False),
        # dois dossiês no mesmo trecho é comparação, com qualquer verbo
        ("O SINT-CT-004 perde para o SINT-CT-006.", [1, 2], False),
        ("Débora não alcança Zilda.", [1, 2], False),
        ("O SINT-CT-006 e o SINT-CT-004 têm scores próximos.", [1, 2], False),
        ("O SINT-CT-006 aparece; o SINT-CT-004, também.", [1, 2], True),
    ],
)
def test_lideranca_e_ordem_em_palavras(texto: str, apontados: list[int], passa: bool) -> None:
    c = conferir(texto, apontados, FATOS_RANKING_SCORE)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)
    if not passa:
        assert any("em palavras" in p for p in c.problemas), c.problemas


def test_quem_divide_o_1o_lugar_nao_lidera() -> None:
    """O fato de um não diz que há outro no mesmo lugar, e o juiz só vê o fato apontado."""
    empate = [FATOS_RANKING_SCORE[0],
              _fato("1º: SINT-CT-004 (Débora (sintética)), com score ponderado de 5,0000.",
                    "Consulta:1")]  # fmt: skip
    assert conferir("O SINT-CT-006 é o mais complexo.", [1], empate).problemas
    assert conferir("O SINT-CT-006 está em {F1.v1} lugar.", [1], empate).problemas == ()


def test_comparacao_fora_do_ranking_e_do_codigo() -> None:
    for texto in ("O imóvel é o tipo mais comum.", "O imóvel tem mais itens."):
        assert conferir(texto, [2], TIPOS).problemas, texto
    assert conferir("Imóveis superam os empréstimos concedidos.", [2, 4], TIPOS).problemas
    assert conferir("Imóveis e TI-CONTA-APLICACAO aparecem.", [2, 3], TIPOS).problemas == ()
    for texto, n in (("Há {F1.v1} tipos de ativo, todos em ao menos um dossiê.", 1),
                     ("O imóvel aparece em pelo menos um dossiê.", 2)):  # fmt: skip
        assert conferir(texto, [n], TIPOS).problemas == (), texto
    for texto in ("A V14 trata de lucros acima de {F1.v1} no mês.",  # limite da regra, não ordem
                  "A V14 trata de lucros que superam a isenção.",
                  "A V14 trata de lucros acima de {F1.v1} no mês, sem regra de retenção.",
                  "A V14 compara os lucros com a ata e vice-versa."):  # fmt: skip
        assert conferir(texto, [1], FATOS_V14).problemas == (), texto
    criterio = _fato("Critério “Ativos e passivos”: total de itens do dossiê.", "Consulta:1")
    so_um = [criterio, FATOS_RANKING[0]]  # falar do ranking sem falar de ninguém
    assert conferir("O ranking usa o total de itens.", [1, 2], so_um).problemas == ()


def test_ano_nao_usa_pista_temporal_de_outro_trecho() -> None:
    c = _conferida("A V14 vale no ano; {F1.v2} em diante.", FATOS_V14)
    assert any("contexto do fato" in p for p in c.problemas), (c.texto, c.problemas)


# ------------------------------- conectivo da 1ª frase que ficou (smoke do Farol, eval_run 43)


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Também há verificações de consistência.", "Há verificações de consistência."),
        ("Além disso, há {x} itens.", "Há {x} itens."),
        ("ainda há verificações.", "Há verificações."),
        # locuções em que "ainda" muda o sentido: ficam (revisão do Coruja no #211)
        ("Ainda que o imóvel apareça, falta a escritura.",
         "Ainda que o imóvel apareça, falta a escritura."),
        ("Ainda assim, o imóvel aparece.", "Ainda assim, o imóvel aparece."),
        ("Ainda mais itens aparecem.", "Ainda mais itens aparecem."),
        ("Ainda não há escritura.", "Ainda não há escritura."),
        ("Da mesma forma, o imóvel aparece.", "O imóvel aparece."),
        ("Por outro lado, o CT-001 aparece.", "O CT-001 aparece."),
        ("Há também verificações.", "Há também verificações."),  # só no começo
        ("Também", "Também"),  # sem resto: fica
    ],
)  # fmt: skip
def test_sem_conectivo_inicial(texto: str, esperado: str) -> None:
    from irpf_ai.agents.answer.explicacao import sem_conectivo_inicial

    assert sem_conectivo_inicial(texto) == esperado


async def test_resumo_nao_comeca_por_tambem_quando_a_primeira_frase_cai(
    settings: Settings,
) -> None:
    """A 1ª frase gerada é reprovada (algarismo digitado) e a 2ª fica: o resumo começa por ela sem
    o "Também", com a maiúscula. O conectivo sai de toda frase: o juiz vê o que se mostra."""
    gerada = ExplicacaoGerada(
        afirmacoes=[
            AfirmacaoGerada(texto="O imóvel aparece em 1 dossiê.", fatos=[2]),
            AfirmacaoGerada(texto="Também, o imóvel aparece em {F2.v2} dossiê, o CT-001.",
                            fatos=[2]),
            AfirmacaoGerada(texto="Além disso, o imóvel tem {F2.v1} item.", fatos=[2]),
        ],
        abstencao=None,
    )  # fmt: skip
    fake = FakeLLMGateway({
        "agente.explicacao": gerada,
        "agente.juiz": {"vereditos": [{"indice": 0, "veredito": "sustentada"},
                                      {"indice": 1, "veredito": "sustentada"}]},
    })  # fmt: skip
    r = resultado(await rodar(_agente(settings, fake), requisicao()))

    prosa = [c.texto for c in r.claims if c.origem == "llm"]
    assert prosa == ["O imóvel aparece em 1 dossiê, o CT-001.", "O imóvel tem 1 item."]
    assert r.answer.startswith("**Resumo:** O imóvel aparece em 1 dossiê, o CT-001.")


# --------------------- cada frase se entende sozinha (#209; smoke do Farol, Coruja no #226)

LISTA = [
    _fato("Há 7 verificações de consistência.", "Consulta:1"),
    _fato("V08 (consistencia), “Informes”: os informes batem com as fontes.", "Consulta:1",
          "Verificacao:V08"),
    _fato("V13 (consistencia), “Doações”: doador e donatário batem.", "Consulta:1",
          "Verificacao:V13"),
]  # fmt: skip
TIPOS = [
    _fato("A ontologia tem 3 tipos de ativo; 3 aparecem em ao menos um dossiê.", "Consulta:1"),
    _fato("“Imóvel” (TI-IMOVEL): 6 itens em 2 dossiês: SINT-CT-001 e SINT-CT-003.", "Consulta:1"),
    _fato("“Conta bancária ou aplicação financeira” (TI-CONTA-APLICACAO): 4 itens em 3 dossiês:"
          " SINT-CT-001, SINT-CT-002 e SINT-CT-003.", "Consulta:1"),
    _fato("“Empréstimo concedido” (TI-EMPRESTIMO-CONCEDIDO): 1 item em 1 dossiê: SINT-CT-004.",
          "Consulta:1"),
]  # fmt: skip
SECOES = [
    _fato("A declaração tem 14 seções.", "Consulta:1"),
    _fato("Seção 9, “Pagamentos efetuados”: subsidiada por 5 tipos de documento.", "Consulta:1"),
    _fato("Seção 11, “Bens e direitos”: subsidiada por 13 tipos de documento; nela se declaram"
          " TI-IMOVEL e TI-CONTA-APLICACAO.", "Consulta:1"),
]  # fmt: skip
UM_DOSSIE = [
    _fato("No dossiê SINT-CT-006, o item “Carteira de ações” (Ações) está sem o documento"
          " exigido: Posição de custódia (TD-POSICAO-CUSTODIA).", "Consulta:1"),
    _fato("No dossiê SINT-CT-006, o item “Sala comercial” (Imóvel) está sem documento exigido;"
          " basta um destes: Escritura (TD-ESCRITURA) ou Matrícula (TD-MATRICULA).",
          "Consulta:1"),
]  # fmt: skip


@pytest.mark.parametrize(
    ("texto", "apontados", "passa"),
    [
        # Coruja no #226: o score do 004 ia para o 006, porque o trecho do meio não tem código
        ("O SINT-CT-006 lidera; seu score é {F2.v2}; SINT-CT-004 vem em seguida.", [1, 2], False),
        ("O SINT-CT-006 aparece; seu score é {F2.v2}; SINT-CT-004 aparece.", [1, 2], False),
        ("O SINT-CT-006 tem score de {F1.v2}; o outro, de {F2.v2}.", [1, 2], False),
        ("O SINT-CT-006 aparece; SINT-CT-004 aparece; o score é {F2.v2}.", [1, 2], False),
        ("O score é {F2.v2}; SINT-CT-004 aparece.", [2], False),  # o dono só vem depois
        ("O score ponderado é {F2.v2}.", [2], False),  # de quem?
        # controles: cada trecho nomeia o dono, ou a frase só falou dele até ali
        ("O SINT-CT-006 tem score de {F1.v2}; SINT-CT-004 tem score de {F2.v2}.", [1, 2], True),
        ("O SINT-CT-006 ocupa o {F1.v1} lugar; seu score é {F1.v2}.", [1], True),
        ("Com score de {F2.v2}, o SINT-CT-004 ocupa o {F2.v1} lugar.", [2], True),
        # o nome só vem depois do número: até ali ele é do sujeito de antes
        ("O SINT-CT-004 aparece; tem score de {F1.v2}, e o SINT-CT-006 aparece.", [1, 2], False),
        ("O SINT-CT-004 aparece; com score de {F1.v2}, o SINT-CT-006 aparece.", [1, 2], False),
        ("O total é de {F1.v2}, e o SINT-CT-006 aparece.", [1], False),
        ("O dossiê tem score de {F1.v2} — SINT-CT-006 aparece.", [1], False),
        ("O {F2.v1} lugar é do SINT-CT-004, com score de {F2.v2}.", [2], True),
        ("Pelo critério, {F2.v1} lugar: SINT-CT-004, com score de {F2.v2}.", [2], True),
        # o nome da pessoa vale como o código do dossiê, para aceitar e para reprovar
        ("Débora tem score de {F2.v2}.", [2], True),
        ("Zilda tem score de {F2.v2}.", [2], False),
        ("O SINT-CT-004 (Zilda) tem score de {F2.v2}.", [2], False),
        ("O SINT-CT-004 aparece; o score de Zilda é {F2.v2}.", [2], False),
    ],
)
def test_numero_so_vale_no_trecho_que_nomeia_o_dono(
    texto: str, apontados: list[int], passa: bool
) -> None:
    c = conferir(texto, apontados, FATOS_RANKING_SCORE)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


@pytest.mark.parametrize(
    ("texto", "apontados", "fatos", "passa"),
    [
        ("Imóveis somam {F2.v1} itens em {F2.v2} dossiês.", [2], TIPOS, True),
        ("Imóveis somam {F3.v1} itens.", [3], TIPOS, False),  # os 4 itens são das contas
        ("Contas bancárias ou aplicações financeiras somam {F3.v1} itens.", [3], TIPOS, True),
        ("Há {F2.v1} itens de imóvel.", [2], TIPOS, True),
        ("Os {F2.v1} itens de imóvel ficam em {F2.v2} dossiês.", [2], TIPOS, True),
        ("{F2.v1} itens são de imóvel.", [2], TIPOS, True),
        ("A lista soma {F2.v1} itens, e TI-IMOVEL aparece.", [2], TIPOS, False),
        ("A lista soma {F2.v1} itens, e TI-IMOVEL aparece.", [2], TIPOS[:2], False),
        ("Contas somam {F3.v1} itens.", [3], TIPOS, False),  # rótulo pela metade: na dúvida, sai
        ("Imóveis e contas somam {F2.v1} itens.", [2], TIPOS, False),  # para reprovar, basta ela
        # os 6 itens são do tipo, em dois dossiês; o 1 item do empréstimo é mesmo do 004
        ("O SINT-CT-001 tem {F2.v1} itens de TI-IMOVEL.", [2], TIPOS, False),
        ("O SINT-CT-001 tem {F2.v1} itens.", [2], TIPOS, False),
        ("O SINT-CT-001 tem {F2.v1} itens.", [2], TIPOS[:2], False),  # nem com um dono só
        ("O SINT-CT-003 tem imóveis; são {F2.v1} itens.", [2], TIPOS[:2], False),
        ("O SINT-CT-004 tem {F4.v1} item de empréstimo concedido.", [4], TIPOS, True),
        ("O SINT-CT-004 tem {F4.v1} item.", [4], TIPOS, False),  # item de quê?
        # o total não é de ninguém
        ("Há {F1.v1} tipos de ativo; TI-IMOVEL soma {F2.v1} itens.", [1, 2], TIPOS, True),
        ("TI-IMOVEL aparece; há {F1.v1} tipos de ativo.", [1, 2], TIPOS, True),
        (
            "Imóveis aparecem; empréstimos concedidos, também; há {F4.v1} item.",
            [2, 4],
            TIPOS,
            False,
        ),
        ("TI-IMOVEL aparece; tem {F1.v1} tipos de ativo.", [1, 2], TIPOS, False),
        ("Há {F1.v1} tipos de ativo em imóveis.", [1, 2], TIPOS, False),
        ("Os {F1.v1} tipos de ativo são imóveis.", [1, 2], TIPOS, False),
        ("TI-IMOVEL aparece, e o dossiê tem {F2.v1} itens.", [2], TIPOS, False),
        ("Imóveis têm {F1.v1} tipos de ativo.", [1, 2], TIPOS, False),
        # seção: pelo número (que vem do marcador) ou pelo nome
        (
            "A seção {F2.v1}, “Pagamentos efetuados”, recebe {F2.v2} tipos de documento.",
            [2],
            SECOES,
            True,
        ),
        (
            "A seção {F2.v1}, “Pagamentos efetuados”, recebe {F3.v2} tipos de documento.",
            [2, 3],
            SECOES,
            False,
        ),
        ("“Bens e direitos” recebe {F3.v2} tipos de documento.", [3], SECOES, True),
        ("“Bens e direitos” recebe {F2.v2} tipos de documento.", [2], SECOES, False),
        ("O TI-IMOVEL recebe {F3.v2} tipos de documento.", [3], SECOES, False),
    ],
)
def test_dono_do_numero_na_ontologia(
    texto: str, apontados: list[int], fatos: list[ClaimOut], passa: bool
) -> None:
    c = conferir(texto, apontados, fatos)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


COMPARACOES = [
    "assim como {o}", "como {o}", "tal como {o}", "tal qual {o}", "igual a {o}", "a exemplo de {o}",
    "ao contrário de {o}", "diferente de {o}", "ao lado de {o}", "junto com {o}", "com {o}",
    "além de {o}", "em relação a {o}", "comparado a {o}", "em comparação com {o}", "mais que {o}",
    "do mesmo modo que {o}", "bem como {o}", "à semelhança de {o}", "perto de {o}", "versus {o}",
    "exceto {o}", "frente a {o}", "e também {o}", "sem {o}", "por {o}", "até {o}", "entre {o}",
]  # fmt: skip


@pytest.mark.parametrize("comparacao", COMPARACOES)
@pytest.mark.parametrize(
    "molde",
    [
        # Coruja no #226: os 4 do 002 iam para o 006, que tem 8
        "O SINT-CT-006 lidera; {c}, tem {{F2.v2}} ativos e passivos.",
        "O SINT-CT-006 lidera; {c}, seu total é de {{F2.v2}} ativos e passivos.",
        "O seu total, {c}, é de {{F2.v2}} ativos e passivos.",
        "O total, {c}, é de {{F2.v2}} ativos e passivos.",
        "O total {c} é de {{F2.v2}} ativos e passivos.",
        "No ranking, {c}, há {{F2.v2}} ativos e passivos.",
        "Há {{F2.v2}} ativos e passivos, {c}.",
        "Os {{F2.v2}} ativos e passivos, {c}, aparecem.",
        "O total, {c}, aparece; são {{F2.v2}} ativos e passivos.",
    ],
)
def test_quem_so_aparece_na_comparacao_nao_e_o_dono(molde: str, comparacao: str) -> None:
    for nome in ("o SINT-CT-002", "o do SINT-CT-002", "o dossiê SINT-CT-002"):
        texto = molde.format(c=comparacao.format(o=nome))
        c = conferir(texto, [1, 2], FATOS_RANKING)
        assert c.problemas, c.texto


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        # controles do Coruja no #226
        ("O SINT-CT-006 lidera; o SINT-CT-002 tem {F2.v2} ativos e passivos.", True),
        ("O SINT-CT-006 lidera; seu total é de {F1.v2} ativos e passivos.", True),
        # antes do nome, só o que o apresenta
        ("O SINT-CT-006 lidera; já o dossiê SINT-CT-002 tem {F2.v2} ativos e passivos.", True),
        ("O total do SINT-CT-002 é de {F2.v2} ativos e passivos.", True),
        ("No SINT-CT-002, há {F2.v2} ativos e passivos.", True),
        ("Pelo critério de complexidade, o SINT-CT-002 tem {F2.v2} ativos e passivos.", True),
        ("Pelo critério de complexidade, SINT-CT-002 tem {F2.v2} ativos e passivos.", True),
        (
            "SINT-CT-002 fica em {F2.v1} lugar entre os dossiês, com {F2.v2} ativos e passivos.",
            True,
        ),
        ("Pelo critério, o {F2.v1} lugar é do SINT-CT-002, com {F2.v2} ativos e passivos.", True),
        (
            "SINT-CT-002 fica em {F2.v1}\u00a0lugar, por volume, com {F2.v2} ativos e passivos.",
            True,
        ),
        ("Com {F2.v2} ativos e passivos, o SINT-CT-002 fica em {F2.v1} lugar.", True),
        ("Há {F2.v2} ativos e passivos no SINT-CT-002.", True),
        ("O total e o do SINT-CT-002 são de {F2.v2} ativos e passivos.", False),
        ("O total é o do SINT-CT-002: {F2.v2} ativos e passivos.", False),
        ("Há {F2.v2} ativos e passivos, e o SINT-CT-002 aparece.", False),  # há onde?
        ("Há em média {F2.v2} ativos e passivos no SINT-CT-002.", False),
        # o nome está no trecho, e o número é de outro
        ("O SINT-CT-002 aparece, e o outro tem {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece, e o anterior tem {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece junto de um dossiê com {F2.v2} ativos e passivos.", False),
        ("SINT-CT-002 à parte, tem {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece, e a média é de {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece (o conjunto tem {F2.v2} ativos e passivos).", False),
        ("O SINT-CT-002 aparece, e o total é de {F2.v2} ativos e passivos.", True),
        ("O SINT-CT-002 aparece, e o seu total é de {F2.v2} ativos e passivos.", True),
        # depois do número também: o trecho inteiro é lido
        ("O SINT-CT-002 aparece, e {F2.v2} ativos e passivos são de outro dossiê.", False),
        ("O SINT-CT-002 aparece, e {F2.v2} ativos e passivos são do conjunto.", False),
        ("O SINT-CT-002 tem {F2.v2} ativos e passivos na média.", False),
        ("O SINT-CT-002 tem {F2.v2} ativos e passivos como os outros.", False),
        ("O SINT-CT-002 tem {F2.v2} ativos e passivos por item.", False),
        ("O SINT-CT-002 tem além de {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece, sem {F2.v2} ativos e passivos.", False),
        # o substantivo de outro tipo é outro sujeito
        ("O SINT-CT-002 aparece, e a seção tem {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece, e a regra tem {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece, e o item tem {F2.v2} ativos e passivos.", False),
        # e outro dossiê pode aparecer sem nome
        ("O SINT-CT-002 aparece, e o dossiê tem {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 e o dossiê com {F2.v2} ativos e passivos aparecem.", False),
        ("O SINT-CT-002 aparece com o que tem {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece com o de {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 chega ao dossiê de {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 e os seus têm {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece entre os que têm {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece entre os dossiês com {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece, com {F2.v2} ativos e passivos de diferença.", False),
        ("No SINT-CT-002, {F2.v2} ativos e passivos são de terceiros.", False),
        ("Os {F2.v2} ativos e passivos são do SINT-CT-002.", True),
        # e no adverbial do começo
        ("Em média, o SINT-CT-002 tem {F2.v2} ativos e passivos.", False),
        ("Para todos, o SINT-CT-002 tem {F2.v2} ativos e passivos.", False),
        ("Com a média de {F2.v2} ativos e passivos, o SINT-CT-002 aparece.", False),
        ("O SINT-CT-002 tem até {F2.v2} ativos e passivos.", False),
        ("Ao seu lado, o SINT-CT-002 tem {F2.v2} ativos e passivos.", False),
        ("Pelo seu total, o SINT-CT-002 tem {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece com o total do que tem {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece; O QUE tem {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002, no dossiê SINT-CT-002, tem {F2.v2} ativos e passivos.", True),
        ("No dossie\u0302 SINT-CT-002, ha\u0301 {F2.v2} ativos e passivos.", True),  # sem compor
        # sem nome, o trecho só continua com o mesmo sujeito
        ("O SINT-CT-002 aparece; com {F2.v2} ativos e passivos.", True),
        ("O SINT-CT-002 aparece; tem {F2.v2} ativos e passivos.", True),
        ("O SINT-CT-002 aparece; o anterior tem {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece; um dossiê tem {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece; todos têm {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece; os dois somam {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece; a soma geral é de {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece; no total dos dossiês, são {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece; a lista tem {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece; o contribuinte com {F2.v2} ativos e passivos aparece.", False),
        ("O SINT-CT-002 aparece; entre os dossiês há {F2.v2} ativos e passivos.", False),
        ("O SINT-CT-002 aparece; o total é de {F2.v2} ativos e passivos entre os dossiês.", False),
        # retomada com artigo
        ("O seu total inclui o do SINT-CT-002.", False),
        ("A sua carteira aparece, como a do SINT-CT-002.", False),
        ("O referido dossiê aparece, como o SINT-CT-002.", False),
    ],
)
def test_o_dono_do_numero_e_o_sujeito_do_trecho(texto: str, passa: bool) -> None:
    c = conferir(texto, sorted({1, 2} if "006" in texto else {2}), FATOS_RANKING)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


# Jeitos de o trecho (ou a frase) seguinte levar a outro o número que acabou de ser dito.
EXTENSOES = [
    "{o} também", "e {o}", "e {o} também", "assim como {o}", "tal como {o}", "igual a {o}",
    "o mesmo vale para {o}", "com {o} ocorre o mesmo", "esses são de {o}", "são de {o}",
    "ambos com {o}", "{o} idem", "{o}, igualmente", "{o} tem isso", "{o} tem", "{o} já tem",
    "{o} tem esse total", "{o} aparece com esse número", "{o} tem total igual",
    "{o} repete o total", "{o} acompanha", "{o} tem a quantidade citada", "{o}, na mesma linha",
    "no exterior, {o} possui", "nos dossiês, {o} traz",
]  # fmt: skip


@pytest.mark.parametrize("extensao", EXTENSOES)
def test_o_trecho_sem_numero_nao_leva_o_numero_do_vizinho(extensao: str) -> None:
    """O SINT-CT-002 tem 4 ativos e passivos, e o SINT-CT-006 tem 8."""
    for nome in ("o SINT-CT-006", "SINT-CT-006"):
        outro = extensao.format(o=nome)
        c = conferir(f"O SINT-CT-002 tem {{F2.v2}} ativos e passivos; {outro}.", [1, 2],
                     FATOS_RANKING)  # fmt: skip
        assert c.problemas, c.texto
    c = conferir(f"TI-IMOVEL soma {{F2.v1}} itens; {extensao.format(o='TI-CONTA-APLICACAO')}.",
                 [2, 3], TIPOS)  # fmt: skip
    assert c.problemas, c.texto


@pytest.mark.parametrize("extensao", EXTENSOES)
def test_a_frase_seguinte_nao_leva_o_numero_da_anterior(extensao: str) -> None:
    """As duas frases ficam na resposta, uma depois da outra: "O SINT-CT-002 tem 4 ativos e
    passivos. O SINT-CT-006 também."."""
    frase = extensao.format(o="o SINT-CT-006")
    c = conferir(f"{frase[0].upper()}{frase[1:]}.", [1], FATOS_RANKING)
    assert c.problemas, c.texto


@pytest.mark.parametrize(
    ("texto", "apontados", "fatos", "passa"),
    [
        ("O SINT-CT-006 lidera; o SINT-CT-002 tem {F2.v2} ativos e passivos.", [1, 2],
         FATOS_RANKING, True),
        ("O SINT-CT-006 aparece no ranking; o SINT-CT-002 tem {F2.v2} ativos e passivos.", [1, 2],
         FATOS_RANKING, True),
        ("O SINT-CT-006 tem total igual; o SINT-CT-002 tem {F2.v2} ativos e passivos.", [1, 2],
         FATOS_RANKING, False),
        ("O SINT-CT-002 tem {F2.v2} ativos e passivos; um dossiê também tem.", [2],
         FATOS_RANKING, False),
        ("O SINT-CT-006 lidera.", [1], FATOS_RANKING, True),
        ("O SINT-CT-006 aparece no ranking.", [1], FATOS_RANKING, True),
        ("O SINT-CT-006 reúne ativos e passivos.", [1], FATOS_RANKING, True),
        # nos tipos, o texto livre vale, mas não o que aponta para a frase de cima
        ("TI-CONTA-APLICACAO também.", [3], TIPOS, False),
        ("TI-CONTA-APLICACAO tem esse total.", [3], TIPOS, False),
        ("Com TI-CONTA-APLICACAO ocorre o mesmo.", [3], TIPOS, False),
        ("TI-CONTA-APLICACAO também aparece nos dossiês.", [3], TIPOS, True),
        ("TI-CONTA-APLICACAO tem o mesmo total.", [3], TIPOS, False),
        ("TI-CONTA-APLICACAO tem total igual nos dossiês.", [3], TIPOS, False),
        ("Em TI-CONTA-APLICACAO, o mesmo acontece.", [3], TIPOS, False),
        ("TI-IMOVEL soma {F2.v1} itens; o mesmo vale para a lista.", [2], TIPOS, False),
        ("Contas bancárias ou aplicações financeiras estão com o total.", [3], TIPOS, False),
        ("TI-IMOVEL soma {F2.v1} itens; e contas bancárias.", [2, 3], TIPOS, False),
        ("TI-CONTA-APLICACAO aparece; TI-IMOVEL soma {F2.v1} itens.", [2, 3], TIPOS, True),
        # o número que é só parte do nome não é número próprio
        ("A seção {F2.v1} tem {F2.v2} tipos de documento; e a seção {F3.v1}.", [2, 3], SECOES, False),
        ("A seção {F2.v1} tem {F2.v2} tipos de documento; a seção {F3.v1} também.", [2, 3], SECOES,
         False),
        ("A seção {F2.v1} tem {F2.v2} tipos de documento; a seção {F3.v1} tem {F3.v2} tipos.",
         [2, 3], SECOES, True),
        # depois do total da resposta também
        ("A ontologia tem {F1.v1} tipos de ativo; TI-IMOVEL também.", [1, 2], TIPOS, False),
        ("A ontologia tem {F1.v1} tipos de ativo; TI-IMOVEL aparece nos dossiês.", [1, 2], TIPOS,
         True),
        # o código de outro no predicado já diz algo
        ("TI-IMOVEL está no SINT-CT-001.", [2], TIPOS, True),
        # "citado" sozinho diz algo; "o total citado" é o da frase de cima
        ("O SINT-CT-006 é citado no exterior.", [1], FATOS_RANKING, True),
        ("O SINT-CT-006 tem o total citado.", [1], FATOS_RANKING, False),
        ("O SINT-CT-006 tem o mesmo total.", [1], FATOS_RANKING, False),
        ("O SINT-CT-006 tem tantos ativos e passivos.", [1], FATOS_RANKING, False),
        ("O SINT-CT-006 tem aquilo.", [1], FATOS_RANKING, False),
        ("O SINT-CT-006 tem aquele total.", [1], FATOS_RANKING, False),
        ("O SINT-CT-006 tem isto.", [1], FATOS_RANKING, False),
        ("O SINT-CT-006 tem bens no exterior, isto é, fora do país.", [1], FATOS_RANKING, True),
        ("No SINT-CT-006, o mesmo acontece.", [1], FATOS_RANKING, False),
        # o nome do titular é nome, e não predicado
        ("Bruna está com o total.", [3], FATOS_RANKING_SCORE, False),
        ("Por esse critério, o SINT-CT-002 tem {F2.v2} ativos e passivos.", [2],
         FATOS_RANKING, False),
        ("O SINT-CT-002 tem {F2.v2} ativos e passivos por esse critério.", [2],
         FATOS_RANKING, True),
    ],
)  # fmt: skip
def test_o_que_o_trecho_sem_numero_pode_dizer(
    texto: str, apontados: list[int], fatos: list[ClaimOut], passa: bool
) -> None:
    c = conferir(texto, apontados, fatos)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


REGRAS = [
    _fato("V01 (completude), “Bem sem documento”: Cada bem declarado tem documento.", "Consulta:1"),
    _fato("V16 (consistência), “Saldo igual ao do ano anterior”: a diferença do contribuinte fica "
         "acima de R$ 50 mil.", "Consulta:1"),
    _fato("“Participação societária” (TI-PARTICIPACAO-SOCIETARIA) exige Balanço (TD-BALANCO) e, se "
         "houve pagamento de lucros apurados até 31/12/2025, Ata (TD-ATA).", "Consulta:1"),
    _fato("V17 (completude), “Rendimentos acima de R$ 600 mil”: acima de R$ 600 mil no ano, o "
         "contribuinte precisa de documentos de suporte.", "Consulta:1"),
]  # fmt: skip


@pytest.mark.parametrize(
    ("texto", "apontados", "passa"),
    [
        ("A V16 trata de diferença acima de {F2.v1}.", [2], True),
        ("A V01 aparece; a V16 trata de diferença acima de {F2.v1}.", [1, 2], True),
        # "igual" está no fato da V16, e mesmo assim não apresenta ninguém
        ("A V01 trata de documento; igual a V16, fica acima de {F2.v1}.", [1, 2], False),
        # "contribuinte" está no fato, "os contribuintes" são outros
        ("A V16 trata de saldo; os titulares ficam acima de {F2.v1}.", [2], False),
        ("A V16 sinaliza contribuintes com diferença acima de {F2.v1}.", [2], True),
        # fórmulas que só valem inteiras
        ("Para participação societária, é exigido balanço, além da ata, conforme o caso, de lucros"
         " apurados até {F3.v1}.", [3], True),
        ("A V16 trata de diferença no exercício de {F3.v1}.", [2, 3], False),
        # o valor que está no nome da verificação não é número próprio dela
        ("A V16 trata de diferença acima de {F2.v1}; a V17 exige suporte acima de {F4.v2}.", [2, 4],
         True),
        ("A V16 trata de diferença acima de {F2.v1}; a V17, “Rendimentos acima de {F4.v1}”,"
         " também.", [2, 4], False),
        # o nome da verificação já diz o que ela faz
        ("A V01, bem sem documento; a V16 trata de diferença acima de {F2.v1}.", [1, 2], True),
    ],
)  # fmt: skip
def test_palavras_do_fato_do_dono(texto: str, apontados: list[int], passa: bool) -> None:
    c = conferir(texto, apontados, REGRAS)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


def test_quatro_itens_por_item_nao_e_o_que_o_fato_diz() -> None:
    assert conferir("TI-IMOVEL aparece em {F2.v2} dossiês por item.", [2], TIPOS).problemas


def test_o_numero_que_e_parte_do_nome_e_o_valor_inteiro() -> None:
    """O "1" de "1 item" não é o "10%" do nome: com ele antes do nome, o sujeito é outro."""
    cotas = [_fato("“Cotas de 10% ou mais” (TI-COTAS): 1 item em 1 dossiê.", "Consulta:1")]
    assert conferir("O total é de {F1.v2} item, e TI-COTAS aparece.", [1], cotas).problemas
    assert not conferir("TI-COTAS tem {F1.v2} item.", [1], cotas).problemas


def test_gerativo_numero_nunca_vai_para_outro_dono() -> None:
    """Todo par (quem a frase nomeia, fato do marcador), em várias construções: ou os dois são o
    mesmo, ou a frase sai. É a invariante que o caso do Coruja no #226 quebrava."""
    familias: list[tuple[list[ClaimOut], str, dict[int, list[str]]]] = [
        (FATOS_RANKING_SCORE, "score ponderado de {{F{n}.v2}}",
         {1: ["SINT-CT-006", "Zilda"], 2: ["SINT-CT-004", "Débora"], 3: ["SINT-CT-002", "Bruna"]}),
        (TIPOS, "{{F{n}.v2}} dossiês",
         {2: ["TI-IMOVEL", "“Imóvel”", "Imóveis"],
          3: ["TI-CONTA-APLICACAO", "Contas bancárias ou aplicações financeiras"],
          4: ["TI-EMPRESTIMO-CONCEDIDO", "Empréstimos concedidos"]}),
        (SECOES, "{{F{n}.v2}} tipos de documento",
         {2: ["A seção {F2.v1}, “Pagamentos efetuados”,", "Pagamentos efetuados"],
          3: ["A seção {F3.v1}, “Bens e direitos”,", "Bens e direitos"]}),
    ]  # fmt: skip
    moldes = ["{quem} tem {valor}.", "{quem} aparece; tem {valor}.",
              "{quem} aparece; seu total é de {valor}.", "Com {valor}, {quem} aparece.",
              "{quem} aparece — com {valor}.", "{quem} ({valor})."]  # fmt: skip
    aceitas = 0
    for fatos, valor, nomes in familias:
        for dono, quem, n, molde in (
            (d, x, n, m) for d, xs in nomes.items() for x in xs for n in nomes for m in moldes
        ):
            texto = molde.format(quem=quem, valor=valor.format(n=n))
            c = conferir(texto, sorted({dono, n}), fatos)
            assert n == dono or c.problemas, c.texto
            aceitas += c.problemas == ()
        # o dono do número só aparece na comparação, em cada par (sujeito, dono)
        for sujeito, n, comparacao in (
            (s, n, c) for s in nomes for n in nomes for c in COMPARACOES if s != n
        ):
            compara = comparacao.format(o=nomes[n][0])
            for texto in (f"{nomes[sujeito][0]} aparece; {compara}, tem {valor.format(n=n)}.",
                          f"O total, {compara}, é de {valor.format(n=n)}."):  # fmt: skip
                c = conferir(texto, sorted({sujeito, n}), fatos)
                assert c.problemas, c.texto
        # nem o trecho seguinte o estende a outro
        for dono, outro, extensao in (
            (d, o, x) for d in nomes for o in nomes for x in EXTENSOES if d != o
        ):
            depois = extensao.format(o=nomes[outro][0])
            texto = f"{nomes[dono][0]} tem {valor.format(n=dono)}; {depois}."
            c = conferir(texto, sorted({dono, outro}), fatos)
            assert c.problemas, c.texto
        # sem nomear ninguém, nenhum número passa numa resposta com vários donos
        for n in nomes:
            for quem in ("O dossiê", "Esse dossiê", "Ele", "O total", "A lista"):
                c = conferir(f"{quem} tem {valor.format(n=n)}.", [n], fatos)
                assert c.problemas, c.texto
    assert aceitas > 60  # o caminho que aceita também é exercitado


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        # sem sujeito: quem lê completa com o da frase de cima, que o juiz não vê
        ("Soma bens no exterior, como o SINT-CT-002.", False),
        ("Conta com bens no exterior, como o SINT-CT-002.", False),
        ("Tem bens no exterior, como o SINT-CT-002.", False),
        ("  Reúne bens no exterior, como o SINT-CT-002.", False),
        ("— Detém bens no exterior, como o SINT-CT-002.", False),
        ("Aparece\nBruna, com bens no exterior.", False),
        ("Destaca-se pelos bens no exterior, como o SINT-CT-002.", False),
        ("Pois tem bens no exterior, como o SINT-CT-002.", False),
        ("A seguir, tem bens no exterior, como o SINT-CT-002.", False),
        ("A partir do critério, o SINT-CT-002 tem bens no exterior.", True),
        ("Não tem bens no exterior, como o SINT-CT-002.", False),
        ("Também acumula bens no exterior, como o SINT-CT-002.", False),
        ("Além disso, também possui bens no exterior, como o SINT-CT-002.", False),
        # retoma outra frase
        ("Esse dossiê tem bens no exterior, como o SINT-CT-002.", False),
        (" Esse dossiê tem bens no exterior, como o SINT-CT-002.", False),
        ("“Ele” tem bens no exterior, como o SINT-CT-002.", False),
        ("Já ele tem bens no exterior, como o SINT-CT-002.", False),
        ("Como o SINT-CT-002, ele tem bens no exterior.", False),
        ("Com o SINT-CT-002, tem bens no exterior.", False),
        ("No exterior, tem bens, como o SINT-CT-002.", False),  # depois da vírgula, também
        ("Esses bens ficam no exterior, como os do SINT-CT-002.", False),
        ("Entre esses, há bens no exterior, como os do SINT-CT-002.", False),
        ("O SINT-CT-002 tem bens no exterior; ele aparece no Brasil.", False),
        ("O SINT-CT-002 tem bens no exterior, e os demais, no Brasil.", False),
        # não diz de quem fala
        ("O dossiê tem bens no exterior.", False),
        ("O dossiê possui bens no exterior, como o SINT-CT-002.", False),  # qual dossiê?
        ("O titular possui bens no exterior, como o SINT-CT-002.", False),
        ("O contribuinte possui bens no exterior, como o SINT-CT-002.", False),
        ("O dossiê SINT-CT-002 tem bens no exterior.", True),
        ("O dossiê de Bruna tem bens no exterior.", True),
        ("Os bens ficam no exterior.", False),
        # controles
        ("O SINT-CT-002 tem bens no exterior.", True),
        ("SINT-CT-002 tem bens no exterior.", True),
        ("Bruna tem bens no exterior.", True),
        ("Há bens no exterior no SINT-CT-002.", True),
        ("No SINT-CT-002, há bens no exterior.", True),
        ("Também há bens no exterior no SINT-CT-002.", True),
    ],
)
def test_frase_sem_sujeito_proprio_sai(texto: str, passa: bool) -> None:
    c = conferir(texto, [3], FATOS_RANKING_SCORE)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        ("Também está sem a matrícula.", False),
        ("Também verificam a documentação da sala comercial.", False),  # smoke do Farol na #19
        ("Além disso, exigem a escritura.", False),
        ("Contêm os documentos aceitos.", False),
        ("Aguarda a escritura.", False),
        ("Além disso, ela está sem escritura.", False),
        ("Nesse item, falta a escritura.", False),
        ("As demais pendências são de imóvel.", False),
        ("As pendências seguintes são de imóvel.", False),
        ("Outra pendência é a escritura.", False),
        ("Entre elas, falta a escritura.", False),
        ("Nas demais, falta a escritura.", False),
        ("O item está sem escritura.", False),  # qual item?
        ("É o item sem escritura.", False),
        ("Falta a escritura.", False),
        ("A escritura está pendente.", False),
        ("Entre as pendências, falta a escritura.", False),
        ("No dossiê SINT-CT-006, falta a escritura da sala comercial.", True),
        ("Falta a escritura da sala comercial.", True),
        ("Faltam a escritura e a matrícula da sala comercial.", True),
        ("Exige-se a posição de custódia da carteira de ações.", True),  # sujeito depois do verbo
        ("Também exigem-se a escritura e a matrícula da sala comercial.", True),
        ("É exigida a posição de custódia da carteira de ações.", True),
        ("Também são exigidos documentos da sala comercial.", True),
        ("Também há pendência na sala comercial.", True),
        ("Não há escritura da sala comercial.", True),
        ("Existem pendências na sala comercial.", True),
        ("Além disso, documentos da sala comercial estão pendentes.", True),
        ("Da mesma forma, a sala comercial está sem escritura.", True),
        ("Documentação da sala comercial está pendente.", True),
        ("Se houver matrícula, a escritura da sala comercial não é exigida.", True),
        ("Entre as pendências, a sala comercial está sem escritura.", True),
        ("Entre as pendências, está sem escritura.", False),  # depois da vírgula, também
        ("No imóvel, consta a sala comercial.", True),
        ("Dá baixa na escritura da sala comercial.", False),  # "dá" não é "da"
        (unicodedata.normalize("NFD", "Dá baixa na escritura da sala comercial."), False),
        (unicodedata.normalize("NFD", "Há pendência na sala comercial."), True),
        ("Sem escritura da sala comercial.", False),
        ("Nenhum documento da sala comercial foi recebido.", True),
        ("O item “Sala comercial” está sem documento.", True),
        ("“Sala comercial” está sem documento.", True),
        ("Sala comercial está sem escritura.", True),  # começa como o nome que está no fato
    ],
)
def test_comeco_da_frase(texto: str, passa: bool) -> None:
    """Nem na resposta de um dossiê só a frase começa no ar: o que falta num item seria lido como
    do item de cima. O que se aceita é lista positiva: verbo novo ("Aguarda") já fica de fora."""
    c = conferir(texto, [1, 2], UM_DOSSIE)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)
    if not passa:
        assert any("sozinha" in p for p in c.problemas), c.problemas


@pytest.mark.parametrize(
    ("texto", "apontados", "passa"),
    [
        ("A carteira de ações está sem a posição de {F1.v1}.", [1], True),
        ("No dossiê SINT-CT-006, a carteira de ações está sem a posição de {F1.v1}.", [1], True),
        ("A sala comercial está sem a posição de {F1.v1}.", [1, 2], False),
        ("A sala comercial está pendente; a posição é de {F1.v1}.", [1, 2], False),
        ("A posição de {F1.v1} está pendente.", [1], False),
        ("A sala comercial está sem a posição de custódia.", [1], False),  # é do item do F2
        ("A sala comercial e a carteira de ações têm documentos pendentes.", [1, 2], True),
        ("O item de {F3.v1} das quotas da Ômega está sem o balanço.", [3], True),
        ("A sala comercial e {F3.v1} das quotas da Ômega estão pendentes.", [2, 3], False),
    ],
)
def test_na_pendencia_o_dono_e_o_item(texto: str, apontados: list[int], passa: bool) -> None:
    """Os fatos são todos do mesmo dossiê: dizer o dossiê não basta para o que falta num item não
    ser lido como de outro."""
    quotas = _fato("No dossiê SINT-CT-006, o item “20% das quotas da Ômega (recebidas em doação)”"
                   " (Participação) está sem o documento exigido: Balanço (TD-BALANCO).",
                   "Consulta:1")  # fmt: skip
    fatos = [*FATOS_PENDENCIA[:1], *UM_DOSSIE[1:], quotas]
    c = conferir(texto, apontados, fatos)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


def test_nome_do_fato_abre_a_frase_e_o_verbo_igual_a_ele_nao() -> None:
    """ "Conta bancária..." é o nome de um tipo; "Conta com...", um verbo sem sujeito."""
    for texto, n in [("Conta bancária ou aplicação financeira aparece no SINT-CT-001.", 3),
                     ("Imóvel (TI-IMOVEL) aparece no SINT-CT-001.", 2)]:  # fmt: skip
        assert conferir(texto, [n], TIPOS).problemas == (), texto
    for texto in ("Conta com o SINT-CT-001.", "Conta {F3.v1} itens de TI-CONTA-APLICACAO."):
        assert conferir(texto, [3], TIPOS).problemas, texto
    conta = _fato("“Conta” (TI-CONTA): 4 itens em 1 dossiê: SINT-CT-001.", "Consulta:1")
    assert conferir("Conta com o SINT-CT-001.", [1], [conta, TIPOS[0]]).problemas


@pytest.mark.parametrize(
    ("texto", "passa"),
    [
        ("Clara tem score de {F1.v2}.", True),
        ("Campos tem score de {F1.v2}.", False),  # os dois se chamam assim
        ("Clara Campos tem score de {F1.v2}.", True),
        ("A situação do SINT-CT-004 é clara.", True),  # palavra, e não o nome
        ("A posição de Clara, do SINT-CT-004, é o {F2.v1} lugar.", False),
    ],
)
def test_o_nome_do_titular_vale_se_for_de_um_dossie_so(texto: str, passa: bool) -> None:
    fatos = [
        _fato("1º: SINT-CT-006 (Clara Campos (sintética)), com score de 5,0000.", "Consulta:1"),
        _fato("2º: SINT-CT-004 (Davi Campos (sintético)), com score de 4,1346.", "Consulta:1"),
    ]
    c = conferir(texto, [1 if "{F1" in texto else 2], fatos)
    assert (c.problemas == ()) is passa, (c.texto, c.problemas)


def _julgada(frases: list[tuple[str, list[int]]], reprova: tuple[str, ...]) -> FakeLLMGateway:
    """A explicação gerada e um juiz que acha `parcial` só a frase com um dos trechos dados."""

    def juiz(chamada: Any) -> dict[str, Any]:
        lidas = re.findall(r"^\[(\d+)\] (.*)$", chamada.variables["afirmacoes"], re.MULTILINE)
        return {"vereditos": [
            {"indice": int(i), "veredito": "parcial" if any(r in x for r in reprova)
             else "sustentada"} for i, x in lidas
        ]}  # fmt: skip

    gerada = ExplicacaoGerada(
        afirmacoes=[AfirmacaoGerada(texto=t, fatos=f) for t, f in frases], abstencao=None
    )
    return FakeLLMGateway({"agente.explicacao": gerada, "agente.juiz": juiz})


async def _explicar(gateway: FakeLLMGateway, fatos: list[ClaimOut]) -> Any:
    from irpf_ai.agents.answer.explicacao import explicar

    return await explicar(gateway, pergunta="p", fatos=fatos, restante_s=lambda: 10.0, limiar=0.7)


@pytest.mark.parametrize("juiz_reprova", [(), ("exterior",), ("lidera",), ("exterior", "lidera")])
@pytest.mark.parametrize(
    ("ultima", "fica"),
    [
        # Coruja no #226: sem a do meio, os 4 do 002 eram lidos como do 006, que tem 8
        ("Soma {F2.v2} ativos e passivos.", None),
        ("Conta com {F2.v2} ativos e passivos.", None),
        (" Esse dossiê tem {F2.v2} ativos e passivos.", None),
        ("— São {F2.v2} ativos e passivos.", None),
        ("O total é de {F2.v2} ativos e passivos.", None),
        ("O seu total, assim como o do SINT-CT-002, é de {F2.v2} ativos e passivos.", None),
        ("O total, assim como o do SINT-CT-002, é de {F2.v2} ativos e passivos.", None),
        ("O SINT-CT-002 tem {F2.v2} ativos e passivos.",
         "O SINT-CT-002 tem 4 ativos e passivos."),
        ("Além disso, o SINT-CT-002 tem {F2.v2} ativos e passivos.",
         "O SINT-CT-002 tem 4 ativos e passivos."),
    ],
)  # fmt: skip
async def test_frase_que_fica_nao_depende_da_que_caiu(
    ultima: str, fica: str | None, juiz_reprova: tuple[str, ...]
) -> None:
    """Quem fica não muda com o que caiu: a frase é a mesma, e com o mesmo sentido, qualquer que
    seja o veredito das outras."""
    outras = {"O SINT-CT-006 lidera o ranking.": [1], "O SINT-CT-002 tem bens no exterior.": [2]}
    gateway = _julgada([*outras.items(), (ultima, [2])], juiz_reprova)

    r = await _explicar(gateway, FATOS_RANKING)

    esperadas = [t for t in outras if not any(x in t for x in juiz_reprova)]
    assert [c.texto for c in r.claims] == esperadas + ([fica] if fica else [])
    # Só a frase que fica pesa no score.
    assert sum(k.endswith(".s") for k in r.componentes) == len(r.claims)


async def test_trilha_aponta_a_frase_pelo_numero_em_que_foi_gerada() -> None:
    """A 1ª e a 3ª caem na camada 1 e o juiz só vê a 2ª: a trilha segue a numeração da geração."""
    frases = [("Há 7 verificações.", [1]),  # algarismo digitado
              ("A V08 confere informes.", [2]),
              ("Também conferem doações.", [3])]  # fmt: skip

    r = await _explicar(_julgada(frases, ("informes",)), LISTA)

    reprovadas = [p.detalhe for p in r.passos if not p.ok and not p.detalhe.startswith("tent")]
    assert reprovadas[0].startswith("frase 1 da explicação: algarismo")
    assert reprovadas[1].startswith("frase 3 da explicação: ")
    assert "sozinha" in reprovadas[1]
    assert reprovadas[2] == "frase 2: parcial"


async def test_frase_dependente_vai_para_a_retentativa_com_o_motivo() -> None:
    fake = FakeLLMGateway({
        "agente.explicacao": _sequencia(
            _gerada("Verificam despesas e doações.", [2]),
            _gerada("A V08 confere informes.", [2]),
        ),
        "agente.juiz": JUIZ_OK,
    })  # fmt: skip

    r = await _explicar(fake, LISTA)

    assert [c.texto for c in r.claims] == ["A V08 confere informes."]
    assert "sozinha" in str(fake.calls_for("agente.explicacao")[1].variables["feedback"])


async def test_frase_do_conjunto_cita_todos_os_fatos_que_resume() -> None:
    """Com o limite antigo, de 5 fatos por frase, "as 8 verificações de completude cobrem..."
    citava só 5, e o juiz a reprovava com razão (medido em development, #209)."""
    fatos = [_fato(f"V0{n} (completude), “Regra {n}”.", "Consulta:1", f"Verificacao:V0{n}")
             for n in range(1, 9)]  # fmt: skip
    gerada = ExplicacaoGerada(
        afirmacoes=[AfirmacaoGerada(texto="As verificações V01 a V08 cobrem bens e renda.",
                                    fatos=list(range(1, 9)))],
        abstencao=None,
    )  # fmt: skip
    fake = FakeLLMGateway({"agente.explicacao": gerada, "agente.juiz": JUIZ_OK})

    r = await _explicar(fake, fatos)

    assert r.claims[0].citacoes == ["Consulta:1", *(f"Verificacao:V0{n}" for n in range(1, 9))]
    juiz = next(c for c in fake.calls if c.prompt_id == "agente.juiz")
    assert all(f"V0{n} (completude)" in juiz.variables["afirmacoes"] for n in range(1, 9))


def test_conjuncao_depois_do_numero_nao_e_grandeza() -> None:
    """ "Retenção de 10% nem ata": "nem" não diz o que se conta."""
    fatos = [_fato("V14 (consistencia), “Lucros”: exigem retenção de 10% ou ata.", "Consulta:1")]
    ok = _conferida("A V14 aponta lucros sem retenção de {F1.v1} nem ata.", fatos)
    assert (ok.problemas, ok.texto) == ((), "A V14 aponta lucros sem retenção de 10% nem ata.")
    assert _conferida("A V14 tem {F1.v1} dossiês sem ata.", fatos).problemas  # grandeza trocada
