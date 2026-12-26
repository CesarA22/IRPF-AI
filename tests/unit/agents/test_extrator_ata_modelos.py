"""A leitura da ata nos modelos que os escritórios usam (#222).

São as formas encontradas em atas publicadas em dezembro de 2025, reescritas com empresas, sócios,
datas e valores sintéticos. Depois delas, as frases parecidas que não podem passar.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from irpf_ai.agents.extrator.ata_lucros import SEM_APROVACAO
from irpf_ai.agents.extrator.extrator import extrair
from irpf_ai.agents.extrator.modelos import DocumentoEntrada, Extracao, PaginaEntrada
from irpf_ai.pipelines.sinteticos import cnpj_sintetico

TIPO = "TD-ATA-APROVACAO-LUCROS"
CNPJ, SOCIA = cnpj_sintetico("teste-ata-modelo"), cnpj_sintetico("teste-ata-modelo-socia")
N = f"{CNPJ[:2]}.{CNPJ[2:5]}.{CNPJ[5:8]}/{CNPJ[8:12]}-{CNPJ[12:]}"
DA_SOCIA = f"{SOCIA[:2]}.{SOCIA[2:5]}.{SOCIA[5:8]}/{SOCIA[8:12]}-{SOCIA[12:]}"
TRACO = "\u2013"
FIM = "Nada mais havendo a tratar, foi encerrada a reunião e lavrada a presente ata."


def _ler(*paginas: str) -> Extracao:
    lidas = [PaginaEntrada(i, p.strip(), None) for i, p in enumerate(paginas, start=1)]
    return extrair(DocumentoEntrada("doc", "h" * 64, lidas, 2026))


def _campos(ext: Extracao) -> dict[str, Any]:
    return {nome: c.valor for nome, c in ext.campos.items()}


def _ata(decisao: str, titulo: str = "ATA DE REUNIÃO DE SÓCIOS", data: str = "22/12/2025") -> str:
    return f"{titulo}\nLÚMEN TECNOLOGIA LTDA.\nCNPJ: {N}\nData: {data}.\n{decisao}"


# ------------------------------------------------------------------ os modelos


def test_aprovacao_num_paragrafo_com_a_empresa_depois_da_virgula() -> None:
    ext = _ler(
        f"""ATA DE REUNIÃO DE SÓCIOS DA LÚMEN TECNOLOGIA LTDA
No dia 18/12/2025, às 10 horas, reuniram-se, na sede social da empresa, LÚMEN TECNOLOGIA LTDA,
inscrita no CNPJ sob o nº {N}, os sócios abaixo assinados, titulares de todo o capital social.
Os sócios passaram a tratar dos lucros apurados pelas operações da sociedade até 31 de dezembro
de 2025. Depois de discutir, os sócios deliberam aprovar a distribuição da totalidade dos lucros
acumulados até 31/12/2025, conforme reconhecidos na contabilidade, constituindo-se, nesta data,
obrigação exigível da sociedade, nos termos da Lei nº 15.270/2025 e da legislação contábil.
O valor definitivo será apurado no encerramento do exercício de 2025.
O pagamento será realizado até 31/12/2028, mediante crédito em conta corrente.
{FIM}"""
    )
    assert (ext.tipo_codigo, ext.status, ext.motivos) == (TIPO, "ok", [])
    assert _campos(ext) == {
        "cnpj_empresa": CNPJ,
        "data_ata": date(2025, 12, 18),
        "periodo_apuracao": 2025,
    }


def test_aprovacao_ate_o_limite_do_saldo_vai_para_revisao_com_os_campos() -> None:
    ext = _ler(
        f"""ATA DE REUNIÃO DE QUOTISTAS DE SOCIEDADE EMPRESÁRIA LTDA
LÚMEN TECNOLOGIA LTDA
CNPJ/MF: {N}
I {TRACO} DIA, HORA E LOCAL
Reunião realizada às 8:00 (oito) horas do dia 26/12/2025, na sede da empresa.
IV {TRACO} ORDEM DO DIA
Deliberação sobre a distribuição e eventual pagamento aos sócios das reservas de lucros acumulados
até 31/12/2025, e o cronograma de pagamentos até 31/12/2028.
Considerando os lucros acumulados existentes até 31/12/2024 e os que se formarem até 31/12/2025;
V {TRACO} DELIBERAÇÕES
a) Fica aprovada a distribuição aos sócios, proporcionalmente às respectivas participações na
data-base de 31/12/2025 (salvo disposição contratual diversa), dos lucros acumulados, até o limite
do saldo disponível apurado na contabilidade.
b) A exigibilidade dependerá de declaração específica da administração.
{FIM}"""
    )
    assert (ext.tipo_codigo, ext.status, ext.motivos) == (TIPO, "revisao", [SEM_APROVACAO])
    assert _campos(ext) == {
        "cnpj_empresa": CNPJ,
        "data_ata": date(2025, 12, 26),
        "periodo_apuracao": 2025,
    }


def test_cidade_e_data_no_cabecalho_e_resultado_ainda_por_apurar() -> None:
    ext = _ler(
        f"""ATA DE ASSEMBLEIA GERAL EXTRAORDINÁRIA
LÚMEN TECNOLOGIA LTDA
CNPJ: {N}
NIRE/Registro: 35300000001
Exemplópolis, 12 de dezembro de 2025, às 12:00 horas, na sede social da Companhia/Sociedade.
2. Ordem do Dia
Deliberar sobre a aprovação e distribuição integral dos lucros apurados até 31 de dezembro de 2025.
3. Deliberações
3.1. Fica aprovado que os resultados a serem gerados até 31 de dezembro de 2025, que só serão
conhecidos no fechamento do balanço, serão distribuídos aos sócios a título de lucros.
{FIM}
Exemplópolis, 12 de dezembro de 2025."""  # confirma que a linha do cabeçalho é "cidade, data"
    )
    assert (ext.tipo_codigo, ext.status, ext.motivos) == (TIPO, "revisao", [SEM_APROVACAO])
    assert _campos(ext) == {
        "cnpj_empresa": CNPJ,
        "data_ata": date(2025, 12, 12),
        "periodo_apuracao": 2025,
    }


def test_os_anos_em_que_os_socios_recebem_nao_sao_os_dos_lucros() -> None:
    ext = _ler(
        _ata(
            "Ordem do dia: distribuição de lucros.\n"
            "Os sócios aprovaram a base autorizada para a distribuição de lucros aos sócios nos\n"
            f"anos-calendário de 2026, 2027 e 2028.\n{FIM}"
        )
    )
    assert ext.tipo_codigo == TIPO
    assert "periodo_apuracao" not in ext.campos  # e não 2028


def test_assembleia_sem_a_palavra_ata_no_titulo_e_com_o_carimbo_da_assinatura() -> None:
    carimbo = "Docusign Envelope ID: 00000000-AAAA-4000-8000-000000000000"
    ext = _ler(
        f"""{carimbo}
AURORA INDÚSTRIA S.A.
CNPJ nº {N}
ASSEMBLEIA GERAL EXTRAORDINÁRIA
1. DATA, HORA E LOCAL: Em 23 de dezembro de 2025, às 10 horas, na sede da Companhia.
3. ORDEM DO DIA: Deliberar sobre a proposta de declaração e pagamento de dividendos.
4. DELIBERAÇÃO: Os acionistas deliberaram, por unanimidade e sem ressalvas, aprovar a declaração""",
        f"""{carimbo}
de dividendos no montante de R$ 900.000,00 (novecentos mil reais), a serem debitados da conta de
lucros do exercício apurados em 30/11/2025, conforme demonstrações financeiras da mesma data.
{FIM}""",
    )
    assert (ext.tipo_codigo, ext.status, ext.motivos) == (TIPO, "ok", [])
    assert _campos(ext) == {
        "cnpj_empresa": CNPJ,
        "data_ata": date(2025, 12, 23),
        "periodo_apuracao": 2025,
        "valor_aprovado": Decimal("900000.00"),
    }


def test_o_estatuto_consolidado_depois_do_encerramento_nao_muda_a_leitura() -> None:
    ext = _ler(
        f"""AURORA INDÚSTRIA S.A.
CNPJ/MF nº {N}
ATA DE ASSEMBLEIA GERAL EXTRAORDINÁRIA REALIZADA EM 16 DE DEZEMBRO DE 2025
DATA, HORÁRIO E LOCAL: Aos 16 dias do mês de dezembro de 2025, às 10h, de forma digital, conforme a
Instrução Normativa nº 81, de 10/06/2020.
ORDEM DO DIA: Deliberar sobre: (i) a distribuição de dividendos, com base na reserva de lucros.
DELIBERAÇÕES: a acionista deliberou, sem ressalvas, o quanto segue: (i) a distribuição de dividendos
para o Acionista, no montante total de R$ 500.000,00, que será imputado à conta de reserva de
lucros, com prazo de até 7 (sete) dias para pagamento.
{FIM}""",
        """ESTATUTO SOCIAL
Artigo 7º A distribuição de dividendos depende de proposta da diretoria.
Artigo 18 A companhia poderá, se houver lucros, distribuir dividendos intermediários.""",
    )
    assert (ext.tipo_codigo, ext.status, ext.motivos) == (TIPO, "ok", [])
    assert ext.valor("data_ata") == date(2025, 12, 16)


def test_a_autorizacao_para_distribuir_depois_vai_para_revisao() -> None:
    ext = _ler(
        _ata(
            "ORDEM DO DIA\n1. Deliberação sobre a distribuição dos lucros acumulados até 31/12/2025;\n"
            "DELIBERAÇÕES\n1. Fica aprovado o saldo de lucros acumulados até 31/12/2025.\n"
            "2. Os sócios deliberam que tais lucros poderão ser distribuídos até 2028, conforme\n"
            f"decisão da administração.\n{FIM}"
        )
    )
    assert (ext.tipo_codigo, ext.status) == (TIPO, "revisao")
    assert SEM_APROVACAO in ext.motivos


@pytest.mark.parametrize(
    "outra",
    [
        "Adicionalmente, fica igualmente aprovada a distribuição de 100% dos lucros adicionais de 2025.",
        "2. Fica também aprovada a distribuição dos demais lucros apurados em 2025.",
    ],
)
def test_com_outra_distribuicao_aprovada_o_valor_nao_e_o_total(outra: str) -> None:
    ext = _ler(
        _ata(f"1. Aprovada a distribuição de lucros de 2025 no montante de R$ 80.000,00.\n{outra}")
    )
    assert ext.tipo_codigo == TIPO
    assert "valor_aprovado" not in ext.campos


def test_a_data_por_extenso_com_numeros_entre_parenteses() -> None:
    ext = _ler(
        f"""ATA DA ASSEMBLEIA GERAL EXTRAORDINÁRIA
AURORA INDÚSTRIA S.A.
CNPJ: {N}
I - DIA, HORA E LOCAL. Aos 20 dias (vinte), do mês de dezembro (12), do ano de dois mil e vinte e
cinco (2025), às nove horas (9h00min), na sede social.
Convocação: edital publicado no jornal, edições dos dias 11, 12 e 13 de dezembro de 2025.
Deliberação: aprovada a distribuição de lucros e dividendos acumulados até 31/12/2025.
{FIM}"""
    )
    assert (ext.status, ext.motivos) == ("ok", [])
    assert ext.valor("data_ata") == date(2025, 12, 20)
    assert ext.valor("periodo_apuracao") == 2025


# ------------------------------------------------------------------ o que parece, e não é


@pytest.mark.parametrize(
    "contrato",
    [
        "Cláusula 8ª. A sociedade poderá levantar balanços intermediários e, por deliberação dos\n"
        "sócios, aprovar a distribuição de lucros com base neles.",
        "Cláusula 11. Ao fim de cada exercício, os sócios aprovam as contas e a distribuição de lucros.",
        "Art. 12. Compete à assembleia: a) eleger a diretoria; b) aprovar a distribuição de dividendos.",
        "Artigo 17. A distribuição de lucros, se houver, será feita aos sócios.",
    ],
)
def test_o_contrato_consolidado_nao_decide_distribuir(contrato: str) -> None:
    ext = _ler(_ata(f"Aprovada a transformação da sociedade e o contrato consolidado:\n{contrato}"))
    assert ext.tipo_codigo is None


@pytest.mark.parametrize(
    "texto",
    [
        "Ficam convocados os acionistas para deliberar sobre a distribuição de dividendos.",
        "Edital de convocação. Ordem do dia: (i) aprovar a distribuição de dividendos de 2025.",
        "Aviso aos acionistas: foi aprovada a distribuição de dividendos de 2025.",
    ],
)
def test_o_edital_tem_o_titulo_da_assembleia_e_nao_e_a_ata(texto: str) -> None:
    ext = _ler(_ata(texto, titulo="ASSEMBLEIA GERAL EXTRAORDINÁRIA"))
    assert ext.tipo_codigo is None


@pytest.mark.parametrize(
    "decisao",
    [
        "conforme vier a ser confirmado pelo conselho",
        "de acordo com o que for resolvido em nova reunião",
        "com base em balanço a ser aprovado em nova assembleia",
        "nos termos da proposta, que ainda será votada",
        "em conformidade com a autorização a ser obtida do credor",
        "considerando a futura aprovação do conselho",
        "conforme acordo que não foi aceito pela sócia B",
    ],
)
def test_a_explicacao_que_condiciona_vai_para_revisao(decisao: str) -> None:
    ext = _ler(_ata(f"Os sócios aprovaram a distribuição de lucros de 2025, {decisao}.\n{FIM}"))
    assert (ext.tipo_codigo, ext.status) == (TIPO, "revisao")
    assert SEM_APROVACAO in ext.motivos


@pytest.mark.parametrize(
    ("frase", "status"),
    [
        ("O pagamento será feito em parcelas, desde que haja caixa.", "ok"),
        ("Os valores não sofrerão atualização, salvo deliberação em contrário.", "ok"),
        ("O pagamento será feito se o conselho aprovar.", "revisao"),
        ("Os valores serão distribuídos se houver aprovação dos credores.", "revisao"),
        ("O pagamento ocorrerá quando a distribuição for ratificada pela sócia.", "revisao"),
    ],
)
def test_a_condicao_do_pagamento_nao_e_a_da_aprovacao(frase: str, status: str) -> None:
    ext = _ler(_ata(f"Deliberação: aprovada a distribuição de lucros de 2025.\n{frase}\n{FIM}"))
    assert ext.status == status


@pytest.mark.parametrize(
    "decisao",
    ["a distribuição eventual de lucros", "a eventual distribuição de lucros"],
)
def test_a_distribuicao_eventual_nao_esta_aprovada(decisao: str) -> None:
    ext = _ler(_ata(f"Ordem do dia: distribuição de lucros.\nOs sócios aprovaram {decisao}."))
    assert ext.status == "revisao"


@pytest.mark.parametrize(
    "ressalva",
    [
        f"{FIM}\nObservação: a distribuição fica condicionada à aprovação do banco credor.",
        f"{FIM}\nNota: a deliberação sobre os lucros só produz efeitos com o registro.",
        f"Nada mais foi dito sobre as contas.\nA distribuição de lucros depende do conselho.\n{FIM}",
    ],
)
def test_a_ressalva_ao_pe_da_ata_conta(ressalva: str) -> None:
    ext = _ler(_ata(f"Deliberação: aprovada a distribuição de lucros de 2025.\n{ressalva}"))
    assert (ext.status, ext.motivos) == ("revisao", [SEM_APROVACAO])


@pytest.mark.parametrize(
    "linha",
    [
        "Edital de convocação, 20 de dezembro de 2025, às 10h, na sede social.",
        "Reunião de diretoria, 20 de dezembro de 2025, às 10h, na sede social.",
        "Entrega dos documentos, 20 de dezembro de 2025, às 10h, na sede social.",
        "Informados a data e local em 20/12/2025 pela secretaria.",
        "Data, hora e local na carta de 20/12/2025.",
    ],
)
def test_a_linha_com_outro_evento_nao_da_a_data(linha: str) -> None:
    ext = _ler(
        f"ATA DA ASSEMBLEIA GERAL EXTRAORDINÁRIA\nLÚMEN TECNOLOGIA LTDA.\nCNPJ: {N}\n{linha}\n"
        f"Deliberação: aprovada a distribuição de lucros de 2025.\n{FIM}"
    )
    assert ext.tipo_codigo == TIPO
    assert "data_ata" not in ext.campos


@pytest.mark.parametrize(
    ("lucros", "ano"),
    [
        ("lucros e dividendos acumulados até 31/12/2025", 2025),
        ("lucros de 2025, nos seguintes termos: pagamento em conta", 2025),
        ("lucros apurados após o encerramento das demonstrações de 2025", 2025),
        ("lucros gerados após o encerramento do exercício de 2025", None),
        ("lucros acumulados aos sócios até 31/12/2028", None),
        ("lucros de 2025 e seguintes", None),
    ],
)
def test_o_ano_dos_lucros_nestes_modelos(lucros: str, ano: int | None) -> None:
    ext = _ler(_ata(f"Deliberação: aprovada a distribuição de {lucros}.\n{FIM}"))
    assert ext.valor("periodo_apuracao") == ano


def test_a_linha_da_socia_logo_abaixo_do_titulo_nao_da_a_empresa() -> None:
    ext = _ler(
        f"ATA DE REUNIÃO DE SÓCIOS\nSócia: R. ALFA LTDA.\nCNPJ: {DA_SOCIA}\nData: 22/12/2025.\n"
        f"Deliberação: aprovada a distribuição de lucros de 2025.\n{FIM}"
    )
    assert ext.tipo_codigo == TIPO
    assert "cnpj_empresa" not in ext.campos
