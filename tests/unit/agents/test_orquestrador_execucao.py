"""Execução encadeada do Orquestrador (#169, parte 2), com fila, grafo e Verificador falsos."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, LiteralString

import pytest

from irpf_ai.agents.orquestrador import execucao
from irpf_ai.checks.verificador import consultas
from irpf_ai.checks.verificador.apontamentos import Gravacao
from irpf_ai.checks.verificador.motor import DossieInexistenteError, Relatorio

DOSSIE = "SINT-CT-001"


class _Grafo:
    def __init__(self, *, existe: bool = True, classes: Mapping[str, int] | None = None) -> None:
        self.existe = existe
        self.classes = classes if classes is not None else {"proposto": 2}

    async def read(
        self, cypher: LiteralString, params: Mapping[str, Any] | None = None, *,
        timeout_s: float | None = None,
    ) -> list[Any]:  # fmt: skip
        if cypher == consultas.DOSSIE:
            return [{"id": DOSSIE, "ano_calendario": 2026}] if self.existe else []
        if cypher == execucao.CONSULTA_CLASSIFICACAO:
            return [{"status": s, "n": n} for s, n in self.classes.items()]
        raise AssertionError(cypher)


class _Cadeia:
    """A fila do Postgres e o Verificador de mentira, com o que cada chamada pediu."""

    def __init__(
        self, fila: dict[str, int], lote: dict[str, Any] | None = None, *, abandonados: int = 0
    ) -> None:
        self.fila = fila
        self.lote = lote or {"reservados": 0, "ok": 0, "revisao": 0, "divergencia_periodo": 0,
                             "erro": 0, "a_recuperar": []}  # fmt: skip
        self.abandonados = abandonados
        self.pedidos: list[dict[str, Any]] = []
        self.passos: list[str] = []
        self.rodadas = 0

    async def devolver(self, engine: Any, dossie: str, vence_s: int) -> int:
        assert (dossie, vence_s) == (DOSSIE, execucao.ABANDONO_S)
        self.passos.append("devolver")
        return self.abandonados

    async def processar(self, engine: Any, graph: Any, **kw: Any) -> dict[str, Any]:
        self.passos.append("processar")
        self.pedidos.append(kw)
        return self.lote

    async def contar(self, engine: Any, dossie: str) -> dict[str, int]:
        assert dossie == DOSSIE
        return self.fila

    async def rodar(self, graph: Any, dossie: str) -> Relatorio:
        self.rodadas += 1
        return Relatorio(dossie=dossie, ano_calendario=2026, versao_motor="verificador-teste",
                         verificacoes=(), verificacoes_rejeitadas=(), apontamentos=(),
                         sinalizados=(), rejeitados=(), inconclusivos=())  # fmt: skip

    async def gravar(self, graph: Any, relatorio: Relatorio) -> Gravacao:
        return Gravacao(gravados=0, encerrados=0)


async def _classificar(extracao: Any, membros: Any) -> None:
    raise AssertionError("o lote é falso: o gancho não roda aqui")


async def _orquestrar(
    cadeia: _Cadeia, grafo: _Grafo | None = None, limite: int = 2, ambiente: str = "test"
) -> Any:
    return await execucao.orquestrar(
        object(), grafo or _Grafo(), DOSSIE, limite=limite, ambiente=ambiente,  # type: ignore[arg-type]
        executar_plano=lambda plano: None, classificar=_classificar,
        devolver_abandonados=cadeia.devolver, processar_lote=cadeia.processar,
        contar_fila=cadeia.contar, rodar=cadeia.rodar, gravar=cadeia.gravar,
    )  # fmt: skip


def _estados(o: execucao.Orquestracao) -> dict[str, str]:
    return {e.nome: e.estado for e in o.etapas}


async def test_com_pendentes_o_verificador_espera_e_o_cliente_chama_de_novo() -> None:
    cadeia = _Cadeia({"pendente": 3, "concluida": 2},
                     {"reservados": 2, "ok": 2, "revisao": 0, "divergencia_periodo": 0,
                      "erro": 0, "a_recuperar": []})  # fmt: skip
    o = await _orquestrar(cadeia)

    assert cadeia.pedidos == [{"ambiente": "test", "executar_plano": cadeia.pedidos[0]["executar_plano"],
                               "limite": 2, "classificar": _classificar, "dossie": DOSSIE}]  # fmt: skip
    assert _estados(o) == {"ingestao": "concluida", "extrator": "pendente",
                           "classificador": "pendente", "verificador": "aguardando"}  # fmt: skip
    assert (o.verificador, o.chamar_de_novo, o.completa, cadeia.rodadas) == (None, True, False, 0)
    extrator = o.etapas[1].contagem
    assert (extrator["pendentes"], extrator["processados_nesta_chamada"]) == (3, 2)


async def test_fila_vazia_roda_o_verificador_e_completa() -> None:
    cadeia = _Cadeia({"concluida": 5})
    o = await _orquestrar(cadeia)

    assert _estados(o) == {"ingestao": "concluida", "extrator": "concluida",
                           "classificador": "concluida", "verificador": "concluida"}  # fmt: skip
    assert o.verificador is not None
    assert o.verificador.versao_motor == "verificador-teste"
    assert (o.completa, o.chamar_de_novo, cadeia.rodadas) == (True, False, 1)


@pytest.mark.parametrize(
    ("fila", "extrator", "completa"),
    [
        ({"concluida": 3, "erro": 1}, "com_erro", False),  # erro de extração: não está completa
        ({}, "sem_documentos", True),  # sem documento: o Verificador roda (e-CAC, declaração)
        ({"concluida": 1, "aguardando_grafo": 1}, "concluida", False),  # ingestão em andamento
    ],
)
async def test_estado_da_fila(fila: dict[str, int], extrator: str, completa: bool) -> None:
    o = await _orquestrar(_Cadeia(fila), _Grafo(classes={} if not fila else None))
    assert _estados(o)["extrator"] == extrator
    assert o.completa is completa


async def test_documento_em_andamento_em_outra_chamada_faz_esperar() -> None:
    o = await _orquestrar(_Cadeia({"em_andamento": 1, "concluida": 2}))
    assert (_estados(o)["extrator"], _estados(o)["verificador"]) == ("em_andamento", "aguardando")
    assert o.chamar_de_novo


async def test_documento_abandonado_volta_a_fila_antes_do_lote() -> None:
    """Uma chamada que morreu no meio (deploy) deixa o documento `em_andamento`. Sem devolvê-lo,
    o cliente chamaria para sempre e o Verificador nunca rodaria neste dossiê."""
    cadeia = _Cadeia({"concluida": 2}, abandonados=1)
    o = await _orquestrar(cadeia)
    assert cadeia.passos == ["devolver", "processar"]
    assert o.etapas[1].contagem["retomados_nesta_chamada"] == 1


@pytest.mark.parametrize(
    ("fila", "classes", "classificador", "completa"),
    [
        # extraído e sem proposta: o Classificador falhou neste documento
        ({"concluida": 2}, {"proposto": 1, "sem_classificacao": 1}, "com_erro", False),
        # a abstenção é um resultado do Classificador, não uma falha
        ({"concluida": 2}, {"proposto": 1, "abstencao": 1}, "concluida", True),
        # só falta o documento que a ingestão ainda não confirmou no grafo
        ({"concluida": 1, "aguardando_grafo": 1}, {"proposto": 1, "sem_classificacao": 1},
         "aguardando", False),
        # um à espera da ingestão não esconde a falha do outro
        ({"concluida": 2, "aguardando_grafo": 1}, {"proposto": 1, "sem_classificacao": 2},
         "com_erro", False),
        ({}, {}, "sem_documentos", True),
    ],
)  # fmt: skip
async def test_classificador_so_conclui_com_todo_documento_classificado(
    fila: dict[str, int], classes: dict[str, int], classificador: str, completa: bool
) -> None:
    o = await _orquestrar(_Cadeia(fila), _Grafo(classes=classes))
    assert _estados(o)["classificador"] == classificador
    assert (o.completa, o.chamar_de_novo) == (completa, False)


async def test_production_e_recusada_antes_de_tocar_em_qualquer_coisa() -> None:
    """O Extrator não grava em production (ADR 0009): a rota não pode contornar a guarda."""
    cadeia = _Cadeia({"pendente": 1})
    with pytest.raises(execucao.AmbienteRecusadoError):
        await _orquestrar(cadeia, _Grafo(existe=False), ambiente="production")
    assert (cadeia.passos, cadeia.rodadas) == ([], 0)


async def test_dossie_inexistente_nao_toca_a_fila() -> None:
    cadeia = _Cadeia({})
    with pytest.raises(DossieInexistenteError):
        await _orquestrar(cadeia, _Grafo(existe=False))
    assert cadeia.passos == []
