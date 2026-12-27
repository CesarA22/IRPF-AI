"""Política de texto do link público (#59): nada de dado pessoal no snapshot."""

import itertools
import json
import re
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from irpf_ai.agents.answer.routes.vetorial import Texto
from irpf_ai.agents.interno import OMITIDO
from irpf_ai.api.publico import (
    PERGUNTA_OMITIDA,
    _listas,
    _normal,
    retrato_vigente,
    snapshot_publico,
    titulo_publico,
)

AGORA = datetime(2026, 12, 22, 13, 0, tzinfo=UTC)
ID_A, ID_B = "a1" * 32, "b2" * 32  # id_pseudonimo (HMAC de 64 hex) de duas pessoas
NOME, EMAIL, FONE = "Mariana Lopes", "mariana@exemplo.invalid", "(11) 98765-4321"


@pytest.fixture(autouse=True)
def _leitura_nao_muda_o_retrato_vigente(monkeypatch: pytest.MonkeyPatch) -> None:
    """Em TODO teste deste arquivo, o retrato montado agora passa pela máscara da leitura
    (#194) sem mudar: o link novo sai igual ao gravado."""
    montar = snapshot_publico

    def conferido(titulo: str, linhas: list[dict[str, Any]]) -> dict[str, Any]:
        retrato = montar(titulo, linhas)
        perguntas = [linha["conteudo"] for linha in linhas if linha["papel"] == "user"]
        assert retrato_vigente(retrato, perguntas, _no_grafo(linhas)) == retrato
        return retrato

    monkeypatch.setitem(globals(), "snapshot_publico", conferido)


def _no_grafo(linhas: list[dict[str, Any]]) -> list[Texto]:
    """Os dispositivos que as respostas citam, como o grafo os daria: sem mudança (#267)."""
    resultados = [linha["resultado"] or {} for linha in linhas]
    return [
        Texto(ref=ref, ref_fonte=fonte, referencia="", citacao=claim["texto"], status="aprovado",
              natureza="orientacao_receita", original=painel[ref], score=1.0)
        for r in resultados
        for painel in [{c["ref"]: c.get("texto") or "" for c in r.get("citations", [])}]
        for claim in r.get("claims", [])
        for ref, fonte in itertools.pairwise(claim["citacoes"])
        if ref.startswith("Dispositivo:rfb:")
    ]  # fmt: skip


def _user(texto: str) -> dict[str, Any]:
    return {"papel": "user", "conteudo": texto, "criada_em": AGORA, "resultado": None}


def _gravada(resultado: dict[str, Any]) -> dict[str, Any]:
    """A resposta com o resultado inteiro, como a conversa a guarda."""
    return {**_assistant(resultado["answer"]), "resultado": resultado}


def _assistant(texto: str, citacoes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    resultado = {"citations": citacoes or []}
    return {"papel": "assistant", "conteudo": texto, "criada_em": AGORA, "resultado": resultado}


def _snapshot() -> dict[str, Any]:
    return snapshot_publico(
        f"IR da {NOME}",
        [
            _user(f"Quais ativos no exterior a {NOME} <cpf:{ID_A}> tem em 2025? {EMAIL} {FONE}"),
            _assistant(
                f"Mariana tem 1 conta no exterior (PessoaFisica:{ID_A}); "
                f"contato {EMAIL}, fone 11 98765 4321, CNPJ 11.222.333/0001-81. Id {ID_A}.",
                [
                    {"ref": f"PessoaFisica:{ID_A}", "label": "PessoaFisica", "texto": f"Lopes, <cpf:{ID_A}>"},
                    {"ref": f"<cpf:{ID_A}>", "label": "PessoaFisica", "texto": None},
                    {"ref": f"PessoaFisica:{ID_B}", "label": "PessoaFisica", "texto": None},
                    {"ref": "TipoItem:06-01", "label": "TipoItem", "texto": "Conta no exterior", "status": "aprovado"},
                    {"ref": "Documento:" + "c3" * 32, "label": "Documento", "texto": None},
                ],
            ),
            _user("Oi Joaquim, tudo certo?"),
        ],
    )  # fmt: skip


def test_nada_pessoal_em_todo_o_json() -> None:
    texto = json.dumps(_snapshot(), ensure_ascii=False)

    for proibido in ("Mariana", "Lopes", "Joaquim", "mariana@", "98765", "11.222.333", ID_A, ID_B):
        assert proibido not in texto, proibido
    assert "<cpf:" not in texto


def test_pergunta_sai_so_com_termos_de_assunto_ou_omitida() -> None:
    perguntas = [m for m in _snapshot()["mensagens"] if m["papel"] == "user"]

    assert perguntas[0]["conteudo"] == "Pergunta sobre ativos, exterior, 2025"
    assert perguntas[0]["resumida"] is True
    assert perguntas[1]["conteudo"] == PERGUNTA_OMITIDA
    assert all(m["citacoes"] == [] for m in perguntas)


def test_resposta_sem_contato_documento_nem_eco_de_nome() -> None:
    resposta = _snapshot()["mensagens"][1]

    assert resposta["resumida"] is False
    # #193 (decisão do Maestro): o número é uma UNIDADE de 11+ algarismos; o telefone com DDD
    # sem parênteses tem 11 e vira [CPF] (aceito); o CNPJ vira [CNPJ].
    assert resposta["conteudo"] == (
        "[nome] tem 1 conta no exterior ([pessoa-1]); contato [e-mail], fone [CPF], "
        "CNPJ [CNPJ]. Id [pessoa-1]."
    )


def test_refs_pessoais_viram_apelidos_e_as_comuns_ficam() -> None:
    citacoes = _snapshot()["mensagens"][1]["citacoes"]

    assert [c["ref"] for c in citacoes] == [
        "PessoaFisica:pessoa-1",
        "PessoaFisica:pessoa-1",  # o mesmo id, como <cpf:...>: a mesma pessoa
        "PessoaFisica:pessoa-2",  # outra pessoa continua distinta
        "TipoItem:06-01",
        "Documento:" + "c3" * 32,
    ]
    assert citacoes[0]["texto"] == "[nome], [CPF]"
    assert citacoes[3]["texto"] == "Conta no exterior"


PERGUNTA_375 = "Dispositivo:rfb:perguntao-2026:q375"
DA_RECEITA = "Manual da Receita Federal, pergunta 375: “Sim, é dedutível.”"


@pytest.mark.parametrize(
    ("ref", "natureza", "resumo", "esperado"),
    [
        ("Dispositivo:cp:treinamento-dirpf-2026:s07", "norma", "", f"- {DA_RECEITA}\n- {OMITIDO}"),
        # A chave da interpretação pode ter o prefixo da norma interpretada.
        ("Interpretacao:rfb:perguntao-2026:q375:nota", "interpretacao_escritorio", "",
         f"- {DA_RECEITA}\n- {OMITIDO}"),
        # Um resumo que nenhuma afirmação traz: não dá para saber de quem é.
        ("Dispositivo:cp:treinamento-dirpf-2026:s07", "norma",
         "**Resumo:** Aplique o procedimento reservado.\n\n", OMITIDO),
    ],
)  # fmt: skip
def test_texto_do_escritorio_nao_sai_no_link_publico(
    ref: str, natureza: str, resumo: str, esperado: str
) -> None:
    """O manual interno e as interpretações são confidenciais: o chat privado os mostra, e o
    link público diz só que havia uma orientação interna (#200)."""
    interno = "Manual interno (Treinamento), “Título reservado”: “Procedimento reservado.”"
    resposta = _assistant(
        f"{resumo}- {DA_RECEITA}\n- {interno}",
        [
            {"ref": PERGUNTA_375, "label": "Dispositivo", "texto": "Sim, é dedutível.", "status": "aprovado"},
            {"ref": ref, "label": ref.split(":")[0], "texto": "Procedimento reservado.", "status": "aprovado"},
        ],
    )  # fmt: skip
    resposta["resultado"]["claims"] = [
        {"texto": DA_RECEITA, "citacoes": [PERGUNTA_375], "natureza": "norma", "origem": "codigo"},
        {"texto": interno, "citacoes": [ref], "natureza": natureza, "origem": "codigo"},
    ]

    retrato = snapshot_publico("Marca-passo", [_user("Posso deduzir marca-passo?"), resposta])

    assert "reservado" not in json.dumps(retrato, ensure_ascii=False)
    mensagem = retrato["mensagens"][1]
    assert mensagem["conteudo"] == esperado
    assert [c["texto"] for c in mensagem["citacoes"]] == ["Sim, é dedutível.", None]
    assert mensagem["citacoes"][1]["ref"] == ref


def test_palavra_comum_com_maiuscula_nao_vira_nome() -> None:
    snapshot = snapshot_publico(
        "Ativos no exterior",
        [_user("Quais ativos existem?"), _assistant("Quais são: conta e imóvel.")],
    )

    assert snapshot["mensagens"][1]["conteudo"] == "Quais são: conta e imóvel."


def test_titulo_manual_so_sai_se_for_seguro() -> None:
    assert titulo_publico("Ativos no exterior 2025", "x") == "Ativos no exterior 2025"
    assert titulo_publico(f"IR da {NOME}", "Quais ativos no exterior?") == "Ativos exterior"
    assert titulo_publico(f"IR da {NOME}", None) == "Nova conversa"


def test_eco_de_nome_em_qualquer_caixa_e_sem_acento() -> None:
    """Rodada 2 do #99: o nome digitado em minúsculas, ou devolvido em maiúsculas."""
    for pergunta, resposta in [
        (
            "Quais informes de Fulana Fictícia faltam?",
            "O informe de FULANA FICTÍCIA foi encontrado.",
        ),
        (
            "quais informes de fulana ficticia faltam?",
            "O informe de fulana fictícia foi encontrado.",
        ),
    ]:
        snapshot = snapshot_publico(
            "Informes",
            [
                _user(pergunta),
                _assistant(
                    resposta, [{"ref": "Documento:x", "label": "Documento", "texto": resposta}]
                ),
            ],
        )
        assistente = snapshot["mensagens"][1]
        assert assistente["conteudo"] == "O informe de [nome] foi encontrado."
        assert assistente["citacoes"][0]["texto"] == "O informe de [nome] foi encontrado."
        assert "fulana" not in json.dumps(snapshot, ensure_ascii=False).casefold()


def test_telefones_com_e_sem_ddd_saem_e_anos_e_valores_ficam() -> None:
    texto = (
        "Central: (00) 90000 - 0000. Atendimento: 90000-0000. Celular 98765 4321. "
        "Anos 2024-2025 e 2024 2025, R$ 1.234.567,89, CEP 01310-100, conta 12345-6. "
        "SAC 0800 000 0000."
    )
    snapshot = snapshot_publico(
        "Telefones",
        [
            _user("telefones?"),
            _assistant(texto, [{"ref": "Documento:x", "label": "Documento", "texto": texto}]),
        ],
    )

    # #193 (decisão do Maestro): entre algarismos, até 3 caracteres que não sejam letra nem
    # vírgula ligam; "(00) 90000 - 0000" tem 11 do primeiro ao último e vira [CPF] (o "(" de
    # antes do primeiro algarismo fica).
    esperado = (
        "Central: ([CPF]. Atendimento: [telefone]. Celular [telefone]. "
        "Anos 2024-2025 e 2024 2025, R$ 1.234.567,89, CEP 01310-100, conta 12345-6. "
        "SAC [CPF]."  # 11 algarismos ligados por espaço (#193): vira [CPF], aceito
    )
    assert snapshot["mensagens"][1]["conteudo"] == esperado
    assert snapshot["mensagens"][1]["citacoes"][0]["texto"] == esperado


def test_label_acompanha_a_ref_apelidada() -> None:
    snapshot = snapshot_publico(
        "x", [_assistant("ok", [{"ref": f"Documento:<cpf:{ID_A}>", "label": "Documento"}])]
    )

    assert snapshot["mensagens"][0]["citacoes"][0] | {"texto": None} == {
        "ref": "PessoaFisica:pessoa-1",
        "label": "PessoaFisica",
        "texto": None,
        "status": None,
    }


# Os 7 falsos positivos da revisão do #99 (#107): termos do domínio e palavras comuns que a
# pergunta trouxe e a resposta repetiu.
FALSOS_POSITIVOS = [
    ("Quais tipos de ativo existem e quais contribuintes os usam?", "Os contribuintes que usam"),
    ("O mais complexo por operações entre familiares", "Operações entre familiares"),
    ("Que documentos preciso para financiamento?", "Financiamento: contrato de financiamento"),
    ("Quais documentos são exigidos para empréstimo concedido?", "Empréstimo concedido: mútuo"),
    ("O que fundamenta a V4?", "Fundamenta a V4 o dispositivo"),
    ("os 2 contribuintes mais complexos com pelo menos 2 imóveis", "Ordenados pelo número"),
    ("Quais documentos são exigidos para barco?", "Não há tipo para barco"),
]


@pytest.mark.parametrize(("pergunta", "resposta"), FALSOS_POSITIVOS)
def test_termo_do_dominio_ou_palavra_comum_nao_vira_nome(pergunta: str, resposta: str) -> None:
    citacao = {"ref": "TipoItem:x", "label": "TipoItem", "texto": resposta}
    snapshot = snapshot_publico("Conversa", [_user(pergunta), _assistant(resposta, [citacao])])

    assistente = snapshot["mensagens"][1]
    assert assistente["conteudo"] == resposta
    assert assistente["citacoes"][0]["texto"] == resposta


def _nomes_sinteticos() -> list[str]:
    """Os nomes das pessoas dos dossiês sintéticos, sem o marcador "(sintético/a)"."""
    spec = yaml.safe_load(Path("data/seed/sinteticos/dossies.yaml").read_text(encoding="utf-8"))
    return [re.sub(r"\s*\(sint[ée]tic[oa]\)", "", n) for n in spec["pessoas"].values()]


def _so_nome_de_pessoa_saiu(antes: str, depois: str, nomes: list[str]) -> None:
    """Nenhum [nome] em palavra minúscula (termo fiscal ou uso comum): o que saiu tem inicial
    maiúscula (nome de pessoa ou, na dúvida, de empresa). E nenhum nome sintético em claro."""
    restantes = set(re.findall(r"[^\W\d_][\w'-]*", depois.replace("[nome]", " ")))
    sairam = set(re.findall(r"[^\W\d_][\w'-]*", antes)) - restantes
    assert all(p[:1].isupper() for p in sairam), {p for p in sairam if not p[:1].isupper()}
    for nome in nomes:
        assert nome not in depois, nome


def _gravadas(*, citam_a_receita: bool) -> dict[str, Any]:
    """As respostas de evals/respostas/demo.json: as que são a citação literal de um texto da
    Receita (rota vetorial, #200) ou todas as outras."""
    gravadas = json.loads(Path("evals/respostas/demo.json").read_text(encoding="utf-8"))
    return {
        pergunta: r
        for pergunta, r in gravadas["respostas"].items()
        if (r["route"] == ["vetorial"] and not r["abstained"]) == citam_a_receita
    }


def test_respostas_gravadas_dos_evals_so_mascaram_nome_de_pessoa() -> None:
    """Nas 45 respostas que não são citação literal: nenhum termo fiscal minúsculo vira [nome]
    (critério do Maestro na rodada 5) e nenhum nome dos titulares sintéticos fica em claro."""
    respostas = _gravadas(citam_a_receita=False)
    assert len(respostas) == 45
    _confere_uma_a_uma(respostas)


def test_citacoes_da_receita_gravadas_saem_no_link_como_na_conversa() -> None:
    """A citação literal e o texto dela no painel de fontes (#267). Numa das 6 respostas há também
    dois itens do escritório, gravados já sem o texto."""
    respostas = _gravadas(citam_a_receita=True)
    assert len(respostas) == 6
    for pergunta, resultado in respostas.items():
        mensagem = snapshot_publico("Conversa", [_user(pergunta), _gravada(resultado)])[
            "mensagens"
        ][1]
        assert mensagem["conteudo"] == resultado["answer"], pergunta
        textos = [c.get("texto") for c in resultado["citations"]]
        assert [c["texto"] for c in mensagem["citacoes"]] == textos, pergunta


def _confere_uma_a_uma(respostas: dict[str, Any]) -> None:
    nomes = _nomes_sinteticos()
    for pergunta, resultado in respostas.items():
        linhas = [_user(pergunta), _assistant(resultado["answer"], resultado["citations"])]
        mensagem = snapshot_publico("Conversa", linhas)["mensagens"][1]
        _so_nome_de_pessoa_saiu(resultado["answer"], mensagem["conteudo"], nomes)
        for original, publica in zip(resultado["citations"], mensagem["citacoes"], strict=True):
            _so_nome_de_pessoa_saiu(original.get("texto") or "", publica["texto"] or "", nomes)


def test_ano_calendario_da_pergunta_nao_vira_nome_na_conversa() -> None:
    """Golden base-v14-sem-fundamento-em-2025 (#16): "ano-calendário", com hífen, era palavra
    desconhecida e mascarava o termo nas outras respostas da conversa."""
    pergunta = "O que fundamenta a V14 no ano-calendário de 2025?"
    resposta = "O ano-calendário do documento corresponde ao exercício."

    snapshot = snapshot_publico("Conversa", [_user(pergunta), _assistant(resposta)])

    assert snapshot["mensagens"][1]["conteudo"] == resposta


def test_nome_continua_mascarado_ao_lado_de_termos_do_dominio() -> None:
    pergunta = "Quais documentos são exigidos para o empréstimo concedido a Fulana Fictícia?"
    resposta = "Fulana Fictícia tem empréstimo concedido; FULANA usa barco e financiamento."

    snapshot = snapshot_publico("Conversa", [_user(pergunta), _assistant(resposta)])

    assert snapshot["mensagens"][1]["conteudo"] == (
        "[nome] tem empréstimo concedido; [nome] usa barco e financiamento."
    )


# Rodada 1 do Coruja no #125: sobrenome que também é termo do domínio ("Fontes") e nome todo
# do vocabulário ("Custódia Fontes"). Saem como nome; o uso fiscal ("fontes pagadoras") fica.
SOBRENOMES_DO_DOMINIO = [
    ("Quais informes da titular fulana fontes faltam para o financiamento?", "Fulana Fontes"),
    ("quais informes da titular custódia fontes faltam?", "CUSTÓDIA FONTES"),
    ("quais informes da titular custodia fontes faltam?", "Custódia Fontes"),
    ("Quais informes de Custódia Fontes faltam?", "custodia fontes"),
]


@pytest.mark.parametrize(("pergunta", "nome"), SOBRENOMES_DO_DOMINIO)
def test_nome_composto_do_vocabulario_sai_inclusive_no_termo_fiscal(
    pergunta: str, nome: str
) -> None:
    """Rodada dirigida do #194: a parte de nome ecoada sai mesmo sendo palavra comum, também no
    termo fiscal ("fontes pagadoras" numa conversa sobre Custódia Fontes)."""
    resposta = f"A titular {nome} não tem informe das fontes pagadoras do financiamento."
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}

    snapshot = snapshot_publico("Conversa", [_user(pergunta), _assistant(resposta, [citacao])])

    esperado = "A titular [nome] não tem informe das [nome] pagadoras do financiamento."
    assistente = snapshot["mensagens"][1]
    assert assistente["conteudo"] == esperado
    assert assistente["citacoes"][0]["texto"] == esperado


def test_sobrenome_sozinho_depois_da_pista_de_pessoa_sai() -> None:
    snapshot = snapshot_publico(
        "Conversa",
        [_user("Quais informes da titular Fontes faltam?"), _assistant("A titular FONTES tem 2 fontes pagadoras.")],
    )  # fmt: skip

    assert snapshot["mensagens"][1]["conteudo"] == "A titular [nome] tem 2 [nome] pagadoras."


def test_verbo_da_pergunta_de_um_turno_nao_vira_nome_em_outro() -> None:
    """Os ecos valem para a conversa inteira: "Preencha" de um turno, na citação de outro."""
    snapshot = snapshot_publico(
        "Conversa",
        [
            _user("Preencha a declaração do CT-002"),
            _assistant("Preencha a seção 11.", [{"ref": "a", "label": "Secao", "texto": "Preencha a seção 11."}]),
            _user("O que fundamenta a V4?"),
            _assistant("Fundamenta a V4 o dispositivo.", [{"ref": "b", "label": "Verificacao", "texto": "Preencha conforme a V4."}]),
        ],
    )  # fmt: skip

    assert "[nome]" not in json.dumps(snapshot, ensure_ascii=False)


COM_PALAVRA_COMUM = "Qual era o limite de dedução com educação em 2019?"


def test_respostas_gravadas_juntas_numa_conversa_so_mascaram_nome_de_pessoa() -> None:
    respostas = _gravadas(citam_a_receita=False)
    del respostas[COM_PALAVRA_COMUM]
    _confere_juntas(respostas)


def test_palavra_comum_de_uma_pergunta_nao_apaga_termo_das_outras_respostas() -> None:
    """O "limite" da pergunta sobre 2019 apaga "limite" em duas respostas da mesma conversa."""
    _confere_juntas(_gravadas(citam_a_receita=False))


def _confere_juntas(respostas: dict[str, Any]) -> None:
    """As respostas numa conversa só, com as perguntas de orientação no começo."""
    linhas = [_user(pergunta) for pergunta in _gravadas(citam_a_receita=True)]
    for pergunta, resultado in respostas.items():
        linhas += [_user(pergunta), _assistant(resultado["answer"], resultado["citations"])]
    nomes = _nomes_sinteticos()

    mensagens = snapshot_publico("Conversa", linhas)["mensagens"]
    for original, publica in zip(linhas, mensagens, strict=True):
        if original["papel"] == "assistant":
            _so_nome_de_pessoa_saiu(original["conteudo"], publica["conteudo"], nomes)


def test_termo_do_lexico_que_e_parte_de_nome_sai_do_resumo_e_do_titulo() -> None:
    """ "custódia" está no léxico de assunto, mas aqui é o nome da titular."""
    pergunta = "quais informes da titular custodia fontes faltam?"
    snapshot = snapshot_publico(
        "Informes custódia", [_user(pergunta), _assistant("A titular Custódia Fontes.")]
    )

    texto = json.dumps(snapshot, ensure_ascii=False).casefold()
    assert "custodia" not in texto
    assert "custódia" not in texto
    # "faltam", em minúsculas depois do nome em minúsculas, é eco de nome próprio (o falso
    # positivo aceito na #272), e o eco de nome próprio também sai do título e do resumo.
    assert snapshot["titulo"] == "Informes"
    assert snapshot["mensagens"][0]["conteudo"] == "Pergunta sobre informes"


# Rodada 2 do Coruja no #125: rótulo, abreviação ou aspas entre a pista e o nome.
PISTA_COM_PONTUACAO = [
    "titular: custodia fontes. Quais informes faltam?",
    "quais informes da sra. custódia fontes faltam?",
    "quais informes da titular “custódia fontes” faltam?",
    "titular - custódia fontes, quais informes faltam?",
]


@pytest.mark.parametrize("pergunta", PISTA_COM_PONTUACAO)
def test_pista_de_pessoa_com_rotulo_abreviacao_ou_aspas(pergunta: str) -> None:
    resposta = "A titular CUSTÓDIA FONTES não tem informe das fontes pagadoras."
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}

    snapshot = snapshot_publico(
        "Informes custódia", [_user(pergunta), _assistant(resposta, [citacao])]
    )

    esperado = "A titular [nome] não tem informe das [nome] pagadoras."
    assistente = snapshot["mensagens"][1]
    assert assistente["conteudo"] == esperado
    assert assistente["citacoes"][0]["texto"] == esperado
    texto = json.dumps(snapshot, ensure_ascii=False).casefold()
    assert "custodia" not in texto
    assert "custódia" not in texto


def test_ponto_final_depois_da_pista_nao_liga_a_proxima_frase() -> None:
    snapshot = snapshot_publico(
        "Conversa",
        [_user("Sou a titular. Fontes pagadoras faltam?"), _assistant("Fontes pagadoras: 2.")],
    )

    assert snapshot["mensagens"][1]["conteudo"] == "Fontes pagadoras: 2."


def test_expressao_fiscal_exata_fica_em_qualquer_caixa() -> None:
    """Rodada 5 do #125 (decisão do Maestro): a expressão fiscal de várias palavras, inteira,
    fica em qualquer caixa ("Fontes Pagadoras"); a palavra solta segue as regras de nome."""
    minusculas = snapshot_publico(
        "Conversa",
        [_user("Quais documentos são exigidos para empréstimo concedido?"),
         _assistant("O empréstimo concedido precisa de contrato; das fontes pagadoras, informe.")],
    )  # fmt: skip
    titulo = snapshot_publico(
        "Conversa",
        [_user("Quais informes de Fontes Pagadoras faltam?"), _assistant("Fontes Pagadoras: 2")],
    )

    assert minusculas["mensagens"][1]["conteudo"] == (
        "O empréstimo concedido precisa de contrato; das fontes pagadoras, informe."
    )
    assert titulo["mensagens"][1]["conteudo"] == "Fontes Pagadoras: 2"


def test_maiuscula_fora_de_expressao_fiscal_continua_nome() -> None:
    snapshot = snapshot_publico(
        "Conversa",
        [_user("Quais informes de Custódia Fontes faltam?"), _assistant("Custódia Fontes: 2 fontes pagadoras.")],
    )  # fmt: skip

    assert snapshot["mensagens"][1]["conteudo"] == "[nome]: 2 [nome] pagadoras."


# Achado do Farol no #125: sobrenome que é substantivo comum ("Salas", "Casas", "Seguro").
SOBRENOMES_COMUNS = [
    ("Quais informes do titular Fulano Salas faltam?", "O titular Fulano Salas tem 2 informes.",
     "O titular [nome] tem 2 informes."),
    ("Quais informes da titular Beltrana Casas faltam?", "A titular Beltrana Casas tem 2 informes.",
     "A titular [nome] tem 2 informes."),
    ("Quais informes do sr. Seguro faltam?", "O sr. Seguro tem 2 informes.",
     "O sr. [nome] tem 2 informes."),
    ("Quais informes de Beltrana Salas faltam?", "Beltrana Salas tem 2 informes.",
     "[nome] tem 2 informes."),
]  # fmt: skip


@pytest.mark.parametrize(("pergunta", "resposta", "esperado"), SOBRENOMES_COMUNS)
def test_sobrenome_que_e_substantivo_comum_sai(pergunta: str, resposta: str, esperado: str) -> None:
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}

    snapshot = snapshot_publico("Conversa", [_user(pergunta), _assistant(resposta, [citacao])])

    assistente = snapshot["mensagens"][1]
    assert assistente["conteudo"] == esperado
    assert assistente["citacoes"][0]["texto"] == esperado


def test_substantivo_comum_fora_de_nome_continua_como_esta() -> None:
    snapshot = snapshot_publico(
        "Conversa",
        [_user("Quais documentos preciso para a sala comercial do titular e o barco?"),
         _assistant("A sala comercial precisa de matrícula; o barco, de documento.")],
    )  # fmt: skip

    assert snapshot["mensagens"][1]["conteudo"] == (
        "A sala comercial precisa de matrícula; o barco, de documento."
    )


# Rodada 4 do #125 (decisão do Maestro): sobrenome brasileiro que também é substantivo ou
# termo do domínio, com pista, ao lado de outro nome ou em maiúsculas: 0 vazamento.
SOBRENOMES_QUE_SAO_PALAVRAS = [
    "Salas",
    "Casas",
    "Seguro",
    "Campos",
    "Rocha",
    "Pereira",
    "Leite",
    "Pinto",
    "Fontes",
    "Prado",
    "Leão",
    "Coelho",
    "Lobo",
    "Ramos",
    "Flores",
    "Matos",
    "Neves",
    "Paz",
    "Cruz",
    "Torres",
    "Barros",
    "Porto",
    "Costa",
    "Lima",
    "Rios",
    "Santos",
    "Vale",
    "Banco",
    "Carvalho",
    "Oliveira",
    "Moura",
    "Bastos",
    "Pedrosa",
    "Castro",
    "Cardoso",
    "Cordeiro",
    "Mota",
    "Pacheco",
    "Brito",
    "Valente",
    "Bezerra",
    "Monteiro",
]


@pytest.mark.parametrize("sobrenome", SOBRENOMES_QUE_SAO_PALAVRAS)
def test_sobrenome_que_e_palavra_nunca_vaza(sobrenome: str) -> None:
    casos = [
        (f"Quais informes do titular Fulano {sobrenome} faltam?", f"O titular Fulano {sobrenome} tem 2 informes."),
        (f"Quais informes de Beltrana {sobrenome} faltam?", f"Beltrana {sobrenome} tem 2 informes."),
        (f"Quais informes do sr. {sobrenome} faltam?", f"O sr. {sobrenome} tem 2 informes."),
        (f"quais informes da titular beltrana {sobrenome.lower()} faltam?", f"A titular BELTRANA {sobrenome.upper()} tem 2 informes."),
    ]  # fmt: skip
    for pergunta, resposta in casos:
        citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}
        snapshot = snapshot_publico("Conversa", [_user(pergunta), _assistant(resposta, [citacao])])
        assistente = snapshot["mensagens"][1]
        for texto in (assistente["conteudo"], assistente["citacoes"][0]["texto"]):
            assert _normal(sobrenome) not in _normal(texto), (pergunta, texto)
            assert "[nome]" in texto


@pytest.mark.parametrize(
    ("pergunta", "esperado"),
    [
        # alguém se chama Salas: a palavra sai, mesmo sendo comum (rodada dirigida do #194)
        ("Quais informes do titular Fulano Salas faltam?",
         "O titular [nome] tem 2 informes. Duas [nome] e três casas têm seguro."),
        # ninguém se chama Salas nem Casas: o uso comum fica em claro
        ("Quais informes do titular Fulano Beltrano faltam?",
         "O titular [nome] tem 2 informes. Duas salas e três casas têm seguro."),
    ],
)  # fmt: skip
def test_palavra_comum_so_fica_em_claro_se_ninguem_na_conversa_se_chama_assim(
    pergunta: str, esperado: str
) -> None:
    """Controle dos dois lados: "Duas salas e três casas têm seguro" fica em claro só numa
    conversa em que ninguém se chama Salas (nem Casas)."""
    resposta = "O titular Fulano Salas tem 2 informes. Duas salas e três casas têm seguro."
    if "Beltrano" in pergunta:
        resposta = resposta.replace("Fulano Salas", "Fulano Beltrano")
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}

    snapshot = snapshot_publico("Conversa", [_user(pergunta), _assistant(resposta, [citacao])])

    assert snapshot["mensagens"][1]["conteudo"] == esperado
    assert snapshot["mensagens"][1]["citacoes"][0]["texto"] == esperado


def test_lugar_instituicao_e_sigla_ficam_e_empresa_sai() -> None:
    """Expressão conhecida (lugar, instituição) e sigla ficam. Empresa em maiúsculas sai: na
    dúvida, mascarar (decisão do Maestro na rodada 5 do #125)."""
    resposta = (
        "Carteira na Boreal Corretora; sala em Belo Horizonte/MG; Manual da Receita Federal; "
        "Todo DARF da relação."
    )
    snapshot = snapshot_publico(
        "Conversa", [_user("O que falta no dossiê CT-006?"), _assistant(resposta)]
    )

    assert snapshot["mensagens"][1]["conteudo"] == (
        "Carteira na [nome]; sala em Belo Horizonte/MG; Manual da Receita Federal; "
        "Todo DARF da relação."
    )


# Rodada 5 do #125 (decisão do Maestro): palavras com maiúscula ligadas por conectivo são UM
# candidato a nome; saem todas, e só o conectivo fica visível.
COM_CONECTIVO = [
    ("Quais informes do titular Fulano de Salas faltam?", "O titular Fulano de Salas tem 2 informes.",
     "O titular [nome] de [nome] tem 2 informes."),
    ("Quais informes da titular Beltrana das Casas faltam?", "A titular Beltrana das Casas tem 2 informes.",
     "A titular [nome] das [nome] tem 2 informes."),
    ("Quais informes de Custódia das Fontes faltam?", "Custódia das Fontes tem 2 informes.",
     "[nome] das [nome] tem 2 informes."),
    ("Quais informes do titular Fulano do Prado faltam?", "O titular Fulano do Prado tem 2 informes.",
     "O titular [nome] do [nome] tem 2 informes."),
    ("Quais informes de Beltrana dos Santos faltam?", "Beltrana dos Santos tem 2 informes.",
     "[nome] dos [nome] tem 2 informes."),
    ("Quais informes de Custódia e Fontes faltam?", "Custódia e Fontes têm 2 informes.",
     "[nome] e [nome] têm 2 informes."),
    ("Quais informes da titular Joana d'Ávila faltam?", "A titular Joana d'Ávila tem 2 informes.",
     "A titular [nome] d'[nome] tem 2 informes."),
    ("Quais informes da titular Joana d\u2019Ávila faltam?", "A titular Joana d\u2019Ávila tem 2 informes.",
     "A titular [nome] d\u2019[nome] tem 2 informes."),
]  # fmt: skip


@pytest.mark.parametrize(("pergunta", "resposta", "esperado"), COM_CONECTIVO)
def test_nome_com_conectivo_sai_inteiro_e_o_conectivo_fica(
    pergunta: str, resposta: str, esperado: str
) -> None:
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}

    snapshot = snapshot_publico(
        "Informes custódia", [_user(pergunta), _assistant(resposta, [citacao])]
    )

    assistente = snapshot["mensagens"][1]
    assert assistente["conteudo"] == esperado
    assert assistente["citacoes"][0]["texto"] == esperado
    publico = _normal(json.dumps(snapshot, ensure_ascii=False))
    for parte in re.findall(r"[^\W\d_][\w'\u2019-]*", pergunta):
        nome = re.sub(r"^[dD]['\u2019]", "", parte)  # "d'Ávila" -> "Ávila"
        if nome[:1].isupper() and nome != "Quais":
            assert _normal(nome) not in publico, nome


@pytest.mark.parametrize("sobrenome", ["Salas", "Casas", "Seguro", "Fontes", "Prado", "Rocha"])
def test_sobrenome_depois_de_conectivo_nunca_vaza(sobrenome: str) -> None:
    for conectivo in ("de", "da", "das", "do", "dos", "e"):
        pergunta = f"Quais informes do titular Fulano {conectivo} {sobrenome} faltam?"
        resposta = f"O titular Fulano {conectivo} {sobrenome} tem 2 informes."
        snapshot = snapshot_publico("Conversa", [_user(pergunta), _assistant(resposta)])
        assert snapshot["mensagens"][1]["conteudo"] == (
            f"O titular [nome] {conectivo} [nome] tem 2 informes."
        )


# Achado do Farol na rodada 5: o nome atravessa a partícula na pergunta e na resposta, também
# com marcador de empresa, com "e", em maiúsculas e com eco em minúsculas.
PARTICULAS_DO_FAROL = [
    ("Quais informes do sr. Fulano do Banco faltam?", "O sr. Fulano do Banco tem 2 informes.",
     "O sr. [nome] do [nome] tem 2 informes."),
    ("Quais informes do titular Fulano Casas e Salas faltam?", "O titular Fulano Casas e Salas tem 2 informes.",
     "O titular [nome] e [nome] tem 2 informes."),
    ("Quais informes do titular Fulano de Salas faltam?", "O TITULAR FULANO DE SALAS TEM 2 INFORMES.",
     "O TITULAR [nome] DE [nome] TEM 2 INFORMES."),
    ("quais informes do titular fulano de salas faltam?", "o titular fulano de salas tem 2 informes.",
     "o titular [nome] de [nome] tem 2 informes."),
    ("quais informes da titular fulana do dossiê CT-001 faltam?",
     "A titular fulana do dossiê CT-001 tem 2 informes; o dossiê CT-001 está em análise.",
     "A titular [nome] do dossiê CT-001 tem 2 informes; o dossiê CT-001 está em análise."),
]  # fmt: skip


@pytest.mark.parametrize(("pergunta", "resposta", "esperado"), PARTICULAS_DO_FAROL)
def test_nome_atravessa_a_particula(pergunta: str, resposta: str, esperado: str) -> None:
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}

    snapshot = snapshot_publico("Conversa", [_user(pergunta), _assistant(resposta, [citacao])])

    assistente = snapshot["mensagens"][1]
    assert assistente["conteudo"] == esperado
    assert assistente["citacoes"][0]["texto"] == esperado


# Decisões do Maestro na rodada 5 (casos em aberto do Farol), pelo "na dúvida, mascarar".
DECISOES_DA_RODADA_5 = [
    ("Quais informes de Salas faltam?", "Salas tem 2 informes; duas salas e três casas têm seguro.",
     "[nome] tem 2 informes; duas [nome] e três casas têm seguro."),
    ("Qual a situação do dossiê de Seguro?", "O dossiê de Seguro tem 2 informes.",
     "O dossiê de [nome] tem 2 informes."),
    ("Quais informes de Custódia Banco faltam?", "Custódia Banco tem 2 informes.",
     "[nome] tem 2 informes."),
    ("Quanto vou pagar de IR este ano?", "O IR do ano depende do ajuste.",
     "O IR do ano depende do ajuste."),
]  # fmt: skip


@pytest.mark.parametrize(("pergunta", "resposta", "esperado"), DECISOES_DA_RODADA_5)
def test_maiuscula_no_meio_da_frase_e_empresa_saem(
    pergunta: str, resposta: str, esperado: str
) -> None:
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}

    snapshot = snapshot_publico("Conversa", [_user(pergunta), _assistant(resposta, [citacao])])

    assistente = snapshot["mensagens"][1]
    assert assistente["conteudo"] == esperado
    assert assistente["citacoes"][0]["texto"] == esperado


# Decisão final da rodada 5 do #125: no início de frase da pergunta, o bem do dia a dia vira
# candidato a nome; o termo do domínio, não. A expressão exata de várias palavras fica.
INICIO_DE_FRASE_E_EXPRESSOES = [
    ("Salas tem informes pendentes?", "Salas tem 2 informes pendentes.",
     "[nome] tem 2 informes pendentes."),
    ("Preciso de ajuda. Seguro tem pendência?", "Seguro tem 1 pendência.",
     "[nome] tem 1 pendência."),
    ("Dossiê: Salas. O que falta?", "No dossiê de Salas faltam 2 informes.",
     "No dossiê de [nome] faltam 2 informes."),
    ("Financiamento precisa de quais documentos?", "Financiamento: contrato de financiamento.",
     "Financiamento: contrato de financiamento."),
    ("Situação do dossiê CT-001?", "Situação: em análise.", "Situação: em análise."),
    ("Quanto pago de Imposto de Renda?",
     "O Imposto de Renda depende do ajuste; veja Bens e Direitos e Ganho de Capital.",
     "O Imposto de Renda depende do ajuste; veja Bens e Direitos e Ganho de Capital."),
    ("O que diz a Receita Federal sobre Dívidas e Ônus Reais?",
     "A Receita Federal pede o extrato em Dívidas e Ônus Reais.",
     "A Receita Federal pede o extrato em Dívidas e Ônus Reais."),
    ("Quais informes de Custódia das Fontes faltam?", "Custódia das Fontes tem 2 informes.",
     "[nome] das [nome] tem 2 informes."),
]  # fmt: skip


@pytest.mark.parametrize(("pergunta", "resposta", "esperado"), INICIO_DE_FRASE_E_EXPRESSOES)
def test_inicio_de_frase_e_expressao_exata(pergunta: str, resposta: str, esperado: str) -> None:
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}

    snapshot = snapshot_publico("Conversa", [_user(pergunta), _assistant(resposta, [citacao])])

    assistente = snapshot["mensagens"][1]
    assert assistente["conteudo"] == esperado
    assert assistente["citacoes"][0]["texto"] == esperado


# ---------------------------------------- nome composto num token só (#183)


@pytest.mark.parametrize(
    ("nome", "esperado"),
    [
        ("Maria Clara Souza", "A titular [nome] tem 2 informes."),
        ("Ana Beatriz Moura Lima", "A titular [nome] tem 2 informes."),
        # o conectivo separa: os tokens só se juntam quando o que os separa é espaço
        ("Joana da Silveira", "A titular [nome] da [nome] tem 2 informes."),
    ],
)
def test_partes_seguidas_do_nome_viram_um_token_e_nenhuma_fica_em_claro(
    nome: str, esperado: str
) -> None:
    pergunta = f"Quais informes da titular {nome} faltam?"
    resposta = f"A titular {nome} tem 2 informes."

    snapshot = snapshot_publico("Conversa", [_user(pergunta), _assistant(resposta)])

    conteudo = snapshot["mensagens"][1]["conteudo"]
    assert conteudo == esperado
    for parte in nome.split():
        if parte != "da":
            assert parte not in json.dumps(snapshot, ensure_ascii=False)


# ---------------- variantes de apóstrofo, hífen, espaço e acento no nome (#192, achado do Lince)

APOSTROFOS = ["\u0027", "\u2019", "\u2018", "\u02bc", "\u0060", "\u00b4"]
HIFENS = ["\u002d", "\u2010", "\u2011", "\u2013", "\u2014"]
ESPACOS = [" ", "\u00a0", "\u202f", "\u2009"]


def _partes_do_nome(nome: str) -> list[str]:
    """As partes do nome que não podem sair, já na forma de comparação."""
    return [p for p in re.split(r"[^a-z]+", _normal(nome)) if len(p) >= 3]


def _varrer(snapshot: dict[str, Any], nome: str) -> None:
    """O JSON INTEIRO do retrato público, na forma de comparação: nenhuma parte do nome."""
    tudo = _normal(json.dumps(snapshot, ensure_ascii=False))
    for parte in _partes_do_nome(nome):
        assert parte not in tudo, parte


def _retrato(nome_na_pergunta: str, nome_na_resposta: str) -> dict[str, Any]:
    pergunta = f"Quais informes da titular {nome_na_pergunta} faltam?"
    resposta = f"A titular {nome_na_resposta.lower()} tem 2 informes."
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}
    return snapshot_publico(
        f"Informes de {nome_na_resposta}", [_user(pergunta), _assistant(resposta, [citacao])]
    )


def _casos(variantes: list[str], molde: str) -> list[tuple[str, str]]:
    """As duas direções: cada variante na pergunta com a forma simples na resposta, e o
    contrário."""
    simples = molde.format(variantes[0])
    return (
        [(molde.format(v), simples) for v in variantes[1:]]
        + [(simples, molde.format(v)) for v in variantes[1:]]
        + [(simples, simples)]
    )


@pytest.mark.parametrize(("pergunta", "resposta"), _casos(APOSTROFOS, "Ana D{}Ávila"))
def test_sobrenome_com_elisao_e_qualquer_apostrofo(pergunta: str, resposta: str) -> None:
    snapshot = _retrato(pergunta, resposta)

    _varrer(snapshot, "Ana Ávila")
    assistente = snapshot["mensagens"][1]
    assert "[nome]" in assistente["conteudo"]
    assert "[nome]" in assistente["citacoes"][0]["texto"]


@pytest.mark.parametrize(("pergunta", "resposta"), _casos(HIFENS, "Fúlvia{}Marisol Quevedo"))
def test_nome_com_hifen_e_qualquer_traco(pergunta: str, resposta: str) -> None:
    _varrer(_retrato(pergunta, resposta), "Fúlvia Marisol Quevedo")


@pytest.mark.parametrize(("pergunta", "resposta"), _casos(ESPACOS, "Leocádia{}Quevedo"))
def test_nome_com_qualquer_espaco(pergunta: str, resposta: str) -> None:
    _varrer(_retrato(pergunta, resposta), "Leocádia Quevedo")


@pytest.mark.parametrize("forma", ["NFC", "NFD", "NFKC", "NFKD"])
def test_nome_com_acento_composto_ou_decomposto(forma: Any) -> None:
    nome = "Leocádia D'Ávila"
    outra = unicodedata.normalize(forma, nome)

    _varrer(_retrato(nome, outra), nome)
    _varrer(_retrato(outra, nome), nome)


def test_texto_exibido_nao_muda_so_a_comparacao() -> None:
    """A elisão mascarada mantém o apóstrofo que estava no texto; o resto também."""
    snapshot = _retrato("Ana D'Ávila", "Ana D\u2019Ávila")

    assert snapshot["mensagens"][1]["conteudo"] == "A titular [nome] d\u2019[nome] tem 2 informes."


def test_parte_do_nome_depois_da_elisao_tambem_e_eco() -> None:
    pergunta = "Quais informes da titular Ana D'Ávila faltam?"
    resposta = "O informe de ávila chegou."

    snapshot = snapshot_publico("Conversa", [_user(pergunta), _assistant(resposta)])

    _varrer(snapshot, "Ávila")


# ------------ rede gerativa: o nome cercado por qualquer delimitador (Lince e Maestro, #194)

DELIMITADORES = [
    ("`", "`"), ("\u2014", ""), ("", "\u2014"), ("\u2013", ""), ("", "\u2013"),
    ('"', '"'), ("\u201c", "\u201d"), ("'", "'"), ("\u2018", "\u2019"), ("(", ")"),
    ("[", "]"), ("*", "*"), ("**", "**"), ("_", "_"), ("~", "~"), ("~~", "~~"),
    ("/", "/"), (":", ""), ("", ":"), ("\u00b4", "\u00b4"),
]  # fmt: skip
LIGADOS = ["{}-confirmado", "confirmado-{}", "titular\u2014{}", "{}\u2014 confirmado", "{}\u2010ok"]
# (nome da pergunta, forma que a resposta usa): a palavra que não é comum sozinha, e o nome
# feito de palavras comuns em sequência (regra 3 do Maestro na rodada 3 do #194).
NOMES_SINTETICOS = [
    ("Fulana Ficticia", "fulana"),
    ("Ana D'Ávila", "ávila"),
    ("Fulano Salas", "fulano-salas"),
    ("Custódia Fontes", "custódia-fontes"),
    ("Custódia Fontes", "custódia fontes"),
    ("Custódia Fontes", "Custódia Fontes"),
]
# Códigos reais do seed com palavra comum que também é parte de nome: ficam como vieram.
CODIGOS_SEGUROS = ["TI-IMOVEL", "CT-004", "TI-ACOES-CUSTODIA", "TD-RELATORIO-FONTES-PAGADORAS"]


def _formas(palavra: str) -> list[str]:
    """A palavra do nome cercada por cada delimitador e ligada a uma vizinha."""
    return [f"{a}{palavra}{b}" for a, b in DELIMITADORES] + [m.format(palavra) for m in LIGADOS]


@pytest.mark.parametrize(("nome", "palavra"), NOMES_SINTETICOS)
def test_nome_cercado_por_qualquer_delimitador_mascara_em_todo_o_json(
    nome: str, palavra: str
) -> None:
    pergunta = f"Quais informes da titular {nome} faltam?"
    for forma in _formas(palavra):
        resposta = f"A titular {forma} tem 2 informes; códigos {', '.join(CODIGOS_SEGUROS)}."
        citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}
        snapshot = snapshot_publico(
            f"Informes de {forma}", [_user(pergunta), _assistant(resposta, [citacao])]
        )
        tudo = json.dumps(snapshot, ensure_ascii=False)
        for campo in (
            snapshot["mensagens"][1]["conteudo"],
            snapshot["mensagens"][1]["citacoes"][0]["texto"],
        ):
            for codigo in CODIGOS_SEGUROS:  # os códigos seguros ficam como vieram
                assert codigo in campo, (forma, codigo)
        for codigo in CODIGOS_SEGUROS:
            tudo = tudo.replace(codigo, "")
        for parte in _partes_do_nome(nome):
            assert parte not in _normal(tudo), (forma, parte)


# ------------ rodada 3 do #194 (Lince em 4f20ba4; regras do Maestro)


@pytest.mark.parametrize(
    ("pergunta", "resposta", "esperada"),
    [
        # composta com uma parte que não é palavra comum: a composta INTEIRA sai
        ("Quais informes do titular Fulano Salas?", "O titular fulano-salas tem 2 informes.",
         "O titular [nome] tem 2 informes."),
        ("Quais informes do titular Fulano Salas?", "Os informes de salas-fulano chegaram.",
         "Os informes de [nome] chegaram."),
        # sequência de 2+ partes do nome, na ordem, por espaço ou hífen, em qualquer caixa
        ("Quais informes da titular Custódia Fontes?", "A titular custódia-fontes tem 2 informes.",
         "A titular [nome] tem 2 informes."),
        ("Quais informes da titular Custódia Fontes?", "Os informes de custódia fontes chegaram.",
         "Os informes de [nome] chegaram."),
        ("Quais informes da titular Custódia Fontes?", "Os informes de CUSTÓDIA-FONTES chegaram.",
         "Os informes de [nome] chegaram."),
        ("Quais informes da titular Maria Custódia Fontes?", "Os informes de maria fontes.",
         "Os informes de [nome]."),
        # rodada dirigida: a parte de nome ecoada sai mesmo sendo palavra comum e sozinha
        ("Quais informes do titular Fulano Salas e da dependente Beltrana Casas?",
         "Duas salas e três casas têm seguro.", "Duas [nome] e três [nome] têm seguro."),
        ("Quais informes da titular Custódia Fontes?",
         "A posição de custódia está nas fontes pagadoras.",
         "A posição de [nome] está nas [nome] pagadoras."),
        # e a mesma frase, numa conversa em que ninguém se chama assim, fica
        ("Quais informes do titular Fulano Beltrano?",
         "Duas salas e três casas têm seguro.", "Duas salas e três casas têm seguro."),
    ],
)  # fmt: skip
def test_composta_e_sequencia_do_nome_em_resposta_e_citacao(
    pergunta: str, resposta: str, esperada: str
) -> None:
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}

    snapshot = snapshot_publico("Informes", [_user(pergunta), _assistant(resposta, [citacao])])

    assert snapshot["mensagens"][1]["conteudo"] == esperada
    assert snapshot["mensagens"][1]["citacoes"][0]["texto"] == esperada


@pytest.mark.parametrize(
    "pergunta",
    [
        "Quais informes da titular Custódia Fontes?",
        "Quais informes da titular Ações Custódia?",
        "Quais documentos do titular Relatório Fontes Pagadoras?",
        "Quais informes do titular Fulano Salas?",
    ],
)
def test_codigos_do_dominio_nunca_recebem_mascara(pergunta: str) -> None:
    resposta = (
        "Faltam TI-ACOES-CUSTODIA e TD-RELATORIO-FONTES-PAGADORAS; o DARF 0190 e a V08 também."
    )
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}

    snapshot = snapshot_publico(
        "Pendências de TI-ACOES-CUSTODIA", [_user(pergunta), _assistant(resposta, [citacao])]
    )

    assert snapshot["mensagens"][1]["conteudo"] == resposta
    assert snapshot["mensagens"][1]["citacoes"][0]["texto"] == resposta
    assert "TI-ACOES-CUSTODIA" in snapshot["titulo"]


def test_codigo_parecido_fora_da_lista_nao_e_liberado_pelo_formato() -> None:
    """Nada de liberar por formato: maiúscula com hífen que não é código do seed é conferida."""
    pergunta = "Quais informes do titular Fulano Salas?"
    resposta = "O documento TD-FULANO-SALAS e o FULANO-SALAS chegaram."

    snapshot = snapshot_publico("Informes", [_user(pergunta), _assistant(resposta)])

    assert snapshot["mensagens"][1]["conteudo"] == "O documento [nome] e o [nome] chegaram."


# ------------ máscara vigente na LEITURA do retrato gravado (decisão do Maestro, #194)

# Retrato gravado por uma máscara antiga (antes do #192 e da rodada 3): o nome passou em claro
# com apóstrofo curvo, entre crases, com hífen e em sequência de palavras comuns.
PERGUNTAS_ANTIGAS = [
    "Quais informes da titular Ana D\u2019Ávila faltam?",
    "E os da titular Custódia Fontes e do titular Fulano Salas?",
]
GRAVADO_ANTIGO: dict[str, Any] = {
    "titulo": "Informes de D\u2019Ávila",
    "mensagens": [
        {"papel": "user", "conteudo": "Pergunta sobre informes, D\u2019Ávila", "resumida": True,
         "criada_em": "2026-12-22T13:00:00+00:00", "citacoes": []},
        {"papel": "assistant",
         "conteudo": "A titular `d\u2019ávila` tem 2 informes; custódia-fontes e fulano-salas, 1."
                     " Faltam TI-ACOES-CUSTODIA e TD-RELATORIO-FONTES-PAGADORAS.",
         "resumida": False, "criada_em": "2026-12-22T13:00:01+00:00",
         "citacoes": [{"ref": "pessoa-1", "label": "PessoaFisica",
                       "texto": "Titular Custódia Fontes, d\u2019Ávila", "status": None}]},
    ],
}  # fmt: skip


def test_retrato_gravado_com_mascara_antiga_sai_mascarado_na_leitura() -> None:
    gravado = json.loads(json.dumps(GRAVADO_ANTIGO))

    lido = retrato_vigente(gravado, PERGUNTAS_ANTIGAS)

    assert gravado == GRAVADO_ANTIGO  # o gravado não muda
    tudo = json.dumps(lido, ensure_ascii=False)
    for codigo in ("TI-ACOES-CUSTODIA", "TD-RELATORIO-FONTES-PAGADORAS"):
        assert codigo in lido["mensagens"][1]["conteudo"]
        tudo = tudo.replace(codigo, "")
    for parte in ("avila", "custodia", "fontes", "fulano", "salas"):
        assert parte not in _normal(tudo), parte
    assert lido["mensagens"][1]["citacoes"][0]["ref"] == "pessoa-1"
    assert lido["mensagens"][1]["criada_em"] == "2026-12-22T13:00:01+00:00"


@pytest.mark.parametrize(("nome", "palavra"), NOMES_SINTETICOS)
def test_retrato_novo_passa_pela_leitura_sem_mudar(nome: str, palavra: str) -> None:
    """A máscara na leitura é a mesma da gravação: no retrato vigente, não muda nada."""
    pergunta = f"Quais informes da titular {nome} faltam? Ligue (11) 98765-4321."
    for forma in _formas(palavra):
        resposta = (
            f"A titular {forma} tem 2 informes de [pessoa], e-mail x@exemplo.invalid; "
            f"códigos {', '.join(CODIGOS_SEGUROS)}. Duas salas e três casas têm seguro."
        )
        citacao = {"ref": f"PessoaFisica:{ID_A}", "label": "PessoaFisica", "texto": resposta}
        snapshot = snapshot_publico(
            f"Informes de {forma}", [_user(pergunta), _assistant(resposta, [citacao])]
        )

        assert retrato_vigente(snapshot, [pergunta]) == snapshot, forma


# ------------ rodada dirigida do #194 (Lince em d272c62; decisão do Maestro, ADR 0013)

TRACOS_DEPOIS_DO_NOME = ["-", "\u2010", "\u2011", "\u2013", "\u2014"]
# Separadores com que uma parte do nome fica colada a um [nome] já gravado (legado parcial).
COLAS = [*TRACOS_DEPOIS_DO_NOME, "", " ", "`", "'", "\u2019", "/", ":", "_", "*", " \u2014 "]
NOMES_DE_DUAS_PARTES = [
    ("Fulano Salas", "fulano", "salas"),
    ("Custódia Fontes", "custódia", "fontes"),
]


@pytest.mark.parametrize(("nome", "primeira", "segunda"), NOMES_DE_DUAS_PARTES)
@pytest.mark.parametrize("traco", TRACOS_DEPOIS_DO_NOME)
def test_nome_com_qualquer_traco_sai_no_retrato_novo(
    nome: str, primeira: str, segunda: str, traco: str
) -> None:
    pergunta = f"Quais informes da titular {nome} faltam?"
    resposta = f"A titular {primeira}{traco}{segunda} tem 2 informes; TI-ACOES-CUSTODIA fica."
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}

    snapshot = snapshot_publico("Informes", [_user(pergunta), _assistant(resposta, [citacao])])

    for texto in (
        snapshot["mensagens"][1]["conteudo"],
        snapshot["mensagens"][1]["citacoes"][0]["texto"],
    ):
        assert "TI-ACOES-CUSTODIA" in texto
        assert segunda not in _normal(texto.replace("TI-ACOES-CUSTODIA", "")), texto
        assert _normal(primeira) not in _normal(texto.replace("TI-ACOES-CUSTODIA", "")), texto


@pytest.mark.parametrize(("nome", "primeira", "segunda"), NOMES_DE_DUAS_PARTES)
@pytest.mark.parametrize("cola", COLAS)
def test_parte_colada_a_um_nome_gravado_sai_na_releitura(
    nome: str, primeira: str, segunda: str, cola: str
) -> None:
    """O retrato gravado pela máscara antiga com "[nome]-salas" (U+2011, meia-risca, travessão,
    crase...): a releitura mascara a parte que sobrou, em todos os campos."""
    perguntas = [f"Quais informes da titular {nome} faltam?"]
    legado = f"A titular [nome]{cola}{segunda.capitalize()} tem 2 informes; TI-ACOES-CUSTODIA fica."
    gravado = {
        "titulo": f"Informes de [nome]{cola}{segunda}",
        "mensagens": [
            {"papel": "user", "conteudo": f"Pergunta sobre informes, {segunda}", "resumida": True,
             "criada_em": "2026-12-22T13:00:00+00:00", "citacoes": []},
            {"papel": "assistant", "conteudo": legado, "resumida": False,
             "criada_em": "2026-12-22T13:00:01+00:00",
             "citacoes": [{"ref": "Documento:x", "label": "Documento", "texto": legado,
                           "status": None}]},
        ],
    }  # fmt: skip

    lido = retrato_vigente(gravado, perguntas)

    tudo = json.dumps(lido, ensure_ascii=False).replace("TI-ACOES-CUSTODIA", "")
    assert segunda not in _normal(tudo), (cola, tudo)
    assert "TI-ACOES-CUSTODIA" in lido["mensagens"][1]["conteudo"]


@pytest.mark.parametrize(
    ("perguntas", "esperado"),
    [
        (
            ["Quais informes do titular Fulano Salas faltam?"],
            "Duas [nome] e três casas têm seguro.",
        ),
        (
            ["Quais informes do titular Fulano Beltrano faltam?"],
            "Duas salas e três casas têm seguro.",
        ),
    ],
)
def test_controle_das_salas_na_releitura_dos_dois_lados(
    perguntas: list[str], esperado: str
) -> None:
    gravado = {"titulo": "Informes", "mensagens": [
        {"papel": "assistant", "conteudo": "Duas salas e três casas têm seguro.", "resumida": False,
         "criada_em": "2026-12-22T13:00:01+00:00", "citacoes": []}]}  # fmt: skip

    assert retrato_vigente(gravado, perguntas)["mensagens"][0]["conteudo"] == esperado


def test_na_releitura_a_pergunta_gravada_so_perde_o_eco() -> None:
    """Ela já é o resumo em termos de assunto: a regra de forma de nome é da resposta."""
    texto = "Pergunta sobre titular Fulano Bens"
    gravado = {"titulo": "Informes", "mensagens": [
        {"papel": papel, "conteudo": texto, "resumida": papel == "user",
         "criada_em": "2026-12-22T13:00:01+00:00", "citacoes": []}
        for papel in ("user", "assistant")]}  # fmt: skip

    da_pergunta, da_resposta = retrato_vigente(gravado, ["E o prazo?"])["mensagens"]

    assert da_pergunta["conteudo"] == texto
    assert da_resposta["conteudo"] == "Pergunta sobre titular [nome]"


@pytest.mark.parametrize("mensagens", [[], [{"papel": "assistant", "conteudo": "Falta o DARF.",
    "resumida": False, "criada_em": "2026-12-22T13:00:01+00:00", "citacoes": []}]])  # fmt: skip
def test_releitura_nao_regenera_o_titulo_com_pergunta_fora_do_retrato(
    mensagens: list[dict[str, Any]],
) -> None:
    """Achado do Lince em d272c62: o título gravado sai como está, só mascarado; a pergunta do
    turno em erro (fora do retrato) serve só de fonte de ecos, nunca de conteúdo."""
    perguntas = ["Quais os documentos do CT-004?", "O que falta de DARF?"]
    gravado = {"titulo": "Falta DARF", "mensagens": mensagens}

    lido = retrato_vigente(gravado, perguntas)

    assert lido["titulo"] == "Falta DARF"
    assert "CT-004" not in json.dumps(lido, ensure_ascii=False)


# ------------------------------- #272: o nome com palavra funcional e a palavra comum da pergunta


def _resposta_publica(perguntas: list[str], resposta: str) -> str:
    linhas = [*(_user(p) for p in perguntas), _assistant(resposta)]
    return str(snapshot_publico("Conversa", linhas)["mensagens"][-1]["conteudo"])


# Os 11 sobrenomes que o Farol achou em claro: palavras funcionais (aceite da #272).
FUNCIONAIS_DO_FAROL = [
    "Caso",
    "Lista",
    "Toda",
    "Todo",
    "Sim",
    "Mas",
    "Este",
    "Favor",
    "Ter",
    "Oi",
    "Ok",
]


@pytest.mark.parametrize("sobrenome", FUNCIONAIS_DO_FAROL)
def test_sobrenome_que_e_funcional_sai_com_maiuscula_depois_da_pista(sobrenome: str) -> None:
    pergunta = f"Quais informes do titular Kenji {sobrenome} faltam?"
    resposta = f"O titular Kenji {sobrenome} tem 2 informes. {sobrenome} entregou o recibo."

    assert _resposta_publica([pergunta], resposta) == (
        "O titular [nome] tem 2 informes. [nome] entregou o recibo."
    )


@pytest.mark.parametrize(
    ("pergunta", "resposta", "esperado"),
    [
        # Com maiúscula depois da pista, a funcional é parte do nome e eco inteiro.
        ("Quais informes do titular Kenji Dois faltam?",
         "O titular Kenji Dois tem 2 informes. Não encontrei “kenji dois” nos dossiês.",
         "O titular [nome] tem 2 informes. Não encontrei “[nome]” nos dossiês."),
        ("Quais informes da titular Toda faltam?", "A titular Toda tem 2 informes.",
         "A titular [nome] tem 2 informes."),
        ("Quais informes do titular Kenji No faltam?", "O titular Kenji No tem 2 informes.",
         "O titular [nome] tem 2 informes."),
        # Em minúsculas, a funcional depois do nome é eco de nome próprio: sai com maiúscula, em
        # qualquer posição, e em minúsculas fica.
        ("quais informes do titular kenji dois faltam?",
         "O titular Kenji Dois tem dois informes. Dois entregou o recibo.",
         "O titular [nome] tem dois informes. [nome] entregou o recibo."),
        # A classe fechada nunca vira eco de nome próprio e para o nome.
        ("quais informes do titular kenji no dossiê 3?",
         "O titular Kenji no dossiê 3 tem 2 informes. No dossiê 4, nada.",
         "O titular [nome] no dossiê 3 tem 2 informes. No dossiê 4, nada."),
        # A partícula o nome atravessa; a palavra depois dela é eco, e o sobrenome comum também.
        ("quais informes da titular maria da paz faltam?",
         "A titular Maria da Paz tem 2 informes. A paz do contribuinte está garantida.",
         "A titular [nome] da [nome] tem 2 informes. A [nome] do contribuinte está garantida."),
        ("quais informes do titular joão dos santos faltam?",
         "O titular João dos Santos tem 2 informes. Santos entregou o recibo.",
         "O titular [nome] dos [nome] tem 2 informes. [nome] entregou o recibo."),
        # Sem pista e em minúsculas: a resposta escreve o nome com maiúscula, colado ao eco.
        ("quais informes de yumi toda faltam?", "Yumi Toda tem 2 informes.", "[nome] tem 2 informes."),
        ("quais informes de yumi pessoa faltam?", "Yumi Pessoa tem 2 informes.",
         "[nome] tem 2 informes."),
        # Controles: o verbo depois do nome fica; os casos do #245 não mudam.
        ("o titular fulano tem informes?", "O titular Fulano tem 2 informes.",
         "O titular [nome] tem 2 informes."),
        ("Quais informes do titular Kenji Doi faltam?", "O titular Kenji Doi tem 2 informes.",
         "O titular [nome] tem 2 informes."),
        ("Qual a DOI do imóvel?", "A DOI do imóvel foi entregue.", "A DOI do imóvel foi entregue."),
        # A partícula com maiúscula também não é eco: "Da" fica, e "da" nas outras frases.
        ("Quais informes da titular Maria Da Silva faltam?",
         "A titular Maria Da Silva tem 2 informes. O dossiê da empresa está completo.",
         "A titular [nome] Da [nome] tem 2 informes. O dossiê da empresa está completo."),
    ],
)  # fmt: skip
def test_nome_com_palavra_funcional_ou_particula(
    pergunta: str, resposta: str, esperado: str
) -> None:
    assert _resposta_publica([pergunta], resposta) == esperado


@pytest.mark.parametrize(
    ("pergunta", "resposta"),
    [
        ("O art. 8º da Lei nº 9.250/1995 trata de quê?",
         "A Lei nº 9.250/1995, art. 16-A, trata da retenção na fonte. O art. 8º trata das deduções."),
        ("Do que trata a V15?", "A V15 trata da retenção. Lei nº 9.250/1995, art. 16-A."),
        ("Qual o limite de dedução com educação?", "O limite anual vale para cada dependente."),
    ],
)  # fmt: skip
def test_palavra_comum_da_pergunta_fora_da_posicao_de_nome_nao_vira_nome(
    pergunta: str, resposta: str
) -> None:
    """Item 1 da #272: "art", "trata" e "limite" estão no `vocabulario_das_respostas`."""
    assert _resposta_publica([pergunta], resposta) == resposta


def test_palavra_do_vocabulario_em_posicao_de_nome_continua_eco() -> None:
    """O vocabulário vale só fora da posição de nome: depois da pista, o eco vence."""
    resposta = "O titular Kenji Limite tem 2 informes. O limite anual vale."

    assert _resposta_publica(["Quais informes do titular Kenji Limite?"], resposta) == (
        "O titular [nome] tem 2 informes. O [nome] anual vale."
    )


def test_sobrenome_comum_sozinho_em_minusculas_continua_eco() -> None:
    """O sobrenome comum fica fora do vocabulário e é sempre eco ("do lima" sem pista)."""
    assert _resposta_publica(["quais informes do lima faltam?"], "Lima entregou 2 informes.") == (
        "[nome] entregou 2 informes."
    )


def test_resposta_toda_em_maiusculas_nao_perde_a_particula_nem_o_verbo() -> None:
    """Em caixa alta, a maiúscula não diz nada: só o nome sai."""
    assert (
        _resposta_publica(
            ["Quais informes do titular Fulano de Salas faltam?"],
            "O TITULAR FULANO DE SALAS TEM 2 INFORMES.",
        )
        == "O TITULAR [nome] DE [nome] TEM 2 INFORMES."
    )


# ------------------------------------------------------- #272, rodada 1 do Lince no PR #297


def _todos_os_campos(perguntas: list[str], resposta: str) -> set[str]:
    """A resposta e a citação do retrato novo, e a resposta e a citação do retrato antigo
    relido (`retrato_vigente`): o que sai em cada um."""
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": resposta}
    linhas = [*(_user(p) for p in perguntas), _assistant(resposta, [citacao])]
    novo = snapshot_publico("Conversa", linhas)["mensagens"][-1]
    antigo = retrato_vigente(
        {"titulo": "Conversa", "mensagens": [{"papel": "assistant", "conteudo": resposta,
         "resumida": False, "criada_em": AGORA.isoformat(),
         "citacoes": [{**citacao, "status": None}]}]},
        perguntas,
    )["mensagens"][-1]  # fmt: skip
    return {
        novo["conteudo"], novo["citacoes"][0]["texto"],
        antigo["conteudo"], antigo["citacoes"][0]["texto"],
    }  # fmt: skip


PARTICULAS = ["de", "da", "do", "dos", "das", "e"]


@pytest.mark.parametrize("particula", PARTICULAS)
@pytest.mark.parametrize("sobrenome", FUNCIONAIS_DO_FAROL)
@pytest.mark.parametrize("caixa", ["com_maiuscula", "em_minusculas"])
def test_sobrenome_funcional_depois_da_particula_sai(
    caixa: str, sobrenome: str, particula: str
) -> None:
    """A pista atravessa a partícula com o estado dela: com maiúscula, eco inteiro; em
    minúsculas, eco de nome próprio. Os 132 casos da varredura do Lince."""
    pergunta = f"Quais informes da titular Yumi {particula} {sobrenome} faltam?"
    if caixa == "em_minusculas":
        pergunta = pergunta.lower()
    resposta = (
        f"A titular Yumi {particula} {sobrenome} tem 2 informes. {sobrenome} entregou o recibo."
    )

    assert _todos_os_campos([pergunta], resposta) == {
        f"A titular [nome] {particula} [nome] tem 2 informes. [nome] entregou o recibo."
    }


@pytest.mark.parametrize(
    ("pergunta", "resposta", "esperado"),
    [
        ("Quais informes do titular Kenji da Costa Dois faltam?",
         "O titular Kenji da Costa Dois tem 2 informes. Dois entregou.",
         "O titular [nome] da [nome] tem 2 informes. [nome] entregou."),
        # A composta com parte que é eco de nome próprio sai inteira; em minúsculas, fica.
        ("quais informes do titular kenji dois faltam?",
         "Dois-confirmado. Dois. dois-confirmado. Silva-Dois. Dois\u2011confirmado.",
         "[nome]. [nome]. dois-confirmado. [nome]. [nome]."),
        # O prenome que o gerador lia como abreviação ("jan") é sempre eco.
        ("Quais informes de jan toda faltam?", "Jan Toda tem 2 informes.", "[nome] tem 2 informes."),
        # A classe fechada para o nome antes de qualquer outro caminho ("pro" não é funcional).
        ("quais informes do titular kenji pro dossiê 3?",
         "O titular Kenji pro dossiê 3 tem 2 informes. Pro dossiê 4, nada.",
         "O titular [nome] pro dossiê 3 tem 2 informes. Pro dossiê 4, nada."),
    ],
)  # fmt: skip
def test_rodada_1_do_lince_no_297(pergunta: str, resposta: str, esperado: str) -> None:
    assert _todos_os_campos([pergunta], resposta) == {esperado}


def test_retrato_antigo_com_nome_gravado_e_particula_mascara_pelo_eco() -> None:
    """O retrato antigo, com "[nome] de Toda", relido com as perguntas da conversa: o eco da
    pergunta tira o "Toda" (a vizinhança do [nome] gravado não atravessa partícula, para não
    tirar a proteção do termo exato: "Posição de [nome]")."""
    resposta = "A titular [nome] de Toda tem 2 informes."

    assert _todos_os_campos(["Quais informes da titular Yumi de Toda faltam?"], resposta) == {
        "A titular [nome] de [nome] tem 2 informes."
    }


@pytest.mark.parametrize("pista", sorted(_listas()["pistas_de_pessoa"]))
def test_pista_depois_do_nome_em_minusculas_e_so_eco_de_nome_proprio(pista: str) -> None:
    """A mesma posição não é eco de nome próprio e eco inteiro ao mesmo tempo: "Filho" sai, e o
    "filho" em minúsculas da outra frase fica."""
    pergunta = f"quais informes do titular kenji {pista} faltam?"
    resposta = f"{pista.capitalize()} entregou. O {pista} tem dois informes."

    assert _todos_os_campos([pergunta], resposta) == {
        f"[nome] entregou. O {pista} tem dois informes."
    }


@pytest.mark.parametrize(
    "sobrenome", sorted(s for s in _listas()["sobrenomes_comuns"] if len(s) >= 3)
)
def test_sobrenome_comum_sozinho_na_pergunta_e_sempre_eco(sobrenome: str) -> None:
    """Também o que está no léxico ou nas listas antigas ("parente", "banco", "fontes")."""
    pergunta = f"quais informes do {sobrenome} faltam?"
    resposta = f"{sobrenome.capitalize()} entregou o recibo."

    assert _todos_os_campos([pergunta], resposta) == {"[nome] entregou o recibo."}


# ------------------------------------------------------- #272, rodada 2 (revisão adversarial)


@pytest.mark.parametrize(
    ("pergunta", "resposta", "esperado"),
    [
        # duas partículas seguidas
        ("Quais informes da titular Yumi e da Toda?",
         "A titular Yumi e da Toda tem 2 informes. Toda entregou o recibo.",
         "A titular [nome] e da [nome] tem 2 informes. [nome] entregou o recibo."),
        # partícula logo depois da pista (a pista sozinha fora das listas continua eco, como no dev)
        ("Quais informes da esposa do Kenji Toda?",
         "A esposa do Kenji Toda tem 2 informes. Toda entregou o recibo.",
         "A [nome] do [nome] tem 2 informes. [nome] entregou o recibo."),
        # nome de 5 partes
        ("Quais informes da titular Ana Maria Oliveira Santos Toda faltam?",
         "A titular Ana Maria Oliveira Santos Toda tem 2 informes. Toda entregou o recibo.",
         "A titular [nome] tem 2 informes. [nome] entregou o recibo."),
        # aspas depois da partícula e parêntese depois da pista
        ('Quais informes da titular Yumi de "Toda"?',
         "A titular Yumi de Toda tem 2 informes. Toda entregou o recibo.",
         "A titular [nome] de [nome] tem 2 informes. [nome] entregou o recibo."),
        ("Quais informes da dependente (Yumi de Toda)?",
         "A dependente Yumi de Toda tem 2 informes. Toda entregou o recibo.",
         "A dependente [nome] de [nome] tem 2 informes. [nome] entregou o recibo."),
        # a parte de 2 letras, sozinha com maiúscula, e a funcional de 2 letras em composta
        ("Quais informes do titular Kenji Sá faltam?",
         "O titular Kenji Sá tem 2 informes. Sá entregou o recibo.",
         "O titular [nome] tem 2 informes. [nome] entregou o recibo."),
        ("Quais informes do titular Kenji-Oi faltam?",
         "O titular Kenji-Oi tem 2 informes. Oi entregou o recibo.",
         "O titular [nome] tem 2 informes. [nome] entregou o recibo."),
        # a meia-risca colada une as partes do nome, na pergunta e na resposta
        ("Quais informes do titular Kenji\u2013Toda faltam?",
         "O titular Kenji\u2013Toda tem 2 informes. Toda entregou o recibo.",
         "O titular [nome]\u2013[nome] tem 2 informes. [nome] entregou o recibo."),
        ("Quais informes de jan toda faltam?", "Jan\u2013Toda tem 2 informes.",
         "[nome]\u2013[nome] tem 2 informes."),
        # sem pista, a funcional com maiúscula colada ao nome é eco de nome próprio
        ("Quais informes de Kenji Toda faltam?", "Kenji Toda tem 2 informes. Toda entregou o recibo.",
         "[nome] tem 2 informes. [nome] entregou o recibo."),
        # o hífen suave dentro do nome na pergunta, e o algarismo de nota colado ao nome
        ("quais informes do titular Ken\u00adji faltam?", "Kenji entregou o recibo.",
         "[nome] entregou o recibo."),
        ("quais informes do titular kenji dois faltam?", "Kenji\u00b9 e Dois\u00b2 entregaram o recibo.",
         "[nome] e [nome] entregaram o recibo."),
        # o sobrenome comum depois da partícula, em minúsculas, é atravessado
        ("quais informes da titular yumi das fontes toda faltam?", "Toda entregou o recibo.",
         "[nome] entregou o recibo."),
        # o sobrenome comum abre o nome, e a vizinha fica em posição de nome
        ("quais informes da abril pessoa faltam?", "Abril assinou o recibo.", "[nome] assinou o recibo."),
    ],
)  # fmt: skip
def test_rodada_2_vazamentos(pergunta: str, resposta: str, esperado: str) -> None:
    assert _todos_os_campos([pergunta], resposta) == {esperado}


@pytest.mark.parametrize(
    ("pergunta", "resposta", "esperado"),
    [
        # a sigla e o termo exato depois de "pista + nome + partícula" não viram nome
        ("quais pendências do titular kenji dos DARFs?", "V03 trata de DARFs sem comprovante.",
         "V03 trata de DARFs sem comprovante."),
        ("quais informes do titular kenji do IRPF 2026?", "O DARF de IRPF foi pago.",
         "O DARF de IRPF foi pago."),
        # o termo do domínio ao lado do eco fica (a vizinhança do [nome] gravado não atravessa a
        # partícula)
        ("Quais informes da titular Custódia Fontes faltam?",
         "É exigida a Posição de custódia em 31/12 (TD-POSICAO-CUSTODIA).",
         "É exigida a Posição de [nome] em 31/12 (TD-POSICAO-CUSTODIA)."),
        ("qual o saldo no banco?", "O saldo no Banco do Brasil é de 2 mil.",
         "O saldo no [nome] do Brasil é de 2 mil."),
        ("Quais fontes faltam?", "Falta o Relatório de Fontes Pagadoras.", "Falta o Relatório de [nome]."),
        # "pista + partícula" com palavra comum em minúsculas não abre nome
        ("o titular do imóvel tem informes?", "O imóvel tem 2 informes.", "O imóvel tem 2 informes."),
        ("quais informes do titular faltam?", "Faltam 2 informes.", "Faltam 2 informes."),
    ],
)  # fmt: skip
def test_rodada_2_controles_sem_mascara_nova(pergunta: str, resposta: str, esperado: str) -> None:
    assert _todos_os_campos([pergunta], resposta) == {esperado}


def _citacao_relida(texto: str, perguntas: list[str]) -> str:
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": texto, "status": None}
    gravado = {"titulo": "C", "mensagens": [{"papel": "assistant", "conteudo": texto,
               "resumida": False, "criada_em": AGORA.isoformat(), "citacoes": [citacao]}]}  # fmt: skip
    return str(retrato_vigente(gravado, perguntas)["mensagens"][0]["citacoes"][0]["texto"])


def test_retrato_antigo_com_quebra_de_linha_depois_do_nome_gravado() -> None:
    """A citação relida do link antigo: a quebra de linha é branco, como em `juntas`, e o
    sobrenome da linha seguinte sai. O começo de linha também é começo de frase: a funcional
    ali fica ("Não há pendências")."""
    assert _citacao_relida(
        "Beneficiária: [nome]\nNakamura, CPF omitido.", ["Quais documentos?"]
    ) == ("Beneficiária: [nome]\n[nome], CPF omitido.")
    assert _citacao_relida("Beneficiário: [nome]\nNão há pendências.", ["Quais documentos?"]) == (
        "Beneficiário: [nome]\nNão há pendências."
    )


def test_retrato_antigo_com_funcional_depois_de_particula_e_nome_gravado() -> None:
    """ "[nome] de Toda" do retrato antigo, relido com a pergunta em minúsculas sem pista (que não
    faz de "toda" um eco): a funcional com maiúscula depois da partícula é parte do nome. O
    termo comum, não ("Posição de [nome]")."""
    perguntas = ["quais informes de yumi de toda faltam?"]

    assert _citacao_relida("Titular: [nome] de Toda", perguntas) == "Titular: [nome] de [nome]"
    assert (
        _citacao_relida("É exigida a Posição de [nome].", perguntas)
        == "É exigida a Posição de [nome]."
    )


def test_eco_de_nome_proprio_sai_do_titulo_e_do_resumo() -> None:
    snapshot = snapshot_publico(
        "Conversa",
        [_user("quais informes do titular kenji lista faltam?"), _assistant("Lista entregou.")],
    )

    assert "lista" not in (snapshot["titulo"] + snapshot["mensagens"][0]["conteudo"]).casefold()


@pytest.mark.parametrize(
    ("pergunta", "resposta", "esperado"),
    [
        # o invisível de formatação como único separador: as duas leituras se somam
        ("Quais informes de yumi\u200bnakamura faltam?",
         "Nakamura entregou o recibo. Yumi tem 2 informes.",
         "[nome] entregou o recibo. [nome] tem 2 informes."),
    ],
)  # fmt: skip
def test_rodada_2b_vazamentos(pergunta: str, resposta: str, esperado: str) -> None:
    assert _todos_os_campos([pergunta], resposta) == {esperado}


@pytest.mark.parametrize(
    ("pergunta", "resposta"),
    [
        # a linha nova abre frase e corta o nome da pergunta
        ("Titular: Kenji Silva\nQuais documentos faltam?",
         "Quais documentos faltam: no dossiê SINT-CT-001, faltam 2 documentos."),
        # depois de "pista + partícula" ou "pista (", nem a pista nem a palavra comum abrem nome
        ("A mãe do Titular pode ser dependente?", "O titular informa o CPF dela."),
        ("A dependente (maior de 21 anos) pode ser incluída?", "O maior limite é o de educação."),
        # o parêntese depois do nome abre um aparte
        ("O que falta para a titular Yumi (dossiê SINT-CT-002)?",
         "No dossiê SINT-CT-002, o item está sem o documento exigido."),
        ("O dossiê do Kenji (Titular) está entre os 3 mais complexos?",
         "| Dossiê | Titular |\n|---|---|\n| SINT-CT-006 | Zilda |"),
        # a sigla de 2 letras não é eco de nome próprio
        ("Quais imóveis em SP estão sem escritura?", "O item “Apartamento em São Paulo/SP” está sem documento."),
        # o travessão colado antes de palavra em minúsculas não une, e na resposta não forma nome
        ("Quais documentos do Kenji\u2014imóvel faltam?",
         "Para “Imóvel” (TI-IMOVEL), basta a Escritura de imóvel (TD-ESCRITURA)."),
        ("Quais documentos para imóveis no exterior?",
         "O período Janeiro\u2013Dezembro de 2026 é o ano-calendário. Atenção\u2014Documento pendente."),
    ],
)  # fmt: skip
def test_rodada_2b_controles_como_no_dev(pergunta: str, resposta: str) -> None:
    """Os casos de máscara nova da revisão adversarial: a resposta sai como no dev."""
    assert _todos_os_campos([pergunta], resposta) == {resposta}


def test_retrato_antigo_tira_o_eco_de_nome_proprio_do_titulo_e_do_resumo() -> None:
    """No título e no resumo, a palavra veio da própria pergunta, onde era parte do nome: o eco
    de nome próprio vale em qualquer caixa."""
    gravado = {"titulo": "Informes lista faltam", "mensagens": [{"papel": "user",
               "conteudo": "Pergunta sobre informes, lista, faltam", "resumida": True,
               "criada_em": AGORA.isoformat(), "citacoes": []}]}  # fmt: skip

    lido = retrato_vigente(gravado, ["quais informes do titular kenji lista faltam?"])

    assert "lista" not in (lido["titulo"] + lido["mensagens"][0]["conteudo"]).casefold()


@pytest.mark.parametrize(
    ("pergunta", "resposta", "esperado"),
    [
        # a parte curta reconhecida no nome, também da classe fechada com maiúscula, sozinha e
        # junto, em qualquer caixa da pergunta (rodada 2 do Lince no PR #297)
        ("Quais informes do titular Kenji No faltam?",
         "No entregou o recibo. KENJI NO entregou o recibo.",
         "[nome] entregou o recibo. [nome] entregou o recibo."),
        ("Quais informes do titular KENJI NO faltam?",
         "No entregou o recibo. KENJI NO entregou o recibo.",
         "[nome] entregou o recibo. [nome] entregou o recibo."),
        ("Quais informes do titular KENJI OI faltam?",
         "Oi entregou o recibo. KENJI OI entregou o recibo.",
         "[nome] entregou o recibo. [nome] entregou o recibo."),
        ("Quais informes do titular KENJI OK faltam?",
         "Ok entregou o recibo. KENJI OK entregou o recibo.",
         "[nome] entregou o recibo. [nome] entregou o recibo."),
        ("Quais informes do titular KENJI SÁ faltam?",
         "Sá entregou o recibo. KENJI SÁ entregou o recibo.",
         "[nome] entregou o recibo. [nome] entregou o recibo."),
        ("Quais informes do titular OI faltam?", "Oi entregou o recibo.", "[nome] entregou o recibo."),
        # o algarismo de nota é transparente: em cada parte da composta, com o U+2011, na parte
        # curta, no meio da palavra e na pergunta
        ("quais informes do titular kenji dois faltam?",
         "Silva-Dois². Dois². Silva-Dois. Silva\u2011Dois² entregou.",
         "[nome]. [nome]. [nome]. [nome] entregou."),
        ("Quais informes do titular Kenji faltam?",
         "Silva-Kenji² entregou o recibo. Silva\u2011Kenji² também. Ken²ji e Kenji2 também.",
         "[nome] entregou o recibo. [nome] também. [nome] e [nome] também."),
        ("Quais informes do titular Kenji Sá faltam?", "Silva-Sá² entregou. Sá² também.",
         "[nome] entregou. [nome] também."),
        ("Quais informes do titular Kenji faltam?", "Kenji Toda² entregou.", "[nome] entregou."),
        ("Quais informes do titular Kenji² Toda faltam?", "Toda entregou o recibo. Kenji tem 2.",
         "[nome] entregou o recibo. [nome] tem 2."),
    ],
)  # fmt: skip
def test_rodada_3_vazamentos(pergunta: str, resposta: str, esperado: str) -> None:
    assert _todos_os_campos([pergunta], resposta) == {esperado}


@pytest.mark.parametrize(
    ("pergunta", "resposta", "esperado"),
    [
        # a preposição em minúsculas não entra no nome
        ("quais informes do titular kenji no dossiê 3 faltam?", "No dossiê 4, nada.",
         "No dossiê 4, nada."),
        # a composta em minúsculas fica; o eco de nome próprio sai com maiúscula
        ("quais informes do titular kenji dois faltam?", "O dois-confirmado ficou. Dois informes.",
         "O dois-confirmado ficou. [nome] informes."),
        # a sigla solta sai só ao lado de nome, como no dev: sozinha, fica
        ("Quais imóveis em SP estão sem escritura?",
         "O item “Apartamento em São Paulo/SP” está sem documento.",
         "O item “Apartamento em São Paulo/SP” está sem documento."),
        ("Quais imóveis em SP e RJ estão sem escritura?", "Em SP, nada. RJ tem 1.",
         "Em SP, nada. RJ tem 1."),
        ("Quais informes da PF do titular Kenji?", "A PF do titular tem 2 informes. Kenji entregou.",
         "A PF do titular tem 2 informes. [nome] entregou."),
        # o código não é nome com nota: só o sobrescrito e o subscrito são nota na regra de forma
        ("Quais informes do titular Kenji faltam?",
         "No dossiê SINT-CT-001, Kenji² tem 2. O CT006 e o V03 ficam.",
         "No dossiê SINT-CT-001, [nome] tem 2. O CT006 e o V03 ficam."),
        # a partícula nunca é eco
        ("Quais informes da titular Yumi da Costa faltam?",
         "A titular Yumi da Costa tem 2. Da Costa veio.",
         "A titular [nome] da [nome] tem 2. Da [nome] veio."),
    ],
)  # fmt: skip
def test_rodada_3_controles(pergunta: str, resposta: str, esperado: str) -> None:
    assert _todos_os_campos([pergunta], resposta) == {esperado}


@pytest.mark.parametrize(
    ("pergunta", "titulo", "resumo", "fica"),
    [
        ("Quais informes do titular Kenji No faltam?", "Informes No faltam",
         "Pergunta sobre informes, No, faltam", "No"),
        ("Quais informes do titular Kenji faltam?", "Informes Silva-Kenji² faltam",
         "Pergunta sobre informes, Silva-Kenji², faltam", "Silva-Kenji²"),
    ],
)  # fmt: skip
def test_rodada_3_no_titulo_e_no_resumo_antigos(
    pergunta: str, titulo: str, resumo: str, fica: str
) -> None:
    gravado = {"titulo": titulo, "mensagens": [{"papel": "user", "conteudo": resumo,
               "resumida": True, "criada_em": AGORA.isoformat(), "citacoes": []}]}  # fmt: skip

    lido = retrato_vigente(gravado, [pergunta])

    assert fica not in lido["titulo"]
    assert fica not in lido["mensagens"][0]["conteudo"]


@pytest.mark.parametrize(
    ("pergunta", "resposta", "esperado"),
    [
        # a sigla solta só sem parte de nome contígua: aspas e traço colado ligam, e o eco de
        # nome próprio também é parte do nome (revisão adversarial da rodada 3 do PR #297)
        ('Quais informes de KENJI "SÁ" faltam?', "Sá entregou o recibo.", "[nome] entregou o recibo."),
        ("Quais informes de KENJI\u2013SÁ faltam?", "Sá entregou o recibo.", "[nome] entregou o recibo."),
        ("Quais informes de KENJI TODA SÁ faltam?", "Sá entregou o recibo.", "[nome] entregou o recibo."),
        # sem pista, a funcional com maiúscula colada ao nome dos dois lados, e em cadeia
        ("Quais informes de Oi Kenji faltam?", "Oi entregou o recibo.", "[nome] entregou o recibo."),
        ("Quais informes de Oi da Silva faltam?", "Oi entregou o recibo.", "[nome] entregou o recibo."),
        ("Quais informes de Kenji Toda Oi faltam?", "Oi entregou o recibo.", "[nome] entregou o recibo."),
        # a parte curta do eco de nome próprio sai ao lado do nome; o apóstrofo também separa
        ("quais informes do titular kenji oi faltam?", "Kenji oi entregou o recibo.",
         "[nome] entregou o recibo."),
        ("Quais informes da titular Yumi D'Sa faltam?", "Sa entregou o recibo.", "[nome] entregou o recibo."),
        # a nota: circulada, comum no fim da parte, no meio da parte, com Cf na pergunta, na
        # vizinha, na pista e na partícula
        ("Quais informes do titular Kenji\u2777 faltam?", "Kenji\u2777 entregou o recibo.",
         "[nome] entregou o recibo."),
        ("Quais informes do titular Kenji2 faltam?", "Silva-Kenji2 entregou o recibo.",
         "[nome] entregou o recibo."),
        ("quais informes do titular kenji dois faltam?", "Silva-Do²is entregou o recibo.",
         "[nome] entregou o recibo."),
        ("Quais informes do titular Kenji Sá faltam?", "Silva-S²á e Sá-2 entregaram.",
         "[nome] e [nome] entregaram."),
        ("Quais informes do titular Ken\u00adji²Toda faltam?", "Kenji entregou o recibo.",
         "[nome] entregou o recibo."),
        ("Quais informes do titular Kenji faltam?", "Kenji To²da e Kenji ²Toda entregaram.",
         "[nome] e [nome] entregaram."),
        ("Quais informes faltam?", "O titular¹ Kenji entregou o recibo.", "O titular¹ [nome] entregou o recibo."),
        # a pista seguida de dois-pontos ou de abreviação abre o nome; só a linha nova corta
        ("Titular: Kenji Toda. Quais informes faltam?", "Toda entregou o recibo.",
         "[nome] entregou o recibo."),
        ("Quais informes da sra. Yumi Toda faltam?", "Toda entregou o recibo.",
         "[nome] entregou o recibo."),
        ("Quais informes do titular Kenji faltam?", "Kenji de² Toda entregou.", "[nome] de² [nome] entregou."),
    ],
)  # fmt: skip
def test_rodada_3b_vazamentos(pergunta: str, resposta: str, esperado: str) -> None:
    assert _todos_os_campos([pergunta], resposta) == {esperado}


@pytest.mark.parametrize(
    ("pergunta", "resposta"),
    [
        # a expressão exata com nota, o código com as letras do nome e o algarismo comum no meio
        ("Quais informes faltam?", "Conforme a Receita Federal², o prazo terminou."),
        ("Quais informes do titular Kenji Sá faltam?", "Vendeu B3SA3 em maio."),
        ("Quais informes do titular Ben Toda faltam?", "O W-8BEN e o W8BEN ficam."),
        # a linha nova corta a sigla e o nome, e a pista no fim da linha não abre nome
        ("Quais imóveis faltam em SP\nKenji Toda", "Em SP, faltam 2."),
        ("Informe do titular\nNo ano de 2025, quais faltam?", "No dossiê, 2 informes."),
        # a curta da classe fechada em minúsculas é a preposição
        ("Quais informes do titular Kenji No faltam?", "O dependente no exterior tem 1 conta."),
    ],
)  # fmt: skip
def test_rodada_3b_controles_como_no_dev(pergunta: str, resposta: str) -> None:
    assert _todos_os_campos([pergunta], resposta) == {resposta}


@pytest.mark.parametrize(
    ("pergunta", "gravada", "esperada"),
    [
        ("quais informes do titular kenji sá faltam?", "[nome]² sá entregou.", "[nome]² [nome] entregou."),
        ("Quais informes do titular Kenji faltam?", "[nome]² Toda entregou.", "[nome]² [nome] entregou."),
    ],
)  # fmt: skip
def test_rodada_3b_nota_ao_lado_do_nome_gravado(pergunta: str, gravada: str, esperada: str) -> None:
    """A nota entre o [nome] do retrato antigo e a palavra não separa o nome."""
    assert _citacao_relida(gravada, [pergunta]) == esperada


def test_rodada_3b_nota_circulada_no_titulo_e_no_resumo() -> None:
    pergunta = "quais informes do titular kenji lista\u2777 faltam?"
    novo = snapshot_publico("C", [_user(pergunta), _assistant("Nada.", [])])
    gravado = {"titulo": "Informes lista\u2777 faltam", "mensagens": [{"papel": "user",
               "conteudo": "Pergunta sobre informes, lista\u2777, faltam", "resumida": True,
               "criada_em": AGORA.isoformat(), "citacoes": []}]}  # fmt: skip
    antigo = retrato_vigente(gravado, [pergunta])

    for retrato in (novo, antigo):
        assert "lista" not in (retrato["titulo"] + retrato["mensagens"][0]["conteudo"]).casefold()


@pytest.mark.parametrize(
    ("pergunta", "resposta", "esperado"),
    [
        # a inicial com ponto não corta o nome (na pergunta e na resposta)
        ("Quais informes da titular Maria J. Sá faltam?", "Maria J. Sá entregou o recibo. Sá também.",
         "[nome]. [nome] entregou o recibo. [nome] também."),
        ("Quais informes da titular Maria J. Salvo faltam?", "Salvo entregou o recibo.",
         "[nome] entregou o recibo."),
        ("Quais informes do titular Kenji faltam?", "Kenji Y. Nakamura entregou o recibo.",
         "[nome]. [nome] entregou o recibo."),
        # a nota na pista abreviada, antes e depois do ponto e dos dois-pontos
        ("Quais informes faltam?", "A Sra¹. Yumi e a Sra.¹ Yumi entregaram.",
         "A Sra¹. [nome] e a Sra.¹ [nome] entregaram."),
        ("Quais informes faltam?", "O titular:¹ Kenji entregou o recibo.",
         "O titular:¹ [nome] entregou o recibo."),
        # a nota e o traço colados entre a palavra e a outra parte do nome
        ("Quais informes do titular Kenji faltam?", "Kenji ²-Toda entregou.", "[nome] entregou."),
        # a sigla atravessada por duas partículas, as aspas angulares e baixas, os circulados
        # de 10 em diante e a cadeia que parte do eco de nome próprio
        ("Quais informes de Yumi e da SÁ faltam?", "Sá entregou o recibo.", "[nome] entregou o recibo."),
        ("quais informes do titular kenji \u2039salvo\u203a faltam?", "Salvo entregou o recibo.",
         "[nome] entregou o recibo."),
        ("Quais informes de KENJI \u201aSÁ\u2018 faltam?", "Sá entregou o recibo.", "[nome] entregou o recibo."),
        ("Quais informes do titular Kenji faltam?", "Kenji\u277f entregou o recibo. Ken\u24ebji também.",
         "[nome] entregou o recibo. [nome] também."),
        ("Quais informes do titular Kenji\u2469 faltam?", "Kenji entregou o recibo.", "[nome] entregou o recibo."),
        ("Quais informes do titular kenji dois Toda faltam?", "Toda entregou o recibo.",
         "[nome] entregou o recibo."),
    ],
)  # fmt: skip
def test_rodada_3c_vazamentos(pergunta: str, resposta: str, esperado: str) -> None:
    assert _todos_os_campos([pergunta], resposta) == {esperado}


@pytest.mark.parametrize(
    ("pergunta", "resposta"),
    [
        # a pergunta em maiúsculas ou com Iniciais Maiúsculas não tira a sigla de solta
        ("QUAIS IMÓVEIS EM SP FALTAM?", "Em SP, faltam 2."),
        ("Quais Imóveis Em SP Estão Sem Escritura?", "O item “Apartamento em São Paulo/SP” está sem documento."),
        ("QUAIS INFORMES DA XP FALTAM?", "A XP já mandou."),
        # a sigla antes do nome não é eco de nome próprio
        ("Qual o CPF do Kenji?", "O CPF do titular confere com o informe."),
        ("Qual o CNPJ da Unimed?", "O CNPJ da fonte pagadora consta no informe."),
        ("A ME do Kenji enviou?", "A ME tem CNPJ ativo."),
        # a saudação depois de emoji, marcador de lista, reticências ou negrito fica
        ("👋 Oi Kenji, quais informes faltam?", "Oi! Faltam 2 informes."),
        ("- Oi Kenji, quais informes faltam?", "Oi! Faltam 2 informes."),
        ("Bom dia\u2026 Oi Kenji, quais informes faltam?", "Oi! Faltam 2 informes."),
        ("• Também Kenji tem informes?", "Também falta o recibo."),
        # o traço com espaço dos dois lados é separador; a letra do item não é inicial de nome
        ("Quais informes do titular Kenji faltam?", "[nome] - Toda entregou."),
        ("Quais informes faltam?", "Veja o item C. Faltam 2."),
    ],
)  # fmt: skip
def test_rodada_3c_controles_como_no_dev(pergunta: str, resposta: str) -> None:
    assert _todos_os_campos([pergunta], resposta) == {resposta}


@pytest.mark.parametrize(
    ("gravada", "esperada"),
    [
        ("[nome]²-Toda entregou.", "[nome] entregou."),
        ("[nome]²\u2013Toda entregou.", "[nome]²\u2013[nome] entregou."),
        ("[nome] ² ³ Toda entregou.", "[nome] ² ³ [nome] entregou."),
        ("O recibo de Toda-²[nome] chegou.", "O recibo de [nome] chegou."),
    ],
)  # fmt: skip
def test_rodada_3c_nota_e_traco_ao_lado_do_nome_gravado(gravada: str, esperada: str) -> None:
    assert _citacao_relida(gravada, ["Quais informes do titular Kenji faltam?"]) == esperada


def _conteudos(pergunta: str, resposta: str) -> tuple[str, str]:
    """O conteúdo da resposta no link novo e no retrato antigo relido."""
    novo = snapshot_publico("Conversa", [_user(pergunta), _assistant(resposta, [])])["mensagens"][
        -1
    ]
    gravado = {"titulo": "C", "mensagens": [{"papel": "assistant", "conteudo": resposta,
               "resumida": False, "criada_em": AGORA.isoformat(), "citacoes": []}]}  # fmt: skip
    antigo = retrato_vigente(gravado, [pergunta])["mensagens"][0]
    return str(novo["conteudo"]), str(antigo["conteudo"])


@pytest.mark.parametrize(
    ("nome", "resposta"),
    [
        ("kenji dois", "**Kenji**Dois entregou."),
        ("kenji oi", "**Kenji**Oi entregou."),
        ("Li Sá", "**Li**Sá entregou."),
        ("Yumi Maria Sá", "**Yumi**Maria**Sá** entregou."),
        ("Kenji Sá", "**Kenji**Sá entregou."),
        ("Kenji de Toda", "**Kenji**deToda entregou."),
    ],
)
def test_rodada_3_nome_colado_pela_formatacao(nome: str, resposta: str) -> None:
    """O nome colado pela formatação, com todas as partes vindas da pergunta, sai em toda
    leitura: as partes contíguas das duas classes do eco, juntas de 2 a 6, também as de 2 letras
    (rodada dirigida 3 do PR #297, decisão do Maestro na #272)."""
    pergunta = f"Quais informes do titular {nome} faltam?"

    assert _conteudos(pergunta, resposta) == ("[nome] entregou.", "[nome] entregou.")
    for saida in _todos_os_campos([pergunta], resposta):
        assert not {p for p in nome.replace("de ", "").split() if p.casefold() in saida.casefold()}


@pytest.mark.parametrize(
    ("pergunta", "resposta", "esperado"),
    [
        # o seletor de variação é transparente (decisão do Maestro na #272): na pergunta, não corta
        # o nome, e a forma limpa da resposta sai
        ("Quais informes do titular Ken\ufe0fji faltam?", "Kenji entregou o recibo.", "[nome] entregou o recibo."),
        ("Quais informes do titular Ken\U000e0100ji faltam?", "Kenji entregou o recibo.",
         "[nome] entregou o recibo."),
        ("Quais informes do titular Ken\u034fji faltam?", "Kenji entregou o recibo.", "[nome] entregou o recibo."),
        # e o inverso: a pergunta limpa, o seletor na resposta
        ("Quais informes do titular Kenji faltam?", "Ken\ufe0fji entregou o recibo. Kenji\ufe0e também.",
         "[nome] entregou o recibo. [nome]\ufe0e também."),
        ("Quais informes do titular Kenji faltam?", "Ken\U000e01efji entregou o recibo.",
         "[nome] entregou o recibo."),
        ("Quais informes do titular Kenji faltam?", "Kenji\ufe0f Toda entregou.",
         "[nome]\ufe0f [nome] entregou."),
        ("quais informes do titular kenji dois faltam?", "Do\ufe0fis entregou o recibo.",
         "[nome] entregou o recibo."),
        # o emoji com seletor, fora do nome, fica
        ("Quais informes do titular Kenji faltam?", "O emoji \u2764\ufe0f fica. Ok\ufe0f.",
         "O emoji \u2764\ufe0f fica. Ok\ufe0f."),
    ],
)  # fmt: skip
def test_rodada_3_seletor_de_variacao_e_transparente(
    pergunta: str, resposta: str, esperado: str
) -> None:
    assert _todos_os_campos([pergunta], resposta) == {esperado}


def test_rodada_3_seletor_de_variacao_no_titulo_e_no_resumo_antigos() -> None:
    gravado = {"titulo": "Informes Ken\ufe0fji faltam", "mensagens": [{"papel": "user",
               "conteudo": "Pergunta sobre informes, Ken\ufe0fji, faltam", "resumida": True,
               "criada_em": AGORA.isoformat(), "citacoes": []}]}  # fmt: skip

    lido = retrato_vigente(gravado, ["Quais informes do titular Kenji faltam?"])

    assert "Ken" not in lido["titulo"] + lido["mensagens"][0]["conteudo"]


@pytest.mark.parametrize(
    ("perguntas", "resposta"),
    [
        # a palavra colada se decompõe em partes do nome da conversa: sem a do meio, em outra
        # ordem, de perguntas diferentes, com a parte da composta e sem a elisão
        (["Quais informes do titular Kenji Hiroshi Nakamura faltam?"], "**Kenji**Nakamura entregou."),
        (["Quais informes da titular Maria J. Sá faltam?"], "**Maria**Sá entregou."),
        (["Quais informes do titular Kenji Toda faltam?"], "**Toda**Kenji entregou."),
        (["Quais informes do titular Kenji faltam?", "E os do titular Nakamura?"],
         "**Kenji**Nakamura entregou."),
        (["Quais informes do titular Kenji Silva-Toda faltam?"], "**Kenji**Silva entregou."),
        (["Quais informes da titular Yumi d'Ávila faltam?"], "**Yumi**Ávila entregou."),
    ],
)  # fmt: skip
def test_rodada_3_nome_colado_em_qualquer_ordem(perguntas: list[str], resposta: str) -> None:
    novo = snapshot_publico("C", [*(_user(p) for p in perguntas), _assistant(resposta, [])])
    gravado = {"titulo": "C", "mensagens": [{"papel": "assistant", "conteudo": resposta,
               "resumida": False, "criada_em": AGORA.isoformat(), "citacoes": []}]}  # fmt: skip
    antigo = retrato_vigente(gravado, perguntas)

    for retrato in (novo, antigo):
        assert retrato["mensagens"][-1]["conteudo"] == "[nome] entregou."


@pytest.mark.parametrize(
    ("pergunta", "resposta"),
    [
        # a inicial, a sigla solta e o artigo de 1 letra não colam ("D. A." não dá "da")
        ("Quais informes do titular D. A. Ferreira faltam?", "Falta o informe da fonte pagadora."),
        ("Quais imóveis em PA e GO faltam?", "O IPTU foi pago."),
        ("O TITULAR KENJI COM O FILHO TEM PLANO DE SAÚDE?", "Veja como declarar."),
        # o emoji de informação com seletor, colado ao nome, fica
        ("Quais informes do titular Kenji Toda faltam?", "Veja \u2139\ufe0f e o resto."),
    ],
)  # fmt: skip
def test_rodada_3_controles_da_rodada_dirigida(pergunta: str, resposta: str) -> None:
    assert _todos_os_campos([pergunta], resposta) == {resposta}


@pytest.mark.parametrize(
    ("pergunta", "resposta", "esperado"),
    [
        # o seletor fora da palavra: o emoji fica e o nome sai; o algarismo do fim sai mesmo com
        # o seletor; o seletor também separa na pergunta; no começo da palavra, depois do hífen,
        # entre a pista e o nome e ao lado do [nome] gravado
        ("Quais informes do titular Kenji faltam?", "\u2139\ufe0fKenji entregou o recibo.",
         "\u2139\ufe0f[nome] entregou o recibo."),
        ("Quais informes do titular Kenji Toda faltam?", "\u2139\ufe0fKenji-Toda tem 2 informes.",
         "\u2139\ufe0f[nome] tem 2 informes."),
        ("Quais informes do titular Kenji faltam?", "Kenji2\ufe0f entregou o recibo.",
         "[nome]\ufe0f entregou o recibo."),
        ("Quais informes do titular Kenji\ufe0fNakamura faltam?", "Nakamura entregou o recibo.",
         "[nome] entregou o recibo."),
        ("Quais informes do titular Kenji faltam?", "Kenji \ufe0fToda entregou o recibo.",
         "[nome] \ufe0f[nome] entregou o recibo."),
        ("Quais informes do titular Kenji Sá faltam?", "Kenji-\ufe0fsá entregou o recibo.",
         "[nome] entregou o recibo."),
        ("Quais informes faltam?", "O titular:\ufe0f Kenji entregou o recibo.",
         "O titular:\ufe0f [nome] entregou o recibo."),
    ],
)  # fmt: skip
def test_rodada_3_seletor_fora_da_palavra(pergunta: str, resposta: str, esperado: str) -> None:
    assert _todos_os_campos([pergunta], resposta) == {esperado}


def test_rodada_3_seletor_ao_lado_do_nome_gravado() -> None:
    assert _citacao_relida(
        "[nome]\ufe0f Nakamura entregou.", ["Quais informes do titular Kenji faltam?"]
    ) == ("[nome]\ufe0f [nome] entregou.")
