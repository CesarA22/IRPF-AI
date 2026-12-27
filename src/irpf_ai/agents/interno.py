"""O texto do escritório não sai do sistema (#200).

O manual interno e as interpretações do escritório são confidenciais. O chat privado os mostra;
quem leva a resposta para fora passa por aqui: o retrato do link público (`api/publico.py`) e a
gravação das respostas dos evals, que vai para um repo público.
"""

from collections.abc import Mapping, Sequence
from typing import Any, Final

from pydantic import ValidationError

from irpf_ai.agents.composicao import compor
from irpf_ai.agents.contract import ClaimOut, Tabela

OMITIDO: Final = "(orientação interna do escritório, texto omitido)"
# Lista positiva: público é só o texto da Receita e da lei. Fonte nova nasce interna.
_PUBLICAS = ("rfb:", "urn:lex:")


def interna(ref: str) -> bool:
    label = ref.partition(":")[0]
    return label in {"Dispositivo", "Interpretacao", "Trecho"} and not publica(ref)


def publica(ref: str) -> bool:
    """Texto da Receita ou da lei. A interpretação é sempre do escritório: a chave dela pode ter o
    prefixo da norma lida."""
    label, _, chave = ref.partition(":")
    return label in {"Dispositivo", "Fonte", "Trecho"} and chave.startswith(_PUBLICAS)


def sem_texto_interno(resultado: Mapping[str, Any]) -> dict[str, Any]:
    """Cópia do resultado (JSON) sem o texto de fonte interna. As refs ficam: dizem que houve uma
    fonte interna, não o que ela diz.

    Havendo fonte interna, só fica o texto com dono: a resposta é remontada das afirmações e das
    tabelas públicas, se a original é exatamente a montagem das suas. Se não for, há texto sem
    atribuição, e tudo sai. A prosa do modelo sai sempre: ele leu o texto interno."""
    citacoes = resultado.get("citations", [])
    afirmacoes, tabelas = resultado.get("claims", []), resultado.get("tables", [])
    citadas = {r for a in afirmacoes for r in a["citacoes"]}.union(*map(_refs, tabelas))
    internas = set(filter(interna, citadas.union(str(c.get("ref", "")) for c in citacoes)))
    if not internas and not any(map(_do_escritorio, afirmacoes)):
        return dict(resultado)

    limpo = {
        **resultado,
        "answer": OMITIDO,
        "claims": [{**a, "texto": OMITIDO} for a in afirmacoes],
        "tables": [],
        "citations": [
            {**c, "texto": None, "props": {}} if c.get("ref") in internas else c for c in citacoes
        ],
        # O detalhe de uma conferência pode repetir um pedaço da frase conferida.
        "verification": [{**p, "detalhe": None} for p in resultado.get("verification", [])],
    }
    fatos = [
        {**a, "texto": OMITIDO} if _do_escritorio(a) else a
        for a in afirmacoes
        if a.get("origem") == "codigo"
    ]
    com_dono = internas <= citadas and _montar(afirmacoes, tabelas) == resultado["answer"]
    if not com_dono or not fatos:
        return limpo
    # O título e as colunas também podem vir da fonte interna: a tabela que a cita sai inteira.
    publicas = [t for t in tabelas if internas.isdisjoint(_refs(t))]
    resposta = _montar(fatos, publicas)
    if len(publicas) < len(tabelas):
        resposta = f"{resposta}\n\n{OMITIDO}"
    return {**limpo, "answer": resposta, "claims": fatos, "tables": publicas}


def _refs(tabela: Mapping[str, Any]) -> set[str]:
    return {ref for linha in tabela["citacoes_por_linha"] for ref in linha}


def _do_escritorio(afirmacao: Mapping[str, Any]) -> bool:
    return afirmacao.get("natureza") == "interpretacao_escritorio" or any(
        map(interna, afirmacao["citacoes"])
    )


def _montar(
    afirmacoes: Sequence[Mapping[str, Any]], tabelas: Sequence[Mapping[str, Any]]
) -> str | None:
    try:
        return compor(
            [ClaimOut.model_validate(a) for a in afirmacoes],
            [Tabela.model_validate(t) for t in tabelas],
        )
    except ValidationError:  # resultado antigo, fora do contrato de hoje
        return None
