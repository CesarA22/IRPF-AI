"""O texto do escritório não sai do sistema (#200).

O manual interno e as interpretações do escritório são confidenciais. O chat privado os mostra;
quem leva a resposta para fora passa por aqui: o retrato do link público (`api/publico.py`) e a
gravação das respostas dos evals, que vai para um repo público.
"""

from collections.abc import Mapping
from typing import Any, Final

OMITIDO: Final = "(orientação interna do escritório, texto omitido)"
_NORMATIVO = frozenset({"Dispositivo", "Interpretacao", "Trecho"})
# Lista positiva: público é só o texto da Receita e da lei. Fonte nova nasce interna.
_PUBLICAS = ("rfb:", "urn:lex:")


def interna(ref: str) -> bool:
    label, _, chave = ref.partition(":")
    return label in _NORMATIVO and not chave.startswith(_PUBLICAS)


def sem_texto_interno(resultado: Mapping[str, Any]) -> dict[str, Any]:
    """Cópia do resultado (JSON) sem o texto de fonte interna na resposta, nas afirmações, nas
    tabelas e nas citações. As refs ficam: dizem que houve uma fonte interna, não o que ela diz.

    Sem saber qual parte da resposta é da fonte interna, a resposta inteira sai."""
    citacoes = resultado.get("citations", [])
    internas = {ref for c in citacoes if interna(ref := str(c.get("ref", "")))}
    if not internas:
        return dict(resultado)

    afirmacoes, tabelas = resultado.get("claims", []), resultado.get("tables", [])
    textos = [a["texto"] for a in afirmacoes if internas.intersection(a["citacoes"])]
    em_afirmacao = internas.issubset(r for a in afirmacoes for r in a["citacoes"])
    em_tabela = any(internas.intersection(r) for t in tabelas for r in t["citacoes_por_linha"])
    resposta = resultado["answer"]
    if em_tabela or not em_afirmacao or not all(t in resposta for t in textos):
        resposta = OMITIDO
    for texto in sorted(textos, key=len, reverse=True):  # o maior antes: um pode conter o outro
        resposta = resposta.replace(texto, OMITIDO)

    limpo = {**resultado, "answer": resposta}
    limpo["citations"] = [
        {**c, "texto": None, "props": {}} if c.get("ref") in internas else c for c in citacoes
    ]
    if afirmacoes:
        limpo["claims"] = [
            {**a, "texto": OMITIDO} if internas.intersection(a["citacoes"]) else a
            for a in afirmacoes
        ]
    if tabelas:
        limpo["tables"] = [
            {**t, "linhas": [[OMITIDO] * len(celulas) if internas.intersection(refs) else celulas
                             for celulas, refs in zip(t["linhas"], t["citacoes_por_linha"],
                                                      strict=True)]}
            for t in tabelas
        ]  # fmt: skip
    return limpo
