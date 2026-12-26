"""Ferramentas sobre a ontologia (Grafo 1): documentos exigidos, seções e verificações."""

from typing import Literal

from pydantic import Field, JsonValue, field_validator

from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes.ferramentas.comum import (
    NAO_REJEITADO,
    PROPOSTO,
    Params,
    dicts,
    fato_do_total,
    inteiro,
    nomes,
    sinal,
    status_efetivo,
    txt,
    valor_citado,
)
from irpf_ai.agents.answer.routes.tools import (
    Fato,
    Ferramenta,
    ResultadoFerramenta,
    Tabela,
    casa_termo,
    fmt_int,
    lista_pt,
    plural,
)


def associacoes(v: JsonValue) -> list[JsonValue]:
    """`[codigo, status do nó, status da relação]` vira `{codigo, status}` com o status
    efetivo da associação: aprovado só se nó e relação estão aprovados."""
    saida: list[JsonValue] = []
    for a in v if isinstance(v, list) else []:
        if isinstance(a, list) and len(a) == 3:
            saida.append({"codigo": txt(a[0]), "status": status_efetivo(a[1], a[2])})
    return saida


def rotular(associacoes_: list[dict[str, JsonValue]]) -> list[str]:
    """Códigos para texto e tabela, com `(proposto)` quando a associação não está aprovada."""
    return [
        txt(a["codigo"]) + (" (proposto)" if a["status"] == PROPOSTO else "") for a in associacoes_
    ]


# ---------------------------------------------------------------------- documentos exigidos


class ParamsDocumentos(Params):
    tipo_item: str | None = Field(default=None, max_length=80)


CYPHER_EXIGE = f"""
MATCH (ti:TipoItem:Normativo)-[e:EXIGE]->(td:TipoDocumento:Normativo)
WHERE {NAO_REJEITADO.format(v="ti")} AND {NAO_REJEITADO.format(v="e")}
  AND {NAO_REJEITADO.format(v="td")}
RETURN ti.codigo AS tipo_codigo, ti.nome AS tipo,
  coalesce(ti.status, 'proposto') AS status_tipo,
  e.grupo AS grupo, e.condicao AS condicao, coalesce(e.status, 'proposto') AS status_exige,
  td.codigo AS documento_codigo, td.nome AS documento,
  coalesce(td.status, 'proposto') AS status_documento
ORDER BY tipo_codigo, grupo, documento_codigo
"""


class DocumentosExigidos(Ferramenta[ParamsDocumentos]):
    nome = "documentos_exigidos"
    descricao = (
        "Checklist de documentos exigidos por tipo de item patrimonial (relação EXIGE), com "
        "grupo (no mesmo grupo basta um) e condição. Parâmetro tipo_item: código (TI-...) ou "
        "nome do tipo, como 'imóvel'; vazio lista todos."
    )
    parametros = ParamsDocumentos

    async def executar(self, consultas: Consultas, params: ParamsDocumentos) -> ResultadoFerramenta:
        brutas, ms = await consultas.ler(CYPHER_EXIGE)
        termo = (params.tipo_item or "").strip()
        linhas = [
            b
            for b in brutas
            if not termo or casa_termo(termo, txt(b["tipo_codigo"]), txt(b["tipo"]))
        ]
        refs = [
            [f"TipoItem:{r['tipo_codigo']}", f"TipoDocumento:{r['documento_codigo']}"]
            for r in linhas
        ]
        consulta = consultas.registrar(
            rota="ferramenta",
            ferramenta=self.nome,
            cypher=CYPHER_EXIGE,
            params={},
            filtros={"tipo_item": termo} if termo else {},
            derivacao="linhas filtradas em código pelo termo (código ou nome, sem acento)"
            if termo
            else None,
            linhas=linhas,
            refs_por_linha=refs,
            latency_ms=ms,
        )
        if not linhas:
            motivo = (
                f"nenhum tipo de item da ontologia corresponde a “{termo}”"
                if termo
                else "a ontologia não tem exigências de documento"
            )
            return self.resultado([consulta], vazio_motivo=motivo)

        c = consulta.ref
        grupos: dict[tuple[str, str, str], list[int]] = {}
        for n, r in enumerate(linhas):
            chave_grupo = (txt(r["tipo_codigo"]), txt(r["grupo"]), txt(r["condicao"]))
            grupos.setdefault(chave_grupo, []).append(n)
        fatos: list[Fato] = []
        for (codigo, grupo, condicao), indices in grupos.items():
            primeira = linhas[indices[0]]
            docs = [f"{txt(linhas[i]['documento'])} ({txt(linhas[i]['documento_codigo'])})"
                    for i in indices]  # fmt: skip
            se = f", se {condicao}," if condicao else ""
            if len(docs) == 1:
                exigencia = f"é exigido: {docs[0]}"
            else:
                exigencia = f"basta um destes documentos (grupo {grupo}): {lista_pt(docs)}"
            entidade = f"TipoItem:{codigo}"
            fatos.append(
                Fato(
                    texto=f"Para “{txt(primeira['tipo'])}” ({codigo}){se} {exigencia}.",
                    citacoes=[c, entidade, *(f"TipoDocumento:{linhas[i]['documento_codigo']}"
                                             for i in indices)],
                    valores=[valor_citado(c, indices[0], "tipo_codigo", codigo, "codigo", entidade)]
                    + [valor_citado(c, i, "documento_codigo", txt(linhas[i]["documento_codigo"]),
                              "codigo", f"TipoDocumento:{linhas[i]['documento_codigo']}")
                       for i in indices],
                    sinalizacoes=sinal(*(s for i in indices for s in (
                        linhas[i]["status_tipo"], linhas[i]["status_exige"],
                        linhas[i]["status_documento"]))),
                )
            )  # fmt: skip
        tabela = Tabela(
            titulo="Documentos exigidos por tipo de item",
            colunas=["Tipo de item", "Grupo", "Documento", "Condição", "Status"],
        )
        for r, refs_linha in zip(linhas, refs, strict=True):
            # Aprovado só com tipo, relação EXIGE e documento aprovados.
            status = status_efetivo(r["status_tipo"], r["status_exige"], r["status_documento"])
            tabela.linhas.append(
                [f"{txt(r['tipo'])} ({txt(r['tipo_codigo'])})", txt(r["grupo"]),
                 f"{txt(r['documento'])} ({txt(r['documento_codigo'])})",
                 txt(r["condicao"]) or "—", status]
            )  # fmt: skip
            tabela.citacoes_por_linha.append([c, *refs_linha])
        return self.resultado([consulta], fatos, [tabela])


# ---------------------------------------------------------------------- seções


class ParamsVazio(Params):
    pass


CYPHER_SECOES = """
MATCH (s:SecaoDeclaracao:Normativo)
WHERE coalesce(s.status, 'proposto') <> 'rejeitado'
RETURN s.numero AS numero, s.nome AS nome, s.em_escopo AS em_escopo,
  coalesce(s.status, 'proposto') AS status,
  COLLECT {
    MATCH (s)<-[r:SUBSIDIA]-(td:TipoDocumento)
    WHERE coalesce(td.status, 'proposto') <> 'rejeitado'
      AND coalesce(r.status, 'proposto') <> 'rejeitado'
    RETURN [td.codigo, coalesce(td.status, 'proposto'), coalesce(r.status, 'proposto')] AS a
    ORDER BY a[0]
  } AS documentos,
  COLLECT {
    MATCH (s)<-[r:DECLARADO_EM]-(ti:TipoItem)
    WHERE coalesce(ti.status, 'proposto') <> 'rejeitado'
      AND coalesce(r.status, 'proposto') <> 'rejeitado'
    RETURN [ti.codigo, coalesce(ti.status, 'proposto'), coalesce(r.status, 'proposto')] AS a
    ORDER BY a[0]
  } AS itens
ORDER BY numero
"""


class ListarSecoes(Ferramenta[ParamsVazio]):
    nome = "secoes_da_declaracao"
    descricao = (
        "As 14 seções da declaração usadas na classificação, com os tipos de documento que "
        "subsidiam cada uma e os tipos de item declarados nela."
    )
    parametros = ParamsVazio

    async def executar(self, consultas: Consultas, params: ParamsVazio) -> ResultadoFerramenta:
        brutas, ms = await consultas.ler(CYPHER_SECOES)
        linhas: list[dict[str, JsonValue]] = [
            {**b, "documentos": associacoes(b["documentos"]), "itens": associacoes(b["itens"])}
            for b in brutas
        ]
        refs = [
            [f"SecaoDeclaracao:{r['numero']}"]
            + [f"TipoDocumento:{d['codigo']}" for d in dicts(r["documentos"])]
            + [f"TipoItem:{i['codigo']}" for i in dicts(r["itens"])]
            for r in linhas
        ]
        consulta = consultas.registrar(
            rota="ferramenta", ferramenta=self.nome, cypher=CYPHER_SECOES, params={},
            linhas=linhas, refs_por_linha=refs, latency_ms=ms,
        )  # fmt: skip
        if not linhas:
            return self.resultado([consulta], vazio_motivo="as seções não estão carregadas")
        c = consulta.ref
        fatos = [
            fato_do_total(c, "A declaração tem", ("seção", "seções"), [r["status"] for r in linhas])
        ]
        tabela = Tabela(
            titulo="Seções da declaração",
            colunas=["Nº", "Seção", "Em escopo", "Tipos de documento", "Tipos de item"],
        )
        for n, (r, refs_linha) in enumerate(zip(linhas, refs, strict=True)):
            numero, nome = inteiro(r["numero"]), txt(r["nome"])
            docs, itens = dicts(r["documentos"]), dicts(r["itens"])
            codigos_itens = [txt(i["codigo"]) for i in itens]
            entidade = f"SecaoDeclaracao:{numero}"
            fora = "" if r["em_escopo"] is not False else " (fora do escopo da PoC)"
            texto = (
                f"Seção {numero}, “{nome}”{fora}: subsidiada por "
                f"{plural(len(docs), 'tipo de documento', 'tipos de documento')}"
            )
            texto += f"; nela se declaram {nomes(rotular(itens))}." if itens else "."
            fatos.append(
                Fato(
                    texto=texto,
                    citacoes=[c, entidade],
                    valores=[
                        valor_citado(c, n, "numero", str(numero), "codigo", entidade),
                        valor_citado(c, n, "contagem(documentos)", fmt_int(len(docs)), "quantidade",
                               entidade),
                        *(valor_citado(c, n, "itens", i, "codigo", f"TipoItem:{i}")
                          for i in codigos_itens),
                    ],
                    # A seção e cada associação (nó e relação) contam: proposta em qualquer
                    # uma sinaliza o fato.
                    sinalizacoes=sinal(r["status"], *(a["status"] for a in docs + itens)),
                )
            )  # fmt: skip
            tabela.linhas.append(
                [str(numero), nome, "não" if r["em_escopo"] is False else "sim",
                 ", ".join(rotular(docs)) or "—", ", ".join(rotular(itens)) or "—"]
            )  # fmt: skip
            tabela.citacoes_por_linha.append([c, *refs_linha])
        return self.resultado([consulta], fatos, [tabela])


# ---------------------------------------------------------------------- verificações


class ParamsVerificacoes(Params):
    tipo: Literal["completude", "consistencia"] | None = None


CYPHER_VERIFICACOES = """
MATCH (v:Verificacao:Normativo)
WHERE coalesce(v.status, 'proposto') <> 'rejeitado' AND ($tipo IS NULL OR v.tipo = $tipo)
RETURN v.codigo AS codigo, v.nome AS nome, v.tipo AS tipo, v.regra AS regra,
  coalesce(v.status, 'proposto') AS status,
  COLLECT {
    MATCH (v)-[r:CONFRONTA]->(td:TipoDocumento)
    WHERE coalesce(td.status, 'proposto') <> 'rejeitado'
      AND coalesce(r.status, 'proposto') <> 'rejeitado'
    RETURN [td.codigo, coalesce(td.status, 'proposto'), coalesce(r.status, 'proposto')] AS a
    ORDER BY a[0]
  } AS confronta
ORDER BY codigo
"""


class ListarVerificacoes(Ferramenta[ParamsVerificacoes]):
    nome = "verificacoes"
    descricao = (
        "Lista as verificações de completude e de consistência (V01..V15), com a regra e os "
        "tipos de documento que cada uma confronta. Parâmetro tipo: completude ou consistencia."
    )
    parametros = ParamsVerificacoes

    async def executar(
        self, consultas: Consultas, params: ParamsVerificacoes
    ) -> ResultadoFerramenta:
        brutas, ms = await consultas.ler(CYPHER_VERIFICACOES, params.model_dump())
        linhas: list[dict[str, JsonValue]] = [
            {**b, "confronta": associacoes(b["confronta"])} for b in brutas
        ]
        refs = [
            [f"Verificacao:{r['codigo']}",
             *(f"TipoDocumento:{d['codigo']}" for d in dicts(r["confronta"]))]
            for r in linhas
        ]  # fmt: skip
        consulta = consultas.registrar(
            rota="ferramenta", ferramenta=self.nome, cypher=CYPHER_VERIFICACOES,
            params=params.model_dump(), linhas=linhas, refs_por_linha=refs, latency_ms=ms,
        )  # fmt: skip
        if not linhas:
            return self.resultado([consulta], vazio_motivo="não há verificações carregadas")
        c = consulta.ref
        nomes_dos_tipos = {"completude": "completude", "consistencia": "consistência"}
        tipos = [nome for t, nome in nomes_dos_tipos.items() if any(r["tipo"] == t for r in linhas)]
        fim = "," if len(tipos) > 1 else ""
        fim += f" de {' e de '.join(tipos)}" if tipos else ""
        fatos = [
            fato_do_total(c, "Há", ("verificação", "verificações"), [r["status"] for r in linhas],
                          fim)
        ]  # fmt: skip
        tabela = Tabela(
            titulo="Verificações", colunas=["Código", "Tipo", "Verificação", "Regra", "Confronta"]
        )
        for n, (r, refs_linha) in enumerate(zip(linhas, refs, strict=True)):
            codigo = txt(r["codigo"])
            entidade = f"Verificacao:{codigo}"
            fatos.append(
                Fato(
                    texto=f"{codigo} ({txt(r['tipo'])}), “{txt(r['nome'])}”: {txt(r['regra'])}",
                    citacoes=[c, entidade],
                    valores=[valor_citado(c, n, "codigo", codigo, "codigo", entidade)],
                    sinalizacoes=sinal(r["status"], *(a["status"]
                                                      for a in dicts(r["confronta"]))),
                )
            )  # fmt: skip
            tabela.linhas.append(
                [codigo, txt(r["tipo"]), txt(r["nome"]), txt(r["regra"]),
                 ", ".join(rotular(dicts(r["confronta"]))) or "—"]
            )  # fmt: skip
            tabela.citacoes_por_linha.append([c, *refs_linha])
        return self.resultado([consulta], fatos, [tabela])


# ---------------------------------------------------------------------- base da verificação


class ParamsBase(Params):
    codigo: str = Field(min_length=1, max_length=10)
    ano: int  # ano-calendário; quem chama decide (`ano.py`)

    @field_validator("codigo")
    @classmethod
    def _normaliza(cls, valor: str) -> str:
        """`v3`, `V3`, `3` e `V03` viram `V03`."""
        digitos = valor.strip().upper().removeprefix("V")
        if not digitos.isdigit():
            msg = "código de verificação no formato V01..V99"
            raise ValueError(msg)
        return f"V{int(digitos):02d}"


CYPHER_BASE = """
MATCH (v:Verificacao:Normativo {codigo: $codigo})
WHERE coalesce(v.status, 'proposto') <> 'rejeitado'
RETURN v.codigo AS codigo, v.nome AS nome, v.tipo AS tipo, v.regra AS regra,
  coalesce(v.status, 'proposto') AS status, v.ano_inicio AS ano_inicio, v.ano_fim AS ano_fim,
  COLLECT {
    MATCH (v)<-[r:FUNDAMENTA]-(f:Normativo)
    WHERE (f:Dispositivo OR f:Interpretacao)
      AND coalesce(f.status, 'proposto') <> 'rejeitado'
      AND coalesce(r.status, 'proposto') <> 'rejeitado'
      AND coalesce(f.ano_inicio, $ano) <= $ano AND (f.ano_fim IS NULL OR f.ano_fim >= $ano)
    OPTIONAL MATCH (f)-[pa:PERTENCE_A]->(s:Fonte)
    WHERE coalesce(pa.status, 'proposto') <> 'rejeitado'
      AND coalesce(s.status, 'proposto') <> 'rejeitado'
    RETURN {
      label: CASE WHEN f:Dispositivo THEN 'Dispositivo' ELSE 'Interpretacao' END,
      id: f.id, referencia: f.referencia, status: coalesce(f.status, 'proposto'),
      status_relacao: coalesce(r.status, 'proposto'),
      fonte_id: s.id, fonte: s.titulo, autoridade: s.autoridade,
      status_fonte: CASE WHEN s IS NULL THEN null ELSE coalesce(s.status, 'proposto') END,
      status_pertence: CASE WHEN s IS NULL THEN null ELSE coalesce(pa.status, 'proposto') END
    } AS fundamento
  } AS fundamentos
"""


def _fora_da_vigencia(params: ParamsBase, inicio: JsonValue, fim: JsonValue) -> str | None:
    """Por que a própria verificação não vale no ano, se não vale. É a leitura do Verificador."""
    if isinstance(inicio, int) and params.ano < inicio:
        return f"a {params.codigo} só vale a partir do ano-calendário {inicio}"
    if isinstance(fim, int) and params.ano > fim:  # 0: retirado, fora de qualquer ano (ADR 0005)
        return f"a {params.codigo} " + (
            f"só valeu até o ano-calendário {fim}" if fim else "não vale mais"
        )
    return None


class BaseDaVerificacao(Ferramenta[ParamsBase]):
    nome = "base_da_verificacao"
    descricao = (
        "Regra de uma verificação (V01..V15) e os dispositivos legais e interpretações do "
        "escritório que a fundamentam no ano-calendário. Parâmetros: codigo (ex.: V03), ano."
    )
    parametros = ParamsBase
    ano = "filtro"

    async def executar(self, consultas: Consultas, params: ParamsBase) -> ResultadoFerramenta:
        brutas, ms = await consultas.ler(CYPHER_BASE, params.model_dump())
        linhas: list[dict[str, JsonValue]] = []
        for b in brutas:
            # Um fundamento por nó (mais de uma fonte não aprovada não duplica a linha).
            unicos: dict[str, dict[str, JsonValue]] = {}
            for f in dicts(b["fundamentos"]):
                chave = f"{f.get('label')}:{f.get('id')}"
                if chave not in unicos or (
                    unicos[chave].get("fonte_id") is None and f.get("fonte_id") is not None
                ):
                    unicos[chave] = f  # fmt: skip
            fundamentos = list(unicos.values())
            fundamentos.sort(key=lambda f: (inteiro(f.get("autoridade")) or 99,
                                            txt(f.get("referencia")), txt(f.get("id"))))  # fmt: skip
            linhas.append({**b, "fundamentos": list(fundamentos)})
        refs = [
            [f"Verificacao:{r['codigo']}"]
            + [f"{f['label']}:{f['id']}" for f in dicts(r["fundamentos"])]
            + [f"Fonte:{f['fonte_id']}" for f in dicts(r["fundamentos"]) if f.get("fonte_id")]
            for r in linhas
        ]
        consulta = consultas.registrar(
            rota="ferramenta", ferramenta=self.nome, cypher=CYPHER_BASE,
            params=params.model_dump(), linhas=linhas, refs_por_linha=refs, latency_ms=ms,
        )  # fmt: skip
        if not linhas:
            return self.resultado(
                [consulta], vazio_motivo=f"a verificação {params.codigo} não está na ontologia"
            )
        c = consulta.ref
        r = linhas[0]
        if fora := _fora_da_vigencia(params, r["ano_inicio"], r["ano_fim"]):
            return self.resultado([consulta], vazio_motivo=fora)
        entidade = f"Verificacao:{params.codigo}"
        fatos = [
            Fato(
                texto=f"{params.codigo} ({txt(r['tipo'])}), “{txt(r['nome'])}”: {txt(r['regra'])}",
                citacoes=[c, entidade],
                valores=[valor_citado(c, 0, "codigo", params.codigo, "codigo", entidade)],
                sinalizacoes=sinal(r["status"]),
            )
        ]
        fundamentos = dicts(r["fundamentos"])
        if not fundamentos:
            # Sem base conhecida no ano, a resposta é "não sei" (abstenção), não um fato.
            return self.resultado(
                [consulta],
                vazio_motivo=f"o grafo ainda não liga dispositivos ou interpretações a "
                f"{params.codigo} vigentes no ano-calendário {params.ano}",
            )
        for f in fundamentos:
            ref_f = f"{f['label']}:{f['id']}"
            tipo = "interpretação do escritório" if f["label"] == "Interpretacao" else "dispositivo"
            fonte = f" ({txt(f.get('fonte'))})" if f.get("fonte") else ""
            citacoes = [c, entidade, ref_f]
            status = [r["status"], f.get("status"), f.get("status_relacao")]
            if f.get("fonte_id"):
                citacoes.append(f"Fonte:{f['fonte_id']}")
                status += [f.get("status_fonte"), f.get("status_pertence")]
            fatos.append(
                Fato(
                    texto=f"Fundamenta {params.codigo}: {txt(f.get('referencia')) or ref_f}"
                    f"{fonte}, {tipo}.",
                    citacoes=citacoes,
                    valores=[valor_citado(c, 0, "codigo", params.codigo, "codigo", entidade)],
                    # Verificação, dispositivo, FUNDAMENTA, fonte e PERTENCE_A.
                    sinalizacoes=sinal(*status),
                )
            )
        return self.resultado([consulta], fatos)
