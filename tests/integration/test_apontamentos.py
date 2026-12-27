"""Apontamento no Grafo 2 (#132) contra um Neo4j 5 real.

Roda no Neo4j exclusivo do módulo (`neo4j_exclusivo`): o rótulo `:TesteApontamentos` e o hash fixo
do documento não separam duas execuções no mesmo banco (rodada 1 do Lince no PR #296). Todo nó do
teste leva o rótulo, e só eles são apagados.
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Mapping
from typing import Any, ClassVar, LiteralString

import pytest
from neo4j import AsyncGraphDatabase, GraphDatabase

from irpf_ai.checks.verificador import consultas, decisoes
from irpf_ai.checks.verificador.apontamentos import (
    ABRIR_RODADA,
    ENCERRAR,
    EvidenciaForaDoDossieError,
    Gravacao,
    RodadaUltrapassadaError,
    gravar,
)
from irpf_ai.checks.verificador.contrato import Achado, LeitorGrafo, ValorComparado
from irpf_ai.checks.verificador.motor import VERSAO_MOTOR, Relatorio, id_apontamento, rodar
from irpf_ai.graph.client import GraphClient
from irpf_ai.graph.documentos import INTEGRAR
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

HASH_DO_DOSSIE, HASH_DE_OUTRO = "a1" * 32, "b2" * 32


class _Leitor:
    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Any]:
        if cypher == consultas.DOSSIE:
            return [{"id": dict(params or {})["dossie"], "ano_calendario": 2026}]
        return [
            {"codigo": c, "nome": c, "tipo": "completude", "status": s, "ano_inicio": None,
             "ano_fim": None, "base_legal": ["Dispositivo:lei-9250-art-25"]}
            for c, s in (("V02", self.status_v02), ("V03", "aprovado"))
        ]  # fmt: skip

    def __init__(self, status_v02: str = "aprovado") -> None:
        self.status_v02 = status_v02


async def _aprovados(leitor: LeitorGrafo, refs: list[str], timeout_s: float) -> Mapping[str, str]:
    return dict.fromkeys(refs, "aprovado")


class _Regra:
    codigo: ClassVar[str] = "V02"
    versao: ClassVar[str] = "v02-teste.1"

    def __init__(self, achados: list[Achado]) -> None:
        self.achados = achados

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        return self.achados


def _achado(
    alvo: str,
    documentos: tuple[str, ...] = (HASH_DO_DOSSIE,),
    refs: tuple[str, ...] = (),
    ref_documento: str = "Saldo:informe",
) -> Achado:
    return Achado(
        verificacao="V02",
        alvo=alvo,
        situacao="divergente",
        explicacao="Saldo do informe difere do declarado.",
        documentos=tuple(f"Documento:{h}" for h in documentos),
        refs=("TipoDocumento:TD-INFORME-FINANCEIRO", *refs),
        valores=(
            ValorComparado(
                campo="saldo",
                unidade="BRL",
                declarado="78150.40",
                no_documento="81234.56",
                ref_declarado="Saldo:declarado",
                ref_documento=ref_documento,
            ),
        ),
        status_grafo1=("aprovado",),
    )


async def _relatorio(
    dossie: str, *alvos: str, status_v02: str = "aprovado", **extra: Any
) -> Relatorio:
    regra = _Regra([_achado(a, **extra) for a in alvos])
    return await rodar(_Leitor(status_v02), dossie, regras={"V02": regra}, resolver=_aprovados)


@pytest.fixture
def dossie(neo4j_exclusivo: Neo4jConn) -> Any:
    dossie, outro = f"TESTE-AP-{uuid.uuid4().hex[:8]}", f"TESTE-AP-{uuid.uuid4().hex[:8]}"
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as driver:
        driver.execute_query(
            "CREATE (d:Dossie:Contribuinte:TesteApontamentos {id: $d, ano_calendario: 2026}),"
            " (o:Dossie:Contribuinte:TesteApontamentos {id: $o, ano_calendario: 2026}),"
            " (:Documento:Contribuinte:TesteApontamentos {hash: $h1})-[:INTEGRA]->(d),"
            " (:Documento:Contribuinte:TesteApontamentos {hash: $h2})-[:INTEGRA]->(o)",
            {"d": dossie, "o": outro, "h1": HASH_DO_DOSSIE, "h2": HASH_DE_OUTRO},
        )
        yield dossie
        driver.execute_query(
            "MATCH (a:Apontamento) WHERE a.dossie_id IN [$d, $o] DETACH DELETE a",
            {"d": dossie, "o": outro},
        )
        driver.execute_query("MATCH (n:TesteApontamentos) DETACH DELETE n")


@pytest.fixture
async def cliente(neo4j_exclusivo: Neo4jConn) -> AsyncIterator[GraphClient]:
    driver = AsyncGraphDatabase.driver(
        neo4j_exclusivo.uri, auth=(neo4j_exclusivo.username, neo4j_exclusivo.password)
    )
    yield GraphClient(driver, database="neo4j", query_timeout_s=10.0)
    await driver.close()


async def _apontamentos(cliente: GraphClient, dossie: str) -> list[dict[str, Any]]:
    registros = await cliente.read(
        "MATCH (:Dossie {id: $d})-[:TEM_APONTAMENTO]->(a:Apontamento) "
        "OPTIONAL MATCH (a)-[:FUNDAMENTADO_EM]->(doc:Documento) "
        "RETURN a {.*} AS a, collect(doc.hash) AS documentos ORDER BY a.alvo",
        {"d": dossie},
    )
    return [{**r["a"], "documentos": r["documentos"]} for r in registros]


async def test_gravar_de_novo_nao_duplica_e_so_liga_documento_do_dossie(
    cliente: GraphClient, dossie: str
) -> None:
    alvo = f"ItemPatrimonial:{dossie}/conta"
    relatorio = await _relatorio(dossie, alvo)

    primeira = await gravar(cliente, relatorio)
    segunda = await gravar(cliente, relatorio)

    assert (primeira.gravados, segunda.gravados, segunda.encerrados) == (1, 1, 0)
    [ap] = await _apontamentos(cliente, dossie)
    assert ap["id"] == id_apontamento(dossie, "V02", alvo)
    assert ap["documentos"] == [HASH_DO_DOSSIE]
    assert ap["decisao"] == "aberto"
    assert ap["vigente"] is True
    assert (ap["verificacao_codigo"], ap["situacao"], ap["alvo"]) == ("V02", "divergente", alvo)
    assert (ap["versao_carga"], ap["versao_regra"]) == (VERSAO_MOTOR, "v02-teste.1")
    assert ap["base_legal"] == ["Dispositivo:lei-9250-art-25"]
    assert "TipoDocumento:TD-INFORME-FINANCEIRO" in ap["refs"]
    [valor] = json.loads(ap["valores_json"])
    assert (valor["diferenca"], valor["confere"]) == ("3084.16", False)


async def test_decisao_humana_sobrevive_a_rodada_e_a_vigencia(
    cliente: GraphClient, dossie: str
) -> None:
    alvo = f"ItemPatrimonial:{dossie}/conta"
    await gravar(cliente, await _relatorio(dossie, alvo))
    await cliente.write(
        "MATCH (a:Apontamento {id: $id}) SET a.decisao = 'confirmado', a.confirmado_por = 'x'",
        {"id": id_apontamento(dossie, "V02", alvo)},
    )

    await gravar(cliente, await _relatorio(dossie, alvo))
    assert (await _apontamentos(cliente, dossie))[0]["decisao"] == "confirmado"

    # O documento chegou: a V02 rodou e não achou mais nada. O apontamento fica, encerrado.
    sem_achado = await gravar(cliente, await _relatorio(dossie))
    [ap] = await _apontamentos(cliente, dossie)
    assert (sem_achado.encerrados, ap["vigente"], ap["decisao"]) == (1, False, "confirmado")
    assert ap["encerrado_em"] is not None

    # Voltou a faltar: o mesmo nó volta a valer, com a decisão de antes.
    await gravar(cliente, await _relatorio(dossie, alvo))
    [ap] = await _apontamentos(cliente, dossie)
    assert (ap["vigente"], ap.get("encerrado_em"), ap["decisao"]) == (True, None, "confirmado")


# --------------------------------------------- rodadas concorrentes (revisão do #217)


async def _lido_agora(cliente: GraphClient, relatorio: Relatorio) -> Relatorio:
    """O relatório como se o motor tivesse começado a ler o dossiê neste momento."""
    [d] = await cliente.read(consultas.DOSSIE, {"dossie": relatorio.dossie})
    return relatorio.model_copy(update={"rodada_anterior": d["rodada"]})


@pytest.mark.parametrize("o_antigo_achou", [False, True])
async def test_relatorio_ultrapassado_nao_encerra_nem_reabre(
    cliente: GraphClient, dossie: str, o_antigo_achou: bool
) -> None:
    """Duas rodadas leram o dossiê ao mesmo tempo e discordam: vale a que gravou primeiro. O
    relatório antigo nem encerra o que ela apontou, nem aponta o que ela já não achou."""
    alvo = f"ItemPatrimonial:{dossie}/conta"
    com, sem = await _relatorio(dossie, alvo), await _relatorio(dossie)
    antigo = await _lido_agora(cliente, com if o_antigo_achou else sem)
    novo = await _lido_agora(cliente, sem if o_antigo_achou else com)

    await gravar(cliente, novo)
    depois_do_novo = await _apontamentos(cliente, dossie)
    with pytest.raises(RodadaUltrapassadaError):
        await gravar(cliente, antigo)
    assert await _apontamentos(cliente, dossie) == depois_do_novo
    assert len(depois_do_novo) == (0 if o_antigo_achou else 1)

    await gravar(cliente, await _lido_agora(cliente, novo))  # lido de novo, grava


async def test_o_motor_le_a_marca_que_a_gravacao_deixou(cliente: GraphClient, dossie: str) -> None:
    primeira = await rodar(cliente, dossie, regras={})
    assert primeira.rodada_anterior == "nenhuma"
    await gravar(cliente, primeira)
    segunda = await rodar(cliente, dossie, regras={})
    assert segunda.rodada_anterior not in (None, "nenhuma")
    await gravar(cliente, segunda)
    with pytest.raises(RodadaUltrapassadaError):
        await gravar(cliente, segunda)  # a marca é de uma rodada só


async def test_evidencia_recusada_nao_conta_como_rodada(cliente: GraphClient, dossie: str) -> None:
    alvo = f"ItemPatrimonial:{dossie}/conta"
    ruim = await _lido_agora(cliente, await _relatorio(dossie, alvo, documentos=(HASH_DE_OUTRO,)))
    bom = await _lido_agora(cliente, await _relatorio(dossie, alvo))
    with pytest.raises(EvidenciaForaDoDossieError):
        await gravar(cliente, ruim)
    assert (await gravar(cliente, bom)).gravados == 1


async def test_gravacoes_ao_mesmo_tempo_se_enfileiram_e_so_uma_vale(
    cliente: GraphClient, dossie: str
) -> None:
    """A segunda espera a primeira confirmar e então lê a marca nova, não a que havia quando
    começou: sem a trava antes da leitura, as duas gravariam."""
    relatorio = await _lido_agora(cliente, await _relatorio(dossie))
    async with cliente.write_session() as sessao:
        outra = await sessao.begin_transaction()
        await (await outra.run(ABRIR_RODADA, dossie=dossie)).consume()
        espera = asyncio.create_task(gravar(cliente, relatorio))
        await asyncio.sleep(1)
        assert not espera.done()
        await outra.commit()
    with pytest.raises(RodadaUltrapassadaError):
        await espera

    relatorio = await _lido_agora(cliente, relatorio)
    respostas = await asyncio.gather(
        *(gravar(cliente, relatorio) for _ in range(8)), return_exceptions=True
    )
    assert sum(isinstance(r, Gravacao) for r in respostas) == 1
    assert sum(isinstance(r, RodadaUltrapassadaError) for r in respostas) == 7


async def test_verificacao_que_nao_rodou_nao_encerra_os_apontamentos_dela(
    cliente: GraphClient, dossie: str
) -> None:
    alvo = f"FatoFiscal:{dossie}/darf"
    await cliente.write(
        "MATCH (d:Dossie {id: $d}) CREATE (d)-[:TEM_APONTAMENTO]->(:Apontamento:Contribuinte "
        "{id: $id, dossie_id: $d, verificacao_codigo: 'V03', alvo: $alvo, vigente: true})",
        {"d": dossie, "id": id_apontamento(dossie, "V03", alvo), "alvo": alvo},
    )

    resultado = await gravar(cliente, await _relatorio(dossie))  # V03 não tem regra

    assert resultado.encerrados == 0
    assert [a["vigente"] for a in await _apontamentos(cliente, dossie)] == [True]


# ------------------------------------------------------------------ rodada 1 do Lince no #136


@pytest.mark.parametrize(
    ("documentos", "refs", "ref_documento"),
    [
        ((HASH_DO_DOSSIE, HASH_DE_OUTRO), (), "Saldo:informe"),  # misto, em documentos
        ((HASH_DO_DOSSIE,), (f"Documento:{HASH_DE_OUTRO}",), "Saldo:informe"),  # misto, em refs
        ((HASH_DE_OUTRO,), (), "Saldo:informe"),  # só alheio
        (("c3" * 32,), (), "Saldo:informe"),  # documento que não existe
        ((HASH_DO_DOSSIE,), (), f"Documento:{HASH_DE_OUTRO}"),  # alheio só no valor comparado
    ],
    ids=["misto-documentos", "misto-refs", "so-alheio", "inexistente", "so-no-valor"],
)
async def test_evidencia_fora_do_dossie_recusa_e_preserva_a_rodada_anterior(
    cliente: GraphClient,
    dossie: str,
    documentos: tuple[str, ...],
    refs: tuple[str, ...],
    ref_documento: str,
) -> None:
    alvo = f"ItemPatrimonial:{dossie}/conta"
    await gravar(cliente, await _relatorio(dossie, alvo))
    antes = await _apontamentos(cliente, dossie)

    with pytest.raises(EvidenciaForaDoDossieError):
        await gravar(
            cliente,
            await _relatorio(
                dossie, alvo, documentos=documentos, refs=refs, ref_documento=ref_documento
            ),
        )

    depois = await _apontamentos(cliente, dossie)
    assert depois == antes
    assert depois[0]["documentos"] == [HASH_DO_DOSSIE]
    assert f"Documento:{HASH_DE_OUTRO}" not in depois[0]["refs"]
    assert HASH_DE_OUTRO not in depois[0]["valores_json"]


async def test_documento_do_dossie_so_no_valor_e_citado_e_fundamenta(
    cliente: GraphClient, dossie: str
) -> None:
    """O documento citado só num lado da comparação é evidência: entra em refs e vira
    FUNDAMENTADO_EM, como os de `documentos`."""
    alvo = f"ItemPatrimonial:{dossie}/conta"
    ref = f"Documento:{HASH_DO_DOSSIE}"

    await gravar(cliente, await _relatorio(dossie, alvo, documentos=(), ref_documento=ref))

    [ap] = await _apontamentos(cliente, dossie)
    assert ap["documentos"] == [HASH_DO_DOSSIE]
    assert ref in ap["refs"]
    assert "Saldo:declarado" in ap["refs"]


async def test_pendencia_por_documento_faltante_pode_vir_sem_documento(
    cliente: GraphClient, dossie: str
) -> None:
    alvo = f"ItemPatrimonial:{dossie}/imovel"

    resultado = await gravar(cliente, await _relatorio(dossie, alvo, documentos=()))

    assert resultado.gravados == 1
    assert (await _apontamentos(cliente, dossie))[0]["documentos"] == []


async def test_verificacao_rejeitada_encerra_os_apontamentos_e_guarda_a_decisao(
    cliente: GraphClient, dossie: str
) -> None:
    alvo = f"ItemPatrimonial:{dossie}/conta"
    await gravar(cliente, await _relatorio(dossie, alvo))
    await cliente.write(
        "MATCH (a:Apontamento {id: $id}) SET a.decisao = 'descartado'",
        {"id": id_apontamento(dossie, "V02", alvo)},
    )

    resultado = await gravar(cliente, await _relatorio(dossie, alvo, status_v02="rejeitado"))

    [ap] = await _apontamentos(cliente, dossie)
    assert resultado.encerrados == 1
    assert (ap["vigente"], ap["motivo_encerramento"], ap["decisao"]) == (
        False, "verificacao_rejeitada", "descartado",
    )  # fmt: skip


class _SemNormativo:
    codigo: ClassVar[str] = "V97"
    versao: ClassVar[str] = "v97-teste.1"

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
        return [
            Achado(verificacao="V97", alvo=f"Dossie:{dossie}", situacao="pendente",
                   explicacao="Teste de base legal.", status_grafo1=("aprovado",))
        ]  # fmt: skip


@pytest.fixture
def base_legal(neo4j_exclusivo: Neo4jConn) -> Any:
    """Verificação de teste V97 com três fundamentos aprovados: vigente, vencido em 2025 e
    retirado (ADR 0005: `situacao = retirado`, `ano_fim = 0`)."""
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    marca = uuid.uuid4().hex[:8]
    ids = {k: f"teste-ap-{marca}-{k}" for k in ("vigente", "vencido", "retirado")}
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as driver:
        driver.execute_query(
            "CREATE (v:Verificacao:Normativo:TesteApontamentos {codigo: 'V97', nome: 'Teste',"
            " tipo: 'completude', status: 'aprovado'}),"
            " (:Dispositivo:Normativo:TesteApontamentos {id: $vigente, status: 'aprovado',"
            "   ano_inicio: 2020})-[:FUNDAMENTA {status: 'aprovado'}]->(v),"
            " (:Dispositivo:Normativo:TesteApontamentos {id: $vencido, status: 'aprovado',"
            "   ano_fim: 2025})-[:FUNDAMENTA {status: 'aprovado'}]->(v),"
            " (:Dispositivo:Normativo:TesteApontamentos {id: $retirado, status: 'aprovado',"
            "   situacao: 'retirado', ano_fim: 0})-[:FUNDAMENTA {status: 'aprovado'}]->(v)",
            ids,
        )
        yield ids
        driver.execute_query("MATCH (n:TesteApontamentos) DETACH DELETE n")


async def test_ano_ausente_da_ingestao_nao_afirma_base_legal(
    cliente: GraphClient, base_legal: dict[str, str]
) -> None:
    """Caminho real do #101: o documento chega com ano, o dossiê nasce sem. Sem ano, a base
    legal volta vazia; com o ano 2026, só o fundamento vigente (nem o vencido nem o retirado)."""
    dossie = f"TESTE-AP-{uuid.uuid4().hex[:8]}"
    await cliente.write(
        INTEGRAR,
        {"hash": "d4" * 32, "dossie_id": dossie, "id": f"doc-{dossie}", "mime": "application/pdf",
         "paginas": 1, "ano_calendario": 2026},
    )  # fmt: skip
    try:
        await cliente.write("MATCH (d:Dossie {id: $d}) SET d:TesteApontamentos", {"d": dossie})
        regras = {"V97": _SemNormativo()}

        sem_ano = await rodar(cliente, dossie, regras=regras)
        await cliente.write("MATCH (d:Dossie {id: $d}) SET d.ano_calendario = 2026", {"d": dossie})
        com_ano = await rodar(cliente, dossie, regras=regras)

        v97 = {
            r.ano_calendario: next(v for v in r.verificacoes if v.codigo == "V97")
            for r in (sem_ano, com_ano)
        }
        assert v97[None].base_legal == ()
        assert v97[2026].base_legal == (f"Dispositivo:{base_legal['vigente']}",)
    finally:
        await cliente.write(
            "MATCH (n) WHERE (n:Dossie AND n.id = $d) OR (n:Documento AND n.hash = $h) "
            "DETACH DELETE n",
            {"d": dossie, "h": "d4" * 32},
        )


# ---------------------------------------------------------- parte 2: listar e decidir


async def test_listar_traz_o_gravado_e_filtra_os_encerrados(
    cliente: GraphClient, dossie: str
) -> None:
    alvo = f"ItemPatrimonial:{dossie}/conta"
    await gravar(cliente, await _relatorio(dossie, alvo))

    [ap] = await decisoes.listar(cliente, dossie) or []
    assert (ap["id"], ap["decisao"], ap["vigente"]) == (
        id_apontamento(dossie, "V02", alvo),
        "aberto",
        True,
    )
    assert ap["documentos"] == [HASH_DO_DOSSIE]
    assert "TipoDocumento:TD-INFORME-FINANCEIRO" in ap["refs"]
    assert ap["atualizado_em"] is not None

    await gravar(cliente, await _relatorio(dossie))  # o documento chegou: encerra
    assert await decisoes.listar(cliente, dossie) == []
    [encerrado] = await decisoes.listar(cliente, dossie, so_vigentes=False) or []
    assert (encerrado["vigente"], encerrado["motivo_encerramento"]) == (False, "nao_reproduzido")
    assert await decisoes.listar(cliente, "TESTE-AP-NAO-EXISTE") is None


async def test_decisao_fica_no_no_e_sobrevive_a_rodada(cliente: GraphClient, dossie: str) -> None:
    alvo = f"ItemPatrimonial:{dossie}/conta"
    await gravar(cliente, await _relatorio(dossie, alvo))
    ident = id_apontamento(dossie, "V02", alvo)
    antes = await decisoes.precisao(cliente)

    assert await decisoes.decidir(cliente, ident, "descartado", "já entregue", "consultor") == (
        True,
        "descartado",
    )
    await gravar(cliente, await _relatorio(dossie, alvo))  # rodada nova não sobrescreve

    [ap] = await decisoes.listar(cliente, dossie) or []
    assert (ap["decisao"], ap["motivo_decisao"], ap["confirmado_por"]) == (
        "descartado",
        "já entregue",
        "consultor",
    )
    assert ap["decidido_em"] is not None
    depois = await decisoes.precisao(cliente)
    assert depois.descartados == antes.descartados + 1


async def test_apontamento_encerrado_ou_inexistente_nao_se_decide(
    cliente: GraphClient, dossie: str
) -> None:
    alvo = f"ItemPatrimonial:{dossie}/conta"
    await gravar(cliente, await _relatorio(dossie, alvo))
    await gravar(cliente, await _relatorio(dossie))  # encerrado
    ident = id_apontamento(dossie, "V02", alvo)

    assert await decisoes.decidir(cliente, ident, "confirmado", None, "consultor") == (
        False,
        "aberto",
    )
    [ap] = await decisoes.listar(cliente, dossie, so_vigentes=False) or []
    assert (ap["decisao"], ap["confirmado_por"]) == ("aberto", None)
    assert await decisoes.decidir(cliente, "f" * 64, "confirmado", None, "consultor") is None


async def _esperar_bloqueio(cliente: GraphClient, tarefa: asyncio.Task[Any]) -> None:
    """Espera a transação da tarefa ficar presa na trava de outra (SHOW TRANSACTIONS)."""
    for _ in range(100):
        assert not tarefa.done(), "a decisão não esperou a trava do encerramento"
        [r] = await cliente.read(
            "SHOW TRANSACTIONS YIELD status WHERE status STARTS WITH 'Blocked' "
            "RETURN count(*) AS presas"
        )
        if r["presas"]:
            return
        await asyncio.sleep(0.05)
    pytest.fail("a decisão não chegou a esperar a trava do encerramento")


async def test_decisao_concorrente_com_encerramento_nao_grava_no_encerrado(
    cliente: GraphClient, dossie: str
) -> None:
    """ENCERRAR de uma rodada aberta e DECIDIR ao mesmo tempo: a decisão espera a trava do nó,
    vê o apontamento já encerrado e não grava; a decisão anterior e a precisão ficam."""
    alvo = f"ItemPatrimonial:{dossie}/conta"
    await gravar(cliente, await _relatorio(dossie, alvo))
    ident = id_apontamento(dossie, "V02", alvo)
    assert await decisoes.decidir(cliente, ident, "confirmado", None, "consultor") == (
        True,
        "confirmado",
    )
    antes = await decisoes.precisao(cliente)

    async with cliente.write_session() as sessao:
        tx = await sessao.begin_transaction()
        try:
            params = {"dossie": dossie, "avaliadas": ["V02"], "ids": [], "rejeitadas": []}
            [r] = await (await tx.run(ENCERRAR, params)).values()
            assert r == [1]
            decisao = asyncio.create_task(
                decisoes.decidir(cliente, ident, "descartado", "já entregue", "outro-consultor")
            )
            await _esperar_bloqueio(cliente, decisao)
            await tx.commit()
        finally:
            if not tx.closed():
                await tx.rollback()
    assert await asyncio.wait_for(decisao, timeout=10) == (False, "confirmado")

    [ap] = await decisoes.listar(cliente, dossie, so_vigentes=False) or []
    assert (ap["vigente"], ap["decisao"], ap["motivo_decisao"], ap["confirmado_por"]) == (
        False,
        "confirmado",
        None,
        "consultor",
    )
    assert await decisoes.precisao(cliente) == antes


# --------------------------------- base legal pendente (decisão do Maestro sobre a aprovação)


async def test_fundamenta_so_proposto_vai_para_a_proposta_e_nunca_para_a_base(
    cliente: GraphClient, dossie: str
) -> None:
    marca = uuid.uuid4().hex[:8]
    ids = {k: f"teste-ap-{marca}-{k}"
           for k in ("ok", "vinculo", "no", "rejeitado", "sem_vinculo", "sem_no", "sem_ambos")}  # fmt: skip
    await cliente.write(
        "CREATE (v:Verificacao:Normativo:TesteApontamentos {codigo: 'V97', nome: 'Teste',"
        " tipo: 'completude', status: 'aprovado'}),"
        " (:Dispositivo:Normativo:TesteApontamentos {id: $ok, status: 'aprovado'})"
        "   -[:FUNDAMENTA {status: 'aprovado'}]->(v),"
        " (:Dispositivo:Normativo:TesteApontamentos {id: $vinculo, status: 'aprovado'})"
        "   -[:FUNDAMENTA {status: 'proposto'}]->(v),"
        " (:Dispositivo:Normativo:TesteApontamentos {id: $no, status: 'proposto'})"
        "   -[:FUNDAMENTA {status: 'aprovado'}]->(v),"
        " (:Dispositivo:Normativo:TesteApontamentos {id: $rejeitado, status: 'rejeitado'})"
        "   -[:FUNDAMENTA {status: 'aprovado'}]->(v),"
        # Lince (#185, 3): status ausente conta como proposto, nunca some pela comparação nula
        " (:Dispositivo:Normativo:TesteApontamentos {id: $sem_vinculo, status: 'aprovado'})"
        "   -[:FUNDAMENTA]->(v),"
        " (:Dispositivo:Normativo:TesteApontamentos {id: $sem_no})"
        "   -[:FUNDAMENTA {status: 'aprovado'}]->(v),"
        " (:Dispositivo:Normativo:TesteApontamentos {id: $sem_ambos})-[:FUNDAMENTA]->(v)",
        ids,
    )
    relatorio = await rodar(cliente, dossie, regras={"V97": _SemNormativo()})
    v97 = next(v for v in relatorio.verificacoes if v.codigo == "V97")
    assert v97.base_legal == (f"Dispositivo:{ids['ok']}",)
    assert v97.base_legal_proposta == tuple(
        sorted(
            f"Dispositivo:{ids[k]}" for k in ("vinculo", "no", "sem_vinculo", "sem_no", "sem_ambos")
        )
    )  # o rejeitado não aparece


async def test_base_legal_pendente_vai_ao_no_e_volta_na_listagem(
    cliente: GraphClient, dossie: str
) -> None:
    alvo = f"ItemPatrimonial:{dossie}/conta"
    relatorio = await _relatorio(dossie, alvo)
    pendente = relatorio.apontamentos[0].model_copy(
        update={
            "base_legal": (),
            "base_legal_pendente": True,
            "base_legal_proposta": ("Dispositivo:lei-x-art-1",),
        }
    )
    await gravar(cliente, relatorio.model_copy(update={"apontamentos": (pendente,)}))
    [ap] = await decisoes.listar(cliente, dossie) or []
    assert (ap["base_legal"], ap["base_legal_pendente"], ap["base_legal_proposta"]) == (
        [],
        True,
        ["Dispositivo:lei-x-art-1"],
    )
    await gravar(cliente, relatorio)  # a mesma rodada, agora com a base aprovada
    [ap] = await decisoes.listar(cliente, dossie) or []
    assert (ap["base_legal_pendente"], ap["base_legal_proposta"]) == (False, [])


async def test_motor_le_o_confronta_e_o_vinculo_proposto_sinaliza(
    cliente: GraphClient, dossie: str
) -> None:
    """O motor confere o CONFRONTA da verificação (decisão do Maestro): o tipo que o achado
    cita, confrontado por vínculo só proposto, não vira apontamento e diz o motivo."""
    tipo = f"TD-TESTE-AP-{uuid.uuid4().hex[:6].upper()}"
    await cliente.write(
        "CREATE (v:Verificacao:Normativo:TesteApontamentos {codigo: 'V97', nome: 'Teste',"
        " tipo: 'completude', status: 'aprovado'})"
        "-[:CONFRONTA {status: 'proposto'}]->"
        "(:TipoDocumento:Normativo:TesteApontamentos {codigo: $tipo, status: 'aprovado'})",
        {"tipo": tipo},
    )

    class _CitaOTipo(_SemNormativo):
        async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
            [a] = await super().avaliar(leitor, dossie)
            return [a.model_copy(update={"refs": (f"TipoDocumento:{tipo}",)})]

    relatorio = await rodar(cliente, dossie, regras={"V97": _CitaOTipo()})
    v97 = next(v for v in relatorio.verificacoes if v.codigo == "V97")
    assert v97.confronta == ((tipo, "proposto"),)
    assert relatorio.apontamentos == ()
    [s] = relatorio.sinalizados
    assert f"CONFRONTA V97 -> TipoDocumento:{tipo} proposto" in s.motivos


async def test_base_legal_rejeitada_citada_nao_e_gravada_nem_listada(
    cliente: GraphClient, dossie: str
) -> None:
    """Decisão do Maestro (#185, ADR 0012): o Dispositivo rejeitado que o achado cita não vai
    à base, à proposta nem às refs gravadas; o apontamento sai com o documento do dossiê e a
    base pendente, e a referência fica só em base_legal_ignorada (rastro da rodada)."""
    rejeitado = f"teste-ap-{uuid.uuid4().hex[:8]}-rejeitado"
    await cliente.write(
        "CREATE (:Verificacao:Normativo:TesteApontamentos {codigo: 'V97', nome: 'Teste',"
        " tipo: 'completude', status: 'aprovado'}),"
        " (:Dispositivo:Normativo:TesteApontamentos {id: $id, status: 'rejeitado'})",
        {"id": rejeitado},
    )

    class _CitaORejeitado(_SemNormativo):
        async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
            [a] = await super().avaliar(leitor, dossie)
            return [a.model_copy(update={"refs": (f"Dispositivo:{rejeitado}",),
                                         "documentos": (f"Documento:{HASH_DO_DOSSIE}",)})]  # fmt: skip

    relatorio = await rodar(cliente, dossie, regras={"V97": _CitaORejeitado()})
    [r] = relatorio.apontamentos  # não bloqueia
    assert r.base_legal_ignorada == (f"Dispositivo:{rejeitado} rejeitado",)
    await gravar(cliente, relatorio)
    [ap] = await decisoes.listar(cliente, dossie) or []
    assert f"Dispositivo:{rejeitado}" not in ap["refs"]
    assert ap["documentos"] == [HASH_DO_DOSSIE]
    assert (ap["base_legal"], ap["base_legal_pendente"], ap["base_legal_proposta"]) == (
        [],
        True,
        [],
    )


def _regra_com_valor(ref: str, valor: ValorComparado) -> Any:
    class _CitaNoValor(_SemNormativo):
        async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
            [a] = await super().avaliar(leitor, dossie)
            # o Documento aparece SÓ num lado do valor comparado, nunca em `documentos`
            return [a.model_copy(update={"refs": (ref,), "valores": (valor,)})]

    return _CitaNoValor()


async def _v97_com_rejeitado(cliente: GraphClient) -> str:
    rejeitado = f"teste-ap-{uuid.uuid4().hex[:8]}-rejeitado"
    await cliente.write(
        "CREATE (:Verificacao:Normativo:TesteApontamentos {codigo: 'V97', nome: 'Teste',"
        " tipo: 'completude', status: 'aprovado'}),"
        " (:Dispositivo:Normativo:TesteApontamentos {id: $id, status: 'rejeitado'})",
        {"id": rejeitado},
    )
    return f"Dispositivo:{rejeitado}"


@pytest.mark.parametrize("lado", ["ref_declarado", "ref_documento"])
async def test_base_rejeitada_no_valor_sai_e_o_documento_do_outro_lado_fica(
    cliente: GraphClient, dossie: str, lado: str
) -> None:
    """Rodada dirigida do Maestro no #185 (item 2 do ADR 0012), nos dois sentidos que o Lince
    reproduziu: a norma rejeitada sai do lado do valor comparado, o valor fica, e o Documento
    citado SÓ no lado oposto mantém o FUNDAMENTADO_EM, inclusive na regravação."""
    ref = await _v97_com_rejeitado(cliente)
    doc = f"Documento:{HASH_DO_DOSSIE}"
    outro = "ref_documento" if lado == "ref_declarado" else "ref_declarado"
    valor = ValorComparado(campo="limite", unidade="BRL", declarado="10", no_documento="12",
                           **{lado: ref, outro: doc})  # fmt: skip
    regra = _regra_com_valor(ref, valor)

    for _ in range(2):  # a regravação é idempotente e não apaga a evidência
        relatorio = await rodar(cliente, dossie, regras={"V97": regra})
        [r] = relatorio.apontamentos
        assert r.base_legal_ignorada == (f"{ref} rejeitado",)
        await gravar(cliente, relatorio)
        [ap] = await decisoes.listar(cliente, dossie) or []
        assert ref not in ap["refs"]
        assert ref not in (ap["valores_json"] or "")
        [lido] = json.loads(ap["valores_json"])
        assert (lido[lado], lido[outro], lido["declarado"]) == (None, doc, "10")
        assert ap["documentos"] == [HASH_DO_DOSSIE]  # FUNDAMENTADO_EM mantido


@pytest.mark.parametrize("lado", ["ref_declarado", "ref_documento"])
async def test_base_rejeitada_no_valor_nao_libera_evidencia_de_outro_dossie(
    cliente: GraphClient, dossie: str, lado: str
) -> None:
    """O documento de OUTRO dossiê no lado oposto continua recusado na gravação."""
    ref = await _v97_com_rejeitado(cliente)
    outro = "ref_documento" if lado == "ref_declarado" else "ref_declarado"
    valor = ValorComparado(campo="limite", unidade="BRL", declarado="10", no_documento="12",
                           **{lado: ref, outro: f"Documento:{HASH_DE_OUTRO}"})  # fmt: skip
    relatorio = await rodar(cliente, dossie, regras={"V97": _regra_com_valor(ref, valor)})
    with pytest.raises(EvidenciaForaDoDossieError):
        await gravar(cliente, relatorio)


async def test_sinalizado_e_gravado_marcado_ciente_e_contado_a_parte(
    cliente: GraphClient, dossie: str
) -> None:
    """ADR 0014: a situação `sinalizado` vira apontamento, o consultor marca ciente (confirma)
    ou descarta com motivo, e a precisão de pendências não a conta (vai para `atencao`)."""
    await cliente.write(
        "CREATE (:Verificacao:Normativo:TesteApontamentos {codigo: 'V97', nome: 'Teste',"
        " tipo: 'completude', status: 'aprovado'})"
    )

    class _Sinaliza(_SemNormativo):
        async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]:
            [a] = await super().avaliar(leitor, dossie)
            return [a.model_copy(update={"situacao": "sinalizado"})]

    antes = await decisoes.precisao(cliente)
    relatorio = await rodar(cliente, dossie, regras={"V97": _Sinaliza()})
    [r] = relatorio.apontamentos
    await gravar(cliente, relatorio)
    [ap] = await decisoes.listar(cliente, dossie) or []
    assert (ap["situacao"], ap["decisao"]) == ("sinalizado", "aberto")

    assert await decisoes.decidir(cliente, r.id, "confirmado", None, "consultor") == (
        True,
        "confirmado",
    )  # "ciente"
    depois = await decisoes.precisao(cliente)
    assert depois.atencao.cientes == antes.atencao.cientes + 1
    assert (depois.confirmados, depois.descartados) == (antes.confirmados, antes.descartados)
