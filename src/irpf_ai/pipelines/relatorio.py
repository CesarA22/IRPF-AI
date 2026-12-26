"""Relatório de qualidade da carga (#10): consultas Cypher só de leitura e markdown.

Números saem das consultas, nunca de LLM. Cobre contagens, órfãos, duplicatas suspeitas,
cobertura das 14 seções e das 15 verificações, propostas pendentes e o uso dos tipos do
seed pelo Grafo 2 (insumo da evolução da ontologia).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

CONSULTAS: dict[str, str] = {
    "cargas": "MATCH (c:CargaControle) RETURN c.id AS id, c.versao_carga AS versao, "
    "toString(c.concluida_em) AS em ORDER BY id",
    "nos": "MATCH (n) WHERE n:Normativo OR n:Contribuinte "
    "RETURN CASE WHEN n:Normativo THEN 'Grafo 1' ELSE 'Grafo 2' END AS grafo, "
    "[l IN labels(n) WHERE NOT l IN ['Normativo', 'Contribuinte']][0] AS label, count(*) AS n "
    "ORDER BY grafo, label",
    "relacoes": "MATCH (a)-[r]->() WHERE a:Normativo OR a:Contribuinte "
    "RETURN type(r) AS tipo, count(*) AS n ORDER BY tipo",
    "orfaos": "MATCH (n) WHERE (n:Normativo OR n:Contribuinte) AND NOT (n)--() "
    "RETURN [l IN labels(n) WHERE NOT l IN ['Normativo', 'Contribuinte']][0] AS label, "
    "count(*) AS n, collect(coalesce(n.id, n.codigo, toString(n.numero)))[..5] AS exemplos "
    "ORDER BY label",
    "duplicatas_texto": "MATCH (d:Dispositivo) WHERE d.texto IS NOT NULL AND d.texto <> '' "
    "WITH d.fonte_id AS fonte, d.texto AS texto, collect(d.id) AS ids WHERE size(ids) > 1 "
    "RETURN fonte, size(ids) AS n, ids[..4] AS exemplos ORDER BY n DESC LIMIT 20",
    "cobertura_secoes": "MATCH (s:SecaoDeclaracao) "
    "RETURN s.numero AS numero, s.nome AS nome, s.em_escopo AS em_escopo, "
    "COUNT { (:Dispositivo)-[:TRATA_DE]->(s) } AS dispositivos, "
    "COUNT { (:TipoDocumento)-[:SUBSIDIA]->(s) } AS tipos_documento, "
    "COUNT { (:TipoItem)-[:DECLARADO_EM]->(s) } AS tipos_item ORDER BY numero",
    "cobertura_verificacoes": "MATCH (v:Verificacao) "
    "RETURN v.codigo AS codigo, v.nome AS nome, "
    "COUNT { (v)-[:CONFRONTA]->(:TipoDocumento) } AS tipos_documento, "
    "COUNT { (v)<-[:FUNDAMENTA]-() } AS fundamentos ORDER BY codigo",
    "propostas": "MATCH (n:Normativo) WHERE n.status = 'proposto' "
    "RETURN 'nó' AS elemento, [l IN labels(n) WHERE l <> 'Normativo'][0] AS tipo, count(*) AS n "
    "UNION ALL MATCH (:Normativo)-[r]->(:Normativo) WHERE r.status = 'proposto' "
    "RETURN 'relação' AS elemento, type(r) AS tipo, count(*) AS n",
    "legislacao": "MATCH (f:Fonte {tipo: 'lei'}) "
    "RETURN f.id AS lei, COUNT { (:Dispositivo {situacao: 'vigente'})-[:PERTENCE_A]->(f) } AS vigentes, "
    "COUNT { (d:Dispositivo)-[:PERTENCE_A]->(f) WHERE d.situacao = 'revogado' } AS revogados, "
    "COUNT { (d:Dispositivo)-[:PERTENCE_A]->(f) WHERE d.situacao = 'redacao_anterior' } "
    "AS redacoes_anteriores, COUNT { (d:Dispositivo)-[:PERTENCE_A]->(f) WHERE d.id ENDS WITH '_cpt' "
    "AND d.situacao = 'vigente' } AS artigos ORDER BY lei",
    "uso_tipos_item": "MATCH (t:TipoItem) "
    "RETURN t.codigo AS codigo, COUNT { MATCH (i:ItemPatrimonial) WHERE i.tipo_codigo = t.codigo } "
    "AS itens ORDER BY itens DESC, codigo",
    "uso_tipos_documento": "MATCH (t:TipoDocumento) "
    "RETURN t.codigo AS codigo, COUNT { MATCH (d:Documento) WHERE d.tipo_codigo = t.codigo } "
    "AS documentos ORDER BY documentos DESC, codigo",
    "codigos_sem_tipo": "MATCH (i:ItemPatrimonial) WHERE NOT EXISTS { MATCH (t:TipoItem) "
    "WHERE t.codigo = i.tipo_codigo } RETURN 'ItemPatrimonial' AS label, i.tipo_codigo AS codigo, "
    "count(*) AS n UNION ALL MATCH (d:Documento) WHERE NOT EXISTS { MATCH (t:TipoDocumento) "
    "WHERE t.codigo = d.tipo_codigo } RETURN 'Documento' AS label, d.tipo_codigo AS codigo, count(*) AS n",
    # ADR 0003: toda carga de Dossie grava status explícito, num destes valores.
    "dossies_sem_status": "MATCH (d:Dossie) WHERE d.status IS NULL OR NOT d.status IN "
    "['aberto', 'em_analise', 'concluido', 'arquivado'] "
    "RETURN coalesce(d.status, '(sem status)') AS status, count(*) AS n, "
    "collect(d.id)[..5] AS exemplos ORDER BY status",
}


def plano_relatorio(ambiente: str) -> dict[str, Any]:
    return {
        "ambiente": ambiente,
        "modo": "consulta",
        "consultas": [{"nome": n, "cypher": c, "params": {}} for n, c in CONSULTAS.items()],
    }


def _tabela(linhas: list[dict[str, Any]], colunas: list[str]) -> str:
    if not linhas:
        return "_nenhum_\n"
    cab = "| " + " | ".join(colunas) + " |\n|" + "---|" * len(colunas) + "\n"
    corpo = "".join(
        "| " + " | ".join(str(linha.get(c, "")) for c in colunas) + " |\n" for linha in linhas
    )
    return cab + corpo


def markdown(
    resultados: dict[str, list[dict[str, Any]]], ambiente: str, gerado_em: datetime
) -> str:
    secoes = resultados["cobertura_secoes"]
    verificacoes = resultados["cobertura_verificacoes"]
    sem_dispositivo = [s for s in secoes if s["em_escopo"] and not s["dispositivos"]]
    sem_fundamento = [v for v in verificacoes if not v["fundamentos"]]
    sem_confronto = [v for v in verificacoes if not v["tipos_documento"]]
    nao_usados_ti = [t["codigo"] for t in resultados["uso_tipos_item"] if not t["itens"]]
    partes = [
        f"# Relatório de qualidade do grafo ({ambiente})\n",
        f"Gerado em {gerado_em:%d/%m/%Y %H:%M} UTC, por consultas Cypher só de leitura.\n",
        "## Cargas\n" + _tabela(resultados["cargas"], ["id", "versao", "em"]),
        "## Nós por label\n" + _tabela(resultados["nos"], ["grafo", "label", "n"]),
        "## Relações por tipo\n" + _tabela(resultados["relacoes"], ["tipo", "n"]),
        "## Órfãos (nós sem relação)\n" + _tabela(resultados["orfaos"], ["label", "n", "exemplos"]),
        "## Duplicatas suspeitas (Dispositivos com texto idêntico na mesma fonte)\n"
        + _tabela(resultados["duplicatas_texto"], ["fonte", "n", "exemplos"]),
        "## Cobertura das 14 seções\n"
        + _tabela(
            secoes, ["numero", "nome", "em_escopo", "dispositivos", "tipos_documento", "tipos_item"]
        )
        + f"\nSeções em escopo sem nenhum Dispositivo: "
        f"{', '.join(str(s['numero']) for s in sem_dispositivo) or 'nenhuma'}.\n",
        "## Cobertura das 15 verificações\n"
        + _tabela(verificacoes, ["codigo", "nome", "tipos_documento", "fundamentos"])
        + f"\nSem tipo de documento confrontado: {', '.join(v['codigo'] for v in sem_confronto) or 'nenhuma'}. "
        f"Sem dispositivo que as fundamente (FUNDAMENTA): "
        f"{', '.join(v['codigo'] for v in sem_fundamento) or 'nenhuma'}.\n",
        "## Propostas pendentes de aprovação (status = proposto)\n"
        + _tabela(resultados["propostas"], ["elemento", "tipo", "n"]),
        "## Legislação (dispositivos por lei e situação)\n"
        + _tabela(
            resultados.get("legislacao", []),
            ["lei", "artigos", "vigentes", "revogados", "redacoes_anteriores"],
        ),
        "## Evolução da ontologia: uso dos tipos do seed pelo Grafo 2\n"
        + _tabela(resultados["uso_tipos_item"], ["codigo", "itens"])
        + f"\nTipos de item sem uso: {', '.join(nao_usados_ti) or 'nenhum'}.\n\n"
        + _tabela(resultados["uso_tipos_documento"], ["codigo", "documentos"])
        + "\nCódigos usados no Grafo 2 sem tipo no Grafo 1:\n"
        + _tabela(resultados["codigos_sem_tipo"], ["label", "codigo", "n"]),
        "## Dossiês sem status válido (aberto, em_analise, concluido ou arquivado)\n"
        + _tabela(resultados.get("dossies_sem_status", []), ["status", "n", "exemplos"]),
        "## Custo de LLM\nEsta carga não chama LLM (parte 1 do #10). Embeddings, resolução por "
        "vetor e estruturação entram na parte 2, com o custo medido pelo gateway.\n",
    ]
    return "\n".join(partes)
