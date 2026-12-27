"""Ecos de nome que vazavam e o vocabulário do domínio no retrato público (#207).

Dados da sonda do Farol no merge do #194 (comentário na #207), tudo sintético: (A) 20 perguntas
sem nome de pessoa com a MESMA resposta, (B) dez controles e (C) as grafias que saíam em claro.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

import pytest
import yaml

from irpf_ai.api.publico import (
    _PALAVRA,
    VOCABULARIO_DO_DOMINIO,
    _canonico,
    _ecos_de_nome,
    _normal,
    _siglas_literais,
    _termos_do_dominio,
    retrato_vigente,
    snapshot_publico,
)
from tests.unit.test_nao_nomes import NOMES_DE_PESSOA, NOMES_DO_GRAFO1, SEED

AGORA = datetime(2026, 12, 23, tzinfo=UTC)


def _u(texto: str) -> dict[str, Any]:
    return {"papel": "user", "conteudo": texto, "criada_em": AGORA, "resultado": None}


def _a(texto: str, citacoes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    citacoes = (
        citacoes
        if citacoes is not None
        else [{"ref": "Documento:x", "label": "Documento", "texto": texto}]
    )
    return {"papel": "assistant", "conteudo": texto, "criada_em": AGORA,
            "resultado": {"citations": citacoes}}  # fmt: skip


def _retrato(pergunta: str, resposta: str) -> tuple[str, str]:
    """(conteúdo, texto da citação) do retrato público da resposta."""
    mensagem = snapshot_publico("Conversa", [_u(pergunta), _a(resposta)])["mensagens"][-1]
    return mensagem["conteudo"], mensagem["citacoes"][0]["texto"]


# ------------ (A) 20 perguntas sem nome de pessoa: a resposta sai INTACTA

RESPOSTA_A = (
    "O DARF do IRPF de 2025 foi pago; o IRRF consta no informe. A Receita Federal exige o GCAP "
    "para o Ganho de Capital. O Carnê-Leão e o Imposto de Renda seguem o Manual; a Declaração "
    "de Ajuste traz Bens e Direitos, Dívidas e Ônus, Rendimentos Isentos e a Renda Variável. O "
    "Dossiê tem Informe de Rendimentos, Fontes Pagadoras e Pagamentos Efetuados."
)
PERGUNTAS_A = [
    "O DARF do IRPF entra no TI-IMOVEL do CT-001?",
    "O DARF do Carnê-Leão foi pago?",
    "O IRRF do Informe de Rendimentos confere com o DARF?",
    "Qual a diferença entre o Carnê-Leão e o DARF?",
    "O GCAP do Ganho de Capital foi entregue?",
    "A Declaração de Ajuste Anual tem Bens e Direitos?",
    "O Imposto de Renda Retido na Fonte entra em Pagamentos Efetuados?",
    "Quais Informes de Rendimentos faltam?",
    "A Receita Federal exige o DARF da Renda Variável?",
    "O Dossiê do Contribuinte tem Dívidas e Ônus?",
    "O que diz o Manual da Receita sobre Rendimentos Isentos?",
    "Quais documentos do Dossiê SINT-CT-004 faltam?",
    "O DARF 0190 do Carnê-Leão de Janeiro foi pago?",
    "A V03 confere o DARF com a Relação de DARFs?",
    "Quais tipos de ativo existem e quais contribuintes os usam?",
    "Quais são as fontes pagadoras do titular?",
    "O e-CAC mostra o DARF do IRPF de 2025?",
    "Onde entra o Plano de Saúde na Declaração?",
    "O Banco do Brasil enviou o Informe?",
    "A Caixa Econômica Federal enviou o Informe de Rendimentos?",
]


@pytest.mark.parametrize("pergunta", PERGUNTAS_A)
def test_conversa_sem_nome_de_pessoa_sai_intacta(pergunta: str) -> None:
    snapshot = snapshot_publico("Conversa", [_u(pergunta), _a(RESPOSTA_A, [])])

    assert snapshot["mensagens"][-1]["conteudo"] == RESPOSTA_A


# ------------ (B) controles: saem iguais à resposta, menos o da V14

CONTROLES_B = [
    ("Que documentos preciso para financiamento?",
     "Para o financiamento: TD-CONTRATO-FINANCIAMENTO e TD-EXTRATO-DIVIDA. Duas salas e três "
     "casas têm seguro."),
    ("Quais são as fontes pagadoras do titular?",
     "As fontes pagadoras do titular são 2. Fontes Pagadoras: 2."),
    ("O DARF do IRPF entra no TI-IMOVEL do CT-001?",
     "O DARF do IRPF não entra no TI-IMOVEL do CT-001."),
    ("O que a Receita Federal exige para Ganho de Capital?",
     "A Receita Federal exige o GCAP para Ganho de Capital."),
    ("Quais são os três dossiês mais complexos?",
     "Os três dossiês mais complexos são SINT-CT-004, SINT-CT-006 e SINT-CT-002."),
    ("Quais tipos de ativo existem e quais contribuintes os usam?",
     "Existem 8 tipos de ativo: imóvel, ações em custódia, conta e aplicação."),
    ("Quais documentos faltam no CT-004?",
     "No CT-004 faltam TD-MATRICULA e TD-IPTU do TI-IMOVEL."),
    ("O que falta de DARF?", "Falta o DARF 0190 de 2025."),
    ("Qual o prazo do Imposto de Renda?",
     "O prazo do Imposto de Renda é o da Receita Federal."),
]  # fmt: skip


@pytest.mark.parametrize(("pergunta", "resposta"), CONTROLES_B)
def test_controle_da_sonda_sai_igual(pergunta: str, resposta: str) -> None:
    assert _retrato(pergunta, resposta) == (resposta, resposta)


def test_verbo_comum_do_vocabulario_das_respostas_nao_vira_eco() -> None:
    """O da V14: "confere" está no `vocabulario_das_respostas` (#272). Fora da posição de nome,
    a palavra da pergunta não vira eco (antes, a regra estrita do ADR 0013 a mascarava)."""
    resposta = "A V14 confere os lucros de controladas no exterior."

    assert _retrato("O que a V14 confere?", resposta) == (resposta, resposta)


def test_verbo_fora_do_vocabulario_que_a_pergunta_trouxe_continua_eco() -> None:
    """A regra estrita continua para a palavra que as respostas não usam: "entregou" é eco."""
    esperado = "O contribuinte [nome] o informe."

    assert _retrato("Quem entregou o informe?", "O contribuinte entregou o informe.") == (
        esperado,
        esperado,
    )


# ------------ (C) as grafias que saíam em claro

GRAFIAS_C = [
    # parte de 2 letras ao lado de outra parte do nome
    ("Quais informes do titular Fulano Sá faltam?", "Não encontrei “fulano sá” nos dossiês.",
     "Não encontrei “[nome]” nos dossiês."),
    ("Quais informes do titular Fulano Sá faltam?", "O titular Fulano Sá tem 2 informes.",
     "O titular [nome] tem 2 informes."),
    # elisão colada, sem apóstrofo
    ("Quais informes do titular Fulano d'Ávila faltam?",
     "Não encontrei “fulano davila” nos dossiês.", "Não encontrei “[nome]” nos dossiês."),
    # nome com hífen escrito junto
    ("Quais informes da titular Fúlvia-Marisol Quevedo faltam?",
     "Não encontrei “fulviamarisol quevedo” nos dossiês.", "Não encontrei “[nome]” nos dossiês."),
]  # fmt: skip


@pytest.mark.parametrize(("pergunta", "resposta", "esperado"), GRAFIAS_C)
def test_grafia_que_vazava_sai_mascarada(pergunta: str, resposta: str, esperado: str) -> None:
    assert _retrato(pergunta, resposta) == (esperado, esperado)


@pytest.mark.parametrize(
    ("resposta", "esperado"),
    [
        # depois de pista de pessoa, sai
        ("O titular sá tem 2 informes.", "O titular [nome] tem 2 informes."),
        # sozinha e sem pista, fica (senão "de" e "da" também sairiam)
        ("Não sei se sá é o termo.", "Não sei se sá é o termo."),
    ],
)
def test_parte_de_duas_letras(resposta: str, esperado: str) -> None:
    assert _retrato("Quais informes do titular Fulano Sá faltam?", resposta)[0] == esperado


def test_parte_de_duas_letras_ao_lado_de_nome_gravado_sai_na_releitura() -> None:
    gravado = {"titulo": "Informes", "mensagens": [
        {"papel": "assistant", "conteudo": "Não encontrei “[nome] sá” nos dossiês.",
         "resumida": False, "criada_em": AGORA.isoformat(), "citacoes": []}]}  # fmt: skip

    lido = retrato_vigente(gravado, ["Quais informes do titular Fulano Sá faltam?"])

    assert lido["mensagens"][0]["conteudo"] == "Não encontrei “[nome]” nos dossiês."


# ------------ o vocabulário do domínio


@pytest.mark.parametrize(
    ("resposta", "esperado"),
    [
        ("Faltam as fontes pagadoras.", "Faltam as [nome] pagadoras."),
        # com maiúscula, a palavra que sobra ao lado do [nome] também sai (como na releitura)
        ("Faltam as Fontes Pagadoras.", "Faltam as [nome]."),
    ],
)
def test_termo_do_dominio_nao_protege_do_eco_de_nome(resposta: str, esperado: str) -> None:
    """Alguém na conversa se chama Fontes: o eco sai também dentro do termo do domínio (ADR
    0013, regra estrita). O domínio impede que o termo VIRE eco, não que o eco saia."""
    conteudo, _ = _retrato("Quais informes da titular Custódia Fontes faltam?", resposta)

    assert conteudo == esperado


def test_termo_de_uma_palavra_do_dominio_nao_e_nome_de_pessoa() -> None:
    """Termo de uma palavra que também fosse nome ("Leão") deixaria de ser mascarado: nenhum
    nome ou sobrenome comum entra como termo de uma palavra ("Leão" só em "Carnê-Leão")."""
    uma_palavra = {t[0] for t in _termos_do_dominio() if len(t) == 1}

    assert uma_palavra & set(NOMES_DE_PESSOA.split()) == set()


def test_vocabulario_do_dominio_e_versionado_e_cada_termo_e_lido() -> None:
    dados = yaml.safe_load(VOCABULARIO_DO_DOMINIO.read_text(encoding="utf-8"))

    assert dados["versao"]
    for chave in ("orgaos", "termos"):
        assert dados[chave], chave
        for termo in dados[chave]:
            tupla = tuple(_normal(p) for p in _PALAVRA.findall(_canonico(str(termo))))
            assert tupla in _termos_do_dominio(), termo
    assert dados["siglas"]
    assert {str(s) for s in dados["siglas"]} <= _siglas_literais()


def _nomes_e_codigos_do_seed() -> list[str]:
    textos = []
    for arquivo, chave in NOMES_DO_GRAFO1:
        for item in yaml.safe_load((SEED / arquivo).read_text(encoding="utf-8"))[chave]:
            textos += [t for t in (item["nome"], item.get("codigo")) if t]
    return textos


@pytest.mark.parametrize("molde", ["{}", "Sobre {}.", "O {} do dossiê.", "Qual o {}?"])
def test_nome_e_codigo_do_seed_nunca_viram_eco_de_nome(molde: str) -> None:
    """Critério (2) da #207: os nomes e códigos de TipoDocumento, TipoItem e Verificacao do seed
    nunca são eco de nome, nem cortados pela pergunta em trechos de uma palavra ("Doador" e
    "donatário", que o sinal de vezes separa) ou antes de número ("Rendimentos totais acima de R$ 600 mil"). Ao mudar o seed,
    este teste diz o que falta no vocabulário."""
    com_eco = {}
    for texto in _nomes_e_codigos_do_seed():
        ecos = _ecos_de_nome([molde.format(texto)])
        if ecos.desconhecidas or ecos.do_vocabulario or ecos.curtas:
            com_eco[texto] = sorted(ecos.desconhecidas | ecos.do_vocabulario | ecos.curtas)

    assert com_eco == {}


# ------------ rodada 1 do Lince no PR #245 (nos dois retratos, no título e na citação)


def _todos_os_campos(pergunta: str, resposta: str) -> list[str]:
    """Conteúdo e texto da citação do retrato novo; título, conteúdo e texto da citação do
    legado relido (o caso cru gravado em todos os campos). O título do retrato novo sai do
    assunto da pergunta, não da resposta."""
    novo = snapshot_publico(resposta, [_u(pergunta), _a(resposta)])
    gravado = {"titulo": resposta, "mensagens": [
        {"papel": "assistant", "conteudo": resposta, "resumida": False,
         "criada_em": AGORA.isoformat(),
         "citacoes": [{"ref": "Documento:x", "label": "Documento", "texto": resposta,
                       "status": None}]}]}  # fmt: skip
    lido = retrato_vigente(gravado, [pergunta])
    do_novo, do_lido = novo["mensagens"][-1], lido["mensagens"][-1]
    return [do_novo["conteudo"], do_novo["citacoes"][0]["texto"], lido["titulo"],
            do_lido["conteudo"], do_lido["citacoes"][0]["texto"]]  # fmt: skip


_CURTA_EM_CLARO = re.compile(r"(?<![^\W\d_])s[aá](?![^\W\d_])", re.IGNORECASE)


@pytest.mark.parametrize(
    ("pergunta", "resposta", "esperado"),
    [
        # a parte curta e a elisão colada de cada parte da composta
        ("Informes do titular d'Ávila-Sá?",
         "Não encontrei “davila sa” nos dossiês.", "Não encontrei “[nome]” nos dossiês."),
        ("Informes do titular d'Ávila-Sá?",
         "O titular sa tem 2 informes.", "O titular [nome] tem 2 informes."),
        # os dois sentidos do hífen, com e sem acento
        ("Informes do titular Fulano-Sá?",
         "Não encontrei “fulano sá” nos dossiês.", "Não encontrei “[nome]” nos dossiês."),
        ("Informes do titular Fulano-Sá?",
         "O titular sa tem 2 informes.", "O titular [nome] tem 2 informes."),
        ("Informes do titular Sá-Fulano?",
         "Não encontrei “sa fulano” nos dossiês.", "Não encontrei “[nome]” nos dossiês."),
        ("Informes do titular Sa-Fulano?",
         "O titular sá tem 2 informes.", "O titular [nome] tem 2 informes."),
    ],
)  # fmt: skip
def test_parte_curta_e_elisao_de_cada_parte_da_composta(
    pergunta: str, resposta: str, esperado: str
) -> None:
    conteudo, citacao = _retrato(pergunta, resposta)

    assert (conteudo, citacao) == (esperado, esperado)
    assert not [c for c in _todos_os_campos(pergunta, resposta) if _CURTA_EM_CLARO.search(c)]


@pytest.mark.parametrize(
    "resposta",
    [
        "Não encontrei “[nome]sa” nos dossiês.",
        "Não encontrei “sa[nome]” nos dossiês.",
        "Não encontrei “[nome]\u2011sá” nos dossiês.",
        "Não encontrei “[nome] \u2014 sá” nos dossiês.",
        "Não encontrei “fulano\u2014sá” nos dossiês.",
        "Não encontrei “sá\u2013fulano” nos dossiês.",
        "Não encontrei “fulano de sá” nos dossiês.",
        "Não encontrei “[nome] de sá” nos dossiês.",
    ],
)
def test_parte_curta_colada_ou_com_delimitador_de_nome_sai(resposta: str) -> None:
    """Regra 1 do ADR 0013 na vizinhança da parte curta: o [nome] colado e os delimitadores de
    nome (hífen, U+2011, meia-risca, travessão, crase), nos dois sentidos, e o conectivo."""
    campos = _todos_os_campos("Quais informes do titular Fulano Sá faltam?", resposta)

    assert not [c for c in campos if _CURTA_EM_CLARO.search(c)], campos


def test_parte_curta_sozinha_fica_nos_dois_retratos() -> None:
    campos = _todos_os_campos(
        "Quais informes do titular Fulano Sá faltam?", "Não sei se sá é o termo."
    )

    assert campos == ["Não sei se sá é o termo."] * 5


@pytest.mark.parametrize(
    ("pergunta", "resposta"),
    [
        ("O que diz o Manual da Receita Federal?", "A Receita Federal exige o DARF."),
        ("O Informe de Rendimentos Isentos chegou?", "Os Rendimentos Isentos constam no informe."),
    ],
)
def test_expressoes_exatas_sobrepostas_cobrem_a_uniao(pergunta: str, resposta: str) -> None:
    """ "Manual da Receita" e "Receita Federal" se cruzam: cada início conta (a união), e
    nenhuma palavra do vocabulário vira eco."""
    assert _todos_os_campos(pergunta, resposta) == [resposta] * 5


# ------------ rodada 2 do Lince no PR #245: duas partes curtas lado a lado

NOMES_CURTOS = [("Li", "Sá"), ("Wu", "Li"), ("Lu", "Sá")]
SEPARADORES_CURTOS = [" ", "-", "\u2010", "\u2011", "\u2013", "\u2014", " \u2014 ", "`", " de "]


@pytest.mark.parametrize("separador", SEPARADORES_CURTOS)
@pytest.mark.parametrize("ordem", ["direta", "inversa"])
@pytest.mark.parametrize("nome", NOMES_CURTOS)
def test_duas_partes_curtas_lado_a_lado_saem(
    nome: tuple[str, str], ordem: str, separador: str
) -> None:
    """Uma curta inicia a máscara da outra (também no composto pelo hífen, que sai inteiro),
    nos dois retratos, no título relido e na citação, em minúsculas e com maiúscula inicial."""
    primeira, segunda = nome if ordem == "direta" else nome[::-1]
    pergunta = f"Quais informes do titular {nome[0]} {nome[1]} faltam?"
    partes = {_normal(p) for p in nome}
    for grafia in (str.lower, str.title):
        resposta = f"Não encontrei “{grafia(primeira)}{separador}{grafia(segunda)}” nos dossiês."
        for campo in _todos_os_campos(pergunta, resposta):
            sobra = {_normal(p) for p in _PALAVRA.findall(_canonico(campo))} & partes
            assert not sobra, (resposta, campo)


@pytest.mark.parametrize("resposta", ["Não sei se sá é o termo.", "Não sei se li o termo."])
def test_curta_sozinha_continua_em_claro(resposta: str) -> None:
    assert _todos_os_campos("Quais informes do titular Li Sá faltam?", resposta) == [resposta] * 5


# ------------ regressão do Farol no PR #245 (DOI): o eco de nome vence; sigla só em maiúsculas

KENJI = "Quais informes do titular Kenji Doi faltam?"


def test_sobrenome_igual_a_sigla_e_eco_e_sai_nos_dois_retratos() -> None:
    campos = _todos_os_campos(KENJI, "O titular Kenji Doi tem 2 informes.")

    assert campos == ["O titular [nome] tem 2 informes."] * 5


@pytest.mark.parametrize(
    ("pergunta", "esperado"),
    [
        # conversa sem esse nome: a sigla em maiúsculas é protegida
        ("Quais documentos do imóvel faltam?", "A DOI do imóvel foi entregue."),
        # conversa com Doi: o eco vence, também em maiúsculas
        (KENJI, "A [nome] do imóvel foi entregue."),
    ],
)
def test_sigla_em_maiusculas_protege_menos_contra_o_eco(pergunta: str, esperado: str) -> None:
    assert _todos_os_campos(pergunta, "A DOI do imóvel foi entregue.") == [esperado] * 5


def _termos_de_uma_palavra() -> list[str]:
    dados = yaml.safe_load(VOCABULARIO_DO_DOMINIO.read_text(encoding="utf-8"))
    return sorted(
        {str(t) for chave in ("siglas", "termos") for t in dados[chave] if " " not in str(t)}
    )


# Como no dev: B3 tem algarismo (nome não tem), e CPF e CNPJ são o rótulo do documento.
_FORA_COMO_NO_DEV = {"B3", "CNPJ", "CPF"}


@pytest.mark.parametrize(
    "termo", [t for t in _termos_de_uma_palavra() if t not in _FORA_COMO_NO_DEV]
)
def test_sobrenome_igual_a_termo_de_uma_palavra_sai(termo: str) -> None:
    """Medição do Farol: com um sobrenome igual a um termo de uma palavra do vocabulário, o nome
    sai inteiro (o vocabulário só protege o que NÃO é eco de nome)."""
    sobrenome = termo if not termo.isupper() else termo.title()
    pergunta = f"Quais informes do titular Kenji {sobrenome} faltam?"

    campos = _todos_os_campos(pergunta, f"O titular Kenji {sobrenome} consta.")

    assert campos == ["O titular [nome] consta."] * 5, sobrenome


@pytest.mark.parametrize("grafia", ["DÓI", "DO\u0301I", "DÔI"])
def test_sigla_so_na_grafia_literal_sem_pista(grafia: str) -> None:
    """Rodada do Lince em 26708f8: a sigla é a grafia LITERAL em maiúsculas, com acento (DOI;
    DÓI não é). Sem a pista "titular", que recomporia o eco, a palavra acentuada é nome e o
    sobrenome Doi sai nos cinco campos, como no dev."""
    campos = _todos_os_campos(
        f"Quais bens de {grafia} constam?", "Não encontrei “Doi” nos dossiês."
    )

    assert campos == ["Não encontrei “[nome]” nos dossiês."] * 5
