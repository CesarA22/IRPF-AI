"""Extração → Grafo 2 (#91, ADR 0009). Determinístico, sem LLM.

- Só ``status == "ok"`` gera fatos: ``(Dossie)-[:CONTEM]->(FatoFiscal {fonte_dado:
  'documento'})-[:EXTRAIDO_DE]->(Documento)``. ``revisao`` só atualiza o ``:Documento`` (e
  retira os fatos de uma extração anterior do mesmo documento).
- Pessoa fora do dossiê: o pseudônimo do beneficiário, do pagador ou do contribuinte precisa
  ser do titular ou de um dependente do dossiê que o documento ``INTEGRA``; senão, revisão.
- Proveniência sem texto: o ``EXTRAIDO_DE`` leva campo, página, confiança e o hash do trecho,
  nunca o trecho. Linhas de identificação, de recibo e de conta trazem nome ou dado bancário,
  e nome de pessoa não entra no grafo; o texto (já pseudonimizado) fica no Postgres.
- Dono ``carga = 'extrator'`` e ``escopo_carga = <hash do documento>`` nos fatos: a nova
  extração do mesmo documento substitui os fatos dele, e nada de outra carga é tocado.
- ``:Documento``: só ``SET +=`` de ``tipo_extraido``, ``extracao_*`` e ``extraido_em``; o
  ``tipo_codigo`` é do Classificador (ADR 0008).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from irpf_ai.agents.extrator.modelos import Campo, Extracao
from irpf_ai.core.security import resta_cpf_em_claro
from irpf_ai.graph.membros import Membros
from irpf_ai.pipelines.carga import Comando, No, Rel, comandos_merge, plano

DONO = "extrator"
VERSAO_MAPEAMENTO = "1"
FONTE_DADO = "documento"
_PSEUDONIMO = 64  # tamanho do HMAC em hex

# Campo de pessoa que precisa ser membro do dossiê, por tipo.
PESSOAS: dict[str, tuple[str, ...]] = {
    "TD-INFORME-RENDIMENTOS-PJ": ("beneficiario",),
    "TD-INFORME-FINANCEIRO": ("beneficiario",),
    "TD-RECIBO-DESPESA-DEDUTIVEL": ("pagador", "beneficiario"),
    "TD-DARF": ("contribuinte",),
}


class PiiNoGrafoError(ValueError):
    """Sobrou CPF em claro num texto que iria para o grafo. A mensagem não traz o valor."""


@dataclass(frozen=True)
class _Fato:
    chave: str
    natureza: str
    valor: str  # campo do valor
    imposto: str | None = None
    codigo: str | None = None
    contraparte: str | None = None  # campo do CNPJ
    extras: tuple[str, ...] = ()  # campos copiados como propriedade


_FATOS: dict[str, tuple[_Fato, ...]] = {
    "TD-INFORME-RENDIMENTOS-PJ": (
        _Fato("rendimento_tributavel_pj", "rendimento_tributavel_pj", "rendimentos_tributaveis",
              imposto="imposto_retido", contraparte="fonte_cnpj",
              extras=("contribuicao_previdenciaria", "previdencia_complementar",
                      "pensao_alimenticia")),
        _Fato("lucros_dividendos", "lucros_dividendos", "lucros_dividendos",
              contraparte="fonte_cnpj"),
        _Fato("decimo_terceiro", "rendimento_exclusivo", "decimo_terceiro",
              imposto="irrf_decimo_terceiro", codigo="13o", contraparte="fonte_cnpj"),
    ),
    "TD-INFORME-FINANCEIRO": (
        _Fato("rendimento_isento", "rendimento_isento", "rendimentos_isentos",
              contraparte="fonte_cnpj"),
        _Fato("rendimento_exclusivo", "rendimento_exclusivo", "rendimentos_exclusivos",
              imposto="irrf", contraparte="fonte_cnpj"),
    ),
    "TD-DARF": (
        _Fato("darf", "imposto_pago_darf", "valor_total", codigo="codigo_receita",
              extras=("valor_principal", "multa", "juros", "data_vencimento")),
    ),
    "TD-RECIBO-DESPESA-DEDUTIVEL": (
        _Fato("recibo", "pagamento_dedutivel", "valor", contraparte="prestador"),
    ),
}  # fmt: skip


@dataclass(frozen=True)
class FatosMapeados:
    documento: str  # hash
    dossie: str | None
    status: str
    nos: list[No]  # FatoFiscal
    rels: list[Rel]  # CONTEM e EXTRAIDO_DE
    contrapartes: list[dict[str, str]]  # {fato, cnpj}: só liga a PessoaJuridica existente
    documento_props: dict[str, Any]
    versao_carga: str


def _pseudonimo(valor: object) -> str | None:
    texto = str(valor) if valor is not None else ""
    return texto if len(texto) == _PSEUDONIMO else None


def fora_do_dossie(ext: Extracao, membros: Membros) -> bool:
    """Algum pseudônimo de pessoa da extração não é do titular nem de um dependente?"""
    for nome in PESSOAS.get(str(ext.tipo_codigo), ()):
        pseudonimo = _pseudonimo(ext.valor(nome))
        if pseudonimo is not None and pseudonimo not in membros.pseudonimos:
            return True
    return False


def _numero(v: object) -> float | None:
    return float(v) if isinstance(v, Decimal) else None


def _proveniencia(campos: list[tuple[str, Campo]]) -> dict[str, Any]:
    principal = campos[0][1]
    return {
        "campo": campos[0][0],
        "pagina": principal.pagina,
        "confianca": min(c.confianca for _, c in campos),
        "campos": [n for n, _ in campos],
        "paginas": [c.pagina for _, c in campos],
        "confiancas": [c.confianca for _, c in campos],
        "trechos_sha256": [hashlib.sha256(c.trecho.encode()).hexdigest() for _, c in campos],
    }


def _valor_grafo(v: object) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, date):
        return v.isoformat()
    return v


def _fato(
    ext: Extracao, f: _Fato, base: str, documento: str, membros: Membros
) -> tuple[No, dict[str, Any], str | None]:
    usados = [(f.valor, ext.campos[f.valor])]
    props: dict[str, Any] = {
        "id": f"{base}/{f.chave}",
        "natureza": f.natureza,
        "valor": _numero(ext.valor(f.valor)),
        "fonte_dado": FONTE_DADO,
        "escopo_carga": documento,
        "sintetico": membros.sintetico,
    }
    if f.imposto and f.imposto in ext.campos:
        props["imposto"] = _numero(ext.valor(f.imposto))
        usados.append((f.imposto, ext.campos[f.imposto]))
    if f.codigo:
        props["codigo"] = ext.valor(f.codigo) if f.codigo in ext.campos else f.codigo
        if f.codigo in ext.campos:
            usados.append((f.codigo, ext.campos[f.codigo]))
    for nome in f.extras:
        if nome in ext.campos:
            props[nome] = _valor_grafo(ext.valor(nome))
            usados.append((nome, ext.campos[nome]))
    if (ano := ext.valor("ano_calendario")) is not None:
        props["ano_calendario"] = ano
    if ext.tipo_codigo == "TD-DARF":
        periodo = ext.valor("periodo_apuracao")
        if isinstance(periodo, date):
            props["periodo"] = f"{periodo.year:04d}-{periodo.month:02d}"
        props["data_pagamento"] = _valor_grafo(ext.valor("data_arrecadacao"))
    if ext.tipo_codigo == "TD-RECIBO-DESPESA-DEDUTIVEL":
        props["especie"] = ext.valor("natureza")
        props["data_pagamento"] = _valor_grafo(ext.valor("data"))
        props["beneficiario_pseudonimo"] = _pseudonimo(ext.valor("beneficiario"))
        props["prestador_pseudonimo"] = _pseudonimo(ext.valor("prestador"))
    cnpj = None
    if f.contraparte and (bruto := ext.valor(f.contraparte)) is not None:
        cnpj = str(bruto) if len(str(bruto)) == 14 else None
        props["contraparte_cnpj"] = cnpj
    no = No("FatoFiscal", props["id"], {k: v for k, v in props.items() if v is not None})
    return no, _proveniencia(usados), cnpj


def _versao(conteudo: list[Any]) -> str:
    bruto = json.dumps([VERSAO_MAPEAMENTO, conteudo], sort_keys=True, default=str)
    return "extr-" + hashlib.sha256(bruto.encode()).hexdigest()[:12]


def _sem_pii(valores: list[Any]) -> None:
    for v in valores:
        textos = v if isinstance(v, list) else [v]
        if any(isinstance(t, str) and resta_cpf_em_claro(t) for t in textos):
            raise PiiNoGrafoError("CPF em claro num valor que iria para o grafo")


def mapear(ext: Extracao, *, documento: str, membros: Membros | None) -> FatosMapeados:
    """Fatos e propriedades do ``:Documento``. Aborta (``PiiNoGrafoError``) antes de qualquer
    escrita se sobrar CPF em claro em algo que iria para o grafo."""
    nos: list[No] = []
    rels: list[Rel] = []
    contrapartes: list[dict[str, str]] = []
    if ext.status == "ok" and membros is not None and ext.tipo_codigo is not None:
        base = f"{membros.dossie}/documento/{documento[:16]}"
        for f in _FATOS.get(ext.tipo_codigo, ()):
            valor = ext.valor(f.valor)
            if not isinstance(valor, Decimal) or valor <= 0:
                continue  # fato zerado ou ausente não vira nó
            no, proveniencia, cnpj = _fato(ext, f, base, documento, membros)
            nos.append(no)
            fato = ("FatoFiscal", str(no.chave))
            rels += [
                Rel("CONTEM", ("Dossie", membros.dossie), fato),
                Rel("EXTRAIDO_DE", fato, ("Documento", documento), proveniencia),
            ]
            if cnpj:
                contrapartes.append({"fato": str(no.chave), "cnpj": cnpj})
    conteudo: list[Any] = [[n.chave, dict(n.props)] for n in nos]
    conteudo += [[r.tipo, r.de, r.para, dict(r.props)] for r in rels]
    conteudo += [ext.tipo_codigo, ext.status, ext.motivos, ext.metodo]
    versao = _versao(conteudo)
    documento_props: dict[str, Any] = {
        "tipo_extraido": ext.tipo_codigo,
        "extracao_status": ext.status,
        "extracao_motivos": list(ext.motivos),
        "extracao_metodo": ext.metodo,
        "extracao_versao": versao,
    }
    _sem_pii([*documento_props.values(), *(v for n in nos for v in n.props.values())])
    return FatosMapeados(
        documento=documento,
        dossie=membros.dossie if membros else None,
        status=ext.status,
        nos=nos,
        rels=rels,
        contrapartes=contrapartes,
        documento_props=documento_props,
        versao_carga=versao,
    )


def _guarda(cypher: str, params: dict[str, Any], alvo: str) -> Comando:
    return Comando(cypher, {**params, "alvo": alvo}, guarda=True)


def plano_extracao(m: FatosMapeados, ambiente: str) -> dict[str, Any]:
    """Uma transação: guardas, o ``:Documento``, os fatos, as contrapartes e a varredura."""
    escopo = {"documento": m.documento, "dono": DONO}
    antes = [
        _guarda(
            "OPTIONAL MATCH (n:Documento {hash: $documento}) "
            "RETURN CASE WHEN n IS NULL THEN 1 ELSE 0 END AS colisoes",
            {"documento": m.documento},
            "Documento ausente no grafo",
        ),
        _guarda(
            "UNWIND $ids AS i MATCH (n:FatoFiscal {id: i}) "
            "WHERE coalesce(n.carga, '') <> $dono OR coalesce(n.escopo_carga, '') <> $documento "
            "RETURN count(n) AS colisoes",
            {**escopo, "ids": [n.chave for n in m.nos]},
            "FatoFiscal de outra carga",
        ),
    ]
    comandos = [
        Comando(
            "MATCH (n:Documento {hash: $documento}) SET n += $props, n.extraido_em = datetime()",
            {"documento": m.documento, "props": m.documento_props},
        ),
    ]
    if m.nos and m.dossie is not None:
        comandos += comandos_merge(
            m.nos,
            m.rels,
            extras={"carga": DONO},
            externos=[("Dossie", m.dossie), ("Documento", m.documento)],
            dono=DONO,
        )
        comandos.append(
            Comando(
                "UNWIND $linhas AS l MATCH (f:FatoFiscal {id: l.fato}) "
                "MATCH (p:PessoaJuridica {cnpj: l.cnpj}) "
                "MERGE (f)-[r:CONTRAPARTE {carga: $dono}]->(p) SET r.versao_carga = $versao_carga",
                {"linhas": m.contrapartes, "dono": DONO},
            )
        )
    varredura = [
        Comando(
            "MATCH (n:FatoFiscal {carga: $dono, escopo_carga: $documento}) "
            "WHERE NOT n.id IN $ids DETACH DELETE n",
            {**escopo, "ids": [n.chave for n in m.nos]},
        ),
        Comando(
            "MATCH (:FatoFiscal {carga: $dono, escopo_carga: $documento})-[r {carga: $dono}]-() "
            "WHERE r.versao_carga <> $versao_carga WITH DISTINCT r DELETE r",
            dict(escopo),
        ),
    ]
    return plano(
        comandos,
        ambiente=ambiente,
        versao_carga=m.versao_carga,
        controle=f"{DONO}:{m.documento[:16]}",
        varredura=varredura,
        antes=antes,
    )


ExecutarPlano = Callable[[dict[str, Any]], Any]
