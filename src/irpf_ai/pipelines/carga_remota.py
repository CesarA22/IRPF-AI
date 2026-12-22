"""Executa um plano de carga (JSON no stdin) no Neo4j do ambiente onde roda.

AUTOCONTIDO de propósito (só stdlib + ``neo4j``): o pipeline o envia ao container da ``api``
por ``railway ssh``, porque em development e staging o Neo4j só existe na rede interna do
Railway e a imagem pode ainda não ter o código novo. Também roda como
``python -m irpf_ai.pipelines.carga_remota`` onde o pacote existir.

- Recusa production (o Aura só recebe carga promovida pelo Farol) e plano de outro ambiente.
- Tudo numa transação: ou a carga inteira entra, ou nada muda. Comandos de guarda (ex.: nó
  não sintético com a mesma chave) abortam a transação antes de qualquer escrita útil.
- Saída: JSON com os contadores do Neo4j e a contagem por label da versão carregada.
"""

import datetime as dt
import json
import os
import sys
from typing import Any

from neo4j import GraphDatabase, ManagedTransaction

CONTADORES = (
    "nodes_created",
    "nodes_deleted",
    "relationships_created",
    "relationships_deleted",
    "properties_set",
    "labels_added",
)


class ColisaoError(RuntimeError):
    """Uma guarda encontrou nó fora do escopo da carga: nada é gravado."""


def _converter_datas(params: dict[str, Any], campos: list[str]) -> None:
    for linha in params.get("linhas", []):
        props = linha.get("props", {})
        for campo in campos:
            valor = props.get(campo)
            if isinstance(valor, str):
                props[campo] = dt.date.fromisoformat(valor)


def _aplicar(tx: ManagedTransaction, plano: dict[str, Any]) -> dict[str, Any]:
    totais = dict.fromkeys(CONTADORES, 0)
    for comando in plano["comandos"]:
        params = comando["params"]
        if comando.get("guarda"):
            registro = tx.run(comando["cypher"], params).single()
            colisoes = registro["colisoes"] if registro else 0
            if colisoes:
                alvo = params.get("alvo", "?")
                raise ColisaoError(f"guarda {alvo}: {colisoes} nó(s) em conflito")
            continue
        _converter_datas(params, comando.get("datas", []))
        contadores = tx.run(comando["cypher"], params).consume().counters
        for nome in CONTADORES:
            totais[nome] += getattr(contadores, nome)
    contagem = tx.run(
        "MATCH (n) WHERE n.versao_carga = $v UNWIND labels(n) AS l "
        "RETURN l AS label, count(*) AS n ORDER BY label",
        {"v": plano["versao_carga"]},
    )
    return {"contadores": totais, "por_label": {r["label"]: r["n"] for r in contagem}}


def _consultar(tx: ManagedTransaction, plano: dict[str, Any]) -> dict[str, Any]:
    return {
        c["nome"]: [r.data() for r in tx.run(c["cypher"], c.get("params", {}))]
        for c in plano["consultas"]
    }


def executar(plano: dict[str, Any], *, uri: str, usuario: str, senha: str, banco: str) -> Any:
    with (
        GraphDatabase.driver(uri, auth=(usuario, senha)) as driver,
        driver.session(database=banco) as sessao,
    ):
        if plano.get("modo") == "consulta":  # relatório: só leitura
            return {"resultados": sessao.execute_read(_consultar, plano)}
        return sessao.execute_write(_aplicar, plano)


def main() -> int:
    ambiente = os.environ.get("APP_ENV", "local")
    plano = json.load(sys.stdin)
    if ambiente == "production":
        sys.stderr.write("recusado: carga em production só pelo Farol, depois da promoção\n")
        return 2
    if plano.get("ambiente") != ambiente:
        sys.stderr.write(f"recusado: plano para {plano.get('ambiente')!r}, aqui é {ambiente!r}\n")
        return 2
    try:
        resultado = executar(
            plano,
            uri=os.environ["NEO4J_URI"],
            usuario=os.environ.get("NEO4J_USERNAME", "neo4j"),
            senha=os.environ["NEO4J_PASSWORD"],
            banco=os.environ.get("NEO4J_DATABASE", "neo4j"),
        )
    except ColisaoError as e:
        sys.stderr.write(f"recusado, nada gravado: {e}\n")
        return 3
    saida = {"versao_carga": plano.get("versao_carga"), **resultado}
    sys.stdout.write(json.dumps(saida, ensure_ascii=False, default=str) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
