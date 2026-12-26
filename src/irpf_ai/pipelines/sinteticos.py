"""Dossiês SINTÉTICOS do Grafo 2 a partir de ``data/seed/sinteticos/dossies.yaml``.

Determinístico: a mesma especificação gera os mesmos nós, as mesmas relações, a mesma
``versao_carga`` e o mesmo gabarito. CPF e CNPJ não existem na especificação: números
válidos são derivados da chave de cada pessoa ou empresa, só em memória. A pessoa física
entra no grafo pelo HMAC (``pseudonimizar_cpf``), e o CPF sintético nunca é gravado,
logado nem devolvido.

O gabarito (``gabarito.yaml``) lista o que foi suprimido ou alterado de propósito e qual
verificação deve apontar, para medir o Verificador depois (#11).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from irpf_ai.checks.verificador.contrato import ATENCAO
from irpf_ai.pipelines.carga import (
    Comando,
    No,
    Rel,
    comandos_merge,
    guardas_sinteticas,
    plano,
    varredura_sintetica,
    varredura_sintetica_por_chaves,
)

SPEC_PADRAO = Path("data/seed/sinteticos/dossies.yaml")
GABARITO_PADRAO = Path("data/seed/sinteticos/gabarito.yaml")
CONTROLE = "contribuinte-sintetico"
VERSAO_GERADOR = "3"  # 3: saldos de documento na abertura (V09), base e controle
# Ids sintéticos estáveis: não colidem com dossiês reais e não dependem da PSEUDONIMO_KEY,
# que é diferente em cada ambiente (e pode ser rotacionada).
PREFIXO = "SINT-"
CHAVES_SINTETICAS = {"PessoaFisica": "id_sintetico"}
# Propriedades únicas (ADR 0001) que também não podem pegar nó real emprestado.
GUARDAS_EXTRAS = {"PessoaFisica": ["id_pseudonimo"]}

# Natureza do item pelo TipoItem (seed do #9): só a dívida é passivo no núcleo atual.
PASSIVOS = frozenset({"TI-DIVIDA-FINANCIAMENTO"})


class _Modelo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DocSpec(_Modelo):
    tipo: str
    suprimido: bool = False
    verificacao: str | None = None
    nota: str | None = None
    # Supressão fora do gabarito MEDIDO (vai para "outros", sem verificação): quando nenhuma
    # verificação aponta o alvo e a causa já é medida em outro lugar (integridade do gabarito).
    medido: bool = True
    # O documento traz o saldo de 31/12 do ano anterior IGUAL ao declarado, na base de custo:
    # controle de precisão da V09 (não pode virar achado).
    saldo_inicial: bool = False

    @model_validator(mode="after")
    def _suprimido_tem_gabarito(self) -> DocSpec:
        if self.saldo_inicial and self.suprimido:
            raise ValueError(f"{self.tipo}: documento suprimido não traz saldo inicial")
        if self.suprimido and not self.nota:
            raise ValueError(f"{self.tipo}: documento suprimido precisa de nota")
        if self.suprimido and self.medido and not self.verificacao:
            raise ValueError(f"{self.tipo}: supressão medida precisa de verificacao")
        if not self.medido and (not self.suprimido or self.verificacao):
            raise ValueError(f"{self.tipo}: medido=false é só para supressão sem verificacao")
        return self


def _docs(valor: Any) -> Any:
    if isinstance(valor, list):
        return [{"tipo": v} if isinstance(v, str) else v for v in valor]
    return valor


class MovimentoSpec(_Modelo):
    tipo: Literal[
        "aumento_capital",
        "cessao_quotas",
        "distribuicao_lucros",
        "doacao",
        "alienacao",
        "emprestimo",
    ]
    data: date
    valor: float
    contraparte: str | None = None


class ItemSpec(_Modelo):
    chave: str
    tipo: str
    identificador: str
    pais: str = Field(pattern=r"^[A-Z]{2}$")
    dono: str | None = None
    percentual: float = 100.0
    participacao_em: str | None = None
    mantido_em: str | None = None
    saldos: dict[int, float]
    movimentos: list[MovimentoSpec] = []
    documentos: list[DocSpec] = []

    @model_validator(mode="before")
    @classmethod
    def _normalizar(cls, dados: Any) -> Any:
        if isinstance(dados, dict) and "documentos" in dados:
            dados = {**dados, "documentos": _docs(dados["documentos"])}
        return dados


class ControleSpec(_Modelo):
    """O fato é CONTROLE da verificação: o caso de borda que NÃO pode virar achado (V14:
    R$ 50 mil exatos, duas empresas que só somadas passam do limite, lucro com ata)."""

    verificacao: str = Field(pattern=r"^V\d{2}$")
    nota: str = Field(min_length=1)


class FatoSpec(_Modelo):
    chave: str
    natureza: str
    valor: float
    imposto: float | None = None
    codigo: str | None = None
    periodo: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")
    data_pagamento: date | None = None
    contraparte: str | None = None
    documentos: list[DocSpec] = []
    controle: ControleSpec | None = None

    @model_validator(mode="before")
    @classmethod
    def _normalizar(cls, dados: Any) -> Any:
        if isinstance(dados, dict) and "documentos" in dados:
            dados = {**dados, "documentos": _docs(dados["documentos"])}
        return dados


class DivergenciaSpec(_Modelo):
    """``valor``: o saldo inicial do documento (31/12 do ano anterior) difere do declarado;
    ``saldo_ausente``: o documento traz saldo inicial e o item não tem saldo na declaração
    anterior. Os dois são da V09; com ``base_documento = 'mercado'`` o saldo não se compara
    com o custo declarado e o esperado é ``inconclusivo``, nunca divergência."""

    tipo: Literal["valor", "saldo_ausente", "titularidade", "periodo"]
    item: str
    documento: str
    verificacao: str
    nota: str
    valor_documento: float | None = None
    em_nome_de: str | None = None
    ano_documento: int | None = None
    base_documento: Literal["custo", "mercado"] = "custo"

    @model_validator(mode="after")
    def _campo_do_tipo(self) -> DivergenciaSpec:
        exigido = {
            "valor": self.valor_documento,
            "saldo_ausente": self.valor_documento,
            "titularidade": self.em_nome_de,
        }.get(self.tipo, self.ano_documento)
        if exigido is None:
            raise ValueError(f"divergência de {self.tipo} em {self.item} sem o valor alterado")
        if self.tipo in ("valor", "saldo_ausente") and self.verificacao != "V09":
            raise ValueError(f"divergência de saldo em {self.item} é da V09")
        if self.base_documento != "custo" and self.tipo != "valor":
            raise ValueError(f"base_documento só vale para divergência de valor ({self.item})")
        return self


class GabaritoExtra(_Modelo):
    """Achado ``sinalizado`` esperado sobre o próprio dossiê (o alvo é gerado: ``Dossie:<id>``).
    Vai para ``atencao`` no gabarito: exige atenção humana, não é falta nem divergência (ADR
    0014), então é medido à parte das supressões e divergências."""

    verificacao: str
    nota: str


class DossieSpec(_Modelo):
    id: str = Field(pattern=r"^CT-\d{3}$")
    titular: str
    dependentes: list[str] = []
    itens: list[ItemSpec] = []
    fatos: list[FatoSpec] = []
    divergencias: list[DivergenciaSpec] = []
    gabarito_extra: list[GabaritoExtra] = []


class Parentesco(_Modelo):
    de: str
    para: str
    grau: Literal["conjuge", "filho", "pai_mae", "irmao", "outro"]


class Spec(_Modelo):
    versao_spec: int
    exercicio: int
    ano_calendario: int
    pessoas: dict[str, str]
    parentescos: list[Parentesco] = []
    pessoas_juridicas: dict[str, str]
    dossies: list[DossieSpec]


def carregar_spec(caminho: Path = SPEC_PADRAO) -> Spec:
    return Spec.model_validate(yaml.safe_load(caminho.read_text(encoding="utf-8")))


# --------------------------------------------------------------- documentos sintéticos


def _digitos(semente: str, n: int) -> list[int]:
    numero = int.from_bytes(hashlib.sha256(semente.encode()).digest(), "big")
    return [int(d) for d in str(numero)[:n]]


def _dv(base: list[int], pesos: list[int]) -> int:
    resto = sum(d * p for d, p in zip(base, pesos, strict=True)) % 11
    return 0 if resto < 2 else 11 - resto


def cpf_sintetico(chave: str) -> str:
    """CPF válido derivado da chave. Só em memória: vai direto para o HMAC."""
    base = _digitos(f"irpf-ai:sintetico:cpf:{chave}", 9)
    if len(set(base)) == 1:  # 111.111.111-xx e afins são inválidos
        base[-1] = (base[-1] + 1) % 10
    d1 = _dv(base, list(range(10, 1, -1)))
    d2 = _dv([*base, d1], list(range(11, 1, -1)))
    return "".join(map(str, [*base, d1, d2]))


def cnpj_sintetico(chave: str) -> str:
    """CNPJ válido derivado da chave (matriz 0001). Empresa fictícia, marcada sintética."""
    base = [*_digitos(f"irpf-ai:sintetico:cnpj:{chave}", 8), 0, 0, 0, 1]
    d1 = _dv(base, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    d2 = _dv([*base, d1], [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    return "".join(map(str, [*base, d1, d2]))


def hash_documento(dossie: str, alvo: str, tipo: str) -> str:
    return hashlib.sha256(
        f"irpf-ai:sintetico:documento:{dossie}|{alvo}|{tipo}".encode()
    ).hexdigest()


# ------------------------------------------------------------------------- gerador


class Gerado(BaseModel):
    """Resultado do gerador. ``nos``/``rels`` já com pseudônimos, nunca com CPF."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    versao_carga: str
    nos: list[No]
    rels: list[Rel]
    gabarito: dict[str, Any]


def versao_carga(spec: Spec) -> str:
    conteudo = json.dumps(spec.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
    return "sint-" + hashlib.sha256(f"{VERSAO_GERADOR}|{conteudo}".encode()).hexdigest()[:12]


def _saldo_no(sid: str, data: str, valor: float, fonte: str, base: str = "custo") -> No:
    props = {
        "id": sid,
        "data": data,
        "valor": valor,
        "moeda": "BRL",
        "base": base,
        "fonte_dado": fonte,
    }
    return No("Saldo", sid, props)


def _did(d: DossieSpec) -> str:
    return f"{PREFIXO}{d.id}"


class _Gerador:
    def __init__(self, spec: Spec, pseudonimizar: Callable[[str], str]) -> None:
        self.spec = spec
        self.ac = spec.ano_calendario
        self.nos: list[No] = []
        self.rels: list[Rel] = []
        self.supressoes: list[dict[str, Any]] = []
        self.divergencias: list[dict[str, Any]] = []
        self.outros: list[dict[str, Any]] = []
        self.atencao: list[dict[str, Any]] = []
        self.controles: list[dict[str, Any]] = []
        self.resumo: list[dict[str, Any]] = []
        # MERGE da pessoa pelo id sintético; o HMAC (que muda com a chave) é só propriedade.
        self.pf = {c: f"{PREFIXO}PF-{c}" for c in spec.pessoas}
        self.pseudo = {c: pseudonimizar(cpf_sintetico(c)) for c in spec.pessoas}
        self.pj = {c: cnpj_sintetico(c) for c in spec.pessoas_juridicas}

    def parte(self, chave: str) -> tuple[str, str]:
        if chave in self.pf:
            return ("PessoaFisica", self.pf[chave])
        if chave in self.pj:
            return ("PessoaJuridica", self.pj[chave])
        raise ValueError(f"contraparte desconhecida: {chave}")

    def pessoas(self) -> None:
        for chave, rotulo in self.spec.pessoas.items():
            pid = self.pf[chave]
            props = {"id_sintetico": pid, "id_pseudonimo": self.pseudo[chave], "rotulo": rotulo}
            self.nos.append(No("PessoaFisica", pid, props))
        for chave, nome in self.spec.pessoas_juridicas.items():
            cnpj = self.pj[chave]
            self.nos.append(No("PessoaJuridica", cnpj, {"cnpj": cnpj, "nome": nome}))
        for p in self.spec.parentescos:
            de, para = ("PessoaFisica", self.pf[p.de]), ("PessoaFisica", self.pf[p.para])
            self.rels.append(Rel("PARENTE_DE", de, para, {"grau": p.grau}))

    def dossie(self, d: DossieSpec) -> None:
        ref = ("Dossie", _did(d))
        props = {"id": _did(d), "exercicio": self.spec.exercicio, "ano_calendario": self.ac}
        self.nos.append(No("Dossie", _did(d), {**props, "status": "aberto"}))
        self.rels.append(Rel("TITULAR_DE", ("PessoaFisica", self.pf[d.titular]), ref))
        for dep in d.dependentes:
            self.rels.append(Rel("DEPENDENTE_EM", ("PessoaFisica", self.pf[dep]), ref))
        docs_por_item = {it.chave: self.item(d, it) for it in d.itens}
        for f in d.fatos:
            self.fato(d, f)
        for v in d.divergencias:
            self.divergencia(d, v, docs_por_item)
        self.atencao += [
            {
                "dossie": _did(d),
                "verificacao": e.verificacao,
                "alvo": f"Dossie:{_did(d)}",
                "situacao": ATENCAO,
                "nota": e.nota,
            }
            for e in d.gabarito_extra
        ]
        self.resumo.append(
            {
                "dossie": _did(d),
                "itens": len(d.itens),
                "fatos": len(d.fatos),
                "paises": sorted({i.pais for i in d.itens}),
                "dependentes": len(d.dependentes),
            }
        )

    def documento(
        self,
        d: DossieSpec,
        alvo: tuple[str, str],
        chave_alvo: str,
        doc: DocSpec,
        dono: str,
        emissor: str | None,
    ) -> str | None:
        """Cria o Documento, ou registra a supressão no gabarito. Devolve o hash, se criado."""
        alvo_ref = f"{alvo[0]}:{alvo[1]}"
        if doc.suprimido:
            entrada = {
                "dossie": _did(d),
                "verificacao": doc.verificacao,
                "alvo": alvo_ref,
                "documento_tipo": doc.tipo,
                "nota": doc.nota,
            }
            if doc.medido:
                self.supressoes.append(entrada)
            else:  # fica registrada, mas nenhuma verificação a mede
                self.outros.append({**entrada, "medido": False})
            return None
        h = hash_documento(_did(d), chave_alvo, doc.tipo)
        div = next(
            (v for v in d.divergencias if (v.item, v.documento) == (chave_alvo, doc.tipo)), None
        )
        ano = div.ano_documento if div and div.tipo == "periodo" and div.ano_documento else self.ac
        em_nome = div.em_nome_de if div and div.tipo == "titularidade" and div.em_nome_de else dono
        props = {
            "hash": h,
            "tipo_codigo": doc.tipo,
            "ano_calendario": ano,
            "descricao": f"{doc.tipo} sintético de {alvo_ref}",
        }
        self.nos.append(No("Documento", h, props))
        self.rels.append(Rel("INTEGRA", ("Documento", h), ("Dossie", _did(d))))
        self.rels.append(Rel("EM_NOME_DE", ("Documento", h), ("PessoaFisica", self.pf[em_nome])))
        if emissor:
            self.rels.append(
                Rel("EMITIDO_POR", ("Documento", h), ("PessoaJuridica", self.pj[emissor]))
            )
        return h

    def item(self, d: DossieSpec, it: ItemSpec) -> dict[str, str]:
        item_id = f"{_did(d)}/{it.chave}"
        ref = ("ItemPatrimonial", item_id)
        props = {
            "id": item_id,
            "tipo_codigo": it.tipo,
            "natureza": "passivo" if it.tipo in PASSIVOS else "ativo",
            "identificador": it.identificador,
            "pais": it.pais,
        }
        self.nos.append(No("ItemPatrimonial", item_id, props))
        dono = it.dono or d.titular
        self.rels.append(
            Rel("POSSUI", ("PessoaFisica", self.pf[dono]), ref, {"percentual": it.percentual})
        )
        if it.participacao_em:
            self.rels.append(
                Rel("PARTICIPACAO_EM", ref, ("PessoaJuridica", self.pj[it.participacao_em]))
            )
        if it.mantido_em:
            self.rels.append(Rel("MANTIDO_EM", ref, ("PessoaJuridica", self.pj[it.mantido_em])))
        for ano, valor in sorted(it.saldos.items()):
            sid = f"{item_id}/saldo/{ano}-12-31/declaracao"
            self.nos.append(_saldo_no(sid, f"{ano}-12-31", valor, "declaracao"))
            self.rels.append(Rel("TEM_SALDO", ref, ("Saldo", sid)))
        for n, m in enumerate(it.movimentos, start=1):
            mid = f"{item_id}/movimento/{n}"
            mprops = {
                "id": mid,
                "data": m.data.isoformat(),
                "tipo": m.tipo,
                "valor": m.valor,
                "moeda": "BRL",
            }
            self.nos.append(No("Movimento", mid, mprops))
            self.rels.append(Rel("TEM_MOVIMENTO", ref, ("Movimento", mid)))
            if m.contraparte:
                self.rels.append(Rel("CONTRAPARTE", ("Movimento", mid), self.parte(m.contraparte)))
        criados: dict[str, str] = {}
        for doc in it.documentos:
            h = self.documento(d, ref, it.chave, doc, dono, it.mantido_em or it.participacao_em)
            if h:
                criados[doc.tipo] = h
                self.rels.append(Rel("REFERE_SE_A", ("Documento", h), ref))
            if h and doc.saldo_inicial:  # controle da V09: o documento confere com o declarado
                if self.ac - 1 not in it.saldos:
                    raise ValueError(
                        f"{item_id}: saldo_inicial sem saldo declarado em {self.ac - 1}"
                    )
                self.saldo_documento(item_id, doc.tipo, h, it.saldos[self.ac - 1], "custo")
        return criados

    def saldo_documento(self, item_id: str, tipo: str, h: str, valor: float, base: str) -> None:
        """Saldo de 31/12 do ano anterior lido do documento (o saldo inicial da V09)."""
        data = f"{self.ac - 1}-12-31"
        sid = f"{item_id}/saldo/{data}/documento/{tipo}"
        self.nos.append(_saldo_no(sid, data, valor, "documento", base))
        self.rels.append(Rel("TEM_SALDO", ("ItemPatrimonial", item_id), ("Saldo", sid)))
        self.rels.append(
            Rel("EXTRAIDO_DE", ("Saldo", sid), ("Documento", h), {"pagina": 1, "confianca": 1.0})
        )

    def fato(self, d: DossieSpec, f: FatoSpec) -> None:
        fid = f"{_did(d)}/fato/{f.chave}"
        ref = ("FatoFiscal", fid)
        props: dict[str, Any] = {"id": fid, "natureza": f.natureza, "valor": f.valor}
        for campo in ("imposto", "codigo", "periodo"):
            if getattr(f, campo) is not None:
                props[campo] = getattr(f, campo)
        if f.data_pagamento:
            props["data_pagamento"] = f.data_pagamento.isoformat()
        self.nos.append(No("FatoFiscal", fid, props))
        if f.controle:
            self.controles.append({"dossie": _did(d), "verificacao": f.controle.verificacao,
                                   "alvo": f"FatoFiscal:{fid}", "nota": f.controle.nota})  # fmt: skip
        self.rels.append(Rel("CONTEM", ("Dossie", _did(d)), ref))
        self.rels.append(Rel("BENEFICIARIO", ref, ("PessoaFisica", self.pf[d.titular])))
        emissor = None
        if f.contraparte:
            self.rels.append(Rel("CONTRAPARTE", ref, self.parte(f.contraparte)))
            emissor = f.contraparte if f.contraparte in self.pj else None
        for doc in f.documentos:
            h = self.documento(d, ref, f.chave, doc, d.titular, emissor)
            if h:
                self.rels.append(
                    Rel("EXTRAIDO_DE", ref, ("Documento", h), {"pagina": 1, "confianca": 1.0})
                )

    def divergencia(
        self, d: DossieSpec, v: DivergenciaSpec, docs: dict[str, dict[str, str]]
    ) -> None:
        item_id = f"{_did(d)}/{v.item}"
        h = docs.get(v.item, {}).get(v.documento)
        if h is None:
            raise ValueError(
                f"{_did(d)}: divergência em documento inexistente {v.item}/{v.documento}"
            )
        registro: dict[str, Any] = {
            "dossie": _did(d),
            "verificacao": v.verificacao,
            "tipo": v.tipo,
            "alvo": f"ItemPatrimonial:{item_id}",
            "documento": f"Documento:{h}",
            "nota": v.nota,
        }
        if v.tipo in ("valor", "saldo_ausente"):  # V09: saldo inicial contra a declaração anterior
            item = next(i for i in d.itens if i.chave == v.item)
            abertura = self.ac - 1
            if (v.tipo == "valor") != (abertura in item.saldos):
                raise ValueError(
                    f"{item_id}: {v.tipo} exige o item {'com' if v.tipo == 'valor' else 'sem'}"
                    f" saldo declarado em {abertura}"
                )
            self.saldo_documento(item_id, v.documento, h, v.valor_documento or 0.0,
                                 v.base_documento)  # fmt: skip
            registro |= {
                "situacao": "divergente" if v.base_documento == "custo" else "inconclusivo",
                "data": f"{abertura}-12-31",
                "declarado": item.saldos.get(abertura, 0.0),
                "no_documento": v.valor_documento,
                "base_documento": v.base_documento,
            }
        elif v.tipo == "titularidade":
            # Pela chave da especificação: o HMAC depende da chave do ambiente.
            registro |= {"situacao": "divergente", "em_nome_de": v.em_nome_de}
        else:
            registro |= {"situacao": "divergente", "ano_esperado": self.ac,
                         "ano_no_documento": v.ano_documento}  # fmt: skip
        self.divergencias.append(registro)


def gerar(spec: Spec, pseudonimizar: Callable[[str], str]) -> Gerado:
    g = _Gerador(spec, pseudonimizar)
    g.pessoas()
    for d in spec.dossies:
        g.dossie(d)
    versao = versao_carga(spec)
    gabarito = {
        "versao_carga": versao,
        "ano_calendario": spec.ano_calendario,
        "dossies": g.resumo,
        "supressoes": g.supressoes,
        "divergencias": g.divergencias,
        "atencao": g.atencao,
        "controles": g.controles,
        "outros": g.outros,
    }
    return Gerado(versao_carga=versao, nos=g.nos, rels=g.rels, gabarito=gabarito)


def plano_sintetico(gerado: Gerado, ambiente: str) -> dict[str, Any]:
    """Uma transação: guardas (nada fora do escopo sintético com as mesmas chaves),
    varredura do sintético fora do conjunto atual de chaves, merges e varredura de relações."""
    comandos: list[Comando] = comandos_merge(
        gerado.nos, gerado.rels, extras={"sintetico": True}, chaves=CHAVES_SINTETICAS
    )
    antes = [
        *guardas_sinteticas(gerado.nos, chaves=CHAVES_SINTETICAS, extras=GUARDAS_EXTRAS),
        *varredura_sintetica_por_chaves(gerado.nos, chaves=CHAVES_SINTETICAS),
    ]
    return plano(
        comandos,
        ambiente=ambiente,
        versao_carga=gerado.versao_carga,
        controle=CONTROLE,
        varredura=varredura_sintetica(),
        antes=antes,
    )


def gabarito_yaml(gerado: Gerado) -> str:
    cabecalho = (
        "# GERADO por `pipelines sinteticos` a partir de dossies.yaml. Não edite à mão.\n"
        "# Supressões e divergências introduzidas de propósito, com a verificação que deve\n"
        "# apontá-las. Refs no formato `Label:chave` (ADR 0001); pessoas pela chave da\n"
        "# especificação (o pseudônimo no grafo depende da PSEUDONIMO_KEY do ambiente).\n"
    )
    corpo = yaml.safe_dump(gerado.gabarito, allow_unicode=True, sort_keys=False, width=100)
    return cabecalho + corpo
