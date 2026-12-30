"""Execução encadeada do Orquestrador (#169, parte 2), com fila, grafo e Verificador falsos."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, LiteralString

import pytest

from irpf_ai.agents.orquestrador import execucao
from irpf_ai.checks.verificador import consultas
from irpf_ai.checks.verificador.apontamentos import Gravacao, RodadaUltrapassadaError
from irpf_ai.checks.verificador.motor import AvisoDossie, DossieInexistenteError, Relatorio

DOSSIE = "SINT-CT-001"


def _docs(**contagens: int) -> dict[str, str]:
    """Documentos por status, quando a identidade de cada um não importa: `{hash: status}`."""
    return {f"{status}-{i}": status for status, n in contagens.items() for i in range(n)}


class _Grafo:
    """`classes`: o status da classificação de cada documento que está no grafo, pelo hash."""

    def __init__(self, *, existe: bool = True, classes: Mapping[str, str] | None = None) -> None:
        self.existe = existe
        self.classes = classes

    async def read(
        self, cypher: LiteralString, params: Mapping[str, Any] | None = None, *,
        timeout_s: float | None = None,
    ) -> list[Any]:  # fmt: skip
        if cypher == consultas.DOSSIE:
            return [{"id": DOSSIE, "ano_calendario": 2026}] if self.existe else []
        if cypher == execucao.CONSULTA_CLASSIFICACAO:
            return [{"hash": h, "status": s} for h, s in (self.classes or {}).items()]
        raise AssertionError(cypher)


class _Cadeia:
    """A fila do Postgres (o status de cada documento, pelo hash) e o Verificador de mentira."""

    def __init__(
        self, fila: dict[str, str], lote: dict[str, Any] | None = None, *, abandonados: int = 0
    ) -> None:
        self.leituras = [fila]  # a última se repete
        self.lote = lote or {"reservados": 0, "ok": 0, "revisao": 0, "divergencia_periodo": 0,
                             "erro": 0, "perdidos": 0, "a_recuperar": []}  # fmt: skip
        self.abandonados = abandonados
        self.pedidos: list[dict[str, Any]] = []
        self.passos: list[str] = []
        self.rodadas = 0
        self.ultrapassada = False
        self.aviso: AvisoDossie | None = None

    async def devolver(self, engine: Any, dossie: str, vence_s: int) -> int:
        assert (dossie, vence_s) == (DOSSIE, execucao.ABANDONO_S)
        self.passos.append("devolver")
        return self.abandonados

    async def processar(self, engine: Any, graph: Any, **kw: Any) -> dict[str, Any]:
        self.passos.append("processar")
        self.pedidos.append(kw)
        return self.lote

    async def ler(self, engine: Any, dossie: str) -> dict[str, str]:
        assert dossie == DOSSIE
        return self.leituras.pop(0) if len(self.leituras) > 1 else self.leituras[0]

    async def rodar(self, graph: Any, dossie: str) -> Relatorio:
        self.rodadas += 1
        return Relatorio(dossie=dossie, ano_calendario=2026, versao_motor="verificador-teste",
                         verificacoes=(), verificacoes_rejeitadas=(), apontamentos=(),
                         sinalizados=(), rejeitados=(), inconclusivos=(),
                         documentos_nao_carregados=self.aviso)  # fmt: skip

    async def gravar(self, graph: Any, relatorio: Relatorio) -> Gravacao:
        if self.ultrapassada:
            raise RodadaUltrapassadaError(DOSSIE)
        return Gravacao(gravados=0, encerrados=0)


async def _classificar(extracao: Any, membros: Any) -> None:
    raise AssertionError("o lote é falso: o gancho não roda aqui")


async def _orquestrar(
    cadeia: _Cadeia, grafo: _Grafo | None = None, limite: int = 2, ambiente: str = "test"
) -> Any:
    # sem `grafo`: todo documento da fila está no grafo e foi classificado
    grafo = grafo or _Grafo(classes=dict.fromkeys(cadeia.leituras[-1], "proposto"))
    return await execucao.orquestrar(
        object(), grafo, DOSSIE, limite=limite, ambiente=ambiente,  # type: ignore[arg-type]
        executar_plano=lambda plano: None, classificar=_classificar,
        devolver_abandonados=cadeia.devolver, processar_lote=cadeia.processar,
        ler_fila=cadeia.ler, rodar=cadeia.rodar, gravar=cadeia.gravar,
    )  # fmt: skip


def _estados(o: execucao.Orquestracao) -> dict[str, str]:
    return {e.nome: e.estado for e in o.etapas}


async def test_com_pendentes_o_verificador_espera_e_o_cliente_chama_de_novo() -> None:
    cadeia = _Cadeia(_docs(pendente=3, concluida=2),
                     {"reservados": 2, "ok": 1, "revisao": 0, "divergencia_periodo": 0,
                      "erro": 0, "perdidos": 1, "a_recuperar": []})  # fmt: skip
    o = await _orquestrar(cadeia)

    assert cadeia.pedidos == [{"ambiente": "test", "executar_plano": cadeia.pedidos[0]["executar_plano"],
                               "limite": 2, "classificar": _classificar, "dossie": DOSSIE}]  # fmt: skip
    assert _estados(o) == {"ingestao": "concluida", "extrator": "pendente",
                           "classificador": "pendente", "verificador": "aguardando"}  # fmt: skip
    assert (o.verificador, o.chamar_de_novo, o.completa, cadeia.rodadas) == (None, True, False, 0)
    extrator = o.etapas[1].contagem
    assert (extrator["pendentes"], extrator["processados_nesta_chamada"]) == (3, 2)
    assert extrator["nesta_chamada_perdidos"] == 1


async def test_fila_vazia_roda_o_verificador_e_completa() -> None:
    cadeia = _Cadeia(_docs(concluida=5))
    o = await _orquestrar(cadeia)

    assert _estados(o) == {"ingestao": "concluida", "extrator": "concluida",
                           "classificador": "concluida", "verificador": "concluida"}  # fmt: skip
    assert o.verificador is not None
    assert o.verificador.versao_motor == "verificador-teste"
    assert o.verificador.documentos_carregados
    assert (o.completa, o.chamar_de_novo, cadeia.rodadas) == (True, False, 1)


async def test_dossie_sem_documentos_carregados_aparece_no_resumo() -> None:
    """#347: o resumo diz que a completude não foi avaliada item a item."""
    cadeia = _Cadeia(_docs(concluida=1))
    cadeia.aviso = AvisoDossie(dossie=DOSSIE, ref=f"Dossie:{DOSSIE}", mensagem="sem documentos",
                               suprimidos=(("V02", 3),))  # fmt: skip
    o = await _orquestrar(cadeia)
    assert o.verificador is not None
    assert not o.verificador.documentos_carregados


@pytest.mark.parametrize(
    ("fila", "extrator", "completa"),
    [
        (_docs(concluida=3, erro=1), "com_erro", False),  # erro de extração: não está completa
        ({}, "sem_documentos", True),  # sem documento: o Verificador roda (e-CAC, declaração)
        (_docs(concluida=1, aguardando_grafo=1), "concluida", False),  # ingestão em andamento
    ],
)
async def test_estado_da_fila(fila: dict[str, str], extrator: str, completa: bool) -> None:
    o = await _orquestrar(_Cadeia(fila))
    assert _estados(o)["extrator"] == extrator
    assert o.completa is completa


async def test_documento_em_andamento_em_outra_chamada_faz_esperar() -> None:
    o = await _orquestrar(_Cadeia(_docs(em_andamento=1, concluida=2)))
    assert (_estados(o)["extrator"], _estados(o)["verificador"]) == ("em_andamento", "aguardando")
    assert o.chamar_de_novo


async def test_documento_abandonado_volta_a_fila_antes_do_lote() -> None:
    """Uma chamada que morreu no meio (deploy) deixa o documento `em_andamento`. Sem devolvê-lo,
    o cliente chamaria para sempre e o Verificador nunca rodaria neste dossiê."""
    cadeia = _Cadeia(_docs(concluida=2), abandonados=1)
    o = await _orquestrar(cadeia)
    assert cadeia.passos == ["devolver", "processar"]
    assert o.etapas[1].contagem["retomados_nesta_chamada"] == 1


FEITO, FALHO, ESPERA = "a" * 64, "b" * 64, "c" * 64


@pytest.mark.parametrize(
    ("fila", "classes", "classificador", "completa"),
    [
        # extraído e sem proposta: o Classificador falhou neste documento
        ({FEITO: "concluida", FALHO: "concluida"},
         {FEITO: "proposto", FALHO: "sem_classificacao"}, "com_erro", False),
        # a abstenção é um resultado do Classificador, não uma falha
        ({FEITO: "concluida", FALHO: "concluida"},
         {FEITO: "proposto", FALHO: "abstencao"}, "concluida", True),
        # só falta o documento que já está no grafo e espera a ingestão liberar
        ({FEITO: "concluida", ESPERA: "aguardando_grafo"},
         {FEITO: "proposto", ESPERA: "sem_classificacao"}, "aguardando", False),
        # quem espera, no grafo ou ainda fora dele, não esconde a falha do outro
        ({FALHO: "concluida", ESPERA: "aguardando_grafo"},
         {FALHO: "sem_classificacao", ESPERA: "sem_classificacao"}, "com_erro", False),
        ({FALHO: "concluida", ESPERA: "aguardando_grafo"},
         {FALHO: "sem_classificacao"}, "com_erro", False),
        # no grafo como da ingestão, mas fora da fila: a cadeia nunca o classificaria
        ({FEITO: "concluida"},
         {FEITO: "proposto", FALHO: "sem_classificacao"}, "com_erro", False),
        ({}, {}, "sem_documentos", True),
    ],
)  # fmt: skip
async def test_classificador_so_conclui_com_todo_documento_classificado(
    fila: dict[str, str], classes: dict[str, str], classificador: str, completa: bool
) -> None:
    o = await _orquestrar(_Cadeia(fila), _Grafo(classes=classes))
    assert _estados(o)["classificador"] == classificador
    assert (o.completa, o.chamar_de_novo) == (completa, False)
    assert not any(h in o.model_dump_json() for h in (FEITO, FALHO, ESPERA))  # só contagens


async def test_documento_que_chega_entre_as_duas_leituras_nao_e_falha() -> None:
    """A fila é lida antes do grafo: um documento registrado no meio aparece só no grafo. A
    segunda leitura da fila o encontra pendente, e o cliente chama de novo."""
    cadeia = _Cadeia({FEITO: "concluida"})
    cadeia.leituras.append({FEITO: "concluida", ESPERA: "pendente"})
    o = await _orquestrar(cadeia, _Grafo(classes={FEITO: "proposto", ESPERA: "sem_classificacao"}))
    assert (_estados(o)["classificador"], o.chamar_de_novo) == ("pendente", True)


async def test_rodada_ultrapassada_nao_completa_e_pede_nova_chamada() -> None:
    cadeia = _Cadeia(_docs(concluida=2))
    cadeia.ultrapassada = True
    o = await _orquestrar(cadeia)
    assert (_estados(o)["verificador"], o.verificador) == ("pendente", None)
    assert (o.completa, o.chamar_de_novo) == (False, True)


async def test_production_e_recusada_antes_de_tocar_em_qualquer_coisa() -> None:
    """O Extrator não grava em production (ADR 0009): a rota não pode contornar a guarda."""
    cadeia = _Cadeia(_docs(pendente=1))
    with pytest.raises(execucao.AmbienteRecusadoError):
        await _orquestrar(cadeia, _Grafo(existe=False), ambiente="production")
    assert (cadeia.passos, cadeia.rodadas) == ([], 0)


async def test_dossie_inexistente_nao_toca_a_fila() -> None:
    cadeia = _Cadeia({})
    with pytest.raises(DossieInexistenteError):
        await _orquestrar(cadeia, _Grafo(existe=False))
    assert cadeia.passos == []
