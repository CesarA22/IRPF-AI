"""Consultas SINTÉTICAS do e-CAC dos dossiês SINT-CT, com o gabarito do Verificador (#132, ADR 0010).

Para cada titular saem o relatório de fontes pagadoras e a relação de DARFs, derivados dos
fatos do dossiê (``dossies.yaml``) e dos casos controlados de ``ecac.yaml``. Elas passam pelo
MESMO caminho da ingestão: PDF determinístico (hash), texto pseudonimizado com a chave do
ambiente, ``extrair`` do Extrator e ``plano_extracao`` (ADR 0009). O Grafo 2 fica igual ao que
o worker gravaria, e a medição do Verificador contra o gabarito roda offline, sem worker nem OCR.

- Os ``:Documento`` levam ``carga = 'ecac-sintetico'``, e a recarga do #11 não os apaga. Os
  fatos são do Extrator (``carga = 'extrator'``, ``fonte_dado = 'ecac'``).
- O informe "em revisão" (V01 inconclusivo) também passa pelo Extrator, com OCR ruim.
- Gabarito: cada caso com o alvo (o fato esperado), a situação (pendente, divergente,
  inconclusivo) e, quando há, o recebido. Os ids não dependem da chave do ambiente.
"""

from __future__ import annotations

import hashlib
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from irpf_ai.agents.extrator.extrator import extrair
from irpf_ai.agents.extrator.grafo import fora_do_dossie, mapear, plano_extracao
from irpf_ai.agents.extrator.modelos import DocumentoEntrada, Extracao, PaginaEntrada
from irpf_ai.graph.membros import Membros
from irpf_ai.pipelines.carga import Comando, No, Rel, comandos_merge, plano
from irpf_ai.pipelines.documentos_sinteticos import (
    DocSintetico,
    numero_darf,
    pagina_darfs,
    pagina_fontes,
)
from irpf_ai.pipelines.sinteticos import (
    PREFIXO,
    DossieSpec,
    Spec,
    cnpj_sintetico,
    cpf_sintetico,
)

SPEC_ECAC = Path("data/seed/sinteticos/ecac.yaml")
GABARITO_ECAC = Path("data/seed/sinteticos/gabarito_ecac.yaml")
DONO = "ecac-sintetico"
CODIGOS_V03 = frozenset({"0190", "0246", "4600", "6015"})
_ZERO = Decimal("0.00")


class _Modelo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FonteExtra(_Modelo):
    dossie: str
    contraparte: str
    valor: Decimal
    imposto: Decimal
    nota: str


class DivergenciaFonte(_Modelo):
    dossie: str
    fato: str
    imposto: Decimal | None = None
    valor: Decimal | None = None
    nota: str


class FonteOmitida(_Modelo):
    """Fato recebido (informe da fonte) que o relatório do e-CAC NÃO traz."""

    dossie: str
    fato: str
    nota: str


class DarfExtra(_Modelo):
    dossie: str
    codigo: str
    periodo: str = Field(pattern=r"^\d{4}-\d{2}$")
    valor: Decimal
    data_pagamento: date
    nota: str


class DarfDuplicado(_Modelo):
    dossie: str
    fato: str
    data_pagamento: date
    nota: str


class DarfIdentico(_Modelo):
    dossie: str
    fato: str
    nota: str


class _Fontes(_Modelo):
    extras: list[FonteExtra] = []
    em_revisao: list[FonteExtra] = []
    divergencias: list[DivergenciaFonte] = []
    omitidas: list[FonteOmitida] = []


class DarfV10(_Modelo):
    """Caso da V10 (#132): uma linha da relação e o comprovante dela (um DARF em PDF, lido pelo
    Extrator). ``codigo_relacao``/``periodo_relacao``: o que a relação mostra quando difere do
    comprovante (REDARF); ``controle`` não pode virar apontamento."""

    dossie: str
    caso: Literal["atraso", "codigo", "periodo", "controle"]
    codigo: str
    periodo: str = Field(pattern=r"^\d{4}-\d{2}$")
    principal: Decimal
    multa: Decimal = Decimal("0")
    juros: Decimal = Decimal("0")
    vencimento: date
    data_pagamento: date
    codigo_relacao: str | None = None
    periodo_relacao: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")
    nota: str

    @model_validator(mode="after")
    def _coerente(self) -> DarfV10:
        redarf = {"codigo": self.codigo_relacao, "periodo": self.periodo_relacao}
        for caso, valor in redarf.items():
            proprio = getattr(self, caso)
            if (self.caso == caso) != (valor is not None and valor != proprio):
                raise ValueError(f"{self.dossie}: caso {self.caso} e {caso}_relacao incoerentes")
        atrasado = self.data_pagamento > self.vencimento
        if (self.caso == "atraso") != atrasado:
            raise ValueError(f"{self.dossie}: só o caso atraso paga depois do vencimento")
        return self


class _Darfs(_Modelo):
    extras: list[DarfExtra] = []
    duplicados: list[DarfDuplicado] = []
    identicos: list[DarfIdentico] = []
    v10: list[DarfV10] = []


class EcacSpec(_Modelo):
    versao: int
    fontes: _Fontes = _Fontes()
    darfs: _Darfs = _Darfs()


def carregar_ecac(caminho: Path = SPEC_ECAC) -> EcacSpec:
    return EcacSpec.model_validate(yaml.safe_load(caminho.read_text(encoding="utf-8")))


@dataclass
class Consulta:
    """Um documento sintético do e-CAC (ou o informe em revisão) de um dossiê."""

    dossie: str  # SINT-CT-...
    titular: str  # chave da pessoa na especificação
    doc: DocSintetico
    casos: list[dict[str, Any]] = field(default_factory=list)  # por linha: (linha, caso)

    @property
    def hash(self) -> str:
        return hashlib.sha256(self.doc.pdf()).hexdigest()

    def alvo(self, linha: int, sufixo: str = "") -> str:
        return f"FatoFiscal:{self.dossie}/documento/{self.hash[:16]}/linha-{linha:02d}{sufixo}"


def _did(d: DossieSpec) -> str:
    return f"{PREFIXO}{d.id}"


def _periodo(texto: str) -> date:
    ano, mes = (int(x) for x in texto.split("-"))
    proximo = date(ano + (mes == 12), mes % 12 + 1, 1)
    return proximo - timedelta(days=1)


def _consultas_do_dossie(spec: Spec, ecac: EcacSpec, d: DossieSpec) -> list[Consulta]:
    ac, cpf = spec.ano_calendario, cpf_sintetico(d.titular)
    rotulo = spec.pessoas[d.titular]
    consultas: list[Consulta] = []
    # ---- relatório de fontes pagadoras
    fontes: dict[str, list[Decimal]] = {}
    origem: dict[str, list[str]] = {}
    omitidas = [o for o in ecac.fontes.omitidas if o.dossie == d.id]
    for o in omitidas:
        f = next((x for x in d.fatos if x.chave == o.fato), None)
        recebido = f is not None and any(
            doc.tipo == "TD-INFORME-RENDIMENTOS-PJ" and not doc.suprimido for doc in f.documentos
        )
        if f is None or f.natureza != "rendimento_tributavel_pj" or not recebido:
            raise ValueError(f"{d.id}: omitida {o.fato} não é rendimento PJ com informe recebido")
    for f in d.fatos:
        if any(o.fato == f.chave for o in omitidas):
            continue  # o relatório não traz esta fonte; o informe dela chega mesmo assim
        if f.natureza == "rendimento_tributavel_pj" and f.contraparte in spec.pessoas_juridicas:
            soma = fontes.setdefault(f.contraparte, [_ZERO, _ZERO])
            div = next((x for x in ecac.fontes.divergencias
                        if (x.dossie, x.fato) == (d.id, f.chave)), None)  # fmt: skip
            valor = div.valor if div and div.valor is not None else Decimal(str(f.valor))
            imposto = (
                div.imposto if div and div.imposto is not None else Decimal(str(f.imposto or 0))
            )
            soma[0] += valor
            soma[1] += imposto
            origem.setdefault(f.contraparte, []).append(f.chave)
    extras = [e for e in [*ecac.fontes.extras, *ecac.fontes.em_revisao] if e.dossie == d.id]
    for extra in extras:
        soma = fontes.setdefault(extra.contraparte, [_ZERO, _ZERO])
        soma[0] += extra.valor
        soma[1] += extra.imposto
    if fontes:
        chaves = sorted(fontes)
        linhas: list[tuple[str, tuple[Decimal, ...]]] = [
            (cnpj_sintetico(c), (fontes[c][0], fontes[c][1], _ZERO, _ZERO)) for c in chaves
        ]
        doc = DocSintetico(
            nome=f"ecac-fontes-{d.id}", tipo="TD-RELATORIO-FONTES-PAGADORAS",
            paginas=[pagina_fontes(ac, rotulo, cpf, linhas)], gabarito={},
            cpfs={"beneficiario": cpf}, ano_calendario=ac,
        )  # fmt: skip
        c = Consulta(_did(d), d.titular, doc)
        for n, chave in enumerate(chaves, start=1):
            c.casos += _casos_fonte(ecac, d, chave, n, origem.get(chave, []))
        for o in omitidas:  # alvo no fato RECEBIDO: não há linha esperada para ele
            c.casos.append({"alvo": f"FatoFiscal:{_did(d)}/fato/{o.fato}", "verificacao": "V08",
                            "situacao": "divergente", "nota": o.nota})  # fmt: skip
        consultas.append(c)
    elif omitidas:
        raise ValueError(f"{d.id}: fonte omitida sem relatório (sem esperado não há caso)")
    for revisao in [e for e in ecac.fontes.em_revisao if e.dossie == d.id]:
        consultas.append(_informe_em_revisao(spec, d, revisao))
    # ---- relação de DARFs
    rng = random.Random(f"ecac-darfs-{d.id}")  # noqa: S311 (dado sintético reprodutível)
    linhas_darf: list[tuple[str, str, date, date, Decimal]] = []
    casos_darf: list[dict[str, Any]] = []
    for f in d.fatos:
        if f.natureza != "imposto_pago_darf" or f.codigo not in CODIGOS_V03:
            continue
        if f.periodo is None or f.data_pagamento is None:
            continue
        valor, periodo = Decimal(str(f.valor)), _periodo(f.periodo)
        linhas_darf.append((numero_darf(rng), f.codigo, periodo, f.data_pagamento, valor))
        original = len(linhas_darf)
        for dup in (x for x in ecac.darfs.duplicados if (x.dossie, x.fato) == (d.id, f.chave)):
            linhas_darf.append((numero_darf(rng), f.codigo, periodo, dup.data_pagamento, valor))
            casos_darf.append({"linha": len(linhas_darf), "verificacao": "V03",
                               "situacao": "pendente", "nota": dup.nota,
                               "recebido": f"FatoFiscal:{_did(d)}/fato/{f.chave}"})  # fmt: skip
            # V10: a guia COM comprovante tem outra do mesmo código, período e valor (a sem
            # comprovante é da V03: nenhum alvo cai nas duas)
            casos_darf.append({"linha": original, "verificacao": "V10", "situacao": "divergente",
                               "tipo": "duplicidade", "nota": "DARF pago em duplicidade: há outra"
                               " guia do mesmo código, período e valor na relação",
                               "recebido": f"FatoFiscal:{_did(d)}/fato/{f.chave}"})  # fmt: skip
        for idem in (x for x in ecac.darfs.identicos if (x.dossie, x.fato) == (d.id, f.chave)):
            linhas_darf.append((numero_darf(rng), f.codigo, periodo, f.data_pagamento, valor))
            for linha in (len(linhas_darf) - 1, len(linhas_darf)):
                casos_darf.append({"linha": linha, "verificacao": "V03",
                                   "situacao": "inconclusivo", "nota": idem.nota,
                                   "recebido": f"FatoFiscal:{_did(d)}/fato/{f.chave}"})  # fmt: skip
    for darf in (e for e in ecac.darfs.extras if e.dossie == d.id):
        linhas_darf.append((numero_darf(rng), darf.codigo, _periodo(darf.periodo),
                            darf.data_pagamento, darf.valor))  # fmt: skip
        casos_darf.append({"linha": len(linhas_darf), "verificacao": "V03",
                           "situacao": "pendente", "nota": darf.nota})  # fmt: skip
    for k, x in enumerate(e for e in ecac.darfs.v10 if e.dossie == d.id):
        total = x.principal + x.multa + x.juros
        linhas_darf.append((numero_darf(rng), x.codigo_relacao or x.codigo,
                            _periodo(x.periodo_relacao or x.periodo), x.data_pagamento, total))  # fmt: skip
        if x.caso != "controle":
            casos_darf.append({"linha": len(linhas_darf), "verificacao": "V10",
                               "situacao": "divergente", "tipo": x.caso, "nota": x.nota})  # fmt: skip
        consultas.append(_comprovante_darf(spec, d, x, k))
    if linhas_darf:
        doc = DocSintetico(
            nome=f"ecac-darfs-{d.id}", tipo="TD-RELACAO-DARFS",
            paginas=[pagina_darfs(ac, rotulo, cpf, linhas_darf)], gabarito={},
            cpfs={"contribuinte": cpf}, ano_calendario=ac,
        )  # fmt: skip
        consultas.append(Consulta(_did(d), d.titular, doc, casos_darf))
    return consultas


def _casos_fonte(
    ecac: EcacSpec, d: DossieSpec, chave: str, linha: int, fatos: list[str]
) -> list[dict[str, Any]]:
    """Casos da linha da fonte. Linha com o informe recebido e sem divergência não tem caso:
    o Verificador não deve apontar nada (é o que mede a precisão)."""
    casos: list[dict[str, Any]] = []
    for fk in fatos:
        f = next(x for x in d.fatos if x.chave == fk)
        if any(doc.tipo == "TD-INFORME-RENDIMENTOS-PJ" and doc.suprimido for doc in f.documentos):
            casos.append({"linha": linha, "verificacao": "V01", "situacao": "pendente",
                          "nota": "fonte pagadora no relatório do e-CAC sem informe",
                          "mesmo_caso_de": f"FatoFiscal:{_did(d)}/fato/{fk}"})  # fmt: skip
    for div in ecac.fontes.divergencias:
        if div.dossie == d.id and div.fato in fatos:
            casos.append({"linha": linha, "verificacao": "V08", "situacao": "divergente",
                          "nota": div.nota, "recebido": f"FatoFiscal:{_did(d)}/fato/{div.fato}"})  # fmt: skip
    for extra in ecac.fontes.extras:
        if (extra.dossie, extra.contraparte) == (d.id, chave):
            casos.append({"linha": linha, "verificacao": "V01", "situacao": "pendente",
                          "nota": extra.nota})  # fmt: skip
    for revisao in ecac.fontes.em_revisao:
        if (revisao.dossie, revisao.contraparte) == (d.id, chave):
            casos.append({"linha": linha, "verificacao": "V01", "situacao": "inconclusivo",
                          "nota": revisao.nota})  # fmt: skip
    return casos


def _informe_em_revisao(spec: Spec, d: DossieSpec, x: FonteExtra) -> Consulta:
    from irpf_ai.pipelines.documentos_sinteticos import informe_pj

    doc = informe_pj(random.Random(f"ecac-informe-{d.id}"), 990, spec.ano_calendario, "ocr")  # noqa: S311
    cpf, cnpj = cpf_sintetico(d.titular), cnpj_sintetico(x.contraparte)
    doc.paginas = [[_trocar(linha, doc, cpf, cnpj) for linha in p] for p in doc.paginas]
    doc.cpfs = {"beneficiario": cpf}
    doc.nome = f"ecac-informe-revisao-{d.id}"
    return Consulta(_did(d), d.titular, doc)


def _comprovante_darf(spec: Spec, d: DossieSpec, x: DarfV10, k: int) -> Consulta:
    """O comprovante do caso da V10: DARF em PDF do titular, lido pelo Extrator (a carga entra
    pelo caminho da ingestão, como o informe em revisão)."""
    from irpf_ai.pipelines.documentos_sinteticos import darf_fixo

    cpf = cpf_sintetico(d.titular)
    doc = darf_fixo(
        980 + k, codigo=x.codigo, periodo=_periodo(x.periodo), vencimento=x.vencimento,
        pago=x.data_pagamento, principal=x.principal, multa=x.multa, juros=x.juros, cpf=cpf,
        ano=spec.ano_calendario, nome=f"ecac-darf-{x.caso}-{d.id}",
    )  # fmt: skip
    doc.cpfs = {"contribuinte": cpf}
    return Consulta(_did(d), d.titular, doc)


def _trocar(linha: str, doc: DocSintetico, cpf: str, cnpj: str) -> str:
    """O informe sintético genérico passa a ser do titular e da fonte do caso."""
    from irpf_ai.pipelines.documentos_sinteticos import _fmt_cnpj, _fmt_cpf

    antigo_cpf, antigo_cnpj = doc.cpfs["beneficiario"], str(doc.gabarito["fonte_cnpj"])
    return linha.replace(_fmt_cpf(antigo_cpf), _fmt_cpf(cpf)).replace(
        _fmt_cnpj(antigo_cnpj), _fmt_cnpj(cnpj)
    )


def gerar_consultas(spec: Spec, ecac: EcacSpec) -> list[Consulta]:
    return [c for d in spec.dossies for c in _consultas_do_dossie(spec, ecac, d)]


def gabarito(consultas: list[Consulta], ecac: EcacSpec) -> dict[str, Any]:
    casos: list[dict[str, Any]] = []
    for c in consultas:
        for caso in c.casos:
            item: dict[str, Any] = {
                "dossie": c.dossie, "verificacao": caso["verificacao"],
                "situacao": caso["situacao"],
                "alvo": caso.get("alvo") or c.alvo(caso["linha"]),
                "documento": f"Documento:{c.hash}",
            }  # fmt: skip
            item |= {k: caso[k] for k in ("tipo", "recebido", "mesmo_caso_de") if k in caso}
            casos.append({**item, "nota": caso["nota"]})
    return {"versao_ecac": ecac.versao, "casos": casos}


def gabarito_yaml(g: dict[str, Any]) -> str:
    cabecalho = (
        "# GERADO por `pipelines ecac-sinteticos` a partir de ecac.yaml e dossies.yaml. Não\n"
        "# edite à mão. Casos do e-CAC para o Verificador (#132, ADR 0010): alvo = o fato\n"
        "# esperado (fonte_dado 'ecac'), situação esperada e, quando há, o recebido. Fonte\n"
        "# ausente do relatório: não há esperado, o alvo é o fato recebido.\n"
    )
    return cabecalho + yaml.safe_dump(g, allow_unicode=True, sort_keys=False, width=100)


# ----------------------------------------------------------------------------- planos


def _membros(spec: Spec, d: DossieSpec, pseudonimizar: Callable[[str], str]) -> Membros:
    pessoas = [d.titular, *d.dependentes]
    pseudos = frozenset(pseudonimizar(cpf_sintetico(p)) for p in pessoas)
    return Membros(_did(d), spec.ano_calendario, True, pseudos)


def _esperados(
    consultas: list[Consulta], spec: Spec, pseudonimizar_cpf: Callable[[str], str]
) -> list[dict[str, Any]]:
    """Cada membro (titular e dependentes) de cada dossiê das consultas, como o grafo precisa
    tê-lo: pessoa por id sintético e pseudônimo DA CHAVE DO AMBIENTE, ligada ao dossiê."""
    por_id = {_did(d): d for d in spec.dossies}
    esperados = []
    for dossie in sorted({c.dossie for c in consultas}):
        d = por_id[dossie]
        for chave, rel in [
            (d.titular, "TITULAR_DE"),
            *((x, "DEPENDENTE_EM") for x in d.dependentes),
        ]:
            esperados.append({"dossie": dossie, "pessoa": f"{PREFIXO}PF-{chave}", "rel": rel,
                              "pseudonimo": pseudonimizar_cpf(cpf_sintetico(chave)),
                              "ano": spec.ano_calendario})  # fmt: skip
    return esperados


def plano_documentos(
    consultas: list[Consulta], spec: Spec, ambiente: str, pseudonimizar_cpf: Callable[[str], str]
) -> dict[str, Any]:
    """Os ``:Documento`` do e-CAC, com ``INTEGRA`` e ``EM_NOME_DE``, como a ingestão os deixa.

    Guardas, antes de qualquer escrita: o dossiê sintético do ano e cada membro (pessoa por id
    sintético e pseudônimo desta chave, ligada como titular ou dependente) precisam existir no
    grafo; sem o #11, ou com o #11 de outra chave, nada é gravado (nada de documento ou fato
    órfão). Execute os planos de ``planos_ecac`` em ordem e pare no primeiro que abortar.

    Varredura do documento que saiu (troca de PDF), como no #128: primeiro os fatos do
    Extrator dele (só os vínculos do Extrator; com vínculo alheio, retirado; isolado, apagado);
    o ``INTEGRA`` de documento já registrado pela ingestão (``id`` do #101) passa a ser dela;
    os demais vínculos desta carga saem; com vínculo alheio (ex.: evidência de apontamento), o
    documento fica retirado e reincluível; isolado, é apagado."""
    nos: list[No] = []
    rels: list[Rel] = []
    for c in consultas:
        nos.append(No("Documento", c.hash, {"hash": c.hash, "recebido_via": "sintetico",
                                             "descricao": f"{c.doc.tipo} sintético",
                                             "ano_calendario": spec.ano_calendario}))  # fmt: skip
        rels.append(Rel("INTEGRA", ("Documento", c.hash), ("Dossie", c.dossie)))
        rels.append(Rel("EM_NOME_DE", ("Documento", c.hash),
                        ("PessoaFisica", f"{PREFIXO}PF-{c.titular}")))  # fmt: skip
    externos = sorted({("Dossie", c.dossie) for c in consultas}
                      | {("PessoaFisica", f"{PREFIXO}PF-{c.titular}") for c in consultas})  # fmt: skip
    hashes = [c.hash for c in consultas]
    escopo = {"dono": DONO, "hashes": hashes}
    comandos = [
        *comandos_merge(nos, rels, extras={"carga": DONO, "sintetico": True},
                        chaves={"PessoaFisica": "id_sintetico"}, externos=externos,
                        dono=DONO, substituir=False),
        Comando("UNWIND $hashes AS h MATCH (d:Documento {hash: h, carga: $dono}) "
                "REMOVE d.retirado_de, d.retirado_da_carga", dict(escopo)),
    ]  # fmt: skip
    saiu = "MATCH (d:Documento {carga: $dono}) WHERE NOT d.hash IN $hashes "
    fatos = saiu + "MATCH (f:FatoFiscal {carga: 'extrator', escopo_carga: d.hash}) "
    varredura = [
        Comando(fatos + "MATCH (f)-[r {carga: 'extrator'}]-() DELETE r", dict(escopo)),
        Comando(fatos + "WHERE EXISTS { (f)--() } SET f.carga = null, "
                "f.retirado_de = 'extrator', f.retirado_da_carga = $versao_carga", dict(escopo)),
        Comando(fatos + "DELETE f", dict(escopo)),
        Comando(saiu + "AND d.id IS NOT NULL MATCH (d)-[r:INTEGRA {carga: $dono}]->() "
                "REMOVE r.carga, r.versao_carga", dict(escopo)),
        Comando(saiu + "MATCH (d)-[r {carga: $dono}]-() DELETE r", dict(escopo)),
        Comando(saiu + "AND EXISTS { (d)--() } SET d.carga = null, d.retirado_de = $dono, "
                "d.retirado_da_carga = $versao_carga", dict(escopo)),
        Comando(saiu + "DELETE d", dict(escopo)),
    ]  # fmt: skip
    antes = [
        Comando(
            "UNWIND $esperados AS e "
            "OPTIONAL MATCH (p:PessoaFisica {id_sintetico: e.pessoa})-[r]->(d:Dossie {id: e.dossie}) "
            "WHERE type(r) = e.rel AND p.id_pseudonimo = e.pseudonimo "
            "AND coalesce(d.sintetico, false) AND d.ano_calendario = e.ano "
            "WITH e, count(d) AS n WHERE n = 0 RETURN count(e) AS colisoes",
            {"esperados": _esperados(consultas, spec, pseudonimizar_cpf),
             "alvo": "dossiê sintético ou membro divergente do grafo"},
            guarda=True,
        ),
        Comando(
            "UNWIND $hashes AS h MATCH (d:Documento {hash: h}) "
            "WHERE coalesce(d.carga, d.retirado_de, '') <> $dono RETURN count(d) AS colisoes",
            {**escopo, "alvo": "Documento de outra carga"},
            guarda=True,
        ),
    ]  # fmt: skip
    versao = "ecac-" + hashlib.sha256("|".join(sorted(hashes)).encode()).hexdigest()[:12]
    return plano(comandos, ambiente=ambiente, versao_carga=versao, controle=DONO,
                 varredura=varredura, antes=antes)  # fmt: skip


def extracoes(
    consultas: list[Consulta],
    spec: Spec,
    pseudonimizar_texto: Callable[[str], str],
    pseudonimizar_cpf: Callable[[str], str],
) -> list[tuple[Consulta, Extracao, Membros]]:
    """O que o worker faria com cada documento: texto pseudonimizado → Extrator."""
    saida = []
    por_id = {_did(d): d for d in spec.dossies}
    for c in consultas:
        paginas = [PaginaEntrada(n, pseudonimizar_texto("\n".join(p)), c.doc.confianca_ocr)
                   for n, p in enumerate(c.doc.paginas, start=1)]  # fmt: skip
        ext = extrair(DocumentoEntrada(c.doc.nome, c.hash, paginas, spec.ano_calendario))
        membros = _membros(spec, por_id[c.dossie], pseudonimizar_cpf)
        if ext.status == "ok" and fora_do_dossie(ext, membros):
            ext.revisar("pessoa fora do dossiê")
        saida.append((c, ext, membros))
    return saida


def planos_ecac(
    spec: Spec,
    ecac: EcacSpec,
    ambiente: str,
    *,
    pseudonimizar_texto: Callable[[str], str],
    pseudonimizar_cpf: Callable[[str], str],
) -> tuple[list[dict[str, Any]], list[tuple[Consulta, Extracao, Membros]]]:
    """Primeiro o plano dos documentos; depois um plano de extração por documento."""
    consultas = gerar_consultas(spec, ecac)
    feitas = extracoes(consultas, spec, pseudonimizar_texto, pseudonimizar_cpf)
    planos = [plano_documentos(consultas, spec, ambiente, pseudonimizar_cpf)]
    planos += [plano_extracao(mapear(ext, documento=c.hash, membros=m), ambiente)
               for c, ext, m in feitas]  # fmt: skip
    return planos, feitas
