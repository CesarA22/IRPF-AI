"""Extração → Grafo 2 (#91, ADR 0009). Determinístico, sem LLM.

- Só ``status == "ok"`` gera fatos: ``(Dossie)-[:CONTEM]->(FatoFiscal {fonte_dado:
  'documento'})-[:EXTRAIDO_DE]->(Documento)``. ``revisao`` só atualiza o ``:Documento`` (e
  retira os fatos de uma extração anterior do mesmo documento).
- Pessoa fora do dossiê: o beneficiário, o pagador ou o contribuinte precisa ser um
  pseudônimo do titular ou de um dependente do dossiê que o documento ``INTEGRA``; sem essa
  comprovação (CNPJ no contribuinte do DARF, por exemplo), revisão.
- Ano divergente (decisão do Maestro): se o ano do documento difere do dossiê, o ``:Documento``
  entra com o ano dele e ``divergencia_periodo = true`` (para a V11), sem nenhum fato.
- Proveniência sem texto: o ``EXTRAIDO_DE`` leva campo, página, confiança e o hash do trecho,
  nunca o trecho. Linhas de identificação, de recibo e de conta trazem nome ou dado bancário,
  e nome de pessoa não entra no grafo; o texto (já pseudonimizado) fica no Postgres.
- Dono ``carga = 'extrator'`` e ``escopo_carga = <hash do documento>`` nos fatos: a nova
  extração do mesmo documento substitui os fatos dele, e nada de outra carga é tocado.
- ``:Documento``: só ``SET +=`` de ``tipo_extraido``, ``extracao_*`` e ``extraido_em``; o
  ``tipo_codigo`` é do Classificador (ADR 0008).
- Campos do documento (#222): a ata de lucros não é um fato, e a empresa, a data e o período dela
  ficam no próprio ``:Documento``, com página, confiança e hash do trecho. Vão também em
  ``revisao``, só os lidos com confiança. O CNPJ é uma leitura: não vira ``EMITIDO_POR``.
- Saldos do informe financeiro (parte 3c): ``Saldo`` com ``fonte_dado = 'documento'``, ligado
  ao ``ItemPatrimonial`` só por casamento estrito (``saldos.py``, ADR 0009 item 9).
- Autoria conferida também NA transação: se outra carga especializada assumiu o documento
  depois da leitura, a guarda aborta antes de gravar fatos ou saldos.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, LiteralString

from irpf_ai.agents.extrator import ata_lucros
from irpf_ai.agents.extrator.modelos import LIMIAR_CONFIANCA, Campo, Extracao
from irpf_ai.agents.extrator.saldos import ItemDoDossie, SaldoLido, saldos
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
    "TD-RELATORIO-FONTES-PAGADORAS": ("beneficiario",),
    "TD-RELACAO-DARFS": ("contribuinte",),
}
# Campos que ficam no próprio :Documento, por tipo (#222).
CAMPOS_DO_DOCUMENTO: dict[str, tuple[str, ...]] = {
    ata_lucros.TIPO: tuple(ata_lucros.Esquema.model_fields),
}
FONTE_DADO_ECAC = "ecac"  # o "esperado" das consultas do e-CAC (#132), para o Verificador
# Tipos cujo fato é do beneficiário conferido nos membros (#132): o fato fica ligado a ele por
# (FatoFiscal)-[:BENEFICIARIO]->(PessoaFisica), a mesma direção do #11, para o Verificador
# separar o rendimento do titular e o de cada dependente. O DARF (contribuinte) fica de fora.
BENEFICIARIO_DO_FATO: dict[str, str] = {
    "TD-INFORME-RENDIMENTOS-PJ": "beneficiario",
    "TD-INFORME-FINANCEIRO": "beneficiario",
    "TD-RELATORIO-FONTES-PAGADORAS": "beneficiario",
}


# O documento já foi lido por outra carga especializada (a declaração, #113, ou uma leitura
# antiga sem autor)? Então o Extrator não gera fatos dele nem troca o tipo.
TIPO_ALHEIO: LiteralString = """
MATCH (n:Documento {hash: $hash})
RETURN n.tipo_extraido IS NOT NULL AND coalesce(n.tipo_extraido_por, '') <> $dono AS alheio
"""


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
    extras: tuple[tuple[str, str], ...] = ()  # (campo, propriedade) copiados
    periodo: str | None = None  # campo da data do período de apuração (vira AAAA-MM)
    pagamento: str | None = None  # campo da data de pagamento
    fonte_dado: str = FONTE_DADO


# Sufixo do fato do 13º de uma linha do relatório de fontes do e-CAC: ``linha-NN`` é o
# rendimento tributável e ``linha-NN-13o`` o 13º da mesma fonte (o checklist junta os dois).
SUFIXO_13O = "-13o"


def _extras(*nomes: str) -> tuple[tuple[str, str], ...]:
    return tuple((n, n) for n in nomes)


_FATOS: dict[str, tuple[_Fato, ...]] = {
    "TD-INFORME-RENDIMENTOS-PJ": (
        _Fato("rendimento_tributavel_pj", "rendimento_tributavel_pj", "rendimentos_tributaveis",
              imposto="imposto_retido", contraparte="fonte_cnpj",
              extras=_extras("contribuicao_previdenciaria", "previdencia_complementar",
                             "pensao_alimenticia")),
        _Fato("lucros_dividendos", "lucros_dividendos", "lucros_dividendos",
              contraparte="fonte_cnpj"),
        # 13º e PLR: rendimento_exclusivo_pj, comparável com o relatório do e-CAC (V08)
        _Fato("decimo_terceiro", "rendimento_exclusivo_pj", "decimo_terceiro",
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
              periodo="periodo_apuracao", pagamento="data_arrecadacao",
              extras=_extras("valor_principal", "multa", "juros", "data_vencimento")),
    ),
    "TD-RECIBO-DESPESA-DEDUTIVEL": (
        _Fato("recibo", "pagamento_dedutivel", "valor", contraparte="prestador"),
    ),
}  # fmt: skip


def _fatos_ecac(ext: Extracao) -> tuple[_Fato, ...]:
    """Uma linha do e-CAC, um fato "esperado" (``fonte_dado = 'ecac'``), com id ``linha-NN``."""
    from irpf_ai.agents.extrator import ecac_darfs, ecac_fontes

    fatos: list[_Fato] = []
    if ext.tipo_codigo == ecac_fontes.TIPO:
        for n in ecac_fontes.linhas_de(ext):
            fatos += [
                _Fato(f"linha-{n}", "rendimento_tributavel_pj", f"rendimento:{n}",
                      imposto=f"irrf:{n}", contraparte=f"fonte_cnpj:{n}",
                      fonte_dado=FONTE_DADO_ECAC),
                _Fato(f"linha-{n}{SUFIXO_13O}", "rendimento_exclusivo_pj", f"decimo_terceiro:{n}",
                      imposto=f"irrf_decimo_terceiro:{n}", codigo="13o",
                      contraparte=f"fonte_cnpj:{n}", fonte_dado=FONTE_DADO_ECAC),
            ]  # fmt: skip
    elif ext.tipo_codigo == ecac_darfs.TIPO:
        for n in ecac_darfs.linhas_de(ext):
            fatos.append(
                _Fato(f"linha-{n}", "imposto_pago_darf", f"valor_total:{n}",
                      codigo=f"codigo_receita:{n}", periodo=f"periodo_apuracao:{n}",
                      pagamento=f"data_arrecadacao:{n}",
                      extras=((f"numero_documento:{n}", "numero_documento"),),
                      fonte_dado=FONTE_DADO_ECAC)
            )  # fmt: skip
    return tuple(fatos)


def fatos_do_tipo(ext: Extracao) -> tuple[_Fato, ...]:
    return _FATOS.get(str(ext.tipo_codigo)) or _fatos_ecac(ext)


@dataclass(frozen=True)
class FatosMapeados:
    documento: str  # hash
    dossie: str | None
    status: str
    nos: list[No]  # FatoFiscal e Saldo
    rels: list[Rel]  # CONTEM, EXTRAIDO_DE, TEM_SALDO e REFERE_SE_A
    contrapartes: list[dict[str, str]]  # {fato, cnpj}: só liga a PessoaJuridica existente
    documento_props: dict[str, Any]
    tipo_extraido: str | None  # None: o Extrator não reconheceu o layout
    versao_carga: str
    itens: tuple[str, ...] = ()  # ItemPatrimonial casados com saldos (pontas externas)
    # {fato, pseudonimo}: o beneficiário conferido nos membros (só liga a membro do dossiê)
    beneficiarios: list[dict[str, str]] = field(default_factory=list)
    # os CAMPOS_DO_DOCUMENTO: vão ao :Documento só se ele não é de outra carga especializada
    campos_documento: dict[str, Any] = field(default_factory=dict)


def _pseudonimo(valor: object) -> str | None:
    texto = str(valor) if valor is not None else ""
    return texto if len(texto) == _PSEUDONIMO else None


def fora_do_dossie(ext: Extracao, membros: Membros) -> bool:
    """Algum papel de pessoa do tipo NÃO é comprovadamente do titular ou de um dependente?
    Comprovar exige um pseudônimo presente nos membros: CNPJ ou ausência não comprovam."""
    for nome in PESSOAS.get(str(ext.tipo_codigo), ()):
        pseudonimo = _pseudonimo(ext.valor(nome))
        if pseudonimo is None or pseudonimo not in membros.pseudonimos:
            return True
    return False


def ano_do_documento(ext: Extracao) -> int | None:
    """O ano-calendário que o próprio documento traz: o do informe, o do período de apuração
    do DARF ou o da data do recibo."""
    ano = ext.valor("ano_calendario")
    if isinstance(ano, int):
        return ano
    for nome in ("periodo_apuracao", "data"):
        if isinstance(d := ext.valor(nome), date):
            return d.year
    return None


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


def _campos_do_documento(ext: Extracao) -> dict[str, Any]:
    """Os campos do tipo que ficam no ``:Documento``, os lidos com confiança, e a proveniência
    deles. O resto vai nulo, para apagar o de uma leitura anterior, mesmo que de outro tipo."""
    props: dict[str, Any] = {n: None for nomes in CAMPOS_DO_DOCUMENTO.values() for n in nomes}
    lidos = [
        (n, ext.campos[n])
        for n in CAMPOS_DO_DOCUMENTO.get(str(ext.tipo_codigo), ())
        if n in ext.campos and ext.campos[n].confianca >= LIMIAR_CONFIANCA
    ]
    origem = _proveniencia(lidos) if lidos else {}
    props |= {n: _valor_grafo(c.valor) for n, c in lidos}
    for lista in ("campos", "paginas", "confiancas", "trechos_sha256"):
        props[f"extracao_{lista}"] = origem.get(lista)
    return props


def _fato(
    ext: Extracao, f: _Fato, base: str, documento: str, membros: Membros
) -> tuple[No, dict[str, Any], str | None]:
    usados = [(f.valor, ext.campos[f.valor])]  # o valor principal fica na primeira posição

    def usar(nome: str) -> None:
        if nome in ext.campos and all(n != nome for n, _ in usados):
            usados.append((nome, ext.campos[nome]))

    props: dict[str, Any] = {
        "id": f"{base}/{f.chave}",
        "natureza": f.natureza,
        "valor": _numero(ext.valor(f.valor)),
        "fonte_dado": f.fonte_dado,
        "escopo_carga": documento,
        "sintetico": membros.sintetico,
    }
    if f.imposto and f.imposto in ext.campos:
        props["imposto"] = _numero(ext.valor(f.imposto))
        usar(f.imposto)
    if f.codigo:
        props["codigo"] = ext.valor(f.codigo) if f.codigo in ext.campos else f.codigo
        usar(f.codigo)
    for nome, prop in f.extras:
        if nome in ext.campos:
            props[prop] = _valor_grafo(ext.valor(nome))
            usar(nome)
    if (ano := ext.valor("ano_calendario")) is not None:
        props["ano_calendario"] = ano
        usar("ano_calendario")
    if f.periodo and isinstance(periodo := ext.valor(f.periodo), date):
        props["periodo"] = f"{periodo.year:04d}-{periodo.month:02d}"
        usar(f.periodo)
    if f.pagamento and f.pagamento in ext.campos:
        props["data_pagamento"] = _valor_grafo(ext.valor(f.pagamento))
        usar(f.pagamento)
    if ext.tipo_codigo == "TD-RECIBO-DESPESA-DEDUTIVEL":
        props["especie"] = ext.valor("natureza")
        props["data_pagamento"] = _valor_grafo(ext.valor("data"))
        props["beneficiario_pseudonimo"] = _pseudonimo(ext.valor("beneficiario"))
        props["prestador_pseudonimo"] = _pseudonimo(ext.valor("prestador"))
        for nome in ("natureza", "data", "beneficiario", "prestador"):
            usar(nome)
    for nome in PESSOAS.get(str(ext.tipo_codigo), ()):  # a pessoa conferida nos membros
        usar(nome)
    cnpj = None
    if f.contraparte and (bruto := ext.valor(f.contraparte)) is not None:
        cnpj = str(bruto) if len(str(bruto)) == 14 else None
        props["contraparte_cnpj"] = cnpj
        usar(f.contraparte)
    no = No("FatoFiscal", props["id"], {k: v for k, v in props.items() if v is not None})
    return no, _proveniencia(usados), cnpj


def _saldo(ext: Extracao, s: SaldoLido, base: str, documento: str, membros: Membros) -> No:
    props: dict[str, Any] = {
        "id": f"{base}/saldo/{s.produto}/{s.data}",
        "data": s.data,
        "valor": float(s.valor),
        "moeda": "BRL",
        "base": s.base,
        "fonte_dado": FONTE_DADO,
        "produto": s.produto,
        "casamento": s.casamento,
        "ano_calendario": ext.valor("ano_calendario"),
        "escopo_carga": documento,
        "sintetico": membros.sintetico,
    }
    return No("Saldo", props["id"], {k: v for k, v in props.items() if v is not None})


def _versao(conteudo: list[Any]) -> str:
    bruto = json.dumps([VERSAO_MAPEAMENTO, conteudo], sort_keys=True, default=str)
    return "extr-" + hashlib.sha256(bruto.encode()).hexdigest()[:12]


def _sem_pii(valores: list[Any]) -> None:
    for v in valores:
        textos = v if isinstance(v, list) else [v]
        if any(isinstance(t, str) and resta_cpf_em_claro(t) for t in textos):
            raise PiiNoGrafoError("CPF em claro num valor que iria para o grafo")


def divergencia_periodo(ext: Extracao, membros: Membros | None) -> bool | None:
    """O ano do documento difere do ano-calendário do dossiê? ``None`` se não dá para saber."""
    ano = ano_do_documento(ext)
    if ano is None or membros is None or membros.ano_calendario is None:
        return None
    return ano != membros.ano_calendario


def mapear(
    ext: Extracao,
    *,
    documento: str,
    membros: Membros | None,
    itens: tuple[ItemDoDossie, ...] = (),
) -> FatosMapeados:
    """Fatos, saldos e propriedades do ``:Documento``. Aborta (``PiiNoGrafoError``) antes de
    qualquer escrita se sobrar CPF em claro em algo que iria para o grafo. Documento de outro
    ano (``divergencia_periodo``) não gera fato nem saldo no dossiê. ``itens``: os bens do
    BENEFICIÁRIO do informe (``ITENS_DO_BENEFICIARIO``), para o casamento dos saldos do
    informe financeiro; o bem de outro membro do dossiê nunca recebe o saldo."""
    nos: list[No] = []
    rels: list[Rel] = []
    contrapartes: list[dict[str, str]] = []
    beneficiarios: list[dict[str, str]] = []
    casados: list[str] = []
    divergente = divergencia_periodo(ext, membros) if ext.status == "ok" else None
    if (
        ext.status == "ok"
        and membros is not None
        and ext.tipo_codigo is not None
        and not divergente
    ):
        base = f"{membros.dossie}/documento/{documento[:16]}"
        for f in fatos_do_tipo(ext):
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
        campo = BENEFICIARIO_DO_FATO.get(str(ext.tipo_codigo))
        beneficiario = _pseudonimo(ext.valor(campo)) if campo else None
        if beneficiario is not None and beneficiario in membros.pseudonimos:
            beneficiarios = [
                {"fato": str(n.chave), "pseudonimo": beneficiario}
                for n in nos
                if n.label == "FatoFiscal"
            ]
        for s in saldos(ext, itens):
            no = _saldo(ext, s, base, documento, membros)
            nos.append(no)
            ref = ("Saldo", str(no.chave))
            usados = [(pub, ext.campos[n]) for pub, n in s.campos if n in ext.campos]
            rels.append(Rel("EXTRAIDO_DE", ref, ("Documento", documento), _proveniencia(usados)))
            if s.item is not None:
                rels.append(Rel("TEM_SALDO", ("ItemPatrimonial", s.item), ref))
                casados.append(s.item)
        for item in dict.fromkeys(casados):  # o informe atualiza o item (o que a V02 lê)
            rels.append(Rel("REFERE_SE_A", ("Documento", documento), ("ItemPatrimonial", item)))
    conteudo: list[Any] = [[n.chave, dict(n.props)] for n in nos]
    conteudo += [[r.tipo, r.de, r.para, dict(r.props)] for r in rels]
    conteudo += [["BENEFICIARIO", b["fato"], b["pseudonimo"]] for b in beneficiarios]
    conteudo += [ext.tipo_codigo, ext.status, ext.motivos, ext.metodo]
    campos_documento = _campos_do_documento(ext)
    if any(v is not None for v in campos_documento.values()):
        conteudo.append(campos_documento)
    versao = _versao(conteudo)
    documento_props: dict[str, Any] = {
        "extracao_status": ext.status,
        "extracao_motivos": list(ext.motivos),
        "extracao_metodo": ext.metodo,
        "extracao_versao": versao,
    }
    if divergente is not None:  # ``SET +=`` com null apagaria o que outra carga gravou
        documento_props["divergencia_periodo"] = divergente
        documento_props["ano_calendario"] = ano_do_documento(ext)
    _sem_pii([*documento_props.values(), *campos_documento.values(),
              *(v for n in nos for v in n.props.values())])  # fmt: skip
    return FatosMapeados(
        documento=documento,
        dossie=membros.dossie if membros else None,
        status=ext.status,
        nos=nos,
        rels=rels,
        contrapartes=contrapartes,
        beneficiarios=beneficiarios,
        documento_props=documento_props,
        campos_documento=campos_documento,
        tipo_extraido=ext.tipo_codigo,
        versao_carga=versao,
        itens=tuple(dict.fromkeys(casados)),
    )


def _guarda(cypher: str, params: dict[str, Any], alvo: str) -> Comando:
    return Comando(cypher, {**params, "alvo": alvo}, guarda=True)


def plano_extracao(m: FatosMapeados, ambiente: str) -> dict[str, Any]:
    """Uma transação: guardas, o ``:Documento``, os fatos, as contrapartes e a varredura."""
    escopo = {"documento": m.documento, "dono": DONO}
    antes = [
        # Trava de escrita do :Documento ANTES de ler a autoria (aqui e no SET do tipo): uma
        # carga concorrente que o assumiu espera ou é vista já gravada, nunca no meio.
        _guarda(
            "MATCH (n:Documento {hash: $documento}) SET n.trava_extrator = true "
            "REMOVE n.trava_extrator RETURN 0 AS colisoes",
            {"documento": m.documento},
            "trava do Documento",
        ),
        _guarda(
            "OPTIONAL MATCH (n:Documento {hash: $documento}) "
            "RETURN CASE WHEN n IS NULL THEN 1 ELSE 0 END AS colisoes",
            {"documento": m.documento},
            "Documento ausente no grafo",
        ),
        _guarda(
            "UNWIND $ids AS i MATCH (n:FatoFiscal|Saldo {id: i}) "
            "WHERE coalesce(n.carga, n.retirado_de, '') <> $dono "
            "OR coalesce(n.escopo_carga, '') <> $documento RETURN count(n) AS colisoes",
            {**escopo, "ids": [n.chave for n in m.nos]},
            "FatoFiscal ou Saldo de outra carga",
        ),
    ]
    if m.nos:  # a decisão de gerar fatos veio de uma leitura anterior: confere de novo aqui
        antes.append(
            _guarda(
                "MATCH (n:Documento {hash: $documento}) WHERE n.tipo_extraido IS NOT NULL "
                "AND coalesce(n.tipo_extraido_por, '') <> $dono RETURN count(n) AS colisoes",
                dict(escopo),
                "Documento lido por outra carga especializada",
            )
        )
    comandos = [
        # tipo_extraido: o par (tipo, autor) de outra carga especializada (a declaração, #113,
        # ou uma leitura antiga sem autor) fica SEMPRE, antes de olhar $tipo. Só o que é do
        # próprio Extrator é trocado pelo $tipo novo, ou apagado quando não há layout.
        Comando(
            "MATCH (n:Documento {hash: $documento}) "
            "WITH n, (n.tipo_extraido IS NOT NULL "
            "AND coalesce(n.tipo_extraido_por, '') <> $dono) AS alheio "
            "SET n += $props, n += CASE WHEN alheio THEN {} ELSE $campos END, "
            "n.extraido_em = datetime(), "
            "n.tipo_extraido = CASE WHEN alheio THEN n.tipo_extraido ELSE $tipo END, "
            "n.tipo_extraido_por = CASE WHEN alheio THEN n.tipo_extraido_por "
            "WHEN $tipo IS NOT NULL THEN $dono ELSE null END",
            {
                "documento": m.documento,
                "props": m.documento_props,
                "campos": m.campos_documento,
                "tipo": m.tipo_extraido,
                "dono": DONO,
            },
        ),
    ]
    if m.nos and m.dossie is not None:
        comandos += comandos_merge(
            m.nos,
            m.rels,
            extras={"carga": DONO},
            externos=[
                ("Dossie", m.dossie),
                ("Documento", m.documento),
                *(("ItemPatrimonial", i) for i in m.itens),
            ],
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
        # O beneficiário só liga a quem é titular ou dependente DESTE dossiê, com a regra de
        # dono do `comandos_merge`: o BENEFICIARIO de outra carga entre as mesmas pontas
        # prevalece. A varredura de baixo apaga o vínculo de uma versão anterior.
        comandos.append(
            Comando(
                "UNWIND $linhas AS l MATCH (f:FatoFiscal {id: l.fato}) "
                "MATCH (p:PessoaFisica {id_pseudonimo: l.pseudonimo})"
                "-[:TITULAR_DE|DEPENDENTE_EM]->(:Dossie {id: $dossie}) "
                "WHERE NOT EXISTS { (f)-[x:BENEFICIARIO]->(p) WHERE coalesce(x.carga, '') <> $dono } "
                "MERGE (f)-[r:BENEFICIARIO {carga: $dono}]->(p) "
                "SET r.versao_carga = $versao_carga",
                {"linhas": m.beneficiarios, "dono": DONO, "dossie": m.dossie},
            )
        )
    ids = {**escopo, "ids": [n.chave for n in m.nos]}
    # Fato ou saldo que saiu: primeiro só as relações do Extrator; com vínculo de outra carga,
    # ele fica retirado (sem a marca, e reincluível); isolado, é apagado. Nada alheio é tocado.
    varredura: list[Comando] = []
    for label in ("FatoFiscal", "Saldo"):
        escopo_no = f"(n:{label} {{carga: $dono, escopo_carga: $documento}})"
        varredura += [
            Comando(
                f"MATCH {escopo_no} WHERE NOT n.id IN $ids MATCH (n)-[r {{carga: $dono}}]-() "
                "DELETE r",
                dict(ids),
            ),
            Comando(
                f"MATCH {escopo_no} WHERE NOT n.id IN $ids AND EXISTS {{ (n)--() }} "
                "SET n.carga = null, n.retirado_de = $dono, n.retirado_da_carga = $versao_carga",
                dict(ids),
            ),
            Comando(f"MATCH {escopo_no} WHERE NOT n.id IN $ids DELETE n", dict(ids)),
            Comando(
                f"MATCH {escopo_no.replace('(n:', '(:')}-[r {{carga: $dono}}]-() "
                "WHERE r.versao_carga <> $versao_carga WITH DISTINCT r DELETE r",
                dict(escopo),
            ),
        ]
    varredura.append(  # o informe deixou de atualizar um item (casamento mudou ou sumiu)
        Comando(
            "MATCH (:Documento {hash: $documento})-[r:REFERE_SE_A {carga: $dono}]->() "
            "WHERE r.versao_carga <> $versao_carga DELETE r",
            dict(escopo),
        )
    )
    return plano(
        comandos,
        ambiente=ambiente,
        versao_carga=m.versao_carga,
        controle=f"{DONO}:{m.documento[:16]}",
        varredura=varredura,
        antes=antes,
    )


ExecutarPlano = Callable[[dict[str, Any]], Any]
