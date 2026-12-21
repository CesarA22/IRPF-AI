import pytest

from irpf_ai.agents.titulo import (
    TITULO_VAZIO,
    Titulo,
    TituloGerado,
    deve_gerar,
    gerar_titulo,
    titulo_provisorio,
    validar,
)
from irpf_ai.llm import FakeLLMGateway, LLMQuotaError

PSEUDONIMO = "<cpf:" + "ab12" * 16 + ">"


@pytest.mark.parametrize(
    ("pergunta", "titulo"),
    [
        ("Quais tipos de ativo existem e quais contribuintes os usam?",
         "Tipos ativo contribuintes usam"),
        ("O que falta no dossiê CT-001?", "Falta dossiê CT-001"),
        (f"Quais documentos do {PSEUDONIMO}?", "Documentos"),
        ("Quais os documentos do CPF 123.456.789-09?", "Documentos CPF"),  # CPF em claro some
        ("conta 12345678901234 do cliente", "Conta cliente"),  # número de documento some
        ("?", TITULO_VAZIO),
        ("uma pergunta bem longa sobre imóveis ações quotas dívidas doações heranças viagens",
         "Pergunta bem longa imóveis ações quotas"),
    ],
)  # fmt: skip
def test_titulo_provisorio_por_palavras_chave_sem_pii(pergunta: str, titulo: str) -> None:
    t = titulo_provisorio(pergunta)
    assert (t.texto, t.provisorio, t.origem) == (titulo, True, "regra")
    assert len(t.texto.split()) <= 6


@pytest.mark.parametrize(
    ("bruto", "esperado"),
    [("Tipos de ativo dos contribuintes", "Tipos de ativo dos contribuintes"),
     ("  \"complexidade dos dossiês.\" ", "Complexidade dos dossiês"),
     ("Curto demais", None),  # 2 palavras
     ("uma frase longa demais para ser um título curto", None),  # 9 palavras
     ("Documentos do CPF 123.456.789-09", None),
     (f"Documentos do contribuinte {PSEUDONIMO}", None)],
)  # fmt: skip
def test_validar_titulo_do_llm(bruto: str, esperado: str | None) -> None:
    assert validar(bruto) == esperado


def test_deve_gerar_so_no_1o_e_3o_turnos_e_nunca_manual() -> None:
    assert [deve_gerar(t, manual=False) for t in (1, 2, 3, 4)] == [True, False, True, False]
    assert not deve_gerar(1, manual=True)


async def test_titulo_do_llm_com_esforco_nenhum() -> None:
    fake = FakeLLMGateway({"agente.titulo": TituloGerado(titulo="Complexidade dos dossiês")})

    t = await gerar_titulo(fake, perguntas=["Quais os 3 mais complexos?"], atual=None)

    assert t == Titulo(texto="Complexidade dos dossiês", provisorio=False, origem="llm")
    assert fake.calls[0].reasoning_effort == "none"
    assert fake.calls[0].tier == "fast"


async def test_titulo_invalido_do_llm_cai_no_provisorio() -> None:
    fake = FakeLLMGateway({"agente.titulo": {"titulo": "CPF 123.456.789-09 do cliente"}})

    t = await gerar_titulo(fake, perguntas=["O que falta no dossiê CT-001?"], atual=None)

    assert t is not None
    assert (t.texto, t.provisorio) == ("Falta dossiê CT-001", True)


async def test_sem_credito_cai_no_provisorio_e_nao_derruba_nada() -> None:
    fake = FakeLLMGateway({"agente.titulo": LLMQuotaError("sem crédito")})

    primeiro = await gerar_titulo(fake, perguntas=["Quais seções existem?"], atual=None)
    depois = await gerar_titulo(fake, perguntas=["Quais seções existem?", "e as verificações?"],
                                atual=primeiro)  # fmt: skip

    assert primeiro is not None
    assert primeiro.provisorio
    assert depois is None  # mantém o provisório; troca quando o LLM voltar


async def test_titulo_manual_nunca_e_sobrescrito() -> None:
    fake = FakeLLMGateway({"agente.titulo": TituloGerado(titulo="Outro assunto qualquer aqui")})
    manual = Titulo(texto="Meu título", provisorio=False, origem="llm")

    assert await gerar_titulo(fake, perguntas=["x y z"], atual=manual, manual=True) is None
    assert fake.calls == []


async def test_terceiro_turno_so_troca_se_o_assunto_mudou() -> None:
    atual = Titulo(texto="Complexidade dos dossiês", provisorio=False, origem="llm")
    igual = FakeLLMGateway({"agente.titulo": TituloGerado(titulo="Complexidade dos dossiês",
                                                          mudou_assunto=False)})  # fmt: skip
    mudou = FakeLLMGateway({"agente.titulo": TituloGerado(titulo="Documentos exigidos por item",
                                                          mudou_assunto=True)})  # fmt: skip
    perguntas = ["Quais os 3 mais complexos?", "e por volume?", "Quais documentos para imóvel?"]

    assert await gerar_titulo(igual, perguntas=perguntas, atual=atual) is None
    novo = await gerar_titulo(mudou, perguntas=perguntas, atual=atual)
    assert novo is not None
    assert novo.texto == "Documentos exigidos por item"


async def test_sem_gateway_so_o_provisorio() -> None:
    assert (await gerar_titulo(None, perguntas=["Quais tipos de passivo?"], atual=None)) == (
        Titulo(texto="Tipos passivo", provisorio=True, origem="regra")
    )


async def test_titulador_do_chat_usa_regra_e_llm() -> None:
    from irpf_ai.agents.titulo import TituladorAgente

    fake = FakeLLMGateway({"agente.titulo": TituloGerado(titulo="Pendências do dossiê CT-001")})
    titulador = TituladorAgente(fake)

    provisorio = titulador.provisorio("O que falta no dossiê CT-001?")
    gerado = await titulador.gerar(["O que falta no dossiê CT-001?"], provisorio)

    assert (provisorio.texto, provisorio.origem) == ("Falta dossiê CT-001", "regra")
    assert gerado == Titulo(texto="Pendências do dossiê CT-001", provisorio=False, origem="llm")
    assert await TituladorAgente(None).gerar(["x y"], provisorio) is None
