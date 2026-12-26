"""A citação literal de fonte pública no link (#267, ADR 0013).

O texto da Receita sai no link como na conversa. A exceção é só da regra de nome, só dentro das
aspas, e é conferida com o grafo a cada leitura. Dados sintéticos, fora as quatro frases da Receita
que a issue traz como exemplo.
"""

import asyncio
import hashlib
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from neo4j import Record
from neo4j.exceptions import ClientError, ServiceUnavailable

from irpf_ai.agents.answer.routes.vetorial import Texto, _texto
from irpf_ai.agents.composicao import compor
from irpf_ai.agents.contract import AnswerResult, Citation, ClaimOut, QueryRun, VerificationStep
from irpf_ai.agents.interno import OMITIDO
from irpf_ai.api import publico
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.api.deps import get_db, get_graph
from irpf_ai.api.publico import refs_literais, retrato_vigente, snapshot_publico
from irpf_ai.api.routers import compartilhados
from irpf_ai.core.config import Settings

REF, FONTE = "Dispositivo:rfb:sintetico:q1", "Fonte:rfb:sintetica"
INTERNA = ["Consulta:1", "Dispositivo:cp:manual:s01", "Fonte:cp:manual-interno"]
CONFERIDA = VerificationStep(camada=1, regra="citacao_literal", ok=True)
CONSULTA = QueryRun(ref="Consulta:1", rota="vetorial", cypher="RETURN 1", linhas=1, latency_ms=1.0)
# Uma conversa em que "bens", "imposto" e "brasil" são eco de nome.
PERGUNTA = "Quem é Brasil Imposto, titular dos Bens?"
CORPO = "O Imposto do Brasil incide sobre os bens.\nOs bens de Imposto zero ficam de fora."

Relidos = list[Texto]
Retrato = dict[str, Any]


def no_grafo(titulo: str, corpo: str, chave: str) -> dict[str, Any]:
    """A linha que o grafo dá para um dispositivo aprovado."""
    no = {"id": chave, "referencia": titulo, "numero": "1", "texto": corpo}
    fonte = {"id": "rfb:sintetica", "titulo": "Manual da Receita Federal", "versao": "IRPF 2026",
             "tipo": "manual_oficial"}  # fmt: skip
    return {"dispositivo": no, "fonte": fonte, "elos": ["aprovado"], "score": 1.0}


def dispositivo(
    titulo: str = "Bens no Brasil", corpo: str = CORPO, chave: str = "rfb:sintetico:q1"
) -> Texto:
    """O dispositivo aprovado, montado pelo código que monta a citação da resposta."""
    achado = _texto(no_grafo(titulo, corpo, chave))
    assert achado is not None
    return achado


def afirmacao(texto: str, *citacoes: str, **campos: Any) -> ClaimOut:
    base = {"natureza": "orientacao_receita", "origem": "codigo"}
    return ClaimOut(texto=texto, citacoes=list(citacoes), **{**base, **campos})


def da_receita(t: Texto, **campos: Any) -> ClaimOut:
    return afirmacao(t.citacao, "Consulta:1", t.ref, t.ref_fonte, **campos)


def resposta(
    *claims: ClaimOut, painel: Sequence[Texto] = (), passos: Sequence[VerificationStep] = (CONFERIDA,)
) -> Retrato:  # fmt: skip
    refs = dict.fromkeys(r for c in claims for r in c.citacoes)
    textos = {t.ref: t.original for t in painel}
    return AnswerResult(
        answer=compor(claims), claims=list(claims), verification=list(passos), confidence=0.9,
        citations=[Citation(ref=r, label=r.partition(":")[0], texto=textos.get(r)) for r in refs],
        queries=[CONSULTA], agent_version="teste", route=["vetorial"],
    ).model_dump(mode="json")  # fmt: skip


def criar(resultado: Retrato, pergunta: str = PERGUNTA) -> Retrato:
    agora = datetime(2026, 12, 26, tzinfo=UTC)
    return snapshot_publico(
        "Conversa",
        [
            {"papel": "user", "conteudo": pergunta, "criada_em": agora, "resultado": None},
            {"papel": "assistant", "conteudo": resultado["answer"], "criada_em": agora,
             "resultado": resultado},
        ],
    )  # fmt: skip


def retrato_refs(retrato: Retrato) -> list[str]:
    return [c["ref"] for c in retrato["mensagens"][1]["citacoes"]]


def ler(retrato: Retrato, relidos: Relidos, *perguntas: str) -> tuple[str, list[Any]]:
    """O que o link mostra da resposta: o texto e o painel de fontes."""
    mensagem = retrato_vigente(retrato, list(perguntas or [PERGUNTA]), relidos)["mensagens"][1]
    return mensagem["conteudo"], [c["texto"] for c in mensagem["citacoes"]]


def como_hoje(t: Texto, pergunta: str = PERGUNTA) -> tuple[str, list[Any]]:
    """O que sai sem a exceção: a mesma resposta, sem a conferência da citação."""
    return ler(criar(resposta(da_receita(t), painel=[t], passos=()), pergunta), [], pergunta)


NOTA = "\n\n_Itens marcados como proposto ainda não foram aprovados pelo escritório._"
TRACO = "\u2013"  # como a Receita escreve o capítulo
EXEMPLOS = [
    ("Paguei imposto na Espanha, posso compensar?", "Imposto pago fora",
     "O imposto pago no exterior, no país de origem dos rendimentos, pode ser compensado",
     "O [nome] pago no exterior, no país de origem dos rendimentos, pode ser compensado"),
    ("Quem é residente no Brasil para o imposto de renda?", "Residente",
     "Qual é o conceito de residente no Brasil para fins de tributação",
     # "residente" está no vocabulário das respostas (#272); "Brasil", com maiúscula, não.
     "Qual é o conceito de residente no [nome] para fins de tributação"),
    ("Posso deduzir o que gastei com marca-passo?",
     f"DEDUÇÕES {TRACO} DESPESAS MÉDICAS > MARCAPASSO > Marcapasso é dedutível?", "Sim.",
     f"DEDUÇÕES {TRACO} [nome] > [nome] > [nome] é dedutível?"),
    ("Herdei Bens no inventário, como declaro?", "Herança",
     "dos bens e direitos transmitidos causa mortis",
     "dos [nome] e direitos transmitidos causa mortis"),
]  # fmt: skip


@pytest.mark.parametrize(("pergunta", "titulo", "corpo", "mutilado"), EXEMPLOS)
def test_exemplo_da_issue_sai_no_link_como_na_conversa(
    pergunta: str, titulo: str, corpo: str, mutilado: str
) -> None:
    t = dispositivo(titulo, corpo)
    assert mutilado in como_hoje(t, pergunta)[0].replace("\\", "")

    retrato = criar(resposta(da_receita(t), painel=[t]), pergunta)

    assert retrato["mensagens"][1]["conteudo"] == compor([da_receita(t)])
    assert ler(retrato, [t], pergunta) == (compor([da_receita(t)]), [None, corpo, None])


def test_as_quebras_de_linha_da_fonte_ficam() -> None:
    t = dispositivo("Tabela", "- Bens | Imposto\n1. Brasil | 10%\n  \n* Demais bens | 20%")

    texto, painel = ler(criar(resposta(da_receita(t), painel=[t])), [t])

    assert texto == (
        "- Manual da Receita Federal (IRPF 2026), pergunta 1, “Tabela”:  \n"
        "  “- Bens \\| Imposto  \n"
        "  1\\. Brasil \\| 10%  \n"
        "  \\* Demais bens \\| 20%”"
    )
    assert painel[1] == t.original


def test_fora_das_aspas_a_mascara_de_nomes_continua() -> None:
    """O rótulo da citação, a outra afirmação da resposta e o texto do escritório."""
    pergunta = "Quais informes da titular Custódia Manual faltam?"
    t = dispositivo("Custódia", "A custódia do manual.")
    claims = (
        da_receita(t),
        afirmacao("A titular Custódia Manual tem 2 informes.", "Consulta:1"),
        afirmacao("Regra da Custódia no escritório.", *INTERNA, natureza="interpretacao_escritorio"),
    )  # fmt: skip

    texto, _ = ler(criar(resposta(*claims), pergunta), [t], pergunta)

    assert texto == (
        "- \\[nome] da Receita Federal (IRPF 2026), pergunta 1, “Custódia”:  \n"
        "  “A custódia do manual.”\n"
        "- A titular [nome] tem 2 informes.\n"
        f"- {OMITIDO}"
    )


def fora_do_contrato(t: Texto) -> Retrato:
    resultado = resposta(da_receita(t))
    del resultado["claims"][0]["natureza"]
    return resultado


REPROVADA = CONFERIDA.model_copy(update={"ok": False})
SEM_EXCECAO: dict[str, Callable[[Texto], Retrato]] = {
    "sem a conferência": lambda t: resposta(da_receita(t), passos=()),
    "outra conferência": lambda t: resposta(
        da_receita(t), passos=(CONFERIDA.model_copy(update={"regra": "citacao_existe"}),)
    ),
    "conferência reprovada": lambda t: resposta(da_receita(t), passos=(REPROVADA,)),
    "uma das duas reprovada": lambda t: resposta(da_receita(t), passos=(CONFERIDA, REPROVADA)),
    "prosa do modelo": lambda t: resposta(da_receita(t, origem="llm")),
    "proposta": lambda t: resposta(da_receita(t, sinalizacoes=["proposto"])),
    "sem dispositivo": lambda t: resposta(afirmacao(t.citacao, "Consulta:1", FONTE)),
    "cita também um documento": lambda t: resposta(
        afirmacao(t.citacao, "Consulta:1", REF, FONTE, "Documento:doc-1")
    ),
    "dois dispositivos": lambda t: resposta(afirmacao(t.citacao, REF, REF + "0", FONTE)),
    "fonte interna": lambda t: resposta(afirmacao(t.citacao, REF, "Fonte:cp:manual-interno")),
    "afirmação fora do contrato de hoje": fora_do_contrato,
}


@pytest.mark.parametrize("motivo", SEM_EXCECAO)
def test_afirmacao_sem_citacao_literal_aprovada_e_mascarada_inteira(motivo: str) -> None:
    """Mesmo citando só fonte pública, e mesmo que o grafo confirme o texto na leitura."""
    t = dispositivo()

    retrato = criar(SEM_EXCECAO[motivo](t))

    assert refs_literais(retrato) == []
    assert "literais" not in retrato["mensagens"][1]
    texto, _ = ler(retrato, [t])
    assert "[nome]" in texto
    assert "bens" not in texto.casefold()


def test_o_painel_so_entra_na_excecao_com_a_afirmacao() -> None:
    """O mesmo texto da Receita, citado por uma resposta que não passou pela conferência."""
    t = dispositivo()
    resultado = resposta(da_receita(t, origem="llm"), painel=[t])

    assert "[nome]" in ler(criar(resultado), [t])[1][1]


@pytest.mark.parametrize("titulo", ["Outro título", "Bens no Brasil"])
@pytest.mark.parametrize("aprovada", [0, 1])
@pytest.mark.parametrize("situacao", ["apagada", "proposta"])
def test_a_aprovacao_de_uma_fonte_nao_vale_para_outra_com_o_mesmo_texto(
    titulo: str, aprovada: int, situacao: str
) -> None:
    """Na resposta e no painel, também quando a citação inteira é igual: cada trecho depende do próprio
    dispositivo."""
    fontes = [dispositivo(), dispositivo(titulo, chave="rfb:sintetico:q2")]
    retrato = criar(resposta(*map(da_receita, fontes), painel=fontes))
    caiu = fontes[1 - aprovada]
    relidos = [fontes[aprovada]] + ([replace(caiu, status="proposto")] * (situacao == "proposta"))

    texto, painel = ler(retrato, relidos)

    itens, textos = [compor([da_receita(t)]) for t in fontes], [CORPO, CORPO]
    itens[1 - aprovada], textos[1 - aprovada] = como_hoje(caiu)[0], como_hoje(caiu)[1][1]
    assert "[nome]" in textos[1 - aprovada]
    assert (texto, [painel[1], painel[3]]) == ("\n".join(itens), textos)


def test_a_proposta_na_criacao_nao_pega_a_excecao_da_vizinha() -> None:
    aprovada, proposta = dispositivo(), dispositivo("Outro título", chave="rfb:sintetico:q2")
    claims = da_receita(aprovada), da_receita(proposta, sinalizacoes=["proposto"])
    retrato = criar(resposta(*claims, painel=[aprovada, proposta]))

    gravado = [c["texto"] for c in retrato["mensagens"][1]["citacoes"]]
    assert (gravado[1], gravado[3]) == (CORPO, como_hoje(proposta)[1][1])
    assert ler(retrato, [aprovada, proposta])[1] == gravado  # aprovada depois: não foi conferida


LLM = {"origem": "llm"}
# O que a resposta traz antes de duas citações iguais: nem sempre um bloco por afirmação.
ANTES: dict[str, list[ClaimOut]] = {
    "nada": [],
    "um parágrafo": [afirmacao("O Imposto do Brasil.", "Consulta:1")],
    "dois parágrafos": [afirmacao("O Imposto.\n\n- do Brasil.", "Consulta:1")],
    "três parágrafos e um CPF": [afirmacao("Os Bens\n\n\n529.982.247-25\n\ndo Brasil", "Consulta:1")],
    "prosa em dois parágrafos": [afirmacao("Os Bens.\n\nDo Brasil.", "Consulta:1", **LLM)],
    "prosa e dois parágrafos": [
        afirmacao("Os Bens.", "Consulta:1", **LLM),
        afirmacao("Do Brasil.\n \nO Imposto.", "Consulta:1"),
    ],
    "a mesma citação, com um documento": [
        afirmacao(dispositivo().citacao, "Consulta:1", REF + "0", FONTE, "Documento:doc-1")
    ],
    "a mesma citação, proposta": [da_receita(dispositivo(), sinalizacoes=["proposto"])],
}  # fmt: skip


@pytest.mark.parametrize("antes", ANTES)
@pytest.mark.parametrize("aprovada", [0, 1])
@pytest.mark.parametrize("pergunta", [PERGUNTA, "Posso deduzir?"])
def test_cada_item_responde_pelo_proprio_dispositivo_haja_o_que_houver_antes(
    antes: str, aprovada: int, pergunta: str
) -> None:
    """Achado do Lince no #283: com uma afirmação de dois parágrafos antes de duas citações iguais, a
    primeira saía pela aprovação da segunda. A pergunta sem eco não muda nada na criação, e aí o item
    que não tem registro fica igual ao que tem."""
    fontes = [dispositivo(), dispositivo(chave="rfb:sintetico:q2")]
    assert fontes[0].citacao == fontes[1].citacao
    retrato = criar(resposta(*ANTES[antes], *map(da_receita, fontes), painel=fontes), pergunta)

    texto, painel = ler(retrato, [fontes[aprovada]])

    itens = [compor([da_receita(t)]) for t in fontes]
    itens[1 - aprovada] = como_hoje(fontes[1 - aprovada])[0]
    comeco, _, _ = texto.partition("- Manual")
    assert "Bens" not in comeco + texto[len(comeco) :].replace(itens[aprovada], "", 1)
    assert texto.removesuffix(NOTA).endswith("\n".join(itens))
    da_vez = [painel[retrato_refs(retrato).index(t.ref)] for t in fontes]
    assert [p == CORPO for p in da_vez] == [aprovada == 0, aprovada == 1]


@pytest.mark.parametrize("semente", range(20))
def test_citacoes_iguais_saem_como_se_fossem_diferentes(semente: int) -> None:
    """Com uma marca em cada citação, não há o que confundir. Tirada a marca, o link tem de ser o
    mesmo que com as citações iguais."""
    sorteio = random.Random(semente)  # noqa: S311
    tipos = ["citação", *sorteio.choices(["citação", "proposta", "fato", "prosa"], k=6)]
    sorteio.shuffle(tipos)
    textos = sorteio.choices(["Os Bens.", "Do Brasil.\n \n- O Imposto.\n\n529.982.247-25"], k=7)
    aprovadas = [sorteio.random() < 0.5 for _ in tipos]
    perguntas = sorteio.choice([[PERGUNTA], [PERGUNTA, "Quem é a titular Manual?"]])

    vistos = []
    for marca in ("", " zq"):
        fontes = [
            dispositivo(corpo=CORPO + marca * n, chave=f"rfb:sintetico:q{n}")
            for n in range(len(tipos))
        ]
        montar: dict[str, Callable[[Texto, str], ClaimOut]] = {
            "citação": lambda t, _: da_receita(t),
            "proposta": lambda t, _: da_receita(t, sinalizacoes=["proposto"]),
            "fato": lambda _, texto: afirmacao(texto, "Consulta:1"),
            "prosa": lambda _, texto: afirmacao(texto, "Consulta:1", **LLM),
        }
        claims = [montar[tipo](t, x) for tipo, t, x in zip(tipos, fontes, textos, strict=True)]
        retrato = criar(resposta(*claims, painel=fontes))
        relidos = [t for t, sim in zip(fontes, aprovadas, strict=True) if sim]
        vistos.append(str(ler(retrato, relidos, *perguntas)).replace(" zq", ""))

    iguais, diferentes = vistos
    assert iguais == diferentes
    inteiras = sum(tipo == "citação" and sim for tipo, sim in zip(tipos, aprovadas, strict=True))
    assert iguais.count("“O Imposto do Brasil") == inteiras


def test_os_registros_de_duas_citacoes_iguais_nao_se_trocam() -> None:
    """O selo prende a ref, a linha e o item: trocar qualquer um entre os registros tira a exceção."""
    fontes = [dispositivo(), dispositivo(chave="rfb:sintetico:q2")]
    mascarados = "\n".join(como_hoje(t)[0] for t in fontes)
    for campos in (["linha"], ["selo"], ["ref"], ["linha", "selo"]):
        retrato = criar(resposta(*map(da_receita, fontes), painel=fontes))
        primeira, segunda, *_ = retrato["mensagens"][1]["literais"]
        for campo in campos:
            primeira[campo], segunda[campo] = segunda[campo], primeira[campo]

        assert ler(retrato, fontes)[0] == mascarados, campos


@pytest.mark.parametrize(
    "escrita",
    [
        lambda a, meio, b: compor([meio, a, b]),  # a segunda citação fica na mesma linha
        lambda a, meio, b: compor([a, a, meio, b]),
        lambda a, meio, b: compor([a, meio, b, b]),
        lambda a, meio, b: f"{compor([a])}\n\n{compor([a, meio, b])}",
    ],
    ids=["outra ordem", "um item a mais no começo", "um item a mais no fim", "outra parte antes"],
)
def test_resposta_que_nao_e_a_montagem_das_afirmacoes_fica_sem_excecao(
    escrita: Callable[..., str],
) -> None:
    """Não se sabe de quem é cada item. O painel, que é pela ref, continua valendo."""
    fontes = [dispositivo(), dispositivo(chave="rfb:sintetico:q2")]
    claims = da_receita(fontes[0]), afirmacao("Os Bens.", "Consulta:1"), da_receita(fontes[1])
    resultado = resposta(*claims, painel=fontes)
    resultado["answer"] = escrita(*claims)

    retrato = criar(resultado)

    assert retrato["mensagens"][1]["literais"] == [
        {"ref": t.ref, "hash": hashlib.sha256(CORPO.encode()).hexdigest()} for t in fontes
    ]
    texto, painel = ler(retrato, fontes)
    assert "Bens" not in texto
    assert painel.count(CORPO) == 2


def test_o_texto_do_painel_adulterado_sai_mascarado() -> None:
    """O registro e o grafo conferem, mas o que está gravado é outro texto."""
    t = dispositivo()
    retrato = criar(resposta(da_receita(t), painel=[t]))
    retrato["mensagens"][1]["citacoes"][1]["texto"] = CORPO + " Titular Bens."

    [_, texto, _] = ler(retrato, [t])[1]

    assert texto == como_hoje(t)[1][1] + " Titular [nome]."


def test_a_citacao_depois_de_outras_afirmacoes_e_a_excecao_do_bloco_dela() -> None:
    """O bloco anterior com número é refeito, e a máscara dá outra volta no texto inteiro."""
    t = dispositivo()
    antes = (
        afirmacao("Os Bens do Brasil.", "Consulta:1", origem="llm"),
        afirmacao("O Imposto do CPF 529.982.247-25.", "Consulta:1"),
        afirmacao("O Imposto do Brasil.", "Consulta:1"),
    )

    retrato = criar(resposta(*antes, da_receita(t)))
    texto, _ = ler(retrato, [t])

    assert texto == retrato["mensagens"][1]["conteudo"]
    assert texto == (
        "Resumo: Os [nome] do [nome].\n\nO [nome] do CPF [CPF].\n\n- O [nome] do [nome].\n"
        + compor([da_receita(t)])
    )


def test_ref_que_nao_e_texto_no_painel_nao_derruba_o_link() -> None:
    t = dispositivo()
    retrato = criar(resposta(da_receita(t), painel=[t]))
    retrato["mensagens"][1]["citacoes"][1]["ref"] = [REF]

    assert ler(retrato, [t]) == (compor([da_receita(t)]), como_hoje(t)[1])


def adulterado(campo: str, valor: str) -> Callable[[Retrato, Texto], Relidos]:
    def muda(retrato: Retrato, t: Texto) -> Relidos:
        for x in retrato["mensagens"][1]["literais"]:
            x[campo] = valor
        return [replace(t, ref=valor)] if campo == "ref" else [t]

    return muda


def sem_registro(retrato: Retrato, t: Texto) -> Relidos:
    del retrato["mensagens"][1]["literais"]
    return [t]


# O retrato ou o grafo mudou depois que o link foi criado: o que a leitura recebe do grafo.
MUDANCAS: dict[str, Callable[[Retrato, Texto], Relidos]] = {
    "hash adulterado": adulterado("hash", "0" * 64),
    "ref de um texto interno": adulterado("ref", "Dispositivo:cp:manual:s01"),
    "sem o hash": sem_registro,
    "rejeitado ou apagado": lambda _, t: [],
    "voltou a proposto": lambda _, t: [replace(t, status="proposto")],
    "a fonte ficou interna": lambda _, t: [replace(t, ref_fonte="Fonte:cp:manual-interno")],
    "a fonte virou manual interno": lambda _, t: [replace(t, natureza="interpretacao_escritorio")],
    "o texto mudou": lambda _, t: [dispositivo(corpo=CORPO + " Salvo em 2027.")],
    "o título mudou": lambda _, t: [replace(dispositivo("Bens REVOGADOS"), original="outro")],
    "outro dispositivo com o mesmo texto": lambda _, t: [replace(t, ref=REF + "0")],
}


@pytest.mark.parametrize("mudanca", MUDANCAS)
def test_na_leitura_sem_conferencia_o_trecho_sai_como_hoje(mudanca: str) -> None:
    t = dispositivo()
    retrato = criar(resposta(da_receita(t), painel=[t]))
    assert ler(retrato, [t]) == (compor([da_receita(t)]), [None, CORPO, None])

    relidos = MUDANCAS[mudanca](retrato, t)

    assert ler(retrato, relidos) == como_hoje(t)
    assert "[nome]" in como_hoje(t)[0]


@pytest.mark.parametrize(
    ("gravado", "adulterado"),
    [
        ("de fora.”", "de fora.” Titular Bens."),  # na mesma linha
        ("de fora.”", "de fora.”\nTitular Bens."),  # na seguinte, que continua o mesmo parágrafo
        ("- Manual", "Titular Bens, - Manual"),
        ("- Manual", "1. Manual"),
        ("ficam de fora", "da titular Bens Imposto"),
        ("“O Imposto", "“O \\[nome]"),
        ("“Bens no Brasil”", "“Bens no \\[nome]”"),
        ("Manual da", "Fulano da"),
        ("Manual da Receita", "Receita"),  # falta uma palavra, e nada diz que ela saiu
        ("pergunta 1, “", "“"),
        ("Federal", "Federal do titular Fulano"),
        ("Manual da Receita Federal", "\\[nome] da Receita Estadual"),
        ("Manual", "Manual\\[nome]"),  # nada foi omitido ali
        ("Manual", "Ma\\[nome]l"),  # parte da palavra
        ("Manual", "\\[nome]"),  # a palavra inteira, que a máscara não tirou
        ("Federal (IRPF 2026), pergunta 1,", "\\[nome]"),  # com a edição e o número
        ("Manual da", "Manual  da"),
        ("- Manual", "-  Manual"),
        ("- Manual", " - Manual"),
        ("de fora.”", "de fora.” "),
        ("“O Imposto", "“O [Imposto](http://fulano)"),
    ],
)
def test_so_o_item_como_foi_gravado_fica_fora(gravado: str, adulterado: str) -> None:
    """O retrato gravado não vira canal: qualquer diferença no item derruba a exceção dele inteiro."""
    t = dispositivo()
    retrato = criar(resposta(da_receita(t)))
    conteudo = retrato["mensagens"][1]["conteudo"]
    assert conteudo.count(gravado) == 1
    retrato["mensagens"][1]["conteudo"] = conteudo.replace(gravado, adulterado)

    texto, _ = ler(retrato, [t])

    assert "bens" not in texto.casefold()
    assert "[nome]" in texto


def test_nem_com_o_selo_refeito_sai_texto_que_o_grafo_nao_confirma() -> None:
    """O selo não é assinatura: quem escreve no banco pode refazê-lo. Entre aspas sai o texto do grafo, e
    o rótulo passa pela regra de nome."""
    t = dispositivo()
    retrato = criar(resposta(da_receita(t)))
    mensagem, certo = retrato["mensagens"][1], compor([da_receita(t)])
    trocado = certo.replace("Manual da", "Titular Bens da").replace(
        "ficam de fora", "são de Bens Imposto"
    )
    mensagem["conteudo"] = trocado
    mensagem["literais"][0]["selo"] = hashlib.sha256(f"{REF}\n0\n{trocado}".encode()).hexdigest()

    texto, _ = ler(retrato, [t])

    assert texto == certo.replace("Manual da", "Titular \\[nome] da")


NUMEROS = [
    ("CPF 529.982.247-25", "CPF \\[CPF]"),
    ("protocolo 12345678901", "protocolo \\[CPF]"),
    ("CNPJ 11.222.333/0001-81", "CNPJ \\[CNPJ]"),
    ("inscrição 12345678000199", "inscrição \\[CNPJ]"),
    ("recibo 123456789012", "recibo \\[número]"),
    ("recibo 1234567890123456", "recibo \\[número]"),
    ("fale com fulano@exemplo.invalid", "fale com \\[e-mail]"),
    ("CPF 529.982.\n247-25", "CPF \\[CPF]"),  # em duas linhas da fonte
]


@pytest.mark.parametrize(("escrito", "publicado"), NUMEROS)
def test_numero_e_contato_saem_tambem_da_citacao(escrito: str, publicado: str) -> None:
    """Só a regra de nome tem exceção. As palavras e as quebras em volta continuam."""
    base = dispositivo()
    sujo = CORPO + f"\nBens do {escrito}."
    # A busca não cita texto com CPF: aqui ele entra de propósito, também no que o grafo devolve.
    t = replace(base, citacao=base.citacao.replace(CORPO, sujo), original=sujo)

    retrato = criar(resposta(da_receita(t), painel=[t]))

    esperado = compor([da_receita(base)]).replace(
        "de fora.”", f"de fora.  \n  Bens do {publicado}.”"
    )
    assert retrato["mensagens"][1]["conteudo"] == esperado
    limpo = CORPO + f"\nBens do {publicado}.".replace("\\", "")
    assert ler(retrato, [t]) == (esperado, [None, limpo, None])


def test_se_o_item_montado_ainda_tiver_algo_proibido_nao_ha_excecao(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A última conferência é a do item pronto, pelas duas vistas. Aqui a máscara do texto da fonte
    deixa passar um número."""
    base = dispositivo("Os Bens deste teste")  # um texto só dele: o resultado fica em cache
    t = replace(base, citacao=base.citacao.replace("zero", "529.982.247-25"))
    monkeypatch.setattr(publico, "_com_os_nomes", lambda texto: texto)

    mensagem = criar(resposta(da_receita(t)))["mensagens"][1]

    assert mensagem["conteudo"] == como_hoje(t)[0]
    assert "[CPF]" in mensagem["conteudo"]
    assert "literais" not in mensagem


def test_mensagem_gravada_sem_conteudo_abre_vazia() -> None:
    retrato = criar(resposta(da_receita(dispositivo())))
    for mensagem in retrato["mensagens"]:
        mensagem["conteudo"] = None

    assert [m["conteudo"] for m in retrato_vigente(retrato, [PERGUNTA])["mensagens"]] == ["", ""]


def test_retrato_gravado_antes_da_mudanca_sai_como_hoje() -> None:
    """Ele já foi gravado mascarado e sem hash. O grafo confirmar o texto não muda nada."""
    t = dispositivo()
    antigo = criar(resposta(da_receita(t), painel=[t], passos=()))

    assert refs_literais(antigo) == []
    assert ler(antigo, [t]) == ler(antigo, []) == como_hoje(t)


DO_MANUAL, DO_FEDERAL = "Quem é a titular Manual?", "E a titular Federal?"


@pytest.mark.parametrize(
    ("na_criacao", "na_leitura", "rotulo"),
    [
        ([], [DO_MANUAL], "\\[nome] da Receita Federal"),
        ([DO_MANUAL], [DO_MANUAL, DO_FEDERAL], "\\[nome] da \\[nome]"),
        ([DO_FEDERAL], [DO_FEDERAL, DO_MANUAL], "\\[nome] da \\[nome]"),
        ([DO_MANUAL], [DO_FEDERAL], "\\[nome] da \\[nome]"),  # a palavra que já saiu não volta
        ([DO_MANUAL], [], "\\[nome] da Receita Federal"),
        ([DO_MANUAL, DO_FEDERAL], [], "\\[nome] da \\[nome]"),
    ],
)
def test_o_eco_novo_vale_no_rotulo_gravado_e_a_citacao_fica_inteira(
    na_criacao: list[str], na_leitura: list[str], rotulo: str
) -> None:
    """Uma pergunta feita depois do link traz um eco novo. "Bens", "Imposto" e "Brasil" são ecos nas duas
    pontas."""
    t = dispositivo()
    retrato = criar(resposta(da_receita(t), painel=[t]), " ".join([*na_criacao, PERGUNTA]))

    esperado = compor([da_receita(t)]).replace("Manual da Receita Federal", rotulo)
    assert ler(retrato, [t], *na_leitura, PERGUNTA) == (esperado, [None, CORPO, None])
    # Os controles continuam: o grafo mudou, ou alguém escreveu dentro das aspas.
    assert "[nome]" in ler(retrato, [], *na_leitura, PERGUNTA)[1][1]
    retrato["mensagens"][1]["conteudo"] = esperado.replace("incide", "incide sobre Fulano e")
    assert "bens" not in ler(retrato, [t], *na_leitura, PERGUNTA)[0].casefold()


def test_o_registro_dos_trechos_nao_sai_na_resposta_publica() -> None:
    t = dispositivo()
    retrato = criar(resposta(da_receita(t), painel=[t]))
    assert refs_literais(retrato) == [REF]
    citacao, painel = (
        {"ref": REF, "hash": hashlib.sha256(texto.encode()).hexdigest()}
        for texto in (t.citacao, t.original)
    )
    escrito = f"{REF}\n0\n{compor([da_receita(t)])}"
    selo = hashlib.sha256(escrito.encode()).hexdigest()
    assert retrato["mensagens"][1]["literais"] == [citacao | {"linha": 0, "selo": selo}, painel]

    lido = retrato_vigente(retrato, [PERGUNTA], [t]) | {"compartilhado_em": datetime.now(UTC)}
    corpo = compartilhados.Compartilhado.model_validate(lido).model_dump_json()

    assert not any(campo in corpo for campo in ("literais", "hash", "selo", selo))


def test_abstencao_sai_no_link_como_texto_corrido() -> None:
    """Ela não é markdown: a linha que começa com hífen e o asterisco são do texto."""
    motivo = "Não sei.\n\nTexto proposto: 3 * 4\n- as reembolsadas\n1. a [regra](x)"
    abstencao = AnswerResult(
        answer=motivo, confidence=0.0, agent_version="teste", abstained=True,
        abstention_reason="sem_contexto",
    ).model_dump(mode="json")  # fmt: skip

    texto, _ = ler(criar(abstencao, "Posso deduzir?"), [], "Posso deduzir?")

    assert texto == (
        "Não sei.  \n    \n  Texto proposto: 3 \\* 4  \n  \\- as reembolsadas  \n"
        "  1\\. a \\[regra](x)"
    )


class Grafo:
    """O `read` do cliente do grafo, com a falha escolhida."""

    def __init__(self, falha: BaseException | None) -> None:
        self.falha = falha
        self.consultas = 0

    async def read(self, *_: Any, **__: Any) -> list[Any]:
        self.consultas += 1
        if self.falha is None:
            await asyncio.sleep(30)
            return []
        raise self.falha


@pytest.mark.parametrize(
    "falha", [None, ServiceUnavailable("fora do ar"), ClientError("sem índice"), OSError("rede")]
)
async def test_sem_o_grafo_o_link_abre_e_a_citacao_sai_mascarada(
    falha: BaseException | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(compartilhados, "TIMEOUT_GRAFO_S", 0.01)
    grafo = Grafo(falha)

    async with asyncio.timeout(5):
        assert await compartilhados._reler(grafo, [REF]) == []  # type: ignore[arg-type]

    assert grafo.consultas == 1


async def test_retrato_sem_citacao_literal_nao_consulta_o_grafo() -> None:
    grafo = Grafo(None)

    assert await compartilhados._reler(grafo, []) == []  # type: ignore[arg-type]

    assert grafo.consultas == 0


class GrafoComUm(Grafo):
    """O dispositivo de `dispositivo()`, como a releitura o acha."""

    async def read(self, _: str, params: Mapping[str, Any], **__: Any) -> list[Any]:
        self.consultas += 1
        achado = no_grafo("Bens no Brasil", CORPO, "rfb:sintetico:q1")
        return [Record(achado)] if "rfb:sintetico:q1" in params["ids"] else []


def abrir(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, retrato: Retrato, fonte: int = 1
) -> tuple[str, str]:
    """`GET /v1/compartilhados/{token}`, com o retrato gravado e o grafo dados pelo teste: a resposta e
    o texto de uma citação do painel."""

    async def gravado(_: object, __: str, projetar: Any) -> Retrato:
        return await projetar(retrato, [PERGUNTA]) | {"compartilhado_em": datetime.now(UTC)}

    monkeypatch.setattr(compartilhados.repo, "obter_compartilhado", gravado)
    app = create_app(settings, chat_memory=NoMemory(), chat_audit=NoAudit())
    app.dependency_overrides |= {get_db: lambda: None, get_graph: lambda: GrafoComUm(None)}
    resposta = TestClient(app).get(f"/v1/compartilhados/{'a' * 43}")
    assert resposta.status_code == 200, resposta.text
    mensagem = resposta.json()["mensagens"][1]
    return mensagem["conteudo"], mensagem["citacoes"][fonte]["texto"]


@pytest.mark.parametrize("antes", ANTES)
def test_no_link_aberto_so_a_citacao_que_o_grafo_confirma_fica_inteira(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, antes: str
) -> None:
    """A rota inteira, com duas citações iguais: o grafo só acha o dispositivo da segunda."""
    apagada, aprovada = dispositivo(chave="rfb:sintetico:q2"), dispositivo()
    claims = *ANTES[antes], da_receita(apagada), da_receita(aprovada)
    retrato = criar(resposta(*claims, painel=[apagada, aprovada]))

    texto, painel = abrir(settings, monkeypatch, retrato, retrato_refs(retrato).index(apagada.ref))

    esperado = f"{como_hoje(apagada)[0]}\n{compor([da_receita(aprovada)])}"
    assert texto.removesuffix(NOTA).endswith(esperado)
    assert painel == como_hoje(apagada)[1][1]


SEM: Any = object()
REGISTRO_RUIM: dict[str, Any] = {
    "sem ref": {"ref": SEM},
    "sem hash": {"hash": SEM},
    "ref nula": {"ref": None},
    "ref que não é texto": {"ref": ["Dispositivo:rfb:sintetico:q1"]},
    "hash que não é texto": {"hash": {"sha256": "0"}},
    "registro que não é objeto": SEM,
}
SO_NA_RESPOSTA: dict[str, Any] = {
    "sem a linha": {"linha": SEM},
    "sem o selo": {"selo": SEM},
    "linha nula": {"linha": None},
    "linha que não é número": {"linha": [0]},
    "linha em texto": {"linha": "0"},
    "linha booleana": {"linha": False},
    "linha booleana de outro item": {"linha": True},
    "linha quebrada": {"linha": 0.0},
    "linha negativa": {"linha": -1},
    "linha de outro item": {"linha": 1},
    "selo que não é texto": {"selo": 0},
    "selo de outro item": {"selo": "0" * 64},
}


@pytest.mark.parametrize(
    ("indice", "estrago"),
    [(i, e) for i in (0, 1) for e in REGISTRO_RUIM] + [(0, e) for e in SO_NA_RESPOSTA],
)
def test_registro_incompleto_perde_so_o_trecho_dele(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, indice: int, estrago: str
) -> None:
    """O link abre, o trecho sem registro sai como hoje e o outro continua valendo."""
    t = dispositivo()
    retrato = criar(resposta(da_receita(t), painel=[t]))
    certo = compor([da_receita(t)]), CORPO
    assert abrir(settings, monkeypatch, retrato) == certo

    literais, muda = retrato["mensagens"][1]["literais"], (REGISTRO_RUIM | SO_NA_RESPOSTA)[estrago]
    literais[indice] = None if muda is SEM else {
        k: v for k, v in (literais[indice] | muda).items() if v is not SEM
    }  # fmt: skip

    mascarado = como_hoje(t)[0], como_hoje(t)[1][1]
    esperado = (mascarado[0], certo[1]) if indice == 0 else (certo[0], mascarado[1])
    assert abrir(settings, monkeypatch, retrato) == esperado


@pytest.mark.parametrize("literais", [None, "texto", 3, {}, {"ref": REF}, [], [[]]])
def test_registro_que_nao_e_lista_de_trechos_sai_como_hoje(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, literais: object
) -> None:
    t = dispositivo()
    retrato = criar(resposta(da_receita(t), painel=[t]))
    retrato["mensagens"][1]["literais"] = literais

    assert abrir(settings, monkeypatch, retrato) == (como_hoje(t)[0], como_hoje(t)[1][1])
