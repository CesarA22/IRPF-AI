import pytest

from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes.ferramentas import FERRAMENTAS, catalogo_para_roteador
from irpf_ai.agents.answer.routes.ferramentas.ontologia import ParamsBase
from irpf_ai.agents.answer.routes.tools import ParametroInvalidoError
from tests.unit.agents.test_contexto import LeitorFalso


async def test_criterio_desconhecido_lista_os_validos_sem_consultar() -> None:
    consultas = Consultas(LeitorFalso(), timeout_s=1.0)
    with pytest.raises(ParametroInvalidoError, match="critério desconhecido; use um destes: score"):
        await FERRAMENTAS["ranking_complexidade"].rodar(consultas, {"criterio": "idade"})
    with pytest.raises(ParametroInvalidoError, match="n"):
        await FERRAMENTAS["ranking_complexidade"].rodar(consultas, {"n": 0})
    assert consultas.itens == []


async def test_resultado_vazio_tem_motivo_e_consulta_registrada() -> None:
    consultas = Consultas(LeitorFalso([]), timeout_s=1.0)

    r = await FERRAMENTAS["ranking_complexidade"].rodar(consultas, {})

    assert r.vazio
    assert r.vazio_motivo == "não há dossiês carregados no Grafo 2"
    assert [c.ref for c in r.consultas] == ["Consulta:1"]


def test_so_itens_sem_documento_gera_apontamento() -> None:
    assert [n for n, f in FERRAMENTAS.items() if f.gera_apontamento] == ["itens_sem_documento"]


@pytest.mark.parametrize(("bruto", "codigo"), [("v3", "V03"), ("V03", "V03"), ("12", "V12")])
def test_codigo_de_verificacao_normalizado(bruto: str, codigo: str) -> None:
    assert ParamsBase(codigo=bruto).codigo == codigo


async def test_parametros_invalidos_das_ferramentas_da_ontologia() -> None:
    consultas = Consultas(LeitorFalso(), timeout_s=1.0)
    with pytest.raises(ParametroInvalidoError, match="codigo"):
        await FERRAMENTAS["base_da_verificacao"].rodar(consultas, {"codigo": "DROP"})
    with pytest.raises(ParametroInvalidoError, match="tipo"):
        await FERRAMENTAS["verificacoes"].rodar(consultas, {"tipo": "outra"})
    with pytest.raises(ParametroInvalidoError, match="dossie"):
        await FERRAMENTAS["itens_sem_documento"].rodar(consultas, {})
    assert consultas.itens == []


def test_catalogo_para_o_roteador_tem_schema_de_parametros() -> None:
    catalogo = {c["nome"]: c for c in catalogo_para_roteador()}
    assert set(catalogo) == set(FERRAMENTAS)
    ranking = catalogo["ranking_complexidade"]["parametros"]
    assert isinstance(ranking, dict)
    assert set(ranking["properties"]) == {"criterio", "n"}  # type: ignore[arg-type]


def _uso(dossie: str, n: int) -> list[list[str]]:
    return [[dossie, f"IT-{dossie}-{i:03d}"] for i in range(n)]


async def test_tipos_sinaliza_proposto_explicito_e_ausente_no_resumo_e_na_tabela() -> None:
    linhas = [
        {"tipo_codigo": "TI-A", "tipo": "A", "natureza": "ativo", "status": "aprovado",
         "usos": _uso("CT-001", 1)},
        {"tipo_codigo": "TI-B", "tipo": "B", "natureza": "ativo", "status": "proposto",
         "usos": []},
        # O Cypher projeta coalesce(..., 'proposto'); None aqui testa a segunda barreira.
        {"tipo_codigo": "TI-C", "tipo": "C", "natureza": "ativo", "status": None, "usos": []},
    ]  # fmt: skip
    consultas = Consultas(LeitorFalso(linhas), timeout_s=1.0)

    r = await FERRAMENTAS["tipos_de_ativo_e_contribuintes"].rodar(consultas, {})

    resumo = r.fatos[0]
    assert resumo.texto.startswith(
        "A ontologia tem 3 tipos de item patrimonial (2 propostos, ainda não aprovados)"
    )
    assert resumo.sinalizacoes == ["proposto"]
    por_codigo = {f.texto.split("(")[1].split(")")[0]: f for f in r.fatos[1:]}
    assert por_codigo["TI-A"].sinalizacoes == []
    assert por_codigo["TI-B"].sinalizacoes == ["proposto"]
    assert por_codigo["TI-C"].sinalizacoes == ["proposto"]
    status = {linha[1]: linha[3] for linha in r.tabelas[0].linhas}
    assert status == {"TI-A": "aprovado", "TI-B": "proposto", "TI-C": "proposto"}


@pytest.mark.parametrize(("n_itens", "truncado"), [(50, False), (51, True)])
async def test_tipos_marca_truncagem_de_refs_mantendo_a_contagem(
    n_itens: int, truncado: bool
) -> None:
    linhas = [{"tipo_codigo": "TI-A", "tipo": "A", "natureza": "ativo", "status": "aprovado",
               "usos": _uso("CT-001", n_itens)}]  # fmt: skip
    consultas = Consultas(LeitorFalso(linhas), timeout_s=1.0)

    r = await FERRAMENTAS["tipos_de_ativo_e_contribuintes"].rodar(consultas, {})

    [consulta] = r.consultas
    assert consulta.linhas[0]["n_itens"] == n_itens  # contagem exata
    assert len([x for x in consulta.refs_por_linha[0] if x.startswith("ItemPatrimonial:")]) == 50
    assert consulta.truncado is truncado
    assert ("refs_truncadas" in r.fatos[1].sinalizacoes) is truncado


def _dossie(nome: str, n_ativos: int, n_saldos: int = 0) -> dict[str, object]:
    return {
        "dossie": nome, "ano_calendario": 2026, "rotulo": [f"Titular {nome}"],
        "itens": [{"id": f"{nome}-I{i:03d}", "tipo_codigo": "TI-IMOVEL", "natureza": "ativo",
                   "pais": "BR"} for i in range(n_ativos)],
        "saldos": [{"id": f"{nome}-S{i}", "valor": 10.0} for i in range(n_saldos)],
        "fatos": [], "operacoes_familiares": [],
    }  # fmt: skip


@pytest.mark.parametrize(("n_ativos", "truncado"), [(50, False), (51, True)])
async def test_ranking_marca_truncagem_de_refs_por_criterio(n_ativos: int, truncado: bool) -> None:
    consultas = Consultas(LeitorFalso([_dossie("CT-001", n_ativos)]), timeout_s=1.0)

    r = await FERRAMENTAS["ranking_complexidade"].rodar(consultas, {"criterio": "n_ativos"})

    [consulta] = r.consultas
    assert consulta.linhas[0]["n_ativos"] == n_ativos
    assert len(consulta.refs_por_linha[0]) == 1 + 50  # Dossie + 50 itens no máximo
    assert consulta.truncado is truncado
    assert ("refs_truncadas" in r.fatos[1].sinalizacoes) is truncado


async def test_ranking_por_score_nao_perde_as_refs_de_nenhuma_metrica() -> None:
    consultas = Consultas(LeitorFalso([_dossie("CT-001", 60, n_saldos=3)]), timeout_s=1.0)

    r = await FERRAMENTAS["ranking_complexidade"].rodar(consultas, {})

    refs = r.consultas[0].refs_por_linha[0]
    assert [x for x in refs if x.startswith("Saldo:")] == [
        "Saldo:CT-001-S0", "Saldo:CT-001-S1", "Saldo:CT-001-S2"
    ]  # fmt: skip
    assert r.consultas[0].truncado is True  # 60 ativos > 50


@pytest.mark.parametrize("escala", ["linear", "log"])
async def test_texto_do_score_explica_a_escala_configurada_de_cada_criterio(escala: str) -> None:
    from irpf_ai.agents.answer.routes.ferramentas.contribuintes import RankingComplexidade
    from irpf_ai.checks.complexidade import ConfigComplexidade

    config = ConfigComplexidade.model_validate(
        {"versao": "t", "criterios": [
            {"id": "n_ativos", "nome": "Ativos", "descricao": "a", "peso": 1.0},
            {"id": "volume_patrimonial", "nome": "Volume", "descricao": "v", "peso": 2.0,
             "escala": escala},
        ]}
    )  # fmt: skip
    linhas = [
        {**_dossie("CT-001", 2, n_saldos=1)},
        {**_dossie("CT-002", 1, n_saldos=1), "saldos": [{"id": "CT-002-S0", "valor": 99_990.0}]},
    ]
    consultas = Consultas(LeitorFalso(linhas), timeout_s=1.0)

    r = await RankingComplexidade(config).rodar(consultas, {})

    definicao = r.fatos[0].texto
    assert "Ativos (peso 1, valor dividido pelo maior valor)" in definicao
    if escala == "log":
        assert "Volume (peso 2, log10(1 + valor) dividido por log10(1 + maior valor))" in definicao
    else:
        assert "Volume (peso 2, valor dividido pelo maior valor)" in definicao
    # O texto descreve a mesma conta do score: CT-001 = 1·(2/2) + 2·norm(10; 99.990).
    from decimal import Decimal

    from irpf_ai.checks.complexidade import normalizar

    esperado = 1 + 2 * normalizar(Decimal(10), Decimal(99_990), escala)  # type: ignore[arg-type]
    ct1 = next(x for x in r.consultas[0].linhas if x["dossie"] == "CT-001")
    assert Decimal(str(ct1["score"])) == esperado.quantize(Decimal("0.0001"))
