"""Política de senha das contas (#201, ADR 0015; decisões do Maestro no #251 e na #201).

- O tamanho vai de `SENHA_MINIMA` a `SENHA_MAXIMA` *code points*, contados DEPOIS do NFKC (NIST
  SP 800-63B-4, login de fator único), com os espaços. Espaço e qualquer Unicode imprimível
  valem; não há regra de composição nem troca periódica. Na forma de comparação (sem espaços,
  invisíveis Cf, separadores e marcas combinantes de qualquer tipo, categoria M) sobram pelo
  menos `MINIMO_UTIL`, senão é `senha_curta` também.
- A forma tem de ser estável (UAX #15, §12.1, como a NIST pede): code point não atribuído ou
  surrogate isolado é requisição malformada (`SenhaMalformadaError`, 422 `validation_error`). O
  caractere de controle (Cc, inclusive tab e quebra de linha) também: não se digita numa senha,
  e um formulário pode tirá-lo sem avisar (decisão do Maestro na #201).
- Cada recusa tem um código estável (`ErroDeSenha`), e a mensagem nunca traz a senha. As
  comparações são na forma `_reduzida` (NFKC, sem caixa, sem acento, sem espaço, invisível nem
  separador), contra a senha INTEIRA (NIST), nunca por pedaço da lista:
  - `senha_igual_temporaria` / `senha_igual_atual`: igual à temporária ou à atual, ou contendo-a;
  - `senha_igual_usuario`: igual ao login ou ao nome, contida neles, ou contendo o login, uma
    parte do login, o nome inteiro ou uma parte do nome com `DERIVADO_MINIMO`+ caracteres;
  - `senha_comum`: a lista local versionada (com os prefixos de 15 das entradas longas); a
    palavra comum com o resto simples (a palavra da lista ou das bases, com as do contexto,
    também em leet; ou um trecho do teclado ou uma sequência de letras, sem leet): símbolos e até
    4 algarismos, ou
    contagem, sequência, repetição, data ou anos ("Senha123!@#$%^&", "!!p4ssw0rd2026!!",
    "flamengo15031985", "a1b2c3d4e5f6g7h8"); o teclado, também nas fileiras de símbolos; a
    repetição de uma unidade; a sequência, também em pares ou com sinais no meio
    ("1,2,3,4,5,6,7,8"); o palíndromo de uma metade esperada ("12345678987654321"); e o mesmo
    caractere `REPETICAO_MAXIMA` vezes seguidas.
- Na forma de comparação, os algarismos de qualquer escrita valem pelo valor, em TODAS as regras
  (decisão do Maestro na #201): com o login "teste2026", as grafias ASCII, largura cheia e
  arábico-índica (U+0662 U+0660 U+0662 U+0666) dão `senha_igual_usuario`. A ordem é: o caractere
  original com valor de dígito vira ASCII e, DEPOIS, a NFKC ("⑴" é 1, e não "(1)"). O enchimento
  também compara os algarismos pelo valor. Fração e romano não convertem. O hash e o comprimento
  continuam só com a NFKC.
- A senha longa é recusada antes de ser percorrida: a entrada que o NFKC expande custa só o NFKC.
- O hash é argon2id (`argon2-cffi`, parâmetros padrão da biblioteca) da forma NFKC. A conta que
  não existe e o hash gravado inválido passam pelo mesmo custo (`conferir_sem_conta`, com o
  hash fictício aquecido na subida por `aquecer`). As variantes assíncronas rodam o argon2 num
  executor próprio de `HASHES_SIMULTANEOS` threads (64 MiB cada), sem ocupar o padrão.
- A temporária é do sistema: aleatória, com `TEMPORARIA_MINIMA` caracteres ou mais, e vale até
  a troca ou até `expiracao_da_temporaria`, o que vier primeiro.
"""

import asyncio
import contextlib
import itertools
import re
import secrets
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Literal

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

SENHA_MINIMA = 15
SENHA_MAXIMA = 128
MINIMO_UTIL = 8
DERIVADO_MINIMO = 6
REPETICAO_MAXIMA = 5
TEMPORARIA_MINIMA = 20
TEMPORARIA_VALIDADE_H = 72
HASHES_SIMULTANEOS = 2
ErroDeSenha = Literal[
    "senha_curta",
    "senha_longa",
    "senha_comum",
    "senha_igual_usuario",
    "senha_igual_temporaria",
    "senha_igual_atual",
]
SENHAS_COMUNS = Path(__file__).with_name("senhas_comuns.txt")

# Sem os caracteres que se confundem (0 e O, 1, l e I): a temporária é lida e digitada por gente.
_ALFABETO = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_GRUPOS, _POR_GRUPO = 6, 4  # 24 caracteres sorteados (~139 bits), em grupos de 4 com hífen
# Mais os travessões (categoria Pd). O acento agudo solto (U+00B4) vira espaço e marca combinante no
# NFKC, que a forma de comparação já tira.
_SEPARADORES = frozenset("._-'\u2019`")
# Os separadores das partes do nome e do login.
_PARTES = re.compile(r"[\s\W_]+")
_TECLADO_MINIMO = 6  # a senha inteira (no esqueleto) num trecho do teclado
# Palavras que as pessoas completam com números ou símbolos ("senha1234567890").
_BASES_COMUNS = frozenset(
    [
        "password",
        "senha",
        "senhas",
        "minhasenha",
        "suasenha",
        "novasenha",
        "senhaforte",
        "senhasegura",
        "senhanova",
        "minhasenhaforte",
        "senhamuitoforte",
        "senhasuperforte",
        "mudar",
        "mudarasenha",
        "trocar",
        "trocarasenha",
        "qwerty",
        "qwertz",
        "azerty",
        "admin",
        "administrador",
        "administrator",
        "root",
        "usuario",
        "user",
        "login",
        "teste",
        "test",
        "acesso",
        "segredo",
        "secret",
        "welcome",
        "bemvindo",
        "letmein",
        "iloveyou",
        "teamo",
        "amor",
        "amorzinho",
        "brasil",
        "brazil",
        "flamengo",
        "corinthians",
        "palmeiras",
        "saopaulo",
        "vasco",
        "gremio",
        "cruzeiro",
        "botafogo",
        "fluminense",
        "internacional",
        "futebol",
        "irpf",
        "irpfai",
        "dirpf",
        "choaib",
        "paiva",
        "choaibpaiva",
        "choaibepaiva",
        "receita",
        "receitafederal",
        "declaracao",
        "imposto",
        "impostoderenda",
        "escritorio",
        "advocacia",
        "advogado",
        "advogada",
        "contabilidade",
        "contador",
        "deus",
        "jesus",
        "familia",
        "felicidade",
        "monkey",
        "dragon",
        "master",
        "sunshine",
        "princess",
        "football",
        "baseball",
        "shadow",
        "superman",
        "batman",
        "abc",
        "abcd",
        "abcdef",
    ]
)
# Leet: o símbolo ou o algarismo no lugar da letra ("p4ssw0rd", "s3nh@").
_LEET = {
    "4": "a", "@": "a", "3": "e", "1": "il", "!": "i", "|": "il", "0": "o", "5": "s", "$": "s",
    "7": "t", "+": "t", "8": "b", "9": "g", "6": "bg", "2": "z",
}  # fmt: skip


def _invisivel(c: str) -> bool:
    """Espaço de qualquer tipo ou caractere de formatação invisível (categoria Cf)."""
    return c.isspace() or unicodedata.category(c) == "Cf"


def _separador(c: str) -> bool:
    return c in _SEPARADORES or unicodedata.category(c) == "Pd"


def normalizar(senha: str) -> str:
    """A forma que é medida e que vai para o hash."""
    return unicodedata.normalize("NFKC", senha)


def _marca(c: str) -> bool:
    """Marca combinante de qualquer tipo (categoria M): o acento, e também o seletor de variação
    do emoji, o CGJ e a marca envolvente, que têm classe canônica 0."""
    return unicodedata.category(c).startswith("M")


def _por_valor(texto: str) -> str:
    """Cada caractere ORIGINAL com valor de dígito no Unicode vira o algarismo ASCII, ANTES da
    NFKC (decisão do Maestro na #201): Nd (arábico-índico, devanágari, largura cheia) e os No com
    valor de dígito ("❶" é 1; "⑴" é 1, e não "(1)"; U+1F102 é 1, e não "1,"). Fração e romano
    não têm valor de dígito e ficam como estão. Nenhum caractere sem valor de dígito vira
    algarismo não ASCII na NFKC, então não há o que converter depois dela."""
    if texto.isascii():
        return texto
    return "".join(str(unicodedata.digit(c)) if c.isdigit() else c for c in texto)


def _reduzida(texto: str) -> str:
    """A forma de comparação: os algarismos pelo valor (`_por_valor`) e, DEPOIS, NFKC, sem caixa,
    sem acento (sem marcas combinantes), sem espaço, invisível (Cf) nem separador. Vale em todas
    as regras: os arábico-índicos U+0662 U+0660 U+0662 U+0666 e "❷⓿❷❻" são "2026". O hash e o
    comprimento não usam esta forma: só a NFKC."""
    forma = normalizar(_por_valor(texto)).casefold()
    sem_acento = "".join(c for c in unicodedata.normalize("NFKD", forma) if not _marca(c))
    return "".join(c for c in sem_acento if not _invisivel(c) and not _separador(c))


def _algarismos(texto: str) -> str:
    """Os algarismos de um pedaço da forma reduzida, que já os tem em ASCII."""
    return "".join(c for c in texto if c.isdigit())


def _esqueleto(reduzida: str) -> str:
    """Só as letras e os algarismos: a sequência e o teclado não se escondem atrás de vírgulas,
    parênteses e outros sinais ("1,2,3,4,5,6,7,8", "(123456789012345)")."""
    return "".join(c for c in reduzida if c.isalpha() or c.isdigit())


def _malformada(forma: str) -> bool:
    """Caractere de controle (Cc), code point não atribuído (Cn) ou surrogate isolado (Cs)."""
    return any(unicodedata.category(c) in ("Cc", "Cn", "Cs") for c in forma)


def _codificavel(forma: str) -> bool:
    try:
        forma.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


# As fileiras e diagonais do teclado (QWERTY, AZERTY e ABNT2, com o ç sem a cedilha da forma de
# comparação), e as fileiras de símbolos com shift (dando a volta).
_TECLADOS = tuple(
    _reduzida(linha)
    for linha in (
        "qwertyuiopasdfghjklzxcvbnm",
        "qwertyuiopasdfghjklçzxcvbnm",
        "azertyuiopqsdfghjklmwxcvbn",
        "1qaz2wsx3edc4rfv5tgb6yhn7ujm8ik9ol0p",
        "qazwsxedcrfvtgbyhnujmikolp",
        "1q2w3e4r5t6y7u8i9o0p",
        "q1w2e3r4t5y6u7i8o9p0",
        "zaq1xsw2cde3vfr4bgt5nhy6mju7ki8lo9p0",
        "1234567890qwertyuiop",
    )
)
_SIMBOLOS = tuple(_reduzida(linha) * 3 for linha in ("!@#$%^&*()", "!@#$%¨&*()"))


@cache
def senhas_comuns() -> frozenset[str]:
    """A lista local versionada (`senhas_comuns.txt`) na forma reduzida, com os prefixos de
    `SENHA_MINIMA` caracteres ou mais das entradas longas."""
    linhas = SENHAS_COMUNS.read_text(encoding="utf-8").splitlines()
    entradas = {_reduzida(linha) for linha in linhas if linha.strip() and linha[0] != "#"}
    prefixos = {e[:n] for e in entradas for n in range(SENHA_MINIMA, len(e))}
    return frozenset(entradas | prefixos)


@cache
def _palavras_comuns() -> frozenset[str]:
    """As bases da regra "palavra + sufixo": as palavras de `_BASES_COMUNS` e as entradas só de
    letras da lista, com 4 ou mais."""
    da_lista = {e for e in senhas_comuns() if e.isalpha() and len(e) >= 4}
    return frozenset(_BASES_COMUNS | da_lista)


def _periodica(texto: str) -> bool:
    """Uma unidade repetida do começo ao fim, com a última cópia cortada se preciso."""
    n = len(texto)
    return n > 1 and any(texto == (texto[:u] * (n // u + 1))[:n] for u in range(1, n // 2 + 1))


def _menor_unidade(texto: str) -> str:
    n = len(texto)
    for u in range(1, n // 2 + 1):
        if texto == (texto[:u] * (n // u + 1))[:n]:
            return texto[:u]
    return texto


def _repetida(reduzida: str) -> bool:
    """A repetição de uma unidade, também com até 2 caracteres a mais em cada ponta."""
    n = len(reduzida)
    return any(
        _periodica(reduzida[a : n - b]) for a in range(3) for b in range(3) if n - a - b >= 4
    )


def _sequencia_pura(texto: str) -> bool:
    """Só algarismos ou só letras ASCII, subindo ou descendo de um em um (algarismos dão a
    volta: "9012")."""
    if len(texto) < 4 or not texto.isascii():
        return False
    if texto.isdigit():
        passos = {(int(b) - int(a)) % 10 for a, b in itertools.pairwise(texto)}
        return passos in ({1}, {9})
    if texto.isalpha():
        passos = {ord(b) - ord(a) for a, b in itertools.pairwise(texto)}
        return passos in ({1}, {-1})
    return False


def _sem_pares(texto: str) -> str:
    return "".join(c for c, _ in itertools.groupby(texto))


def _sequencia(reduzida: str) -> bool:
    """A sequência no esqueleto: pura ou em pares ("2233445566778899"). A das letras com os
    algarismos intercalados ("a1b2c3d4e5f6g7h8") é a palavra comum com sufixo: a sequência de
    letras é base."""
    esqueleto = _esqueleto(reduzida)
    return _sequencia_pura(esqueleto) or _sequencia_pura(_sem_pares(esqueleto))


def _teclado_puro(texto: str) -> bool:
    return len(texto) >= 4 and any(texto in linha or texto in linha[::-1] for linha in _TECLADOS)


def _teclado(reduzida: str) -> bool:
    """O esqueleto contido numa fileira ou diagonal do teclado (ou ao contrário), com
    `_TECLADO_MINIMO`+; ou a senha só de símbolos de uma fileira com shift."""
    esqueleto = _esqueleto(reduzida)
    if len(esqueleto) >= _TECLADO_MINIMO and _teclado_puro(esqueleto):
        return True
    return len(reduzida) >= _TECLADO_MINIMO and any(
        reduzida in linha or reduzida in linha[::-1] for linha in _SIMBOLOS
    )


def _base(letras: str) -> bool:
    """A palavra comum: da lista ou de `_BASES_COMUNS`, um trecho do teclado, uma sequência de
    letras, ou a repetição de uma delas."""
    if not letras:
        return False
    if letras in _palavras_comuns():
        return True
    if _teclado_puro(letras) or _sequencia_pura(letras):
        return True
    unidade = _menor_unidade(letras)
    return unidade != letras and _base(unidade)


# A contagem que as pessoas digitam: "12345678910111213..." (o sufixo é um começo dela).
_CONTAGEM = "".join(str(n) for n in range(1, 40))


def _data_valida(dia: str, mes: str, ano: str) -> bool:
    return (
        1 <= int(dia) <= 31 and 1 <= int(mes) <= 12 and (len(ano) == 2 or 1900 <= int(ano) < 2100)
    )


def _data(algarismos: str) -> bool:
    """Uma data (o aniversário, o casamento): DDMMAA, MMDDAA, DDMMAAAA, MMDDAAAA ou AAAAMMDD.
    Recebe os algarismos ASCII de `_algarismos`."""
    a = algarismos
    if len(a) == 6:
        return _data_valida(a[:2], a[2:4], a[4:]) or _data_valida(a[2:4], a[:2], a[4:])
    if len(a) == 8:
        return (
            _data_valida(a[:2], a[2:4], a[4:])
            or _data_valida(a[2:4], a[:2], a[4:])
            or _data_valida(a[6:], a[4:6], a[:4])
        )
    return False


def _sufixo_simples(resto: str) -> bool:
    """O que se põe junto da palavra: símbolos e até 4 algarismos quaisquer, ou uma contagem,
    sequência, repetição, data ou anos de algarismos."""
    if any(c.isalpha() for c in resto):
        return False
    algarismos = _algarismos(resto)
    return (
        len(algarismos) <= 4
        or _CONTAGEM.startswith(algarismos)
        or _sequencia_pura(algarismos)
        or _sequencia_pura(_sem_pares(algarismos))
        or _periodica(algarismos)
        or _data(algarismos)
        or all(
            len(bloco) == 4 and bloco[:2] in ("19", "20")
            for bloco in (algarismos[i : i + 4] for i in range(0, len(algarismos), 4))
        )
    )


def _casa_leet(trecho: str, palavra: str) -> bool:
    return len(trecho) == len(palavra) and all(
        t == p or p in _LEET.get(t, "") for t, p in zip(trecho, palavra, strict=True)
    )


@cache
def _palavras_por_inicial() -> dict[str, tuple[str, ...]]:
    """As palavras comuns de 4 ou mais pela primeira letra: o leet só prova as que podem casar."""
    por_inicial: dict[str, list[str]] = {}
    for palavra in sorted(_palavras_comuns()):
        if len(palavra) >= 4:
            por_inicial.setdefault(palavra[0], []).append(palavra)
    return {inicial: tuple(palavras) for inicial, palavras in por_inicial.items()}


def _leet(reduzida: str) -> bool:
    """A palavra comum em leet numa janela, com o resto simples: "p4ssw0rd123456789",
    "!!s3nh@2026!!!!", "7357 1234567890!". O leet procura só as palavras de 4 ou mais letras da
    lista e das bases (`_palavras_por_inicial`); o trecho do teclado e a sequência de letras são
    conferidos à parte, em `_base`, sem leet. O resto não pode ter letra, então a janela cobre
    todas: começa até a primeira letra e termina depois da última."""
    posicoes = [i for i, c in enumerate(reduzida) if c.isalpha()]
    primeira = posicoes[0] if posicoes else len(reduzida)
    ultima = posicoes[-1] if posicoes else -1
    por_inicial = _palavras_por_inicial()
    for i in range(min(primeira, len(reduzida) - 4) + 1):
        c = reduzida[i]
        for inicial in {c, *_LEET.get(c, "")}:
            for palavra in por_inicial.get(inicial, ()):
                fim = i + len(palavra)
                if (
                    ultima < fim <= len(reduzida)
                    and _casa_leet(reduzida[i:fim], palavra)
                    and _sufixo_simples(reduzida[:i] + reduzida[fim:])
                ):
                    return True
    return False


def _palavra_comum_com_sufixo(reduzida: str) -> bool:
    """A palavra comum com o resto simples, antes ou depois: "Senha123!@#$%^&",
    "brasil123456789", "daniel123456789", "qwertyui12345678"; também em leet (`_leet`)."""
    letras = "".join(c for c in reduzida if c.isalpha())
    resto = "".join(c for c in reduzida if not c.isalpha())
    return (_base(letras) and _sufixo_simples(resto)) or _leet(reduzida)


def _espelhada(reduzida: str) -> bool:
    """O palíndromo de uma metade esperada, também com até 2 caracteres a mais em cada ponta:
    "12345678987654321", "qwertyuioppoiuytrewq", "senha2026 6202ahnes"."""
    n = len(reduzida)
    for a in range(3):
        for b in range(3):
            trecho = reduzida[a : n - b]
            if len(trecho) < MINIMO_UTIL or trecho != trecho[::-1]:
                continue
            metade = trecho[: (len(trecho) + 1) // 2]
            if (
                metade in senhas_comuns()
                or _palavra_comum_com_sufixo(metade)
                or _teclado_puro(_esqueleto(metade))
                or _sequencia(metade)
                or _repetida(metade)
            ):
                return True
    return False


def _enchimento(senha: str) -> bool:
    """O mesmo caractere `REPETICAO_MAXIMA` vezes seguidas (espaço, invisível ou outro), na NFKC
    dos algarismos pelo valor: os espaços e os sinais ficam, e dois 1 ASCII, dois U+0661
    (arábico-índico) e mais um 1 são 5 iguais."""
    forma = normalizar(_por_valor(senha))
    return any(len(list(grupo)) >= REPETICAO_MAXIMA for _, grupo in itertools.groupby(forma))


def _partes(texto: str) -> list[str]:
    """As partes do nome ou do login, na forma de comparação. Só as fronteiras reais separam
    (espaço, hífen, apóstrofo, ponto): as marcas combinantes e os invisíveis de formatação (Cf)
    saem ANTES de dividir, para "Ale\\u200bssandro" ser a mesma parte que "Alessandro"."""
    forma = unicodedata.normalize("NFKD", normalizar(_por_valor(texto)))
    sem_marcas = "".join(c for c in forma if not _marca(c) and unicodedata.category(c) != "Cf")
    return [p for p in (_reduzida(parte) for parte in _PARTES.split(sem_marcas)) if p]


class SenhaRecusadaError(ValueError):
    """A senha não passa na política. Só o código: a senha nunca vai na mensagem."""

    def __init__(self, codigo: ErroDeSenha) -> None:
        super().__init__(f"senha recusada: {codigo}")
        self.codigo: ErroDeSenha = codigo


class SenhaMalformadaError(ValueError):
    """Caractere de controle (inclusive tab e quebra de linha), code point não atribuído ou
    surrogate isolado: o controle não se digita numa senha, e a forma NFKC do resto não é estável.
    É requisição malformada (422 `validation_error`), não uma regra da política."""

    def __init__(self) -> None:
        super().__init__("senha malformada: caractere de controle, não atribuído ou surrogate")


def conferir_politica(
    senha: str,
    *,
    usuario: str,
    nome: str,
    temporaria: str | None = None,
    atual: str | None = None,
) -> None:
    """Levanta `SenhaRecusadaError` com o código da primeira regra que a senha não cumpre, ou
    `SenhaMalformadaError` para a senha malformada (controle, não atribuído, surrogate).

    `temporaria` é a temporária da conta: no fluxo da troca obrigatória, a senha atual conferida
    vai AQUI (a nova não pode repeti-la nem contê-la). `atual` é a senha atual conferida na troca
    voluntária (a nova não pode ser igual a ela nem contê-la)."""
    forma = normalizar(senha)
    # Antes de percorrer a senha: a entrada longa (o NFKC expande até 18 vezes) custa só o NFKC.
    if len(forma) > SENHA_MAXIMA:
        raise SenhaRecusadaError("senha_longa")
    if _malformada(forma):
        raise SenhaMalformadaError
    reduzida = _reduzida(senha)
    temporaria_r = _reduzida(temporaria) if temporaria is not None else None
    atual_r = _reduzida(atual) if atual is not None else None
    login, nome_inteiro = _reduzida(usuario), _reduzida(nome)
    # A igualdade vem antes do tamanho: o motivo certo para quem digita o login como senha.
    if temporaria_r is not None and reduzida == temporaria_r:
        raise SenhaRecusadaError("senha_igual_temporaria")
    if atual_r is not None and reduzida == atual_r:
        raise SenhaRecusadaError("senha_igual_atual")
    if reduzida and reduzida in (login, nome_inteiro):
        raise SenhaRecusadaError("senha_igual_usuario")
    if len(forma) < SENHA_MINIMA or len(reduzida) < MINIMO_UTIL:
        raise SenhaRecusadaError("senha_curta")
    if temporaria_r and temporaria_r in reduzida:
        raise SenhaRecusadaError("senha_igual_temporaria")
    if atual_r and atual_r in reduzida:
        raise SenhaRecusadaError("senha_igual_atual")
    derivados = [login, nome_inteiro, *_partes(usuario), *_partes(nome)]
    if (
        reduzida in login
        or reduzida in nome_inteiro
        or any(len(d) >= DERIVADO_MINIMO and d in reduzida for d in derivados)
    ):
        raise SenhaRecusadaError("senha_igual_usuario")
    if (
        reduzida in senhas_comuns()
        or _palavra_comum_com_sufixo(reduzida)
        or _teclado(reduzida)
        or _repetida(reduzida)
        or _sequencia(reduzida)
        or _espelhada(reduzida)
        or _enchimento(senha)
    ):
        raise SenhaRecusadaError("senha_comum")


_HASHER = PasswordHasher()
_EXECUTOR = ThreadPoolExecutor(max_workers=HASHES_SIMULTANEOS, thread_name_prefix="argon2")


def gerar_hash(senha: str) -> str:
    forma = normalizar(senha)
    if _malformada(forma):
        raise SenhaMalformadaError
    return _HASHER.hash(forma)


def conferir_hash(gravado: str, senha: str) -> bool:
    """A senha confere com o hash gravado. Falso para a senha que não codifica (surrogate: falha
    igual para toda conta, antes do argon2) e para o hash gravado inválido (corrompido, nulo, não
    ASCII), que paga o custo do argon2 antes, para não responder mais rápido."""
    forma = normalizar(senha)
    if not _codificavel(forma):
        return False
    try:
        return _HASHER.verify(gravado, forma)
    except VerifyMismatchError:
        return False
    except (InvalidHashError, VerificationError, AttributeError, TypeError, ValueError):
        conferir_sem_conta(senha)
        return False


def precisa_novo_hash(gravado: str) -> bool:
    """Os parâmetros da biblioteca mudaram: no próximo login que confere, grava o hash novo."""
    return _HASHER.check_needs_rehash(gravado)


@cache
def _hash_ficticio() -> str:
    return _HASHER.hash(secrets.token_urlsafe(32))


def aquecer() -> None:
    """Calcula o hash fictício na subida: a primeira conta inexistente não custa o dobro."""
    _hash_ficticio()


def conferir_sem_conta(senha: str) -> bool:
    """O login de uma conta que não existe passa pela mesma verificação argon2 (o mesmo custo),
    para o tempo da resposta não dizer quais contas existem. Sempre falso."""
    forma = normalizar(senha)
    if _codificavel(forma):
        with contextlib.suppress(VerificationError, InvalidHashError):
            _HASHER.verify(_hash_ficticio(), forma)
    return False


async def aquecer_async() -> None:
    await asyncio.get_running_loop().run_in_executor(_EXECUTOR, aquecer)


async def gerar_hash_async(senha: str) -> str:
    return await asyncio.get_running_loop().run_in_executor(_EXECUTOR, gerar_hash, senha)


async def conferir_hash_async(gravado: str, senha: str) -> bool:
    return await asyncio.get_running_loop().run_in_executor(
        _EXECUTOR, conferir_hash, gravado, senha
    )


async def conferir_sem_conta_async(senha: str) -> bool:
    return await asyncio.get_running_loop().run_in_executor(_EXECUTOR, conferir_sem_conta, senha)


def gerar_temporaria() -> str:
    """Aleatória (`secrets`), com 24 caracteres sorteados em grupos de 4: 29 com os hífens."""
    grupos = ("".join(secrets.choice(_ALFABETO) for _ in range(_POR_GRUPO)) for _ in range(_GRUPOS))
    return "-".join(grupos)


def expiracao_da_temporaria(gerada_em: datetime) -> datetime:
    """Até quando a temporária vale (ou até a troca, o que vier primeiro)."""
    return gerada_em + timedelta(hours=TEMPORARIA_VALIDADE_H)
