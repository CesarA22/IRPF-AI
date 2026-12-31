"""O ano-calendário na resposta (#291): de onde ele vem, em que ordem, e a frase que o diz."""

import ast
import itertools
import re
import string
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, LiteralString

import pytest
from neo4j import Record

from irpf_ai.agents.answer import ano
from irpf_ai.agents.answer.agent import AgenteRespostas
from irpf_ai.agents.answer.cache import CacheExplicacao
from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.explicacao import AfirmacaoGerada, ExplicacaoGerada, conferir_frase
from irpf_ai.agents.answer.routes.ferramentas import FERRAMENTAS
from irpf_ai.agents.answer.routes.ferramentas.completude import CYPHER_SEM_DOCUMENTO
from irpf_ai.agents.answer.routes.ferramentas.ontologia import CYPHER_BASE
from irpf_ai.agents.answer.routes.tools import DossieLido
from irpf_ai.agents.contract import AnswerRequest, AnswerResult, ClaimOut, Turn
from irpf_ai.api.publico import snapshot_publico
from irpf_ai.core.config import Settings
from irpf_ai.llm import FakeLLMGateway
from tests.unit.agents.test_agente import GrafoFalso, RedisFalso, resultado, rodar

V04, V15 = "O que fundamenta a V04", "O que fundamenta a V15"
VALIA_ATE_2025, VALE_DESDE_2026 = "Lei antiga, art. 1º", "Lei nova, art. 1º"
PADRAO = "Considerei o ano-calendário 2025, porque a pergunta não diz qual é."
DO_CT001 = "Considerei o ano-calendário 2026, o do dossiê SINT-CT-001."
NAO_O_DO_CASO = ", e não o da data que a pergunta cita."
UM_SO = "não deu para saber de qual ano-calendário é a pergunta"
OU_NENHUM = (f"{UM_SO}; escreva um ano só, com quatro algarismos, depois de “ano-calendário” ou de "
             "“DIRPF”, ou não escreva nenhum, e vale o do dossiê.")  # fmt: skip
QUAL_E = ("a pergunta não diz se {0} é o ano-calendário ou o ano da declaração; escreva "
          "“ano-calendário {0}” ou “DIRPF {0}”.")  # fmt: skip
VARIOS = "a pergunta cita mais de um ano: "
FALA_EM_2025 = ("o dossiê SINT-CT-001 é do ano-calendário 2026, e a pergunta fala em 2025; para usar "
                "o ano do dossiê, pergunte sem o outro.")  # fmt: skip


Vigencia = tuple[int | None, int | None]
SEMPRE: Vigencia = (None, None)
NORMAS: Mapping[Vigencia, str] = {(None, 2025): VALIA_ATE_2025, (2026, None): VALE_DESDE_2026}


class GrafoComAnos(GrafoFalso):
    """A V04 tem uma norma que valeu até 2025 e outra que vale desde 2026. A V15 só existe desde
    2026. O CT-001 é de 2026, o CT-002, de 2025, e o CT-003 não traz o ano. Ao CT-004 nada falta.
    O CT-101 (2025) ainda não teve os documentos carregados (#344)."""

    # De cada verificação, a vigência dela e as das normas que a fundamentam.
    regras: Mapping[str, tuple[Vigencia, Sequence[Vigencia]]] = {
        "V04": (SEMPRE, [(None, 2025), (2026, None)]),
        "V15": ((2026, None), [(2026, None)]),
    }

    regra = "A regra."
    anos: Mapping[str, int | None] = {
        "SINT-CT-001": 2026, "CT-002": 2025, "CT-003": None, "CT-004": 2025,
        "CT-951": 2026, "SINT-CT-951": 2025,  # dois dossiês com o mesmo número
        "CT-101": 2025,
    }  # fmt: skip

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.lidos: list[str] = []  # os dossiês lidos só para saber o ano

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Record]:
        params = dict(params or {})
        if cypher == ano.CYPHER_ANO_DO_DOSSIE:
            self.lidos.append(params["dossie"])
        if cypher == CYPHER_BASE:
            return [Record(self._base(params["codigo"], params["ano"]).items())]
        if cypher in (ano.CYPHER_ANO_DO_DOSSIE, CYPHER_SEM_DOCUMENTO):
            ids = [i for i in (params["dossie"], f"SINT-{params['dossie']}") if i in self.anos]
            return [Record(self._dossie(i).items()) for i in ids[:1]]
        return await super().read(cypher, params, timeout_s=timeout_s)

    def _base(self, codigo: str, ano_: int) -> dict[str, Any]:
        """Como o Cypher: as normas do ano pedido e, à parte, a vigência de todas."""
        (desde, ate), vigencias = self.regras[codigo]
        fundamentos = [
            {"label": "Dispositivo", "id": norma(v), "referencia": norma(v), "status": "aprovado",
             "status_relacao": "aprovado", "fonte_id": None}
            for v in vigencias if (v[0] or 0) <= ano_ and (v[1] is None or v[1] >= ano_)
        ]  # fmt: skip
        return {"codigo": codigo, "nome": "Nome", "tipo": "completude", "regra": self.regra,
                "status": "aprovado", "ano_inicio": desde, "ano_fim": ate,
                "vigencias": [{"inicio": i, "fim": f} for i, f in vigencias],
                "fundamentos": fundamentos}  # fmt: skip

    def _dossie(self, id_: str) -> dict[str, Any]:
        pendencia = {"item_id": f"{id_}/casa", "item": "Casa", "tipo_codigo": "TI-IMOVEL",
                     "tipo": "Imóvel", "grupo": "G1", "aceitos": [["TD-IPTU", "IPTU"]]}  # fmt: skip
        return {"dossie": id_, "ano_calendario": self.anos[id_], "itens": [f"{id_}/casa"],
                "documentos_carregados": id_ != "CT-101",
                "pendencias": [] if id_ == "CT-004" else [pendencia]}  # fmt: skip


def norma(vigencia: Vigencia) -> str:
    return NORMAS.get(vigencia, f"Lei {vigencia}")


async def perguntar(
    settings: Settings,
    pergunta: str,
    *,
    conversa: Sequence[tuple[str, str]] = (),
    grafo: GrafoFalso | None = None,
    **do_agente: Any,
) -> AnswerResult:
    agente = AgenteRespostas(grafo or GrafoComAnos(), settings, **do_agente)
    historico = [Turn(role=papel, content=texto) for papel, texto in conversa]  # type: ignore[arg-type]
    pedido = AnswerRequest(question=pergunta, history=historico, request_id="r",
                           deadline=time.monotonic() + 8.0)  # fmt: skip
    r = resultado(await rodar(agente, pedido))
    await agente.aguardar_segundo_plano()
    return r


def no_link(pergunta: str, r: AnswerResult) -> str:
    """A resposta como o link público a mostra, com a máscara de nomes."""
    linhas = [
        {
            "papel": papel,
            "conteudo": conteudo,
            "resultado": resposta,
            "criada_em": datetime.now(UTC),
        }
        for papel, conteudo, resposta in (
            ("user", pergunta, None),
            ("assistant", r.answer, r.model_dump(mode="json")),
        )
    ]
    return str(snapshot_publico("Conversa", linhas)["mensagens"][1]["conteudo"])


@pytest.mark.parametrize(
    ("pergunta", "conversa", "frase", "lei"),
    [
        (f"{V04} no ano-calendário de 2026?", [], "Considerei o ano-calendário 2026.",
         VALE_DESDE_2026),
        (f"{V04} em 2026?", [], "Considerei o ano-calendário 2026.", VALE_DESDE_2026),
        (f"{V04} na DIRPF 2026?", [], "Considerei o ano-calendário 2025 (exercício 2026).",
         VALIA_ATE_2025),
        (f"{V04}?", [], PADRAO, VALIA_ATE_2025),
        (f"A Lei nº 15.270/2025 está entre as normas? {V04}?", [], PADRAO, VALIA_ATE_2025),
        (f"{V04} para o CT-001?", [], DO_CT001, VALE_DESDE_2026),
        # Com o dossiê na pergunta, o ano é o dele. O do caso não o muda, e a resposta diz isso.
        (f"{V04} para o CT-001, que vendeu a casa em 2024?", [],
         f"{DO_CT001[:-1]}{NAO_O_DO_CASO}", VALE_DESDE_2026),
        (f"{V04} em 2026 para o CT-001, que vendeu a casa em 2024?", [],
         f"{DO_CT001[:-1]}{NAO_O_DO_CASO}", VALE_DESDE_2026),
        (f"{V04} para o CT-001 na DIRPF 2027, da casa vendida em 2024?", [],
         "Considerei o ano-calendário 2026 (exercício 2027), o do dossiê SINT-CT-001"
         f"{NAO_O_DO_CASO}", VALE_DESDE_2026),
        (f"{V04} para o CT-001, que vendeu a casa em 2026?", [], DO_CT001, VALE_DESDE_2026),
        (f"{V04} para o CT-001, que vendeu a casa em 30 dias?", [], DO_CT001, VALE_DESDE_2026),
        (f"{V04}?", [("user", "O que falta no CT-001?")], DO_CT001, VALE_DESDE_2026),
        # O último dossiê de que a pessoa falou, e não o que a resposta citou.
        (f"{V04}?", [("user", "O que falta no CT-002?"), ("assistant", "No CT-002, nada."),
                     ("user", "E no CT-001?"), ("assistant", "Falta. No CT-002, nada.")],
         DO_CT001, VALE_DESDE_2026),
        (f"{V04}?", [("user", "O CT-002 é mais complexo que o CT-001?")], DO_CT001,
         VALE_DESDE_2026),
        (f"{V04}?", [("assistant", "O mais complexo é o CT-001.")], PADRAO, VALIA_ATE_2025),
        # O que a pergunta diz vem antes do que a conversa diz.
        (f"{V04} para o CT-002?", [("user", "O que falta no CT-001?")],
         "Considerei o ano-calendário 2025, o do dossiê CT-002.", VALIA_ATE_2025),
        (f"{V04} para o CT-001 (dossiê SINT-CT-001)?", [], DO_CT001, VALE_DESDE_2026),
        (f"{V04} em 2025?", [("user", "O que falta no CT-001?")],
         "Considerei o ano-calendário 2025.", VALIA_ATE_2025),
        # O mesmo ano, dito duas vezes.
        (f"{V04} no ano-calendário 2026, para lucros de 2026?", [],
         "Considerei o ano-calendário 2026.", VALE_DESDE_2026),
        # A conversa é sobre um dossiê que não existe: não há ano dele para usar.
        (f"{V04}?", [("user", "O que falta no CT-999?")], PADRAO, VALIA_ATE_2025),
    ],
)  # fmt: skip
async def test_a_base_vem_do_ano_certo_e_a_resposta_diz_qual(
    settings: Settings, pergunta: str, conversa: list[tuple[str, str]], frase: str, lei: str
) -> None:
    r = await perguntar(settings, pergunta, conversa=conversa)

    assert not r.abstained
    assert r.claims[-1].texto == frase
    assert [c.texto for c in r.claims if "Fundamenta" in c.texto] == [
        f"Fundamenta V04: {lei}, dispositivo."
    ]
    assert f"- {frase}" in r.answer
    assert frase in no_link(pergunta, r)


@pytest.mark.parametrize(
    ("pergunta", "conversa", "citacoes", "ferramentas"),
    [
        (f"{V04} em 2026?", [], ["Consulta:1"], ["base_da_verificacao"]),
        (f"{V04}?", [], ["Consulta:1"], ["base_da_verificacao"]),
        # A da ferramenta continua a primeira: é ela que a telemetria e os evals leem.
        (f"{V04}?", [("user", "O que falta no CT-001?")], ["Consulta:2", "Dossie:SINT-CT-001"],
         ["base_da_verificacao", "ano_do_dossie"]),
        ("O que falta no CT-001?", [], ["Consulta:1", "Dossie:SINT-CT-001"],
         ["itens_sem_documento"]),
        # O dossiê da conversa não existe: a leitura fica na auditoria, e o ano não veio dela.
        (f"{V04}?", [("user", "O que falta no CT-999?")], ["Consulta:1"],
         ["base_da_verificacao", "ano_do_dossie"]),
        (f"{V15}?", [("user", "O que falta no CT-999?")],
         ["Consulta:2", "Consulta:1", "Verificacao:V15"],
         ["base_da_verificacao", "base_da_verificacao", "ano_do_dossie"]),
    ],
)  # fmt: skip
async def test_a_frase_do_ano_cita_de_onde_ele_saiu(
    settings: Settings,
    pergunta: str,
    conversa: list[tuple[str, str]],
    citacoes: list[str],
    ferramentas: list[str],
) -> None:
    r = await perguntar(settings, pergunta, conversa=conversa)

    assert [c.citacoes for c in r.claims if "Considerei o ano" in c.texto] == [citacoes]
    assert [q.ferramenta for q in r.queries] == ferramentas


@pytest.mark.parametrize(
    ("pergunta", "frase"),
    [
        ("O que falta no CT-001 na declaração de 2027?",
         "Considerei o ano-calendário 2026 (exercício 2027), o do dossiê SINT-CT-001."),
        ("O que falta no CT-001?", DO_CT001),
        ("O que falta no CT-001 em 30 dias?", DO_CT001),
        ("O que falta no CT-001, o SINT-CT-001?", DO_CT001),  # os dois nomes são do mesmo
        # A data do caso não é o ano da resposta, que diz isso.
        ("O que falta no CT-001, que vendeu a casa em 2025?", f"{DO_CT001[:-1]}{NAO_O_DO_CASO}"),
        ("O que falta no CT-004?", "Considerei o ano-calendário 2025, o do dossiê CT-004."),
    ],
)  # fmt: skip
async def test_as_pendencias_dizem_o_ano_do_dossie(
    settings: Settings, pergunta: str, frase: str
) -> None:
    """Com pendência ou sem nenhuma."""
    r = await perguntar(settings, pergunta)
    assert not r.abstained
    assert r.claims[-1].texto == frase
    assert len(r.claims) == 2  # a pendência, ou a falta dela, e o ano


@pytest.mark.parametrize(
    ("pergunta", "depois"),
    [
        ("O que falta no CT-101?", "a completude (itens sem documento exigido) só pode ser avaliada"),
        ("Quais verificações foram feitas no dossiê CT-101?",
         "as verificações de completude e de consistência só podem rodar"),
    ],
)  # fmt: skip
async def test_o_dossie_sem_documentos_carregados_diz_isso_e_nao_lista_itens(
    settings: Settings, pergunta: str, depois: str
) -> None:
    r = await perguntar(settings, pergunta)

    assert not r.abstained
    assert [c.texto for c in r.claims] == [
        f"Os documentos do dossiê CT-101 ainda não foram carregados: {depois} depois dessa carga.",
        "Considerei o ano-calendário 2025, o do dossiê CT-101.",
    ]
    assert r.tables == []
    assert "Casa" not in r.answer


@pytest.mark.parametrize(
    "pergunta",
    ["Falta a escritura do imóvel no CT-101?", "Há divergências na escritura do imóvel do CT-101?"],
)
async def test_o_aviso_dos_documentos_abre_a_resposta_sem_o_resumo_do_modelo(
    settings: Settings, pergunta: str
) -> None:
    """O resumo do modelo ficaria acima do aviso, afirmando a falta de um documento que só não foi
    carregado (revisão do #345)."""
    gateway = _explica("O imóvel está sem escritura.")

    r = await perguntar(settings, pergunta, gateway=gateway)

    assert gateway.calls == []
    assert not r.abstained
    assert {c.origem for c in r.claims} == {"codigo"}
    assert r.answer.startswith("- Os documentos do dossiê CT-101 ainda não foram carregados: ")
    assert "sem escritura" not in r.answer


async def test_as_verificacoes_do_dossie_com_documentos_se_abstem_com_o_motivo(
    settings: Settings,
) -> None:
    r = await perguntar(settings, "Quais verificações foram feitas no CT-004?")

    assert (r.abstained, r.abstention_reason) == (True, "consulta_vazia")
    assert "pergunte o que falta no dossiê CT-004" in r.answer


async def test_o_dossie_que_nao_existe_nao_tem_ano_para_dizer(settings: Settings) -> None:
    r = await perguntar(settings, "O que falta no CT-999?")
    assert r.abstained
    assert "Considerei" not in r.answer


@pytest.mark.parametrize(
    ("ferramenta", "pergunta", "params", "valores"),
    [
        ("itens_sem_documento", "O que falta no CT-001 na DIRPF 2027?", {"dossie": "CT-001"},
         {"ano_calendario": "2026", "ano_calendario + 1": "2027"}),
        ("base_da_verificacao", f"{V04} em 2025?", {"codigo": "V04"}, {"ano": "2025"}),
    ],
)  # fmt: skip
async def test_o_fato_do_ano_aponta_o_campo_de_onde_ele_saiu(
    ferramenta: str, pergunta: str, params: dict[str, object], valores: dict[str, str]
) -> None:
    consultas = Consultas(GrafoComAnos(), timeout_s=1.0)
    pedido = AnswerRequest(question=pergunta, request_id="r", deadline=time.monotonic() + 8.0)

    r, _ = await ano.rodar(FERRAMENTAS[ferramenta], consultas, params, pedido, padrao=None)

    assert {v.campo: v.valor for v in r.fatos[-1].valores} == valores
    [consulta] = consultas.itens
    onde = consulta.linhas[0] if ferramenta == "itens_sem_documento" else consulta.params
    campo = next(iter(valores))
    assert str(onde[campo]) == valores[campo]


DESDE_2026 = "A V15 vale a partir do ano-calendário 2026 e não se aplica a 2025."
ATE_2024 = "A V15 valeu até o ano-calendário 2024 e não se aplica a 2025."
SEM_BASE = ("O grafo ainda não liga dispositivos ou interpretações a V15 vigentes no ano-calendário "
            "2025.")  # fmt: skip


@pytest.mark.parametrize(
    ("regra", "normas", "porque", "usado", "qual"),
    [
        ((2026, None), [(2026, None)], DESDE_2026, 2026, "o primeiro em que ela vale"),
        ((2026, 2027), [SEMPRE], DESDE_2026, 2026, "o primeiro em que ela vale"),
        ((None, 2024), [SEMPRE], ATE_2024, 2024, "o último em que ela valeu"),
        ((2020, 2024), [(None, 2022), (None, 2030)], ATE_2024, 2024, "o último em que ela valeu"),
        # Há ano em que ela vale, mas sem norma que a fundamente.
        ((2026, None), [(2028, None), (2027, None)], DESDE_2026, 2027,
         "o próximo em que ela tem base"),
        (SEMPRE, [(2026, None)], SEM_BASE, 2026, "o próximo em que ela tem base"),
        (SEMPRE, [(None, 2024), (2027, None)], SEM_BASE, 2027, "o próximo em que ela tem base"),
        ((None, 2024), [(None, 2022), (None, 2023)], ATE_2024, 2023,
         "o último em que ela teve base"),
        (SEMPRE, [(None, 2024), (None, 0)], SEM_BASE, 2024, "o último em que ela teve base"),
    ],
)  # fmt: skip
async def test_sem_ano_na_pergunta_vale_o_ano_em_que_ha_base(
    settings: Settings, regra: Vigencia, normas: list[Vigencia], porque: str, usado: int, qual: str
) -> None:
    """O padrão é 2025, e nele a regra não tem base: a resposta usa o ano em que tem e diz isso."""
    grafo = GrafoComAnos()
    grafo.regras = {"V15": (regra, normas)}

    r = await perguntar(settings, f"{V15}?", grafo=grafo)

    frase = f"{porque} Considerei o ano-calendário {usado}, {qual}."
    assert not r.abstained, r.answer
    assert r.answer.startswith(f"- {frase}\n- V15 (completude)")
    vigentes = [v for v in normas if (v[0] or 0) <= usado and (v[1] is None or v[1] >= usado)]
    assert [c.texto for c in r.claims[2:]] == [
        f"Fundamenta V15: {norma(v)}, dispositivo." for v in sorted(vigentes, key=norma)
    ]
    assert [q.params["ano"] for q in r.queries] == [2025, usado]
    assert r.claims[0].citacoes == ["Consulta:2", "Consulta:1", "Verificacao:V15"]
    assert frase in no_link(f"{V15}?", r)


@pytest.mark.parametrize(
    ("regra", "normas", "valores"),
    [
        ((2026, None), [SEMPRE],
         [("2026", "Consulta:2", "ano"), ("2025", "Consulta:1", "ano"),
          ("2026", "Consulta:1", "ano_inicio")]),
        ((None, 2024), [SEMPRE],
         [("2024", "Consulta:2", "ano"), ("2025", "Consulta:1", "ano"),
          ("2024", "Consulta:1", "ano_fim")]),
        (SEMPRE, [(2026, None)], [("2026", "Consulta:2", "ano"), ("2025", "Consulta:1", "ano")]),
    ],
)  # fmt: skip
async def test_cada_ano_do_aviso_aponta_de_onde_saiu(
    regra: Vigencia, normas: list[Vigencia], valores: list[tuple[str, str, str]]
) -> None:
    grafo = GrafoComAnos()
    grafo.regras = {"V15": (regra, normas)}
    consultas = Consultas(grafo, timeout_s=1.0)
    pedido = AnswerRequest(question=f"{V15}?", request_id="r", deadline=time.monotonic() + 8.0)

    r, frase = await ano.rodar(FERRAMENTAS["base_da_verificacao"], consultas, {"codigo": "V15"},
                               pedido, padrao=2025)  # fmt: skip

    fato = r.fatos[0]
    assert (fato.texto, fato.explicavel) == (frase, False)
    assert [(v.valor, v.ref, v.campo) for v in fato.valores] == valores
    lidas = {c.ref: c for c in consultas.itens}
    for v in fato.valores:
        assert v.ref in fato.citacoes
        onde = lidas[v.ref].params if v.linha is None else lidas[v.ref].linhas[v.linha]
        assert str(onde[v.campo]) == v.valor
    assert set(re.findall(r"\d{4}", frase or "")) == {v.valor for v in fato.valores}


@pytest.mark.parametrize(
    ("regra", "normas", "porque"),
    [
        (SEMPRE, [], SEM_BASE),
        (SEMPRE, [(None, 0)], SEM_BASE),  # a norma foi retirada (ADR 0005)
        ((2026, None), [], DESDE_2026),
        ((2026, None), [(None, 2025)], DESDE_2026),  # acabou antes de a regra valer
        ((None, 0), [SEMPRE], "A V15 não vale mais."),
        ((2026, 0), [SEMPRE], "A V15 não vale mais."),
    ],
)  # fmt: skip
async def test_sem_base_em_ano_nenhum_a_resposta_se_abstem(
    settings: Settings, regra: Vigencia, normas: list[Vigencia], porque: str
) -> None:
    grafo = GrafoComAnos()
    grafo.regras = {"V15": (regra, normas)}

    r = await perguntar(settings, f"{V15}?", grafo=grafo)

    assert (r.abstained, r.abstention_reason) == (True, "consulta_vazia")
    assert r.answer.endswith(f" Motivo: {porque[0].lower()}{porque[1:]} {PADRAO}")
    assert len(r.queries) == 1


@pytest.mark.parametrize(
    ("pergunta", "conversa", "frase"),
    [
        (f"{V15} em 2025?", [], "Considerei o ano-calendário 2025."),
        (f"{V15} na DIRPF 2026?", [], "Considerei o ano-calendário 2025 (exercício 2026)."),
        (f"{V15} para o CT-002?", [], "Considerei o ano-calendário 2025, o do dossiê CT-002."),
        (f"{V15}?", [("user", "O que falta no CT-002?")],
         "Considerei o ano-calendário 2025, o do dossiê CT-002."),
    ],
)  # fmt: skip
async def test_com_o_ano_dito_ou_o_do_dossie_a_resposta_nao_usa_outro(
    settings: Settings, pergunta: str, conversa: list[tuple[str, str]], frase: str
) -> None:
    """Para um dossiê de 2025, a V15 não se aplica: mostrar a base de 2026 seria responder outra
    coisa."""
    r = await perguntar(settings, pergunta, conversa=conversa)

    assert (r.abstained, r.abstention_reason) == (True, "consulta_vazia")
    diz = f"Motivo: a{DESDE_2026[1:]} {frase}"
    assert r.answer.endswith(diz)
    assert [q.params["ano"] for q in r.queries if "ano" in q.params] == [2025]
    assert diz in no_link(pergunta, r)


def _explica(texto: str, *mais: str) -> FakeLLMGateway:
    """O modelo escreve estas frases sobre o primeiro fato que lê, e o juiz as aceita."""
    frases = [AfirmacaoGerada(texto=t, fatos=[1]) for t in (texto, *mais)]
    vereditos = [{"indice": i, "veredito": "sustentada"} for i in range(len(frases))]
    return FakeLLMGateway({
        "agente.explicacao": ExplicacaoGerada(afirmacoes=frases, abstencao=None),
        "agente.juiz": {"vereditos": vereditos},
    })  # fmt: skip


async def test_o_aviso_do_ano_abre_a_resposta_sem_o_resumo_do_modelo(settings: Settings) -> None:
    """O resumo do modelo fica acima dos fatos. Aqui ele diria "a V15 se fundamenta em..." antes do
    aviso de que ela não se aplica a 2025."""
    gateway = _explica("A regra vale para todos.")

    pergunta = f"{V15}?"
    aberta = await perguntar(settings, pergunta, gateway=gateway)
    assert gateway.calls == []
    assert {c.origem for c in aberta.claims} == {"codigo"}
    assert aberta.answer.startswith(f"- {DESDE_2026} Considerei o ano-calendário 2026, ")

    # Com o ano da regra na conversa, não há o que avisar, e o resumo volta.
    conversa = [("user", "O que falta no CT-001?")]
    resumida = await perguntar(settings, pergunta, conversa=conversa, gateway=gateway)
    assert resumida.answer.startswith("**Resumo:** A regra vale para todos.")
    assert resumida.claims[-1].texto == DO_CT001


async def test_o_ano_dos_lucros_nao_vira_o_da_entrega_da_declaracao(settings: Settings) -> None:
    """Coruja no #308: com o juiz favorável, "a DIRPF entregue em 2025" saía no resumo."""
    grafo = GrafoComAnos()
    grafo.regra = "Lucros acima do limite exigem ata que aprove lucros apurados até 2025."
    certa = "A V04 trata de lucros apurados até {F1.v1}."
    gateway = _explica(
        "A V04 trata da DIRPF entregue em {F1.v1}.", certa, "A V04 vale até {F1.v1}."
    )

    r = await perguntar(settings, f"{V04}?", grafo=grafo, gateway=gateway)

    assert [c.texto for c in r.claims if c.origem == "llm"] == [certa.replace("{F1.v1}", "2025")]


@pytest.mark.parametrize("pergunta", [f"{V04}?", "O que falta no CT-001?"])
async def test_o_modelo_nao_le_nem_escreve_o_ano(settings: Settings, pergunta: str) -> None:
    """O ano da resposta é dito só pelo código."""
    do_dossie = "CT-001" in pergunta
    certa = "O dossiê SINT-CT-001 precisa do IPTU." if do_dossie else "A regra vale para todos."
    fatos_do_modelo = 1 if do_dossie else 2
    do_ano = f"A regra vale em {{F{fatos_do_modelo + 1}.v1}}."
    gateway = _explica(certa, do_ano, "A regra vale em 2026.")

    r = await perguntar(settings, pergunta, gateway=gateway)

    lidos = [str(c.variables) for c in gateway.calls_for("agente.explicacao")]
    assert lidos
    assert all("[F1]" in x and "Considerei" not in x for x in lidos)
    assert [c.texto for c in r.claims if c.origem == "llm"] == [certa]
    assert sum("Considerei o ano-calendário" in c.texto for c in r.claims) == 1


async def test_a_explicacao_guardada_nunca_traz_o_ano_de_outra_resposta(
    settings: Settings,
) -> None:
    """A mesma pergunta, com a mesma base: a explicação é a do cache, e a frase do ano, a desta
    resposta."""
    redis, gateway = RedisFalso(), _explica("A regra vale para todos.")
    respostas = [
        await perguntar(settings, f"{V04}?", conversa=conversa, gateway=gateway,
                        cache=CacheExplicacao(redis, ttl_s=60))
        for conversa in ([], [("user", "O que falta no CT-002?")], [("user", "E no CT-001?")])
    ]  # fmt: skip

    assert [r.cache.hit for r in respostas] == [False, True, False]  # no CT-001, a base é outra
    assert [r.claims[-1].texto for r in respostas] == [
        PADRAO, "Considerei o ano-calendário 2025, o do dossiê CT-002.", DO_CT001,
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("pergunta", "motivo", "diz"),
    [
        (f"{V04} em 2025 e 2026?", "nao_sustentada",
         "a pergunta cita mais de um ano: 2025 e 2026; pergunte sobre um de cada vez"),
        ("O que falta no CT-001 na DIRPF 26?", "nao_sustentada", UM_SO),
        ("O que falta no CT-001 nas DIRPF 2026, 2027?", "nao_sustentada",
         "a pergunta cita mais de um ano: ano-calendário 2025 (exercício 2026) e ano-calendário 2026 "
         "(exercício 2027); pergunte sobre um de cada vez"),
        ("O que falta no CT-001 na DIRPF 2026?", "nao_sustentada",
         "o dossiê SINT-CT-001 é do ano-calendário 2026 (exercício 2027), e a pergunta é sobre o "
         "ano-calendário 2025 (exercício 2026)"),
        (f"{V04} para o CT-001 em 2025?", "nao_sustentada",
         "o dossiê SINT-CT-001 é do ano-calendário 2026, e a pergunta é sobre o ano-calendário "
         "2025"),
        # O ano escrito vence o do dossiê, com qualquer palavra que venha junto.
        *((p, "nao_sustentada",
           "o dossiê SINT-CT-001 é do ano-calendário 2026, e a pergunta é sobre o ano-calendário 2025.")
          for p in (f"{V04} no ano de 2025 para o dossiê CT-001?",
                    f"{V04} no ano de 2025 para o dossiê CT-001, por gentileza?",
                    "O que falta no CT-001 em 2025?")),
        (f"{V04} no ano de 2025 para o dossiê CT-001, urgente?", "nao_sustentada", FALA_EM_2025),
        # Nem o número do dossiê some com o ano, como se os dois fossem o nome de uma norma.
        *((p.format(d), "nao_sustentada",
           "é do ano-calendário 2026, e a pergunta é sobre o ano-calendário 2025.")
          for p in ("O que falta no {}?", f"{V04} para o {{}}?")
          for d in ("CT-001/2025", "SINT-CT-001/2025", "ct 001/2025", "CT001 / 2025", "CT-001-2025",
                    "CT-001 (2025)", "CT-001 de 2025")),
        ("O que falta no CT-001, com urgência, em 2025?", "nao_sustentada", FALA_EM_2025),
        # O ano da renda recebida é o ano-calendário (#360): o dossiê é de outro.
        ("O que falta no CT-001, que recebeu dividendos em 2025?", "nao_sustentada",
         "o dossiê SINT-CT-001 é do ano-calendário 2026, e a pergunta é sobre o ano-calendário 2025"),
        *((f"O que falta no CT-001, {sem} 2026?", "nao_sustentada", QUAL_E.format(2026))
          for sem in ("sem o ano de", "sem ser em", "antes de")),
        # O ano do imposto, nas duas ordens, e o travessão no meio seguem soltos (#360).
        *((f"O que falta no CT-001, {caso} 2026?", "nao_sustentada", QUAL_E.format(2026))
          for caso in ("com o DARF pago em", "que pagou o DARF em", "com o imposto pago em",
                       "que pagou o imposto em", "com a restituição recebida em",
                       "que recebeu a restituição em", "com o imposto de renda que foi pago em",
                       "com o imposto de renda que ele pagou em",
                       "com o imposto de renda retido na fonte que foi pago em",
                       "que recebeu dividendos — em",
                       "que recebeu dividendos • em", "que recebeu dividendos - em")),
        # A exclusão nunca vira o ano pedido: na dúvida, a resposta pede o ano (#360).
        *((f"O que falta no CT-001, que recebeu dividendos {nao} 2026?", "nao_sustentada", UM_SO)
          for nao in ("exceto em", "mas não em", "menos em", "fora em")),
        (f"{V04} para o CT-001, que vendeu a casa, em 2025?", "nao_sustentada", FALA_EM_2025),
        # 2026 pode ser o da declaração, que é a de 2025, e 2027 pode ser o deste dossiê.
        *((p.format(a), "nao_sustentada", QUAL_E.format(a)) for a in (2026, 2027)
          for p in (f"{V04} para o CT-001, que declaro em {{}}?",
                    "O que falta no CT-001, que declaro em {}?")),
        ("O que falta no CT-003?", "nao_sustentada", "o dossiê CT-003 não traz o ano-calendário"),
        (f"{V04} para o CT-003?", "nao_sustentada", "o dossiê CT-003 não traz o ano-calendário"),
        (f"{V04} para o CT-999?", "nao_sustentada", "o dossiê CT-999 não está no Grafo 2"),
        (f"{V04} para o CT-002 e o CT-001?", "nao_sustentada",
         "a pergunta cita mais de um dossiê: CT-001 e CT-002; pergunte sobre um de cada vez"),
        *((p, "nao_sustentada", "a pergunta cita mais de um dossiê: CT-951 e SINT-CT-951; pergunte "
           "sobre um de cada vez")
          for p in (f"{V04} para o CT-951 e o SINT-CT-951?", f"{V04} para o SINT-CT-951 e o CT-951?",
                    "O que falta no CT-951 e no SINT-CT-951?",
                    "O que falta no SINT-CT-951 e no CT-951?")),
        ("O que falta no CT-002 e no SINT-CT-002?", "nao_sustentada",  # o segundo não existe
         "a pergunta cita mais de um dossiê: CT-002 e SINT-CT-002; pergunte sobre um de cada vez"),
        ("O que falta no CT-999 e no SINT-CT-999?", "consulta_vazia",
         "o dossiê CT-999 não está no Grafo 2"),
        ("O que falta no CT-001 e no CT-002?", "nao_sustentada",
         "a pergunta cita mais de um dossiê: CT-001 e CT-002; pergunte sobre um de cada vez"),
    ],
)  # fmt: skip
async def test_quando_o_ano_impede_a_resposta_ela_diz_por_que(
    settings: Settings, pergunta: str, motivo: str, diz: str
) -> None:
    r = await perguntar(settings, pergunta)

    assert (r.abstained, r.abstention_reason) == (True, motivo)
    assert diz in r.answer
    # O que foi lido fica na auditoria. O que a própria pergunta impede não precisa de leitura.
    so_a_pergunta = diz.startswith((VARIOS, UM_SO)) or "CT-001 e CT-002" in diz
    assert bool(r.queries) is not so_a_pergunta
    assert diz in no_link(pergunta, r)


@pytest.mark.parametrize(
    ("como", "diz"),
    [
        # As duas listas do Coruja no #308, e outras formas de dizer dois anos.
        ("nos exercícios 2026, 2027", f"{VARIOS}ano-calendário 2025 (exercício 2026) e ano-calendário "
         "2026 (exercício 2027); pergunte sobre um de cada vez."),
        ("nos anos 2024 e 2025", f"{VARIOS}2024 e 2025; pergunte sobre um de cada vez."),
        ("em 2025, 2026", VARIOS),
        ("no ano-calendário 2026 e em 2027", f"{VARIOS}ano-calendário 2026 e 2027;"),
        ("na DIRPF 2027, da casa vendida em 2024", VARIOS),
        ("na DIRPF 2026, que entrego em 2026", VARIOS),
        # O ano da entrega é o exercício, e o do caso pode ser outro ainda.
        ("na declaração entregue em 2026", QUAL_E.format(2026)),
        ("na DIRPF que vou entregar em 2026", QUAL_E.format(2026)),
        ("em 2026, quando a declaração é entregue", QUAL_E.format(2026)),
        ("na temporada de 2026", QUAL_E.format(2026)),
        ("no ano fiscal de 2026", QUAL_E.format(2026)),
        ("para lucros do exercício de 2026", QUAL_E.format(2026)),
        ("para o lucro de 2026", QUAL_E.format(2026)),
        ("para declarar em 2026", QUAL_E.format(2026)),
        ("para o informe em 2026", QUAL_E.format(2026)),
        ("mas não em 2026", QUAL_E.format(2026)),
        ("para aplicações em 2026", QUAL_E.format(2026)),
        ("para a receita em 2026", QUAL_E.format(2026)),
        ("para o que falta em 2026", QUAL_E.format(2026)),
        ("com os documentos de 2026", QUAL_E.format(2026)),
        ("para lucros apurados até 2025", QUAL_E.format(2025)),
        ("para quem vendeu a casa em março de 2026", QUAL_E.format(2026)),
        ("em 30/04/2026", QUAL_E.format(2026)),
        ("pela lei de 2025", QUAL_E.format(2025)),
        ("antes de 2027", QUAL_E.format(2027)),
        ("desde 2026", QUAL_E.format(2026)),
        ("em um ano que não seja 2026", QUAL_E.format(2026)),
        # Dito de um jeito que o código não lê.
        ("na DIRPF 26", UM_SO),
        ("no exercício 2025/26", UM_SO),
        ("no exercício vinte e seis", UM_SO),
        ("no ano anterior", UM_SO),
        ("em 26", UM_SO),
        ("no ano de 2.026", UM_SO),
        ("nos exercícios 2025/2026", VARIOS),  # no plural, a barra separa dois
        ("nos exercícios 2026 e 27", UM_SO),
        ("no exercício 2027 e no seguinte", UM_SO),
        ("no próximo exercício", UM_SO),
        ("antes do exercício 2027", UM_SO),
        ("até o ano-calendário 2026", UM_SO),
        ("desde a DIRPF 2027", UM_SO),
    ],
)  # fmt: skip
async def test_o_ano_que_nao_se_le_vira_pergunta_e_nunca_a_base_de_outro_ano(
    settings: Settings, como: str, diz: str
) -> None:
    """Todas respondiam: pela base do ano da configuração ou, como a V15 não vale nele, pela de
    2026."""
    for pergunta in (f"{V15} {como}?", f"{como[0].upper()}{como[1:]}, o que fundamenta a V15?"):
        r = await perguntar(settings, pergunta)

        assert (r.abstained, r.abstention_reason) == (True, "nao_sustentada"), pergunta
        assert f" Motivo: {diz}" in r.answer, r.answer
        assert "dossiê" not in r.answer
        assert (r.queries, r.claims) == ([], [])
        assert r.answer in no_link(pergunta, r)


@pytest.mark.parametrize("pergunta", [f"{V04} para o CT-001 {{}}?", f"{{}}, {V04} para o CT-001?",
                                      "O que falta no CT-001 {}?",
                                      "{}, o que falta no CT-001?"])  # fmt: skip
@pytest.mark.parametrize(
    ("como", "diz"),
    [
        # As do Coruja no #308, e outras formas de não dizer um ano só.
        ("em 2024 e 2025", f"{VARIOS}2024 e 2025; pergunte sobre um de cada vez."),
        ("em 2024 e em 2025", VARIOS),
        ("nos exercícios 2027 e 28", OU_NENHUM),
        ("antes do exercício 2027", OU_NENHUM),
        ("nos exercícios 2027, 2028", VARIOS),
        ("na DIRPF 2027, do imóvel de 2024", VARIOS),
        ("na DIRPF 2027 e na seguinte", OU_NENHUM),
        ("no próximo exercício", OU_NENHUM),
        ("no ano passado", OU_NENHUM),
        ("neste ano", OU_NENHUM),
        ("em 25", OU_NENHUM),
        ("de 25", OU_NENHUM),
        ("em 2.025", OU_NENHUM),
        ("no ano de 2O25", OU_NENHUM),
        ("em 3025", OU_NENHUM),
        ("(25)", OU_NENHUM),
        ("no ano da venda", OU_NENHUM),
    ],
)
async def test_com_o_dossie_todo_ano_escrito_tambem_precisa_de_leitura(
    settings: Settings, pergunta: str, como: str, diz: str
) -> None:
    """O dossiê apagava a dúvida, e a resposta saía pelo ano dele sem dizer que havia outro."""
    r = await perguntar(settings, pergunta.format(como))

    assert (r.abstained, r.abstention_reason) == (True, "nao_sustentada"), r.answer
    assert f" Motivo: {diz}" in r.answer, r.answer
    assert (r.queries, r.claims) == ([], [])


def test_gerativo_com_o_dossie_de_outro_ano_nenhum_ano_escrito_responde() -> None:
    """A palavra que o código não conhece não faz do ano a data do caso: só a lista positiva faz."""
    antes = ["", "em ", "no ", "na DIRPF ", "no exercício ", "no ano-calendário ", "até ", "para ",
             "do lucro de ", "na declaração entregue em ", "no ano ", "vendi, em "]  # fmt: skip
    sinais = [*string.punctuation, "\u2014", "”", "\u00a0", "\n", "", " "]
    voltas = ["{}", "{}, por gentileza", "urgente, {}", "{} pro cliente", "que vendeu a casa e {}",
              "que vendeu a casa, {}", "que vendeu a casa\n{}"]  # fmt: skip
    respondidas = []
    for inicio, volta, ini, a, b in itertools.product((V04, "O que falta"), voltas, antes, sinais,
                                                      ("", " ", ".", ")", "/")):  # fmt: skip
        if a == "$":
            continue  # "R$ 2026" é dinheiro
        pergunta = f"{inicio} para o CT-001 {volta.format(f'{ini}{a}2026{b}')}?"
        try:
            lido = ano._um_ano_so(pergunta, com_dossie=True)
            ano._do_dossie(DossieLido(id="CT-001", ano=2019), lido)
        except ano.AnoIndefinidoError:
            continue
        respondidas.append(pergunta)
    assert respondidas == []


def test_gerativo_o_ano_escrito_nunca_termina_no_padrao() -> None:
    """Qualquer que seja o jeito de o escrever: ou o ano é o da pergunta, ou a pessoa tem de dizer."""
    antes = ["", "em ", "no ", "na DIRPF ", "no exercício ", "no ano-calendário ", "até ", "para ",
             "do lucro de ", "na declaração entregue em ", "no ano "]  # fmt: skip
    sinais = [*string.punctuation, *"\u2013\u2014\u2044\u2215“”‘’«»…•\u00a0\u200b\n\t", "", " "]  # noqa: RUF001
    lidos = pedidos = 0
    for ini, a, b in itertools.product(antes, sinais, sinais):
        if a == "$":
            continue  # "R$ 2026" é dinheiro
        pergunta = f"{V15} {ini}{a}2026{b}?"
        try:
            pedido = ano._um_ano_so(pergunta, com_dossie=False)
        except ano.AnoIndefinidoError:
            pedidos += 1
            continue
        lidos += 1
        assert pedido.anos == ((2025,) if pedido.exercicio else (2026,)), pergunta
        assert pedido.exercicio is ini.startswith(("na DIRPF", "no exercício")), pergunta
    assert min(lidos, pedidos) > 1000


@pytest.mark.parametrize("como", ["no exercício fiscal de 2026", "na DIRPF do ano de 2026",
                                  "na DIRPF 2026/2025", "na DIRPF 2025/2026",
                                  "no exercício de dois mil e vinte e seis"])  # fmt: skip
async def test_o_exercicio_escrito_de_outros_jeitos_consulta_so_o_ano_calendario_dele(
    settings: Settings, como: str
) -> None:
    r = await perguntar(settings, f"{V15} {como}?")

    assert (r.abstained, r.abstention_reason) == (True, "consulta_vazia")
    assert r.answer.endswith(
        f"a{DESDE_2026[1:]} Considerei o ano-calendário 2025 (exercício 2026)."
    )
    assert [q.params["ano"] for q in r.queries] == [2025]


@pytest.mark.parametrize(
    "pergunta",
    ["Em 2026, o que fundamenta a V15?", "Qual é a base legal da V15 para o ano de 2026?",
     "Que norma sustenta a verificação V15 no ano 2026?", "A V15 já valia em 2026?",
     "A V15 se aplica a 2026?", "Quais dispositivos fundamentam a V15/2026?", "V-15 (2026)",
     "Me explique o fundamento da V15 de 2026", "O que fundamenta a V15 a partir de 2026?",
     "O que a V15 confere em 2026?", "Bom dia! Pode me explicar a V15 em 2026?",
     "Por favor, liste as leis que valem para a V15 em 2026", "A V15 está em vigor em 2026?",
     "Qual instrução normativa a V15 usa em 2026?", "Gostaria de saber como a V15 funciona em 2026",
     "A Lei nº 15.270/2025 fundamenta a V15 em 2026?", "O que fundamenta a V15\nem\n2026?"],
)  # fmt: skip
async def test_o_ano_solto_vale_quando_a_pergunta_so_fala_da_verificacao(
    settings: Settings, pergunta: str
) -> None:
    r = await perguntar(settings, pergunta)

    assert not r.abstained, r.answer
    assert r.claims[-1].texto == "Considerei o ano-calendário 2026."
    assert [q.params["ano"] for q in r.queries] == [2026]


@pytest.mark.parametrize(
    "pergunta",
    ["O que falta no CT-001 em 2026?", "O que falta no CT-001 no ano-calendário 2026?",
     "Quais documentos faltam no dossiê CT-001 em 2026?", "Quais são as pendências do CT-001 em 2026?",
     "Em 2026, há algum item sem documento no CT-001?", "Bom dia! O que falta no CT-001 em 2026?",
     "Há alguma pendência no CT-001 em 2026, por gentileza?",
     "O que falta no CT-001, que recebeu dividendos em 2026?",
     "O que falta no CT-001, com os rendimentos recebidos em 2026?",
     "O que falta no CT-001, com as despesas pagas em 2026?",
     "O que falta no CT-001, com os rendimentos que ele recebeu em 2026?"],
)  # fmt: skip
async def test_as_pendencias_com_o_ano_do_dossie_na_pergunta(
    settings: Settings, pergunta: str
) -> None:
    r = await perguntar(settings, pergunta)

    assert not r.abstained, r.answer
    assert r.claims[-1].texto == DO_CT001


@pytest.mark.parametrize(
    "caso",
    ["que vendeu a casa em 2024", "que vendeu a casa e o carro em 2024", "vendeu a casa em 2024",
     "que comprou ações no exterior em março de 2024", "que vendeu um imóvel em 10/03/2024",
     "que vendeu um imóvel em 10 de março de 2024", "que doou o apartamento para a filha em 2024",
     "que herdou a casa do pai no ano de 2024", "Vendi 2 casas em 2024", "da casa vendida em 2024",
     "que vendeu a casa antes de 2024", "da casa que vendeu em 2024", "após ter vendido a casa em 2024",
     "cujas cotas foram vendidas em 2024", "que vendeu 2 casas e 1 carro em 31.12.2024",
     "da empresa vendida em 2024", "que transferiu as suas cotas da empresa para o filho em 2024",
     "que comprou um imóvel no mês de março de 2024", "que comprou um imóvel em março/2024",
     "que vendeu a casa no dia 10 de março de 2024", "que vendeu a casa depois de 2024",
     "com as cotas vendidas até 2024", "que comprou cotas em um fundo em 2024",
     "que doou a casa aos filhos em 2024", "que doou a casa à filha em 2024",
     "que doou as suas 2 casas para a sua filha em 2024", "que adquiriu o carro em 2024",
     "que alienou o terreno em 2024", "que permutou a loja em 2024", "Vendemos a casa em 2024",
     "cujos pais venderam a casa em 2024"],
)  # fmt: skip
def test_a_data_do_caso_so_fica_de_fora_com_um_dossie(caso: str) -> None:
    for pergunta in (f"O que falta no CT-001, {caso}?", f"{caso}. O que falta no CT-001?",
                     f"{V04} para o CT-001, {caso}?"):  # fmt: skip
        assert ano._um_ano_so(pergunta, com_dossie=True) == ano.AnoPedido(do_caso=(2024,)), pergunta
        with pytest.raises(ano.AnoIndefinidoError):  # sem o dossiê, pode ser o ano que se quer
            ano._um_ano_so(pergunta, com_dossie=False)


@pytest.mark.parametrize(
    "caso",
    [
        # O corte, a conjunção ou outra pergunta no meio: o ano pode não ser o da venda.
        "que vendeu a casa, em 2024", "que vendeu a casa; em 2024", "que vendeu a casa (em 2024)",
        "que vendeu a casa \u2014 em 2024", "que vendeu a casa e em 2024", "que vendeu a casa 2024",
        "que vendeu a casa e quer a base de 2024", "que vendeu a casa quero a base de 2024",
        "que vendeu a casa qual a base em 2024", "que vendeu a casa com base em 2024",
        "que vendeu a casa para 2024", "que vendeu a casa ano 2024", "que vendeu a casa em 2024/2024",
        "que vendeu a casa \u2022 em 2024", "que vendeu a casa \u2192 em 2024",
        "que vendeu a casa\nem 2024",
        # Sem o que se vendeu, no futuro, ou de um fato que é da declaração.
        "que vendeu em 2024", "que vende a casa em 2024", "que vai vender a casa em 2024",
        "cuja empresa recebeu em 2024", "que declarou a casa em 2024",
        "que entregou a declaração em 2024", "que vendeu e quer declarar a casa em 2024",
        # O bem de quem se comprou, ou que vendeu, não é o que mudou de dono.
        "que comprou da empresa em 2024", "que vendeu na empresa em 2024",
        "da empresa que vendeu em 2024", "do fundo que comprou em 2024", "que vendeu a casa de 2024",
        "que recebeu a restituição em 2024", "que pagou o imposto em 2024",
        # O ano da renda é o ano-calendário dela.
        "que recebeu lucros em 2024", "com os dividendos recebidos em 2024",
        "que recebeu da empresa em 2024", "que recebeu da sua empresa em 2024",
        "que recebeu a participação em 2024", "que recebeu fundos em 2024",
        "com as doações que transferiu em 2024", "cuja empresa vendeu em 2024",
        "com os lucros recebidos da empresa em 2024", "com os aluguéis recebidos dos imóveis em 2024",
        "que recebeu dividendos de ações em 2024", "da empresa que recebeu em 2024",
        "com lucros apurados até 2024", "que recebeu lucros do exercício de 2024",
    ],
)  # fmt: skip
def test_o_ano_que_pode_nao_ser_a_data_do_caso_nao_fica_de_fora(caso: str) -> None:
    pedido = ano._um_ano_so(f"O que falta no CT-001, {caso}?", com_dossie=True)
    # A renda recebida é do ano-calendário (#360); o resto segue solto. Nunca some como data do caso.
    esperado = ((2024,), ()) if caso in VIRA_ANO_CALENDARIO else ((), (2024,))
    assert (pedido.anos, pedido.soltos) == esperado, pedido


VIRA_ANO_CALENDARIO = frozenset(
    {"que recebeu lucros em 2024", "com os dividendos recebidos em 2024",
     "que recebeu da empresa em 2024", "que recebeu da sua empresa em 2024",
     "que recebeu a participação em 2024", "que recebeu fundos em 2024",
     "com os lucros recebidos da empresa em 2024", "com os aluguéis recebidos dos imóveis em 2024",
     "que recebeu dividendos de ações em 2024", "da empresa que recebeu em 2024",
     "cuja empresa recebeu em 2024"}
)  # fmt: skip


@pytest.mark.parametrize(
    "pergunta",
    [
        "Quais rendimentos o CT-103 recebeu em 2025?", "Quem pagou rendimentos ao CT-101 em 2025?",
        "Quanto o CT-101 recebeu de aluguel em 2025?", "Rendimentos recebidos em 2025 pelo CT-101",
        "Quais despesas médicas foram pagas em 2025 pelo CT-104?", "O que o CT-101 auferiu em 2025?",
        "Quanto o CT-101 recebeu da empresa no ano de 2025?", "O que o CT-104 pagou durante 2025?",
        "Quais valores o CT-101 recebeu em 2025?", "O CT-101 recebeu algo em 2025?",
        "Quanto foi pago em 2025 pelo CT-104?", "Recebi R$ 1.000 em 2025: o CT-101 declarou?",
    ],
)  # fmt: skip
def test_o_ano_de_receber_ou_pagar_e_o_ano_calendario(pergunta: str) -> None:
    """Com o dossiê, o ano em que a renda foi recebida, ou a despesa paga, é o ano-calendário dela
    (#360). Sem ele, o ano pode ser do caso que a regra trata, e segue pedindo a leitura."""
    pedido = ano._um_ano_so(pergunta, com_dossie=True)
    assert (pedido.anos, pedido.soltos, pedido.exercicio) == ((2025,), (), False), pergunta
    with pytest.raises(ano.AnoIndefinidoError):
        ano._um_ano_so(pergunta, com_dossie=False)


@pytest.mark.parametrize(
    ("pergunta", "anos", "soltos", "exercicio"),
    [
        # A declaração continua dizendo o exercício: a DIRPF 2026 é do ano-calendário 2025.
        ("Quais rendimentos o CT-103 recebeu na DIRPF 2026?", (2025,), (), True),
        ("Quais rendimentos o CT-103 declarou na DIRPF 2026?", (2025,), (), True),
        ("Quais rendimentos o CT-103 recebeu em 2025, na DIRPF 2026?", (2025,), (), True),
        # O imposto e a restituição costumam ser do ano da declaração: o ano fica solto.
        ("O CT-101 pagou o imposto em 2026?", (), (2026,), False),
        ("O CT-101 recebeu a restituição em 2026?", (), (2026,), False),
        ("O CT-101 pagou o DARF em 2026?", (), (2026,), False),
        # Com a vírgula, ou sem o verbo, o ano não é do recebimento.
        ("Quais rendimentos o CT-103 recebeu, em 2025?", (), (2025,), False),
        ("Quais rendimentos do CT-103 em 2025?", (), (2025,), False),
        ("O que o CT-103 recebe em 2025?", (), (2025,), False),
    ],
)  # fmt: skip
def test_o_ano_de_receber_ou_pagar_tem_controles(
    pergunta: str, anos: tuple[int, ...], soltos: tuple[int, ...], exercicio: bool
) -> None:
    pedido = ano._um_ano_so(pergunta, com_dossie=True)
    assert (pedido.anos, pedido.soltos, pedido.exercicio) == (anos, soltos, exercicio)


def test_so_a_primeira_data_depois_do_verbo_e_a_do_caso() -> None:
    for caso in ("vendeu a casa em 2024 e 2025", "vendeu a casa em 2024 e em 2025",
                 "vendeu a casa em 2024 em 2025", "vendeu a casa em 2024/2025"):  # fmt: skip
        pedido = ano._um_ano_so(f"O que falta no CT-001, que {caso}?", com_dossie=True)
        assert (pedido.do_caso, pedido.anos or pedido.soltos) == ((2024,), (2025,)), caso
    # Sem ela, o que vinha antes e o que vem depois não se juntam: "CT-001, 2025" é o ano pedido.
    pedido = ano._um_ano_so("O que falta no CT-001, vendida a casa em 2024, 2025?", com_dossie=True)
    assert (pedido.do_caso, pedido.anos, pedido.soltos) == ((2024,), (), (2025,))


async def test_o_dossie_que_so_a_conversa_citou_tem_as_mesmas_regras() -> None:
    """O roteador manda o dossiê da conversa para a ferramenta, e a pergunta não o cita."""

    async def frase(pergunta: str) -> str | None:
        pedido = AnswerRequest(question=pergunta, request_id="r", deadline=time.monotonic() + 8.0)
        consultas = Consultas(GrafoComAnos(), timeout_s=1.0)
        ferramenta = FERRAMENTAS["itens_sem_documento"]
        _, dita = await ano.rodar(ferramenta, consultas, {"dossie": "CT-001"}, pedido, padrao=2025)
        return dita

    assert await frase("E o que falta para quem vendeu a casa em 2025?") == (
        DO_CT001.removesuffix(".") + NAO_O_DO_CASO
    )
    with pytest.raises(ano.AnoIndefinidoError, match="é do ano-calendário 2026"):
        await frase("E o que falta em 2025?")


@pytest.mark.parametrize(
    ("pergunta", "lidos"),
    [
        ("O que falta no CT-001? Diga o que falta no CT-001.", []),
        ("O que falta no CT-001, o SINT-CT-001?", ["CT-001", "SINT-CT-001"]),
        ("O que falta no CT-951 e no SINT-CT-951?", ["CT-951", "SINT-CT-951"]),
    ],
)
async def test_so_dois_nomes_do_mesmo_numero_pedem_a_leitura_dos_dossies(
    settings: Settings, pergunta: str, lidos: list[str]
) -> None:
    grafo = GrafoComAnos()
    r = await perguntar(settings, pergunta, grafo=grafo)
    assert grafo.lidos == lidos
    if r.abstained:  # as duas leituras que impediram a resposta ficam na auditoria
        assert [q.params["dossie"] for q in r.queries] == lidos


async def test_sem_ano_nenhum_a_resposta_pede_o_ano(settings: Settings) -> None:
    sem_padrao = settings.model_copy(update={"ano_calendario_padrao": None})

    r = await perguntar(sem_padrao, f"{V04}?")

    assert (r.abstained, r.abstention_reason) == (True, "nao_sustentada")
    assert "diga na pergunta qual é o ano-calendário" in r.answer


async def test_a_abstencao_da_verificacao_tambem_diz_o_ano(settings: Settings) -> None:
    grafo = GrafoComAnos(status={f"Dispositivo:{VALIA_ATE_2025}": "rejeitado"})

    r = await perguntar(settings, f"{V04}?", grafo=grafo)

    assert (r.abstained, r.abstention_reason) == (True, "fonte_nao_aprovada")
    assert r.answer.endswith(PADRAO)


@pytest.mark.parametrize(
    ("frase", "passa"),
    [
        ("Há norma aprovada no ano-calendário {F1.v1}.", True),
        ("Há norma aprovada em {F1.v1}.", True),
        ("Há norma aprovada no exercício {F1.v2}.", True),
        ("Há norma aprovada no exercício de {F1.v2}.", True),
        # Um no lugar do outro.
        ("Há norma aprovada no exercício {F1.v1}.", False),
        ("Há norma aprovada no exercício de {F1.v1}.", False),
        ("Há norma aprovada nos exercícios de {F1.v1}.", False),
        ("Há norma aprovada no exercício\u00a0{F1.v1}.", False),
        ("Há norma aprovada no ano-calendário {F1.v2}.", False),
        ("Há norma aprovada em {F1.v2}.", False),
        # Um no lugar do outro, de longe.
        ("No exercício, há norma aprovada em {F1.v1}.", False),
        ("Nos exercícios, há norma aprovada em {F1.v1}.", False),
        ("Há norma aprovada em {F1.v1}, o ano do exercício.", False),
        # O ano escrito pelo modelo, e não pelo marcador.
        ("Há norma aprovada no ano-calendário 2025.", False),
        ("Há norma aprovada no ano-calendário 2024.", False),
        ("Há norma aprovada no exercício 2026.", False),
        # O par é da frase do código: a do modelo não tem de onde tirar o segundo.
        ("Há norma aprovada no ano-calendário {F1.v1} (exercício {F1.v2}).", False),
    ],
)
def test_na_prosa_exercicio_e_ano_calendario_nao_se_trocam(frase: str, passa: bool) -> None:
    fato = ClaimOut(texto="Há norma aprovada no ano-calendário 2025; há norma aprovada no exercício "
                    "2026.", citacoes=["Consulta:1"], natureza="fato_grafo", origem="codigo")  # fmt: skip

    conferida = conferir_frase(AfirmacaoGerada(texto=frase, fatos=[1]), [fato])

    assert (conferida.problemas == ()) == passa, conferida.problemas


@pytest.mark.parametrize("dito", ["exercício", "exercício de", "exercício financeiro de",
                                  "exercícios de"])  # fmt: skip
def test_na_prosa_o_exercicio_do_fato_nao_vira_ano_solto(dito: str) -> None:
    fato = ClaimOut(texto=f"Há regra aprovada no {dito} 2026.", citacoes=["Consulta:1"],
                    natureza="fato_grafo", origem="codigo")  # fmt: skip
    for frase, passa in (("Há regra aprovada no exercício {F1.v1}.", True),
                         ("Há regra aprovada em {F1.v1}.", False)):  # fmt: skip
        conferida = conferir_frase(AfirmacaoGerada(texto=frase, fatos=[1]), [fato])
        assert (conferida.problemas == ()) == passa, (frase, conferida.problemas)


def test_na_prosa_o_ano_do_dossie_nao_vira_exercicio() -> None:
    fato = ClaimOut(texto="O dossiê é do ano-calendário 2026.", citacoes=["Consulta:1"],
                    natureza="fato_grafo", origem="codigo")  # fmt: skip
    for frase, passa in (("O dossiê é do ano-calendário {F1.v1}.", True),
                         ("O dossiê é do exercício {F1.v1}.", False)):  # fmt: skip
        conferida = conferir_frase(AfirmacaoGerada(texto=frase, fatos=[1]), [fato])
        assert (conferida.problemas == ()) == passa, (frase, conferida.problemas)


def _anos_escritos(arquivo: Path) -> list[str]:
    """Os anos que o arquivo traz. No código, só os números e os textos: nem comentário nem
    docstring, que explicam com exemplos."""
    texto = arquivo.read_text(encoding="utf-8")
    if arquivo.suffix == ".py":
        arvore = ast.parse(texto)
        docstrings = {id(no.value) for no in ast.walk(arvore) if isinstance(no, ast.Expr)}
        texto = "\n".join(
            str(no.value) for no in ast.walk(arvore)
            if isinstance(no, ast.Constant) and id(no) not in docstrings
        )  # fmt: skip
    return re.findall(r"(?<!\d)(?:19|20)\d\d(?!\d)", texto)


def test_nenhum_ano_fixo_no_agente_nem_nos_prompts() -> None:
    """O ano fixo no código respondia por 2026 a quem perguntava da declaração de 2025."""
    raiz = Path(__file__).parents[3]
    arquivos = [*(raiz / "src/irpf_ai/agents/answer").rglob("*.py"),
                *(raiz / "prompts/agente").glob("*.yaml")]  # fmt: skip
    assert len(arquivos) > 15  # os caminhos continuam certos

    com_ano = {a.name for a in arquivos if _anos_escritos(a)}

    # A rota vetorial sai desta lista na segunda parte da #291.
    assert com_ano == {"vetorial.py", "pertinencia.v1.yaml", "selecao.v1.yaml"}


def test_so_tres_ferramentas_usam_o_ano() -> None:
    assert {nome: f.ano for nome, f in FERRAMENTAS.items() if f.ano is not None} == {
        "base_da_verificacao": "filtro",
        "itens_sem_documento": "dossie",
        "declaracao_entregue": "dossie",  # #353
    }
