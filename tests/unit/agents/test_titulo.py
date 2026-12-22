import pytest
from pydantic import SecretStr

from irpf_ai.agents.titulo import (
    TITULO_VAZIO,
    Titulo,
    TituloGerado,
    deve_gerar,
    gerar_titulo,
    titulo_provisorio,
    validar,
)
from irpf_ai.core.config import Settings
from irpf_ai.core.security import parece_documento, pseudonimizar_texto
from irpf_ai.llm import FakeLLMGateway, LLMQuotaError

PSEUDONIMO = "<cpf:" + "ab12" * 16 + ">"


TRES_PERGUNTAS = ["Quais os 3 mais complexos?", "E por volume patrimonial?",
                  "Quais documentos para participações societárias?"]  # fmt: skip

# Pergunta como o chat a entrega ao titulador: pseudonimizada com a mesma função do app.
CHAVE_CHAT = SecretStr("chave-de-teste-do-chat")


def do_chat(pergunta: str) -> str:
    return pseudonimizar_texto(pergunta, CHAVE_CHAT)


@pytest.mark.parametrize(
    ("pergunta", "titulo"),
    [
        ("Quais tipos de ativo existem e quais contribuintes os usam?",
         "Tipos ativo contribuintes"),
        ("O que falta no dossiê CT-001?", "Falta dossiê CT-001"),
        ("o que falta no sint-ct-002 em 2026?", "Falta SINT-CT-002 2026"),
        ("Quais documentos do CPF 123.456.789-09?", "Documentos"),  # vira <cpf:...> no chat
        ("conta 12345678901234 do cliente", "Conta cliente"),  # número de documento some
        ("?", TITULO_VAZIO),
        ("Quem é você?", TITULO_VAZIO),
        ("pergunta longa sobre imóveis ações quotas dívidas doações heranças aluguéis",
         "Imóveis ações quotas dívidas doações heranças"),
        # Revisão do Coruja (#68): nada de nome, telefone, e-mail ou CNPJ espaçado.
        ("Quais documentos de Fulana Fictícia?", "Documentos"),
        ("Quais imóveis da Fulana Fictícia da Silva?", "Imóveis"),
        ("Documentos do CNPJ 12 345 678 0001 90", "Documentos"),
        ("Pendências do contribuinte com telefone (11) 98765-4321", "Pendências contribuinte"),
        ("Rendimentos de exemplo.teste@example.invalid", "Rendimentos"),
        ("Fulana Fictícia", TITULO_VAZIO),
    ],
)  # fmt: skip
def test_titulo_provisorio_so_com_termos_de_assunto(pergunta: str, titulo: str) -> None:
    t = titulo_provisorio(do_chat(pergunta))
    assert (t.texto, t.provisorio, t.origem) == (titulo, True, "regra")
    assert len(t.texto.split()) <= 6
    assert not parece_documento(t.texto)


@pytest.mark.parametrize(
    ("bruto", "esperado"),
    [("Tipos de ativo dos contribuintes", "Tipos de ativo dos contribuintes"),
     ("  \"complexidade dos dossiês.\" ", "Complexidade dos dossiês"),
     ("Pendências do dossiê CT-001", "Pendências do dossiê CT-001"),
     ("Top 3 em complexidade", "Top 3 em complexidade"),
     ("Curto demais", None),  # 2 palavras
     ("uma frase longa demais para ser um título curto", None),  # 9 palavras
     ("de da do", None),  # nenhum termo de assunto
     ("Documentos do CPF 123.456.789-09", None),
     (f"Documentos do contribuinte {PSEUDONIMO}", None),
     # Revisão do Coruja (#68): nome e contato são descartados mesmo vindo do modelo.
     ("Dados de exemplo.teste@example.invalid", None),
     ("Documentos de Fulana Fictícia", None),
     ("Imóveis da fulana fictícia", None),
     ("Contato (11) 98765-4321 do cliente", None),
     ("Documentos do CNPJ 12 345 678 0001 90", None),
     ("Rendimentos 11 98765 4321", None)],
)  # fmt: skip
def test_validar_titulo_do_llm(bruto: str, esperado: str | None) -> None:
    assert validar(bruto) == esperado


def test_deve_gerar_so_no_1o_e_3o_turnos_e_nunca_manual() -> None:
    assert [deve_gerar(t, manual=False) for t in (1, 2, 3, 4)] == [True, False, True, False]
    assert not deve_gerar(1, manual=True)


async def test_titulo_do_llm_com_esforco_nenhum() -> None:
    fake = FakeLLMGateway(
        {"agente.titulo": TituloGerado(titulo="Complexidade dos dossiês", mudou_assunto=True)}
    )

    t = await gerar_titulo(fake, perguntas=["Quais os 3 mais complexos?"], atual=None)

    assert t == Titulo(texto="Complexidade dos dossiês", provisorio=False, origem="llm")
    assert fake.calls[0].reasoning_effort == "none"
    assert fake.calls[0].tier == "fast"


@pytest.mark.parametrize(
    "devolvido",
    ["CPF 123.456.789-09 do cliente", "Dados de exemplo.teste@example.invalid",
     "Documentos de Fulana Fictícia"],
)  # fmt: skip
async def test_titulo_com_pii_do_llm_cai_no_provisorio_seguro(devolvido: str) -> None:
    fake = FakeLLMGateway({"agente.titulo": {"titulo": devolvido, "mudou_assunto": True}})
    pergunta = do_chat("O que falta no dossiê CT-001 da Fulana Fictícia?")

    t = await gerar_titulo(fake, perguntas=[pergunta], atual=None)

    assert t == Titulo(texto="Falta dossiê CT-001", provisorio=True, origem="regra")


@pytest.mark.parametrize(
    "devolvido", ["Dados de exemplo.teste@example.invalid", "Documentos de Fulana Fictícia"]
)
async def test_titulo_com_pii_do_llm_mantem_o_atual(devolvido: str) -> None:
    atual = Titulo(texto="Falta dossiê CT-001", provisorio=True, origem="regra")
    fake = FakeLLMGateway({"agente.titulo": {"titulo": devolvido, "mudou_assunto": True}})

    assert await gerar_titulo(fake, perguntas=TRES_PERGUNTAS, atual=atual) is None


async def test_sem_credito_cai_no_provisorio_e_nao_derruba_nada() -> None:
    fake = FakeLLMGateway({"agente.titulo": LLMQuotaError("sem crédito")})

    primeiro = await gerar_titulo(fake, perguntas=["Quais seções existem?"], atual=None)
    depois = await gerar_titulo(fake, perguntas=["Quais seções existem?", "e as verificações?"],
                                atual=primeiro)  # fmt: skip

    assert primeiro is not None
    assert primeiro.provisorio
    assert depois is None  # mantém o provisório; troca quando o LLM voltar


async def test_titulo_manual_nunca_e_sobrescrito() -> None:
    fake = FakeLLMGateway(
        {"agente.titulo": TituloGerado(titulo="Outro assunto qualquer aqui", mudou_assunto=True)}
    )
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

    fake = FakeLLMGateway(
        {"agente.titulo": TituloGerado(titulo="Pendências do dossiê CT-001", mudou_assunto=True)}
    )
    titulador = TituladorAgente(fake)

    provisorio = titulador.provisorio("O que falta no dossiê CT-001?")
    gerado = await titulador.gerar(["O que falta no dossiê CT-001?"], provisorio)

    assert (provisorio.texto, provisorio.origem) == ("Falta dossiê CT-001", "regra")
    assert gerado == Titulo(texto="Pendências do dossiê CT-001", provisorio=False, origem="llm")
    assert await TituladorAgente(None).gerar(["x y"], provisorio) is None


def test_lexico_normalizado_e_sem_sobrenome_solto() -> None:
    from irpf_ai.agents.titulo import _lexico, _sem_acento

    assunto, conectivos, siglas = _lexico()
    assert siglas <= assunto
    for palavra in assunto | conectivos:
        assert palavra == _sem_acento(palavra), palavra  # sem acento e minúscula
    assert "leao" not in assunto  # sobrenome comum; só "carne-leao"
    assert not assunto & conectivos


def test_esquema_de_saida_aceito_no_modo_estrito() -> None:
    """Sem `default` nem limite de tamanho em texto no JSON Schema estrito que o SDK envia."""
    import json

    from openai.lib._pydantic import to_strict_json_schema

    texto = json.dumps(to_strict_json_schema(TituloGerado))
    for proibido in ('"default"', '"minLength"', '"maxLength"'):
        assert proibido not in texto


# ---------------------------------------------- formato uniforme (contrato com o Vitral)


@pytest.mark.parametrize(
    ("pergunta", "titulo"),
    [("IMÓVEIS DO CLIENTE?", "Imóveis cliente"),
     ("quais informes de irpf e Pgbl?", "Informes IRPF PGBL"),
     ("pendências do ct-001", "Pendências CT-001"),
     ("rendimentos tributáveis exclusiva definitiva previdência complementar alimentícia",
      "Rendimentos tributáveis exclusiva definitiva previdência")],  # 60 chars, palavra inteira
)  # fmt: skip
def test_provisorio_em_caixa_de_frase_e_ate_60(pergunta: str, titulo: str) -> None:
    t = titulo_provisorio(do_chat(pergunta))
    assert t.texto == titulo
    assert len(t.texto) <= 60
    assert not t.texto.endswith(".")


@pytest.mark.parametrize(
    ("bruto", "esperado"),
    [("Documentos Exigidos Por Item", "Documentos exigidos por item"),
     ("DOCUMENTOS DO DOSSIÊ ct-001.", "Documentos do dossiê CT-001"),
     ("informes de irpf, pgbl e darf", "Informes de IRPF, PGBL e DARF"),
     ("“Ativos e passivos”", "Ativos e passivos")],
)  # fmt: skip
def test_titulo_do_llm_em_caixa_de_frase(bruto: str, esperado: str) -> None:
    assert validar(bruto) == esperado


# ------------------------------------------------ revisão do Coruja (#75): corte e aspas

LONGO = "Documentos necessários para participações societárias estrangeiras"  # 66 caracteres


def test_titulo_longo_do_llm_e_cortado_por_palavra_e_nao_descartado() -> None:
    assert len(LONGO) == 66
    assert validar(LONGO) == "Documentos necessários para participações societárias"
    assert validar("Imóveis e ativos e passivos e dívidas e participações societárias") is None
    # O corte não termina em conectivo e precisa deixar 3 palavras com assunto.
    assert validar("Documentos exigidos para participações societárias estrangeiras") == (
        "Documentos exigidos para participações societárias"
    )


async def test_terceiro_turno_troca_pelo_titulo_longo_cortado() -> None:
    atual = Titulo(texto="Complexidade dos dossiês", provisorio=False, origem="llm")
    fake = FakeLLMGateway({"agente.titulo": TituloGerado(titulo=LONGO, mudou_assunto=True)})

    novo = await gerar_titulo(fake, perguntas=TRES_PERGUNTAS, atual=atual)

    assert novo == Titulo(texto="Documentos necessários para participações societárias",
                          provisorio=False, origem="llm")  # fmt: skip


@pytest.mark.parametrize(
    ("bruto", "esperado"),
    [("Declaração de “irpf”", "Declaração de IRPF"),
     ("“IRPF” e investimentos", "IRPF e investimentos"),
     ("\"Ativos\", passivos e 'dívidas'", "Ativos, passivos e dívidas"),
     ("Rendimentos «isentos» de IRPF", "Rendimentos isentos de IRPF")],
)  # fmt: skip
def test_aspas_saem_de_qualquer_palavra(bruto: str, esperado: str) -> None:
    assert validar(bruto) == esperado


# ---------------- revisão do Coruja no #82: ao LLM vão só termos de assunto, nunca a pergunta

COM_PII = ("Quais documentos de Fulana Fictícia, fulana.teste@example.invalid, "
           "(11) 98765-4321, sobre imóveis do CT-001?")  # fmt: skip
PII = ("Fulana", "Fictícia", "example.invalid", "@", "98765", "4321")


async def test_primeiro_turno_manda_so_termos_de_assunto_ao_gateway() -> None:
    fake = FakeLLMGateway({"agente.titulo": TituloGerado(titulo="Documentos de imóveis",
                                                         mudou_assunto=True)})  # fmt: skip

    await gerar_titulo(fake, perguntas=[do_chat(COM_PII)], atual=None)

    [chamada] = fake.calls
    assert chamada.variables["termos"] == "- documentos, imóveis, CT-001"
    enviado = repr(chamada.variables) + (chamada.rendered.user if chamada.rendered else "")
    assert not any(p in enviado for p in PII)


async def test_terceiro_turno_manda_so_termos_das_tres_perguntas() -> None:
    atual = Titulo(texto="Documentos de imóveis", provisorio=False, origem="llm")
    fake = FakeLLMGateway({"agente.titulo": TituloGerado(titulo="Pendências do dossiê CT-002",
                                                         mudou_assunto=True)})  # fmt: skip
    perguntas = [do_chat(COM_PII), do_chat("e o telefone 21 99876-5432 da Fulana Fictícia?"),
                 do_chat("Quais pendências do CT-002, fale com fulana@example.invalid")]  # fmt: skip

    novo = await gerar_titulo(fake, perguntas=perguntas, atual=atual)

    [chamada] = fake.calls
    assert chamada.variables["termos"] == "- documentos, imóveis, CT-001\n- pendências, CT-002"
    assert not any(p in repr(chamada.variables) for p in (*PII, "99876", "5432"))
    assert novo is not None
    assert novo.texto == "Pendências do dossiê CT-002"


async def test_pergunta_sem_termo_de_assunto_nem_chama_o_llm() -> None:
    fake = FakeLLMGateway({"agente.titulo": TituloGerado(titulo="x y z", mudou_assunto=True)})

    t = await gerar_titulo(fake, perguntas=[do_chat("Oi, como vai a Fulana Fictícia?")],
                           atual=None)  # fmt: skip

    assert fake.calls == []
    assert t == Titulo(texto=TITULO_VAZIO, provisorio=True, origem="regra")


@pytest.mark.parametrize(
    "texto",
    ["fale com fulana.teste@example.invalid", "ligue (11) 98765-4321", "ligue 11 3456-7890",
     "+55 11 98765 4321"],
)  # fmt: skip
def test_redigir_tira_email_e_telefone(texto: str) -> None:
    from irpf_ai.agents.titulo import redigir

    limpo = redigir(texto)
    assert "@" not in limpo
    assert not any(ch.isdigit() for ch in limpo)


# ------------------------------- revisão do Coruja (#85): telefone local que parece dois anos


async def test_telefone_local_sem_assunto_nao_chega_ao_llm_nem_ao_titulo() -> None:
    fake = FakeLLMGateway({"agente.titulo": TituloGerado(titulo="x y z", mudou_assunto=True)})

    t = await gerar_titulo(fake, perguntas=[do_chat("Ligue para 2020 2025")], atual=None)

    assert fake.calls == []
    assert t == Titulo(texto=TITULO_VAZIO, provisorio=True, origem="regra")


async def test_telefone_local_com_assunto_sai_dos_termos_e_do_titulo_atual() -> None:
    fake = FakeLLMGateway({"agente.titulo": TituloGerado(titulo="Imóveis do dossiê CT-001",
                                                         mudou_assunto=True)})  # fmt: skip
    pergunta = do_chat("Imóveis do CT-001? Ligue para 2020 2025")
    provisorio = titulo_provisorio(pergunta)

    await gerar_titulo(fake, perguntas=[pergunta], atual=provisorio)

    assert provisorio.texto == "Imóveis CT-001"
    [chamada] = fake.calls
    assert chamada.variables["termos"] == "- imóveis, CT-001"
    assert chamada.variables["titulo_atual"] == "Imóveis CT-001"


@pytest.mark.parametrize(
    ("pergunta", "termos"),
    [("Rendimentos de 2025", ["rendimentos", "2025"]),
     ("Declaração do exercício 2025/2026", ["declaração", "exercício", "2025/2026"]),
     ("Bens de 2024-2025", ["bens", "2024-2025"]),
     ("Bens ligue 2020-2025", ["bens"]),  # não consecutivos: telefone
     ("Bens ligue 20202025", ["bens"]),
     ("Bens ligue 92020 2025", ["bens"])],
)  # fmt: skip
def test_anos_fiscais_ficam_e_telefone_local_sai(pergunta: str, termos: list[str]) -> None:
    from irpf_ai.agents.titulo import termos_de_assunto

    assert termos_de_assunto(pergunta) == termos


def test_titulo_do_llm_com_telefone_local_e_descartado() -> None:
    assert validar("Imóveis de 2020 2025") is None
    assert validar("Rendimentos de 2024-2025") == "Rendimentos de 2024-2025"


# -------------------- revisão do Coruja (#85, rodada 2): a pista de contato prevalece


@pytest.mark.parametrize(
    "pergunta",
    ["Ligue para 2024-2025", "Ligue para 2020  2025", "telefone: 2024 2025",
     "whatsapp 9 2024-2025", "Contato 2020.2025"],
)  # fmt: skip
async def test_contato_que_parece_ano_nao_chega_ao_llm(pergunta: str) -> None:
    fake = FakeLLMGateway({"agente.titulo": TituloGerado(titulo="x y z", mudou_assunto=True)})

    t = await gerar_titulo(fake, perguntas=[do_chat(pergunta)], atual=None)

    assert fake.calls == []
    assert t == Titulo(texto=TITULO_VAZIO, provisorio=True, origem="regra")


def test_dois_espacos_entre_blocos_tambem_e_telefone() -> None:
    from irpf_ai.agents.titulo import termos_de_assunto

    assert termos_de_assunto("Bens 2020  2025") == ["bens"]
    assert termos_de_assunto("Bens 2020 . 2025") == ["bens"]


@pytest.mark.parametrize(
    ("pergunta", "titulo"),
    [("IRPF de 2024 e 2025", "IRPF 2024 e 2025"),
     ("Declaração do exercício 2025/2026", "Declaração exercício 2025/2026"),
     ("Rendimentos de 2024-2025", "Rendimentos 2024-2025"),
     ("Imóveis de 2023, 2024 e 2025", "Imóveis 2023 e 2024 e 2025")],
)  # fmt: skip
async def test_modelo_desligado_preserva_a_expressao_fiscal(pergunta: str, titulo: str) -> None:
    """Sem gateway: os anos vizinhos ganham separador seguro e o título não vira genérico."""
    t = await gerar_titulo(None, perguntas=[do_chat(pergunta)], atual=None)
    assert t == Titulo(texto=titulo, provisorio=True, origem="regra")


async def test_termos_vao_ao_llm_separados_por_virgula() -> None:
    fake = FakeLLMGateway({"agente.titulo": TituloGerado(titulo="IRPF de 2024 e 2025",
                                                         mudou_assunto=True)})  # fmt: skip

    t = await gerar_titulo(fake, perguntas=[do_chat("IRPF de 2024 e 2025")], atual=None)

    assert fake.calls[0].variables["termos"] == "- IRPF, 2024, 2025"
    assert t is not None
    assert t.texto == "IRPF de 2024 e 2025"


# ------------------------------------------- #100: o título passa pelo disjuntor do provedor


class _Relogio:
    def __init__(self) -> None:
        self.agora = 1000.0

    def __call__(self) -> float:
        return self.agora


async def test_cota_esgotada_abre_o_disjuntor_e_as_seguintes_nao_chamam() -> None:
    from irpf_ai.agents.titulo import TituladorAgente
    from irpf_ai.llm.disjuntor import Disjuntor

    relogio = _Relogio()
    disjuntor = Disjuntor(pausa_s=60, falhas_para_abrir=3, relogio=relogio)
    fake = FakeLLMGateway({"agente.titulo": LLMQuotaError("sem crédito")})
    titulador = TituladorAgente(fake, disjuntor=disjuntor)
    pergunta = do_chat("Quais documentos para imóveis?")

    primeira = await titulador.gerar([pergunta], None)
    seguintes = [await titulador.gerar([do_chat(f"Imóveis do CT-00{i}?")], None) for i in (1, 2)]

    assert len(fake.calls) == 1  # só a 1ª conversa chamou; abriu o disjuntor
    assert disjuntor.aberto()
    assert primeira is not None
    assert primeira.provisorio
    assert all(t is not None and t.provisorio for t in seguintes)


async def test_titulo_provisorio_vira_definitivo_quando_o_disjuntor_fecha() -> None:
    from irpf_ai.agents.titulo import TituladorAgente
    from irpf_ai.llm.disjuntor import Disjuntor

    relogio = _Relogio()
    disjuntor = Disjuntor(pausa_s=60, falhas_para_abrir=3, relogio=relogio)
    sem_credito = {"ativo": True}

    def titulo(_: object) -> TituloGerado:
        if sem_credito["ativo"]:
            raise LLMQuotaError("sem crédito")
        return TituloGerado(titulo="Documentos de imóveis", mudou_assunto=True)

    fake = FakeLLMGateway({"agente.titulo": titulo})
    titulador = TituladorAgente(fake, disjuntor=disjuntor)
    perguntas = [do_chat("Quais documentos para imóveis?")]

    atual = await titulador.gerar(perguntas, None)
    assert atual is not None
    assert atual.provisorio
    assert await titulador.gerar(perguntas, atual) is None  # aberto: nem chama, fica o atual
    assert len(fake.calls) == 1

    sem_credito["ativo"] = False
    relogio.agora += 61
    definitivo = await titulador.gerar(perguntas, atual)
    assert definitivo == Titulo(texto="Documentos de imóveis", provisorio=False, origem="llm")
    assert not disjuntor.aberto()


async def test_cota_vista_pela_explicacao_vale_para_o_titulo(settings: Settings) -> None:
    """Estado compartilhado: o MESMO disjuntor no agente e no titulador."""
    from irpf_ai.agents.answer.agent import AgenteRespostas
    from irpf_ai.agents.titulo import TituladorAgente
    from irpf_ai.llm.disjuntor import Disjuntor
    from tests.unit.agents.test_agente import FerramentaFalsa, GrafoFalso, requisicao, rodar

    disjuntor = Disjuntor(pausa_s=60, falhas_para_abrir=3, relogio=_Relogio())
    explicacao = FakeLLMGateway({"agente.explicacao": LLMQuotaError("sem crédito")})
    f = FerramentaFalsa()
    agente = AgenteRespostas(GrafoFalso(), settings, ferramentas={f.nome: f},
                             gateway=explicacao, disjuntor=disjuntor)  # fmt: skip
    titulo = FakeLLMGateway({"agente.titulo": TituloGerado(titulo="x y z", mudou_assunto=True)})
    titulador = TituladorAgente(titulo, disjuntor=disjuntor)

    await rodar(agente, requisicao())
    t = await titulador.gerar([do_chat("Quais documentos para imóveis?")], None)

    assert len(explicacao.calls) == 1
    assert titulo.calls == []  # a cota esgotada na explicação já abriu para o título
    assert t is not None
    assert t.provisorio


# ------------------------------------------------------------ revisão do Coruja (#104)


class _GatewayComCache(FakeLLMGateway):
    """Marca como acerto de cache (sem requisição ao provedor) as chamadas de número dado."""

    def __init__(self, respostas: object, *, do_cache: set[int]) -> None:
        super().__init__(respostas)  # type: ignore[arg-type]
        self.do_cache = do_cache
        self.n = 0

    async def generate_structured(self, **kw: object) -> object:  # type: ignore[override]
        self.n += 1
        resultado = await super().generate_structured(**kw)  # type: ignore[arg-type]
        if self.n in self.do_cache:
            from irpf_ai.llm.types import StructuredResult

            usage = resultado.usage.model_copy(update={"cached": True, "attempts": 0})
            return StructuredResult(value=resultado.value, usage=usage)
        return resultado


def _sequencia_titulo(*itens: object) -> object:
    restantes = list(itens)

    def responder(_: object) -> object:
        valor = restantes.pop(0)
        if isinstance(valor, Exception):
            raise valor
        return valor

    return responder


async def test_acerto_de_cache_nao_zera_a_sequencia_de_falhas() -> None:
    from irpf_ai.agents.titulo import TituladorAgente
    from irpf_ai.llm import LLMUnavailableError
    from irpf_ai.llm.disjuntor import Disjuntor

    disjuntor = Disjuntor(pausa_s=60, falhas_para_abrir=3, relogio=_Relogio())
    ok = TituloGerado(titulo="Documentos de imóveis", mudou_assunto=True)
    fake = _GatewayComCache(
        {"agente.titulo": _sequencia_titulo(LLMUnavailableError("503"),
                                            LLMUnavailableError("503"), ok,
                                            LLMUnavailableError("503"))},
        do_cache={3},
    )  # fmt: skip
    titulador = TituladorAgente(fake, disjuntor=disjuntor)
    perguntas = [do_chat("Quais documentos para imóveis?")]

    for _ in range(4):
        await titulador.gerar(perguntas, None)

    assert disjuntor.aberto()  # 3 falhas do provedor seguidas; o cache não as zerou


async def test_acerto_de_cache_na_sonda_nao_fecha_o_disjuntor() -> None:
    from irpf_ai.agents.titulo import TituladorAgente
    from irpf_ai.llm import LLMUnavailableError
    from irpf_ai.llm.disjuntor import Disjuntor

    relogio = _Relogio()
    disjuntor = Disjuntor(pausa_s=60, falhas_para_abrir=3, relogio=relogio)
    ok = TituloGerado(titulo="Documentos de imóveis", mudou_assunto=True)
    fake = _GatewayComCache(
        {"agente.titulo": _sequencia_titulo(LLMQuotaError("sem crédito"), ok,
                                            LLMUnavailableError("503"))},
        do_cache={2},
    )  # fmt: skip
    titulador = TituladorAgente(fake, disjuntor=disjuntor)
    perguntas = [do_chat("Quais documentos para imóveis?")]

    await titulador.gerar(perguntas, None)  # abre por cota
    relogio.agora += 61
    await titulador.gerar(perguntas, None)  # sonda respondida pelo cache: nada aprendido
    await titulador.gerar(perguntas, None)  # nova sonda, de verdade, falha: reabre na hora

    assert disjuntor.aberto()
    assert fake.n == 3


async def test_continuacoes_sem_termos_nao_apagam_o_assunto_da_conversa() -> None:
    """O assunto só na 1ª pergunta e três continuações sem termos: o definitivo ainda sai."""
    from irpf_ai.agents.titulo import TituladorAgente

    fake = FakeLLMGateway({"agente.titulo": TituloGerado(titulo="Imóveis do dossiê CT-001",
                                                         mudou_assunto=True)})  # fmt: skip
    titulador = TituladorAgente(fake)
    perguntas = [do_chat(p) for p in ("Quais imóveis do CT-001?", "E daí?", "Por quê?",
                                      "Ok, e então?")]  # fmt: skip
    atual = Titulo(texto="Imóveis CT-001", provisorio=True, origem="regra")

    novo = await titulador.gerar(perguntas, atual)

    assert novo == Titulo(texto="Imóveis do dossiê CT-001", provisorio=False, origem="llm")
    assert fake.calls[0].variables["termos"] == "- imóveis, CT-001"
