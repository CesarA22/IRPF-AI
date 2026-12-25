"""Seed + Dispositivo/Trecho num Neo4j 5 real, exclusivo do módulo (``neo4j_exclusivo``)."""

from __future__ import annotations

import copy
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase

from irpf_ai.pipelines.carga_remota import ColisaoError, executar
from irpf_ai.pipelines.comum import Unidade
from irpf_ai.pipelines.manifesto import CONSULTA_CARGAS
from irpf_ai.pipelines.normativo import fatiar, plano_fonte
from irpf_ai.pipelines.relatorio import plano_relatorio
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed, plano_seed
from tests.integration.conftest import Neo4jConn

pytestmark = pytest.mark.integration

RECEITA = "rfb:manual-receita-federal"
TREINO = "cp:manual-interno"
LONGO = "001 — Pergunta?\n" + " ".join(f"Resposta parte {i} do tema." for i in range(90))


@pytest.fixture
def driver(neo4j_exclusivo: Neo4jConn) -> Iterator[Driver]:
    """Banco exclusivo do módulo (o seed e o Grafo 1 são globais): só ele é zerado."""
    auth = (neo4j_exclusivo.username, neo4j_exclusivo.password)
    with GraphDatabase.driver(neo4j_exclusivo.uri, auth=auth) as d:
        d.execute_query("MATCH (n) DETACH DELETE n")
        yield d


def _carregar(conn: Neo4jConn, plano: dict[str, Any]) -> Any:
    return executar(
        copy.deepcopy(plano),
        uri=conn.uri,
        usuario=conn.username,
        senha=conn.password,
        banco="neo4j",
    )


def _u(id_: str, texto: str, fonte: str = RECEITA, **extra: object) -> Unidade:
    base: dict[str, object] = {
        "id": id_,
        "fonte_id": fonte,
        "tipo": "pergunta",
        "titulo": id_,
        "texto": texto,
        "capturado_em": datetime(2026, 12, 21, tzinfo=UTC),
        "hash_origem": "h",
        "metodo": "pdf_texto",
    }
    return Unidade.model_validate(base | extra)


def _um(driver: Driver, cypher: str, params: dict[str, Any] | None = None) -> Any:
    registros, _, _ = driver.execute_query(cypher, params or {})
    return registros[0]


def _receita() -> list[Unidade]:
    return [_u("rfb:q001", LONGO, secoes_sugeridas=[11]), _u("rfb:q002", "Curta.")]


def test_seed_e_unidades_idempotentes(driver: Driver, neo4j_exclusivo: Neo4jConn) -> None:
    with pytest.raises(ColisaoError, match="pré-requisito"):  # sem seed, nada entra
        _carregar(neo4j_exclusivo, plano_fonte(RECEITA, _receita(), "development"))
    seed = plano_seed(carregar_seed(DIR_PADRAO), "development")
    _carregar(neo4j_exclusivo, seed)
    plano = plano_fonte(RECEITA, _receita(), "development")
    primeira = _carregar(neo4j_exclusivo, plano)
    segunda = _carregar(neo4j_exclusivo, plano)
    trechos = len(fatiar(LONGO)) + 1
    assert primeira["contadores"]["nodes_created"] == 2 + trechos + 1  # + CargaControle
    for contador in (
        "nodes_created",
        "relationships_created",
        "nodes_deleted",
        "relationships_deleted",
    ):
        assert segunda["contadores"][contador] == 0, contador
    r = _um(
        driver,
        "MATCH (s:SecaoDeclaracao {numero: 11}) MATCH (f:Fonte {id: $f}) "
        "RETURN s.versao_carga AS vs, f.versao_carga AS vf, "
        "COUNT { (:Dispositivo)-[:TRATA_DE {status: 'proposto'}]->(s) } AS trata, "
        "COUNT { (:Trecho)-[:NEXT_CHUNK]->(:Trecho) } AS proximos",
        {"f": RECEITA},
    )
    assert (r["vs"], r["vf"]) == (seed["versao_carga"], seed["versao_carga"])
    assert (r["trata"], r["proximos"]) == (1, trechos - 1)
    resultados = _carregar(neo4j_exclusivo, plano_relatorio("development"))["resultados"]
    assert next(s for s in resultados["cobertura_secoes"] if s["numero"] == 11)["dispositivos"] == 1


def test_vinculos_de_outra_carga_sao_preservados(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    _carregar(neo4j_exclusivo, plano_seed(carregar_seed(DIR_PADRAO), "development"))
    _carregar(neo4j_exclusivo, plano_fonte(RECEITA, _receita(), "development"))
    driver.execute_query(
        "MATCH (d:Dispositivo {id: 'rfb:q002'}), (v:Verificacao {codigo: 'V03'}) "
        "CREATE (d)-[:FUNDAMENTA {origem: 'manual', status: 'aprovado', carga: 'curadoria'}]->(v)"
    )
    driver.execute_query(
        "MATCH (d:Dispositivo {id: 'rfb:q001'})-[t:TRATA_DE]->(s:SecaoDeclaracao {numero: 11}) "
        "DELETE t CREATE (d)-[:TRATA_DE {origem: 'manual', status: 'aprovado', carga: 'curadoria'}]->(s)"
    )
    # q002 sai das unidades; q001 continua, com o mesmo TRATA_DE proposto pelo mapa
    sem_q002 = [u for u in _receita() if u.id != "rfb:q002"]
    for _ in range(2):
        _carregar(neo4j_exclusivo, plano_fonte(RECEITA, sem_q002, "development"))
    r = _um(
        driver,
        "MATCH (d:Dispositivo {id: 'rfb:q002'}) RETURN d.carga AS carga, "
        "d.retirado_da_carga IS NOT NULL AS retirado, "
        "COUNT { (d)-[:FUNDAMENTA {status: 'aprovado'}]->(:Verificacao) } AS fundamenta, "
        "COUNT { (d)-[:FROM_CHUNK]->() } AS trechos",
    )
    assert (r["carga"], r["retirado"], r["fundamenta"], r["trechos"]) == (None, True, 1, 0)
    trata = _um(
        driver,
        "MATCH (:Dispositivo {id: 'rfb:q001'})-[t:TRATA_DE]->(:SecaoDeclaracao {numero: 11}) "
        "RETURN collect([t.carga, t.status]) AS ts",
    )
    assert trata["ts"] == [["curadoria", "aprovado"]]  # o curado prevalece, sem paralelo


def test_versao_por_fonte_reflete_o_grafo(driver: Driver, neo4j_exclusivo: Neo4jConn) -> None:
    _carregar(neo4j_exclusivo, plano_seed(carregar_seed(DIR_PADRAO), "development"))
    treino = [_u("cp:s01", "Slide.", fonte=TREINO, tipo="slide")]

    def versoes() -> dict[str, str]:
        registros, _, _ = driver.execute_query(
            "MATCH (c:CargaControle) WHERE c.id STARTS WITH 'normativo-unidades:' "
            "RETURN c.id AS id, c.versao_carga AS v"
        )
        return {r["id"]: r["v"] for r in registros}

    _carregar(neo4j_exclusivo, plano_fonte(RECEITA, _receita(), "development"))  # Receita A
    _carregar(neo4j_exclusivo, plano_fonte(TREINO, treino, "development"))  # Treinamento T
    depois_a = versoes()
    receita_b = [_u("rfb:q001", LONGO + " Novo.", secoes_sugeridas=[11]), _u("rfb:q003", "Outra.")]
    _carregar(neo4j_exclusivo, plano_fonte(RECEITA, receita_b, "development"))  # Receita B
    _carregar(neo4j_exclusivo, plano_fonte(TREINO, treino, "development"))  # Treinamento T
    depois_b = versoes()
    assert depois_a != depois_b
    assert depois_a[f"normativo-unidades:{TREINO}"] == depois_b[f"normativo-unidades:{TREINO}"]
    _carregar(neo4j_exclusivo, plano_fonte(TREINO, treino, "development"))  # repetição sem mudança
    assert versoes() == depois_b


def test_fundamenta_manual_proposto_e_idempotente(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    from irpf_ai.pipelines.fundamenta import Curadoria, plano_consulta, plano_fundamenta

    curadoria = Curadoria.model_validate(
        {
            "vinculos": [
                {
                    "verificacao": "V03",
                    "dispositivo": "rfb:q002",
                    "url": "https://www.gov.br/receitafederal/x",
                    "justificativa": "DARF pago comprova o valor declarado.",
                }
            ]
        }
    )
    plano = plano_fundamenta(curadoria, "development")
    with pytest.raises(ColisaoError, match="pré-requisito"):  # sem o dispositivo, nada entra
        _carregar(neo4j_exclusivo, plano)
    _carregar(neo4j_exclusivo, plano_seed(carregar_seed(DIR_PADRAO), "development"))
    _carregar(neo4j_exclusivo, plano_fonte(RECEITA, _receita(), "development"))
    primeira = _carregar(neo4j_exclusivo, plano)
    segunda = _carregar(neo4j_exclusivo, plano)
    assert primeira["contadores"]["relationships_created"] == 1
    assert segunda["contadores"]["relationships_created"] == 0
    # recarregar as unidades da Receita não apaga a curadoria
    _carregar(neo4j_exclusivo, plano_fonte(RECEITA, _receita(), "development"))
    linhas = _carregar(neo4j_exclusivo, plano_consulta("development"))["resultados"]["fundamenta"]
    v03 = [x for x in linhas if x["codigo"] == "V03"]
    assert [(x["dispositivo"], x["status"], x["curador"]) for x in v03] == [
        ("rfb:q002", "proposto", "garimpo")
    ]


def test_decisao_do_escritorio_sobrevive_a_recarga(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    from irpf_ai.pipelines.fundamenta import Curadoria, plano_fundamenta

    url = "https://www.gov.br/receitafederal/x"

    def curadoria(just_q002: str) -> Curadoria:
        return Curadoria.model_validate(
            {
                "vinculos": [
                    {
                        "verificacao": "V01",
                        "dispositivo": "rfb:q001",
                        "url": url,
                        "justificativa": "Primeiro vínculo de V01.",
                    },
                    {
                        "verificacao": "V01",
                        "dispositivo": "rfb:q002",
                        "url": url,
                        "justificativa": just_q002,
                    },
                ]
            }
        )

    _carregar(neo4j_exclusivo, plano_seed(carregar_seed(DIR_PADRAO), "development"))
    _carregar(neo4j_exclusivo, plano_fonte(RECEITA, _receita(), "development"))
    original = curadoria("Segundo vínculo de V01.")
    _carregar(neo4j_exclusivo, plano_fundamenta(original, "development"))
    driver.execute_query(
        "MATCH (:Dispositivo {id: 'rfb:q001'})-[r:FUNDAMENTA]->() SET r.status = 'aprovado'"
    )
    driver.execute_query(
        "MATCH (:Dispositivo {id: 'rfb:q002'})-[r:FUNDAMENTA]->() SET r.status = 'rejeitado'"
    )

    def status() -> dict[str, str]:
        registros, _, _ = driver.execute_query(
            "MATCH (d:Dispositivo)-[r:FUNDAMENTA]->(:Verificacao {codigo: 'V01'}) RETURN d.id AS d, r.status AS s"
        )
        return {r["d"]: r["s"] for r in registros}

    for _ in range(2):  # mesmo YAML: decisões preservadas
        _carregar(neo4j_exclusivo, plano_fundamenta(original, "development"))
    assert status() == {"rfb:q001": "aprovado", "rfb:q002": "rejeitado"}
    # mudou o conteúdo de uma linha: só ela volta a proposto (a decisão era sobre outro texto)
    _carregar(
        neo4j_exclusivo,
        plano_fundamenta(curadoria("Justificativa revista do q002."), "development"),
    )
    assert status() == {"rfb:q001": "aprovado", "rfb:q002": "proposto"}


def test_legislacao_idempotente_e_revogado_fora_da_vigencia(
    driver: Driver, neo4j_exclusivo: Neo4jConn, tmp_path: Any
) -> None:
    from irpf_ai.pipelines.legislacao import ler_pasta, plano_legislacao
    from tests.unit.pipelines.test_carga_legislacao import CFG, HTML_15270
    from tests.unit.pipelines.test_legislacao import HTML

    (tmp_path / "l9250.htm").write_bytes(HTML)
    (tmp_path / "L15270.htm").write_bytes(HTML_15270)
    leis, _ = ler_pasta(tmp_path, CFG)
    plano = plano_legislacao(leis, "development")
    primeira = _carregar(neo4j_exclusivo, plano)
    segunda = _carregar(neo4j_exclusivo, plano)
    assert primeira["contadores"]["nodes_created"] > 0
    for contador in (
        "nodes_created",
        "relationships_created",
        "nodes_deleted",
        "relationships_deleted",
    ):
        assert segunda["contadores"][contador] == 0, contador
    # mesma regra de vigência da ferramenta base_da_verificacao, para o ano de 2026
    r = _um(
        driver,
        "MATCH (d:Dispositivo)-[:PERTENCE_A]->(:Fonte {tipo: 'lei'}) "
        "WITH d, coalesce(d.ano_inicio, 2026) <= 2026 AND (d.ano_fim IS NULL OR d.ano_fim >= 2026) AS vale "
        "RETURN collect(CASE WHEN vale THEN d.id END) AS vigentes, "
        "collect(CASE WHEN NOT vale THEN d.id END) AS fora",
    )
    assert any(x.endswith("!art2_par3") for x in r["vigentes"])
    assert any(x.endswith("!art2_par4") for x in r["fora"])  # revogado em 2023
    assert any(x.endswith("!art2_par3@redacao1") for x in r["fora"])  # redação anterior


def test_legislacao_retirar_e_reincluir_com_fundamenta_externo(
    driver: Driver, neo4j_exclusivo: Neo4jConn, tmp_path: Any
) -> None:
    from irpf_ai.pipelines.legislacao import ler_pasta, plano_legislacao
    from tests.unit.pipelines.test_carga_legislacao import CFG, HTML_15270
    from tests.unit.pipelines.test_legislacao import HTML

    _carregar(neo4j_exclusivo, plano_seed(carregar_seed(DIR_PADRAO), "development"))
    (tmp_path / "l9250.htm").write_bytes(HTML)
    (tmp_path / "L15270.htm").write_bytes(HTML_15270)
    leis, _ = ler_pasta(tmp_path, CFG)
    _carregar(neo4j_exclusivo, plano_legislacao(leis, "development"))
    art1 = "urn:lex:br:federal:lei:1995-12-26;9250!art1_cpt"
    driver.execute_query(
        "MATCH (d:Dispositivo {id: $d}), (v:Verificacao {codigo: 'V14'}) "
        "CREATE (d)-[:FUNDAMENTA {status: 'aprovado', carga: 'curadoria'}]->(v)",
        {"d": art1},
    )
    consulta = (
        "MATCH (v:Verificacao {codigo: 'V14'})<-[:FUNDAMENTA]-(f:Dispositivo) "
        "WHERE coalesce(f.ano_inicio, 2026) <= 2026 AND (f.ano_fim IS NULL OR f.ano_fim >= 2026) "
        "RETURN collect(f.id) AS ids"
    )
    assert _um(driver, consulta)["ids"] == [art1]
    sem_art1 = HTML.replace("<p>Art. 1º Texto do artigo primeiro.</p>".encode("cp1252"), b"")
    (tmp_path / "l9250.htm").write_bytes(sem_art1)
    _carregar(neo4j_exclusivo, plano_legislacao(ler_pasta(tmp_path, CFG)[0], "development"))
    r = _um(
        driver,
        "MATCH (d:Dispositivo {id: $d}) RETURN d.situacao AS s, d.retirado_da_carga AS r, COUNT { (d)-[:FUNDAMENTA]->() } AS f",
        {"d": art1},
    )
    assert (r["s"], r["r"] is not None, r["f"]) == (
        "retirado",
        True,
        1,
    )  # aresta externa preservada
    assert _um(driver, consulta)["ids"] == []  # retirado não fundamenta
    (tmp_path / "l9250.htm").write_bytes(HTML)  # reinclusão
    _carregar(neo4j_exclusivo, plano_legislacao(ler_pasta(tmp_path, CFG)[0], "development"))
    r = _um(
        driver,
        "MATCH (d:Dispositivo {id: $d}) RETURN d.situacao AS s, d.retirado_da_carga AS r, d.ano_fim AS fim",
        {"d": art1},
    )
    assert (r["s"], r["r"], r["fim"]) == ("vigente", None, None)
    assert _um(driver, consulta)["ids"] == [art1]


def test_carga_parcial_nao_toca_a_lei_ausente_nem_o_altera_dela(
    driver: Driver, neo4j_exclusivo: Neo4jConn, tmp_path: Any
) -> None:
    from irpf_ai.pipelines.legislacao import ler_pasta, plano_legislacao
    from tests.unit.pipelines.test_carga_legislacao import CFG, HTML_15270
    from tests.unit.pipelines.test_legislacao import HTML

    (tmp_path / "l9250.htm").write_bytes(HTML)
    (tmp_path / "L15270.htm").write_bytes(HTML_15270)
    _carregar(neo4j_exclusivo, plano_legislacao(ler_pasta(tmp_path, CFG)[0], "development"))
    altera = (
        "MATCH (:Fonte {id: 'urn:lex:br:federal:lei:2025-11-26;15270'})-[r:ALTERA]->(d:Dispositivo) "
        "RETURN count(r) AS n"
    )
    com_as_duas = _um(driver, altera)["n"]
    assert com_as_duas > 0  # "(Incluído pela Lei nº 15.270, de 2025)" no texto compilado
    (tmp_path / "L15270.htm").unlink()  # a alteradora some desta carga: a 9.250 sozinha
    _carregar(neo4j_exclusivo, plano_legislacao(ler_pasta(tmp_path, CFG)[0], "development"))
    assert _um(driver, altera)["n"] == com_as_duas  # o ALTERA da lei ausente fica
    disp_15270 = (
        "MATCH (d:Dispositivo {fonte_id: 'urn:lex:br:federal:lei:2025-11-26;15270'}) "
        "RETURN count(d) AS n, collect(DISTINCT d.situacao) AS s"
    )
    r = _um(driver, disp_15270)
    assert (r["n"] > 0, r["s"]) == (True, ["vigente"])  # a lei ausente não é retirada
    (tmp_path / "l9250.htm").unlink()
    (tmp_path / "L15270.htm").write_bytes(HTML_15270)  # agora só a 15.270
    _carregar(neo4j_exclusivo, plano_legislacao(ler_pasta(tmp_path, CFG)[0], "development"))
    r = _um(driver, "MATCH (d:Dispositivo {fonte_id: 'urn:lex:br:federal:lei:1995-12-26;9250'}) "
                    "RETURN collect(DISTINCT d.situacao) AS s")  # fmt: skip
    assert "retirado" not in r["s"]


def test_o_manifesto_acha_no_grafo_o_que_ja_foi_carregado(
    driver: Driver, neo4j_exclusivo: Neo4jConn
) -> None:
    def cargas() -> dict[str, str]:
        hashes = ["pdf-1", "pdf-2", "da-fonte", "nunca visto"]
        registros, _, _ = driver.execute_query(CONSULTA_CARGAS, {"hashes": hashes})
        return {r["sha256"]: r["versao"] for r in registros}

    def carregar(*unidades: Unidade) -> str:
        plano = plano_fonte(TREINO, list(unidades), "development")
        _carregar(neo4j_exclusivo, plano)
        return str(plano["versao_carga"])

    um, dois = (
        _u(f"cp:s0{n}", "Slide.", fonte=TREINO, tipo="slide", hash_origem=f"pdf-{n}")
        for n in (1, 2)
    )
    _carregar(neo4j_exclusivo, plano_seed(carregar_seed(DIR_PADRAO), "development"))
    assert cargas() == {}
    v = carregar(um, dois)
    assert cargas() == {"pdf-1": v, "pdf-2": v}
    # o slide que saiu da carga fica no grafo, pelo vínculo do consultor, mas não conta mais
    driver.execute_query(
        "MATCH (d:Dispositivo {id: 'cp:s01'})-->(t:Trecho), (v:Verificacao {codigo: 'V03'}) "
        "CREATE (d)-[:FUNDAMENTA {status: 'aprovado', carga: 'curadoria'}]->(v), "
        "(t)-[:SUBSIDIA {carga: 'curadoria'}]->(v)"
    )
    v = carregar(dois)
    assert cargas() == {"pdf-2": v}
    # de volta à carga, conta e perde a marca; e conta mesmo com a marca de uma carga antiga
    marcados = "MATCH (n:Normativo) WHERE n.retirado_da_carga IS NOT NULL RETURN count(n) AS n"
    assert _um(driver, marcados)["n"] == 2
    v = carregar(um, dois)
    assert (cargas(), _um(driver, marcados)["n"]) == ({"pdf-1": v, "pdf-2": v}, 0)
    driver.execute_query("MATCH (d:Dispositivo {id: 'cp:s01'}) SET d.retirado_da_carga = 'g1-0'")
    assert cargas() == {"pdf-1": v, "pdf-2": v}
    # a fonte que guarda o hash do arquivo também responde por ele
    driver.execute_query(
        "MATCH (f:Fonte {id: $f}) SET f.hash_origem = 'da-fonte', f.versao_carga = 'g1-9'",
        {"f": RECEITA},
    )
    assert cargas() == {"pdf-1": v, "pdf-2": v, "da-fonte": "g1-9"}
