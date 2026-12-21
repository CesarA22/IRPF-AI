"""Segurança de dados pessoais: validação de CPF/CNPJ, pseudonimização e mascaramento.

- `pseudonimizar_cpf`: HMAC-SHA256 com `PSEUDONIMO_KEY`. Estável (mesmo CPF e mesma chave
  dão o mesmo pseudônimo) e não reversível sem a chave. É a ÚNICA forma de um CPF sair
  desta camada.
- `mascarar_pii`: troca padrões de CPF/CNPJ por marcadores em qualquer texto. É usado pelo
  processador de logs e por quem precisar sanitizar texto livre.

Validação de dígitos verificadores é código determinístico (regra de produto 1).
"""

import hashlib
import hmac
import re
from typing import Final

from pydantic import SecretStr

from irpf_ai.core import config

CPF_MASK: Final = "<cpf>"
CNPJ_MASK: Final = "<cnpj>"

_NAO_DIGITO = re.compile(r"\D")
_CPF_PONTUADO = re.compile(r"(?<![\w.])\d{3}\.\d{3}\.\d{3}-\d{2}(?![\w-])")
# CNPJ numérico ou alfanumérico (IN RFB 2.229/2024), pontuado.
_CNPJ_PONTUADO = re.compile(
    r"(?<![\w.])[0-9A-Z]{2}\.[0-9A-Z]{3}\.[0-9A-Z]{3}/[0-9A-Z]{4}-\d{2}(?![\w-])",
    re.IGNORECASE,
)
# Sequências só de dígitos: 14 = CNPJ, 11 = CPF (mascaradas mesmo com DV inválido: na dúvida,
# esconde). A fronteira é alfanumérica para não pegar pedaço de número maior nem de hash hex
# (SHA-256, pseudônimos, request_id); a exceção é o prefixo colado "cpf"/"cnpj".
_DIGITOS_14 = re.compile(r"(?:(?<=cnpj)|(?<![0-9a-z]))\d{14}(?![0-9a-z])", re.IGNORECASE)
_DIGITOS_11 = re.compile(r"(?:(?<=cpf)|(?<![0-9a-z]))\d{11}(?![0-9a-z])", re.IGNORECASE)
# CPF candidato à pseudonimização (pontuado ou cru), validado pelo DV antes de trocar.
_CPF_CANDIDATO = re.compile(
    r"(?:(?<=cpf)|(?<![0-9a-z.]))(?:\d{3}\.\d{3}\.\d{3}-\d{2}|\d{11})(?![0-9a-z-])",
    re.IGNORECASE,
)
# CNPJ alfanumérico sem pontuação: só mascara se os DVs baterem (evita falso positivo em hash).
_CNPJ_ALFA_CRU = re.compile(r"(?<![0-9A-Za-z])[0-9A-Z]{12}\d{2}(?![0-9A-Za-z])")
# Qualquer sequência de 11+ dígitos, com ou sem separadores comuns.
_PARECE_DOCUMENTO = re.compile(r"\d(?:[./_ -]?\d){10,}")

_PREFIXO_HMAC_CPF: Final = b"cpf:"


class DocumentoInvalidoError(ValueError):
    """CPF ou CNPJ com formato ou dígitos verificadores inválidos."""


# ----------------------------------------------------------------- CPF


def normalizar_cpf(cpf: str) -> str:
    """Só os 11 dígitos. Aceita com ou sem pontuação."""
    digitos = _NAO_DIGITO.sub("", cpf)
    if len(digitos) != 11 or not re.fullmatch(r"[\d.\-\s]+", cpf.strip()):
        msg = "CPF deve ter 11 dígitos"
        raise DocumentoInvalidoError(msg)
    return digitos


def _dv_cpf(base: str) -> str:
    peso_inicial = len(base) + 1
    soma = sum(int(d) * (peso_inicial - i) for i, d in enumerate(base))
    resto = soma % 11
    return "0" if resto < 2 else str(11 - resto)


def cpf_valido(cpf: str) -> bool:
    try:
        digitos = normalizar_cpf(cpf)
    except DocumentoInvalidoError:
        return False
    if digitos == digitos[0] * 11:
        return False
    dv1 = _dv_cpf(digitos[:9])
    dv2 = _dv_cpf(digitos[:9] + dv1)
    return digitos[9:] == dv1 + dv2


def pseudonimizar_cpf(cpf: str, chave: SecretStr | None = None) -> str:
    """Pseudônimo estável do CPF: HMAC-SHA256 em hex (64 caracteres).

    `chave` padrão: `PSEUDONIMO_KEY` do `Settings`. Levanta `DocumentoInvalidoError` se o
    CPF não for válido, e a mensagem do erro nunca inclui o valor recebido.
    """
    if not cpf_valido(cpf):
        msg = "CPF inválido"
        raise DocumentoInvalidoError(msg)
    if chave is None:
        chave = config.get_settings().pseudonimo_key
    mensagem = _PREFIXO_HMAC_CPF + normalizar_cpf(cpf).encode("ascii")
    return hmac.new(chave.get_secret_value().encode("utf-8"), mensagem, hashlib.sha256).hexdigest()


def pseudonimizar_texto(texto: str, chave: SecretStr | None = None) -> str:
    """Troca cada CPF válido do texto por `<cpf:HEX64>` (HEX64 = `pseudonimizar_cpf`).

    Para texto livre na entrada (ex.: pergunta do chat), antes de qualquer gravação, cache,
    LLM ou log. Sequências de 11 dígitos com DV inválido não são CPF e ficam como estão
    (o mascaramento de logs ainda as esconde).
    """

    def trocar(match: re.Match[str]) -> str:
        valor = match.group(0)
        if not cpf_valido(valor):
            return valor
        return f"<cpf:{pseudonimizar_cpf(valor, chave)}>"

    if not any(c.isdigit() for c in texto):
        return texto
    return _CPF_CANDIDATO.sub(trocar, texto)


# ----------------------------------------------------------------- CNPJ


def _valor_cnpj(caractere: str) -> int:
    # Regra do CNPJ alfanumérico: valor = código ASCII - 48 (dígitos mantêm o valor).
    return ord(caractere) - 48


def _dv_cnpj(base: str) -> str:
    pesos = [2, 3, 4, 5, 6, 7, 8, 9] * 2
    soma = sum(_valor_cnpj(c) * pesos[i] for i, c in enumerate(reversed(base)))
    resto = soma % 11
    return "0" if resto < 2 else str(11 - resto)


def cnpj_valido(cnpj: str) -> bool:
    """CNPJ numérico ou alfanumérico, com ou sem pontuação."""
    cru = re.sub(r"[./\-\s]", "", cnpj).upper()
    if not re.fullmatch(r"[0-9A-Z]{12}\d{2}", cru) or cru == cru[0] * 14:
        return False
    dv1 = _dv_cnpj(cru[:12])
    dv2 = _dv_cnpj(cru[:12] + dv1)
    return cru[12:] == dv1 + dv2


# ----------------------------------------------------------------- mascaramento


def _mascara_cnpj_alfa(match: re.Match[str]) -> str:
    valor = match.group(0)
    return CNPJ_MASK if not valor.isdigit() and cnpj_valido(valor) else valor


def mascarar_pii(texto: str) -> str:
    """Troca CPF/CNPJ (pontuados ou não) por `<cpf>`/`<cnpj>`."""
    if not any(c.isdigit() for c in texto):
        return texto
    texto = _CNPJ_PONTUADO.sub(CNPJ_MASK, texto)
    texto = _CPF_PONTUADO.sub(CPF_MASK, texto)
    texto = _DIGITOS_14.sub(CNPJ_MASK, texto)
    texto = _DIGITOS_11.sub(CPF_MASK, texto)
    return _CNPJ_ALFA_CRU.sub(_mascara_cnpj_alfa, texto)


def parece_documento(texto: str) -> bool:
    """Heurística ampla (11+ dígitos com separadores): para descartar identificadores."""
    return _PARECE_DOCUMENTO.search(texto) is not None
