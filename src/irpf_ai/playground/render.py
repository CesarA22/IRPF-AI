"""Renderização do playground: resposta, painéis de verificação e relatório em markdown.

Tudo o que vem do grafo ou do usuário é DADO: sai escapado, sem link, imagem nem HTML
(ADR 0002, seção 10: o playground não pode virar canal de exfiltração). Por isso a resposta é
montada aqui a partir das afirmações e tabelas do `AnswerResult`, e não do texto pronto.
"""

import re
from collections.abc import Iterable
from datetime import UTC, datetime

from irpf_ai.agents.composicao import item, literal
from irpf_ai.agents.contract import AnswerResult, Tabela

_ESPECIAIS = re.compile(r"([\\`*_{}\[\]()#+!|~])")
_MAX_TRECHO = 300

MOTIVOS = {
    "sem_contexto": "sem contexto para responder com segurança",
    "citacao_invalida": "citação que não existe no grafo",
    "numero_divergente": "número divergente da fonte",
    "nao_sustentada": "afirmação não sustentada pelas fontes",
    "fonte_nao_aprovada": "fonte não aprovada",
    "consulta_vazia": "a consulta não encontrou registros",
    "fora_de_escopo": "pedido fora do escopo",
    "entrada_com_pii": "dado pessoal (CPF) em claro",
    "prazo_esgotado": "prazo esgotado",
}


def escapar(texto: object) -> str:
    """Markdown inerte: escapa os especiais e achata quebras de linha."""
    texto = str(texto).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return _ESPECIAIS.sub(r"\\\1", texto).replace("\r", " ").replace("\n", " ")


def _tabela(tabela: Tabela) -> str:
    cabecalho = "| " + " | ".join(escapar(c) for c in tabela.colunas) + " |"
    regua = "|" + "|".join("---" for _ in tabela.colunas) + "|"
    corpo = ["| " + " | ".join(escapar(c) for c in linha) + " |" for linha in tabela.linhas]
    return "\n".join([f"**{escapar(tabela.titulo)}**", "", cabecalho, regua, *corpo])


def resposta(result: AnswerResult) -> str:
    """Texto do chat: afirmações e tabelas, ou a abstenção com o motivo."""
    if result.abstained:
        motivo = MOTIVOS.get(result.abstention_reason or "", result.abstention_reason or "")
        return (
            f"**Não sei / precisa revisão humana** ({escapar(motivo)}).\n\n"
            f"{literal(result.answer, escapar)}"
        )
    linhas = []
    for claim in result.claims:
        if claim.origem == "llm":
            continue
        texto = literal(claim.texto, escapar)
        linhas.append(item(texto, proposto="proposto" in claim.sinalizacoes))
    prosa = " ".join(escapar(c.texto) for c in result.claims if c.origem == "llm")
    resumo = [f"**Resumo (IA, conferido):** {prosa}"] if prosa else []
    partes = [*resumo, "\n".join(linhas), *(_tabela(t) for t in result.tables)]
    if any("proposto" in c.sinalizacoes for c in result.claims):
        partes.append("_Itens marcados como proposto ainda não foram aprovados pelo escritório._")
    return "\n\n".join(partes)


def verificacao(result: AnswerResult) -> str:
    """Confiança, rota, trilha da verificação, latência por etapa, consumo e versões."""
    estado = "abstenção" if result.abstained else "respondida"
    linhas = [
        f"**Confiança:** {result.confidence:.2f} ({estado})",
        f"**Rota:** {', '.join(result.route) or '—'}",
    ]
    if result.abstained:
        linhas.append(f"**Motivo:** {escapar(MOTIVOS.get(result.abstention_reason or '', ''))}")
    if result.cache.hit:
        linhas.append(
            f"**Cache:** explicação da requisição {escapar(result.cache.origin_request_id)}"
        )
    linhas.append("")
    linhas.append("**Trilha de verificação**")
    for passo in result.verification:
        sinal = "✅" if passo.ok else "❌"
        detalhe = f": {escapar(passo.detalhe)}" if passo.detalhe else ""
        linhas.append(f"- {sinal} camada {passo.camada}, {escapar(passo.regra)}{detalhe}")
    if not result.verification:
        linhas.append("- (sem passos)")
    linhas.append("")
    etapas = ", ".join(f"{escapar(k)} {v:.0f} ms" for k, v in result.latency_ms.items())
    linhas.append(f"**Latência:** {etapas or '—'}")
    custo = result.usage.cost_usd
    linhas.append(
        f"**Consumo:** {result.usage.calls} chamada(s) de LLM, "
        f"{result.usage.input_tokens} tokens de entrada, {result.usage.output_tokens} de saída, "
        + ("custo desconhecido" if custo is None else f"US$ {custo:.6f}")
    )
    linhas.append(
        f"**Versões:** agente {escapar(result.agent_version)}, carga "
        f"{escapar(result.versao_carga or '—')}"
    )
    return "\n".join(linhas)


def citacoes(result: AnswerResult) -> str:
    if not result.citations:
        return "_Sem citações._"
    linhas = []
    for c in result.citations:
        status = f" · **{c.status}**" if c.status else ""
        # Dentro de `code` o markdown é literal: basta tirar as crases.
        linhas.append(f"- `{c.ref.replace('`', '')}` ({escapar(c.label)}){status}")
        if c.texto:
            trecho = c.texto if len(c.texto) <= _MAX_TRECHO else c.texto[:_MAX_TRECHO] + "…"
            linhas.append(f"  > {escapar(trecho)}")
        elif c.props:
            props = "; ".join(f"{escapar(k)}: {escapar(v)}" for k, v in c.props.items())
            linhas.append(f"  {props}")
    return "\n".join(linhas)


def consultas(result: AnswerResult) -> str:
    if not result.queries:
        return "_Nenhuma consulta executada._"
    blocos = []
    for q in result.queries:
        cabecalho = (
            f"**{escapar(q.ref)}** · {escapar(q.ferramenta or q.rota)} · {q.linhas} linha(s)"
            f" · {q.latency_ms:.0f} ms" + (" · refs truncadas" if q.truncado else "")
        )
        detalhes = []
        if q.params:
            detalhes.append(f"parâmetros: {escapar(q.params)}")
        if q.filtros:
            detalhes.append(f"filtros em código: {escapar(q.filtros)}")
        if q.derivacao:
            detalhes.append(f"derivação: {escapar(q.derivacao)}")
        cypher = q.cypher.replace("~~~", "")
        blocos.append("\n".join([cabecalho, *(f"- {d}" for d in detalhes), "~~~cypher",
                                 cypher.strip(), "~~~"]))  # fmt: skip
    return "\n\n".join(blocos)


def relatorio(pergunta: str, result: AnswerResult, *, agora: datetime | None = None) -> str:
    """Relatório exportável (#19): pergunta, resposta, tabelas, critério usado e evidências."""
    quando = (agora or datetime.now(UTC)).strftime("%d/%m/%Y %H:%M UTC")
    partes = [
        "# Relatório do chatbot de verificação (PoC DIRPF)",
        f"_Gerado em {quando} · agente {escapar(result.agent_version)} · carga "
        f"{escapar(result.versao_carga or '—')}_",
        f"## Pergunta\n\n{escapar(pergunta)}",
        f"## Resposta\n\n{resposta(result)}",
    ]
    criterios = [q.derivacao for q in result.queries if q.derivacao]
    if criterios:
        partes.append(
            "## Critério e derivação\n\n" + "\n".join(f"- {escapar(c)}" for c in criterios)
        )
    partes.append(f"## Verificação\n\n{verificacao(result)}")
    partes.append(f"## Citações\n\n{citacoes(result)}")
    partes.append(f"## Consultas\n\n{consultas(result)}")
    return "\n\n".join(partes) + "\n"


def nomes_arquivo(partes: Iterable[str]) -> str:
    """Nome de arquivo seguro para o relatório."""
    base = "-".join(re.sub(r"[^a-z0-9]+", "-", p.lower()).strip("-") for p in partes if p)
    return (base or "relatorio")[:80] + ".md"
