"""O que a V14 e a V15 leem igual (#132): a empresa do fato e a ata de lucros dela.

- **Empresa do fato:** o CNPJ que o Extrator gravou (``contraparte_cnpj``: a PJ pode ainda não
  ter nó) ou o da ``CONTRAPARTE``, na mesma ordem da V01 e da V08 (``regras.fontes``).
- **Ata (TD-ATA-APROVACAO-LUCROS):** vale para o lucro quando quem a emitiu (``EMITIDO_POR``) é
  a empresa que pagou, também quando o fato saiu da própria ata: a de outra empresa nunca vale.
  Se falta o CNPJ de um dos lados, qualquer ata do dossiê pode ser a da empresa: não dá para
  conferir, e a regra não decide por ela (nem em dia, nem em falta). É o caso de toda ata que
  entra pela ingestão hoje: o CNPJ, a data e o período que o Extrator lê nela ainda não são
  usados aqui (#222). A ata vale pela presença: o conteúdo (lucros apurados até 2025, aprovação
  até 31/12/2025) é o que o tipo define.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, LiteralString

ATA = "TD-ATA-APROVACAO-LUCROS"

# Os CNPJs de quem pagou o fato ``f`` (a regra só usa quando é um só).
CNPJS_DO_FATO: LiteralString = """
            CASE WHEN f.contraparte_cnpj IS NOT NULL THEN [f.contraparte_cnpj]
                 ELSE [(f)-[:CONTRAPARTE]->(pj:PessoaJuridica) | pj.cnpj] END"""

# As atas do dossiê ``d``, com o CNPJ de quem emitiu cada uma (``$ata``).
ATAS_DO_DOSSIE: LiteralString = """
  COLLECT {
    MATCH (doc:Documento)-[:INTEGRA]->(d)
    WHERE coalesce(doc.tipo_codigo, doc.tipo_extraido) = $ata
    WITH DISTINCT doc
    RETURN {hash: doc.hash, cnpjs: [(doc)-[:EMITIDO_POR]->(pj:PessoaJuridica) | pj.cnpj]} AS x
      ORDER BY x.hash
  } AS atas
"""


def ano_do_fato(quando: str | None, ano: Any) -> str | None:
    """O ano do fato: o da data (ou do mês) do pagamento; sem ela, o ``ano_calendario`` dele."""
    if quando:
        return quando[:4]
    return None if ano is None else str(ano)


def um_so(valores: Iterable[Any]) -> Any | None:
    """O valor, quando é um só (sem contar os ausentes); senão ``None``: não se escolhe."""
    distintos = {v for v in valores if v is not None}
    return distintos.pop() if len(distintos) == 1 else None


@dataclass(frozen=True)
class Atas:
    """As atas do dossiê: hash → CNPJs de quem emitiu (vazio: a empresa não é conhecida)."""

    emissores: Mapping[str, frozenset[str]]

    @classmethod
    def ler(cls, linhas: Iterable[Mapping[str, Any]]) -> Atas:
        return cls({x["hash"]: frozenset(c for c in x["cnpjs"] if c) for x in linhas})

    def da_empresa(self, cnpj: str | None) -> set[str]:
        """As atas emitidas pela empresa que pagou."""
        return {h for h, e in self.emissores.items() if cnpj is not None and cnpj in e}

    def sem_empresa(self, cnpj: str | None) -> set[str]:
        """As atas que podem ser da empresa que pagou, sem como conferir: falta o CNPJ do fato
        (qualquer ata) ou o da ata."""
        return {h for h, e in self.emissores.items() if cnpj is None or not e}

    def possiveis(self, cnpj: str | None) -> set[str]:
        """As da empresa e as que não dá para conferir."""
        return self.da_empresa(cnpj) | self.sem_empresa(cnpj)


__all__ = ["ATA", "ATAS_DO_DOSSIE", "CNPJS_DO_FATO", "Atas", "ano_do_fato", "um_so"]
