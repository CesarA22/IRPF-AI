"""Apoio aos testes dos pipelines: constantes e PDFs SINTÉTICOS (nunca usar os PDFs reais)."""

from __future__ import annotations

import pymupdf

BASE = "https://www.gov.br/receitafederal/pt-br/assuntos/meu-imposto-de-renda/preenchimento/"
PERGUNTAO_URL = "https://www.gov.br/receitafederal/pt-br/centrais/perguntao-teste.pdf"

_A4 = (595, 842)


def _escrever(pagina: pymupdf.Page, linhas: list[tuple[str, str, float]]) -> None:
    y = 50.0
    for texto, fonte, tamanho in linhas:
        pagina.insert_text((50, y), texto, fontname=fonte, fontsize=tamanho)
        y += tamanho + 8


def perguntao_sintetico() -> bytes:
    """Três páginas no layout do Perguntão: capítulo 14 pt, subtópico e pergunta em negrito."""
    doc = pymupdf.open()
    capa = doc.new_page(width=_A4[0], height=_A4[1])
    _escrever(
        capa, [("PERGUNTAS E RESPOSTAS", "hebo", 20), ("001", "helv", 10), ("Imóveis", "helv", 10)]
    )

    p2 = doc.new_page(width=_A4[0], height=_A4[1])
    _escrever(
        p2,
        [
            ("PRAZO PARA", "hebo", 14),
            ("APRESENTAÇÃO", "hebo", 14),
            ("PRAZO NORMAL", "hebo", 10),
            ("001 - Qual é o prazo?", "hebo", 10),
            ("Até maio.", "helv", 10),
            ("DECLARAÇÃO DE BENS E DIREITOS", "hebo", 14),
            ("IMÓVEIS", "hebo", 10),
            ("002 - Como declarar", "hebo", 10),
            ("imóvel?", "hebo", 10),
            ("Pelo custo de aquisição, sem", "helv", 10),
            ("atualização.", "helv", 10),
            ("•", "helv", 10),
            ("Item com marcador.", "helv", 10),
            ("Consulte a pergunta 001", "helv", 10),
        ],
    )
    p2.insert_text((50, 800), "Retorno ao sumário", fontname="helv", fontsize=10)
    p2.insert_text((290, 816), "2", fontname="tiro", fontsize=10)

    p3 = doc.new_page(width=_A4[0], height=_A4[1])
    _escrever(
        p3,
        [
            ("003 - Continua no mesmo capítulo?", "hebo", 10),
            ("Sim.", "helv", 10),
            ("999 - número fora de sequência fica na resposta.", "helv", 10),
            ("CARNÊ-LEÃO", "hebo", 14),
            ("004 - Pergunta de carnê-leão?", "hebo", 10),
            ("Resposta.", "helv", 10),
            ("CAPÍTULO NOVO", "hebo", 14),
            ("005 - Pergunta de capítulo desconhecido?", "hebo", 10),
            ("Resposta.", "helv", 10),
        ],
    )
    dados = doc.tobytes()
    doc.close()
    return dados
