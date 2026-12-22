"""Documentos SINTÉTICOS para o Classificador (#92): texto por página já pseudonimizado.

Cada cenário de ``cenarios.yaml`` gera três variantes:
- ``limpo``: o primeiro título, como está;
- ``caixa``: o último título, todo o texto em minúsculas e sem acento;
- ``capa``: uma página de capa e, na segunda página, uma linha de endereço antes do título,
  que vem quebrado em duas linhas.

Placeholders dos cenários: ``{token}`` é o titular do dossiê; ``{dependente}``, um dependente
(os dois são os ``membros``); ``{outro}``, uma pessoa física de fora do dossiê; ``{cnpj}``, um
CNPJ sintético válido. O pseudônimo é um ``<cpf:HEX64>`` inventado a partir da semente: nenhum
CPF, nem mesmo sintético, aparece no texto.
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from irpf_ai.agents.classificador.modelos import DocumentoParaClassificar, Valor
from irpf_ai.pipelines.sinteticos import cnpj_sintetico

CENARIOS = Path(__file__).with_name("cenarios.yaml")
# Lote 2: escrito à parte, sem acesso às regras (desenvolvimento; pode ser olhado caso a caso).
CENARIOS_LOTE2 = Path(__file__).with_name("cenarios_lote2.yaml")
VARIANTES = ("limpo", "caixa", "capa")
EMPRESAS = ("Lúmen Tecnologia Ltda. (sintética)", "Vértice Serviços Ltda. (sintética)",
            "Beta Participações Ltda. (sintética)", "Ômega Comércio Ltda. (sintética)")  # fmt: skip


@dataclass(frozen=True)
class Cenario:
    id: str
    tipo: str
    secoes: tuple[int, ...]
    titulos: tuple[str, ...]
    corpo: tuple[str, ...]
    limite: str | None = None
    extracao_status: str | None = None
    campos: tuple[tuple[str, Valor], ...] = ()


@dataclass(frozen=True)
class Caso:
    id: str
    cenario: Cenario
    variante: str
    doc: DocumentoParaClassificar


def _valor(v: Any) -> Valor:
    if isinstance(v, bool):
        raise ValueError("booleano não é valor de campo")
    if isinstance(v, float):
        return Decimal(str(v))
    if isinstance(v, int | str | date):
        return v
    raise ValueError(f"valor de campo não suportado: {type(v).__name__}")


def carregar(caminho: Path = CENARIOS) -> list[Cenario]:
    dados = yaml.safe_load(caminho.read_text(encoding="utf-8"))
    cenarios: list[Cenario] = []
    for c in dados["cenarios"]:
        extracao = c.get("extracao") or {}
        cenarios.append(
            Cenario(
                id=c["id"],
                tipo=c["tipo"],
                secoes=tuple(sorted(c["secoes"])),
                titulos=tuple(c["titulos"]),
                corpo=tuple(c["corpo"]),
                limite=c.get("limite"),
                extracao_status=extracao.get("status"),
                campos=tuple((k, _valor(v)) for k, v in (extracao.get("campos") or {}).items()),
            )
        )
    ids = [c.id for c in cenarios]
    if len(ids) != len(set(ids)):
        raise ValueError("cenário com id repetido")
    return cenarios


def _campo(v: Valor, ano: int) -> Valor:
    """Placeholders de ano também valem nos campos de texto; data ISO vira ``date``."""
    if not isinstance(v, str):
        return v
    texto = v.replace("{ano_seguinte}", str(ano + 1)).replace("{ano}", str(ano))
    try:
        return date.fromisoformat(texto) if len(texto) == 10 and texto[4] == "-" else texto
    except ValueError:
        return texto


def _sem_acento(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()


def _linhas_do_titulo(titulo: str) -> list[str]:
    return [t.strip() for t in titulo.split("|") if t.strip()]


def _quebrado(titulo: str) -> list[str]:
    palavras = " ".join(_linhas_do_titulo(titulo)).split()
    meio = max(1, len(palavras) // 2)
    return [" ".join(palavras[:meio]), " ".join(palavras[meio:])]


def _documento(
    c: Cenario, variante: str, n: int, semente: int, ano: int
) -> DocumentoParaClassificar:
    def pseudonimo(papel: str) -> str:
        return hashlib.sha256(f"{semente}:{c.id}:{papel}".encode()).hexdigest()

    titular, dependente, outro = (
        pseudonimo("titular"),
        pseudonimo("dependente"),
        pseudonimo("outro"),
    )
    cnpj = cnpj_sintetico(f"{semente}:{c.id}")
    empresa = EMPRESAS[n % len(EMPRESAS)]

    def preencher(linha: str) -> str:
        return linha.format(
            token=f"<cpf:{titular}>",
            dependente=f"<cpf:{dependente}>",
            outro=f"<cpf:{outro}>",
            cnpj=f"{cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}",
            empresa=empresa,
            ano=ano,
            ano_seguinte=ano + 1,
        )

    corpo = [preencher(linha) for linha in c.corpo]
    if variante == "limpo":
        paginas = ["\n".join([*map(preencher, _linhas_do_titulo(c.titulos[0])), *corpo])]
    elif variante == "caixa":
        linhas = [*map(preencher, _linhas_do_titulo(c.titulos[-1])), *corpo]
        paginas = ["\n".join(_sem_acento(linha).lower() for linha in linhas)]
    else:
        capa = [empresa, "Documento gerado eletronicamente", "Página 1 de 2"]
        titulo = [*map(preencher, _quebrado(c.titulos[0]))]
        segunda = ["Endereço: Rua Sintética, 100 - São Paulo/SP", *titulo, *corpo]
        paginas = ["\n".join(capa), "\n".join(segunda)]
    status = c.extracao_status
    return DocumentoParaClassificar(
        id=f"sint-{c.id}-{variante}",
        paginas=tuple(paginas),
        tipo_extraido=c.tipo if status else None,
        extracao_status="ok" if status == "ok" else ("revisao" if status else None),
        campos={k: _campo(v, ano) for k, v in c.campos},
        membros=frozenset({titular, dependente}),
    )


def gerar(cenarios: list[Cenario], *, semente: int = 7, ano: int = 2025) -> list[Caso]:
    casos: list[Caso] = []
    for n, c in enumerate(cenarios):
        for variante in VARIANTES:
            doc = _documento(c, variante, n, semente, ano)
            casos.append(Caso(f"{c.id}/{variante}", c, variante, doc))
    return casos
