"""A citação literal de fonte pública no link (#267, ADR 0013).

O texto da Receita sai no link como na conversa. A exceção é só da regra de nome, só dentro das
aspas, e é conferida com o grafo a cada leitura. Dados sintéticos, fora as quatro frases da Receita
que a issue traz como exemplo.
"""

import asyncio
import hashlib
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from neo4j.exceptions import ClientError, ServiceUnavailable

from irpf_ai.agents.answer.routes.vetorial import Texto, _texto
from irpf_ai.agents.composicao import compor, literal
from irpf_ai.agents.contract import AnswerResult, Citation, ClaimOut, QueryRun, VerificationStep
from irpf_ai.agents.interno import OMITIDO
from irpf_ai.api import publico
from irpf_ai.api.publico import refs_literais, retrato_vigente, snapshot_publico
from irpf_ai.api.routers import compartilhados

REF, FONTE = "Dispositivo:rfb:sintetico:q1", "Fonte:rfb:sintetica"
INTERNA = ["Consulta:1", "Dispositivo:cp:manual:s01", "Fonte:cp:manual-interno"]
CONFERIDA = VerificationStep(camada=1, regra="citacao_literal", ok=True)
CONSULTA = QueryRun(ref="Consulta:1", rota="vetorial", cypher="RETURN 1", linhas=1, latency_ms=1.0)
# Uma conversa em que "bens", "imposto" e "brasil" são eco de nome.
PERGUNTA = "Quem é Brasil Imposto, titular dos Bens?"
CORPO = "O Imposto do Brasil incide sobre os bens.\nOs bens de Imposto zero ficam de fora."

Relidos = list[Texto]
Retrato = dict[str, Any]


def dispositivo(titulo: str = "Bens no Brasil", corpo: str = CORPO) -> Texto:
    """O dispositivo aprovado, montado pelo código que monta a citação da resposta."""
    no = {"id": "rfb:sintetico:q1", "referencia": titulo, "numero": "1", "texto": corpo}
    fonte = {"id": "rfb:sintetica", "titulo": "Manual da Receita Federal", "versao": "IRPF 2026",
             "tipo": "manual_oficial"}  # fmt: skip
    achado = _texto({"dispositivo": no, "fonte": fonte, "elos": ["aprovado"], "score": 1.0})
    assert achado is not None
    return achado


def afirmacao(texto: str, *citacoes: str, **campos: Any) -> ClaimOut:
    base = {"natureza": "orientacao_receita", "origem": "codigo"}
    return ClaimOut(texto=texto, citacoes=list(citacoes), **{**base, **campos})


def da_receita(t: Texto, **campos: Any) -> ClaimOut:
    return afirmacao(t.citacao, "Consulta:1", t.ref, t.ref_fonte, **campos)


def resposta(
    *claims: ClaimOut, painel: str | None = None, passos: tuple[VerificationStep, ...] = (CONFERIDA,)
) -> Retrato:  # fmt: skip
    refs = dict.fromkeys(r for c in claims for r in c.citacoes)
    return AnswerResult(
        answer=compor(claims), claims=list(claims), verification=list(passos), confidence=0.9,
        citations=[Citation(ref=r, label=r.partition(":")[0], texto=painel if r == REF else None)
                   for r in refs],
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


def ler(retrato: Retrato, relidos: Relidos, pergunta: str = PERGUNTA) -> tuple[str, list[Any]]:
    """O que o link mostra da resposta: o texto e o painel de fontes."""
    mensagem = retrato_vigente(retrato, [pergunta], relidos)["mensagens"][1]
    return mensagem["conteudo"], [c["texto"] for c in mensagem["citacoes"]]


def como_hoje(t: Texto, pergunta: str = PERGUNTA) -> tuple[str, list[Any]]:
    """O que sai sem a exceção: a mesma resposta, sem a conferência da citação."""
    return ler(criar(resposta(da_receita(t), painel=t.original, passos=()), pergunta), [], pergunta)


TRACO = "\u2013"  # como a Receita escreve o capítulo
EXEMPLOS = [
    ("Paguei imposto na Espanha, posso compensar?", "Imposto pago fora",
     "O imposto pago no exterior, no país de origem dos rendimentos, pode ser compensado",
     "O [nome] pago no exterior, no país de origem dos rendimentos, pode ser compensado"),
    ("Quem é residente no Brasil para o imposto de renda?", "Residente",
     "Qual é o conceito de residente no Brasil para fins de tributação",
     "Qual é o conceito de [nome] no [nome] para fins de tributação"),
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

    retrato = criar(resposta(da_receita(t), painel=t.original), pergunta)

    assert retrato["mensagens"][1]["conteudo"] == compor([da_receita(t)])
    assert ler(retrato, [t], pergunta) == (compor([da_receita(t)]), [None, corpo, None])


def test_as_quebras_de_linha_da_fonte_ficam() -> None:
    t = dispositivo("Tabela", "- Bens | Imposto\n1. Brasil | 10%\n  \n* Demais bens | 20%")

    texto, painel = ler(criar(resposta(da_receita(t), painel=t.original)), [t])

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
    resultado = resposta(da_receita(t, origem="llm"), painel=t.original)

    assert "[nome]" in ler(criar(resultado), [t])[1][1]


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
    retrato = criar(resposta(da_receita(t), painel=t.original))
    assert ler(retrato, [t]) == (compor([da_receita(t)]), [None, CORPO, None])

    relidos = MUDANCAS[mudanca](retrato, t)

    assert ler(retrato, relidos) == como_hoje(t)
    assert "[nome]" in como_hoje(t)[0]


@pytest.mark.parametrize(
    "conteudo",
    [
        "{citacao} Titular Bens.",  # na mesma linha
        "{citacao}\nTitular Bens.",  # na linha seguinte, que continua o mesmo parágrafo
        "Titular Bens, {citacao}",
        "{mudada}",
    ],
)
def test_so_o_bloco_que_e_a_citacao_inteira_fica_fora(conteudo: str) -> None:
    """O retrato gravado não vira canal: texto junto da citação ou dentro dela é mascarado."""
    t = dispositivo()
    retrato = criar(resposta(da_receita(t)))
    citacao = retrato["mensagens"][1]["conteudo"]
    mudada = citacao.replace("ficam de fora", "da titular Bens Imposto")
    retrato["mensagens"][1]["conteudo"] = conteudo.format(citacao=citacao, mudada=mudada)

    texto, _ = ler(retrato, [t])

    assert "bens" not in texto.casefold()
    assert "[nome]" in texto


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

    retrato = criar(resposta(da_receita(t), painel=t.original))

    esperado = compor([da_receita(base)]).replace(
        "de fora.”", f"de fora.  \n  Bens do {publicado}.”"
    )
    assert retrato["mensagens"][1]["conteudo"] == esperado
    limpo = CORPO + f"\nBens do {publicado}.".replace("\\", "")
    assert ler(retrato, [t]) == (esperado, [None, limpo, None])


def test_se_o_item_montado_ainda_tiver_algo_proibido_nao_ha_excecao(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A última conferência é a do bloco pronto, pelas duas vistas. Aqui a montagem do item traz de
    volta um número que a máscara tinha tirado."""
    t = dispositivo()
    monkeypatch.setattr(publico, "literal", lambda texto: literal(texto) + " 529.982.247-25")
    publico._citacao_no_retrato.cache_clear()
    resultado = resposta(da_receita(t)) | {"answer": f"- {literal(t.citacao)} 529.982.247-25"}

    texto = criar(resultado)["mensagens"][1]["conteudo"]

    publico._citacao_no_retrato.cache_clear()
    assert "529" not in texto
    assert "bens" not in texto.casefold()


def test_retrato_gravado_antes_da_mudanca_sai_como_hoje() -> None:
    """Ele já foi gravado mascarado e sem hash. O grafo confirmar o texto não muda nada."""
    t = dispositivo()
    antigo = criar(resposta(da_receita(t), painel=t.original, passos=()))

    assert refs_literais(antigo) == []
    assert ler(antigo, [t]) == ler(antigo, []) == como_hoje(t)


def test_a_mascara_do_rotulo_na_leitura_nao_desfaz_a_citacao() -> None:
    """Uma pergunta feita depois do link traz um eco novo: ele vale no rótulo, e só nele."""
    t = dispositivo("Bens", "Do manual.")
    retrato = criar(resposta(da_receita(t)), "Posso deduzir?")

    mensagem = retrato_vigente(retrato, ["Posso deduzir?", "E a titular Manual?"], [t])

    assert mensagem["mensagens"][1]["conteudo"] == (
        "- \\[nome] da Receita Federal (IRPF 2026), pergunta 1, “Bens”:  \n  “Do manual.”"
    )


def test_o_registro_dos_trechos_nao_sai_na_resposta_publica() -> None:
    t = dispositivo()
    retrato = criar(resposta(da_receita(t), painel=t.original))
    assert refs_literais(retrato) == [REF]
    assert retrato["mensagens"][1]["literais"] == [
        {"ref": REF, "hash": hashlib.sha256(texto.encode()).hexdigest()}
        for texto in (t.citacao, t.original)  # a afirmação e o painel de fontes
    ]

    lido = retrato_vigente(retrato, [PERGUNTA], [t]) | {"compartilhado_em": datetime.now(UTC)}
    corpo = compartilhados.Compartilhado.model_validate(lido).model_dump_json()

    assert "literais" not in corpo
    assert "hash" not in corpo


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
