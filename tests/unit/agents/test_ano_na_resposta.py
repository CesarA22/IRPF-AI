"""O ano-calendário na resposta (#291): de onde ele vem, em que ordem, e a frase que o diz."""

import ast
import re
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, LiteralString

import pytest
from neo4j import Record

from irpf_ai.agents.answer import ano
from irpf_ai.agents.answer.agent import AgenteRespostas
from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.explicacao import AfirmacaoGerada, conferir_frase
from irpf_ai.agents.answer.routes.ferramentas import FERRAMENTAS
from irpf_ai.agents.answer.routes.ferramentas.completude import CYPHER_SEM_DOCUMENTO
from irpf_ai.agents.answer.routes.ferramentas.ontologia import CYPHER_BASE
from irpf_ai.agents.contract import AnswerRequest, AnswerResult, ClaimOut, Turn
from irpf_ai.api.publico import snapshot_publico
from irpf_ai.core.config import Settings
from tests.unit.agents.test_agente import GrafoFalso, resultado, rodar

V04, V15 = "O que fundamenta a V04", "O que fundamenta a V15"
VALIA_ATE_2025, VALE_DESDE_2026 = "Lei antiga, art. 1º", "Lei nova, art. 1º"
PADRAO = "Considerei o ano-calendário 2025, porque a pergunta não diz o ano."
DO_CT001 = "Considerei o ano-calendário 2026, o do dossiê SINT-CT-001."


class GrafoComAnos(GrafoFalso):
    """A V04 tem uma norma que valeu até 2025 e outra que vale desde 2026. A V15 só existe desde
    2026. O CT-001 é de 2026, o CT-002, de 2025, e o CT-003 não traz o ano. Ao CT-004 nada falta."""

    anos: Mapping[str, int | None] = {
        "SINT-CT-001": 2026, "CT-002": 2025, "CT-003": None, "CT-004": 2025,
    }  # fmt: skip

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Record]:
        params = dict(params or {})
        if cypher == CYPHER_BASE:
            return [Record(self._base(params["codigo"], params["ano"]).items())]
        if cypher in (ano.CYPHER_ANO_DO_DOSSIE, CYPHER_SEM_DOCUMENTO):
            ids = [i for i in (params["dossie"], f"SINT-{params['dossie']}") if i in self.anos]
            return [Record(self._dossie(i).items()) for i in ids[:1]]
        return await super().read(cypher, params, timeout_s=timeout_s)

    @staticmethod
    def _base(codigo: str, ano_: int) -> dict[str, Any]:
        lei = VALE_DESDE_2026 if ano_ >= 2026 else VALIA_ATE_2025
        fundamento = {"label": "Dispositivo", "id": lei, "referencia": lei, "status": "aprovado",
                      "status_relacao": "aprovado", "fonte_id": None}  # fmt: skip
        desde = 2026 if codigo == "V15" else None
        return {"codigo": codigo, "nome": "Nome", "tipo": "completude", "regra": "A regra.",
                "status": "aprovado", "ano_inicio": desde, "ano_fim": None,
                "fundamentos": [] if desde and ano_ < desde else [fundamento]}  # fmt: skip

    def _dossie(self, id_: str) -> dict[str, Any]:
        pendencia = {"item_id": f"{id_}/casa", "item": "Casa", "tipo_codigo": "TI-IMOVEL",
                     "tipo": "Imóvel", "grupo": "G1", "aceitos": [["TD-IPTU", "IPTU"]]}  # fmt: skip
        return {"dossie": id_, "ano_calendario": self.anos[id_], "itens": [f"{id_}/casa"],
                "pendencias": [] if id_ == "CT-004" else [pendencia]}  # fmt: skip


async def perguntar(
    settings: Settings,
    pergunta: str,
    *,
    conversa: Sequence[tuple[str, str]] = (),
    grafo: GrafoFalso | None = None,
) -> AnswerResult:
    agente = AgenteRespostas(grafo or GrafoComAnos(), settings)
    historico = [Turn(role=papel, content=texto) for papel, texto in conversa]  # type: ignore[arg-type]
    pedido = AnswerRequest(question=pergunta, history=historico, request_id="r",
                           deadline=time.monotonic() + 8.0)  # fmt: skip
    return resultado(await rodar(agente, pedido))


def some_no_link(pergunta: str, r: AnswerResult, texto: str) -> list[str]:
    """Os pedaços do texto que a máscara de nomes do link público tira da resposta. O id do dossiê
    vira apelido, então o texto é conferido em volta dele."""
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
    publicado = snapshot_publico("Conversa", linhas)["mensagens"][1]["conteudo"]
    return [p for p in re.split(r"(?:SINT-)?CT-\d{3}", texto) if p not in publicado]


@pytest.mark.parametrize(
    ("pergunta", "conversa", "frase", "lei"),
    [
        (f"{V04} no ano-calendário de 2026?", [], "Considerei o ano-calendário 2026.",
         VALE_DESDE_2026),
        (f"{V04} em 2026?", [], "Considerei o ano-calendário 2026.", VALE_DESDE_2026),
        (f"{V04} na DIRPF 2026?", [], "Considerei o ano-calendário 2025 (exercício 2026).",
         VALIA_ATE_2025),
        (f"{V04}?", [], PADRAO, VALIA_ATE_2025),
        (f"{V04} para o CT-001?", [], DO_CT001, VALE_DESDE_2026),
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
    assert some_no_link(pergunta, r, frase) == []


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

    assert r.claims[-1].citacoes == citacoes
    assert [q.ferramenta for q in r.queries] == ferramentas


@pytest.mark.parametrize(
    ("pergunta", "frase"),
    [
        ("O que falta no CT-001 na declaração de 2027?",
         "Considerei o ano-calendário 2026 (exercício 2027), o do dossiê SINT-CT-001."),
        ("O que falta no CT-001?", DO_CT001),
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


@pytest.mark.parametrize(
    ("pergunta", "motivo", "diz"),
    [
        (f"{V15}?", "consulta_vazia",
         f"Motivo: a V15 só vale a partir do ano-calendário 2026. {PADRAO}"),
        (f"{V15} na DIRPF 2026?", "consulta_vazia",
         "Motivo: a V15 só vale a partir do ano-calendário 2026. Considerei o ano-calendário 2025 "
         "(exercício 2026)."),
        (f"{V04} em 2025 e 2026?", "nao_sustentada",
         "a pergunta cita mais de um ano-calendário (2025 e 2026); pergunte sobre um de cada vez"),
        ("O que falta no CT-001 na DIRPF 2026?", "nao_sustentada",
         "o dossiê SINT-CT-001 é do ano-calendário 2026 (exercício 2027), e a pergunta é sobre o "
         "ano-calendário 2025 (exercício 2026)"),
        (f"{V04} para o CT-001 em 2025?", "nao_sustentada",
         "o dossiê SINT-CT-001 é do ano-calendário 2026, e a pergunta é sobre o ano-calendário "
         "2025"),
        ("O que falta no CT-003?", "nao_sustentada", "o dossiê CT-003 não traz o ano-calendário"),
        (f"{V04} para o CT-003?", "nao_sustentada", "o dossiê CT-003 não traz o ano-calendário"),
        (f"{V04} para o CT-999?", "nao_sustentada", "o dossiê CT-999 não está no Grafo 2"),
        (f"{V04} para o CT-002 e o CT-001?", "nao_sustentada",
         "a pergunta cita mais de um dossiê (CT-001 e CT-002); pergunte sobre um de cada vez"),
        ("O que falta no CT-001 e no CT-002?", "nao_sustentada",
         "a pergunta cita mais de um dossiê (CT-001 e CT-002); pergunte sobre um de cada vez"),
    ],
)  # fmt: skip
async def test_quando_o_ano_impede_a_resposta_ela_diz_por_que(
    settings: Settings, pergunta: str, motivo: str, diz: str
) -> None:
    r = await perguntar(settings, pergunta)

    assert (r.abstained, r.abstention_reason) == (True, motivo)
    assert diz in r.answer
    assert r.queries or "mais de um" in diz  # o que foi lido fica na auditoria
    assert some_no_link(pergunta, r, diz) == []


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
        ("A base é a do ano-calendário {F1.v1}.", True),
        ("A base vale em {F1.v1}.", True),
        ("A base é a do exercício {F1.v2}.", True),
        ("A base é a do exercício de {F1.v2}.", True),
        ("A base é a do ano-calendário {F1.v1} (exercício {F1.v2}).", True),
        # Um no lugar do outro.
        ("A base é a do exercício {F1.v1}.", False),
        ("A base é a do exercício de {F1.v1}.", False),
        ("A base é a dos exercícios de {F1.v1}.", False),
        ("A base é a do exercício\u00a0{F1.v1}.", False),
        ("A base é a do ano-calendário {F1.v2}.", False),
        ("A base vale em {F1.v2}.", False),
        # Um no lugar do outro, de longe.
        ("O exercício é o ano {F1.v1}.", False),
        ("No exercício, a base vale em {F1.v1}.", False),
        ("O exercício {F1.v2} é o ano {F1.v1}.", True),
        ("O exercício do ano-calendário {F1.v1} é o exercício {F1.v2}.", False),
        # O ano escrito pelo modelo, e não pelo marcador.
        ("A base é a do ano-calendário 2025.", False),
        ("A base é a do ano-calendário 2024.", False),
        ("A base é a do exercício 2026.", False),
    ],
)
def test_na_prosa_exercicio_e_ano_calendario_nao_se_trocam(frase: str, passa: bool) -> None:
    fato = ClaimOut(texto=ano.AnoUsado(2025).frase(exercicio=True), citacoes=["Consulta:1"],
                    natureza="fato_grafo", origem="codigo")  # fmt: skip

    conferida = conferir_frase(AfirmacaoGerada(texto=frase, fatos=[1]), [fato])

    assert (conferida.problemas == ()) == passa, conferida.problemas


@pytest.mark.parametrize("dito", ["exercício", "exercício de", "exercício financeiro de",
                                  "exercícios de"])  # fmt: skip
def test_na_prosa_o_exercicio_do_fato_nao_vira_ano_solto(dito: str) -> None:
    fato = ClaimOut(texto=f"A regra vale no {dito} 2026.", citacoes=["Consulta:1"],
                    natureza="fato_grafo", origem="codigo")  # fmt: skip
    for frase, passa in (("A regra vale no exercício {F1.v1}.", True),
                         ("A regra vale em {F1.v1}.", False)):  # fmt: skip
        conferida = conferir_frase(AfirmacaoGerada(texto=frase, fatos=[1]), [fato])
        assert (conferida.problemas == ()) == passa, (frase, conferida.problemas)


def test_na_prosa_o_ano_do_dossie_nao_vira_exercicio() -> None:
    fato = ClaimOut(texto=DO_CT001, citacoes=["Consulta:1"], natureza="fato_grafo", origem="codigo")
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


def test_so_duas_ferramentas_usam_o_ano() -> None:
    assert {nome: f.ano for nome, f in FERRAMENTAS.items() if f.ano is not None} == {
        "base_da_verificacao": "filtro",
        "itens_sem_documento": "dossie",
    }
