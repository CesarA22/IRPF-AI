"""O texto da resposta, montado das afirmações e das tabelas (ADR 0002, seção 4).

Um montador só: o agente escreve a resposta por aqui, e a guarda do texto interno (`interno.py`)
confere por aqui se tudo o que está no texto tem dono.
"""

from collections.abc import Sequence

from irpf_ai.agents.contract import ClaimOut, Tabela


def compor(claims: Sequence[ClaimOut], tabelas: Sequence[Tabela] = ()) -> str:
    prosa = " ".join(c.texto for c in claims if c.origem == "llm")
    linhas = [
        f"- {c.texto}" + (" _(proposto)_" if "proposto" in c.sinalizacoes else "")
        for c in claims
        if c.origem == "codigo"
    ]
    partes = ([f"**Resumo:** {prosa}"] if prosa else []) + ["\n".join(linhas)]
    partes += [tabela_markdown(t) for t in tabelas]
    if any("proposto" in c.sinalizacoes for c in claims):
        partes.append("_Itens marcados como proposto ainda não foram aprovados pelo escritório._")
    return "\n\n".join(partes)


def tabela_markdown(tabela: Tabela) -> str:
    def celula(texto: str) -> str:
        return texto.replace("|", "\\|").replace("\n", " ")

    cabecalho = "| " + " | ".join(map(celula, tabela.colunas)) + " |"
    regua = "|" + "|".join("---" for _ in tabela.colunas) + "|"
    corpo = ["| " + " | ".join(map(celula, linha)) + " |" for linha in tabela.linhas]
    return "\n".join([f"**{celula(tabela.titulo)}**", "", cabecalho, regua, *corpo])
