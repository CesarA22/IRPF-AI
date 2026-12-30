"""Pseudonimização LOCAL do arquivo da declaração (#338, opção B do #18). Sem LLM.

Entram o DBK original e a chave HMAC do AMBIENTE DE DESTINO. A chave de development vale só
para a carga em development; em production o pseudônimo é gerado lá, com a chave de lá. Toda
entrada pública exige a chave por parâmetro: se ela faltar, vier vazia ou só com espaços, o
módulo levanta ``ChaveAusenteError`` sem consultar a configuração. A chave nunca é gravada nem
registrada.

``pseudonimizar_dbk`` devolve uma ``Pseudonimizada`` com a declaração e o ``Dicionario`` do
dossiê. O dicionário fica só em memória e reúne CPFs, nomes, datas de nascimento, endereço,
telefones, contas e outros números tirados dos campos do próprio DBK.

- O CPF do titular, dos dependentes e dos beneficiários PF vira HMAC. O nome vira rótulo
  (``TITULAR-Dnn``, ``DEPENDENTE-n``, ``BENEFICIARIO-n``, ``FONTE-n``).
- Documento que não é CPF nem CNPJ válido: o nome vira rótulo e o documento sai vazio.
- CNPJ de PJ fica. O nascimento sai.
- Texto livre (``limpar_texto``):
  - os nomes do dicionário e suas variantes, as datas de nascimento, o endereço e os números do
    dicionário saem;
  - o CPF passa pela regra flexível do chat (#254), com a chave do destino;
  - o CPF formatado com DV inválido, o e-mail, o CEP, o telefone e a agência/conta saem;
  - o nome colado a um CPF sai.

``gravar_saida`` só aceita uma ``Pseudonimizada`` e só grava fora de repositório git. A
conferência (``conferir``) roda sobre os BYTES FINAIS gravados, com o detector da varredura de
privacidade do #254 e as demais categorias. Qualquer resíduo desfaz a gravação e levanta
``ResiduoError``, só com as contagens. Nada aqui registra CPF, nome ou valor em log ou exceção.
"""

from __future__ import annotations

import contextlib
import copy
import dataclasses
import json
import os
import re
import tempfile
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr

from irpf_ai.core.security import (
    cnpj_valido,
    cpf_valido,
    pseudonimizar_cpf,
    pseudonimizar_preservando,
)
from irpf_ai.db.varredura_cpf import contar
from irpf_ai.pipelines.declaracao.dbk import Campo, ler_dbk
from irpf_ai.pipelines.declaracao.parser import DeclaracaoExtraida

# Campos do leiaute ARQ_IRPF que o leitor não devolve, mas que alimentam o dicionário.
NOME_DEPENDENTE = Campo(21, 60)  # 25: NM_DEPEND
_DOCUMENTOS = {
    # 16: cônjuge, procurador, responsável, fonte principal
    "16": (Campo(337, 11), Campo(455, 11), Campo(547, 11), Campo(430, 14)),
    "21": (Campo(14, 14),),  # NR_PAGADOR
    "26": (Campo(21, 14),),  # NR_BENEF
    "27": (Campo(1042, 14), Campo(1090, 11)),  # NM_CPFCNPJ, NR_CPF_BENEFIC
}
_NUMEROS = {
    "16": (Campo(175, 9), Campo(326, 11), Campo(510, 20)),  # CEP, NIT/PIS, conta
    "25": (Campo(101, 11),),  # NIT/PIS
    "27": (Campo(684, 9), Campo(1104, 20)),  # CEP, conta
}
_TELEFONES = {
    "16": ((Campo(348, 4), Campo(498, 11)), (Campo(486, 2), Campo(488, 9))),
    "25": ((Campo(203, 2), Campo(205, 9)),),
}
_LOGRADOUROS: dict[str, tuple[Campo | None, Campo]] = {
    "16": (Campo(74, 15), Campo(89, 40)),  # TIP_LOGRA, NM_LOGRA
    "27": (None, Campo(558, 40)),
}

_TOKEN = re.compile(r"(<cpf:[0-9a-f]{64}>)", re.IGNORECASE)  # grupo: split devolve os tokens
_PROTEGIDO = re.compile(r"<cpf:[0-9a-f]{64}>|(?<![0-9a-z])[0-9a-f]{32,}(?![0-9a-z])", re.I)
_SEP = r"[\s.\-/\u2010-\u2015\u00b7]*"
_CPF_AMPLO = re.compile(rf"(?<!\d)\d{{3}}{_SEP}\d{{3}}{_SEP}\d{{3}}{_SEP}\d{{2}}(?!\d)")
_CPF_FORMATADO = re.compile(r"(?<!\d)\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)")
_EMAIL = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.IGNORECASE)
_CEP = re.compile(
    r"(?<!\d)\d{2}\.?\d{3}\s?-\s?\d{3}(?!\d)|\bCEP\W{0,3}\d{2}\.?\d{3}\s?-?\s?\d{3}(?!\d)"
)
_TELEFONE = re.compile(
    # dois anos ("2019-2020") não são telefone
    r"(?<!\d)(?!(?:19|20)\d{2}\s*-\s*(?:19|20)\d{2}(?!\d))"
    r"(?:\(?\d{2}\)?\s*)?9?\d{4}\s*-\s*\d{4}(?!\d)"
    r"|\(\d{2}\)\s*9?\d{4}\s?\d{4}(?!\d)"
    r"|\+55\W{0,2}\d{2}\W{0,2}9?\d{4}\W?\d{4}(?!\d)"
    r"|\b(?:TEL|TELEFONE|FONE|CEL|CELULAR|WHATSAPP|WHATS)\b\W{0,3}"
    r"(?:\d{2}\W{0,2})?9?\d{4}\W?\d{4}(?!\d)"
)
_CONTA = re.compile(
    r"\b(?:AG|AGENCIA|C/C|CC|CONTA(?:\s+(?:CORRENTE|POUPANCA|SALARIO|INVESTIMENTO))?)"
    r"\.?\s*(?:N[O0]?\.?\s*)?[:\-]?\s*(\d[\d.\-]{2,}X?)"
)
_FORMATO_CPF = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
_FORMATO_CNPJ = re.compile(r"[0-9A-Z]{2}\.[0-9A-Z]{3}\.[0-9A-Z]{3}/[0-9A-Z]{4}-\d{2}")

# Nome colado a um CPF ("EMPRESTIMO DE FULANO DE TAL, CPF <cpf:...>").
_ANTES_DE_CPF = re.compile(
    r"((?:[A-Z]{2,} ){0,7}[A-Z]{2,})"
    r"( ?[,(\-]? ?(?:CPF(?:/MF)? ?(?:N[O0]?\.? ?)?[:\-]? ?)?)(?=<cpf:)",
    re.IGNORECASE,
)


def _conjunto(palavras: str) -> frozenset[str]:
    return frozenset(palavras.split())


_PARTICULAS = _conjunto("DE DA DO DAS DOS E")
_TITULOS = _conjunto("SR SRA DR DRA")
_SEM_NOME = _conjunto(
    "A AO AOS AS O OS PARA COM POR PELO PELA EM NO NA NOS NAS SOB ENTRE CONTRA SR SRA DR DRA "
    "EMPRESTIMO CONTA SALDO IMOVEL APARTAMENTO CASA TERRENO ADQUIRIDO ADQUIRIDA VENDIDO VENDIDA "
    "DOADO DOADA DOACAO RECEBIDO RECEBIDA HERANCA PAGO PAGA CONCEDIDO CONCEDIDA CREDITO DEBITO "
    "DIVIDA MUTUO SOCIO SOCIA CONJUGE FILHO FILHA PAI MAE IRMAO IRMA ESPOSA MARIDO QUOTAS ACOES "
    "VALOR REFERENTE CONFORME LTDA"
)
_ANTES_DO_NUMERO = _conjunto("CPF MF NO NUMERO INSCRITO INSCRITA PORTADOR PORTADORA SOB")


class ChaveAusenteError(ValueError):
    """Sem a chave do ambiente de destino não há pseudônimo (nunca usa um padrão)."""


class EntradaInseguraError(ValueError):
    """O arquivo não permite pseudonimizar com segurança (mensagem sem valores)."""


class GravacaoError(RuntimeError):
    """A saída não pôde ser gravada (mensagem neutra, sem caminho)."""


class ResiduoError(RuntimeError):
    """A saída ainda tem algo detectável. A mensagem só traz as contagens."""

    def __init__(self, contagens: Counter[str]) -> None:
        self.contagens = contagens
        resumo = ", ".join(f"{k}={v}" for k, v in sorted(contagens.items()))
        super().__init__(f"resíduos detectáveis na saída: {resumo}")


def _exigir_chave(chave: object) -> SecretStr:
    if not isinstance(chave, SecretStr) or not chave.get_secret_value().strip():
        raise ChaveAusenteError("chave HMAC do ambiente de destino ausente")
    return chave


def normalizar(texto: str) -> str:
    """Maiúsculas, sem acento, espaços simples: a forma em que nomes são comparados."""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", sem_acento).strip().upper()


def _variantes(nome: str) -> set[str]:
    """Nome inteiro, sem partículas, primeiro e último, dois primeiros, dois últimos."""
    partes = [p for p in nome.split() if p not in _TITULOS]
    nucleo = [p for p in partes if p not in _PARTICULAS]
    v = {" ".join(partes)}
    if len(nucleo) >= 2:
        v |= {" ".join(nucleo), f"{nucleo[0]} {nucleo[-1]}"}
    if len(nucleo) >= 3:
        v |= {f"{nucleo[0]} {nucleo[1]}", " ".join(nucleo[-2:])}
    return {x for x in v if len(x.split()) >= 2}


def _so_digitos(texto: str) -> str:
    return re.sub(r"[^0-9]", "", texto)


@dataclass
class Dicionario:
    """Identificadores do dossiê, tirados do DBK. Só em memória; fora do ``repr``."""

    dossie: str
    cpfs: set[str] = field(default_factory=set, repr=False)  # 11 dígitos
    nomes: dict[str, str] = field(default_factory=dict, repr=False)  # variante → rótulo
    datas: set[str] = field(default_factory=set, repr=False)  # DDMMAAAA
    enderecos: set[str] = field(default_factory=set, repr=False)
    numeros: set[str] = field(default_factory=set, repr=False)  # 8 dígitos ou mais

    def nome(self, bruto: str, rotulo: str) -> str:
        """Registra o nome e as variantes; devolve o rótulo de quem já estava registrado."""
        n = normalizar(bruto)
        if n in self.nomes:
            return self.nomes[n]
        for v in _variantes(n):
            self.nomes.setdefault(v, rotulo)
        return rotulo

    def documento(self, bruto: str) -> None:
        """CPF (inclusive com zeros à esquerda) e números longos que não são CNPJ válido."""
        s = bruto.strip().upper()
        d = _so_digitos(s)
        if len(d) == 14 and d.startswith("000") and cpf_valido(d[3:]):
            self.cpfs.add(d[3:])
        elif len(s) == 14 and cnpj_valido(s):
            return
        if len(d) == 11 and cpf_valido(d):
            self.cpfs.add(d)
        if len(d) >= 8:
            self.numeros.add(d)

    def numero(self, bruto: str) -> None:
        d = _so_digitos(bruto)
        if len(d) >= 8 and len(set(d)) > 1:
            self.numeros.add(d)

    def data(self, bruto: str) -> None:
        d = _so_digitos(bruto)
        if len(d) == 8 and len(set(d)) > 1:
            self.datas.add(d)

    def endereco(self, tipo: str, nome: str) -> None:
        n = normalizar(nome)
        if len(n) >= 5:
            self.enderecos.add(n)
            if tipo.strip():
                self.enderecos.add(normalizar(f"{tipo} {nome}"))


@dataclass(frozen=True)
class Pseudonimizada:
    """O que ``pseudonimizar_dbk`` devolve e o único tipo que ``gravar_saida`` aceita."""

    declaracao: DeclaracaoExtraida
    dicionario: Dicionario = field(repr=False)


@lru_cache(maxsize=4096)
def _palavras(texto: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Z0-9]){re.escape(texto)}(?![A-Z0-9])")


@lru_cache(maxsize=4096)
def _numero(digitos: str) -> re.Pattern[str]:
    return re.compile(r"(?<!\d)" + r"[\s.\-/()]{0,2}".join(digitos) + r"(?!\d)")


@lru_cache(maxsize=256)
def _data(ddmmaaaa: str) -> re.Pattern[str]:
    dd, mm, aaaa = ddmmaaaa[:2], ddmmaaaa[2:4], ddmmaaaa[4:]
    d, m = f"0?{int(dd)}", f"0?{int(mm)}"
    sep = r"\s?[/.\-]\s?"
    return re.compile(rf"(?<!\d)(?:{d}{sep}{m}{sep}(?:{aaaa}|{aaaa[2:]})|{ddmmaaaa})(?!\d)")


def _nome_antes_do_cpf(palavras: list[str]) -> tuple[int, int]:
    """O trecho [início, fim) das palavras, contadas do fim, que forma o nome."""
    fim = len(palavras)
    while fim and palavras[fim - 1].upper() in _ANTES_DO_NUMERO | _PARTICULAS:
        fim -= 1
    inicio, nucleo = fim, 0
    while inicio and fim - inicio < 6:
        w = palavras[inicio - 1].upper()
        if w in _SEM_NOME or (w in _PARTICULAS and nucleo >= 2):
            break
        nucleo += w not in _PARTICULAS
        inicio -= 1
    while inicio < fim and palavras[inicio].upper() in _PARTICULAS:
        inicio += 1
    return inicio, fim


def _trocar_nome_antes_do_cpf(texto: str) -> tuple[str, int]:
    achados = 0

    def trocar(m: re.Match[str]) -> str:
        nonlocal achados
        palavras = m.group(1).split(" ")
        inicio, fim = _nome_antes_do_cpf(palavras)
        if inicio >= fim:
            return m.group(0)
        achados += 1
        return " ".join([*palavras[:inicio], "<PESSOA>", *palavras[fim:]]) + m.group(2)

    return _ANTES_DE_CPF.sub(trocar, texto), achados


def _mascarar(parte: str, dic: Dicionario, chave: SecretStr) -> str:
    """Fora dos tokens: números do dicionário, CPF em formato largo, contatos e contas."""
    for num in sorted(dic.numeros | dic.cpfs, key=len, reverse=True):
        parte = _numero(num).sub("<NUMERO>", parte)

    def cpf(m: re.Match[str]) -> str:
        d = _so_digitos(m.group(0))
        return f"<cpf:{pseudonimizar_cpf(d, chave)}>" if cpf_valido(d) else m.group(0)

    parte = _CPF_AMPLO.sub(cpf, parte)
    parte = _CPF_FORMATADO.sub("<DOCUMENTO>", parte)  # o válido já virou token: DV inválido
    parte = _EMAIL.sub("<EMAIL>", parte)
    parte = _CEP.sub("<CEP>", parte)
    parte = _TELEFONE.sub("<TELEFONE>", parte)
    return _CONTA.sub(lambda m: m.group(0)[: m.start(1) - m.start(0)] + "<CONTA>", parte)


def limpar_texto(texto: str, dic: Dicionario, chave: SecretStr) -> str:
    """Texto livre sem nada que o dicionário ou os padrões reconheçam (ver o módulo)."""
    chave = _exigir_chave(chave)
    s = normalizar(texto)
    for nome, rotulo in sorted(dic.nomes.items(), key=lambda x: -len(x[0])):
        s = _palavras(nome).sub(rotulo, s)
    for endereco in sorted(dic.enderecos, key=len, reverse=True):
        s = _palavras(endereco).sub("<ENDERECO>", s)
    for data in dic.datas:
        s = _data(data).sub("<DATA>", s)
    s = pseudonimizar_preservando(s, chave)
    partes = _TOKEN.split(s)
    s = "".join(x if i % 2 else _mascarar(x, dic, chave) for i, x in enumerate(partes))
    return _trocar_nome_antes_do_cpf(s)[0]


def conferir(conteudo: bytes, dic: Dicionario) -> Counter[str]:
    """O que ainda é detectável nos bytes: precisa ser zero antes de qualquer carga.

    CPF pelo detector da varredura de privacidade (#254, ``varredura_cpf.contar``) e por um
    padrão mais largo; mais os números, nomes, datas e endereços do dicionário, e-mail, CEP,
    telefone, agência/conta e nome colado a um CPF.
    """
    texto = conteudo.decode("utf-8", errors="replace")
    n = normalizar(texto)
    sem = _PROTEGIDO.sub(" ", n)
    segmentos = [_so_digitos(m.group(0)) for m in re.finditer(r"\d[\d\s.\-/()]*", sem)]
    c: Counter[str] = Counter()
    c["cpf"] = contar(texto).total
    c["cpf_formatado"] = len(_CPF_FORMATADO.findall(sem))
    c["cpf_amplo"] = sum(1 for m in _CPF_AMPLO.finditer(sem) if cpf_valido(_so_digitos(m[0])))
    c["numero_do_dossie"] = sum(
        1 for num in dic.numeros | dic.cpfs if any(num in seg for seg in segmentos)
    )
    c["email"] = len(_EMAIL.findall(sem))
    c["cep"] = len(_CEP.findall(sem))
    c["telefone"] = len(_TELEFONE.findall(sem))
    c["conta"] = sum(1 for _ in _CONTA.finditer(sem))
    c["data_de_nascimento"] = sum(len(_data(d).findall(sem)) for d in dic.datas)
    c["nome"] = sum(len(_palavras(v).findall(sem)) for v in dic.nomes)
    c["endereco"] = sum(len(_palavras(e).findall(sem)) for e in dic.enderecos)
    c["nome_junto_de_cpf"] = _trocar_nome_antes_do_cpf(n)[1]
    return +c


def _linhas(conteudo: bytes) -> list[str]:
    """Linhas físicas, na numeração do leitor (``pagina``)."""
    return [x.removesuffix("\r") for x in conteudo.decode("latin-1").split("\n")]


def _tipo(documento: str) -> str:
    if _FORMATO_CPF.fullmatch(documento) and cpf_valido(documento):
        return "cpf"
    if _FORMATO_CNPJ.fullmatch(documento) and cnpj_valido(documento):
        return "cnpj"
    return ""


def _campos(linhas: Iterable[str], reg: str, campos: Iterable[Campo]) -> list[str]:
    return [c.fatia(x) for x in linhas if x[:2] == reg for c in campos]


def _dicionario(linhas: list[str], d: DeclaracaoExtraida, dossie: str) -> Dicionario:
    dic = Dicionario(dossie)
    dic.documento(d.cpf or "")
    dic.nome(d.nome or "", f"TITULAR-{dossie}")
    dic.data(d.nascimento or "")
    for reg, campos in _DOCUMENTOS.items():
        for bruto in _campos(linhas, reg, campos):
            dic.documento(bruto)
    for reg, numeros in _NUMEROS.items():
        for bruto in _campos(linhas, reg, numeros):
            dic.numero(bruto)
    for reg, pares in _TELEFONES.items():
        for x in (y for y in linhas if y[:2] == reg):
            for ddd, numero in pares:
                dic.numero(numero.fatia(x))
                dic.numero(ddd.fatia(x) + numero.fatia(x))
    for reg, (tipo, nome) in _LOGRADOUROS.items():
        for x in (y for y in linhas if y[:2] == reg):
            dic.endereco(tipo.fatia(x) if tipo else "", nome.fatia(x))
    for n, x in enumerate((y for y in linhas if y[:2] == "25"), start=1):
        dic.nome(NOME_DEPENDENTE.fatia(x), f"DEPENDENTE-{n}")
    for dep in d.dependentes:
        dic.documento(dep.cpf)
        dic.data(dep.nascimento)
    return dic


def _rotular(nomes: list[tuple[int, str]], dic: Dicionario, prefixo: str) -> dict[int, str]:
    """Rótulo por linha física; o mesmo nome repetido fica com o mesmo rótulo."""
    rotulos: dict[int, str] = {}
    novos = 0
    for pagina, nome in nomes:
        proposto = f"{prefixo}-{novos + 1}"
        rotulos[pagina] = dic.nome(nome, proposto)
        novos += rotulos[pagina] == proposto
    return rotulos


def pseudonimizar_dbk(conteudo: bytes, chave: SecretStr, dossie: str) -> Pseudonimizada:
    """Lê o DBK e devolve a declaração pseudonimizada e o dicionário do dossiê."""
    chave = _exigir_chave(chave)
    d = ler_dbk(conteudo)
    if not d.cpf or not cpf_valido(d.cpf) or not normalizar(d.nome or ""):
        raise EntradaInseguraError("o arquivo não traz a identificação do declarante")
    linhas = _linhas(conteudo)
    dic = _dicionario(linhas, d, dossie)
    for p in d.pagamentos:
        if _tipo(p.documento) == "cpf":
            dic.documento(p.documento)
    benef = _rotular(
        [(p.pagina, p.beneficiario) for p in d.pagamentos if _tipo(p.documento) != "cnpj"],
        dic,
        "BENEFICIARIO",
    )
    fontes = _rotular(
        [(r.pagina, r.fonte) for r in d.rendimentos_pj if _tipo(r.cnpj) != "cnpj"], dic, "FONTE"
    )

    s = copy.deepcopy(d)
    s.nome = f"TITULAR-{dossie}"
    s.cpf = pseudonimizar_cpf(d.cpf, chave)
    s.nascimento = None
    for x in s.dependentes:
        x.cpf = pseudonimizar_cpf(x.cpf, chave) if _tipo(x.cpf) == "cpf" else ""
        x.nascimento = ""
        x.relacao = limpar_texto(x.relacao, dic, chave)
    for p in s.pagamentos:
        if p.pagina in benef:
            p.beneficiario = benef[p.pagina]
            tipo = _tipo(p.documento)
            p.documento = pseudonimizar_cpf(p.documento, chave) if tipo == "cpf" else ""
        else:
            p.beneficiario = limpar_texto(p.beneficiario, dic, chave)
    for r in s.rendimentos_pj:
        if r.pagina in fontes:
            r.fonte, r.cnpj = fontes[r.pagina], ""
        else:
            r.fonte = limpar_texto(r.fonte, dic, chave)
    for b in s.bens:
        b.discriminacao = limpar_texto(b.discriminacao, dic, chave)
    for dv in s.dividas:
        dv.discriminacao = limpar_texto(dv.discriminacao, dic, chave)
    return Pseudonimizada(s, dic)


def _destino_fora_de_repositorio(destino: Path) -> Path:
    """O caminho efetivo do arquivo final: pasta existente, fora de git, sem link no fim."""
    try:
        if destino.is_symlink():
            raise GravacaoError("o destino final não pode ser um link")
        pasta = destino.parent.resolve(strict=True)
        if not pasta.is_dir():
            raise GravacaoError("a pasta de destino não existe")
        if any((p / ".git").exists() for p in (pasta, *pasta.parents)):
            raise GravacaoError(
                "a saída pseudonimizada não pode ficar dentro de um repositório git"
            )
        alvo = pasta / destino.name
        if alvo.is_symlink() or (alvo.exists() and not alvo.is_file()):
            raise GravacaoError("o destino final não pode ser um link nem uma pasta")
    except OSError:
        raise GravacaoError("a pasta de destino não existe ou não pode ser lida") from None
    return alvo


def _exigir_sem_residuo(conteudo: bytes, dic: Dicionario) -> None:
    achados = conferir(conteudo, dic)
    if achados:
        raise ResiduoError(achados)


def gravar_saida(resultado: Pseudonimizada, destino: Path) -> None:
    """Grava o JSON pseudonimizado, só fora de repositório git e só sem resíduo.

    Confere os bytes antes de abrir o arquivo e, de novo, os bytes lidos do disco, antes de pôr o
    arquivo no lugar (troca atômica). Qualquer resíduo apaga o temporário e levanta
    ``ResiduoError``. Falha de escrita vira ``GravacaoError`` neutra, sem o caminho.
    """
    if not isinstance(resultado, Pseudonimizada):
        raise TypeError("só a saída de pseudonimizar_dbk pode ser gravada")
    alvo = _destino_fora_de_repositorio(destino)
    dados = dataclasses.asdict(resultado.declaracao)
    dados.pop("nome", None)
    conteudo = json.dumps(dados, ensure_ascii=False, default=str).encode("utf-8")
    _exigir_sem_residuo(conteudo, resultado.dicionario)
    temporario: str | None = None
    try:
        fd, temporario = tempfile.mkstemp(prefix=".pseudonimizado-", dir=alvo.parent)
        with os.fdopen(fd, "wb") as f:
            f.write(conteudo)
            f.flush()
            os.fsync(f.fileno())
        _exigir_sem_residuo(Path(temporario).read_bytes(), resultado.dicionario)
        Path(temporario).replace(alvo)
        temporario = None
    except OSError:
        raise GravacaoError("não foi possível gravar a saída pseudonimizada") from None
    finally:
        if temporario is not None:
            with contextlib.suppress(OSError):
                Path(temporario).unlink()
