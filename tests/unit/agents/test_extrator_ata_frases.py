"""O que a leitura da ata não pode dar por certo (#222): a frase que não se entende por inteiro.

São três provas: as reproduções da revisão, do PDF ao campo (na integração, elas passam pela fila
até o grafo); frases que parecem as legítimas, por campo; e uma palavra desconhecida em cada
posição da frase. Tudo é sintético.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import pytest

from irpf_ai.agents.extrator.ata_lucros import NAO_APROVADA, SEM_APROVACAO
from irpf_ai.agents.extrator.extrator import extrair
from irpf_ai.agents.extrator.modelos import DocumentoEntrada, Extracao, PaginaEntrada
from irpf_ai.pipelines.avaliacao_extrator import ingerir
from irpf_ai.pipelines.documentos_sinteticos import DocSintetico
from irpf_ai.pipelines.sinteticos import cnpj_sintetico

TIPO = "TD-ATA-APROVACAO-LUCROS"
CNPJ, SOCIA = cnpj_sintetico("teste-ata-frase"), cnpj_sintetico("teste-ata-frase-socia")


def _fmt(c: str) -> str:
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"


LUMEN = f"LÚMEN TECNOLOGIA LTDA.\nCNPJ nº {_fmt(CNPJ)}"
SEM_CNPJ = "LÚMEN TECNOLOGIA LTDA."  # a ata traz o nome da empresa, e só o CNPJ de outra
AURORA = f"AURORA HOLDING LTDA., CNPJ {_fmt(SOCIA)}"
DEZEMBRO, FEVEREIRO = "Data: 22/12/2025.", "Data: 15/02/2026."
PAUTA = "Ordem do dia: distribuição de lucros.\n"
APROVADA = "Deliberação: aprovada a distribuição de lucros apurados em 2025."
SEM_DATA, SEM_EMPRESA = (f"campo obrigatório ausente: {c}" for c in ("data_ata", "cnpj_empresa"))
SEM_ANO = "periodo_apuracao: último ano incerto"
SEM_LAYOUT = "layout não reconhecido; fallback LLM desligado"


def _linhas(empresa: str = LUMEN, data: str = DEZEMBRO, decisao: str = APROVADA) -> list[str]:
    return "\n".join(["ATA DE REUNIÃO DE SÓCIOS", empresa, data, decisao]).split("\n")


def _ler(empresa: str = LUMEN, data: str = DEZEMBRO, decisao: str = APROVADA) -> Extracao:
    texto = "\n".join(_linhas(empresa, data, decisao))
    return extrair(DocumentoEntrada("doc", "h" * 64, [PaginaEntrada(1, texto, None)], 2026))


# ------------------------------------------------------------------ as reproduções da revisão


@dataclass(frozen=True)
class Caso:
    """Uma ata sintética, com o que muda nela, e a leitura certa. Sem motivo, ela sai ``ok``."""

    partes: dict[str, str] = field(default_factory=dict)
    motivos: tuple[str, ...] = ()
    campos: dict[str, object] = field(default_factory=dict)
    tipo: str | None = TIPO

    def do_pdf(self, nome: str) -> DocumentoEntrada:
        doc = DocSintetico(nome, TIPO, [_linhas(**self.partes)], {}, ano_calendario=2026)
        return ingerir(doc)


_EMPRESA, _EM_DEZEMBRO = {"cnpj_empresa": CNPJ}, {"data_ata": date(2025, 12, 22)}
_EM_FEVEREIRO, _DE_2025 = {"data_ata": date(2026, 2, 15)}, {"periodo_apuracao": 2025}
_TUDO: dict[str, object] = {**_EMPRESA, **_EM_DEZEMBRO, **_DE_2025}
_RELATORIO = "O relatório referente à distribuição de lucros de 2025 foi aprovado."
_CLAUSULA = "A cláusula referente à distribuição de lucros foi aprovada."
_PRESENCA = "".join(
    f"Presente: Sócio Sintético {n}, devidamente qualificado.\n" for n in range(1, 11)
)
_NAO_ESTA = "Deliberação: não está aprovada a distribuição de lucros de 2025."
_NAO_FOI = "Deliberação: não foi possível aprovar a distribuição de lucros de 2025."
_ANO_CURTO = "Deliberação: aprovada a distribuição de lucros apurados em 01/12/2025 a 31/01/26."
_TRES_ANOS = "Deliberação: aprovada a distribuição dos lucros dos exercícios de 2024; 2025; e 2026."
_VALOR = "Aprovada a distribuição de lucros de 2025"

REPRODUCOES = {
    "a ata da base": Caso({}, (), _TUDO),
    "aprova o relatório": Caso({"decisao": _RELATORIO}, (SEM_LAYOUT,), tipo=None),
    "aprova o relatório, dez presenças": Caso(
        {"decisao": _PRESENCA + _RELATORIO}, (SEM_LAYOUT,), tipo=None
    ),
    "aprova a cláusula": Caso({"decisao": _CLAUSULA}, (SEM_LAYOUT,), tipo=None),
    "aprova o relatório, com pauta": Caso(
        {"decisao": PAUTA + _RELATORIO}, (SEM_ANO, SEM_APROVACAO), {**_EMPRESA, **_EM_DEZEMBRO}
    ),
    "aprova a cláusula, com pauta": Caso(
        {"decisao": PAUTA + _CLAUSULA}, (SEM_APROVACAO,), {**_EMPRESA, **_EM_DEZEMBRO}
    ),
    "não está aprovada": Caso({"decisao": _NAO_ESTA}, (NAO_APROVADA,), _TUDO),
    "não está aprovada, com pauta": Caso({"decisao": PAUTA + _NAO_ESTA}, (NAO_APROVADA,), _TUDO),
    "não foi possível": Caso({"decisao": _NAO_FOI}, (NAO_APROVADA,), _TUDO),
    "não foi possível, com pauta": Caso({"decisao": PAUTA + _NAO_FOI}, (NAO_APROVADA,), _TUDO),
    "razão social da sócia": Caso(
        {"empresa": f"{SEM_CNPJ}\nSócia pessoa jurídica\nRazão social: {AURORA}."},
        (SEM_EMPRESA,),
        {**_EM_DEZEMBRO, **_DE_2025},
    ),
    "data da reunião anterior": Caso(
        {"data": "Reunião anterior (data: 20/12/2025)."}, (SEM_DATA,), {**_EMPRESA, **_DE_2025}
    ),
    "data do edital": Caso(
        {"data": "Edital de convocação (data: 20/12/2025)."}, (SEM_DATA,), {**_EMPRESA, **_DE_2025}
    ),
    "intervalo até um ano curto": Caso(
        {"data": FEVEREIRO, "decisao": _ANO_CURTO},
        (SEM_ANO, SEM_APROVACAO),
        {**_EMPRESA, **_EM_FEVEREIRO},
    ),
    "anos separados por ponto e vírgula": Caso(
        {"data": FEVEREIRO, "decisao": _TRES_ANOS},
        (),
        {**_EMPRESA, **_EM_FEVEREIRO, "periodo_apuracao": 2026},
    ),
    "valor por sócio": Caso(
        {"decisao": f"{_VALOR} no valor de R$ 70.000,00 (por sócio)."}, (), _TUDO
    ),
    "valor em parcelas": Caso(
        {"decisao": f"{_VALOR}: R$ 70.000,00 (primeira parcela); R$ 30.000,00 (segunda parcela)."},
        (),
        _TUDO,
    ),
    "valor por extenso": Caso(
        {"decisao": f"{_VALOR} no valor de R$ 70.000,00 (setenta mil reais)."},
        (),
        {**_TUDO, "valor_aprovado": Decimal("70000.00")},
    ),
}

# rodada 3: aprovar outro objeto, que só cita a distribuição, não a aprova
_LUCROS_DE_2025 = "distribuição de lucros de 2025"
OUTRO_OBJETO = {
    "o relatório de distribuição": f"Aprovado o relatório de {_LUCROS_DE_2025}.",
    "o relatório da distribuição": f"Os sócios aprovaram o relatório da {_LUCROS_DE_2025}.",
    "o relatório da proposta": f"Aprovado o relatório da proposta de {_LUCROS_DE_2025}.",
    "o balanço da distribuição": f"Aprovado o balanço da {_LUCROS_DE_2025}.",
    "as contas da distribuição": f"Os sócios aprovaram as contas da {_LUCROS_DE_2025}.",
    "a remuneração pela distribuição": f"Foi aprovada a remuneração da diretoria pela"
    f" {_LUCROS_DE_2025}.",
    "o aumento do capital pela distribuição": f"O aumento do capital foi aprovado pela"
    f" {_LUCROS_DE_2025}.",
}
# já aprovar a proposta dela, ou ela e outro objeto, é aprová-la
A_DISTRIBUICAO = {
    "a proposta de distribuição": f"Os sócios aprovaram a proposta de {_LUCROS_DE_2025}.",
    "o relatório e a distribuição": f"Aprovado o relatório da diretoria e a {_LUCROS_DE_2025}.",
}
for _nome, _decisao in OUTRO_OBJETO.items():
    REPRODUCOES[f"aprova {_nome}"] = Caso(
        {"decisao": _PRESENCA + _decisao}, (SEM_LAYOUT,), tipo=None
    )
    REPRODUCOES[f"aprova {_nome}, com pauta"] = Caso(
        {"decisao": PAUTA + _decisao}, (SEM_ANO, SEM_APROVACAO), {**_EMPRESA, **_EM_DEZEMBRO}
    )
for _nome, _decisao in A_DISTRIBUICAO.items():
    REPRODUCOES[f"aprova {_nome}"] = Caso({"decisao": _PRESENCA + _decisao}, (), _TUDO)
REPRODUCOES["aprova a proposta que vai à assembleia"] = Caso(
    {
        "decisao": f"Os sócios aprovaram a proposta de {_LUCROS_DE_2025}, a ser submetida à"
        " assembleia geral."
    },
    (SEM_ANO, SEM_APROVACAO),
    {**_EMPRESA, **_EM_DEZEMBRO},
)


@pytest.mark.parametrize("nome", REPRODUCOES)
def test_as_reproducoes_da_revisao_do_pdf_ao_campo(nome: str) -> None:
    caso = REPRODUCOES[nome]
    ext = extrair(caso.do_pdf(nome))
    assert (ext.tipo_codigo, tuple(ext.motivos)) == (caso.tipo, caso.motivos)
    assert ext.status == ("revisao" if caso.motivos else "ok")
    assert {n: c.valor for n, c in ext.campos.items()} == caso.campos


# ------------------------------------------------------------------ parecidas com as legítimas


@pytest.mark.parametrize(
    "decisao",
    [
        "A minuta da distribuição de lucros de 2025 foi aprovada.",
        "O parecer favorável à distribuição de lucros foi aprovado.",
        "Foi aprovada a inclusão, na pauta, da distribuição de lucros de 2025.",
        "Foi aprovado que a distribuição de lucros será discutida em 2026.",
        "Aprovada a leitura da proposta de distribuição de lucros.",
        "Aprovado o orçamento de 2026, que prevê a distribuição de lucros.",
        "Aprovado o limite para a distribuição de lucros de 2025.",
        "Aprovada a devolução da distribuição de lucros de 2024.",
        "Aprovadas as contas; e discutida, sem votação, a distribuição de lucros de 2025.",
        "Aprovada a alteração do contrato, para: a) mudar a sede; b) distribuir lucros.",
    ],
)
def test_aprovar_outra_coisa_nunca_sai_ok(decisao: str) -> None:
    assert _ler(decisao=decisao).status == "revisao"
    ext = _ler(decisao=PAUTA + decisao)
    assert (ext.tipo_codigo, ext.status) == (TIPO, "revisao")


@pytest.mark.parametrize(
    "liga",
    [
        "de",
        "da",
        "pela",
        ", da",
        ", pela",
        "por unanimidade, da",
        "da proposta de",
        "da aprovação da",
    ],
)
@pytest.mark.parametrize(
    "objeto",
    [
        "o relatório da diretoria",
        "o balanço patrimonial",
        "as contas da administração",
        "a eleição da diretoria",
        "a alteração do contrato social",
        "a proposta de remuneração da diretoria",
        "a destinação do lucro líquido",
        "o artigo 5º",
        "todas as matérias",
    ],
)
def test_o_que_se_aprova_tem_de_ser_a_distribuicao(objeto: str, liga: str) -> None:
    aprovado = f"{objeto} {liga} {_LUCROS_DE_2025}".replace(" ,", ",")
    for decisao in (
        f"Os sócios aprovaram, por unanimidade, {aprovado}.",
        f"Os sócios resolvem aprovar {aprovado}.",
        f"Os sócios deliberaram: (a) eleger a diretoria; (b) aprovar {aprovado}.",
        f"Os sócios resolvem: Art. 1º Aprovar {aprovado}.",
    ):
        assert _ler(decisao=decisao).tipo_codigo is None, decisao
        assert SEM_APROVACAO in _ler(decisao=PAUTA + decisao).motivos, decisao


@pytest.mark.parametrize(
    "decisao",
    [
        "a destinação do resultado de 2025 para lucros acumulados",
        "a destinação do lucro líquido de 2025 como lucros acumulados",
        "a distribuição do resultado de 2025 à reserva de lucros",
        "a distribuição do lucro de 2025 para lucros acumulados",
        "a distribuição do lucro de 2025, a ser levado à conta de reservas",
        "a distribuição do lucro de 2025, a ser registrado na conta de reserva de lucros",
        "a distribuição dos lucros de 2025, a serem creditados à conta de reserva de lucros",
        "o crédito dos lucros de 2025 à conta de reserva de lucros",
        "o crédito à reserva de lucros de 2025",
        "o crédito dos lucros de 2025",  # a quem?
        "a declaração dos lucros de 2025",
        "a distribuição do relatório referente aos lucros de 2025",
        "a distribuição de participação nos lucros de 2025 aos empregados",
    ],
)
def test_o_lucro_que_nao_vai_aos_socios_nunca_sai_ok(decisao: str) -> None:
    for pauta in ("", PAUTA):
        assert _ler(decisao=f"{pauta}Aprovad{decisao[0]} {decisao}.").status == "revisao"


@pytest.mark.parametrize(
    "decisao",
    [
        "deixou de ser aprovada a distribuição de lucros de 2025",
        "a distribuição de lucros de 2025 não obteve aprovação",
        "foi vetada a distribuição de lucros de 2025",
        "os sócios votaram contra a distribuição de lucros de 2025",
        "por maioria, a distribuição de lucros de 2025 foi recusada",
        "a distribuição de lucros de 2025 ficou para a próxima reunião",
        "não houve quórum para aprovar a distribuição de lucros de 2025",
        "tida por não aprovada a distribuição de lucros de 2025",
        "os sócios se abstiveram de aprovar a distribuição de lucros de 2025",
        "aprovada em parte a distribuição de lucros de 2025",
        "quase aprovada a distribuição de lucros de 2025",
        "aprovada a distribuição de lucros de 2025, conforme cronograma a ser definido",
        "aprovada a distribuição de lucros de 2025, até o limite do saldo disponível",
        "aprovada a distribuição dos lucros que vierem a ser apurados em 2025",
    ],
)
def test_a_decisao_que_nao_aprova_ou_ressalva_nunca_sai_ok(decisao: str) -> None:
    for pauta in ("", PAUTA):
        assert _ler(decisao=f"{pauta}Deliberação: {decisao}.").status == "revisao"


@pytest.mark.parametrize(
    "de_outra",
    [
        f"Sócia pessoa jurídica\nNome: {AURORA}",
        f"Quadro societário\n{AURORA} - 60%",
        f"Dados da sócia\nRazão social: {AURORA}",
        f"Convocada por {AURORA}",
        f"Presentes: Razão social: {AURORA}",
        f"Participantes: {AURORA}",
        f"Empresa: AURORA HOLDING LTDA., sócia, CNPJ {_fmt(SOCIA)}",
        f"Sócia majoritária (60%)\nRazão social: {AURORA}",
        f"AURORA HOLDING LTDA.\nCNPJ {_fmt(SOCIA)}\nSócia pessoa jurídica",
        f"Outorgante\nRazão social: {AURORA}",
    ],
)
def test_o_cnpj_de_outra_parte_nunca_e_o_da_empresa(de_outra: str) -> None:
    ext = _ler(empresa=f"{SEM_CNPJ}\n{de_outra}")
    assert (ext.status, ext.campos.get("cnpj_empresa")) == ("revisao", None)
    lida = _ler(empresa=f"{LUMEN}\n{de_outra}").campos.get("cnpj_empresa")
    assert lida is None or lida.valor == CNPJ  # com o CNPJ da empresa, ele ou nada


@pytest.mark.parametrize(
    "linha",
    [
        "Ata anterior: 20/12/2025.",
        "Data do balanço: 20/12/2025.",
        "Data de registro: 20/12/2025.",
        "Sessão anterior\nData: 20/12/2025.",
        "Convocação\nData: 20/12/2025.",
        "Data: 20/12/2025, da convocação.",
        "Data: 20/12/2025 - convocação.",
        "Data: 20/12/2025, sem quórum.",
        "Data: 20/12/2025 (primeira sessão) e 15/02/2026 (segunda sessão).",
        "Data: 20/12/2025, prorrogada para 15/02/2026.",
        "Em 20/12/2025, às 10h, na sede, reuniram-se os diretores.",
        "Em 20/12/2025 foram convocados os sócios.",
        "Aos vinte dias de dezembro de dois mil e vinte e cinco (2026), reuniram-se os sócios.",
        "Em 20/12/2025, na sede social, não se reuniram os sócios, por falta de quórum.",
        "Em 20/12/2025, na sede social, foi assinado o balanço, à vista do qual reuniram-se os"
        " sócios.",
    ],
)
def test_a_data_de_outro_fato_nunca_e_a_da_reuniao(linha: str) -> None:
    ext = _ler(data=linha)
    assert (ext.status, ext.campos.get("data_ata")) == ("revisao", None)
    lida = _ler(data=f"{linha}\n{FEVEREIRO}").campos.get("data_ata")
    assert lida is None or lida.valor == date(2026, 2, 15)  # com a da reunião, ela ou nada


@pytest.mark.parametrize(
    "apurados",
    [
        "em 2025 e jan./2026",
        "em 2025 até janeiro/26",
        "em 2025, mais os de janeiro",
        "em 2025 e no início deste ano",
        "em 2025 e até o presente",
        "em janeiro de 26 e em 2025",
        "nos exercícios de 2024-26 e em 2025",
        "a partir de 2025",
        "em exercícios anteriores a 2026",
        "em 2024 e no exercício em curso",
        "em 2025, conforme balanço de 31/01/2026",
        "em 2025. E 2026",
    ],
)
def test_sem_o_ultimo_ano_certo_o_periodo_fica_de_fora(apurados: str) -> None:
    ext = _ler(
        data=FEVEREIRO,
        decisao=f"Deliberação: aprovada a distribuição de lucros apurados {apurados}.",
    )
    assert (ext.status, ext.campos.get("periodo_apuracao")) == ("revisao", None)


@pytest.mark.parametrize(
    "valor",
    [
        "R$ 70.000,00 para cada sócio",
        "R$ 70.000,00 (setenta mil reais) por sócio",
        "R$ 70.000,00 (metade)",
        "R$ 70.000,00 (1ª de 2 parcelas)",
        "R$ 70.000,00/sócio",
        "R$ 70.000,00, a pagar à sócia A em parcela única",
        "R$ 70.000,00, a pagar por mês",
        "R$ 70.000,00 já pagos e R$ 30.000,00 a pagar",
        "R$ 70.000,00 nesta data e R$ 30.000,00 em 2026",
        "duas parcelas iguais de R$ 70.000,00",
        "valor estimado de R$ 70.000,00",
        "adicional de R$ 70.000,00",
        "à conta da reserva de R$ 70.000,00",
        "compensadas as antecipações de R$ 70.000,00",
    ],
)
def test_o_valor_que_pode_nao_ser_o_total_fica_de_fora(valor: str) -> None:
    for decisao in (
        "lucros de 2025, no valor de {}",
        "lucros de 2025: {}",
        "{}, a título de lucros",
    ):
        ext = _ler(decisao=f"{PAUTA}Aprovada a distribuição de {decisao.format(valor)}.")
        assert ext.tipo_codigo == TIPO
        assert "valor_aprovado" not in ext.campos, decisao


@pytest.mark.parametrize(
    "parte",
    [
        "50% do lucro de {}",
        "50% dos lucros de 2025, no valor de {}",
        "parte dos lucros de {}",
        "metade dos lucros de {}",
        "saldo dos lucros de {}",
        "lucros, considerando o saldo de lucros acumulados de {}",
    ],
)
def test_o_valor_dos_lucros_nao_e_o_da_parte_que_se_distribui(parte: str) -> None:
    valor = parte.format("R$ 140.000,00")
    assert "valor_aprovado" not in _ler(decisao=f"Aprovada a distribuição de {valor}.").campos


@pytest.mark.parametrize(
    "de_outra",
    [
        "Aprovada a distribuição de lucros de {} da controlada Alvo Ltda.",
        "Aprovada a distribuição de lucros de {} pela Alvo Ltda.",
        "Aprovada, na controlada, a distribuição de lucros de {}.",
        "A controlada aprovou a distribuição de lucros de {}.",
        "Os sócios da controlada Alvo Ltda. aprovaram a distribuição de lucros de {}.",
        "Aprovadas as contas da controlada e a distribuição de lucros de {} dela.",
        "Na reunião anterior, foi aprovada a distribuição de lucros de {}.",
        "O presidente lembrou que foi aprovada a distribuição de lucros de {}.",
        "Ratificada a distribuição de lucros de {}.",
    ],
)
def test_o_ano_e_o_valor_de_outra_empresa_ou_reuniao_ficam_de_fora(de_outra: str) -> None:
    """Nem com a ata em revisão: o campo vai para o documento, no grafo, para o consultor conferir."""
    aprovada = "\nDeliberação: aprovada a distribuição de lucros de 2025, no valor de R$ 90.000,00."
    for pauta in ("", PAUTA):
        for alheio, nome in (("2022", "periodo_apuracao"), ("R$ 70.000,00", "valor_aprovado")):
            frase = pauta + de_outra.format(alheio)
            assert nome not in _ler(decisao=frase).campos, frase
            certo = {"periodo_apuracao": 2025, "valor_aprovado": Decimal("90000.00")}[nome]
            lido = _ler(decisao=frase + aprovada).campos.get(nome)
            assert lido is None or lido.valor == certo, frase


def test_a_frase_que_comeca_no_cabecalho_e_lida_desde_o_comeco() -> None:
    """O nome e o CNPJ da controlada estão no meio da frase: quem aprovou não são os sócios desta."""
    ext = _ler(
        empresa=f"LÚMEN S.A.\nCompanhia Fechada\nCNPJ nº {_fmt(CNPJ)}",
        data=f"{DEZEMBRO}\nOs sócios da controlada Alvo Ltda., CNPJ {_fmt(SOCIA)},",
        decisao=f"aprovaram a distribuição de lucros de 2022 dela.\n{PAUTA}",
    )
    assert (ext.status, ext.campos.get("periodo_apuracao")) == ("revisao", None)
    assert ext.valor("cnpj_empresa") == CNPJ


# ------------------------------------------------------------------ as que têm de continuar lidas


def test_o_titulo_quebrado_antes_de_socios_nao_e_o_papel_de_outra_parte() -> None:
    texto = f"ATA DE REUNIÃO DE\nSÓCIOS {SEM_CNPJ} CNPJ {_fmt(CNPJ)}\n{DEZEMBRO}\n{APROVADA}"
    ext = extrair(DocumentoEntrada("doc", "h" * 64, [PaginaEntrada(1, texto, None)], 2026))
    assert (ext.status, ext.valor("cnpj_empresa")) == ("ok", CNPJ)


@pytest.mark.parametrize(
    "decisao",
    [
        "Os sócios deliberaram, por unanimidade: (a) eleger a diretoria; (b) distribuir os lucros"
        " apurados em 2025.",
        "Os sócios da LÚMEN TECNOLOGIA LTDA. aprovaram, sem ressalvas, a distribuição integral dos"
        " lucros da sociedade apurados em 2025.",
        "A proposta de distribuição de lucros de 2025 foi aprovada.",
        "Aprovada a distribuição de lucros do 1º trimestre de 2025, desproporcional à participação no"
        " capital, na forma da cláusula 10ª do contrato social.",
        "Aprovada a distribuição dos lucros acumulados até 2025, existentes no patrimônio líquido, a"
        " serem creditados em conta corrente de cada sócio.",
        "Considerando as novas regras de tributação de dividendos, os sócios resolvem distribuir os"
        " lucros apurados até 31/12/2025, conforme cronograma: 2026 - R$ 1.000,00; 2027 - R$"
        " 2.000,00.",
        "Aprovada a distribuição de lucros de 2025, com vistas a garantir a isenção da Lei nº"
        " 15.270/2025, mantendo-se o saldo em reserva de lucros à disposição da assembleia.",
        "Nos termos do art. 1.071 do Código Civil, aprovaram os sócios todos os itens da ordem do"
        " dia, inclusive a distribuição de lucros de 2025.",
        # depois de outro objeto, a distribuição é o seguinte
        "Os sócios aprovaram as contas da administração, o balanço patrimonial e, por unanimidade,"
        " a distribuição de lucros de 2025.",
        "Os sócios aprovaram: a) o relatório da diretoria; b) a distribuição de lucros de 2025.",
        "Os sócios aprovaram as contas e a proposta da diretoria, de distribuição de lucros de 2025.",
        "As contas foram aprovadas, e foi autorizada a distribuição de lucros de 2025.",
        "Os sócios decidiram, por unanimidade, pela distribuição de lucros de 2025.",
        "Os sócios resolvem: Art. 1º Aprovar a distribuição de lucros de 2025. Art. 2º Esta"
        " deliberação entra em vigor hoje.",
        # a conta de onde o lucro sai
        "Aprovada a distribuição de lucros de 2025, à conta de reservas de lucros.",
        "Aprovada a distribuição dos lucros de 2025 registrados na conta de lucros acumulados.",
        "Aprovado o crédito dos lucros de 2025 aos sócios, à conta de lucros acumulados.",
        "Aprovada a distribuição dos lucros de 2025, a serem levados à conta de lucros a pagar.",
        "Aprovada a destinação do lucro líquido de 2025 para pagamento de dividendos.",
    ],
)
def test_as_redacoes_legitimas_continuam_ok(decisao: str) -> None:
    ext = _ler(decisao=decisao)
    assert (ext.tipo_codigo, ext.status, ext.motivos) == (TIPO, "ok", [])
    assert ext.valor("periodo_apuracao") == 2025


# ------------------------------------------------------------------ uma palavra a mais


def _com_a_mais(frase: str, palavras: str) -> Iterator[str]:
    """A frase com as palavras em cada posição de dentro dela, uma por vez."""
    for m in re.finditer(r"(?<=\S) (?=\S)", frase):
        yield f"{frase[: m.start()]} {palavras}{frase[m.start() :]}"


DECISOES = [
    APROVADA,
    "Os sócios aprovaram, por unanimidade, a distribuição de lucros apurados em 2025.",
    "A distribuição de lucros apurados em 2025 foi aprovada por unanimidade.",
    "Os sócios resolvem: 1. Aprovar a distribuição de lucros apurados em 2025.",
    "Fica aprovada a distribuição de R$ 70.000,00, a título de lucros apurados em 2025.",
]


@pytest.mark.parametrize(
    "palavras", ["quase", "a minuta da", "se houver caixa", "(sujeito a confirmação)", "o fim da"]
)
def test_uma_palavra_desconhecida_na_decisao_nunca_sai_ok(palavras: str) -> None:
    for pauta in ("", PAUTA):
        for frase in DECISOES:
            assert _ler(decisao=pauta + frase).status == "ok"
            passaram = [
                f for f in _com_a_mais(frase, palavras) if _ler(decisao=pauta + f).status == "ok"
            ]
            assert passaram == []


@pytest.mark.parametrize("evento", ["convocação", "reunião anterior", "protocolo", "vencimento"])
def test_uma_palavra_desconhecida_junto_da_data_a_deixa_de_fora(evento: str) -> None:
    for linha in (
        f"{evento} data: 22/12/2025.",
        f"{evento}\nData: 22/12/2025.",
        f"Data ({evento}): 22/12/2025.",
        f"Data: {evento} 22/12/2025.",
        f"Data: 22/12/2025 {evento}.",
        f"Data: 22/12/2025 ({evento}).",
        f"{evento} realizada em 22/12/2025.",
    ):
        assert "data_ata" not in _ler(data=linha).campos, linha


@pytest.mark.parametrize(
    "papel", ["Sócia", "Interveniente", "Controladora", "Representada", "Credora"]
)
def test_o_papel_de_outra_parte_em_volta_do_cnpj_o_deixa_de_fora(papel: str) -> None:
    nome, cnpj = LUMEN.split("\n")
    for empresa in (
        f"{papel}: {nome}\n{cnpj}",
        f"{papel}\n{nome}\n{cnpj}",
        f"{nome}\n{papel}\n{cnpj}",
        f"{nome} {papel}\n{cnpj}",
        f"{nome}\n{cnpj}\n{papel}",
        f"{nome}\n{cnpj}, {papel}",
    ):
        assert "cnpj_empresa" not in _ler(empresa=empresa).campos, empresa
