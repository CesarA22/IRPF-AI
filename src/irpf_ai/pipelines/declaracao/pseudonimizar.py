"""Pseudonimização LOCAL do arquivo da declaração (#338, opção B do #18). Sem LLM.

Entram o DBK original e a chave HMAC do AMBIENTE DE DESTINO. A chave de development vale só
para a carga em development; em production o pseudônimo é gerado lá, com a chave de lá. A
chave chega por parâmetro e nunca é gravada nem registrada. Saem:

- a ``DeclaracaoExtraida`` pseudonimizada. CPFs viram HMAC (``pseudonimizar_cpf``) e nomes de
  pessoa viram rótulo (``TITULAR-Dnn``, ``DEPENDENTE-n``, ``BENEFICIARIO-n``). Nascimento sai.
  Texto livre (discriminação, nome de fonte) passa por ``limpar_texto``. CNPJ de PJ fica;
- o ``Dicionario`` do dossiê (CPFs e nomes tirados do DBK), só em memória, para limpar os
  documentos do mesmo dossiê e contar o que sobrou (``residuos``), que precisa dar zero.

Nada aqui registra CPF, nome ou valor em log ou exceção. A saída só é gravada fora de
repositório git (``gravar_saida``).
"""

from __future__ import annotations

import copy
import dataclasses
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import SecretStr

from irpf_ai.core.security import cpf_valido, pseudonimizar_cpf, pseudonimizar_texto
from irpf_ai.pipelines.declaracao.dbk import Campo, ler_dbk
from irpf_ai.pipelines.declaracao.parser import DeclaracaoExtraida

# Campos que o leitor não devolve, mas que alimentam o dicionário (leiaute ARQ_IRPF).
NOME_DEPENDENTE = Campo(21, 60)  # registro 25, NM_DEPEND
CPF_CONJUGE = Campo(337, 11)  # registro 16, NR_CPF_CONJUGE

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_TELEFONE = re.compile(r"(?<!\d)(?:\(?\d{2}\)?\s?)?9?\d{4}-\d{4}(?!\d)")
_CEP = re.compile(r"(?<!\d)\d{5}-\d{3}(?!\d)")
_TOKEN = re.compile(r"(<cpf:[0-9a-f]{64}>)", re.IGNORECASE)  # grupo: split devolve os tokens
_CPF_CANDIDATO = re.compile(r"(?<!\d)\d{3}[.\s]?\d{3}[.\s]?\d{3}[-.\s]?\d{2}(?!\d)")


class ChaveAusenteError(ValueError):
    """Sem a chave do ambiente de destino não há pseudônimo (nunca usa um padrão)."""


def normalizar(texto: str) -> str:
    """Maiúsculas, sem acento, espaços simples: a forma em que nomes são comparados."""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", sem_acento).strip().upper()


@dataclass
class Dicionario:
    """Identificadores de pessoa do dossiê, tirados do DBK. Só em memória."""

    dossie: str
    cpfs: set[str] = field(default_factory=set, repr=False)  # 11 dígitos
    nomes: dict[str, str] = field(default_factory=dict, repr=False)  # normalizado → rótulo

    def nome(self, bruto: str, rotulo: str) -> str:
        n = normalizar(bruto)
        if len(n.split()) < 2:  # um prenome sozinho não identifica e corromperia o texto
            return rotulo
        return self.nomes.setdefault(n, rotulo)


def _digitos(cpf: str) -> str:
    return re.sub(r"\D", "", cpf)


def _linhas(conteudo: bytes, reg: str) -> list[str]:
    linhas = conteudo.decode("latin-1").split("\n")
    return [x.removesuffix("\r") for x in linhas if x[:2] == reg]


def limpar_texto(texto: str, dic: Dicionario, chave: SecretStr) -> str:
    """Nomes do dicionário → rótulo; CPF válido → token HMAC; e-mail, telefone e CEP → marca."""
    saida = normalizar(texto)
    for nome, rotulo in sorted(dic.nomes.items(), key=lambda x: -len(x[0])):
        saida = re.sub(rf"(?<![A-Z]){re.escape(nome)}(?![A-Z])", rotulo, saida)
    saida = pseudonimizar_texto(saida, chave)

    def marcas(parte: str) -> str:  # fora dos tokens: o hexadecimal tem sequências de dígitos
        parte = _EMAIL.sub("<EMAIL>", parte)
        return _TELEFONE.sub("<TELEFONE>", _CEP.sub("<CEP>", parte))

    partes = _TOKEN.split(saida)
    return "".join(x if i % 2 else marcas(x) for i, x in enumerate(partes))


def residuos(texto: str, dic: Dicionario) -> Counter[str]:
    """O que ainda é detectável no texto: precisa ser zero antes de qualquer carga."""
    n = normalizar(texto)
    sem_tokens = _TOKEN.sub(" ", n)
    c: Counter[str] = Counter()
    c["cpf"] = sum(1 for m in _CPF_CANDIDATO.finditer(sem_tokens) if cpf_valido(m.group()))
    c["cpf_do_dossie"] = sum(1 for x in dic.cpfs if x in _digitos(sem_tokens))
    c["email"] = len(_EMAIL.findall(n))
    c["cep"] = len(_CEP.findall(n))
    c["telefone"] = len(_TELEFONE.findall(sem_tokens))
    for nome in dic.nomes:
        partes = nome.split()
        c["nome"] += len(re.findall(rf"(?<![A-Z]){re.escape(nome)}(?![A-Z])", n))
        primeiro_ultimo = f"{partes[0]} {partes[-1]}"
        if primeiro_ultimo != nome:
            c["nome"] += len(re.findall(rf"(?<![A-Z]){re.escape(primeiro_ultimo)}(?![A-Z])", n))
    return +c


def pseudonimizar_dbk(
    conteudo: bytes, chave: SecretStr, dossie: str
) -> tuple[DeclaracaoExtraida, Dicionario]:
    """Lê o DBK e devolve a declaração pseudonimizada e o dicionário do dossiê."""
    if not chave.get_secret_value():
        raise ChaveAusenteError("chave HMAC do ambiente de destino ausente")
    d = ler_dbk(conteudo)
    dic = Dicionario(dossie)
    if d.cpf:
        dic.cpfs.add(_digitos(d.cpf))
    if d.nome:
        dic.nome(d.nome, f"TITULAR-{dossie}")
    for linha in _linhas(conteudo, "16"):
        conjuge = CPF_CONJUGE.fatia(linha).strip()
        if cpf_valido(conjuge):
            dic.cpfs.add(conjuge)
    for n, linha in enumerate(_linhas(conteudo, "25"), start=1):
        dic.nome(NOME_DEPENDENTE.fatia(linha), f"DEPENDENTE-{n}")
    for x in d.dependentes:
        if x.cpf:
            dic.cpfs.add(_digitos(x.cpf))
    rotulos_pf: dict[str, str] = {}
    for p in d.pagamentos:
        if len(_digitos(p.documento)) == 11:
            dic.cpfs.add(_digitos(p.documento))
            rotulos_pf[p.documento] = dic.nome(
                p.beneficiario, f"BENEFICIARIO-{len(rotulos_pf) + 1}"
            )

    s = copy.deepcopy(d)
    s.nome = f"TITULAR-{dossie}"
    s.cpf = pseudonimizar_cpf(d.cpf, chave) if d.cpf else None
    s.nascimento = None
    for x in s.dependentes:
        x.cpf = pseudonimizar_cpf(x.cpf, chave) if x.cpf else ""
        x.nascimento = ""
    for p in s.pagamentos:
        if p.documento in rotulos_pf:
            p.beneficiario = rotulos_pf[p.documento]
            p.documento = pseudonimizar_cpf(p.documento, chave)
        else:
            p.beneficiario = limpar_texto(p.beneficiario, dic, chave)
    for r in s.rendimentos_pj:
        r.fonte = limpar_texto(r.fonte, dic, chave)
    for b in s.bens:
        b.discriminacao = limpar_texto(b.discriminacao, dic, chave)
    for dv in s.dividas:
        dv.discriminacao = limpar_texto(dv.discriminacao, dic, chave)
    return s, dic


def textos(d: DeclaracaoExtraida) -> list[str]:
    """Todo texto livre da declaração pseudonimizada, para a conferência de resíduos."""
    saida = [d.nome or ""]
    saida += [p.beneficiario for p in d.pagamentos]
    saida += [r.fonte for r in d.rendimentos_pj]
    saida += [b.discriminacao for b in d.bens]
    saida += [x.discriminacao for x in d.dividas]
    return saida


def _dentro_de_repositorio(destino: Path) -> bool:
    return any((p / ".git").exists() for p in [destino.resolve(), *destino.resolve().parents])


def gravar_saida(d: DeclaracaoExtraida, destino: Path) -> None:
    """Grava a declaração pseudonimizada em JSON, só fora de repositório git."""
    if _dentro_de_repositorio(destino.parent):
        raise ValueError("a saída pseudonimizada não pode ficar dentro de um repositório git")
    dados = dataclasses.asdict(d)
    dados.pop("nome", None)  # o rótulo já está em pagamentos/dicionário; nada de nome solto
    destino.write_text(json.dumps(dados, ensure_ascii=False, default=str), encoding="utf-8")
