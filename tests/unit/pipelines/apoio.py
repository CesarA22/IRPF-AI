"""Apoio aos testes dos pipelines: constantes e PDFs SINTÉTICOS (nunca usar os PDFs reais)."""

from __future__ import annotations

import io

from reportlab.pdfgen import canvas

BASE = "https://www.gov.br/receitafederal/pt-br/assuntos/meu-imposto-de-renda/preenchimento/"
PERGUNTAO_URL = "https://www.gov.br/receitafederal/pt-br/centrais/perguntao-teste.pdf"

_A4 = (595.0, 842.0)
_FONTES = {"b": "Helvetica-Bold", "r": "Helvetica", "t": "Times-Roman"}

Linha = tuple[str, str, float]  # (texto, fonte b|r|t, tamanho)


def pdf_de_paginas(
    paginas: list[list[Linha]], rodapes: list[list[tuple[str, float]]] | None = None
) -> bytes:
    """Uma página por lista de linhas, de cima para baixo; ``rodapes``: (texto, y a partir do topo)."""
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=_A4)
    for i, linhas in enumerate(paginas):
        y = 50.0
        for texto, fonte, tamanho in linhas:
            c.setFont(_FONTES[fonte], tamanho)
            c.drawString(50, _A4[1] - y, texto)
            y += tamanho + 8
        for texto, topo in (rodapes or [])[i] if rodapes and i < len(rodapes) else []:
            c.setFont(_FONTES["t"], 10)
            c.drawString(290, _A4[1] - topo, texto)
        c.showPage()
    c.save()
    return buffer.getvalue()


def perguntao_sintetico() -> bytes:
    """Layout do Perguntão: capítulo 14 pt, subtópico e enunciado em negrito, resposta normal."""
    capa: list[Linha] = [("PERGUNTAS E RESPOSTAS", "b", 20), ("001", "r", 10), ("Imóveis", "r", 10)]
    p2: list[Linha] = [
        ("PRAZO PARA", "b", 14),
        ("APRESENTAÇÃO", "b", 14),
        ("PRAZO NORMAL", "b", 10),
        ("001 — Qual é o prazo?", "b", 10),
        ("Até maio.", "r", 10),
        ("DECLARAÇÃO DE BENS E DIREITOS", "b", 14),
        ("IMÓVEIS", "b", 10),
        ("002 — Como declarar", "b", 10),
        ("imóvel?", "b", 10),
        ("Pelo custo de aquisição, sem", "r", 10),
        ("atualização.", "r", 10),
        ("• Item com marcador.", "r", 10),
        ("Consulte a pergunta 001", "r", 10),
        ("Retorno ao sumário", "r", 10),
    ]
    p3: list[Linha] = [
        ("003 — Continua no mesmo capítulo?", "b", 10),
        ("Sim.", "r", 10),
        ("999 — número fora de sequência fica na resposta.", "r", 10),
        ("CARNÊ-LEÃO", "b", 14),
        ("004 — Pergunta de carnê-leão?", "b", 10),
        ("Resposta.", "r", 10),
        ("CAPÍTULO NOVO", "b", 14),
        ("005 — Pergunta de capítulo desconhecido?", "b", 10),
        ("Resposta.", "r", 10),
    ]
    return pdf_de_paginas([capa, p2, p3], rodapes=[[], [("2", 816)], [("3", 816)]])
