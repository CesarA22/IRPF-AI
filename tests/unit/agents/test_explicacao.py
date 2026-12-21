import json
import time
from typing import Any

import pytest

from irpf_ai.agents.answer.agent import AGENT_VERSION
from irpf_ai.agents.answer.cache import CacheRespostas
from irpf_ai.agents.answer.explicacao import (
    PROMPT_VERSIONS,
    AfirmacaoGerada,
    ExplicacaoGerada,
    Vereditos,
    checar_camada_1,
    tokens_verificaveis,
)
from irpf_ai.agents.contract import ClaimOut, StatusEvent
from irpf_ai.core.config import Settings
from irpf_ai.llm import FakeLLMGateway, LLMQuotaError
from tests.unit.agents.test_agente import (
    FerramentaFalsa,
    GrafoFalso,
    RedisFalso,
    requisicao,
    resultado,
    rodar,
)

FATO = "«Imóvel» (TI-IMOVEL): 1 item em 1 dossiê: CT-001."
REFS = ["Consulta:1", "TipoItem:TI-IMOVEL", "Dossie:CT-001"]


def _agente(settings: Settings, gateway: Any, **kw: Any) -> Any:
    from irpf_ai.agents.answer.agent import AgenteRespostas

    f = FerramentaFalsa()
    return AgenteRespostas(GrafoFalso(), settings, ferramentas={f.nome: f}, gateway=gateway, **kw)


def _fake(texto: str, citacoes: list[str], veredito: str = "sustentada") -> FakeLLMGateway:
    return FakeLLMGateway({
        "agente.explicacao": ExplicacaoGerada(afirmacoes=[AfirmacaoGerada(texto=texto,
                                                                          citacoes=citacoes)]),
        "agente.juiz": {"vereditos": [{"indice": 0, "veredito": veredito,
                                       "justificativa": "ok"}]},
    })  # fmt: skip


def test_tokens_verificaveis() -> None:
    assert tokens_verificaveis("1 item, R$ 1.234,56 no CT-001 e V04; 2º lugar") == [
        "1", "R$1.234,56", "CT-001", "V04", "2"
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("texto", "citacoes", "problema"),
    [
        ("O imóvel aparece em 1 dossiê, o CT-001.", REFS[1:], None),
        ("O imóvel aparece em 3 dossiês.", REFS[1:], "valor ou código fora dos fatos"),
        ("Só o CT-002 tem imóvel.", REFS[1:], "valor ou código fora dos fatos"),
        ("O imóvel aparece em 1 dossiê.", ["Dossie:CT-999"], "ref fora do contexto"),
        ("O titular 123.456.789-09 tem 1 imóvel.", REFS[1:], "CPF em claro"),
        # Igualdade de token, não substring: "10" e "CT-00" não casam com "1" e "CT-001".
        ("O imóvel aparece em 10 dossiês.", REFS[1:], "valor ou código fora dos fatos"),
        ("O imóvel aparece no CT-00.", REFS[1:], "valor ou código fora dos fatos"),
        ("O imóvel aparece em três dossiês.", REFS[1:], "número por extenso"),
        ("O imóvel aparece em um dossiê, o CT-001.", REFS[1:], None),  # "um" é também artigo
    ],
)  # fmt: skip
def test_camada_1_da_prosa(texto: str, citacoes: list[str], problema: str | None) -> None:
    fatos = [ClaimOut(texto=FATO, citacoes=REFS, natureza="fato_grafo", origem="codigo")]
    problemas = checar_camada_1(AfirmacaoGerada(texto=texto, citacoes=citacoes), fatos)
    if problema is None:
        assert problemas == []
    else:
        assert any(problema in p for p in problemas), problemas


async def test_explicacao_aprovada_entra_antes_dos_fatos(settings: Settings) -> None:
    fake = _fake("O imóvel aparece em 1 dossiê, o CT-001.", REFS[1:])
    eventos = await rodar(_agente(settings, fake), requisicao())

    r = resultado(eventos)
    assert [e.stage for e in eventos if isinstance(e, StatusEvent)][-1] == "gerando"
    assert r.claims[0].origem == "llm"
    assert r.claims[0].confianca == 0.9
    assert r.confidence == 0.9
    assert r.answer.startswith("**Resumo:** O imóvel aparece em 1 dossiê, o CT-001.")
    assert r.prompt_versions == PROMPT_VERSIONS
    assert r.usage.calls == 2  # explicação + juiz
    assert fake.calls[1].reasoning_effort == "none"  # juiz rápido
    assert any(p.regra == "juiz" and p.ok for p in r.verification)


@pytest.mark.parametrize(
    ("texto", "citacoes", "veredito"),
    [("O imóvel aparece em 3 dossiês.", REFS[1:], "sustentada"),  # número inventado
     ("O imóvel aparece em 1 dossiê.", ["Dossie:CT-999"], "sustentada"),  # ref inventada
     ("O imóvel é o ativo mais valioso do CT-001.", REFS[1:], "parcial")],  # sentido
)  # fmt: skip
async def test_frase_reprovada_sai_e_os_fatos_ficam(
    settings: Settings, texto: str, citacoes: list[str], veredito: str
) -> None:
    r = resultado(await rodar(_agente(settings, _fake(texto, citacoes, veredito)), requisicao()))

    assert not r.abstained
    assert all(c.origem == "codigo" for c in r.claims)
    assert r.confidence == 1.0
    assert "**Resumo:**" not in r.answer


async def test_sem_credito_responde_com_os_fatos_e_nao_grava_cache(settings: Settings) -> None:
    redis = RedisFalso()
    fake = FakeLLMGateway({"agente.explicacao": LLMQuotaError("sem crédito")})
    ag = _agente(settings, fake, cache=CacheRespostas(redis, ttl_s=60))

    r = resultado(await rodar(ag, requisicao()))
    await ag.aguardar_segundo_plano()

    assert not r.abstained
    assert all(c.origem == "codigo" for c in r.claims)
    passo = next(p for p in r.verification if p.regra == "explicacao")
    assert "serviço de IA indisponível" in (passo.detalhe or "")
    assert redis.dados == {}  # quando o LLM voltar, a pergunta ganha a explicação


async def test_sem_tempo_nem_chama_o_llm(settings: Settings) -> None:
    fake = _fake("O imóvel aparece em 1 dossiê.", REFS[1:])
    req = requisicao()
    req = req.model_copy(update={"deadline": time.monotonic() + 1.0})  # < 4 s de orçamento

    r = resultado(await rodar(_agente(settings, fake), req))

    assert fake.calls == []
    assert not r.abstained
    assert any(p.regra == "explicacao" and "sem tempo" in (p.detalhe or "")
               for p in r.verification)  # fmt: skip


async def test_sem_gateway_nada_muda(settings: Settings) -> None:
    r = resultado(await rodar(_agente(settings, None), requisicao()))
    assert r.prompt_versions == {}
    assert r.agent_version == AGENT_VERSION
    assert isinstance(Vereditos(vereditos=[]), Vereditos)


async def test_frase_reprovada_pelo_juiz_vai_para_o_cache(settings: Settings) -> None:
    """Reprovar é decisão, não acaso: a resposta só com os fatos pode ir ao cache."""
    redis = RedisFalso()
    fake = _fake("O imóvel é o ativo mais valioso do CT-001.", REFS[1:], "parcial")
    ag = _agente(settings, fake, cache=CacheRespostas(redis, ttl_s=60))

    r = resultado(await rodar(ag, requisicao()))
    await ag.aguardar_segundo_plano()

    assert all(c.origem == "codigo" for c in r.claims)
    assert len(redis.dados) == 1


@pytest.mark.parametrize("modelo", [ExplicacaoGerada, Vereditos])
def test_esquemas_de_saida_aceitos_no_modo_estrito(modelo: type[Any]) -> None:
    """Sem `default` nem limite de tamanho em texto no JSON Schema estrito que o SDK envia."""
    from openai.lib._pydantic import to_strict_json_schema

    texto = json.dumps(to_strict_json_schema(modelo))
    for proibido in ('"default"', '"minLength"', '"maxLength"'):
        assert proibido not in texto
