"""Link público somente leitura de uma conversa (#59, parte 3), contra um Postgres real."""

import html
import json
import re
import unicodedata
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from irpf_ai.agents.contract import (
    AgentEvent,
    AnswerRequest,
    AnswerResult,
    Citation,
    ClaimOut,
    DoneEvent,
    ErrorEvent,
)
from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.api.publico import _normal
from irpf_ai.core.config import Settings
from irpf_ai.db import migrate
from tests.conftest import liberar_sessao
from tests.integration.conftest import postgres_sql

pytestmark = pytest.mark.integration

CPF = "529.982.247-25"
REF = "Documento:abc"
NOME, EMAIL, FONE = "Mariana Lopes", "mariana@exemplo.invalid", "(11) 98765-4321"
ID_PESSOA = "a1" * 32  # id_pseudonimo sintético
REF_PESSOA = f"PessoaFisica:{ID_PESSOA}"


class _Agente:
    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        yield DoneEvent(
            result=AnswerResult(
                answer=f"O informe de Mariana, titular {CPF}, foi encontrado. Contato: {EMAIL}.",
                claims=[
                    ClaimOut(
                        texto="Informe encontrado.",
                        citacoes=[REF],
                        natureza="fato_grafo",
                        origem="codigo",
                    )
                ],
                citations=[
                    Citation(ref=REF, label="Documento", texto=f"Titular {CPF}, 2025, {EMAIL}"),
                    Citation(ref=REF_PESSOA, label="PessoaFisica", texto="Lopes"),
                ],
                confidence=0.9,
                agent_version="teste",
                route=["ferramenta"],
            )
        )


@pytest.fixture
def app(postgres_isolado: Settings) -> FastAPI:
    migrate.upgrade(postgres_isolado)
    return create_app(
        postgres_isolado, answer_agent=_Agente(), chat_memory=NoMemory(), chat_audit=NoAudit()
    )


@pytest.fixture
def logado(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(liberar_sessao(app)) as client:
        yield client


def _anonimo(app: FastAPI, cliente: TestClient, caminho: str) -> Any:
    """GET SEM sessão: tira os overrides (o cliente não tem cookie) e os devolve.

    O mesmo cliente, e não um segundo TestClient: outro lifespan trocaria os pools da app."""
    app.dependency_overrides.clear()
    try:
        return cliente.get(caminho)
    finally:
        liberar_sessao(app)


def _publico(app: FastAPI, cliente: TestClient, token: str) -> Any:
    return _anonimo(app, cliente, f"/v1/compartilhados/{token}")


def _conversa(logado: TestClient) -> str:
    pergunta = f"cadê o informe da {NOME} ({CPF}), {EMAIL}, {FONE}?"
    resposta = logado.post("/v1/chat", json={"question": pergunta})
    conversa: str = resposta.headers["x-conversation-id"]
    return conversa


def test_link_publico_congelado_sem_cpf_e_sem_internos(app: FastAPI, logado: TestClient) -> None:
    conversa = _conversa(logado)
    logado.patch(f"/v1/conversas/{conversa}", json={"titulo": f"IR da {NOME}, {EMAIL}"})

    link = logado.post(f"/v1/conversas/{conversa}/compartilhar").json()
    de_novo = logado.post(f"/v1/conversas/{conversa}/compartilhar").json()
    logado.post("/v1/chat", json={"question": "mais uma", "conversation_id": conversa})
    publico = _publico(app, logado, link["token"])

    assert len(link["token"]) == 43
    assert de_novo == link  # um link ativo por conversa
    assert publico.status_code == 200
    assert publico.headers["cache-control"] == "no-store"
    assert "noindex" in publico.headers["x-robots-tag"]
    corpo = publico.json()
    assert [m["papel"] for m in corpo["mensagens"]] == ["user", "assistant"]  # congelado
    texto = publico.text
    proibidos = (CPF, "52998224725", "<cpf:", ID_PESSOA, "Mariana", "Lopes", EMAIL, "98765")
    for proibido in (*proibidos, "request_id", "cypher", "usage", "verification"):
        assert proibido not in texto, proibido
    assert corpo["titulo"] == "Informe"  # o manual tinha nome: sai o título de regra
    assert corpo["mensagens"][0] | {"criada_em": None} == {
        "papel": "user",
        "conteudo": "Pergunta sobre informe",
        "resumida": True,
        "criada_em": None,
        "citacoes": [],
    }
    assert corpo["mensagens"][1]["conteudo"] == (
        "O informe de [nome], titular [CPF], foi encontrado. Contato: [e-mail]."
    )
    assert corpo["mensagens"][1]["citacoes"] == [
        {
            "ref": REF,
            "label": "Documento",
            "texto": "Titular [CPF], 2025, [e-mail]",
            "status": None,
        },
        {
            "ref": "PessoaFisica:pessoa-2",  # pessoa-1 é o CPF da pergunta; esta é outra pessoa
            "label": "PessoaFisica",
            "texto": "[nome]",
            "status": None,
        },
    ]
    detalhe = logado.get(f"/v1/conversas/{conversa}").json()
    # A conversa privada não muda: o título manual e a pergunta original continuam lá.
    assert detalhe["titulo"].startswith("IR da Mariana")
    assert NOME in detalhe["mensagens"][0]["conteudo"]
    assert detalhe["compartilhada"] is True
    assert detalhe["compartilhamento"]["token"] == link["token"]


def test_revogar_e_compartilhar_de_novo_troca_o_token(app: FastAPI, logado: TestClient) -> None:
    conversa = _conversa(logado)
    antigo = logado.post(f"/v1/conversas/{conversa}/compartilhar").json()["token"]

    assert logado.delete(f"/v1/conversas/{conversa}/compartilhar").status_code == 204
    revogado = _publico(app, logado, antigo)
    novo = logado.post(f"/v1/conversas/{conversa}/compartilhar").json()["token"]

    assert revogado.status_code == 404
    assert revogado.json()["error"]["code"] == "compartilhamento_nao_encontrado"
    assert novo != antigo
    assert _publico(app, logado, novo).status_code == 200
    assert _publico(app, logado, antigo).status_code == 404


def test_conversa_excluida_derruba_o_link_e_restaurar_devolve(
    app: FastAPI, logado: TestClient
) -> None:
    conversa = _conversa(logado)
    token = logado.post(f"/v1/conversas/{conversa}/compartilhar").json()["token"]

    logado.delete(f"/v1/conversas/{conversa}")
    assert _publico(app, logado, token).status_code == 404
    logado.post(f"/v1/conversas/{conversa}/restaurar")
    assert _publico(app, logado, token).status_code == 200


def test_token_malformado_ou_conversa_inexistente_e_404(
    app: FastAPI, logado: TestClient, postgres_isolado: Settings
) -> None:
    # Controle: no mesmo contexto anônimo, uma rota protegida pede sessão.
    assert _anonimo(app, logado, "/v1/conversas").status_code == 401
    assert _publico(app, logado, "curto").status_code == 404
    assert _publico(app, logado, "x" * 43).status_code == 404
    assert logado.post(f"/v1/conversas/{'a' * 32}/compartilhar").status_code == 404
    assert logado.delete(f"/v1/conversas/{'a' * 32}/compartilhar").status_code == 404
    assert postgres_sql(postgres_isolado, "SELECT count(*) FROM compartilhamentos") == [(0,)]


class _AgenteEco:
    """Devolve o nome em maiúsculas e telefones sem DDD (variantes da rodada 2 do #99)."""

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        texto = (
            "O informe de FULANA FICTÍCIA foi encontrado. "
            "Central: (00) 90000 - 0000. Atendimento: 90000-0000. Ano-calendário 2024-2025."
        )
        yield DoneEvent(
            result=AnswerResult(
                answer=texto,
                claims=[
                    ClaimOut(texto="ok", citacoes=[REF], natureza="fato_grafo", origem="codigo")
                ],
                citations=[Citation(ref=REF, label="Documento", texto=texto)],
                confidence=0.9,
                agent_version="teste",
                route=["ferramenta"],
            )
        )


@pytest.mark.parametrize(
    "pergunta",
    ["Quais informes de Fulana Fictícia faltam?", "quais informes de fulana ficticia faltam?"],
    ids=["maiusculas", "minusculas"],
)
def test_nome_em_qualquer_caixa_e_telefone_sem_ddd_nao_saem(
    postgres_isolado: Settings, pergunta: str
) -> None:
    migrate.upgrade(postgres_isolado)
    app = create_app(
        postgres_isolado, answer_agent=_AgenteEco(), chat_memory=NoMemory(), chat_audit=NoAudit()
    )
    with TestClient(liberar_sessao(app)) as logado:
        conversa = logado.post("/v1/chat", json={"question": pergunta}).headers["x-conversation-id"]
        token = logado.post(f"/v1/conversas/{conversa}/compartilhar").json()["token"]
        publico = _publico(app, logado, token)

    gravado = postgres_sql(postgres_isolado, "SELECT snapshot::text FROM compartilhamentos")
    for texto in (publico.text, str(gravado)):
        dobrado = texto.casefold()
        for proibido in ("fulana", "fictícia", "ficticia", "90000", "0000-", "(00)"):
            assert proibido not in dobrado, proibido
    resposta = publico.json()["mensagens"][1]
    esperado = (
        "O informe de [nome] foi encontrado. "
        # #193: até 3 caracteres que não são letra nem vírgula ligam algarismos; "(00) 90000 -
        # 0000" tem 11 e vira [CPF], com o "(" de antes do primeiro algarismo.
        "Central: ([CPF]. Atendimento: [telefone]. Ano-calendário 2024-2025."
    )
    assert resposta["conteudo"] == esperado
    assert resposta["citacoes"][0]["texto"] == esperado


_CONECTIVOS = {"de", "da", "das", "do", "dos", "e"}


class _AgenteSobrenome:
    """Repete o nome da titular, que é todo do vocabulário (rodada 1 do Coruja no #125)."""

    def __init__(self, nome: str) -> None:
        self.texto = f"A titular {nome} não tem informe das fontes pagadoras do financiamento."

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        yield DoneEvent(
            result=AnswerResult(
                answer=self.texto,
                claims=[
                    ClaimOut(texto="ok", citacoes=[REF], natureza="fato_grafo", origem="codigo")
                ],
                citations=[Citation(ref=REF, label="Documento", texto=self.texto)],
                confidence=0.9,
                agent_version="teste",
                route=["ferramenta"],
            )
        )


# Depois do nome em minúsculas, "faltam" é eco de nome próprio (o falso positivo aceito na
# #272) e sai também do resumo da pergunta.
_SEM_FALTAM, _COM_FALTAM = "Pergunta sobre informes", "Pergunta sobre informes, faltam"


@pytest.mark.parametrize(
    ("pergunta", "nome", "resumo"),
    [
        (
            "Quais informes da titular fulana fontes faltam para o financiamento?",
            "FULANA FONTES",
            _SEM_FALTAM,
        ),
        ("quais informes da titular custodia fontes faltam?", "Custódia Fontes", _SEM_FALTAM),
        ("titular: custodia fontes. Quais informes faltam?", "CUSTÓDIA FONTES", _COM_FALTAM),
        ("quais informes da sra. custódia fontes faltam?", "CUSTÓDIA FONTES", _SEM_FALTAM),
        ("quais informes da titular “custódia fontes” faltam?", "CUSTÓDIA FONTES", _SEM_FALTAM),
        ("Quais informes do titular Fulano Salas faltam?", "Fulano Salas", _COM_FALTAM),
        ("Quais informes de Beltrana Casas faltam?", "BELTRANA CASAS", _COM_FALTAM),
        ("Quais informes do titular Fulano de Salas faltam?", "Fulano de Salas", _COM_FALTAM),
        ("Quais informes da titular Beltrana das Casas faltam?", "Beltrana das Casas", _COM_FALTAM),
        ("Quais informes de Custódia das Fontes faltam?", "Custódia das Fontes", _COM_FALTAM),
        ("Quais informes do sr. Fulano do Banco faltam?", "Fulano do Banco", _COM_FALTAM),
        (
            "Quais informes do titular Fulano Casas e Salas faltam?",
            "FULANO CASAS E SALAS",
            _COM_FALTAM,
        ),
    ],
    ids=[
        "fulana-fontes",
        "custodia-fontes",
        "rotulo",
        "abreviacao",
        "aspas",
        "salas",
        "casas",
        "de-salas",
        "das-casas",
        "das-fontes",
        "do-banco",
        "e-salas",
    ],
)
def test_sobrenome_do_vocabulario_nao_sai_nem_no_termo_fiscal(
    postgres_isolado: Settings, pergunta: str, nome: str, resumo: str
) -> None:
    migrate.upgrade(postgres_isolado)
    app = create_app(
        postgres_isolado,
        answer_agent=_AgenteSobrenome(nome),
        chat_memory=NoMemory(),
        chat_audit=NoAudit(),
    )
    with TestClient(liberar_sessao(app)) as logado:
        conversa = logado.post("/v1/chat", json={"question": pergunta}).headers["x-conversation-id"]
        token = logado.post(f"/v1/conversas/{conversa}/compartilhar").json()["token"]
        publico = _publico(app, logado, token)

    gravado = postgres_sql(postgres_isolado, "SELECT snapshot::text FROM compartilhamentos")
    # Cada palavra do nome fica fora (sem acento e em qualquer caixa), também no termo fiscal:
    # numa conversa sobre Custódia Fontes, "fontes pagadoras" vira "[nome] pagadoras" (rodada
    # dirigida do #194, ADR 0013).
    proibidos = {_normal(p) for p in nome.split()} - set(_CONECTIVOS)
    for texto in (publico.text, str(gravado)):
        dobrado = _normal(texto)
        for proibido in proibidos:
            assert proibido not in dobrado, proibido
    # As palavras do nome viram [nome], e as seguidas juntam num token só (#183); o conectivo do
    # nome fica ("[nome] das [nome]").
    partes = " ".join(p if _normal(p) in _CONECTIVOS else "[nome]" for p in nome.split())
    partes = re.sub(r"\[nome\](?: \[nome\])+", "[nome]", partes)
    fontes = "[nome]" if "fontes" in _normal(nome) else "fontes"  # só se alguém se chama Fontes
    esperado = f"A titular {partes} não tem informe das {fontes} pagadoras do financiamento."
    mensagens = publico.json()["mensagens"]
    assert mensagens[1]["conteudo"] == esperado
    assert mensagens[1]["citacoes"][0]["texto"] == esperado
    assert mensagens[0]["conteudo"] == resumo  # sem o nome
    assert "custodia" not in publico.json()["titulo"].casefold()


def test_retrato_gravado_com_mascara_antiga_sai_mascarado_na_leitura(
    postgres_isolado: Settings, app: FastAPI, logado: TestClient
) -> None:
    """O retrato é congelado na criação: o link criado antes de uma correção de privacidade
    passa, na LEITURA, pela máscara vigente (decisão do Maestro, #194). O gravado não muda."""
    pergunta = "Quais informes da titular Ana D\u2019Ávila e da titular Custódia Fontes?"
    conversa = logado.post("/v1/chat", json={"question": pergunta}).headers["x-conversation-id"]
    token = logado.post(f"/v1/conversas/{conversa}/compartilhar").json()["token"]
    # Como uma máscara antiga gravaria: o nome em claro com apóstrofo curvo, entre crases e
    # numa sequência de palavras comuns com hífen.
    antigo = {
        "titulo": "Informes de D\u2019Ávila",
        "mensagens": [
            {"papel": "user", "conteudo": "Pergunta sobre informes", "resumida": True,
             "criada_em": "2026-12-22T13:00:00+00:00", "citacoes": []},
            {"papel": "assistant", "conteudo": "A titular `d\u2019ávila` e custódia-fontes.",
             "resumida": False, "criada_em": "2026-12-22T13:00:01+00:00",
             "citacoes": [{"ref": REF, "label": "Documento",
                           "texto": "Titular Custódia Fontes, TI-ACOES-CUSTODIA", "status": None}]},
        ],
    }  # fmt: skip
    gravado = json.dumps(antigo, ensure_ascii=False)
    postgres_sql(
        postgres_isolado,
        "UPDATE compartilhamentos SET snapshot = CAST(:s AS jsonb) WHERE token = :t",
        {"s": gravado, "t": token},
    )

    publico = _publico(app, logado, token)

    assert publico.status_code == 200
    corpo = publico.json()
    assert corpo["mensagens"][1]["citacoes"][0]["texto"].endswith("TI-ACOES-CUSTODIA")
    dobrado = _normal(publico.text.replace("TI-ACOES-CUSTODIA", ""))
    for parte in ("avila", "custodia", "fontes"):
        assert parte not in dobrado, parte
    # #193: o bloco com algo proibido vira texto plano mascarado (a crase do código sai).
    assert corpo["mensagens"][1]["conteudo"] == "A titular d\u2019[nome] e [nome]."
    (ainda,) = postgres_sql(postgres_isolado, "SELECT snapshot::text FROM compartilhamentos")
    assert json.loads(ainda[0]) == antigo  # o gravado não muda


class _AgenteDarf:
    """A pergunta do CT-004 termina em erro (fica fora do retrato); a do DARF é respondida."""

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        if "CT-004" in request.question:
            yield ErrorEvent(code="falha_de_teste", message="Falhou.")
            return
        yield DoneEvent(
            result=AnswerResult(
                answer="Falta o DARF de 2025.",
                claims=[
                    ClaimOut(texto="ok", citacoes=[REF], natureza="fato_grafo", origem="codigo")
                ],
                citations=[Citation(ref=REF, label="Documento", texto="DARF de 2025")],
                confidence=0.9,
                agent_version="teste",
                route=["ferramenta"],
            )
        )


def test_leitura_nao_traz_ao_titulo_turno_fora_do_retrato(postgres_isolado: Settings) -> None:
    """Achado do Lince em d272c62: a leitura regenerava o título com a primeira pergunta
    privada, de um turno em erro. O título gravado sai como está; a pergunta fora do retrato
    serve só de fonte de ecos, também depois de novos turnos."""
    migrate.upgrade(postgres_isolado)
    app = create_app(
        postgres_isolado, answer_agent=_AgenteDarf(), chat_memory=NoMemory(), chat_audit=NoAudit()
    )
    with TestClient(liberar_sessao(app)) as logado:
        primeira = logado.post("/v1/chat", json={"question": "Quais os documentos do CT-004?"})
        conversa = primeira.headers["x-conversation-id"]
        logado.post(
            "/v1/chat", json={"question": "O que falta de DARF?", "conversation_id": conversa}
        )
        logado.patch(f"/v1/conversas/{conversa}", json={"titulo": "Falta DARF"})
        token = logado.post(f"/v1/conversas/{conversa}/compartilhar").json()["token"]
        (gravado,) = postgres_sql(postgres_isolado, "SELECT snapshot::text FROM compartilhamentos")
        logo = _publico(app, logado, token)
        logado.post("/v1/chat", json={"question": "E o CT-004 agora?", "conversation_id": conversa})
        depois = _publico(app, logado, token)

    retrato = json.loads(gravado[0])
    assert "CT-004" not in gravado[0]
    for publico in (logo, depois):
        assert publico.status_code == 200
        assert publico.json()["titulo"] == retrato["titulo"]
        assert "CT-004" not in publico.text
        assert len(publico.json()["mensagens"]) == len(retrato["mensagens"])


# ------------ número e pseudônimo por bloco visível (#193), pela API e pelo Postgres

FIXTURES_CPF = json.loads(
    Path("data/seed/privacidade/retrato_publico_casos.json").read_text(encoding="utf-8")
)
# O grupo "nome" depende das perguntas da conversa (#272): fica em test_blindagem, pelo retrato
# montado com elas.
ADVERSARIOS = [c for c in FIXTURES_CPF["casos"] if c["esconde"] and c["grupo"] != "nome"]
# As reproduções do Lince na rodada 2 do #210 (URL codificada escrita como texto e o número
# escrito da lista), no mesmo formato das fixtures.
_URL_CODIFICADA = "https://example.com/529%2E982%2E247%2D25"
ADVERSARIOS += [
    {"id": "url_codificada_como_texto", "markdown": f"Consulte {_URL_CODIFICADA}",
     "esconde": ["52998224725"]},
    {"id": "url_codificada_em_celula",
     "markdown": f"| Fonte | Endereço |\n|---|---|\n| Banco | {_URL_CODIFICADA} |",
     "esconde": ["52998224725"]},
    {"id": "url_com_pseudonimo_codificado",
     "markdown": "Consulte https://example.com/?id=cpf%3A" + "7b3e" * 16,
     "esconde": ["7b3e7b3e7b3e7b3e"]},
    {"id": "numero_escrito_da_lista", "markdown": "1. item correto\n529. 98224725",
     "esconde": ["52998224725"]},
]  # fmt: skip


class _AgenteMarkdown:
    """Responde com cada caso adversário das fixtures comuns (#186) num bloco próprio, e o
    mesmo texto em cada citação."""

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        yield DoneEvent(
            result=AnswerResult(
                answer="\n\n".join(c["markdown"] for c in ADVERSARIOS),
                claims=[
                    ClaimOut(texto="ok", citacoes=[REF], natureza="fato_grafo", origem="codigo")
                ],
                citations=[
                    Citation(ref=REF, label="Documento", texto=c["markdown"]) for c in ADVERSARIOS
                ],
                confidence=0.9,
                agent_version="teste",
                route=["ferramenta"],
            )
        )


def _junto(texto: str) -> str:
    return re.sub(r"[^0-9a-z:]", "", unicodedata.normalize("NFKC", texto).lower())


def _textos(valor: Any) -> list[str]:
    if isinstance(valor, str):
        return [valor]
    if isinstance(valor, dict):
        return [t for v in valor.values() for t in _textos(v)]
    if isinstance(valor, list):
        return [t for v in valor for t in _textos(v)]
    return []


def _sem_o_que_as_fixtures_escondem(retrato: Any) -> None:
    """Varre TODO texto do retrato. O markdown da resposta também com entidade decodificada e
    sem percent, em camadas (quem lê o JSON pode decodificar); os campos de texto plano como
    aparecem (o web os mostra como vieram, e a entidade escrita é zona, decisão do Maestro)."""
    markdown = {m["conteudo"] for m in retrato["mensagens"] if m["papel"] == "assistant"}
    for texto in _textos(retrato):
        decodificado = unquote(unquote(html.unescape(texto)))
        formas = (texto, html.unescape(texto), unquote(texto), decodificado)
        formas = formas if texto in markdown else (texto,)
        for forma in formas:
            for caso in ADVERSARIOS:
                for escondido in caso["esconde"]:
                    assert _junto(escondido) not in _junto(forma), (caso["id"], texto[:80])


def test_numero_e_pseudonimo_nao_saem_no_link_novo_nem_no_gravado_antigo(
    postgres_isolado: Settings,
) -> None:
    migrate.upgrade(postgres_isolado)
    app = create_app(
        postgres_isolado,
        answer_agent=_AgenteMarkdown(),
        chat_memory=NoMemory(),
        chat_audit=NoAudit(),
    )
    with TestClient(liberar_sessao(app)) as logado:
        conversa = logado.post("/v1/chat", json={"question": "Quais documentos faltam?"}).headers[
            "x-conversation-id"
        ]
        token = logado.post(f"/v1/conversas/{conversa}/compartilhar").json()["token"]
        novo = _publico(app, logado, token)
        (gravado,) = postgres_sql(postgres_isolado, "SELECT snapshot::text FROM compartilhamentos")
        # Como um retrato gravado antes da #193: os casos crus em todos os campos.
        crus = [c["markdown"] for c in ADVERSARIOS]
        antigo = {
            "titulo": crus[0],
            "mensagens": [
                {"papel": "user", "conteudo": crus[1], "resumida": True,
                 "criada_em": "2026-12-22T13:00:00+00:00", "citacoes": []},
                {"papel": "assistant", "conteudo": "\n\n".join(crus), "resumida": False,
                 "criada_em": "2026-12-22T13:00:01+00:00",
                 "citacoes": [{"ref": f"Documento:{c}", "label": "Documento", "texto": c,
                               "status": None} for c in crus[:5]]},
            ],
        }  # fmt: skip
        postgres_sql(
            postgres_isolado,
            "UPDATE compartilhamentos SET snapshot = CAST(:s AS jsonb) WHERE token = :t",
            {"s": json.dumps(antigo, ensure_ascii=False), "t": token},
        )
        lido = _publico(app, logado, token)

    assert novo.status_code == lido.status_code == 200
    _sem_o_que_as_fixtures_escondem(novo.json())
    _sem_o_que_as_fixtures_escondem(json.loads(gravado[0]))
    _sem_o_que_as_fixtures_escondem(lido.json())
    assert "[CPF]" in lido.json()["mensagens"][1]["conteudo"]
    assert "[CNPJ]" in lido.json()["mensagens"][1]["conteudo"]


# ------------ rodada dirigida do #210 (Lince em d8f3ed3): o JSON exato nos dois GETs

_PSEUDO_7B3E = "7b3e" * 16
EXEMPLOS_DA_DIRIGIDA = [
    ("Registro 529%C2%A0982%C2%A0247%C2%A025 no informe.", "Registro [CPF] no informe."),
    ("Registro 529%E2%80%8B982%E2%80%8B247%E2%80%8B25 no informe.", "Registro [CPF] no informe."),
    ("Consulte https://example.com/529%C2%A0982%C2%A0247%C2%A025 no recibo.",
     "Consulte [link] no recibo."),
    ("Consulte https://example.com/529%E2%80%8B982%E2%80%8B247%E2%80%8B25 no recibo.",
     "Consulte [link] no recibo."),
    (f"Titular c%E2%80%8Bpf:{_PSEUDO_7B3E} consta.", "Titular [CPF] consta."),
    ("Registro 529%2E982%2E247%2525 no informe.", "Registro [CPF] no informe."),
    ("Registro 529%25252E982%25252E247%25252D25 no informe.", "Registro [CPF] no informe."),
    ("Registro 529.982.247%25 no informe.", "Registro [CPF] no informe."),
    ("Consulte https://example.com/529%20982%20247%2025 no recibo.", "Consulte [link] no recibo."),
]  # fmt: skip


class _AgenteDosExemplos:
    """Responde à pergunta "Exemplo N?" com o N-ésimo exemplo, também no texto da citação."""

    async def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]:
        numero = int(re.sub(r"\D", "", request.question))
        texto = EXEMPLOS_DA_DIRIGIDA[numero][0]
        yield DoneEvent(
            result=AnswerResult(
                answer=texto,
                claims=[
                    ClaimOut(texto="ok", citacoes=[REF], natureza="fato_grafo", origem="codigo")
                ],
                citations=[Citation(ref=REF, label="Documento", texto=texto)],
                confidence=0.9,
                agent_version="teste",
                route=["ferramenta"],
            )
        )


def test_exemplos_da_rodada_dirigida_saem_exatos_no_get_novo_e_no_legado(
    postgres_isolado: Settings,
) -> None:
    from tests.unit.test_oraculo_do_retrato import _revela, _textos

    migrate.upgrade(postgres_isolado)
    app = create_app(
        postgres_isolado,
        answer_agent=_AgenteDosExemplos(),
        chat_memory=NoMemory(),
        chat_audit=NoAudit(),
    )
    with TestClient(liberar_sessao(app)) as logado:
        for numero, (markdown, esperado) in enumerate(EXEMPLOS_DA_DIRIGIDA):
            conversa = logado.post("/v1/chat", json={"question": f"Exemplo {numero}?"}).headers[
                "x-conversation-id"
            ]
            token = logado.post(f"/v1/conversas/{conversa}/compartilhar").json()["token"]
            novo = _publico(app, logado, token)
            legado_gravado = {
                "titulo": markdown,
                "mensagens": [
                    {"papel": "user", "conteudo": markdown, "resumida": True,
                     "criada_em": "2026-12-24T13:00:00+00:00", "citacoes": []},
                    {"papel": "assistant", "conteudo": markdown, "resumida": False,
                     "criada_em": "2026-12-24T13:00:01+00:00",
                     "citacoes": [{"ref": REF, "label": "Documento", "texto": markdown,
                                   "status": None}]},
                ],
            }  # fmt: skip
            postgres_sql(
                postgres_isolado,
                "UPDATE compartilhamentos SET snapshot = CAST(:s AS jsonb) WHERE token = :t",
                {"s": json.dumps(legado_gravado, ensure_ascii=False), "t": token},
            )
            legado = _publico(app, logado, token)

            for publico in (novo, legado):
                assert publico.status_code == 200
                corpo = publico.json()
                assert corpo["mensagens"][1]["conteudo"] == esperado, (markdown, corpo)
                # Todo o conteúdo do JSON; as datas são do servidor (o ISO tem 12+ algarismos).
                conteudo = {k: v for k, v in corpo.items() if k != "compartilhado_em"}
                conteudo["mensagens"] = [
                    {k: v for k, v in m.items() if k != "criada_em"} for m in corpo["mensagens"]
                ]
                for texto in _textos(conteudo):
                    assert not _revela(texto), (markdown, texto)
