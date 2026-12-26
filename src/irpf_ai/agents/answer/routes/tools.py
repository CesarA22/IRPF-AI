"""Rota (c): ferramentas determinísticas (ADR 0002, seção 5).

Uma ferramenta tem nome, descrição (para o roteador), parâmetros Pydantic e Cypher escrito por
nós. O roteador escolhe a ferramenta e os parâmetros; o código executa e **renderiza os fatos**:
frases e tabelas preenchidas com o resultado da consulta, que entram na resposta como
afirmações prontas (`origem = codigo`), sem passar pelo LLM. Números, datas e códigos dessas
frases saem do resultado e são formatados aqui; o LLM só escreve a explicação em volta.

Ferramentas marcadas `gera_apontamento` filtram `status = 'aprovado'` no Cypher, antes de
agregar: só elas fundamentam pendência.
"""

import unicodedata
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from irpf_ai.agents.answer.context import Consulta, Consultas
from irpf_ai.agents.contract import Natureza

Unidade = Literal[
    "BRL", "moeda_ext", "quantidade", "percentual", "data", "ano", "codigo", "texto"
]  # fmt: skip


class _Modelo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ValorCitado(_Modelo):
    """Valor de uma frase e de onde ele sai (ADR 0002, seção 6). A camada 1 confere."""

    valor: str  # como aparece no texto
    ref: str  # Consulta:<n>
    linha: int | None  # linha do resultado
    campo: str  # coluna de origem
    unidade: Unidade
    entidade: str  # ref da entidade descrita pela linha


class Fato(_Modelo):
    """Afirmação renderizada pelo código (s = 1,0 no score). Sempre cita a consulta."""

    texto: str = Field(min_length=1)
    citacoes: list[str] = Field(min_length=1)
    valores: list[ValorCitado] = Field(default_factory=list)
    sinalizacoes: list[str] = Field(default_factory=list)  # ex.: proposto
    # Componentes da confiança (ADR 0002, seção 6). O que sai de consulta nossa vale 1,0; na rota
    # vetorial, a escolha do texto é do modelo (s) e da busca (f).
    s: float = Field(default=1.0, ge=0, le=1)
    f: float = Field(default=1.0, ge=0, le=1)
    natureza: Natureza | None = None  # None: deduzida das citações
    # False: só o código diz (o ano-calendário da resposta, #291), e o modelo nem lê o fato.
    explicavel: bool = True


class Tabela(_Modelo):
    titulo: str
    colunas: list[str]
    linhas: list[list[str]] = Field(default_factory=list)
    citacoes_por_linha: list[list[str]] = Field(default_factory=list)


class DossieLido(_Modelo):
    id: str
    ano: int | None  # o ano-calendário dele; None: o nó não o traz


class OutroAno(_Modelo):
    """O ano em que há resposta, quando no pedido não há. Quem chama decide se o usa (`ano.py`)."""

    ano: int
    qual: str  # "o primeiro em que ela vale"
    porque: Fato  # por que no pedido não há


class ResultadoFerramenta(_Modelo):
    ferramenta: str
    gera_apontamento: bool
    consultas: list[Consulta]
    fatos: list[Fato] = Field(default_factory=list)
    tabelas: list[Tabela] = Field(default_factory=list)
    # Por que não há fatos (ex.: termo sem tipo correspondente). O agente se abstém com isso.
    vazio_motivo: str | None = None
    dossie: DossieLido | None = None  # o dossiê de que a resposta trata
    outro_ano: OutroAno | None = None

    @property
    def abre_com_aviso(self) -> bool:
        """O primeiro fato é um aviso do código. O resumo do modelo, que fica acima dos fatos, sairia
        antes dele."""
        return bool(self.fatos) and not self.fatos[0].explicavel

    @property
    def vazio(self) -> bool:
        return not self.fatos


class ParametroInvalidoError(ValueError):
    """Parâmetros que não validam. A mensagem é segura para o usuário (sem PII)."""


class Ferramenta[P: BaseModel](ABC):
    nome: str
    descricao: str
    parametros: type[P]
    gera_apontamento: bool = False
    # Como ela usa o ano-calendário (`agents/answer/ano.py`): recebe-o no parâmetro `ano` e filtra
    # por ele, ou usa o do dossiê que leu. None: não usa.
    ano: Literal["filtro", "dossie"] | None = None

    async def rodar(self, consultas: Consultas, bruto: Mapping[str, Any]) -> ResultadoFerramenta:
        try:
            params = self.parametros.model_validate(bruto)
        except ValidationError as exc:
            # Só nomes de campo conhecidos vão para a mensagem (que é pública): a chave de um
            # campo extra vem da entrada e pode carregar qualquer coisa.
            conhecidos = self.parametros.model_fields
            nomes = {
                str(e["loc"][0]) if e["loc"] and e["loc"][0] in conhecidos else "campo extra"
                for e in exc.errors()
            }
            msg = f"parâmetros inválidos para {self.nome}: {', '.join(sorted(nomes))}"
            raise ParametroInvalidoError(msg) from exc
        return await self.executar(consultas, params)

    @abstractmethod
    async def executar(self, consultas: Consultas, params: P) -> ResultadoFerramenta: ...

    def resultado(
        self,
        consultas: Sequence[Consulta],
        fatos: Sequence[Fato] = (),
        tabelas: Sequence[Tabela] = (),
        vazio_motivo: str | None = None,
        dossie: DossieLido | None = None,
        outro_ano: OutroAno | None = None,
    ) -> ResultadoFerramenta:
        return ResultadoFerramenta(
            ferramenta=self.nome,
            gera_apontamento=self.gera_apontamento,
            consultas=list(consultas),
            fatos=list(fatos),
            tabelas=list(tabelas),
            vazio_motivo=None if fatos else (vazio_motivo or "a consulta não encontrou registros"),
            dossie=dossie,
            outro_ano=outro_ano,
        )


# ---------------------------------------------------------------------- formatação pt-BR


def fmt_int(valor: int) -> str:
    return f"{valor:,}".replace(",", ".")


def para_decimal(valor: object) -> Decimal:
    """FLOAT do grafo para Decimal exato de 2 casas (ADR 0001, seção 4)."""
    if isinstance(valor, Decimal):
        bruto = valor
    elif isinstance(valor, int | float | str):
        bruto = Decimal(str(valor))
    else:
        msg = f"valor não numérico: {type(valor).__name__}"
        raise TypeError(msg)
    return bruto.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)


def fmt_brl(valor: Decimal) -> str:
    """`R$ 1.234.567,89`."""
    inteiro, _, centavos = f"{valor:,.2f}".partition(".")
    return f"R$ {inteiro.replace(',', '.')},{centavos}"


def fmt_decimal(valor: Decimal, casas: int = 2) -> str:
    inteiro, _, frac = f"{valor:,.{casas}f}".partition(".")
    return f"{inteiro.replace(',', '.')},{frac}" if casas else inteiro.replace(",", ".")


def lista_pt(itens: Sequence[str], conjuncao: str = "e") -> str:
    """`a`, `a e b`, `a, b e c`."""
    if len(itens) <= 1:
        return "".join(itens)
    return f"{', '.join(itens[:-1])} {conjuncao} {itens[-1]}"


def plural(n: int, singular: str, plural_: str) -> str:
    return f"{fmt_int(n)} {singular if n == 1 else plural_}"


# ---------------------------------------------------------------------- termos


_STOP = frozenset({"a", "o", "as", "os", "de", "da", "do", "das", "dos", "e", "ou", "em", "no",
                   "na", "nos", "nas", "para", "por", "com", "um", "uma", "tipo", "item"})  # fmt: skip


def normalizar(texto: str) -> str:
    """Minúsculas, sem acento, só letras, dígitos e espaço."""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    limpo = "".join(c if c.isalnum() else " " for c in sem_acento.lower())
    return " ".join(limpo.split())


def _singular(palavra: str) -> str:
    for fim, troca in (("oes", "ao"), ("aes", "ao"), ("eis", "el"), ("ais", "al"), ("ns", "m")):
        if palavra.endswith(fim) and len(palavra) > len(fim) + 1:
            return palavra[: -len(fim)] + troca
    if palavra.endswith("s") and len(palavra) > 3 and not palavra.endswith("ss"):
        return palavra[:-1]
    return palavra


def tokens(texto: str) -> list[str]:
    return [_singular(t) for t in normalizar(texto).split() if t not in _STOP]


def casa_termo(termo: str, *alvos: str) -> bool:
    """Todo token do termo é prefixo de algum token dos alvos (código ou nome).

    `"imóveis"` casa `Imóvel`; `"participações societárias"` casa `Participação societária`;
    `"TI-IMOVEL"` casa o código. Comparação em código, sem LLM.
    """
    procurados = tokens(termo)
    if not procurados:
        return False
    disponiveis = [t for alvo in alvos for t in tokens(alvo)]
    return all(any(d.startswith(p) for d in disponiveis) for p in procurados)
