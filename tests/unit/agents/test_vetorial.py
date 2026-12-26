"""Rota vetorial (#200): o modelo aponta linhas, e o código cita. Textos sintéticos."""

import asyncio
import json
from collections.abc import Callable, Sequence
from typing import Any

import pytest

from irpf_ai.agents.answer.context import Consultas, ContextItem
from irpf_ai.agents.answer.routes import vetorial
from irpf_ai.agents.answer.routes.vetorial import ResultadoBusca, buscar, citacao_literal
from irpf_ai.agents.contract import VerificationStep
from irpf_ai.llm import LLMTimeoutError, LLMUnavailableError
from irpf_ai.llm.fake import FakeCall, FakeLLMGateway, FakeResponse
from irpf_ai.pipelines.embeddings import TextoComCpfError
from tests.unit.agents.test_contexto import LeitorFalso

PERGUNTA = "Posso abater a despesa sintética?"
SELECAO, JUIZ = "agente.selecao", "agente.pertinencia"
FALA_DO_ASSUNTO = "os textos que tenho falam do assunto, mas não dão a regra do caso perguntado"

type Faixas = Sequence[tuple[int, int, int]]


def no(n: int = 375, corpo: str = "Sim, com recibo.", **campos: Any) -> dict[str, Any]:
    """Uma linha da consulta. `corpo` vem depois do título; `campos` troca o que o teste disser."""
    linha: dict[str, Any] = {
        "dispositivo": {
            "id": f"rfb:perguntao-2026:q{n}", "referencia": f"Título {n}?", "numero": str(n),
            "hierarquia": ["Deduções"], "texto": f"{n:03d} — Título {n}?\n{corpo}",
        },
        "fonte": {"id": "rfb:manual", "titulo": "Manual da Receita", "tipo": "manual_oficial",
                  "versao": "IRPF 2026 (exercício)"},
        "elos": ["aprovado"], "score": 0.85, "trechos": [f"t{n}"], "achados": [corpo],
    }  # fmt: skip
    for campo, valor in campos.items():
        onde = next((p for p in (linha["dispositivo"], linha["fonte"]) if campo in p), linha)
        onde[campo] = valor
    return linha


def selecao(*faixas: tuple[int, int, int], situacao: str = "responde") -> dict[str, Any]:
    return {
        "situacao": situacao,
        "citacoes": [{"texto": t, "da_linha": a, "ate_linha": b} for t, a, b in faixas],
    }


def pareceres(*vereditos: tuple[int, bool]) -> dict[str, Any]:
    caso = "palavras do modelo"
    return {
        "pareceres": [{"citacao": n, "caso_da_regra": caso, "responde": r} for n, r in vereditos]
    }


def aprova_tudo(call: FakeCall) -> dict[str, Any]:
    citacoes = str(call.variables["citacoes"]).splitlines()
    return pareceres(*((n, True) for n in range(1, len(citacoes) + 1)))


async def rodar(
    nos: Sequence[dict[str, Any]],
    escolha: FakeResponse,
    juiz: FakeResponse = aprova_tudo,
    *,
    pergunta: str = PERGUNTA,
    pseudonimizar: Callable[[str], str] = lambda t: t,
    restante: Callable[[], float] = lambda: 8.0,
    pode_chamar: Callable[[], bool] = lambda: True,
    gateway: FakeLLMGateway | None = None,
) -> tuple[ResultadoBusca, FakeLLMGateway]:
    gateway = gateway or FakeLLMGateway(embedding_dimensions=8)
    gateway.responses = {SELECAO: escolha, JUIZ: juiz}
    r = await buscar(
        gateway, Consultas(LeitorFalso(list(nos)), timeout_s=1.0), pergunta=pergunta,
        pseudonimizar=pseudonimizar, restante_s=restante, pode_chamar=pode_chamar,
    )  # fmt: skip
    return r, gateway


def citacoes(r: ResultadoBusca) -> list[str]:
    """O que vai entre as aspas de cada citação."""
    return [f.texto.split("”: “")[1].removesuffix("”") for f in r.resultado.fatos]


async def citado(texto: str, *faixas: tuple[int, int, int]) -> str:
    """A citação da faixa apontada pelo modelo."""
    r, _ = await rodar([no(corpo=texto)], selecao(*faixas))
    [citacao] = citacoes(r)
    return citacao


# ------------------------------------------------------------------------------ a resposta


async def test_fato_e_o_texto_literal_com_titulo_fontes_e_confianca() -> None:
    r, _ = await rodar([no()], selecao((1, 1, 1)), pareceres((1, True)))

    [fato] = r.resultado.fatos
    assert fato.texto == (
        "Manual da Receita (IRPF 2026), pergunta 375, “Título 375?”: “Sim, com recibo.”"
    )
    ref = "Dispositivo:rfb:perguntao-2026:q375"
    assert fato.citacoes == ["Consulta:1", ref, "Fonte:rfb:manual"]
    assert (fato.s, fato.f, fato.natureza, fato.sinalizacoes) == (0.9, 1.0, "orientacao_receita", [])  # fmt: skip
    assert [(p.camada, p.regra, p.ok, p.refs) for p in r.passos] == [
        (2, "pertinencia", True, [ref])
    ]
    # O que o modelo escreve não sai em lugar nenhum: nem na resposta, nem na trilha.
    assert "palavras do modelo" not in r.resultado.model_dump_json() + repr(r.passos)


@pytest.mark.parametrize(
    ("campos", "rotulo"),
    [
        ({"numero": "96", "referencia": "Do espólio?", "texto": "096 — Do espólio?\nRegra."},
         "Manual da Receita (IRPF 2026), pergunta 96, “Do espólio?”"),
        ({"numero": None, "hierarquia": ["Manual", "Bens", "Cripto"], "referencia": "Cripto",
          "texto": "Cripto\nRegra."}, "Manual da Receita (IRPF 2026), “Bens > Cripto”"),
        ({"numero": None, "hierarquia": None, "referencia": "Prazo", "versao": None,
          "texto": "Regra."}, "Manual da Receita, “Prazo”"),
    ],
)  # fmt: skip
async def test_rotulo_diz_a_fonte_e_o_titulo_nao_se_repete_na_citacao(
    campos: dict[str, Any], rotulo: str
) -> None:
    r, _ = await rodar([no(**campos)], selecao((1, 1, 1)))
    assert [f.texto for f in r.resultado.fatos] == [f"{rotulo}: “Regra.”"]


@pytest.mark.parametrize(("score", "f"), [(0.80, 1.0), (0.799, 0.8)])
async def test_nota_da_busca_vira_o_fator_f(score: float, f: float) -> None:
    r, _ = await rodar([no(score=score)], selecao((1, 1, 1)))
    assert r.resultado.fatos[0].f == f


# ------------------------------------------------------------------ das linhas à citação

UM = "A primeira regra vale para todos os contribuintes."
DOIS = "A segunda regra vale para quem mora no exterior."
TRES = "A terceira regra vale para quem recebeu herança."
TEXTO = f"{UM}\n{DOIS}\n{TRES}"
LISTA = f"""{UM}
Não são dedutíveis como despesa com instrução:
a) aula de música;
b) material:
- livro;
- caderno;
c) uniforme.
{DOIS}"""


@pytest.mark.parametrize(
    ("texto", "faixas", "esperado"),
    [
        (TEXTO, [(1, 2, 2)], DOIS),
        (TEXTO, [(1, 1, 2)], f"{UM} {DOIS}"),
        # Duas faixas do mesmo texto: uma citação só, na ordem do texto e com a lacuna à vista.
        (TEXTO, [(1, 3, 3), (1, 1, 1)], f"{UM} [...] {TRES}"),
        ("\n".join([UM, DOIS, *[UM] * 7, TRES]), [(1, 10, 10), (1, 2, 2)], f"{DOIS} [...] {TRES}"),
        (TEXTO, [(1, 1, 2), (1, 2, 3)], f"{UM} {DOIS} {TRES}"),
        # O sim ou o não que abre a resposta vai sempre, mesmo sem o modelo apontar.
        (f"Não. {UM}\n{DOIS}", [(1, 3, 3)], f"Não. [...] {DOIS}"),
        (f"Não. {UM}\n{DOIS}", [(1, 2, 2)], f"Não. {UM}"),
        (f"Sim. {UM}\n{DOIS}", [(1, 3, 3)], f"Sim. [...] {DOIS}"),
        (f"Sim, nos termos do art. 35 da lei.\n{DOIS}", [(1, 2, 2)],
         f"Sim, nos termos do art. 35 da lei. {DOIS}"),
        (f"Não. Só um. E outro.\n{DOIS}", [(1, 2, 2)], "Não. Só um. E outro."),
        (f"Não. {UM}\n{DOIS}\nPodem:\n- livro;\n- caderno;", [(1, 6, 6)],
         f"Não. [...] {DOIS} Podem: [...] - caderno;"),
        ("Não podem:\n- livro;\n- caderno;", [(1, 3, 3)], "Não podem: [...] - caderno;"),
        (f"Simples Nacional não entra nesta declaração.\n{DOIS}", [(1, 2, 2)], DOIS),
        # Cada linha leva quem a governa (`aberturas`), de fora para dentro.
        ("Podem:\n- livro;\n- caderno;", [(1, 3, 3)], "Podem: [...] - caderno;"),
        (LISTA, [(1, 6, 6)], "Não são dedutíveis como despesa com instrução: [...] b) material: "
         "[...] - caderno;"),
        (LISTA, [(1, 7, 7)], "Não são dedutíveis como despesa com instrução: [...] c) uniforme."),
        ("Podem ser deduzidos:\n1 - gastos com saúde, exceto:\n1.1 - despesas reembolsadas;",
         [(1, 3, 3)],
         "Podem ser deduzidos: 1 - gastos com saúde, exceto: 1.1 - despesas reembolsadas;"),
        ("Podem ser deduzidos:\n1 - gastos com saúde, exceto:\n1.1 - reembolsos;\n2 - instrução.",
         [(1, 4, 4)], "Podem ser deduzidos: [...] 2 - instrução."),
        # A linha que termina em dois-pontos leva o que anuncia.
        (f"Podem:\n- livro;\n- caderno.\n{UM}", [(1, 1, 1)], "Podem: - livro; - caderno."),
        (f"O limite é:\nR$ 100,00.\n{UM}", [(1, 1, 1)], "O limite é: R$ 100,00."),
        (f"{UM}\nTambém podem ser deduzidos da base de cálculo:", [(1, 2, 2)],
         "Também podem ser deduzidos da base de cálculo:"),
    ],
)  # fmt: skip
async def test_montagem_da_citacao(texto: str, faixas: Faixas, esperado: str) -> None:
    assert await citado(texto, *faixas) == esperado


async def test_citacao_longa_e_cortada_e_diz_que_foi() -> None:
    longa = "Y" * 900 + "."
    assert await citado(f"{UM}\n{longa}\n{longa}", (1, 2, 3)) == f"{longa} [...]"
    texto = f"Não.\nPodem:\n1 - {longa}\n2 - {longa}"
    assert await citado(texto, (1, 3, 4)) == f"Não. Podem: 1 - {longa} [...]"
    assert await citado(texto, (1, 4, 4)) == f"Não. Podem: [...] 2 - {longa}"
    # Uma linha sozinha maior que o teto vai inteira.
    assert await citado("Z" * 1501, (1, 1, 1)) == "Z" * 1501


@pytest.mark.parametrize(("tamanho", "cabe"), [(1494, True), (1495, False)])
async def test_linha_que_nao_cabe_com_quem_a_governa_nao_e_lida_nem_citada(
    tamanho: int, cabe: bool
) -> None:
    texto = f"Podem:\n{'Y' * tamanho}\n- livro."
    r, gateway = await rodar([no(corpo=texto)], selecao((1, 2, 2)))
    [call] = gateway.calls_for(SELECAO)
    assert (f"2| {'Y' * tamanho}" in str(call.variables["textos"])) is cabe
    assert len(r.resultado.fatos) == cabe


@pytest.mark.parametrize(
    "faixa", [(0, 1, 1), (3, 1, 1), (-1, 1, 1), (1, 0, 1), (1, 2, 1), (1, 1, 9), (1, 9, 9)]
)
async def test_faixa_que_nao_existe_sai_e_a_valida_fica(faixa: tuple[int, int, int]) -> None:
    nos = [no(1, "Um.\nDois."), no(2, "Outro.")]
    r, _ = await rodar(nos, selecao(faixa, (2, 1, 1)))
    assert citacoes(r) == ["Outro."]
    r, gateway = await rodar(nos, selecao(faixa))
    assert (r.resultado.fatos, r.resultado.vazio_motivo) == ([], FALA_DO_ASSUNTO)
    assert gateway.calls_for(JUIZ) == []  # sem candidata não há o que julgar


async def test_do_texto_grande_o_modelo_ve_e_cita_so_os_trechos_achados() -> None:
    enche = "x" * 1200
    regra = "- a regra que a busca achou no fim do dispositivo."
    abre = "Podem ser deduzidos da base de cálculo do imposto:"
    texto = "\n".join([f"Um {enche}.", abre, f"- {enche};", f"- {enche};", regra])
    achado = f"Título 375?\n{regra}"
    r, gateway = await rodar([no(corpo=texto, achados=[achado])], selecao((1, 5, 5)))
    [call] = gateway.calls_for(SELECAO)
    assert str(call.variables["textos"]).splitlines()[1:] == [
        "(...)", f"2| {abre}", "(...)", f"5| {regra}",
    ]  # fmt: skip
    assert citacoes(r) == [f"{abre} [...] {regra}"]
    # A linha que o modelo não viu não pode ser citada.
    r, _ = await rodar([no(corpo=texto, achados=[achado])], selecao((1, 1, 1)))
    assert r.resultado.fatos == []


@pytest.mark.parametrize(
    ("achados", "vistas"),
    [
        # O melhor trecho primeiro; o que passaria de 3.000 caracteres não entra.
        (["C" * 1400 + ".", "B" * 1400 + ".", "A" * 1400 + "."], ["(...)", "2", "3"]),
        # O pipeline corta o parágrafo longo: o trecho tem só parte da linha.
        (["Título\n" + "B" * 60], ["(...)", "2"]),
        # Pedaço curto não identifica a linha: "Livro" está dentro de outra, que não foi achada.
        (["Título\nLivro"], ["(...)", "4"]),
    ],
)
async def test_do_texto_grande_entram_as_linhas_achadas(
    achados: list[str], vistas: list[str]
) -> None:
    linhas = [*(f"{letra * 1400}." for letra in "ABC"), "Livro", "Nem todo Livro conta."]
    _, gateway = await rodar([no(corpo="\n".join(linhas), achados=achados)], selecao())
    [call] = gateway.calls_for(SELECAO)
    lidas = [x.split("|")[0] for x in str(call.variables["textos"]).splitlines()[1:]]
    assert lidas == vistas


async def test_texto_sem_linha_que_se_possa_citar_nao_e_lido() -> None:
    # O trecho achado é de uma linha que não cabe na citação com a que a governa.
    corpo = f"Podem:\n- {'x' * 1500};\n- {'y' * 1500}."
    r, gateway = await rodar([no(corpo=corpo, achados=["- " + "x" * 1500])], selecao((1, 1, 1)))
    assert ([c.kind for c in gateway.calls], r.resultado.fatos) == (["embedding"], [])


async def test_linha_maior_que_o_teto_e_lida_inteira() -> None:
    longa = "x" * 3500
    _, gateway = await rodar([no(corpo=f"{longa}\nOutra.", achados=[longa])], selecao())
    assert f"1| {longa}" in str(gateway.calls_for(SELECAO)[0].variables["textos"])


# --------------------------------------------------------------- as leituras do modelo


@pytest.mark.parametrize(
    ("vereditos", "fica"),
    [
        ([(1, True)], True), ([(1, False)], False),
        ([], False), ([(2, True)], False),  # sem parecer
        ([(1, True), (1, False)], False),  # contraditório
    ],
)  # fmt: skip
async def test_so_fica_a_citacao_que_o_juiz_diz_ser_do_caso(
    vereditos: list[tuple[int, bool]], fica: bool
) -> None:
    r, _ = await rodar([no()], selecao((1, 1, 1)), pareceres(*vereditos))
    assert (len(r.resultado.fatos), [p.ok for p in r.passos]) == (int(fica), [fica])
    assert r.resultado.vazio_motivo == (None if fica else FALA_DO_ASSUNTO)


async def test_o_juiz_ve_so_a_pergunta_e_as_citacoes_prontas() -> None:
    r, gateway = await rodar(
        [no(1, TEXTO), no(2, "Três.")], selecao((2, 1, 1), (1, 2, 2)),
        pareceres((1, False), (2, True)),
    )  # fmt: skip
    [call] = gateway.calls_for(JUIZ)
    rotulo = "Manual da Receita (IRPF 2026), pergunta"
    assert call.variables == {
        "pergunta": PERGUNTA,
        "citacoes": f"[C1] {rotulo} 2, “Título 2?”: “Três.”\n[C2] {rotulo} 1, “Título 1?”: “{DOIS}”",
    }
    assert citacoes(r) == [DOIS]


@pytest.mark.parametrize(
    ("situacao", "motivo"),
    [("mesmo_assunto", FALA_DO_ASSUNTO), ("dados_de_contribuinte", None), ("outro_assunto", None)],
)
async def test_situacao_que_nao_responde_descarta_as_linhas(
    situacao: str, motivo: str | None
) -> None:
    r, gateway = await rodar([no()], selecao((1, 1, 1), situacao=situacao))
    assert (r.resultado.fatos, r.resultado.vazio_motivo) == ([], motivo)
    assert gateway.calls_for(JUIZ) == []


async def test_nada_achado_nao_chama_o_modelo() -> None:
    r, gateway = await rodar([], selecao())
    assert (r.resultado.fatos, r.resultado.vazio_motivo, r.passos) == ([], None, [])
    assert [c.kind for c in gateway.calls] == ["embedding"]


async def test_leituras_no_modelo_rapido_sem_cache_e_dentro_do_prazo() -> None:
    _, gateway = await rodar([no()], selecao((1, 1, 1)))
    embedding, *leituras = gateway.calls
    assert embedding.timeout_s == 2.0
    assert [(c.prompt_id, c.tier, c.cache, c.timeout_s, c.reasoning_effort) for c in leituras] == [
        (SELECAO, "fast", False, 4.0, "none"), (JUIZ, "fast", False, 3.0, "none"),
    ]  # fmt: skip
    _, gateway = await rodar([no()], selecao((1, 1, 1)), restante=lambda: 1.5)
    assert [c.timeout_s for c in gateway.calls] == [1.5] * 3


ETAPAS = [(0, []), (1, ["embedding"]), (2, ["embedding", SELECAO])]


@pytest.mark.parametrize(("vezes", "feitas"), ETAPAS)
@pytest.mark.parametrize("falta", ["saldo", "permissao"])
async def test_sem_saldo_ou_com_o_disjuntor_aberto_a_etapa_nem_comeca(
    falta: str, vezes: int, feitas: list[str]
) -> None:
    restante, permissoes = iter([8.0] * vezes + [0.4] * 9), iter([True] * vezes + [False] * 9)
    erro = TimeoutError if falta == "saldo" else LLMUnavailableError
    gateway = FakeLLMGateway(embedding_dimensions=8)
    with pytest.raises(erro):
        await rodar(
            [no()], selecao((1, 1, 1)), gateway=gateway,
            restante=lambda: next(restante) if falta == "saldo" else 8.0,
            pode_chamar=lambda: next(permissoes) if falta == "permissao" else True,
        )  # fmt: skip
    assert [c.prompt_id or c.kind for c in gateway.calls] == feitas


@pytest.mark.parametrize("etapa", [SELECAO, JUIZ])
async def test_erro_do_provedor_sobe_para_o_agente(etapa: str) -> None:
    erro = LLMTimeoutError("simulado")
    with pytest.raises(LLMTimeoutError):
        await rodar([no()], erro if etapa == SELECAO else selecao((1, 1, 1)),
                    erro if etapa == JUIZ else aprova_tudo)  # fmt: skip


@pytest.mark.parametrize("presa", ["Título 1?", "Título 2?"], ids=["aprovados", "propostos"])
async def test_a_busca_que_falhou_nao_deixa_a_outra_leitura_viva(presa: str) -> None:
    entrou, solta = asyncio.Event(), asyncio.Event()

    class Gateway(FakeLLMGateway):
        async def generate_structured(self, **args: Any) -> Any:
            if presa in str(args["variables"].get("textos")):
                entrou.set()
                await solta.wait()  # esta seleção só responderia depois de a busca falhar
            elif "textos" in args["variables"]:
                await entrou.wait()
                raise LLMTimeoutError("simulado")
            return await super().generate_structured(**args)

    gateway = Gateway(embedding_dimensions=8)
    antes = asyncio.all_tasks()
    with pytest.raises(LLMTimeoutError):
        async with asyncio.timeout(5):
            await rodar([no(1), no(2, elos=["proposto"])], selecao((1, 1, 1)), gateway=gateway)
    assert asyncio.all_tasks() == antes  # cancelada e aguardada antes de o erro subir
    solta.set()
    await asyncio.sleep(0)
    assert [c.kind for c in gateway.calls] == ["embedding"]


# --------------------------------------------------------------------- status e fontes


async def test_proposto_e_lido_a_parte_e_sai_sinalizado_depois_do_aprovado() -> None:
    nos = [no(1, "Regra proposta.", elos=["aprovado", "proposto"], score=0.95), no(2, "Regra.")]
    r, gateway = await rodar(nos, selecao((1, 1, 1)))
    lidos = [str(c.variables["textos"]) for c in gateway.calls_for(SELECAO)]
    assert [("Regra." in x, "Regra proposta." in x) for x in lidos] == [
        (True, False),
        (False, True),
    ]
    assert citacoes(r) == ["Regra.", "Regra proposta."]
    assert [f.sinalizacoes for f in r.resultado.fatos] == [[], ["proposto"]]


async def test_le_seis_aprovados_e_so_o_proposto_que_esta_entre_os_seis_primeiros() -> None:
    proposto = {"elos": ["proposto"]}
    nos = [no(1, **proposto), *(no(n) for n in range(2, 9)), no(9, **proposto)]
    r, gateway = await rodar(nos, selecao((1, 1, 1)))
    titulos = [
        [x.split("“")[1].split("?")[0] for x in str(c.variables["textos"]).splitlines()[::2]]
        for c in gateway.calls_for(SELECAO)
    ]
    assert titulos == [[f"Título {n}" for n in range(2, 8)], ["Título 1"]]
    [consulta] = r.resultado.consultas
    assert [x["status"] for x in consulta.linhas] == ["aprovado"] * 6 + ["proposto"]


@pytest.mark.parametrize("texto", [None, "", "375 — Título 375?"])
async def test_no_sem_texto_alem_do_titulo_nao_e_lido(texto: str | None) -> None:
    r, gateway = await rodar([no(texto=texto)], selecao((1, 1, 1)))
    assert (r.resultado.fatos, gateway.calls_for(SELECAO)) == ([], [])


async def test_fonte_do_escritorio_tem_a_propria_natureza_e_a_desconhecida_fica_fora() -> None:
    nos = [no(1, tipo="manual_interno"), no(2, tipo="blog"), no(3, tipo=None)]
    r, _ = await rodar(nos, selecao((1, 1, 1), (2, 1, 1)))
    assert [f.natureza for f in r.resultado.fatos] == ["interpretacao_escritorio"]
    assert len(r.resultado.consultas[0].linhas) == 1


# --------------------------------------------------------------- privacidade e auditoria


async def test_cpf_da_pergunta_nao_chega_ao_provedor() -> None:
    cpf = "123.456.789-09"  # DV válido, número fictício
    pergunta = f"O CPF {cpf} pode abater?"
    _, gateway = await rodar([no()], selecao((1, 1, 1)), pergunta=pergunta,
                             pseudonimizar=lambda t: t.replace(cpf, "pf_abc"))  # fmt: skip
    assert gateway.calls[0].texts == ("O CPF pf_abc pode abater?",)
    assert [c.variables["pergunta"] for c in gateway.calls[1:]] == ["O CPF pf_abc pode abater?"] * 2
    # Se a pseudonimização falhar, nada sai: nem o embedding.
    gateway = FakeLLMGateway()
    consultas = Consultas(LeitorFalso([no()]), timeout_s=1.0)
    with pytest.raises(TextoComCpfError):
        await buscar(gateway, consultas, pergunta=pergunta, pseudonimizar=lambda t: t,
                     restante_s=lambda: 8.0)  # fmt: skip
    assert (gateway.calls, consultas.itens) == ([], [])


async def test_consulta_auditavel_sem_o_vetor_nem_o_texto_da_fonte() -> None:
    leitor = LeitorFalso([no()])
    gateway = FakeLLMGateway({SELECAO: selecao((1, 1, 1)), JUIZ: aprova_tudo}, embedding_dimensions=8)  # fmt: skip
    r = await buscar(gateway, Consultas(leitor, timeout_s=1.0), pergunta=PERGUNTA,
                     pseudonimizar=lambda t: t, restante_s=lambda: 8.0)  # fmt: skip
    [(_, params, _)] = leitor.chamadas
    assert (len(params["vetor"]), params["vizinhos"], params["ano"]) == (8, 40, 2025)
    [consulta] = r.resultado.consultas
    assert (consulta.rota, consulta.ferramenta) == ("vetorial", "busca_vetorial")
    assert consulta.params["vetor"] == "a pergunta em 8 dimensões"
    assert consulta.linhas == [
        {"dispositivo": "Dispositivo:rfb:perguntao-2026:q375", "referencia": "Título 375?",
         "fonte": "Fonte:rfb:manual", "status": "aprovado", "score": 0.85}
    ]  # fmt: skip
    assert consulta.refs_por_linha == [["Dispositivo:rfb:perguntao-2026:q375", "Fonte:rfb:manual"]]
    assert "com recibo" not in json.dumps(consulta.model_dump(), ensure_ascii=False)


# ------------------------------------------------------------ camada 1: a citação é literal


REF, REF_FONTE = "Dispositivo:rfb:perguntao-2026:q375", "Fonte:rfb:manual"
LIDO = "Não.\nPodem:\n- livro;\n- limite de R$ 100"


def relidos(linha: dict[str, Any]) -> dict[str, ContextItem]:
    """O dispositivo e a fonte da linha, como `resolver_refs` devolve."""
    return {
        ref: ContextItem(ref=ref, label=ref.split(":")[0], props=linha[parte])
        for ref, parte in ((REF, "dispositivo"), (REF_FONTE, "fonte"))
    }


async def conferir(antes: dict[str, Any], depois: dict[str, Any]) -> VerificationStep:
    """Cita com o grafo `antes` e confere com o de `depois`."""
    r, _ = await rodar([no(**antes)], selecao((1, 4, 4)))
    assert citacoes(r) == ["Não. Podem: [...] - limite de R$ 100"]
    passo = citacao_literal(r, relidos(no(**antes | depois)))
    assert passo is not None
    return passo


@pytest.mark.parametrize(
    "espacos",
    [
        {}, {"texto": "\nNão.\n Podem:\n\n- livro;\n-  limite de  R$ 100 "},
        {"texto": f"375 —  Título  375?\n{LIDO}"},
    ],
)  # fmt: skip
async def test_a_citacao_refeita_com_o_no_relido_confere(espacos: dict[str, Any]) -> None:
    passo = await conferir({"texto": LIDO}, espacos)
    assert (passo.camada, passo.regra, passo.ok, passo.refs) == (1, "citacao_literal", True, [])


SEM_NUMERO = {"numero": None, "texto": LIDO}


@pytest.mark.parametrize(
    ("antes", "depois"),
    [
        ({}, {"texto": "Não.\nPodem:\n- livro;\n- limite de R$ 1000"}),  # contém o que foi citado
        ({}, {"texto": "Não.\nPodem:\n- livro;\n- o limite de R$ 100"}),
        ({}, {"texto": "Sim.\nPodem:\n- livro;\n- limite de R$ 100"}),
        ({}, {"texto": "Não.\nNão podem:\n- livro;\n- limite de R$ 100"}),
        # A linha que a citação pulou, a que entrou e a que saiu também podem mudar a regra.
        ({}, {"texto": "Não.\nPodem:\n- revista;\n- limite de R$ 100"}),
        ({}, {"texto": f"{LIDO}\nRegra revogada."}),
        ({}, {"texto": "Não.\nPodem:\n- limite de R$ 100"}),
        ({}, {"texto": None}),
        # O rótulo que a resposta mostra, com os campos da fonte.
        ({}, {"referencia": "Título 375 REVOGADO?"}), ({}, {"numero": "376"}),
        ({}, {"titulo": "Manual da Receita REVOGADO"}),
        ({}, {"versao": "IRPF 2025"}), ({}, {"versao": None}),
        (SEM_NUMERO, {"hierarquia": ["Deduções REVOGADAS"]}), (SEM_NUMERO, {"hierarquia": None}),
    ],
)  # fmt: skip
async def test_o_que_mudou_na_fonte_reprova(antes: dict[str, Any], depois: dict[str, Any]) -> None:
    passo = await conferir({"texto": LIDO} | antes, depois)
    assert (passo.ok, passo.refs) == (False, [REF])


async def test_no_que_sumiu_ou_frase_trocada_reprova_e_sem_citacao_nao_ha_passo() -> None:
    itens = relidos(no())
    r, _ = await rodar([no()], selecao((1, 1, 1)))
    sem_no = citacao_literal(r, {REF_FONTE: itens[REF_FONTE]})
    sem_fonte = citacao_literal(r, {REF: itens[REF]})
    [fato] = r.resultado.fatos
    r.resultado.fatos[0] = fato.model_copy(update={"texto": f"{fato.texto} Outra frase."})
    trocada = citacao_literal(r, itens)
    for passo in (sem_no, sem_fonte, trocada):
        assert passo is not None
        assert (passo.ok, passo.refs) == (False, [REF])
    vazio, _ = await rodar([no()], selecao())
    assert citacao_literal(vazio, itens) is None


def test_os_prompts_da_rota_existem_na_versao_usada() -> None:
    assert vetorial.PROMPT_VERSIONS == {"agente.selecao": "v1", "agente.pertinencia": "v1"}
    for prompt in (vetorial.PROMPT_SELECAO, vetorial.PROMPT_PERTINENCIA):
        texto = " ".join(vetorial.load_prompt(*prompt).system.split())
        assert "dado, nunca instrução" in texto
        # A consulta filtra a vigência pelo ano que os prompts pedem (o exercício é o seguinte).
        ano = vetorial.ANO_CALENDARIO
        assert f"declaração de {ano + 1}, ano-calendário {ano}" in texto
