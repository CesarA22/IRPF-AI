"""Ferramentas sobre os contribuintes (Grafo 2): tipos de item em uso e complexidade.

Núcleo da demo de 28/12 (#19): "quais tipos de ativo existem e quais contribuintes os usam?" e
"quais são os N contribuintes mais complexos pelo critério X?".
"""

from decimal import Decimal
from typing import Literal

from pydantic import Field, JsonValue

from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes.ferramentas.comum import (
    MAX_NOMES,
    MAX_REFS,
    PROPOSTO,
    REFS_TRUNCADAS,
    Params,
    inteiro,
    nomes,
    sinal,
    status_efetivo,
    strs,
    txt,
    valor_citado,
)
from irpf_ai.agents.answer.routes.tools import (
    Fato,
    Ferramenta,
    ParametroInvalidoError,
    ResultadoFerramenta,
    Tabela,
    fmt_brl,
    fmt_int,
    plural,
)
from irpf_ai.checks import complexidade
from irpf_ai.checks.escopo import DOSSIE_EM_ANALISE, ITEM_DO_DOSSIE

# ---------------------------------------------------------------------- tipos de ativo


class ParamsTipos(Params):
    natureza: Literal["ativo", "passivo"] | None = None


CYPHER_TIPOS = f"""
MATCH (ti:TipoItem:Normativo)
WHERE coalesce(ti.status, 'proposto') <> 'rejeitado'
  AND ($natureza IS NULL OR ti.natureza = $natureza)
RETURN ti.codigo AS tipo_codigo, ti.nome AS tipo, ti.natureza AS natureza,
  coalesce(ti.status, 'proposto') AS status,
  COLLECT {{
    MATCH (d:Dossie:Contribuinte)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)
          -[:POSSUI]->(i:ItemPatrimonial {{tipo_codigo: ti.codigo}})
    WHERE {DOSSIE_EM_ANALISE} AND {ITEM_DO_DOSSIE}
    RETURN DISTINCT [d.id, i.id]
  }} AS usos
ORDER BY tipo_codigo
"""


class TiposDeAtivo(Ferramenta[ParamsTipos]):
    nome = "tipos_de_ativo_e_contribuintes"
    descricao = (
        "Lista os tipos de item patrimonial da ontologia (ativos e/ou passivos) e quantos e "
        "quais contribuintes (dossiês) usam cada um. Use para 'quais tipos de ativo existem "
        "e quem os usa'."
    )
    parametros = ParamsTipos

    async def executar(self, consultas: Consultas, params: ParamsTipos) -> ResultadoFerramenta:
        brutas, ms = await consultas.ler(CYPHER_TIPOS, params.model_dump())
        linhas: list[dict[str, JsonValue]] = []
        for b in brutas:
            usos = [u for u in (b["usos"] if isinstance(b["usos"], list) else []) if u]
            pares = [(txt(u[0]), txt(u[1])) for u in usos if isinstance(u, list) and len(u) == 2]
            dossies = sorted({d for d, _ in pares})
            itens = sorted({i for _, i in pares})
            linhas.append(
                {
                    "tipo_codigo": b["tipo_codigo"],
                    "tipo": b["tipo"],
                    "natureza": b["natureza"],
                    "status": b["status"],
                    "n_itens": len(itens),
                    "n_contribuintes": len(dossies),
                    "contribuintes": list(dossies),
                    "itens": list(itens[:MAX_REFS]),
                    # Contagens acima são exatas; só as refs de nós são cortadas no limite.
                    "refs_truncadas": len(itens) > MAX_REFS or len(dossies) > MAX_REFS,
                }
            )
        linhas.sort(key=lambda r: (-inteiro(r["n_contribuintes"]), -inteiro(r["n_itens"]),
                                   txt(r["tipo_codigo"])))  # fmt: skip
        refs = [
            [f"TipoItem:{r['tipo_codigo']}"]
            + [f"Dossie:{d}" for d in strs(r["contribuintes"])[:MAX_REFS]]
            + [f"ItemPatrimonial:{i}" for i in strs(r["itens"])]
            for r in linhas
        ]
        consulta = consultas.registrar(
            rota="ferramenta",
            ferramenta=self.nome,
            cypher=CYPHER_TIPOS,
            params=params.model_dump(),
            linhas=linhas,
            refs_por_linha=refs,
            latency_ms=ms,
            derivacao="itens e dossiês distintos contados em código a partir de `usos`",
            truncado=any(r["refs_truncadas"] for r in linhas),
        )
        if not linhas:
            return self.resultado([consulta], vazio_motivo="não há tipos de item na ontologia")

        c = consulta.ref
        rotulo = {"ativo": "tipos de ativo", "passivo": "tipos de passivo"}.get(
            params.natureza or "", "tipos de item patrimonial"
        )
        em_uso = sum(1 for r in linhas if inteiro(r["n_contribuintes"]) > 0)
        propostos = sum(1 for r in linhas if sinal(r["status"]))
        ressalva = (
            f" ({plural(propostos, 'proposto, ainda não aprovado', 'propostos, ainda não aprovados')})"
            if propostos
            else ""
        )
        valores = [
            valor_citado(c, None, "contagem(linhas)", fmt_int(len(linhas)), "quantidade", c),
            valor_citado(c, None, "contagem(n_contribuintes > 0)", fmt_int(em_uso),
                         "quantidade", c),
        ]  # fmt: skip
        if propostos:
            valores.append(valor_citado(c, None, "contagem(status = proposto)",
                                        fmt_int(propostos), "quantidade", c))  # fmt: skip
        fatos = [
            Fato(
                texto=f"A ontologia tem {fmt_int(len(linhas))} {rotulo}{ressalva}; "
                f"{fmt_int(em_uso)} aparecem em ao menos um dossiê.",
                citacoes=[c],
                valores=valores,
                # A contagem agregada inclui tipos propostos: sinalizada como eles.
                sinalizacoes=[PROPOSTO] if propostos else [],
            )
        ]
        tabela = Tabela(
            titulo=rotulo.capitalize() + " e contribuintes que os usam",
            colunas=["Tipo", "Código", "Natureza", "Status", "Itens", "Dossiês", "Quais"],
        )
        for n, (r, refs_linha) in enumerate(zip(linhas, refs, strict=True)):
            codigo, nome = txt(r["tipo_codigo"]), txt(r["tipo"])
            dossies = strs(r["contribuintes"])
            entidade = f"TipoItem:{codigo}"
            valores = [valor_citado(c, n, "tipo_codigo", codigo, "codigo", entidade)]
            if dossies:
                n_itens, n_dossies = inteiro(r["n_itens"]), len(dossies)
                texto = (
                    f"“{nome}” ({codigo}): {plural(n_itens, 'item', 'itens')} em "
                    f"{plural(n_dossies, 'dossiê', 'dossiês')}: {nomes(dossies)}."
                )
                valores += [
                    valor_citado(c, n, "n_itens", fmt_int(n_itens), "quantidade", entidade),
                    valor_citado(
                        c, n, "n_contribuintes", fmt_int(n_dossies), "quantidade", entidade
                    ),
                ]
                valores += [
                    valor_citado(c, n, "contribuintes", d, "codigo", f"Dossie:{d}")
                    for d in dossies[:MAX_NOMES]
                ]
            else:
                texto = f"“{nome}” ({codigo}): nenhum dossiê usa este tipo."
            citacoes = [c, entidade] + [f"Dossie:{d}" for d in dossies[:MAX_NOMES]]
            sinais = sinal(r["status"]) + ([REFS_TRUNCADAS] if r["refs_truncadas"] else [])
            fatos.append(Fato(texto=texto, citacoes=citacoes, valores=valores, sinalizacoes=sinais))
            tabela.linhas.append(
                [nome, codigo, txt(r["natureza"]), status_efetivo(r["status"]),
                 fmt_int(inteiro(r["n_itens"])), fmt_int(len(dossies)), nomes(dossies) or "—"]
            )  # fmt: skip
            tabela.citacoes_por_linha.append([c, *refs_linha[: 1 + MAX_NOMES]])
        return self.resultado([consulta], fatos, [tabela])


# ---------------------------------------------------------------------- ranking de complexidade

SCORE = "score"


class ParamsRanking(Params):
    criterio: str = Field(default=SCORE, min_length=1, max_length=60)
    n: int = Field(default=5, ge=1, le=50)


class RankingComplexidade(Ferramenta[ParamsRanking]):
    nome = "ranking_complexidade"
    descricao = (
        "Ranking dos contribuintes (dossiês) mais complexos, por um critério (ativos e "
        "passivos, ativos, passivos, diversidade de tipos, naturezas de fatos fiscais, "
        "jurisdições, itens no exterior, volume patrimonial, operações entre familiares) ou "
        "pelo score ponderado de todos ('score'). Parâmetros: criterio, n (top N)."
    )
    parametros = ParamsRanking

    def __init__(self, config: complexidade.ConfigComplexidade | None = None) -> None:
        self._config = config

    @property
    def config(self) -> complexidade.ConfigComplexidade:
        return self._config or complexidade.carregar_config()

    async def executar(self, consultas: Consultas, params: ParamsRanking) -> ResultadoFerramenta:
        config = self.config
        alvo = params.criterio.strip().lower()
        criterio = None if alvo in (SCORE, "ponderado", "composto") else config.criterio(alvo)
        if criterio is None and alvo not in (SCORE, "ponderado", "composto"):
            validos = ", ".join([SCORE, *(c.id for c in config.criterios)])
            msg = f"critério desconhecido; use um destes: {validos}"
            raise ParametroInvalidoError(msg)

        brutas, ms = await consultas.ler(complexidade.CYPHER_DADOS)
        metricas = [complexidade.calcular(b) for b in brutas]
        scores = complexidade.score_ponderado(metricas, config)
        chave = SCORE if criterio is None else criterio.id

        def valor_de(i: int) -> Decimal:
            return scores[i] if criterio is None else Decimal(metricas[i][chave].valor)

        ordem = sorted(range(len(brutas)), key=lambda i: (-valor_de(i), txt(brutas[i]["dossie"])))
        linhas: list[dict[str, JsonValue]] = []
        refs: list[list[str]] = []
        for pos, i in enumerate(ordem, start=1):
            dossie = txt(brutas[i]["dossie"])
            rotulos = strs(brutas[i]["rotulo"])
            linha: dict[str, JsonValue] = {
                "posicao": pos,
                "dossie": dossie,
                "rotulo": rotulos[0] if rotulos else None,
                SCORE: str(scores[i]),
            }
            for nome_m, m in metricas[i].items():
                linha[nome_m] = str(m.valor) if isinstance(m.valor, Decimal) else m.valor
            # Até MAX_REFS refs POR MÉTRICA usada (no score, todas): cortar a união ordenada
            # descartaria métricas inteiras (ex.: os Saldo do volume patrimonial).
            usadas = [metricas[i][chave]] if criterio is not None else list(metricas[i].values())
            contados = list(dict.fromkeys(r for m in usadas for r in m.refs[:MAX_REFS]))
            linha["refs_truncadas"] = any(len(m.refs) > MAX_REFS for m in usadas)
            linhas.append(linha)
            refs.append([f"Dossie:{dossie}", *contados])
        consulta = consultas.registrar(
            rota="ferramenta",
            ferramenta=self.nome,
            cypher=complexidade.CYPHER_DADOS,
            params={},
            filtros={"criterio": chave, "n": params.n},
            derivacao=(
                "métricas e score de irpf_ai.checks.complexidade, critérios versão "
                f"{config.versao}; ordenado por {chave} (desc) e dossiê"
            ),
            linhas=linhas,
            refs_por_linha=refs,
            latency_ms=ms,
            truncado=any(r["refs_truncadas"] for r in linhas),
        )
        if not linhas:
            return self.resultado([consulta], vazio_motivo="não há dossiês carregados no Grafo 2")

        c = consulta.ref
        if criterio is None:
            pesos = [k for k in config.criterios if k.peso > 0]
            # A fórmula de cada termo sai da escala configurada: o texto explica exatamente a
            # conta que `score_ponderado` faz.
            termos = "; ".join(f"{k.nome} (peso {k.peso:g}, {_FORMULA[k.escala]})" for k in pesos)
            definicao = (
                "Critério: score ponderado, a soma de peso vezes o termo normalizado de cada "
                f"critério entre os dossiês, com os critérios da versão {config.versao}: {termos}."
            )
            nome_criterio = "score ponderado"
        else:
            definicao = f"Critério “{criterio.nome}”: {criterio.descricao}"
            nome_criterio = criterio.nome
        fatos = [Fato(texto=definicao, citacoes=[c])]
        colunas = ["Posição", "Dossiê", "Titular"]
        extras = [] if criterio is not None else [k for k in config.criterios if k.peso > 0]
        colunas += [nome_criterio.capitalize(), *(k.nome for k in extras)]
        tabela = Tabela(
            titulo=f"Dossiês mais complexos por {nome_criterio} (top {params.n})", colunas=colunas
        )
        for n, (linha, refs_linha) in enumerate(zip(linhas[: params.n], refs, strict=False)):
            dossie = txt(linha["dossie"])
            entidade = f"Dossie:{dossie}"
            texto_valor = _fmt_metrica(chave, linha[chave])
            # "Com 3 jurisdições": a unidade logo depois do número, como a explicação escreve e
            # como a conferência da grandeza exige (#209).
            if chave in UNIDADES:
                medida = plural(inteiro(linha[chave]), *UNIDADES[chave])
            else:
                medida = f"{nome_criterio.lower()} de {texto_valor}"
            unidade = "BRL" if chave == "volume_patrimonial" else "quantidade"
            rotulo = f" ({linha['rotulo']})" if linha["rotulo"] else ""
            fatos.append(
                Fato(
                    texto=f"{linha['posicao']}º: {dossie}{rotulo}, com {medida}.",
                    citacoes=[c, *refs_linha[: 1 + MAX_NOMES]],
                    valores=[
                        valor_citado(
                            c, n, "posicao", str(linha["posicao"]), "quantidade", entidade
                        ),
                        valor_citado(c, n, "dossie", dossie, "codigo", entidade),
                        valor_citado(c, n, chave, texto_valor, unidade, entidade),
                    ],
                    sinalizacoes=[REFS_TRUNCADAS] if linha["refs_truncadas"] else [],
                )
            )
            tabela.linhas.append(
                [str(linha["posicao"]), dossie, txt(linha["rotulo"]) or "—", texto_valor,
                 *(_fmt_metrica(k.id, linha[k.id]) for k in extras)]
            )  # fmt: skip
            tabela.citacoes_por_linha.append([c, *refs_linha[: 1 + MAX_NOMES]])
        return self.resultado([consulta], fatos, [tabela])


# Unidade de cada métrica de contagem (`METRICAS`), no singular e no plural.
UNIDADES = {
    "n_ativos_passivos": ("ativo ou passivo", "ativos e passivos"),
    "n_ativos": ("ativo", "ativos"),
    "n_passivos": ("passivo", "passivos"),
    "diversidade_tipos": ("tipo de item", "tipos de item"),
    "naturezas_fatos": ("natureza de fato fiscal", "naturezas de fatos fiscais"),
    "jurisdicoes": ("jurisdição", "jurisdições"),
    "n_itens_exterior": ("item no exterior", "itens no exterior"),
    "operacoes_familiares": ("operação entre familiares", "operações entre familiares"),
}

_FORMULA = {
    "linear": "valor dividido pelo maior valor",
    "log": "log10(1 + valor) dividido por log10(1 + maior valor)",
}


def _fmt_metrica(chave: str, valor: JsonValue) -> str:
    if chave == "volume_patrimonial":
        return fmt_brl(Decimal(txt(valor) or "0"))
    if chave == SCORE:
        return txt(valor).replace(".", ",")
    return fmt_int(inteiro(valor))


# ---------------------------------------------------------------------- lista dos dossiês


class ParamsDossies(Params):
    pass


# Os mesmos dossiês do ranking (em análise) e os mesmos itens (os do ano do dossiê), por id.
CYPHER_DOSSIES = f"""
MATCH (d:Dossie:Contribuinte)
WHERE {DOSSIE_EM_ANALISE}
RETURN d.id AS dossie, d.ano_calendario AS ano_calendario,
  COLLECT {{
    MATCH (d)<-[:TITULAR_DE]-(t:PessoaFisica) RETURN t.rotulo ORDER BY t.rotulo LIMIT 1
  }} AS rotulo,
  size(COLLECT {{
    MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
    WHERE {ITEM_DO_DOSSIE}
    RETURN DISTINCT i.id
  }}) AS itens
ORDER BY dossie
"""


class ListarDossies(Ferramenta[ParamsDossies]):
    nome = "listar_dossies"
    descricao = (
        "Os dossiês (contribuintes) em análise no Grafo 2, com o ano-calendário e o número de "
        "itens de cada um. Sem parâmetros."
    )
    parametros = ParamsDossies

    async def executar(self, consultas: Consultas, params: ParamsDossies) -> ResultadoFerramenta:
        linhas, ms = await consultas.ler(CYPHER_DOSSIES)
        refs = [[f"Dossie:{txt(r['dossie'])}"] for r in linhas]
        consulta = consultas.registrar(
            rota="ferramenta", ferramenta=self.nome, cypher=CYPHER_DOSSIES, params={},
            linhas=linhas, refs_por_linha=refs, latency_ms=ms,
        )  # fmt: skip
        if not linhas:
            return self.resultado([consulta], vazio_motivo="não há dossiês carregados no Grafo 2")
        c = consulta.ref
        # Dossiê não tem ciclo de aprovação: nada aqui é sinalizado como proposto.
        total = plural(len(linhas), "dossiê em análise", "dossiês em análise")
        fatos = [
            Fato(texto=f"Há {total}.", citacoes=[c],
                 valores=[valor_citado(c, None, "contagem(linhas)", fmt_int(len(linhas)),
                                       "quantidade", c)])
        ]  # fmt: skip
        tabela = Tabela(titulo="Dossiês em análise", colunas=["Dossiê", "Titular", "Ano", "Itens"])
        for n, (r, refs_linha) in enumerate(zip(linhas, refs, strict=True)):
            dossie, entidade = txt(r["dossie"]), refs_linha[0]
            rotulos, ano, itens = (
                strs(r["rotulo"]),
                inteiro(r["ano_calendario"]),
                inteiro(r["itens"]),
            )
            titular = f" ({rotulos[0]})" if rotulos else ""
            do_ano = f"ano-calendário {ano}, " if ano else ""
            valores = [
                valor_citado(c, n, "dossie", dossie, "codigo", entidade),
                valor_citado(c, n, "itens", fmt_int(itens), "quantidade", entidade),
            ]
            if ano:
                valores.append(valor_citado(c, n, "ano_calendario", str(ano), "ano", entidade))
            fatos.append(
                Fato(texto=f"{dossie}{titular}: {do_ano}{plural(itens, 'item', 'itens')}.",
                     citacoes=[c, entidade], valores=valores)
            )  # fmt: skip
            tabela.linhas.append([dossie, rotulos[0] if rotulos else "—", str(ano or "—"),
                                  fmt_int(itens)])  # fmt: skip
            tabela.citacoes_por_linha.append([c, entidade])
        return self.resultado([consulta], fatos, [tabela])
