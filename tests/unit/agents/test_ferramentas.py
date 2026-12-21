import pytest

from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes.ferramentas import FERRAMENTAS, catalogo_para_roteador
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


def test_ferramentas_de_contribuintes_nao_geram_apontamento() -> None:
    assert not any(f.gera_apontamento for f in FERRAMENTAS.values())


def test_catalogo_para_o_roteador_tem_schema_de_parametros() -> None:
    catalogo = {c["nome"]: c for c in catalogo_para_roteador()}
    assert set(catalogo) == set(FERRAMENTAS)
    ranking = catalogo["ranking_complexidade"]["parametros"]
    assert isinstance(ranking, dict)
    assert set(ranking["properties"]) == {"criterio", "n"}  # type: ignore[arg-type]
