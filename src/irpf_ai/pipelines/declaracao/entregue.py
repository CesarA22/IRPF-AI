"""Declaração ENTREGUE do próprio ano (DBK pseudonimizado, #340) → Grafo 2. ADR 0017.

Estende o ADR 0006 só para a declaração entregue do mesmo ano-calendário do dossiê. Sem LLM.

- Um ``Dossie`` por titular, com o id ``CT-1NN`` dado pelo manifesto local (o mapa para o dossiê de
  origem nunca entra aqui). Status ``aberto`` e ``documentos_carregados = false``: os documentos de
  comprovação ainda não entraram (combinado com o Sinapse; ausente vale true).
- O DBK vira ``Documento`` ``TD-DECLARACAO-ENTREGUE``. A chave é o sha256 do JSON pseudonimizado
  (``serializar``), por isso muda com a chave do ambiente. Ele ``INTEGRA`` o dossiê e fica
  ``EM_NOME_DE`` o titular.
- Titular, dependentes e beneficiários PF são ``PessoaFisica {id_pseudonimo, rotulo}``, com o HMAC
  que o #340 já calculou com a chave do destino. Nome nunca entra.
- Bens e dívidas viram ``ItemPatrimonial``, com ``tipo_codigo`` pela tabela exata grupo/código →
  ``TipoItem``; sem tipo no núcleo fica nulo (candidato). Saldos de 31/12 dos dois anos com
  ``fonte_dado = declaracao`` e ``EXTRAIDO_DE`` o documento.
- Rendimentos de PJ e pagamentos viram ``FatoFiscal`` com ``fonte_dado = declaracao``, o código
  exato da Receita e a ``secao`` (número da ``SecaoDeclaracao``). A contraparte é
  ``PessoaJuridica {cnpj}`` ou ``PessoaFisica``.
- Uma carga só para todos os dossiês do manifesto (``carga = declaracao_entregue``). Os nós
  próprios levam ``escopo_carga = <dossiê>``. Pessoas e empresas são compartilhadas entre dossiês
  e não levam escopo. Em production, o plano vai sem limpeza: a entrada oficial (#303) não apaga.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from irpf_ai.pipelines.carga import (
    CHAVES,
    Comando,
    No,
    Ponta,
    Rel,
    comandos_merge,
    guardas_dono,
    guardas_existencia,
    plano,
)
from irpf_ai.pipelines.declaracao.carga import Mapeamento, NaoCarregavelError, tipo_item
from irpf_ai.pipelines.declaracao.pseudonimizar import (
    Dicionario,
    Pseudonimizada,
    ResiduoError,
    conferir,
    serializar,
)

DONO = "declaracao_entregue"
TIPO_DOCUMENTO = "TD-DECLARACAO-ENTREGUE"
STATUS_DOSSIE = "aberto"
RENDIMENTO_PJ, PAGAMENTO = "rendimento_tributavel_pj", "pagamento_dedutivel"
SECAO = {RENDIMENTO_PJ: 3, PAGAMENTO: 9}  # SecaoDeclaracao.numero
ID_DOSSIE = re.compile(r"^CT-1\d{2}$")
_HMAC = re.compile(r"^[0-9a-f]{64}$")
_PROPRIOS = ("Dossie", "Documento", "ItemPatrimonial", "Saldo", "FatoFiscal")
_SOMANDO = ("Dossie", "PessoaFisica", "PessoaJuridica")  # SET +=: outras etapas também gravam
_COMPARTILHADOS = ("PessoaFisica", "PessoaJuridica")
# Na conferência do plano: pseudônimos e hashes (64 hex exatos) e valores numéricos do JSON, que o
# código gera de Decimal e int, viram marcador. Os textos passam inteiros pela conferência.
_HASH_JSON = re.compile(r'"[0-9a-f]{64}"')
_TOKEN = re.compile(r"<cpf:[0-9a-f]{64}>")
_TOKEN_NEUTRO = "<cpf:" + "a" * 64 + ">"  # sem algarismos; as heurísticas de nome seguem valendo
_NUMERO_JSON = re.compile(r"(?<=: )-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?=[,}\]])")


@dataclass(frozen=True)
class Entrada:
    """Um titular do manifesto: o id do dossiê e a saída do #340 com a chave do destino."""

    dossie: str
    resultado: Pseudonimizada = field(repr=False)


@dataclass(frozen=True)
class Mapeado:
    nos: list[No]
    rels: list[Rel]
    versao_carga: str
    resumo: dict[str, dict[str, int]]  # por dossiê: só contagens
    dicionarios: list[Dicionario] = field(repr=False)


def _letras(texto: str, n: int = 10) -> str:
    """Sufixo por conteúdo sem algarismos: um id gerado nunca forma CPF com o vizinho."""
    h = hashlib.sha256(texto.encode()).hexdigest()[:n]
    return "".join("ghijklmnop"[int(c)] if c.isdigit() else c for c in h)


def _valor(v: Decimal) -> float:
    return float(v)


def _cnpj(documento: str) -> str:
    """Chave de ``PessoaJuridica`` como a dos sintéticos: só letras e algarismos."""
    return re.sub(r"[^0-9A-Z]", "", documento.upper())


def pais_iso(m: Mapeamento, codigo: str | None) -> str:
    """O DBK traz só o código do país: ele precisa estar na tabela, senão a carga recusa."""
    pais = m.paises.get(codigo or "")
    if pais is None:
        raise NaoCarregavelError(f"país {codigo or '(vazio)'} sem mapeamento na tabela de países")
    return pais.iso2


class _Mapeador:
    def __init__(self, m: Mapeamento) -> None:
        self.m = m
        self.nos: list[No] = []
        self.rels: list[Rel] = []
        self.pessoas: dict[str, tuple[int, str]] = {}  # HMAC → (prioridade, rótulo)
        self.empresas: dict[str, str] = {}  # CNPJ → nome
        self.resumo: dict[str, dict[str, int]] = {}

    def pessoa(self, hmac: str, prioridade: int, rotulo: str) -> tuple[str, str]:
        if not _HMAC.match(hmac):
            raise NaoCarregavelError("pessoa sem pseudônimo válido")
        atual = self.pessoas.get(hmac)
        if atual is None or prioridade < atual[0]:
            self.pessoas[hmac] = (prioridade, rotulo)
        return ("PessoaFisica", hmac)

    def empresa(self, documento: str, nome: str) -> tuple[str, str]:
        cnpj = _cnpj(documento)
        self.empresas.setdefault(cnpj, nome)
        return ("PessoaJuridica", cnpj)

    def declaracao(self, e: Entrada) -> None:
        d, ct = e.resultado.declaracao, e.dossie
        if d.exercicio is None or d.ano_calendario is None or d.cpf is None:
            raise NaoCarregavelError(f"{ct}: identificação incompleta")  # _validar já barra
        ac, marca = d.ano_calendario, {"escopo_carga": ct}
        vistos: Counter[str] = Counter()

        def unico(base: str) -> str:
            vistos[base] += 1
            return base if vistos[base] == 1 else f"{base}-{vistos[base]}"

        doc_hash = hashlib.sha256(serializar(e.resultado)).hexdigest()
        doc, dossie = ("Documento", doc_hash), ("Dossie", ct)
        titular = self.pessoa(d.cpf, 0, f"{ct}/TITULAR")
        self.nos += [
            No("Dossie", ct, {"id": ct, "exercicio": d.exercicio, "ano_calendario": ac,
                              **marca}),
            No("Documento", doc_hash, {"hash": doc_hash, "tipo_codigo": TIPO_DOCUMENTO,
                                       "ano_calendario": ac, "exercicio": d.exercicio,
                                       "descricao": "Declaração de Ajuste Anual entregue "
                                                    f"(exercício {d.exercicio})", **marca}),
        ]  # fmt: skip
        self.rels += [
            Rel("TITULAR_DE", titular, dossie),
            Rel("INTEGRA", doc, dossie),
            Rel("EM_NOME_DE", doc, titular),
        ]
        c: Counter[str] = Counter()
        for n, dep in enumerate(d.dependentes, start=1):
            if not dep.cpf:
                c["dependentes_sem_cpf"] += 1
                continue
            ref = self.pessoa(dep.cpf, 1, f"{ct}/DEPENDENTE-{n}")
            self.rels.append(Rel("DEPENDENTE_EM", ref, dossie, {"codigo_relacao": dep.codigo}))
            c["dependentes"] += 1

        def item(natureza: str, base: str, texto: str, props: dict[str, Any], pagina: int,
                 saldos: tuple[Decimal, Decimal]) -> None:  # fmt: skip
            iid = unico(f"{ct}/{base}-{_letras(texto)}")
            todas = {"id": iid, "natureza": natureza, "identificador": texto, **props, **marca}
            self.nos.append(No("ItemPatrimonial", iid, {k: v for k, v in todas.items()
                                                        if v is not None}))  # fmt: skip
            ref = ("ItemPatrimonial", iid)
            self.rels += [Rel("POSSUI", titular, ref, {"percentual": 100.0}),
                          Rel("REFERE_SE_A", doc, ref)]  # fmt: skip
            for ano, valor in zip((ac - 1, ac), saldos, strict=True):
                data = f"{ano}-12-31"
                sid = f"{iid}/saldo/{data}/declaracao"
                self.nos.append(No("Saldo", sid, {"id": sid, "data": data, "valor": _valor(valor),
                                                  "moeda": "BRL", "base": "custo",
                                                  "fonte_dado": "declaracao", **marca}))  # fmt: skip
                self.rels += [
                    Rel("TEM_SALDO", ref, ("Saldo", sid)),
                    Rel("EXTRAIDO_DE", ("Saldo", sid), doc, {"pagina": pagina, "confianca": 1.0}),
                ]

        for b in d.bens:
            iso = pais_iso(self.m, b.pais_codigo)
            tipo = tipo_item(self.m, b.grupo, b.codigo, exterior=iso != "BR")
            c["bens"] += 1
            c["itens_sem_tipo"] += tipo is None
            item("ativo", f"bem/{b.grupo}{b.codigo}", b.discriminacao,
                 {"tipo_codigo": tipo, "pais": iso, "grupo_receita": b.grupo,
                  "codigo_receita": b.codigo}, b.pagina, (b.saldo_anterior, b.saldo_atual))  # fmt: skip
        for dv in d.dividas:
            c["dividas"] += 1
            item("passivo", f"divida/{dv.codigo}", dv.discriminacao,
                 {"tipo_codigo": self.m.dividas, "codigo_receita": dv.codigo}, dv.pagina,
                 (dv.saldo_anterior, dv.saldo_atual))  # fmt: skip

        def fato(base: str, props: dict[str, Any], contraparte: tuple[str, str], pagina: int,
                 conteudo: str) -> None:  # fmt: skip
            fid = unico(f"{ct}/fato/{base}-{_letras(conteudo)}")
            ref = ("FatoFiscal", fid)
            self.nos.append(No("FatoFiscal", fid, {"id": fid, "fonte_dado": "declaracao",
                                                   "ano_calendario": ac,
                                                   "secao": SECAO[props["natureza"]], **props,
                                                   **marca}))  # fmt: skip
            self.rels += [
                Rel("CONTEM", dossie, ref),
                Rel("BENEFICIARIO", ref, titular),
                Rel("CONTRAPARTE", ref, contraparte),
                Rel("EXTRAIDO_DE", ref, doc, {"pagina": pagina, "confianca": 1.0}),
            ]

        for r in d.rendimentos_pj:
            if not r.cnpj:
                raise NaoCarregavelError("rendimento de PJ sem CNPJ válido")
            c["rendimentos_pj"] += 1
            fato("rendimento-pj", {"natureza": RENDIMENTO_PJ, "valor": _valor(r.rendimentos),
                                   "imposto": _valor(r.imposto_retido),
                                   "previdencia": _valor(r.previdencia),
                                   "decimo_terceiro": _valor(r.decimo_terceiro),
                                   "irrf_decimo_terceiro": _valor(r.irrf_decimo_terceiro)},
                 self.empresa(r.cnpj, r.fonte), r.pagina, f"{r.cnpj}|{r.rendimentos}")  # fmt: skip
        for p in d.pagamentos:
            if _HMAC.match(p.documento):
                parte = self.pessoa(p.documento, 2, f"{ct}/{p.beneficiario}")
            elif p.documento:
                parte = self.empresa(p.documento, p.beneficiario)
            else:
                raise NaoCarregavelError("pagamento sem documento válido")
            c["pagamentos"] += 1
            fato(f"pagamento/{p.codigo}", {"natureza": PAGAMENTO, "codigo": p.codigo,
                                           "valor": _valor(p.valor_pago),
                                           "parcela_nao_dedutivel":
                                               _valor(p.parcela_nao_dedutivel)},
                 parte, p.pagina, f"{p.documento}|{p.beneficiario}|{p.valor_pago}")  # fmt: skip
        self.resumo[ct] = dict(c)

    def compartilhados(self) -> None:
        for hmac, (_, rotulo) in sorted(self.pessoas.items()):
            self.nos.append(No("PessoaFisica", hmac, {"id_pseudonimo": hmac, "rotulo": rotulo}))
        for cnpj, nome in sorted(self.empresas.items()):
            self.nos.append(No("PessoaJuridica", cnpj, {"cnpj": cnpj, "nome": nome}))


def _validar(entradas: Sequence[Entrada]) -> None:
    dossies = [e.dossie for e in entradas]
    if not entradas:
        raise NaoCarregavelError("manifesto vazio")
    if len(set(dossies)) != len(dossies):
        raise NaoCarregavelError("id de dossiê repetido no manifesto")
    titulares: set[str] = set()
    for e in entradas:
        if not ID_DOSSIE.match(e.dossie):
            raise NaoCarregavelError("id de dossiê fora do padrão CT-1NN")
        if not isinstance(e.resultado, Pseudonimizada):
            raise NaoCarregavelError("só a saída da pseudonimização (#340) carrega")
        d = e.resultado.declaracao
        if e.resultado.pendencias:
            raise NaoCarregavelError(f"{e.dossie}: pendência de revisão na pseudonimização")
        if d.status != "ok":
            raise NaoCarregavelError(f"{e.dossie}: status {d.status}; só declaração 'ok' carrega")
        if d.exercicio is None or d.ano_calendario is None or not _HMAC.match(d.cpf or ""):
            raise NaoCarregavelError(f"{e.dossie}: identificação incompleta")
        if d.cpf in titulares:
            raise NaoCarregavelError("titular repetido: um DBK por titular e exercício")
        titulares.add(d.cpf or "")
        # A mesma conferência dos bytes finais do #340, antes de qualquer plano.
        sobra = conferir(serializar(e.resultado), e.resultado.dicionario)
        if sobra:
            raise ResiduoError(sobra)


def _versao(nos: Iterable[No], rels: Iterable[Rel]) -> str:
    conteudo: list[Any] = [[n.label, n.chave, dict(n.props)] for n in nos]
    conteudo += [[r.tipo, r.de, r.para, dict(r.props)] for r in rels]
    bruto = json.dumps(conteudo, sort_keys=True, default=str)
    return "entregue-" + hashlib.sha256(bruto.encode()).hexdigest()[:12]


def mapear(entradas: Sequence[Entrada], mapeamento: Mapeamento) -> Mapeado:
    """Declarações pseudonimizadas → nós e relações. Recusa antes de qualquer escrita."""
    _validar(entradas)
    mp = _Mapeador(mapeamento)
    for e in sorted(entradas, key=lambda x: x.dossie):
        mp.declaracao(e)
    mp.compartilhados()
    return Mapeado(
        nos=mp.nos,
        rels=mp.rels,
        versao_carga=_versao(mp.nos, mp.rels),
        resumo=mp.resumo,
        dicionarios=[e.resultado.dicionario for e in entradas],
    )


# ---------------------------------------------------------------------------- plano


def normativos(m: Mapeado) -> list[Ponta]:
    """O que o plano cita do Grafo 1 por código exato: o tipo do documento, os ``TipoItem`` e as
    ``SecaoDeclaracao`` dos fatos. Sem eles no destino, a carga não entra (o seed vem antes)."""
    pontas: set[Ponta] = {("TipoDocumento", TIPO_DOCUMENTO)}
    for n in m.nos:
        if n.label == "ItemPatrimonial" and n.props.get("tipo_codigo"):
            pontas.add(("TipoItem", n.props["tipo_codigo"]))
        if n.label == "FatoFiscal":
            pontas.add(("SecaoDeclaracao", n.props["secao"]))
    return sorted(pontas, key=str)


def _guardas(m: Mapeado) -> list[Comando]:
    """Aborta se falta no destino um nó do Grafo 1 citado por código; se um nó do plano já existe
    com outro dono, ou sem dono e nunca retirado por esta carga (nós próprios), ou do escopo
    sintético (#11)."""
    comandos = [*guardas_existencia(normativos(m)), *guardas_dono(m.nos, DONO)]
    por_label: dict[str, list[Any]] = defaultdict(list)
    for n in m.nos:
        por_label[n.label].append(n.chave)
    for label, valores in sorted(por_label.items()):
        chave = CHAVES[label][1]
        alheio = (
            "OR (n.carga IS NULL AND coalesce(n.retirado_de, '') <> $dono) "
            if label in _PROPRIOS
            else ""
        )
        comandos.append(Comando(
            f"UNWIND $valores AS v MATCH (n:{label} {{{chave}: v}}) "
            f"WHERE coalesce(n.sintetico, false) {alheio}RETURN count(n) AS colisoes",
            {"valores": valores, "dono": DONO, "alvo": f"{label} sintético ou de outra origem"},
            guarda=True,
        ))  # fmt: skip
    return comandos


def _varredura(m: Mapeado) -> list[Comando]:
    """Só development/staging: o que esta carga gravou antes e saiu do plano perde as relações
    dela; sem outro vínculo, é apagado. Depois, relações desta carga não regravadas."""
    por_label: dict[str, list[Any]] = defaultdict(list)
    for n in m.nos:
        por_label[n.label].append(n.chave)
    comandos = [
        Comando(
            f"MATCH (n:{label} {{carga: $dono}}) WHERE NOT n.{CHAVES[label][1]} IN $chaves "
            "SET n.carga = null, n.retirado_de = $dono, n.retirado_da_carga = $versao_carga",
            {"dono": DONO, "chaves": por_label.get(label, [])},
        )
        for label in (*_PROPRIOS, *_COMPARTILHADOS)
    ]
    return [
        *comandos,
        Comando(
            "MATCH (n:Contribuinte {retirado_da_carga: $versao_carga, retirado_de: $dono})"
            "-[r {carga: $dono}]-() DELETE r",
            {"dono": DONO},
        ),
        Comando(
            "MATCH (n:Contribuinte {retirado_da_carga: $versao_carga, retirado_de: $dono}) "
            "WHERE NOT EXISTS { (n)--() } DELETE n",
            {"dono": DONO},
        ),
        Comando(
            "MATCH (:Contribuinte)-[r {carga: $dono}]->() WHERE r.versao_carga <> $versao_carga "
            "DELETE r",
            {"dono": DONO},
        ),
    ]


def plano_entregue(m: Mapeado, ambiente: str) -> dict[str, Any]:
    """Plano numa transação. Em production, sem varredura: a entrada oficial não apaga."""
    exatos = [n for n in m.nos if n.label not in _SOMANDO]
    somando = [n for n in m.nos if n.label in _SOMANDO]
    dossies = [n.chave for n in m.nos if n.label == "Dossie"]
    comandos = [
        *comandos_merge(exatos, [], extras={"carga": DONO}),
        # Dossiê (outras etapas gravam nele) e pessoas e empresas, que podem ser de mais de um
        # dossiê: SET +=, sem apagar o que não é desta carga.
        *comandos_merge(somando, [], extras={"carga": DONO}, substituir=False),
        # Só na criação: depois, o status é de quem conduz o dossiê e a marca é da carga dos
        # documentos (o Sinapse lê ausente como true).
        Comando(
            "UNWIND $valores AS v MATCH (n:Dossie {id: v}) "
            "SET n.status = coalesce(n.status, $status), "
            "n.documentos_carregados = coalesce(n.documentos_carregados, false)",
            {"valores": dossies, "status": STATUS_DOSSIE},
        ),
        *comandos_merge([], m.rels, extras={}, externos=[(n.label, n.chave) for n in m.nos],
                        dono=DONO),
    ]  # fmt: skip
    return plano(
        comandos,
        ambiente=ambiente,
        versao_carga=m.versao_carga,
        controle=DONO,
        varredura=[] if ambiente == "production" else _varredura(m),
        antes=_guardas(m),
    )


def conferir_plano(conteudo: bytes, dicionarios: Sequence[Dicionario]) -> Counter[str]:
    """Os bytes do plano pela mesma conferência do #340, com o dicionário de cada dossiê.
    Pseudônimos e hashes (64 hex exatos) e números do JSON viram marcador antes."""
    texto = _HASH_JSON.sub('"<hash>"', conteudo.decode("utf-8"))
    neutro = _NUMERO_JSON.sub("0", _TOKEN.sub(_TOKEN_NEUTRO, texto)).encode("utf-8")
    total: Counter[str] = Counter()
    for dic in dicionarios or [Dicionario("")]:
        total |= conferir(neutro, dic)
    return +total


def serializar_plano(p: dict[str, Any], dicionarios: Sequence[Dicionario]) -> bytes:
    """Os bytes do plano, só se a conferência der zero (``ResiduoError`` só com contagens)."""
    conteudo = json.dumps(p, ensure_ascii=False, sort_keys=True).encode("utf-8")
    sobra = conferir_plano(conteudo, dicionarios)
    if sobra:
        raise ResiduoError(sobra)
    return conteudo
