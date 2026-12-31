"""Ferramenta de completude: pendências de documento de um dossiê (gera apontamento).

Dossiê com `documentos_carregados = false` (#344: os reais pseudonimizados chegam só com a
declaração entregue) não tem pendência a listar: a resposta diz que os documentos ainda não foram
carregados, citando o dossiê. Ausente vale `true` (os sintéticos têm os documentos).
"""

from typing import Literal

from pydantic import Field, JsonValue, field_validator

from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes.ferramentas.comum import (
    MAX_NOMES,
    MAX_REFS,
    REFS_TRUNCADAS,
    Params,
    ano_lido,
    dicts,
    inteiro,
    pares,
    strs,
    txt,
    valor_citado,
)
from irpf_ai.agents.answer.routes.tools import (
    DossieLido,
    Fato,
    Ferramenta,
    ResultadoFerramenta,
    Tabela,
    fmt_int,
    lista_pt,
    plural,
)
from irpf_ai.checks.escopo import ITEM_DO_DOSSIE

# ---------------------------------------------------------------------- itens sem documento


class ParamsDossie(Params):
    dossie: str = Field(min_length=1, max_length=40)
    # "verificacoes": a pergunta é sobre as verificações do dossiê (#344). O resultado delas por
    # dossiê ainda não está no chat: só o aviso de documentos não carregados responde.
    pedido: Literal["completude", "verificacoes"] = "completude"

    @field_validator("dossie")
    @classmethod
    def _normaliza(cls, valor: str) -> str:
        return valor.strip().upper()


# O id pedido vale primeiro; se não existir, `SINT-<id>` (dossiês sintéticos de development,
# ex.: "CT-001" acha "SINT-CT-001"). A resposta sempre mostra o id encontrado.
# Nota técnica 7.1, consulta 1, com `status = 'aprovado'` em nós e relações do Grafo 1 antes de
# agregar (ADR 0002, seção 5c). Exigências condicionais ficam fora (precisam de regra própria).
CYPHER_SEM_DOCUMENTO = f"""
MATCH (d:Dossie:Contribuinte)
WHERE d.id IN [$dossie, 'SINT-' + $dossie]
WITH d ORDER BY CASE WHEN d.id = $dossie THEN 0 ELSE 1 END LIMIT 1
RETURN d.id AS dossie, d.ano_calendario AS ano_calendario,
  coalesce(d.documentos_carregados, true) AS documentos_carregados,
  COLLECT {{
    MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
    WHERE {ITEM_DO_DOSSIE}
    RETURN DISTINCT i.id AS id ORDER BY id
  }} AS itens,
  COLLECT {{
    MATCH (d)<-[:TITULAR_DE|DEPENDENTE_EM]-(:PessoaFisica)-[:POSSUI]->(i:ItemPatrimonial)
    WHERE {ITEM_DO_DOSSIE}
    MATCH (ti:TipoItem:Normativo {{codigo: i.tipo_codigo}})-[e:EXIGE]->(td:TipoDocumento:Normativo)
    WHERE e.condicao IS NULL AND e.status = 'aprovado'
      AND ti.status = 'aprovado' AND td.status = 'aprovado'
    OPTIONAL MATCH (i)<-[:REFERE_SE_A]-(doc:Documento)-[:INTEGRA]->(d)
    WHERE doc.tipo_codigo = td.codigo AND doc.ano_calendario = d.ano_calendario
    WITH i, ti, e.grupo AS grupo, collect(DISTINCT [td.codigo, td.nome]) AS aceitos,
         count(doc) AS recebidos
    WHERE recebidos = 0
    RETURN {{item_id: i.id, item: i.identificador, tipo_codigo: ti.codigo, tipo: ti.nome,
            grupo: grupo, aceitos: aceitos}} AS pendencia
  }} AS pendencias
"""


class ItensSemDocumento(Ferramenta[ParamsDossie]):
    nome = "itens_sem_documento"
    descricao = (
        "Pendências de completude de um dossiê: itens patrimoniais sem nenhum documento aceito "
        "de um grupo exigido (só exigências aprovadas e incondicionais). Parâmetro dossie."
    )
    parametros = ParamsDossie
    gera_apontamento = True
    ano = "dossie"

    async def executar(self, consultas: Consultas, params: ParamsDossie) -> ResultadoFerramenta:
        brutas, ms = await consultas.ler(CYPHER_SEM_DOCUMENTO, {"dossie": params.dossie})
        dossie = txt(brutas[0]["dossie"]) if brutas else params.dossie
        entidade_d = f"Dossie:{dossie}"
        lido = DossieLido(id=dossie, ano=ano_lido(brutas[0]["ano_calendario"])) if brutas else None
        if brutas and brutas[0].get("documentos_carregados") is False:
            return self._sem_documentos(consultas, params, brutas[0], ms, entidade_d, lido)
        linhas: list[dict[str, JsonValue]] = []
        refs: list[list[str]] = []
        derivacao = "uma linha por pendência (item e grupo), a partir de `pendencias`"
        truncado = False
        for b in brutas:
            itens = strs(b["itens"])
            pendencias = dicts(b["pendencias"])
            pendencias.sort(key=lambda p: (txt(p.get("item_id")), txt(p.get("grupo"))))
            for p in pendencias:
                linhas.append({"dossie": b["dossie"], "ano_calendario": b["ano_calendario"],
                               "n_itens": len(itens), **p})  # fmt: skip
                refs.append(
                    [entidade_d, f"ItemPatrimonial:{p['item_id']}", f"TipoItem:{p['tipo_codigo']}",
                     *(f"TipoDocumento:{a[0]}" for a in pares(p["aceitos"]))]
                )  # fmt: skip
            if not pendencias:
                # Sem pendência, a evidência é o próprio dossiê e os itens conferidos: uma
                # linha de resumo, para a contagem citada ter de onde sair.
                derivacao = "dossiê sem pendência: uma linha de resumo com os itens conferidos"
                truncado = len(itens) > MAX_REFS
                linhas.append(
                    {
                        "dossie": b["dossie"],
                        "ano_calendario": b["ano_calendario"],
                        "n_itens": len(itens),
                        "itens": list(itens[:MAX_REFS]),
                        "refs_truncadas": truncado,
                    }
                )
                refs.append([entidade_d, *(f"ItemPatrimonial:{i}" for i in itens[:MAX_REFS])])
        consulta = consultas.registrar(
            rota="ferramenta", ferramenta=self.nome, cypher=CYPHER_SEM_DOCUMENTO,
            params={"dossie": params.dossie}, linhas=linhas, refs_por_linha=refs, latency_ms=ms,
            derivacao=derivacao, truncado=truncado,
        )  # fmt: skip
        if not brutas:
            return self.resultado([consulta], vazio_motivo=f"o dossiê {dossie} não está no Grafo 2")
        if params.pedido == "verificacoes":
            return self.resultado(
                [consulta],
                vazio_motivo="o resultado das verificações por dossiê ainda não está no chat; "
                f"para a completude, pergunte o que falta no dossiê {dossie}",
            )
        c = consulta.ref
        if "item_id" not in linhas[0]:
            n_itens = inteiro(linhas[0]["n_itens"])
            fato = Fato(
                texto=f"No dossiê {dossie}, nenhum item está sem documento de um grupo "
                f"exigido ({plural(n_itens, 'item conferido', 'itens conferidos')}; exigências "
                "aprovadas e incondicionais).",
                citacoes=[c, *refs[0][: 1 + MAX_NOMES]],
                valores=[
                    valor_citado(c, 0, "dossie", dossie, "codigo", entidade_d),
                    valor_citado(c, 0, "n_itens", fmt_int(n_itens), "quantidade", entidade_d),
                ],
                sinalizacoes=[REFS_TRUNCADAS] if truncado else [],
            )
            return self.resultado([consulta], [fato], dossie=lido)
        fatos: list[Fato] = []
        tabela = Tabela(
            titulo=f"Itens sem documento no dossiê {dossie}",
            colunas=["Item", "Tipo", "Grupo", "Documentos aceitos"],
        )
        for n, (p, refs_linha) in enumerate(zip(linhas, refs, strict=True)):
            aceitos = [f"{nome} ({cod})" for cod, nome in pares(p["aceitos"])]
            # O grupo da exigência é id interno: fica na tabela, não na frase (#209).
            if len(aceitos) == 1:
                falta = f"está sem o documento exigido: {aceitos[0]}"
            else:
                falta = f"está sem documento exigido; basta um destes: {lista_pt(aceitos, 'ou')}"
            fatos.append(
                Fato(
                    texto=f"No dossiê {dossie}, o item “{txt(p['item'])}” "
                    f"({txt(p['tipo'])}) {falta}.",
                    citacoes=[c, *refs_linha],
                    valores=[
                        valor_citado(c, n, "dossie", dossie, "codigo", entidade_d),
                        *(valor_citado(c, n, "aceitos", cod, "codigo", f"TipoDocumento:{cod}")
                          for cod, _ in pares(p["aceitos"])),
                    ],
                )
            )  # fmt: skip
            tabela.linhas.append(
                [txt(p["item"]), txt(p["tipo"]), txt(p["grupo"]), lista_pt(aceitos)]
            )
            tabela.citacoes_por_linha.append([c, *refs_linha])
        return self.resultado([consulta], fatos, [tabela], dossie=lido)

    def _sem_documentos(
        self,
        consultas: Consultas,
        params: ParamsDossie,
        bruta: dict[str, JsonValue],
        ms: float,
        entidade_d: str,
        lido: DossieLido | None,
    ) -> ResultadoFerramenta:
        """Os documentos do dossiê ainda não foram carregados: a evidência é a marca do dossiê,
        e nenhum item vira pendência (#344)."""
        dossie = txt(bruta["dossie"])
        linha: dict[str, JsonValue] = {"dossie": bruta["dossie"],
                                       "ano_calendario": bruta["ano_calendario"],
                                       "documentos_carregados": False}  # fmt: skip
        consulta = consultas.registrar(
            rota="ferramenta", ferramenta=self.nome, cypher=CYPHER_SEM_DOCUMENTO,
            params={"dossie": params.dossie}, linhas=[linha], refs_por_linha=[[entidade_d]],
            latency_ms=ms,
            derivacao="documentos do dossiê ainda não carregados (`documentos_carregados` falso): "
            "uma linha de aviso, sem pendências",
        )  # fmt: skip
        if params.pedido == "verificacoes":
            depois = "as verificações de completude e de consistência só podem rodar"
        else:
            depois = "a completude (itens sem documento exigido) só pode ser avaliada"
        fato = Fato(
            texto=f"Os documentos do dossiê {dossie} ainda não foram carregados: {depois} "
            "depois dessa carga.",
            citacoes=[consulta.ref, entidade_d],
            valores=[valor_citado(consulta.ref, 0, "dossie", dossie, "codigo", entidade_d)],
            # Aviso do código: o resumo do modelo, que abriria a resposta, poderia afirmar a falta
            # de um documento que só não foi carregado.
            explicavel=False,
        )
        return self.resultado([consulta], [fato], dossie=lido)
