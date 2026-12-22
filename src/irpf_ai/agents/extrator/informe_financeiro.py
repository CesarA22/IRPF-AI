"""Informe de rendimentos financeiros (banco ou corretora), no modelo de quadros mais comum.

Quadros: 1 Saldos em 31/12 (cabeçalho com as duas datas, uma linha por produto com os dois
saldos e a linha ``Total`` com os dois totais), 2 Rendimentos isentos e não tributáveis,
3 Rendimentos sujeitos à tributação exclusiva/definitiva (rendimento líquido e IRRF).

Na dúvida, revisão:
- as colunas do quadro 1 são mapeadas pelas datas do cabeçalho (31/12 do ano anterior e do
  ano-calendário, em qualquer ordem); sem cabeçalho, ou com outro ano, revisão;
- o total impresso das duas colunas é obrigatório e confere a soma dos produtos em
  ``validar``, que também roda na proposta do fallback; produto repetido é colisão;
- a chave do produto não tem dígito nem dado bancário: "CDB Ag 0001 CC 56789-0" vira
  ``saldo:cdb:<coluna>``. Os motivos de saldos usam o rótulo fixo "saldos";
- nos quadros 2 e 3, o campo é o total impresso, com a menor confiança entre ele e as
  parcelas, ou, sem total, a única parcela. Várias parcelas sem total vão para revisão;
- linha com cara de valor e sem valor legível vai para revisão (o IRRF, com motivo próprio).
Número de conta não é extraído (não serve ao IRPF e é dado pessoal).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from irpf_ai.agents.extrator.leitura import (
    CNPJ,
    PARECE_VALOR,
    TOKEN_CPF,
    Linha,
    ValorAmbiguoError,
    ValorIlegivelError,
    campo,
    chave,
    digitos,
    valores_no_fim,
)
from irpf_ai.agents.extrator.modelos import (
    Ano,
    Campo,
    Cnpj,
    Dinheiro,
    Extracao,
    Pseudonimo,
    Texto,
)

TIPO = "TD-INFORME-FINANCEIRO"
TITULO = re.compile(r"INFORME DE RENDIMENTOS FINANCEIROS")

_QUADRO = re.compile(r"^([1-3])\s*[.\-)]?\s*-?\s*(SALDOS|RENDIMENTOS ISENTOS|RENDIMENTOS SUJEITOS)")
# Quadro que não é lido ("4 - INFORMAÇÕES COMPLEMENTARES"): um dígito de 4 a 9 sem zero à
# esquerda, título e nenhum valor. Item numerado ("02. Imposto ... 750,00") não é cabeçalho.
_OUTRO_QUADRO = re.compile(r"^[4-9](?!\d)\s*[.)-]?\s*-?\s*[A-Z]{3}")
_NUMERACAO = re.compile(r"^\d{1,2}(?:\s*[.)-]\s*|\s+)(?=\D)")  # "01. ", "02) ", "3 - "
_ANO = re.compile(r"ANO[- ]CALENDARIO(?: DE)?:?\s*(\d{4})")
_INSTITUICAO = re.compile(rf"INSTITUI[CÇ][AÃ]O:?\s*(.+?)\s+CNPJ:?\s*({CNPJ})", re.IGNORECASE)
_DATA_COLUNA = re.compile(r"31/12/(\d{4})")
_IRRF = re.compile(r"IMPOSTO (?:DE|SOBRE A) RENDA RETIDO|\bIRRF\b")
_DINAMICO = re.compile(r"^(?:saldo:[a-z]+(?:_[a-z]+)*|saldo_total):(?:anterior|atual)$")
# Palavras de dado bancário que não fazem parte do nome do produto (agência, conta, número).
_DADO_BANCARIO = frozenset({"AG", "AGENCIA", "C", "CC", "N", "NO", "NR", "NUM", "NUMERO", "DV"})
_RENDIMENTOS = {"2": "rendimentos_isentos", "3": "rendimentos_exclusivos"}
SALDOS = "saldos"  # rótulo fixo dos campos dinâmicos nos motivos

IDENTIFICACAO = ("ano_calendario", "fonte_cnpj", "beneficiario")
FIXOS_NUMERICOS = ("rendimentos_isentos", "rendimentos_exclusivos", "irrf")


class Esquema(BaseModel):
    """Fixos no schema estrito; os saldos por produto (``saldo:<produto>:<coluna>``) são
    conferidos em ``validar`` (o nome depende do produto)."""

    model_config = ConfigDict(strict=True, extra="allow")

    ano_calendario: Ano
    fonte_cnpj: Cnpj
    fonte_nome: Texto | None = None
    beneficiario: Pseudonimo
    rendimentos_isentos: Dinheiro | None = None
    rendimentos_exclusivos: Dinheiro | None = None
    irrf: Dinheiro | None = None


def chave_produto(nome: str) -> str:
    """Só as palavras do produto, sem acento, em minúsculas, sem dígito nem dado bancário:
    "Poupança" → "poupanca"; "CDB Ag 0001 CC 56789-0" → "cdb". Vazia se nada sobrar."""
    palavras = re.findall(r"[A-Z]+", chave(nome))
    return "_".join(p.lower() for p in palavras if p not in _DADO_BANCARIO)


def publico(nome: str) -> str | None:
    """Rótulo fixo dos campos dinâmicos nos motivos (a chave nunca vai para o motivo)."""
    return SALDOS if nome.startswith("saldo") else None


@dataclass
class _Leitor:
    ext: Extracao
    quadro: str | None = None
    colunas: tuple[str, str] | None = None
    colunas_invalidas: bool = False
    produtos: set[str] = field(default_factory=set)
    total_visto: bool = False
    parcelas: dict[str, list[tuple[Decimal, Linha]]] = field(
        default_factory=lambda: {"2": [], "3": []}
    )
    totais: dict[str, list[tuple[Decimal, Linha]]] = field(
        default_factory=lambda: {"2": [], "3": []}
    )

    def ler(self, linha: Linha) -> None:
        if m := _QUADRO.match(linha.chave):
            self.quadro = m.group(1)
        elif (
            _OUTRO_QUADRO.match(linha.chave)
            and not _IRRF.search(linha.chave)
            and not PARECE_VALOR.search(linha.texto)
        ):
            self.quadro = None
        elif self.quadro is None:
            self.identificacao(linha)
        elif self.quadro == "1":
            self.saldo(linha)
        else:
            self.rendimento(linha)

    def identificacao(self, linha: Linha) -> None:
        if m := _ANO.search(linha.chave):
            self.ext.registrar("ano_calendario", campo(int(m.group(1)), linha))
        if m := _INSTITUICAO.search(linha.texto):
            self.ext.registrar("fonte_nome", campo(m.group(1).strip(), linha))
            self.ext.registrar("fonte_cnpj", campo(digitos(m.group(2)), linha))
        if "CPF" in linha.chave and (m := TOKEN_CPF.search(linha.texto)):
            self.ext.registrar("beneficiario", campo(m.group(1), linha))

    def cabecalho(self, anos: tuple[int, int]) -> None:
        ano = self.ext.valor("ano_calendario")
        ordens = {} if not isinstance(ano, int) else {
            (ano - 1, ano): ("anterior", "atual"), (ano, ano - 1): ("atual", "anterior"),
        }  # fmt: skip
        ordem = ordens.get(anos)
        if ordem is None or self.colunas not in (None, ordem):
            self.ext.revisar("saldos: colunas fora do ano-calendário")
            self.colunas_invalidas = True
        else:
            self.colunas = ordem

    def saldo(self, linha: Linha) -> None:
        anos = _DATA_COLUNA.findall(linha.texto)
        try:
            if len(anos) == 2 and valores_no_fim(linha.texto, 1) is None:
                self.cabecalho((int(anos[0]), int(anos[1])))
                return
            lido = valores_no_fim(linha.texto, 2)
            uma_coluna = lido is None and valores_no_fim(linha.texto, 1) is not None
        except ValorAmbiguoError:
            self.ext.revisar("valor com separador de milhar ambíguo")
            return
        except ValorIlegivelError:
            self.ext.revisar(f"{SALDOS}: valor ilegível")
            return
        if uma_coluna:
            self.ext.revisar("saldos: linha com uma coluna")
        if lido is None or self.colunas_invalidas:
            return
        if self.colunas is None:
            self.ext.revisar("saldos: cabeçalho das colunas ausente")
            return
        rotulo, valores = lido
        rotulo = _NUMERACAO.sub("", rotulo)
        if chave(rotulo).startswith("TOTAL"):
            self.total_visto = True
            nomes = [f"saldo_total:{c}" for c in self.colunas]
        else:
            if self.total_visto:
                self.ext.revisar("saldos: linha depois do total")
            produto = chave_produto(rotulo)
            if not produto or produto in self.produtos:
                self.ext.revisar(
                    "saldos: produto repetido" if produto else "saldos: rótulo de produto ilegível"
                )
                return
            self.produtos.add(produto)
            nomes = [f"saldo:{produto}:{c}" for c in self.colunas]
        for nome, valor in zip(nomes, valores, strict=True):
            self.ext.registrar(nome, campo(valor, linha), SALDOS)

    def rendimento(self, linha: Linha) -> None:
        quadro = self.quadro or ""
        irrf = quadro == "3" and _IRRF.search(linha.chave) is not None
        try:
            lido = valores_no_fim(linha.texto, 1)
        except ValorAmbiguoError:
            self.ext.revisar("valor com separador de milhar ambíguo")
            return
        except ValorIlegivelError:
            self.ext.revisar(
                "irrf: valor ilegível" if irrf else f"{_RENDIMENTOS[quadro]}: valor ilegível"
            )
            return
        if lido is None:
            if irrf:
                self.ext.revisar("irrf: valor ilegível")
            elif PARECE_VALOR.search(linha.texto):
                self.ext.revisar(f"{_RENDIMENTOS[quadro]}: linha com valor ilegível")
            return
        rotulo, (valor,) = lido
        rotulo = _NUMERACAO.sub("", rotulo)
        if irrf:
            self.ext.registrar("irrf", campo(valor, linha))
        elif chave(rotulo).startswith("TOTAL"):
            self.totais[quadro].append((valor, linha))
        else:
            self.parcelas[quadro].append((valor, linha))

    def fechar(self) -> None:
        """Quadros 2 e 3: o total impresso (conferido com as parcelas) ou a única parcela."""
        for quadro, nome in _RENDIMENTOS.items():
            partes, totais = self.parcelas[quadro], self.totais[quadro]
            if len({v for v, _ in totais}) > 1:
                self.ext.revisar(f"{nome}: totais impressos diferentes")
            elif totais:
                valor, linha = totais[0]
                if partes and sum((v for v, _ in partes), Decimal(0)) != valor:
                    self.ext.revisar(f"{nome}: soma difere do total impresso")
                confianca = min(lin.confianca for _, lin in [*totais, *partes])
                self.ext.registrar(nome, Campo(valor, linha.pagina, linha.texto, confianca))
            elif len(partes) == 1:
                self.ext.registrar(nome, campo(*partes[0]))
            elif partes:
                self.ext.revisar(f"{nome}: soma de várias linhas sem total impresso")


def extrair(ls: list[Linha], ext: Extracao) -> None:
    leitor = _Leitor(ext)
    for linha in ls:
        leitor.ler(linha)
    leitor.fechar()


def validar(ext: Extracao, ano_esperado: int | None) -> None:
    """Saldos por produto (fora do schema fixo), totais e coerência; o schema já conferiu o
    resto. Vale para o parser e para a proposta do fallback."""
    for nome in [n for n in ext.campos if n.startswith("saldo")]:
        valor = ext.campos[nome].valor
        if not _DINAMICO.match(nome) or not isinstance(valor, Decimal):
            ext.campos.pop(nome)
            ext.revisar(f"{SALDOS}: tipo ou formato inválido")
        elif valor < 0:
            ext.revisar(f"{SALDOS}: valor negativo")
    for nome in sorted(set(ext.campos) - set(Esquema.model_fields)):
        if not nome.startswith("saldo"):
            ext.campos.pop(nome)
            ext.revisar("campo extra fora do schema do tipo")
    produtos = sorted({n.split(":")[1] for n in ext.campos if n.startswith("saldo:")})
    if not produtos:
        ext.revisar("nenhum saldo em 31/12 encontrado")
    for coluna in ("anterior", "atual"):
        total = ext.valor(f"saldo_total:{coluna}")
        parcelas = [ext.valor(f"saldo:{p}:{coluna}") for p in produtos]
        valores = [v for v in parcelas if isinstance(v, Decimal)]
        if not isinstance(total, Decimal):
            ext.revisar(f"{SALDOS}: total impresso ausente")
        elif len(valores) != len(parcelas):
            ext.revisar(f"{SALDOS}: produto sem as duas colunas")
        elif sum(valores, Decimal(0)) != total:
            ext.revisar(f"{SALDOS}: soma dos produtos difere do total impresso")
    ano = ext.valor("ano_calendario")
    if isinstance(ano, int) and ano_esperado is not None and ano != ano_esperado:
        ext.revisar("ano-calendário do documento diferente do informado na ingestão")
