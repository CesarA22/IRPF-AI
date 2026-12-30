"""Entrada oficial de carga em production (o Neo4j Aura), usada só pelo Farol (#301).

    railway run -e production -s api -- uv run python -m irpf_ai.pipelines.carga_production \\
        --plano <arquivo> --sha256 <o do roteiro da entrega> [--carregar]

As etapas da pipeline e o executor remoto continuam recusando production. Por aqui só entra um
plano já gerado (a etapa em simulação, com ``--env production``) e já conferido: o arquivo precisa
ter o SHA-256 escrito no roteiro da entrega (docs/infra.md, "Carga em production").

- Sem ``--carregar``, confere o plano e não conecta a nada.
- Roda na máquina de quem carrega, com as variáveis de production: o Aura é alcançável de fora.
  Nenhum valor delas é impresso. De um erro do driver saem só o tipo e o código, porque a mensagem
  pode trazer o endereço ou um valor do plano.
- Uma transação só, com os mesmos comandos que o executor roda em development e staging. Se algo
  for apagado, ela é desfeita inteira. Quem diz é o próprio Neo4j, depois de CADA comando: nó,
  relação, rótulo, índice ou restrição. Propriedade não tem contador: compara-se antes e depois.
"""

import argparse
import hashlib
import json
import logging
import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

from neo4j import (
    GraphDatabase,
    ManagedTransaction,
    NotificationMinimumSeverity,
    Record,
    ResultSummary,
)
from neo4j.exceptions import IncompleteCommit

from irpf_ai.pipelines import carga_remota

_SHA256 = re.compile(r"[0-9a-f]{64}")
_CONTADORES_DO_QUE_SAI = (
    "nodes_deleted",
    "relationships_deleted",
    "labels_removed",
    "indexes_removed",
    "constraints_removed",
)


class RecusaError(RuntimeError):
    """A carga não pode seguir: nada é gravado."""


def ler_plano(caminho: Path, sha256: str) -> dict[str, Any]:
    dados = caminho.read_bytes()
    if hashlib.sha256(dados).hexdigest() != sha256:
        raise RecusaError("o SHA-256 do arquivo não é o informado: não é o plano do roteiro")
    plano: dict[str, Any] = json.loads(dados)
    if plano.get("ambiente") != "production":
        raise RecusaError("o plano foi gerado para outro ambiente")
    if plano.get("modo") or not plano.get("comandos"):
        raise RecusaError("o arquivo não é um plano de carga")
    return plano


def credenciais() -> dict[str, str]:
    """O banco das variáveis de production. As mensagens trazem só os nomes, nunca os valores."""
    if os.environ.get("APP_ENV") != "production":
        raise RecusaError(
            "APP_ENV não é o de production: rode com `railway run -e production -s api -- ...`"
        )
    campos = {
        "uri": "NEO4J_URI",
        "usuario": "NEO4J_USERNAME",
        "senha": "NEO4J_PASSWORD",
        "banco": "NEO4J_DATABASE",
    }
    if ausentes := [nome for nome in campos.values() if not os.environ.get(nome, "").strip()]:
        raise RecusaError(f"variáveis ausentes: {', '.join(ausentes)}")
    if not os.environ["NEO4J_URI"].startswith("neo4j+s://"):
        raise RecusaError("NEO4J_URI não é o endereço cifrado do Aura (neo4j+s://)")
    return {campo: os.environ[nome] for campo, nome in campos.items()}


class _Resultado(list[Record]):
    """Os registros de um comando já executado e o resumo dele."""

    def __init__(self, registros: list[Record], resumo: ResultSummary) -> None:
        super().__init__(registros)
        self._resumo = resumo

    def single(self) -> Record | None:
        return self[0] if self else None

    def consume(self) -> ResultSummary:
        return self._resumo


class _Transacao:
    """A única porta da transação da carga: nenhum comando segue sem a conferência do que apagou,
    qualquer que seja o papel dele no plano (guarda, carga ou varredura)."""

    def __init__(self, tx: ManagedTransaction) -> None:
        self._tx = tx

    def run(self, cypher: str, params: dict[str, Any] | None = None) -> _Resultado:
        resultado = self._tx.run(cypher, params)
        registros = list(resultado)
        resumo = resultado.consume()
        saiu = {c: n for c in _CONTADORES_DO_QUE_SAI if (n := getattr(resumo.counters, c))}
        if saiu:
            raise RecusaError(f"um comando do plano apaga o que existe: {saiu}")
        return _Resultado(registros, resumo)


def _propriedades(tx: ManagedTransaction) -> dict[str, set[str]]:
    """Os nomes das propriedades de cada nó e de cada relação."""
    consultas = (
        "MATCH (n) RETURN elementId(n) AS id, keys(n) AS nomes",
        "MATCH ()-[r]->() RETURN elementId(r) AS id, keys(r) AS nomes",
    )
    return {r["id"]: set(r["nomes"]) for consulta in consultas for r in tx.run(consulta)}


def _aplicar_sem_apagar(tx: ManagedTransaction, plano: dict[str, Any]) -> dict[str, Any]:
    antes = _propriedades(tx)
    resultado = carga_remota._aplicar(cast("ManagedTransaction", _Transacao(tx)), plano)
    depois = _propriedades(tx)
    if perderam := sum(not (i in depois and nomes <= depois[i]) for i, nomes in antes.items()):
        raise RecusaError(f"a carga tira propriedade de {perderam} elemento(s) que já existiam")
    return resultado


def aplicar(
    plano: dict[str, Any], *, uri: str, usuario: str, senha: str, banco: str
) -> dict[str, Any]:
    # O aviso do servidor traz o nome do banco e iria para o log.
    sem_avisos = NotificationMinimumSeverity.OFF
    with (
        GraphDatabase.driver(
            uri, auth=(usuario, senha), notifications_min_severity=sem_avisos
        ) as driver,
        driver.session(database=banco) as sessao,
    ):
        driver.verify_connectivity()  # sem acesso, falha já, sem as retentativas
        return sessao.execute_write(_aplicar_sem_apagar, plano)


def _sha256(valor: str) -> str:
    if not _SHA256.fullmatch(valor.lower()):
        raise argparse.ArgumentTypeError("precisa ser o SHA-256 inteiro, com 64 algarismos")
    return valor.lower()


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="irpf_ai.pipelines.carga_production",
        description="Aplica em production um plano de carga já gerado e conferido (só o Farol)",
        allow_abbrev=False,  # senão `--c` valeria por `--carregar`
    )
    p.add_argument("--plano", type=Path, required=True, help="o JSON gerado pela simulação")
    p.add_argument("--sha256", type=_sha256, required=True, help="o do roteiro da entrega")
    p.add_argument("--carregar", action="store_true", help="grava (sem isto, só confere o plano)")
    args = p.parse_args(argv)
    try:
        plano = ler_plano(args.plano, args.sha256)
        saida = {k: plano[k] for k in ("ambiente", "controle", "versao_carga")}
        saida |= {"comandos": len(plano["comandos"]), "carregado": False}
        if args.carregar:
            saida |= {**aplicar(plano, **credenciais()), "carregado": True}
    except (RecusaError, carga_remota.ColisaoError) as e:
        sys.stderr.write(f"recusado, nada gravado: {e}\n")
        return 2
    except IncompleteCommit:
        sys.stderr.write(
            "a conexão caiu durante a confirmação: não dá para saber se a carga entrou. Confira a "
            "versão no CargaControle; repetir o mesmo plano não duplica nada\n"
        )
        return 1
    except Exception as e:  # a mensagem pode trazer o endereço ou um valor do plano
        sys.stderr.write(f"falhou, nada gravado: {type(e).__name__} {getattr(e, 'code', '')}\n")
        return 1
    sys.stdout.write(json.dumps(saida, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    logging.disable()  # o log do driver traz o endereço
    sys.exit(main())
