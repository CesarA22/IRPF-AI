"""Catálogo de ferramentas determinísticas (ADR 0002, seção 5c; demo de 28/12, #19).

Cada ferramenta: Cypher nosso (parâmetros sempre por `$param`), pós-processamento em código
quando o Cypher não basta (registrado em `filtros`/`derivacao` da consulta) e renderização de
fatos e tabelas. Elementos `rejeitado` nunca entram; `proposto` entra sinalizado, exceto nas
ferramentas `gera_apontamento`, que só usam `aprovado`.
"""

from collections.abc import Mapping
from typing import Any

from pydantic import JsonValue

from irpf_ai.agents.answer.routes.ferramentas.completude import ItensSemDocumento
from irpf_ai.agents.answer.routes.ferramentas.contribuintes import (
    ListarDossies,
    RankingComplexidade,
    TiposDeAtivo,
)
from irpf_ai.agents.answer.routes.ferramentas.declaracao import DeclaracaoEntregue
from irpf_ai.agents.answer.routes.ferramentas.ontologia import (
    BaseDaVerificacao,
    DocumentosExigidos,
    ListarSecoes,
    ListarVerificacoes,
)
from irpf_ai.agents.answer.routes.tools import Ferramenta

FERRAMENTAS: Mapping[str, Ferramenta[Any]] = {
    f.nome: f
    for f in (
        TiposDeAtivo(),
        RankingComplexidade(),
        DocumentosExigidos(),
        ListarSecoes(),
        ListarVerificacoes(),
        BaseDaVerificacao(),
        ItensSemDocumento(),
        ListarDossies(),
        DeclaracaoEntregue(),
    )
}


def catalogo_para_roteador() -> list[dict[str, JsonValue]]:
    """Nome, descrição e JSON schema dos parâmetros de cada ferramenta (prompt do roteador)."""
    return [
        {"nome": f.nome, "descricao": f.descricao, "parametros": f.parametros.model_json_schema()}
        for f in FERRAMENTAS.values()
    ]
