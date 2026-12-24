"""Regras determinísticas do Verificador (#132), uma por `Verificacao` do Grafo 1.

Importar este pacote registra as regras em `contrato.REGRAS` (pelo `@registrar` de cada
módulo). O motor usa esse registro.
"""

from irpf_ai.checks.verificador.regras import v01, v02, v03, v04, v05, v08, v09, v10, v11, v14, v15

__all__ = ["v01", "v02", "v03", "v04", "v05", "v08", "v09", "v10", "v11", "v14", "v15"]
