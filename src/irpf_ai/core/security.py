"""Segurança de dados pessoais: validação de CPF/CNPJ, pseudonimização e mascaramento.

- `pseudonimizar_cpf`: HMAC-SHA256 com `PSEUDONIMO_KEY`. Estável (mesmo CPF e mesma chave
  dão o mesmo pseudônimo) e não reversível sem a chave. É a ÚNICA forma de um CPF sair
  desta camada.
- `pseudonimizar_texto`: troca CPFs válidos de um texto livre pelo pseudônimo.
- `mascarar_pii`: troca padrões de CPF/CNPJ por marcadores em qualquer texto (logs).

Um único reconhecedor de formato serve a validação, a pseudonimização e o mascaramento:
- dígitos Unicode (ex.: largura cheia) são normalizados para ASCII antes de tudo;
- separadores aceitos entre os grupos: ponto, hífen, barra e espaço (ou nenhum);
- a fronteira é alfanumérica, para não pegar pedaço de hash hex, com exceção dos prefixos
  colados `cpf`/`cnpj` (maiúsculas ou minúsculas);
- tokens `<cpf:HEX64>` e hashes hexadecimais longos (32+ caracteres, entre não alfanuméricos)
  nunca são reprocessados: o hexadecimal pode ter 11 dígitos com DV válido e não é CPF;
- CNPJ alfanumérico (IN RFB 2.229/2024) é reconhecido sem diferenciar maiúsculas.

Validação de dígitos verificadores é código determinístico (regra de produto 1).
"""

import hashlib
import hmac
import re
import unicodedata
import uuid
from collections.abc import Callable
from typing import Final

from pydantic import SecretStr

from irpf_ai.core import config

CPF_MASK: Final = "<cpf>"
CNPJ_MASK: Final = "<cnpj>"

_SEP = r"[.\s/-]?"
_ESQUERDA = r"(?:(?<=cpf)|(?<=cnpj)|(?<![0-9a-z]))"
_DIREITA = r"(?![0-9a-z])"
_CPF = re.compile(
    _ESQUERDA
    + r"[0-9]{3}"
    + _SEP
    + r"[0-9]{3}"
    + _SEP
    + r"[0-9]{3}"
    + _SEP
    + r"[0-9]{2}"
    + _DIREITA,
    re.IGNORECASE,
)
_CNPJ = re.compile(
    _ESQUERDA
    + r"[0-9a-z]{2}"
    + _SEP
    + r"[0-9a-z]{3}"
    + _SEP
    + r"[0-9a-z]{3}"
    + _SEP
    + r"[0-9a-z]{4}"
    + _SEP
    + r"[0-9]{2}"
    + _DIREITA,
    re.IGNORECASE,
)
_SEPARADORES = re.compile(r"[.\s/-]")
_CPF_ESTRITO = re.compile(r"[0-9]{3}[.\s/-]?[0-9]{3}[.\s/-]?[0-9]{3}[.\s/-]?[0-9]{2}")
# Qualquer sequência de 11+ dígitos, com ou sem separadores comuns (descartar identificadores).
_PARECE_NUMERO_DE_DOCUMENTO = re.compile(r"[0-9](?:[./_\s-]?[0-9]){10,}")
_NAO_ASCII = re.compile(r"[^\x00-\x7f]")

_PREFIXO_HMAC_CPF: Final = b"cpf:"


class DocumentoInvalidoError(ValueError):
    """CPF ou CNPJ com formato ou dígitos verificadores inválidos (sem ecoar o valor)."""


def _ascii(texto: str) -> str:
    """Compatibilidade Unicode (NFKC) e dígitos de qualquer sistema em ASCII."""
    if texto.isascii():
        return texto
    texto = unicodedata.normalize("NFKC", texto)

    def para_ascii(match: re.Match[str]) -> str:
        caractere = match.group(0)
        digito = unicodedata.digit(caractere, None)
        return caractere if digito is None else str(digito)

    return _NAO_ASCII.sub(para_ascii, texto)


# ----------------------------------------------------------------- CPF


def normalizar_cpf(cpf: str) -> str:
    """Só os 11 dígitos ASCII. Aceita ponto, hífen, barra e espaço entre os grupos."""
    texto = _ascii(cpf).strip()
    if not _CPF_ESTRITO.fullmatch(texto):
        msg = "CPF deve ter 11 dígitos"
        raise DocumentoInvalidoError(msg)
    return _SEPARADORES.sub("", texto)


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
    return digitos[9:] == dv1 + _dv_cpf(digitos[:9] + dv1)


def pseudonimizar_cpf(cpf: str, chave: SecretStr | None = None) -> str:
    """Pseudônimo estável do CPF: HMAC-SHA256 em hex (64 caracteres).

    `chave` padrão: `PSEUDONIMO_KEY` do `Settings`. Levanta `DocumentoInvalidoError` se o
    CPF não for válido; a mensagem do erro nunca inclui o valor recebido.
    """
    if not cpf_valido(cpf):
        msg = "CPF inválido"
        raise DocumentoInvalidoError(msg)
    if chave is None:
        chave = config.get_settings().pseudonimo_key
    mensagem = _PREFIXO_HMAC_CPF + normalizar_cpf(cpf).encode("ascii")
    return hmac.new(chave.get_secret_value().encode("utf-8"), mensagem, hashlib.sha256).hexdigest()


# Trechos protegidos: tokens já gerados e hashes hexadecimais longos (md5 tem 32 caracteres,
# sha1 40, sha256 64). O hexadecimal pode ter 11 dígitos seguidos com DV válido e nunca é CPF.
# A fronteira alfanumérica evita tratar como hash um CPF encostado em poucas letras
# ("DEADBEEF52998224725" tem 19 caracteres e continua sendo CPF). O grupo único faz o
# ``split`` devolver os trechos protegidos nas posições ímpares.
_PROTEGIDO = re.compile(
    r"(<cpf:[0-9a-f]{64}>|(?<![0-9a-z])[0-9a-f]{32,}(?![0-9a-z]))", re.IGNORECASE
)
_CPF_CANONICO = re.compile(r"(?<![0-9])[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}(?![0-9])")
# Os mesmos grupos de ``_CPF`` (e de ``normalizar_cpf``), mas com fronteira SÓ numérica: pega o
# CPF encostado em letras ("DOC529982247-25", "529.982.247-25DE", "DOC52998224725"), que a
# fronteira alfanumérica de ``_CPF`` deixa passar. Só conta com DV válido.
_CPF_FRONTEIRA_NUMERICA = re.compile(
    r"(?<![0-9])[0-9]{3}[.\s/-]?[0-9]{3}[.\s/-]?[0-9]{3}[.\s/-]?[0-9]{2}(?![0-9])"
)


def _fora_dos_protegidos(texto: str, trocar: Callable[[str], str]) -> str:
    partes = _PROTEGIDO.split(texto)  # ímpares: tokens e hashes, que ficam como estão
    return "".join(p if i % 2 else trocar(p) for i, p in enumerate(partes))


def _candidatos_cpf(texto: str) -> list[str]:
    """Todos os CPFs válidos do texto (já em ASCII), fora dos protegidos, nas duas fronteiras."""
    achados: list[str] = []
    for i, parte in enumerate(_PROTEGIDO.split(texto)):
        if i % 2 == 0:
            for padrao in (_CPF, _CPF_FRONTEIRA_NUMERICA):
                achados += [m.group(0) for m in padrao.finditer(parte) if cpf_valido(m.group(0))]
    return achados


def contem_cpf(texto: str) -> bool:
    """Há CPF válido no texto, em qualquer variante que ``pseudonimizar_texto`` troca (pontos,
    espaços, só o hífen, sem separador, encostado em letras). Regra central do projeto: vale
    para o chat, a ingestão, a carga das declarações e o Extrator."""
    texto = _ascii(texto)
    return any(c.isdigit() for c in texto) and bool(_candidatos_cpf(texto))


def resta_cpf_em_claro(texto: str) -> bool:
    """Sobrou CPF em texto que já deveria estar pseudonimizado? Além de ``contem_cpf``, o
    formato canônico conta mesmo com DV inválido (é CPF mal digitado, não outra coisa)."""
    resto = _PROTEGIDO.sub(" ", _ascii(texto))
    return bool(_CPF_CANONICO.search(resto)) or contem_cpf(resto)


def pseudonimizar_texto(texto: str, chave: SecretStr | None = None) -> str:
    """Troca cada CPF válido do texto por `<cpf:HEX64>` (HEX64 = `pseudonimizar_cpf`).

    Para texto livre na entrada (ex.: pergunta do chat), antes de qualquer gravação, cache,
    LLM ou log. O texto sai normalizado (dígitos em ASCII). Sequências com formato de CPF e
    DV inválido não são CPF e ficam como estão (o mascaramento de logs ainda as esconde).
    CPF encostado em letras também é trocado (segunda passada, fora dos tokens já gerados).
    Tokens e hashes hexadecimais longos ficam como estão nas duas passadas.
    """

    def trocar(match: re.Match[str]) -> str:
        valor = match.group(0)
        if not cpf_valido(valor):
            return valor
        return f"<cpf:{pseudonimizar_cpf(valor, chave)}>"

    texto = _ascii(texto)
    if not any(c.isdigit() for c in texto):
        return texto
    texto = _fora_dos_protegidos(texto, lambda parte: _CPF.sub(trocar, parte))
    return _fora_dos_protegidos(texto, lambda parte: _CPF_FRONTEIRA_NUMERICA.sub(trocar, parte))


# Para cada caractere da forma normalizada, o trecho [início, fim) do original de onde ele veio.
_Mapa = list[tuple[int, int]]
_TOKEN_COMPLETO = re.compile(r"<cpf:[0-9a-f]{64}>")


def _ascii_com_mapa(texto: str) -> tuple[str, _Mapa]:
    """A forma de `_ascii` e o mapa dela para o original. A unidade é o caractere com as marcas
    combinantes que o seguem ("o" + til vira "õ", como no NFKC da cadeia inteira); os
    caracteres que o NFKC abre de uma unidade ("½" vira 1, barra de fração e 2) apontam todos
    para o trecho dela."""
    partes: list[str] = []
    mapa: _Mapa = []
    i, n = 0, len(texto)
    while i < n:
        j = i + 1
        while j < n and unicodedata.combining(texto[j]):
            j += 1
        unidade = texto[i:j]
        lido = unidade if unidade.isascii() else _ascii(unidade)
        partes.append(lido)
        mapa += [(i, j)] * len(lido)
        i = j
    return "".join(partes), mapa


def _trocas_de_cpf(
    normal: str, padrao: re.Pattern[str], chave: SecretStr | None
) -> list[tuple[int, int, str]]:
    """[início, fim) e o token de cada CPF válido que `padrao` acha na forma normalizada, fora
    dos protegidos (cada parte entre eles é lida sozinha, como em `_fora_dos_protegidos`)."""
    trocas: list[tuple[int, int, str]] = []
    inicio = 0
    for i, parte in enumerate(_PROTEGIDO.split(normal)):
        if i % 2 == 0:
            for m in padrao.finditer(parte):
                if cpf_valido(m.group(0)):
                    token = f"<cpf:{pseudonimizar_cpf(m.group(0), chave)}>"
                    trocas.append((inicio + m.start(), inicio + m.end(), token))
        inicio += len(parte)
    return trocas


def _expandir_cortes(
    original: str, normal: str, mapa: _Mapa, trocas: list[tuple[int, int, str]]
) -> tuple[str, _Mapa]:
    """A unidade do original que um limite de troca atravessa ("½" com o 1 num CPF e o 2 no
    outro) é escrita na forma normalizada, com um trecho por caractere: assim cada troca cai em
    unidades inteiras e não corta a vizinha (revisão do Lince no PR #257). O resto fica."""
    cortadas = {
        mapa[k]
        for ini, fim, _ in trocas
        for k in (ini, fim)
        if 0 < k < len(mapa) and mapa[k - 1] == mapa[k]
    }
    if not cortadas:
        return original, mapa
    saida: list[str] = []
    novo: _Mapa = []
    tamanho = pos = j = 0
    while j < len(normal):
        a, b = mapa[j]
        k = j
        while k < len(normal) and mapa[k] == (a, b):
            k += 1
        saida.append(original[pos:a])
        tamanho += a - pos
        if (a, b) in cortadas:
            saida.append(normal[j:k])
            novo += [(tamanho + t, tamanho + t + 1) for t in range(k - j)]
            tamanho += k - j
        else:
            saida.append(original[a:b])
            novo += [(tamanho, tamanho + b - a)] * (k - j)
            tamanho += b - a
        pos, j = b, k
    saida.append(original[pos:])
    return "".join(saida), novo


def _trocar_nos_dois(
    original: str, normal: str, mapa: _Mapa, trocas: list[tuple[int, int, str]]
) -> tuple[str, str, _Mapa]:
    """Aplica as trocas achadas na forma normalizada ao ORIGINAL (as unidades de onde vieram os
    caracteres; depois de `_expandir_cortes`, sempre inteiras) e à forma normalizada, com o mapa
    refeito: a passada seguinte lê o token como protegido."""
    saida_o: list[str] = []
    saida_n: list[str] = []
    novo: _Mapa = []
    tamanho = pos_o = pos_n = 0

    def copiar(ate_n: int, ate_o: int) -> None:
        nonlocal tamanho
        saida_o.append(original[pos_o:ate_o])
        saida_n.append(normal[pos_n:ate_n])
        novo.extend((tamanho + a - pos_o, tamanho + b - pos_o) for a, b in mapa[pos_n:ate_n])
        tamanho += ate_o - pos_o

    for ini, fim, token in trocas:
        o_ini, o_fim = mapa[ini][0], mapa[fim - 1][1]
        copiar(ini, o_ini)
        saida_o.append(token)
        saida_n.append(token)
        novo.extend((tamanho + t, tamanho + t + 1) for t in range(len(token)))
        tamanho += len(token)
        pos_o, pos_n = o_fim, fim
    copiar(len(normal), len(original))
    return "".join(saida_o), "".join(saida_n), novo


def _fragmentos_de_token(texto: str) -> int:
    """Quantos "cpf:" sobram fora dos tokens inteiros (um token cortado deixa um)."""
    return _TOKEN_COMPLETO.sub("", texto).lower().count("cpf:")


def pseudonimizar_preservando(texto: str, chave: SecretStr | None = None) -> str:
    """Como `pseudonimizar_texto`, mas o texto fora dos CPFs é gravado como veio (#253).

    A detecção é a mesma (as duas passadas, sobre a forma normalizada: NFKC e dígitos em ASCII),
    numa CÓPIA com mapa de posições para o original, e a troca pelo token é feita no original:
    "1º", "nº", "§ 1º" e "m²" ficam, e o CPF de largura total ou sobrescrito, que só a forma
    normalizada revela, sai trocado. Só a unidade do original que um limite de troca atravessa
    é escrita normalizada. Rede de segurança: se a forma normalizada do resultado ainda tiver
    um CPF válido fora dos tokens, ou um token cortado, vale `pseudonimizar_texto` (perde
    formatação, nunca privacidade). Para a conversa gravada e a auditoria do chat."""
    if texto.isascii():
        return pseudonimizar_texto(texto, chave)
    normal, mapa = _ascii_com_mapa(texto)
    if not any(c.isdigit() for c in normal):
        return texto
    original = texto
    for padrao in (_CPF, _CPF_FRONTEIRA_NUMERICA):
        trocas = _trocas_de_cpf(normal, padrao, chave)
        if trocas:
            original, mapa = _expandir_cortes(original, normal, mapa, trocas)
            original, normal, mapa = _trocar_nos_dois(original, normal, mapa, trocas)
    if _candidatos_cpf(_ascii(original)) or _fragmentos_de_token(original) != (
        _fragmentos_de_token(texto)
    ):
        return pseudonimizar_texto(texto, chave)
    return original


def pseudonimizar_documento(texto: str, chave: SecretStr | None = None) -> str:
    """Como `pseudonimizar_texto`, mas preserva o texto fora dos CPFs (sem NFKC).

    Para texto de documento (OCR), origem e metadados da ingestão (#5), que o Extrator ainda
    vai ler: `nº`, `1º` e `m²` ficam como vieram. Duas passadas, sempre fora dos tokens e dos
    hashes hexadecimais longos (#108): a fronteira alfanumérica de `_CPF` e a fronteira só
    numérica (CPF encostado em letras, como num nome de arquivo). Se, depois disso, a normalização ainda revelar um CPF válido
    (dígitos não ASCII, por exemplo de largura total), o texto inteiro é normalizado e passa
    pelas mesmas duas passadas: na dúvida, perde formatação, nunca privacidade.
    """

    def trocar(match: re.Match[str]) -> str:
        valor = match.group(0)
        if not cpf_valido(valor):
            return valor
        return f"<cpf:{pseudonimizar_cpf(valor, chave)}>"

    def duas_passadas(valor: str) -> str:
        if not any(c.isdigit() for c in valor):
            return valor
        valor = _fora_dos_protegidos(valor, lambda parte: _CPF.sub(trocar, parte))
        return _fora_dos_protegidos(valor, lambda parte: _CPF_FRONTEIRA_NUMERICA.sub(trocar, parte))

    trocado = duas_passadas(texto)
    if trocado.isascii():
        return trocado
    restante = _PROTEGIDO.sub(" ", _ascii(trocado))
    if any(
        cpf_valido(m.group(0))
        for padrao in (_CPF, _CPF_FRONTEIRA_NUMERICA)
        for m in padrao.finditer(restante)
    ):
        return duas_passadas(_ascii(texto))
    return trocado


# ----------------------------------------------------------------- CNPJ


def _dv_cnpj(base: str) -> str:
    # Regra do CNPJ alfanumérico: valor = código ASCII - 48 (dígitos mantêm o valor).
    pesos = [2, 3, 4, 5, 6, 7, 8, 9] * 2
    soma = sum((ord(c) - 48) * pesos[i] for i, c in enumerate(reversed(base)))
    resto = soma % 11
    return "0" if resto < 2 else str(11 - resto)


def _cnpj_cru_valido(cru: str) -> bool:
    if not re.fullmatch(r"[0-9A-Z]{12}[0-9]{2}", cru) or cru == cru[0] * 14:
        return False
    dv1 = _dv_cnpj(cru[:12])
    return cru[12:] == dv1 + _dv_cnpj(cru[:12] + dv1)


def cnpj_valido(cnpj: str) -> bool:
    """CNPJ numérico ou alfanumérico, com ou sem pontuação, maiúsculas ou minúsculas."""
    return _cnpj_cru_valido(_SEPARADORES.sub("", _ascii(cnpj).strip()).upper())


# ----------------------------------------------------------------- mascaramento


def _mascara_cnpj(match: re.Match[str]) -> str:
    cru = _SEPARADORES.sub("", match.group(0)).upper()
    # Só dígitos: esconde sempre (na dúvida). Com letras: só se o DV bater (evita hash).
    if cru.isdigit() or _cnpj_cru_valido(cru):
        return CNPJ_MASK
    return match.group(0)


def trechos_cnpj_alfanumerico(texto: str) -> list[tuple[int, int]]:
    """As faixas [início, fim) de CNPJ com letra e DV válido, fora dos trechos protegidos (o
    numérico fica para a regra de números do retrato público, que o cobre)."""
    protegidos = [m.span() for m in _PROTEGIDO.finditer(texto)]
    faixas = []
    for m in _CNPJ.finditer(texto):
        dentro = any(a <= m.start() < b or a < m.end() <= b for a, b in protegidos)
        cru = _SEPARADORES.sub("", m.group(0)).upper()
        if not dentro and not cru.isdigit() and _cnpj_cru_valido(cru):
            faixas.append(m.span())
    return faixas


def mascarar_pii(texto: str) -> str:
    """Troca CPF/CNPJ por `<cpf>`/`<cnpj>`.

    CPF e CNPJ numéricos são escondidos mesmo com DV inválido (na dúvida, esconde); CNPJ
    alfanumérico só com DV válido, para não corromper hashes e identificadores. Tokens
    `<cpf:HEX64>` e hashes hexadecimais longos ficam como estão.
    """
    texto = _ascii(texto)
    if not any(c.isdigit() for c in texto):
        return texto
    texto = _fora_dos_protegidos(
        texto, lambda parte: _CPF.sub(CPF_MASK, _CNPJ.sub(_mascara_cnpj, parte))
    )

    def encostado(match: re.Match[str]) -> str:  # só com DV válido: não corrompe hashes
        return CPF_MASK if cpf_valido(match.group(0)) else match.group(0)

    # Fora dos protegidos: o hexadecimal pode ter 11 dígitos com DV válido.
    return _fora_dos_protegidos(texto, lambda parte: _CPF_FRONTEIRA_NUMERICA.sub(encostado, parte))


def parece_documento(texto: str) -> bool:
    """Heurística ampla para descartar identificadores: CPF/CNPJ reconhecível ou 11+ dígitos."""
    texto = _ascii(texto)
    return mascarar_pii(texto) != texto or _PARECE_NUMERO_DE_DOCUMENTO.search(texto) is not None


_MAX_TENTATIVAS_ID: Final = 50


def _uuid_hex() -> str:
    return uuid.uuid4().hex


def id_opaco(gerar: Callable[[], str] = _uuid_hex) -> str:
    """Id aleatório (uuid4 em hex) que passa no `parece_documento`.

    Cerca de 5% dos uuid4 em hex têm 11 ou mais dígitos seguidos: como conversation_id ou
    turno_id, cairiam no filtro de documento da requisição seguinte. Esses são descartados.
    """
    for _ in range(_MAX_TENTATIVAS_ID):
        if not parece_documento(candidato := gerar()):
            return candidato
    msg = "não foi possível gerar um id sem cara de documento"
    raise RuntimeError(msg)
