"""Apoio aos testes dos pipelines: constantes e PDFs SINTÉTICOS (nunca usar os PDFs reais)."""

from __future__ import annotations

import io

from PIL import Image
from reportlab.lib.utils import ImageReader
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


def _imagem_cinza(lado: int = 40) -> ImageReader:
    return ImageReader(Image.new("RGB", (lado, lado), (180, 180, 180)))


def slides_sinteticos() -> bytes:
    """Três slides 720x540: só texto; print de tela (imagem grande); texto com logo pequeno."""
    largura, altura = 720.0, 540.0
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=(largura, altura))

    def escrever(linhas: list[Linha]) -> None:
        y = 40.0
        for texto, fonte, tamanho in linhas:
            c.setFont(_FONTES[fonte], tamanho)
            c.drawString(50, altura - y, texto)
            y += tamanho + 4

    escrever(
        [("Regras gerais", "b", 20)]
        + [(f"Linha de orientação número {i} do slide.", "r", 12) for i in range(25)]
    )
    c.showPage()

    escrever([("Ficha Bens e Direitos", "b", 20)])
    # (x, y) é o canto inferior esquerdo: retângulo 60..660 x 100..500 a partir do topo.
    c.drawImage(_imagem_cinza(), 60, altura - 500, width=600, height=400)
    c.showPage()

    escrever([("Encerramento", "b", 20), ("Dúvidas com a equipe.", "r", 12)])
    c.drawImage(_imagem_cinza(), 650, altura - 520, width=50, height=40)
    c.showPage()
    c.save()
    return buffer.getvalue()


def pdf_de_slides_com_print(n: int) -> bytes:
    """``n`` slides 720x540, cada um só com título e um print de tela (vai para visão)."""
    largura, altura = 720.0, 540.0
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=(largura, altura))
    for i in range(n):
        c.setFont(_FONTES["b"], 20)
        c.drawString(50, altura - 40, f"Tela {i + 1}")
        c.drawImage(_imagem_cinza(), 60, altura - 500, width=600, height=400)
        c.showPage()
    c.save()
    return buffer.getvalue()


def pdf_de_slides(slides: list[tuple[str | None, bool]]) -> bytes:
    """Slides 720x540: (texto da linha ou None, com print de tela grande?)."""
    largura, altura = 720.0, 540.0
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=(largura, altura))
    for texto, com_print in slides:
        if texto:
            c.setFont(_FONTES["b"], 16)
            c.drawString(50, altura - 40, texto)
        if com_print:
            c.drawImage(_imagem_cinza(), 60, altura - 500, width=600, height=400)
        c.showPage()
    c.save()
    return buffer.getvalue()
