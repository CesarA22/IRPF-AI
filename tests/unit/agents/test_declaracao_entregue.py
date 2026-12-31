"""Ferramenta da declaração entregue (#353): só dados sintéticos e leitor falso."""

from typing import Any

import pytest

from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.router import RECORTE_SEM_SUPORTE, rotear
from irpf_ai.agents.answer.routes.ferramentas import FERRAMENTAS
from irpf_ai.agents.answer.routes.ferramentas.declaracao import comparar
from irpf_ai.agents.answer.routes.tools import ParametroInvalidoError, ResultadoFerramenta
from tests.unit.agents.test_contexto import LeitorFalso

DOC = "a" * 64


def _bem(sufixo: str, anterior: float, atual: float, pais: str = "BR") -> dict[str, Any]:
    iid = f"CT-901/v/bem/{sufixo}"
    return {"id": iid, "identificador": f"Bem fictício {sufixo}", "grupo": "01", "codigo": "11",
            "pais": pais,
            "saldos": [{"id": f"{iid}/saldo/2024-12-31", "data": "2024-12-31", "valor": anterior},
                       {"id": f"{iid}/saldo/2025-12-31", "data": "2025-12-31", "valor": atual}]}  # fmt: skip


def _linha(registros: list[dict[str, Any]], dossie: str = "CT-901") -> dict[str, Any]:
    return {"dossie": dossie, "ano_calendario": 2025, "documento": DOC, "registros": registros}


async def _rodar(linha: dict[str, Any] | None, **params: Any) -> ResultadoFerramenta:
    consultas = Consultas(LeitorFalso([linha] if linha else []), timeout_s=1.0)
    return await FERRAMENTAS["declaracao_entregue"].rodar(consultas, {"dossie": "CT-901", **params})


async def test_bens_somam_os_saldos_em_codigo_e_citam_dossie_documento_item_e_saldo() -> None:
    r = await _rodar(_linha([_bem("b", 100.5, 200.25), _bem("a", 1000.0, 1500.0, pais="US")]))

    assert [f.texto for f in r.fatos] == [
        "Na declaração entregue do dossiê CT-901, há 2 bens e direitos, com total de "
        "R$ 1.700,25 em 31/12/2025 (R$ 1.100,50 em 31/12/2024).",
        "No dossiê CT-901, “Bem fictício a” (grupo 01, código 11; no exterior (US)): "
        "R$ 1.000,00 em 31/12/2024 e R$ 1.500,00 em 31/12/2025.",
        "No dossiê CT-901, “Bem fictício b” (grupo 01, código 11; no Brasil): R$ 100,50 em "
        "31/12/2024 e R$ 200,25 em 31/12/2025.",
    ]
    assert r.fatos[0].citacoes == ["Consulta:1", "Dossie:CT-901", f"Documento:{DOC}"]
    assert r.fatos[1].citacoes == [
        "Consulta:1", "Dossie:CT-901", f"Documento:{DOC}", "ItemPatrimonial:CT-901/v/bem/a",
        "Saldo:CT-901/v/bem/a/saldo/2024-12-31", "Saldo:CT-901/v/bem/a/saldo/2025-12-31",
    ]  # fmt: skip
    assert r.tabelas[0].linhas[0][-2:] == ["R$ 1.000,00", "R$ 1.500,00"]
    assert r.dossie is not None
    assert r.dossie.ano == 2025


async def test_filtros_vao_ao_cypher_como_parametros() -> None:
    leitor = LeitorFalso([_linha([])])
    consultas = Consultas(leitor, timeout_s=1.0)

    r = await FERRAMENTAS["declaracao_entregue"].rodar(
        consultas, {"dossie": "ct-901", "quadro": "bens", "codigo": "11", "exterior": True}
    )

    assert leitor.chamadas[0][1] == {"dossie": "CT-901", "natureza": "ativo", "codigo": "11",
                                     "exterior": True}  # fmt: skip
    # Sem registro, a falta é a resposta, citada no dossiê e no documento.
    assert [f.texto for f in r.fatos] == [
        "Na declaração entregue do dossiê CT-901, não há bens e direitos de código 11 no exterior."
    ]


async def test_rendimentos_e_pagamentos_com_totais_e_beneficiario_pseudonimizado() -> None:
    rendimentos = [{"id": "f1", "valor": 5000.0, "imposto": 500.5, "contraparte": "Empresa Fictícia"},
                   {"id": "f2", "valor": 1000.0, "imposto": None, "contraparte": None}]  # fmt: skip
    r = await _rodar(_linha(rendimentos), quadro="rendimentos")
    assert [f.texto for f in r.fatos] == [
        "Na declaração entregue do dossiê CT-901, há 2 rendimentos tributáveis recebidos de pessoa "
        "jurídica, com total de R$ 6.000,00.",
        "No dossiê CT-901, rendimento de “Empresa Fictícia”: R$ 5.000,00, com imposto retido de "
        "R$ 500,50.",
        # Imposto ausente não vira zero: some da frase, e o total do imposto não sai.
        "No dossiê CT-901, rendimento de fonte sem nome: R$ 1.000,00.",
    ]

    pagamentos = [{"id": "p1", "codigo": "10", "valor": 300.0, "parcela_nao_dedutivel": 50.0,
                   "pessoa_fisica": True}]  # fmt: skip
    r = await _rodar(_linha(pagamentos), quadro="pagamentos")
    assert r.fatos[1].texto == (
        "No dossiê CT-901, pagamento de código 10 a pessoa física (pseudonimizada): R$ 300,00, com "
        "parcela não dedutível de R$ 50,00."
    )
    assert r.fatos[1].citacoes[-1] == "FatoFiscal:p1"


async def test_dependentes_citam_a_pessoa() -> None:
    r = await _rodar(
        _linha([{"id": "h" * 64, "rotulo": "CT-901/DEPENDENTE-1", "codigo_relacao": "21"}]),
        quadro="dependentes",
    )
    assert [f.texto for f in r.fatos] == [
        "Na declaração entregue do dossiê CT-901, há 1 dependente.",
        "No dossiê CT-901, dependente CT-901/DEPENDENTE-1 (código de relação 21).",
    ]
    assert r.fatos[1].citacoes[-1] == f"PessoaFisica:{'h' * 64}"


@pytest.mark.parametrize(
    ("linha", "motivo"),
    [
        (None, "o dossiê CT-901 não está no Grafo 2"),
        ({"dossie": "CT-901", "ano_calendario": 2025, "documento": None, "registros": []},
         "o dossiê CT-901 não tem a declaração entregue no Grafo 2"),
    ],
)  # fmt: skip
async def test_sem_dossie_ou_sem_declaracao_abstem_com_motivo(
    linha: dict[str, Any] | None, motivo: str
) -> None:
    r = await _rodar(linha)
    assert (r.vazio, r.vazio_motivo, r.dossie) == (True, motivo, None)


@pytest.mark.parametrize(
    "params",
    [{"quadro": "rendimentos", "exterior": True}, {"quadro": "dependentes", "codigo": "10"},
     {"quadro": "bens", "codigo": "1"}, {"quadro": "outro"}],
)  # fmt: skip
async def test_filtro_que_nao_vale_para_o_quadro_e_parametro_invalido(
    params: dict[str, Any],
) -> None:
    with pytest.raises(ParametroInvalidoError):
        await _rodar(_linha([]), **params)


async def test_comparacao_ordena_em_codigo_e_nao_passa_pelo_modelo() -> None:
    menor = await _rodar(_linha([_bem("a", 1.0, 10.0)]))
    consultas = Consultas(LeitorFalso([_linha([_bem("b", 1.0, 99.0)], "CT-902")]), timeout_s=1.0)
    maior = await FERRAMENTAS["declaracao_entregue"].rodar(consultas, {"dossie": "CT-902"})

    r = comparar([menor, maior], "bens")

    assert r.fatos[0].texto == (
        "Comparação de bens e direitos nas declarações entregues, do maior para o menor (saldo em "
        "31/12 do ano-calendário de cada dossiê): CT-902, R$ 99,00 em 1 bem ou direito; CT-901, "
        "R$ 10,00 em 1 bem ou direito."
    )
    assert r.fatos[0].explicavel is False
    assert r.abre_com_aviso
    assert {"Dossie:CT-901", "Dossie:CT-902"} <= set(r.fatos[0].citacoes)
    assert len(r.fatos) == 1 + len(menor.fatos) + len(maior.fatos)


@pytest.mark.parametrize(
    ("pergunta", "params"),
    [
        ("Quais bens e direitos tem o CT-101?", {"dossie": "CT-101", "quadro": "bens"}),
        ("Qual o patrimônio total do CT-102?", {"dossie": "CT-102", "quadro": "bens"}),
        ("Quais rendimentos o CT-103 recebeu em 2025?", {"dossie": "CT-103", "quadro": "rendimentos"}),
        ("Quem pagou rendimentos ao CT-101?", {"dossie": "CT-101", "quadro": "rendimentos"}),
        ("Quais despesas o CT-104 declarou?", {"dossie": "CT-104", "quadro": "pagamentos"}),
        ("O CT-105 tem dependentes?", {"dossie": "CT-105", "quadro": "dependentes"}),
        ("Quais dívidas tem o CT-106?", {"dossie": "CT-106", "quadro": "dividas"}),
        ("Quais bens no exterior tem o CT-101?",
         {"dossie": "CT-101", "quadro": "bens", "exterior": True}),
        ("Quais bens de código 11 tem o CT-101?",
         {"dossie": "CT-101", "quadro": "bens", "codigo": "11"}),
        ("Quais pagamentos de código 10 o CT-107 fez?",
         {"dossie": "CT-107", "quadro": "pagamentos", "codigo": "10"}),
    ],
)  # fmt: skip
def test_o_roteador_escolhe_o_quadro_e_os_filtros(pergunta: str, params: dict[str, Any]) -> None:
    decisao = rotear(pergunta)
    assert decisao is not None
    assert (decisao.ferramenta, decisao.params, decisao.por_dossie) == (
        "declaracao_entregue", params, ()
    )  # fmt: skip
    FERRAMENTAS["declaracao_entregue"].parametros.model_validate(decisao.params)


def test_mais_de_um_dossie_vira_uma_chamada_por_dossie() -> None:
    decisao = rotear("O CT-101 tem mais bens que o CT-102?")
    assert decisao is not None
    assert (decisao.regra, decisao.ferramenta, decisao.params, decisao.por_dossie) == (
        "comparar_declaracoes", "declaracao_entregue", {"quadro": "bens"}, ("CT-101", "CT-102")
    )  # fmt: skip


@pytest.mark.parametrize(
    ("pergunta", "ferramenta"),
    [
        # As regras de dossiê que já existiam continuam antes.
        ("Quais documentos são exigidos para os bens do CT-101?", "documentos_exigidos"),
        ("O que falta nos bens do CT-101?", "itens_sem_documento"),
        ("Quais tipos de ativo existem e quais contribuintes os usam?",
         "tipos_de_ativo_e_contribuintes"),
    ],
)  # fmt: skip
def test_as_regras_anteriores_nao_perdem_para_a_declaracao(pergunta: str, ferramenta: str) -> None:
    decisao = rotear(pergunta)
    assert decisao is not None
    assert decisao.ferramenta == ferramenta


@pytest.mark.parametrize(
    "pergunta",
    [
        # Subtipo ou qualificador sem suporte: nunca o quadro inteiro no lugar (revisão do #355).
        "Quais rendimentos isentos do CT-101?", "Quantos veículos o CT-101 declarou?",
        "Qual o total de despesas médicas do CT-101?", "Quais pagamentos a pessoa física do CT-101?",
        # Dois quadros, ou filtros diferentes ou inválidos.
        "Quais bens e dívidas do CT-101?",
        "Compare os bens de código 11 do CT-101 com os de código 01 do CT-102",
        "Compare os bens no Brasil do CT-101 com os do exterior do CT-102",
        "Quais bens de código 999 do CT-101?", "Quais bens de código 11 e 12 do CT-101?",
        "Quais rendimentos no exterior do CT-101?", "Quais dependentes de código 21 do CT-101?",
        # O valor pago não é o dedutível (rodada 2).
        "Qual o total dedutível dos pagamentos do CT-101?", "Quais deduções o CT-104 declarou?",
        # Filtro de um lado só da comparação (rodada 2).
        "Compare todos os bens do CT-102 com os bens de código 11 do CT-101",
        "Compare todos os bens do CT-101 com os bens no exterior do CT-102",
    ],
)  # fmt: skip
def test_recorte_sem_suporte_abstem_com_motivo(pergunta: str) -> None:
    decisao = rotear(pergunta)
    assert decisao is not None
    assert (decisao.regra, decisao.ferramenta, decisao.motivo) == (
        "recorte_da_declaracao", None, RECORTE_SEM_SUPORTE
    )  # fmt: skip


@pytest.mark.parametrize(
    ("pergunta", "params", "dossies"),
    [
        ("Compare os bens de código 11 do CT-101 e do CT-102", {"quadro": "bens", "codigo": "11"},
         ("CT-101", "CT-102")),
        ("Compare os bens do CT-101 e do CT-102 de código 01", {"quadro": "bens", "codigo": "01"},
         ("CT-101", "CT-102")),
        ("Compare os bens no exterior do CT-101, do CT-102 e do CT-103",
         {"quadro": "bens", "exterior": True}, ("CT-101", "CT-102", "CT-103")),
        ("Compare os bens do CT-101 com os do CT-102", {"quadro": "bens"}, ("CT-101", "CT-102")),
    ],
)  # fmt: skip
def test_filtro_comum_aos_dossies_compara(
    pergunta: str, params: dict[str, object], dossies: tuple[str, ...]
) -> None:
    decisao = rotear(pergunta)
    assert decisao is not None
    assert (decisao.params, decisao.por_dossie) == (params, dossies)


@pytest.mark.parametrize(
    ("pergunta", "quadro"),
    [
        ("Quais rendimentos o CT-101 recebeu durante 2025?", "rendimentos"),
        ("Quais rendimentos o CT-101 auferiu em 2025?", "rendimentos"),
        ("Quais rendimentos o CT-101 recebeu no ano de 2025?", "rendimentos"),
        ("Quais despesas foram pagas em 2025 pelo CT-101?", "pagamentos"),
        ("Quais pagamentos o CT-101 fez durante 2025?", "pagamentos"),
        # Pagar, com o dossiê de quem recebe a renda ou paga a despesa.
        ("Quem pagou rendimentos ao CT-101 em 2025?", "rendimentos"),
        ("Quais rendimentos foram pagos ao CT-101 em 2025?", "rendimentos"),
        ("Quais rendimentos foram pagos ao titular do CT-101?", "rendimentos"),
        ("Quais despesas foram pagas pelo titular do CT-101?", "pagamentos"),
        ("Quais despesas o CT-101 pagou em 2025?", "pagamentos"),
    ],
)  # fmt: skip
def test_receber_pagar_e_durante_nao_recortam_o_quadro(pergunta: str, quadro: str) -> None:
    """O verbo e o tempo dizem o ano do quadro inteiro (#360); o subtipo continua recusado."""
    decisao = rotear(pergunta)
    assert decisao is not None
    assert decisao.params == {"dossie": "CT-101", "quadro": quadro}
    for recorte in ("Quais rendimentos isentos o CT-101 recebeu em 2025?",
                    "Quais deduções o CT-101 pagou em 2025?", "Quais bens o CT-101 recebeu em 2025?",
                    # O dossiê do outro lado: quem paga a renda, ou quem recebe a despesa.
                    "Quais rendimentos foram pagos pelo CT-101 em 2025?",
                    "Quais rendimentos o CT-101 pagou em 2025?", "Quais despesas foram pagas ao CT-101?",
                    "Quais despesas foram pagas ao titular do CT-101 em 2025?",
                    "Quais despesas foram pagas ao dossiê CT-101?",
                    "Quais rendimentos foram pagos pelo CT-101 ao CT-102 em 2025?",
                    "Quais rendimentos foram pagos ao CT-101 pelo CT-102?"):  # fmt: skip
        assert (d := rotear(recorte)) is not None
        assert d.motivo == RECORTE_SEM_SUPORTE, recorte


def test_total_dos_pagamentos_segue_pelo_valor_pago() -> None:
    decisao = rotear("Qual o total dos pagamentos do CT-101?")
    assert decisao is not None
    assert decisao.params == {"dossie": "CT-101", "quadro": "pagamentos"}


async def test_pais_ausente_nao_e_brasil_com_o_recorte_de_exterior() -> None:
    com_recorte = {**_linha([]), "sem_pais": 1}
    r = await _rodar(com_recorte, quadro="dividas", exterior=False)
    assert r.vazio_motivo == (
        "no dossiê CT-901, 1 item do quadro não tem país na declaração entregue: não dá para "
        "separar exterior e Brasil"
    )
    divida = {**_bem("d", 10.0, 20.0), "pais": None}
    sem_recorte = await _rodar({**_linha([divida]), "sem_pais": 1}, quadro="dividas")
    assert "no Brasil" not in sem_recorte.fatos[1].texto
    assert sem_recorte.fatos[1].texto.startswith(
        "No dossiê CT-901, “Bem fictício d” (grupo 01, código 11): "
    )


async def test_saldo_ausente_nao_vira_zero_e_zero_declarado_conta() -> None:
    sem_2024 = _bem("a", 0.0, 0.0)
    sem_2024["saldos"] = sem_2024["saldos"][1:]
    r = await _rodar(_linha([sem_2024, _bem("b", 5.0, 0.0)]))
    assert r.fatos[0].texto == (
        "Na declaração entregue do dossiê CT-901, há 2 bens e direitos, com total de R$ 0,00 em "
        "31/12/2025; o total de 31/12/2024 não sai, porque nem todo item tem saldo declarado nesse "
        "ano."
    )
    assert r.fatos[1].texto.endswith(": R$ 0,00 em 31/12/2025.")


async def test_comparacao_sem_a_medida_de_um_dossie_nao_ordena() -> None:
    completo = await _rodar(_linha([_bem("a", 1.0, 10.0)]))
    incompleto_bem = _bem("b", 1.0, 99.0)
    incompleto_bem["saldos"] = incompleto_bem["saldos"][:1]
    consultas = Consultas(LeitorFalso([_linha([incompleto_bem], "CT-902")]), timeout_s=1.0)
    incompleto = await FERRAMENTAS["declaracao_entregue"].rodar(consultas, {"dossie": "CT-902"})

    r = comparar([completo, incompleto], "bens")

    assert r.vazio
    assert (
        r.vazio_motivo
        == "não dá para comparar: no dossiê CT-902, nem todo registro tem saldo declarado"
    )


async def test_frases_de_item_ficam_fora_do_prompt_do_modelo() -> None:
    r = await _rodar(_linha([_bem("a", 1.0, 2.0)]))
    assert [f.explicavel for f in r.fatos] == [True, False]
