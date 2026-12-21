from decimal import Decimal

import pytest
from pydantic import BaseModel, ConfigDict, Field

from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes.tools import (
    Fato,
    Ferramenta,
    ParametroInvalidoError,
    ResultadoFerramenta,
    Tabela,
    casa_termo,
    fmt_brl,
    fmt_int,
    lista_pt,
    para_decimal,
)
from tests.unit.agents.test_contexto import LeitorFalso


@pytest.mark.parametrize(
    ("termo", "alvos", "casa"),
    [
        ("imóveis", ("TI-IMOVEL", "Imóvel"), True),
        ("participações societárias", ("TI-PARTICIPACAO-SOCIETARIA", "Participação societária"),
         True),
        ("TI-IMOVEL", ("TI-IMOVEL", "Imóvel"), True),
        ("ações", ("TI-ACOES-CUSTODIA", "Ações e ativos em custódia"), True),
        ("conta bancária", ("TI-CONTA-APLICACAO", "Conta bancária ou aplicação financeira"),
         True),
        ("imóvel no exterior", ("TI-IMOVEL", "Imóvel"), False),
        ("de", ("TI-IMOVEL", "Imóvel"), False),  # só stopword não casa nada
    ],
)  # fmt: skip
def test_casa_termo_sem_acento_e_no_singular(
    termo: str, alvos: tuple[str, ...], casa: bool
) -> None:
    assert casa_termo(termo, *alvos) is casa


def test_formatacao_pt_br() -> None:
    assert fmt_int(1234567) == "1.234.567"
    assert fmt_brl(Decimal("1234567.8")) == "R$ 1.234.567,80"
    assert fmt_brl(para_decimal(0.1 + 0.2)) == "R$ 0,30"
    assert lista_pt(["a"]) == "a"
    assert lista_pt(["a", "b", "c"]) == "a, b e c"


def test_tabela_em_markdown_escapa_barras() -> None:
    tabela = Tabela(titulo="T", colunas=["A", "B"], linhas=[["x|y", "z"]],
                    citacoes_por_linha=[["Consulta:1"]])  # fmt: skip
    assert tabela.markdown() == "**T**\n\n| A | B |\n|---|---|\n| x\\|y | z |"


class ParamsEco(BaseModel):
    model_config = ConfigDict(extra="forbid")

    n: int = Field(ge=1, le=3)


class Eco(Ferramenta[ParamsEco]):
    nome = "eco"
    descricao = "devolve n fatos"
    parametros = ParamsEco

    async def executar(self, consultas: Consultas, params: ParamsEco) -> ResultadoFerramenta:
        linhas, ms = await consultas.ler("RETURN 1")
        c = consultas.registrar(
            rota="ferramenta", ferramenta=self.nome, cypher="RETURN 1", params={},
            linhas=linhas, refs_por_linha=[], latency_ms=ms,
        )  # fmt: skip
        fatos = [Fato(texto=f"fato {i}", citacoes=[c.ref]) for i in range(params.n - 1)]
        return self.resultado([c], fatos)


async def test_ferramenta_valida_parametros_antes_de_consultar() -> None:
    consultas = Consultas(LeitorFalso(), timeout_s=1.0)

    with pytest.raises(ParametroInvalidoError, match="parâmetros inválidos para eco: n"):
        await Eco().rodar(consultas, {"n": 9})
    with pytest.raises(ParametroInvalidoError, match="campo extra") as exc_info:
        await Eco().rodar(consultas, {"n": 1, "<cpf:abc>; DROP": "x"})
    assert "DROP" not in str(exc_info.value)  # a chave vinda da entrada não vai para a mensagem

    assert consultas.itens == []


async def test_resultado_sem_fatos_e_vazio_com_motivo_padrao() -> None:
    consultas = Consultas(LeitorFalso([{"x": 1}]), timeout_s=1.0)

    vazio = await Eco().rodar(consultas, {"n": 1})
    cheio = await Eco().rodar(consultas, {"n": 3})

    assert (vazio.vazio, vazio.vazio_motivo) == (True, "a consulta não encontrou registros")
    assert (cheio.vazio, cheio.vazio_motivo) == (False, None)
    assert [c.ref for c in consultas.itens] == ["Consulta:1", "Consulta:2"]
