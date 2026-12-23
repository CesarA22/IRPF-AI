"""Regras determinísticas do Verificador (#132), uma por `Verificacao` do Grafo 1.

Importar este pacote registra as regras em `contrato.REGRAS` (pelo `@registrar` de cada
módulo). O motor usa esse registro.
"""

from irpf_ai.checks.verificador.regras import v02, v03, v04, v11

__all__ = ["v02", "v03", "v04", "v11"]
