"""Ferramenta de completude: pendências de documento de um dossiê (gera apontamento)."""

from pydantic import Field, JsonValue, field_validator

from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes.ferramentas.comum import (
    Params,
    dicts,
    inteiro,
    pares,
    txt,
    valor_citado,
)
from irpf_ai.agents.answer.routes.tools import (
    Fato,
    Ferramenta,
    ResultadoFerramenta,
    Tabela,
    fmt_int,
    lista_pt,
    plural,
)

# ---------------------------------------------------------------------- itens sem documento


class ParamsDossie(Params):
    dossie: str = Field(min_length=1, max_length=40)

    @field_validator("dossie")
    @classmethod
    def _normaliza(cls, valor: str) -> str:
        return valor.strip().upper()


# Nota técnica 7.1, consulta 1, com `status = 'aprovado'` em nós e relações do Grafo 1 antes de
# agregar (ADR 0002, seção 5c). Exigências condicionais ficam fora (precisam de regra própria).
CYPHER_SEM_DOCUMENTO = """
MATCH (d:Dossie:Contribuinte {id: $dossie})
RETURN d.id AS dossie, d.ano_calendario AS ano_calendario,
  size(COLLECT {
    MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
    RETURN DISTINCT i.id
  }) AS n_itens,
  COLLECT {
    MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
    MATCH (ti:TipoItem:Normativo {codigo: i.tipo_codigo})-[e:EXIGE]->(td:TipoDocumento:Normativo)
    WHERE e.condicao IS NULL AND e.status = 'aprovado'
      AND ti.status = 'aprovado' AND td.status = 'aprovado'
    OPTIONAL MATCH (i)<-[:REFERE_SE_A]-(doc:Documento)-[:INTEGRA]->(d)
    WHERE doc.tipo_codigo = td.codigo AND doc.ano_calendario = d.ano_calendario
    WITH i, ti, e.grupo AS grupo, collect(DISTINCT [td.codigo, td.nome]) AS aceitos,
         count(doc) AS recebidos
    WHERE recebidos = 0
    RETURN {item_id: i.id, item: i.identificador, tipo_codigo: ti.codigo, tipo: ti.nome,
            grupo: grupo, aceitos: aceitos} AS pendencia
  } AS pendencias
"""


class ItensSemDocumento(Ferramenta[ParamsDossie]):
    nome = "itens_sem_documento"
    descricao = (
        "Pendências de completude de um dossiê: itens patrimoniais sem nenhum documento aceito "
        "de um grupo exigido (só exigências aprovadas e incondicionais). Parâmetro dossie."
    )
    parametros = ParamsDossie
    gera_apontamento = True

    async def executar(self, consultas: Consultas, params: ParamsDossie) -> ResultadoFerramenta:
        brutas, ms = await consultas.ler(CYPHER_SEM_DOCUMENTO, params.model_dump())
        linhas: list[dict[str, JsonValue]] = []
        for b in brutas:
            pendencias = dicts(b["pendencias"])
            pendencias.sort(key=lambda p: (txt(p.get("item_id")), txt(p.get("grupo"))))
            linhas.extend({"dossie": b["dossie"], "n_itens": b["n_itens"], **p} for p in pendencias)
        refs = [
            [f"Dossie:{params.dossie}", f"ItemPatrimonial:{p['item_id']}",
             f"TipoItem:{p['tipo_codigo']}",
             *(f"TipoDocumento:{a[0]}" for a in pares(p["aceitos"]))]
            for p in linhas
        ]  # fmt: skip
        consulta = consultas.registrar(
            rota="ferramenta", ferramenta=self.nome, cypher=CYPHER_SEM_DOCUMENTO,
            params=params.model_dump(), linhas=linhas, refs_por_linha=refs, latency_ms=ms,
            derivacao="uma linha por pendência (item e grupo), a partir de `pendencias`",
        )  # fmt: skip
        if not brutas:
            return self.resultado(
                [consulta], vazio_motivo=f"o dossiê {params.dossie} não está no Grafo 2"
            )
        c = consulta.ref
        entidade_d = f"Dossie:{params.dossie}"
        n_itens = inteiro(brutas[0]["n_itens"])
        if not linhas:
            fato = Fato(
                texto=f"No dossiê {params.dossie}, nenhum dos {plural(n_itens, 'item', 'itens')} "
                "está sem documento de um grupo exigido (exigências aprovadas e "
                "incondicionais).",
                citacoes=[c, entidade_d],
                valores=[
                    valor_citado(c, None, "params.dossie", params.dossie, "codigo", entidade_d),
                    valor_citado(c, None, "n_itens", fmt_int(n_itens), "quantidade", entidade_d),
                ],
            )
            return self.resultado([consulta], [fato])
        fatos: list[Fato] = []
        tabela = Tabela(
            titulo=f"Itens sem documento no dossiê {params.dossie}",
            colunas=["Item", "Tipo", "Grupo", "Documentos aceitos"],
        )
        for n, (p, refs_linha) in enumerate(zip(linhas, refs, strict=True)):
            aceitos = [f"{nome} ({cod})" for cod, nome in pares(p["aceitos"])]
            fatos.append(
                Fato(
                    texto=f"No dossiê {params.dossie}, o item «{txt(p['item'])}» "
                    f"({txt(p['tipo'])}) está sem documento do grupo {txt(p['grupo'])}; "
                    f"aceitos: {lista_pt(aceitos)}.",
                    citacoes=[c, *refs_linha],
                    valores=[
                        valor_citado(c, n, "dossie", params.dossie, "codigo", entidade_d),
                        *(valor_citado(c, n, "aceitos", cod, "codigo", f"TipoDocumento:{cod}")
                          for cod, _ in pares(p["aceitos"])),
                    ],
                )
            )  # fmt: skip
            tabela.linhas.append(
                [txt(p["item"]), txt(p["tipo"]), txt(p["grupo"]), lista_pt(aceitos)]
            )
            tabela.citacoes_por_linha.append([c, *refs_linha])
        return self.resultado([consulta], fatos, [tabela])
