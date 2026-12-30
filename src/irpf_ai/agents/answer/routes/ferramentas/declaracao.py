"""Ferramenta da declaração entregue (#353, ADR 0017): o que o dossiê declarou, por quadro.

Só entra o que a declaração entregue DAQUELE dossiê declara:
- os itens a que o documento `TD-DECLARACAO-ENTREGUE` dele `REFERE_SE_A`;
- os saldos e os fatos `EXTRAIDO_DE` esse documento;
- os dependentes do dossiê.

Um dependente que é titular de outro dossiê tem itens no mesmo ano, e o escopo do ADR 0003 os traria.
Aqui eles nunca entram. Os totais são somados aqui, em `Decimal`, e nunca pelo modelo. Na comparação
entre dossiês (`comparar`), o agente chama a ferramenta uma vez por dossiê, e a ordem sai do código.
"""

from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import Field, JsonValue, field_validator, model_validator

from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes.ferramentas.comum import (
    MAX_REFS,
    Params,
    ano_lido,
    dicts,
    inteiro,
    txt,
    valor_citado,
)
from irpf_ai.agents.answer.routes.tools import (
    DossieLido,
    Fato,
    Ferramenta,
    ResultadoFerramenta,
    Tabela,
    ValorCitado,
    fmt_brl,
    fmt_int,
    lista_pt,
    plural,
)

Quadro = Literal["bens", "dividas", "rendimentos", "pagamentos", "dependentes"]
TIPO_DOCUMENTO = "TD-DECLARACAO-ENTREGUE"
_NATUREZA = {"bens": "ativo", "dividas": "passivo", "rendimentos": "rendimento_tributavel_pj",
             "pagamentos": "pagamento_dedutivel"}  # fmt: skip
# Singular e plural de cada quadro, para as frases.
_NOME = {
    "bens": ("bem ou direito", "bens e direitos"),
    "dividas": ("dívida ou ônus real", "dívidas e ônus reais"),
    "rendimentos": ("rendimento tributável recebido de pessoa jurídica",
                    "rendimentos tributáveis recebidos de pessoa jurídica"),
    "pagamentos": ("pagamento declarado", "pagamentos declarados"),
    "dependentes": ("dependente", "dependentes"),
}  # fmt: skip
_MAX_TEXTO = 140  # caracteres da discriminação numa frase (a tabela também corta)


class ParamsDeclaracao(Params):
    dossie: str = Field(min_length=1, max_length=40)
    quadro: Quadro = "bens"
    # Código do bem ou da dívida (`codigo_receita`) ou do pagamento, com dois algarismos.
    codigo: str | None = Field(default=None, pattern=r"^\d{2}$")
    # Só bens e dívidas: True, só os do exterior; False, só os do Brasil.
    exterior: bool | None = None

    @field_validator("dossie")
    @classmethod
    def _normaliza(cls, valor: str) -> str:
        return valor.strip().upper()

    @model_validator(mode="after")
    def _filtros_do_quadro(self) -> "ParamsDeclaracao":
        if self.exterior is not None and self.quadro not in ("bens", "dividas"):
            msg = "o filtro exterior só vale para bens e dívidas"
            raise ValueError(msg)
        if self.codigo is not None and self.quadro in ("rendimentos", "dependentes"):
            msg = "o filtro código só vale para bens, dívidas e pagamentos"
            raise ValueError(msg)
        return self


# O id pedido vale primeiro; se não existir, `SINT-<id>`, como nas outras ferramentas de dossiê.
_BASE = f"""
MATCH (d:Dossie:Contribuinte)
WHERE d.id IN [$dossie, 'SINT-' + $dossie]
WITH d ORDER BY CASE WHEN d.id = $dossie THEN 0 ELSE 1 END LIMIT 1
OPTIONAL MATCH (d)<-[:INTEGRA]-(doc:Documento:Contribuinte {{tipo_codigo: '{TIPO_DOCUMENTO}'}})
WITH d, doc ORDER BY doc.hash LIMIT 1
RETURN d.id AS dossie, d.ano_calendario AS ano_calendario, doc.hash AS documento,
"""
# País ausente não é Brasil (a carga das dívidas não o grava): com o recorte de exterior, o item
# sem país faz a resposta se abster, em vez de cair num dos lados.
CYPHER_ITENS = (
    _BASE
    + """  size(COLLECT {
    MATCH (doc)-[:REFERE_SE_A]->(i:ItemPatrimonial:Contribuinte {natureza: $natureza})
    WHERE ($codigo IS NULL OR i.codigo_receita = $codigo) AND i.pais IS NULL
    RETURN i.id
  }) AS sem_pais,
  COLLECT {
    MATCH (doc)-[:REFERE_SE_A]->(i:ItemPatrimonial:Contribuinte {natureza: $natureza})
    WHERE ($codigo IS NULL OR i.codigo_receita = $codigo)
      AND ($exterior IS NULL OR (i.pais <> 'BR') = $exterior)
    RETURN {id: i.id, identificador: i.identificador, grupo: i.grupo_receita,
            codigo: i.codigo_receita, pais: i.pais,
            saldos: COLLECT { MATCH (i)-[:TEM_SALDO]->(s:Saldo)-[:EXTRAIDO_DE]->(doc)
                              RETURN {id: s.id, data: toString(s.data), valor: s.valor} }} AS r
  } AS registros
"""
)
CYPHER_FATOS = (
    _BASE
    + """  COLLECT {
    MATCH (d)-[:CONTEM]->(f:FatoFiscal:Contribuinte {natureza: $natureza})-[:EXTRAIDO_DE]->(doc)
    WHERE $codigo IS NULL OR f.codigo = $codigo
    RETURN {id: f.id, codigo: f.codigo, valor: f.valor, imposto: f.imposto,
            parcela_nao_dedutivel: f.parcela_nao_dedutivel, contraparte: f.contraparte_nome,
            pessoa_fisica: f.contraparte_pseudonimo IS NOT NULL} AS r
  } AS registros
"""
)
CYPHER_DEPENDENTES = (
    _BASE
    + """  COLLECT {
    MATCH (p:PessoaFisica:Contribuinte)-[e:DEPENDENTE_EM]->(d) WHERE doc IS NOT NULL
    RETURN {id: p.id_pseudonimo, rotulo: p.rotulo, codigo_relacao: e.codigo_relacao} AS r
  } AS registros
"""
)


def _dec(valor: JsonValue) -> Decimal | None:
    if isinstance(valor, bool) or not isinstance(valor, int | float | str):
        return None
    try:
        return Decimal(str(valor)).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _curto(texto: str) -> str:
    texto = " ".join(texto.split())
    return texto if len(texto) <= _MAX_TEXTO else texto[: _MAX_TEXTO - 1].rstrip() + "…"


class DeclaracaoEntregue(Ferramenta[ParamsDeclaracao]):
    nome = "declaracao_entregue"
    descricao = (
        "O que a declaração entregue de UM dossiê declara, por quadro: bens, dívidas, "
        "rendimentos de pessoa jurídica, pagamentos ou dependentes, com os totais somados no "
        "código. Parâmetros: dossie, quadro e, opcionais, codigo (dois algarismos) e exterior."
    )
    parametros = ParamsDeclaracao
    ano = "dossie"

    async def executar(self, consultas: Consultas, params: ParamsDeclaracao) -> ResultadoFerramenta:
        quadro = params.quadro
        cy: dict[str, JsonValue]
        if quadro == "dependentes":
            cypher, cy = CYPHER_DEPENDENTES, {"dossie": params.dossie}
        else:
            cypher = CYPHER_ITENS if quadro in ("bens", "dividas") else CYPHER_FATOS
            cy = {"dossie": params.dossie, "natureza": _NATUREZA[quadro], "codigo": params.codigo,
                  "exterior": params.exterior}  # fmt: skip
        brutas, ms = await consultas.ler(cypher, cy)
        b = brutas[0] if brutas else None
        dossie = txt(b["dossie"]) if b else params.dossie
        documento = txt(b["documento"]) if b else ""
        ano = ano_lido(b["ano_calendario"]) if b else None
        base = [f"Dossie:{dossie}", *([f"Documento:{documento}"] if documento else [])]
        registros = dicts(b["registros"]) if b else []
        registros.sort(key=lambda r: (txt(r.get("grupo")), txt(r.get("codigo")), txt(r.get("id"))))
        linhas, refs = _linhas(quadro, dossie, ano, registros, base)
        if not linhas:  # sem registro: uma linha de resumo, para o fato ter de onde sair
            linhas, refs = [{"dossie": dossie, "ano_calendario": ano, "documento": documento,
                             "registros": 0}], [base]  # fmt: skip
        consulta = consultas.registrar(
            rota="ferramenta", ferramenta=self.nome, cypher=cypher, params=cy, linhas=linhas,
            refs_por_linha=refs, latency_ms=ms,
            derivacao=f"quadro {quadro}: uma linha por registro da declaração entregue; totais "
            "somados no código",
        )  # fmt: skip
        if b is None:
            return self.resultado([consulta], vazio_motivo=f"o dossiê {dossie} não está no Grafo 2")
        if not documento:
            return self.resultado(
                [consulta],
                vazio_motivo=f"o dossiê {dossie} não tem a declaração entregue no Grafo 2",
            )
        if params.exterior is not None and (sem_pais := inteiro(b.get("sem_pais"))):
            itens = plural(sem_pais, "item", "itens")
            return self.resultado(
                [consulta],
                vazio_motivo=f"no dossiê {dossie}, {itens} do quadro não {'tem' if sem_pais == 1 else 'têm'}"
                " país na declaração entregue: não dá para separar exterior e Brasil",
            )
        lido = DossieLido(id=dossie, ano=ano)
        fatos = [_resumo(quadro, params, consulta.ref, dossie, ano, linhas, base)]
        if registros:
            fatos += _fatos_por_linha(quadro, consulta.ref, dossie, ano, linhas, refs)
        return self.resultado([consulta], fatos, [_tabela(quadro, dossie, ano, linhas, refs)]
                              if registros else [], dossie=lido)  # fmt: skip


def _linhas(
    quadro: Quadro, dossie: str, ano: int | None, registros: list[dict[str, JsonValue]],
    base: list[str],
) -> tuple[list[dict[str, JsonValue]], list[list[str]]]:  # fmt: skip
    """Uma linha por registro, com os valores já em texto decimal (soma e comparação em código)."""
    linhas: list[dict[str, JsonValue]] = []
    refs: list[list[str]] = []
    for r in registros:
        linha: dict[str, JsonValue] = {"dossie": dossie, "ano_calendario": ano, "id": r.get("id")}
        if quadro in ("bens", "dividas"):
            saldos = {txt(s.get("data"))[:4]: s for s in dicts(r.get("saldos"))}
            anterior = saldos.get(str((ano or 0) - 1), {})
            atual = saldos.get(str(ano or 0), {})
            linha |= {"identificador": r.get("identificador"), "grupo": r.get("grupo"),
                      "codigo": r.get("codigo"), "pais": r.get("pais"),
                      "saldo_anterior": _texto(anterior.get("valor")),
                      "saldo_atual": _texto(atual.get("valor"))}  # fmt: skip
            ids = [f"ItemPatrimonial:{txt(r.get('id'))}",
                   *(f"Saldo:{txt(s.get('id'))}" for s in (anterior, atual) if s.get("id"))]  # fmt: skip
        elif quadro == "dependentes":
            linha |= {"rotulo": r.get("rotulo"), "codigo_relacao": r.get("codigo_relacao")}
            ids = [f"PessoaFisica:{txt(r.get('id'))}"]
        else:
            linha |= {"codigo": r.get("codigo"), "valor": _texto(r.get("valor")),
                      "imposto": _texto(r.get("imposto")),
                      "parcela_nao_dedutivel": _texto(r.get("parcela_nao_dedutivel")),
                      "contraparte": r.get("contraparte"),
                      "pessoa_fisica": bool(r.get("pessoa_fisica"))}  # fmt: skip
            ids = [f"FatoFiscal:{txt(r.get('id'))}"]
        linhas.append(linha)
        refs.append([*base, *ids])
    return linhas, refs


def _texto(valor: JsonValue) -> str | None:
    d = _dec(valor)
    return None if d is None else str(d)


def _soma(linhas: Sequence[dict[str, JsonValue]], campo: str) -> Decimal | None:
    """A soma do campo, ou None se algum registro não o traz: ausência não é zero."""
    valores = [_dec(linha.get(campo)) for linha in linhas]
    if any(v is None for v in valores):
        return None
    return sum((v for v in valores if v is not None), Decimal(0))


def _campo_total(quadro: str) -> str:
    return "saldo_atual" if quadro in ("bens", "dividas") else "valor"


def _resumo(
    quadro: Quadro, params: ParamsDeclaracao, c: str, dossie: str, ano: int | None,
    linhas: list[dict[str, JsonValue]], base: list[str],
) -> Fato:  # fmt: skip
    """O total do quadro, contado e somado em código. Sem registro, a falta dele é a resposta."""
    entidade = base[0]
    filtro = ""
    if params.codigo:
        filtro += f" de código {params.codigo}"
    if params.exterior is not None:
        filtro += " no exterior" if params.exterior else " no Brasil"
    valores = [valor_citado(c, None, "dossie", dossie, "codigo", entidade)]
    if params.codigo:
        valores.append(valor_citado(c, None, "codigo", params.codigo, "codigo", entidade))
    abre = f"Na declaração entregue do dossiê {dossie}"
    if linhas and linhas[0].get("registros") == 0:
        return Fato(texto=f"{abre}, não há {_NOME[quadro][1]}{filtro}.", citacoes=[c, *base],
                    valores=valores)  # fmt: skip
    n = len(linhas)
    valores.append(valor_citado(c, None, "contagem(linhas)", fmt_int(n), "quantidade", c))
    texto = f"{abre}, há {plural(n, *_NOME[quadro])}{filtro}"
    if quadro in ("bens", "dividas") and ano:
        totais, faltam = [], []
        for campo, a in (("saldo_atual", ano), ("saldo_anterior", ano - 1)):
            total = _soma(linhas, campo)
            if total is None:
                faltam.append(f"31/12/{a}")
                continue
            totais.append(f"{fmt_brl(total)} em 31/12/{a}")
            valores += [
                valor_citado(c, None, f"soma({campo})", fmt_brl(total), "BRL", entidade),
                valor_citado(c, None, "ano_calendario", f"31/12/{a}", "data", entidade),
            ]
        if totais:
            texto += f", com total de {totais[0]}" + (f" ({totais[1]})" if len(totais) > 1 else "")
        if faltam:
            texto += (f"; o total de {lista_pt(faltam)} não sai, porque nem todo item tem saldo "
                      "declarado nesse ano")  # fmt: skip
    elif quadro in ("rendimentos", "pagamentos"):
        total = _soma(linhas, "valor")
        if total is None:
            texto += "; o total não sai, porque nem todo registro tem valor declarado"
        else:
            valores.append(valor_citado(c, None, "soma(valor)", fmt_brl(total), "BRL", entidade))
            texto += f", com total de {fmt_brl(total)}"
        if quadro == "rendimentos" and (imposto := _soma(linhas, "imposto")) is not None:
            valores.append(
                valor_citado(c, None, "soma(imposto)", fmt_brl(imposto), "BRL", entidade)
            )
            texto += (
                f"{' e' if total is not None else ', com'} imposto retido de {fmt_brl(imposto)}"
            )
    return Fato(texto=f"{texto}.", citacoes=[c, *base], valores=valores)


def _fatos_por_linha(
    quadro: Quadro, c: str, dossie: str, ano: int | None, linhas: list[dict[str, JsonValue]],
    refs: list[list[str]],
) -> list[Fato]:  # fmt: skip
    fatos: list[Fato] = []
    # Frases para os primeiros MAX_REFS; o total do resumo e a tabela trazem todos.
    for n, (linha, refs_linha) in enumerate(zip(linhas[:MAX_REFS], refs, strict=False)):
        ent = refs_linha[-1]  # o FatoFiscal (rendimentos, pagamentos) ou a pessoa (dependentes)
        valores: list[ValorCitado] = [valor_citado(c, n, "dossie", dossie, "codigo", refs_linha[0])]
        if quadro in ("bens", "dividas"):
            item = next(x for x in refs_linha if x.startswith("ItemPatrimonial:"))
            codigos = ", ".join(
                f"{rotulo} {txt(linha.get(campo))}"
                for rotulo, campo in (("grupo", "grupo"), ("código", "codigo"))
                if linha.get(campo)
            )
            pais = txt(linha.get("pais"))
            onde = "" if not pais else "no Brasil" if pais == "BR" else f"no exterior ({pais})"
            entre = "; ".join(x for x in (codigos, onde) if x)
            saldos = []
            for campo, a in (("saldo_anterior", (ano or 0) - 1), ("saldo_atual", ano or 0)):
                d = _dec(linha.get(campo))
                if d is not None and ano:
                    saldos.append(f"{fmt_brl(d)} em 31/12/{a}")
                    valores.append(valor_citado(c, n, campo, fmt_brl(d), "BRL", item))
            texto = (f"No dossiê {dossie}, “{_curto(txt(linha.get('identificador')))}”"
                     f"{f' ({entre})' if entre else ''}: "
                     f"{lista_pt(saldos) if saldos else 'sem saldo declarado'}.")  # fmt: skip
        elif quadro == "dependentes":
            cod = txt(linha.get("codigo_relacao"))
            texto = (f"No dossiê {dossie}, dependente {txt(linha.get('rotulo'))}"
                     f"{f' (código de relação {cod})' if cod else ''}.")  # fmt: skip
        else:
            v = _dec(linha.get("valor"))
            if v is not None:
                valores.append(valor_citado(c, n, "valor", fmt_brl(v), "BRL", ent))
            quanto = "sem valor declarado" if v is None else fmt_brl(v)
            nome = txt(linha.get("contraparte"))
            parte = ("pessoa física (pseudonimizada)" if linha.get("pessoa_fisica")
                     else f"“{_curto(nome)}”" if nome else "fonte sem nome")  # fmt: skip
            if quadro == "rendimentos":
                texto = f"No dossiê {dossie}, rendimento de {parte}: {quanto}"
                if (imposto := _dec(linha.get("imposto"))) is not None:
                    valores.append(valor_citado(c, n, "imposto", fmt_brl(imposto), "BRL", ent))
                    texto += f", com imposto retido de {fmt_brl(imposto)}"
                texto += "."
            else:
                cod = txt(linha.get("codigo"))
                if cod:
                    valores.append(valor_citado(c, n, "codigo", cod, "codigo", ent))
                texto = (
                    f"No dossiê {dossie}, pagamento{f' de código {cod}' if cod else ''} a "
                    f"{parte}: {quanto}"
                )
                nd = _dec(linha.get("parcela_nao_dedutivel"))
                if nd:
                    valores.append(
                        valor_citado(c, n, "parcela_nao_dedutivel", fmt_brl(nd), "BRL", ent)
                    )
                    texto += f", com parcela não dedutível de {fmt_brl(nd)}"
                texto += "."
        # Fora do prompt do modelo: a discriminação e o nome da contraparte são texto livre da
        # declaração, e o resumo do modelo só precisa do total (#353, revisão).
        fatos.append(
            Fato(texto=texto, citacoes=[c, *refs_linha], valores=valores, explicavel=False)
        )
    return fatos


def _tabela(
    quadro: Quadro, dossie: str, ano: int | None, linhas: list[dict[str, JsonValue]],
    refs: list[list[str]],
) -> Tabela:  # fmt: skip
    titulo = f"{_NOME[quadro][1].capitalize()} na declaração entregue do dossiê {dossie}"
    if quadro in ("bens", "dividas"):
        colunas = ["Discriminação", "Grupo", "Código", "País", f"31/12/{(ano or 0) - 1}",
                   f"31/12/{ano or 0}"]  # fmt: skip
    elif quadro == "dependentes":
        colunas = ["Dependente", "Código de relação"]
    elif quadro == "rendimentos":
        colunas = ["Fonte pagadora", "Rendimentos", "Imposto retido"]
    else:
        colunas = ["Código", "Beneficiário", "Valor pago", "Parcela não dedutível"]
    tabela = Tabela(titulo=titulo, colunas=colunas)
    for linha, refs_linha in zip(linhas, refs, strict=True):
        tabela.linhas.append(_celulas(quadro, linha))
        tabela.citacoes_por_linha.append(refs_linha)
    return tabela


def _brl(valor: JsonValue) -> str:
    d = _dec(valor)
    return "—" if d is None else fmt_brl(d)


def _celulas(quadro: Quadro, linha: dict[str, JsonValue]) -> list[str]:
    if quadro in ("bens", "dividas"):
        return [_curto(txt(linha.get("identificador"))), txt(linha.get("grupo")) or "—",
                txt(linha.get("codigo")) or "—", txt(linha.get("pais")) or "—",
                _brl(linha.get("saldo_anterior")), _brl(linha.get("saldo_atual"))]  # fmt: skip
    if quadro == "dependentes":
        return [txt(linha.get("rotulo")), txt(linha.get("codigo_relacao")) or "—"]
    parte = ("pessoa física (pseudonimizada)" if linha.get("pessoa_fisica")
             else txt(linha.get("contraparte")) or "—")  # fmt: skip
    if quadro == "rendimentos":
        return [parte, _brl(linha.get("valor")), _brl(linha.get("imposto"))]
    return [txt(linha.get("codigo")) or "—", parte, _brl(linha.get("valor")),
            _brl(linha.get("parcela_nao_dedutivel"))]  # fmt: skip


def comparar(partes: Sequence[ResultadoFerramenta], quadro: str) -> ResultadoFerramenta:
    """Junta uma chamada por dossiê e abre com a comparação, ordenada em código (#353).

    O fato da comparação não é explicável: o modelo não reescreve a ordem nem os totais, e a resposta
    sai sem o resumo dele, que ficaria acima."""
    cabecas = []
    for p in partes:
        consulta = p.consultas[0]
        linhas = [x for x in consulta.linhas if x.get("registros") != 0]
        dossie = txt(consulta.linhas[0].get("dossie")) if consulta.linhas else ""
        medida = Decimal(len(linhas)) if quadro == "dependentes" else (
            _soma(linhas, _campo_total(quadro)) if linhas else Decimal(0))  # fmt: skip
        if medida is None:  # sem a medida de cada dossiê, não há ordem
            return ResultadoFerramenta(
                ferramenta=partes[0].ferramenta, gera_apontamento=False,
                consultas=[c for p in partes for c in p.consultas],
                vazio_motivo=f"não dá para comparar: no dossiê {dossie}, nem todo registro tem "
                f"{'saldo' if quadro in ('bens', 'dividas') else 'valor'} declarado",
            )  # fmt: skip
        cabecas.append((medida, dossie, len(linhas), consulta.ref))
    cabecas.sort(key=lambda x: (-x[0], x[1]))
    nomes = _NOME.get(quadro, (quadro, quadro))
    trechos, valores, citacoes = [], [], []
    for medida, dossie, n, ref in cabecas:
        entidade = f"Dossie:{dossie}"
        citacoes += [ref, entidade]
        valores += [valor_citado(ref, None, "dossie", dossie, "codigo", entidade),
                    valor_citado(ref, None, "contagem(linhas)", fmt_int(n), "quantidade", ref)]  # fmt: skip
        if quadro == "dependentes":
            trechos.append(f"{dossie}, {plural(n, *nomes)}")
            continue
        campo = f"soma({_campo_total(quadro)})"
        valores.append(valor_citado(ref, None, campo, fmt_brl(medida), "BRL", entidade))
        trechos.append(f"{dossie}, {fmt_brl(medida)} em {plural(n, *nomes)}")
    criterio = "número de dependentes" if quadro == "dependentes" else (
        "saldo em 31/12 do ano-calendário de cada dossiê" if quadro in ("bens", "dividas")
        else "total declarado")  # fmt: skip
    fato = Fato(
        texto=f"Comparação de {nomes[1]} nas declarações entregues, do maior para o menor "
        f"({criterio}): {'; '.join(trechos)}.",
        citacoes=list(dict.fromkeys(citacoes)), valores=valores, explicavel=False,
    )  # fmt: skip
    return ResultadoFerramenta(
        ferramenta=partes[0].ferramenta,
        gera_apontamento=False,
        consultas=[c for p in partes for c in p.consultas],
        fatos=[fato, *(f for p in partes for f in p.fatos)],
        tabelas=[t for p in partes for t in p.tabelas],
    )
