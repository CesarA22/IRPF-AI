"""Os textos que o agente monta usam as aspas curvas do português do Brasil (“ ”), nunca « »."""

from pathlib import Path

import irpf_ai.agents.answer as pacote_do_agente

ANGULARES = ("\u00ab", "\u00bb")  # « »


def test_textos_do_agente_sem_aspas_angulares() -> None:
    raiz = Path(pacote_do_agente.__file__).parent
    com_angulares = [
        str(arquivo.relative_to(raiz))
        for arquivo in sorted(raiz.rglob("*.py"))
        if any(a in arquivo.read_text(encoding="utf-8") for a in ANGULARES)
    ]
    assert com_angulares == []
