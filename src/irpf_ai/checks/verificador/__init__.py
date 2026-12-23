"""Verificador de completude e consistência (#132): regras determinísticas, motor e Apontamento.

- `contrato`: o que uma regra devolve (`Achado`, `ValorComparado`) e como se registra.
- `motor`: roda as regras registradas sobre um dossiê e separa apontamento, sinalizado e
  inconclusivo.
- `apontamentos`: grava o resultado no Grafo 2, idempotente e com vigência.
"""
