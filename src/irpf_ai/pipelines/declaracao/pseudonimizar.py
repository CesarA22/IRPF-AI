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
- O tipo do documento vem do leitor (``IN_TIPO_CPF_CNPJ`` e DV, #339). Documento inválido ou
  ambíguo: o nome vira rótulo, o documento sai vazio e a declaração fica em revisão.
- CNPJ de PJ nunca vira PF. O nascimento sai.
- Texto livre (``limpar_texto``):
  - CNPJ com DV válido (numérico ou alfanumérico, cru ou pontuado) fica, na forma pontuada. Se
    o texto o chama de CPF, ou se é CPF válido colado a letras ou a "000" sem rótulo de CNPJ, é
    ambíguo: sai como ``<DOCUMENTO>``, vira pendência e a gravação falha fechada (revisão);
  - os nomes do dicionário e suas variantes, as datas de nascimento (inclusive ISO e por
    extenso), o endereço, as contas e os números do dicionário saem;
  - o CPF passa pelo reconhecedor do chat (#254/#288, todas as formas), com a chave do destino;
  - o CPF formatado com DV inválido, o e-mail, o CEP, o telefone e a agência/conta saem;
  - o nome antes ou depois de um CPF ou documento entra no dicionário (``TERCEIRO-n``).

``gravar_saida`` só aceita uma ``Pseudonimizada`` e só grava fora de repositório git. A
conferência (``conferir``) roda sobre os BYTES FINAIS gravados. Ela usa o reconhecedor de CPF
do #288 (``varredura_cpf.contar``), os detectores de e-mail, telefone e CEP da varredura de
privacidade da etapa 1 (#18), os padrões mais largos deste módulo e o dicionário. Qualquer
resíduo desfaz a gravação e levanta ``ResiduoError``, só com as contagens. Nada aqui registra
CPF, nome ou valor em log ou exceção.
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
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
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
    "16": (Campo(175, 9), Campo(326, 11)),  # CEP, NIT/PIS
    "25": (Campo(101, 11),),  # NIT/PIS
    "27": (Campo(684, 9),),  # CEP
}
_CONTAS = {"16": (Campo(510, 20), Campo(426, 2)), "27": (Campo(1104, 20), Campo(1040, 2))}
_TELEFONES = {
    "16": ((Campo(348, 4), Campo(498, 11)), (Campo(486, 2), Campo(488, 9))),
    "25": ((Campo(203, 2), Campo(205, 9)),),
}
_LOGRADOUROS: dict[str, tuple[Campo | None, Campo]] = {
    "16": (Campo(74, 15), Campo(89, 40)),  # TIP_LOGRA, NM_LOGRA
    "27": (None, Campo(558, 40)),
}
_TIPOS_DE_LOGRADOURO = (
    ("RUA", "R"),
    ("AVENIDA", "AV", "AVN"),
    ("ALAMEDA", "AL"),
    ("TRAVESSA", "TV", "TRAV"),
    ("ESTRADA", "EST", "ESTR"),
    ("RODOVIA", "ROD"),
    ("PRACA", "PC", "PCA"),
    ("LARGO", "LGO"),
    ("VILA", "VL"),
    ("QUADRA", "QD"),
    ("VIA",),
)
_MESES = (
    *("JANEIRO", "FEVEREIRO", "MARCO", "ABRIL", "MAIO", "JUNHO"),
    *("JULHO", "AGOSTO", "SETEMBRO", "OUTUBRO", "NOVEMBRO", "DEZEMBRO"),
)

_TOKEN = re.compile(r"(<cpf:[0-9a-f]{64}>)", re.IGNORECASE)  # grupo: split devolve os tokens
_PROTEGIDO = re.compile(r"<cpf:[0-9a-f]{64}>|(?<![0-9a-z])[0-9a-f]{32,}(?![0-9a-z])", re.I)
_GUARDA = 0xE000  # caracteres de uso privado que guardam o CNPJ durante a limpeza
_CNPJ_TEXTO = re.compile(
    r"(?<![0-9A-Z])[0-9A-Z]{2}\.?[0-9A-Z]{3}\.?[0-9A-Z]{3}/?[0-9A-Z]{4}-?\d{2}(?![0-9A-Z])", re.I
)
_CONTEXTO_DO_DOCUMENTO = re.compile(
    r"\b(CPF|CNPJ)(?:\s*/\s*(MF|CPF|CNPJ))?\b[^A-Z0-9]{0,4}(?:N[O0]?\.?\W{0,3})?$", re.I
)
_SEP = r"[\s.\-/\u2010-\u2015\u00b7]*"
_CPF_AMPLO = re.compile(rf"(?<!\d)\d{{3}}{_SEP}\d{{3}}{_SEP}\d{{3}}{_SEP}\d{{2}}(?!\d)")
_CPF_FORMATADO = re.compile(r"(?<!\d)\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)")
_CPF_COM_ZEROS = re.compile(r"(?<!\d)000(\d{11})(?!\d)")  # o CNPJ válido já saiu antes
_EMAIL = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.IGNORECASE)
_CEP = re.compile(
    r"(?<!\d)\d{2}\.?\d{3}\s?-\s?\d{3}(?!\d)|\bCEP\W{0,3}\d{2}\.?\d{3}\s?-?\s?\d{3}(?!\d)"
)
_NOVE = r"(?:9[\s.\-]?)?"  # o nono dígito, colado ou separado
_TELEFONE = re.compile(
    # dois anos ("2019-2020") não são telefone
    r"(?<!\d)(?!(?:19|20)\d{2}\s*-\s*(?:19|20)\d{2}(?!\d))"
    rf"(?:\(?\d{{2}}\)?\s*)?{_NOVE}\d{{4}}\s*-\s*\d{{4}}(?!\d)"
    rf"|\(\d{{2}}\)\s*{_NOVE}\d{{4}}[\s.\-]?\d{{4}}(?!\d)"
    rf"|\+\s?55\W{{0,3}}\d{{2}}\W{{0,3}}{_NOVE}\d{{4}}[\s.\-]?\d{{4}}(?!\d)"
    r"|(?<!\d)\d{2}\s+9[\s.\-]?\d{4}[\s.\-]?\d{4}(?!\d)"  # DDD e celular, sem parênteses
    r"|\b(?:TEL|TELEFONE|FONE|CEL|CELULAR|WHATSAPP|WHATS|CONTATO)\b\W{0,3}"
    rf"(?:\+?\s?55\W{{0,3}})?(?:\d{{2}}\W{{0,3}})?{_NOVE}\d{{4}}[\s.\-]?\d{{4}}(?!\d)"
)
# Agência e conta em texto livre (#346): a palavra fica, o número (ou o par agência e conta,
# com barra, vírgula, ponto e vírgula, hífen ou espaço entre os dois, com ou sem espaço) vira
# <CONTA>. Centavos são a vírgula com EXATAMENTE dois algarismos, sem DV depois: o valor em reais
# (``1.234,56``) não casa, e a conta de três ou mais algarismos depois da vírgula casa
# (``1234,56789-0``). Também é o que a conferência conta como resíduo.
_CENTAVOS = r",\d{2}(?![\dX]|-[\dX])"
_NUMERO_CONTA = rf"\d[\d.\-/]{{2,}}X?(?![\d.]*{_CENTAVOS})"
_CONTA = re.compile(
    r"\b(?:AG|AGENCIA|C/C|CC|C/P|POUPANCA"
    r"|CONTA(?:[\s-]+(?:CORRENTE|POUPANCA|SALARIO|INVESTIMENTO|PAGAMENTO))?)"
    r"(?:\s*(?:/|\bE\b)\s*(?:CONTA|CC|C/C|C/P|DV))?\.?\s*(?:N[O0]?\.?\s*)?[:\-]?\s*"
    rf"({_NUMERO_CONTA}(?:(?:\s*[/;,\-]\s*|\s+){_NUMERO_CONTA})?)(?!\d)(?!{_CENTAVOS})"
)
# Algarismos logo depois do marcador: o par não foi consumido inteiro. Conta como resíduo.
_RESTO_DE_CONTA = re.compile(r"<CONTA>[^A-Z0-9<'\"]{0,4}\d{3,}")
# Texto livre que vai ao grafo (#357): a discriminação de bens e dívidas e os nomes de fonte e
# beneficiário que não viram rótulo. A conta citada sem a palavra-chave logo antes ("CONTA
# <produto> 123456789") e com o campo estruturado vazio passava pela limpeza. Agora, toda
# sequência de algarismos (seguidos, ou ligados por UM ponto, hífen ou barra; vírgula não liga),
# em qualquer posição (o fim de um chassi conta), com 5 ou mais algarismos vira rótulo neutro.
# Ficam só: a data com dia e mês válidos (dd/mm/aaaa, dd/mm/aa, dd.mm.aaaa, dd-mm-aaaa, mm/aaaa,
# aaaa-mm-dd), o CNPJ pontuado válido, os tokens (só letras, ou o <cpf:...>; "<123456789>" não é
# token) e, se tiver forma de número, o valor (vírgula e exatamente 2 algarismos, sem algarismo ou
# ".,-/" e algarismo depois) e a sequência com moeda logo antes ou unidade logo depois. É a mesma
# definição da varredura de sequências longas do Farol. O rótulo é <CONTA> nos grupos de conta e
# aplicação e <NUMERO> nos demais: pega conta, RENAVAM, matrícula, inscrição de IPTU, apólice e
# contrato.
GRUPOS_DE_CONTA = frozenset({"04", "06", "07"})
_LIVRE = re.compile(
    r"(<[A-Za-z]+>|<(?i:cpf:[0-9a-f]{64})>)"
    r"|([0-9A-Z]{2}\.[0-9A-Z]{3}\.[0-9A-Z]{3}/[0-9A-Z]{4}-\d{2})|(\d+(?:[.\-/]\d+)*)"
)
# Quando um pedaço vira rótulo, a cadeia ligada por vírgula sem espaço vai junto, para os dois
# lados: "12345,45678-9" e "1234,56789-0" não deixam pedaço de conta.
_CADEIA_ANTES = re.compile(r"(?:\d+(?:[.\-/]\d+)*,)+$")
_CADEIA_DEPOIS = re.compile(r"(?:,\d+(?:[.\-/]\d+)*)+")
_DIA, _MES = r"(?:0[1-9]|[12]\d|3[01])", r"(?:0[1-9]|1[0-2])"
_DATA_LIVRE = re.compile(
    rf"{_DIA}/{_MES}/(?:\d{{4}}|\d{{2}})|{_DIA}\.{_MES}\.\d{{4}}|{_DIA}-{_MES}-\d{{4}}"
    rf"|{_MES}/\d{{4}}|\d{{4}}-{_MES}-{_DIA}"
)
_VALOR_DEPOIS = re.compile(r",\d{2}(?!\d|[.,\-/]\d)")
# Valor, moeda e unidade só excetuam sequência com forma de número: só algarismos, ou milhar com
# ponto. "123-456 QUOTAS" e "1234.56789-0,00" continuam sendo sequência solta.
_FORMA_DE_NUMERO = re.compile(r"\d+|\d{1,3}(?:\.\d{3})+")
_MOEDA_ANTES = re.compile(r"(?:R\$|US\$|U\$|USD|EUR|GBP|CHF|JPY|BRL)\s?$")
_UNIDADE_DEPOIS = re.compile(
    r"\s?(?:%|(?:QUOTAS?|COTAS?|ACOES|ACAO|TITULOS?|UNIDADES?|M2|M3|METROS?|HA|HECTARES?"
    r"|ALQUEIRES?|KG|GRAMAS?|REAIS|DOLARES|EUROS)(?![A-Z0-9]))"
)
# Número do logradouro: com ou sem ponto de milhar ("1.234"), com letra, a faixa ("123 A 125") e
# o segundo número depois da vírgula ("PROJETADA 2, 177"). Antes dele, vírgula ou hífen e o
# prefixo (N, NO, NR, NRO, NUM, NUMERO). Número seguido de ".,-/" e algarismo não é de logradouro:
# é data, valor ou número maior ("ADQUIRIDA EM 31/12/2025" fica).
_NUM_LOGRADOURO = r"(?:\d{1,3}(?:\.\d{3})+|\d{1,6})[A-Z]?"
_PREFIXO_DE_NUMERO = r"(?:N(?:[O0]|RO?|UM|UMERO)?\.?\s*)?"
_FIM_DE_NUMERO = r"(?![0-9A-Z]|[.,/\-]\d)"
_NUMERO_DE_LOGRADOURO = (
    rf"\s*[,\-]?\s*{_PREFIXO_DE_NUMERO}{_NUM_LOGRADOURO}"
    rf"(?:\s?(?:A|E|/|-)\s?{_NUM_LOGRADOURO}(?![0-9A-Z]))?"
    rf"(?:\s*,\s*{_PREFIXO_DE_NUMERO}{_NUM_LOGRADOURO})?{_FIM_DE_NUMERO}"
)
# Logradouro com número em texto livre (#357): o tipo, até 8 palavras e o número. O endereço do
# campo estruturado já sai pelo dicionário; este pega o que não está nele.
_LOGRADOURO_LIVRE = re.compile(
    r"(?<![A-Z0-9])(?:RUA|R\.|AVENIDA|AV\.?|ALAMEDA|AL\.|TRAVESSA|TV\.|ESTRADA|ESTR\.|RODOVIA"
    r"|ROD\.|PRACA|PCA\.?|LARGO|VIELA|BECO)\s+[A-Z0-9][A-Z0-9'.]*(?:\s+[A-Z0-9][A-Z0-9'.]*){0,7}?"
    rf"{_NUMERO_DE_LOGRADOURO}"
)
# Número da unidade do imóvel (#357): de 1 a 4 algarismos, com letra opcional, logo depois da
# palavra de unidade, a lista ou faixa que segue ("APTOS 101 E 102", "51/52") e o número entre
# parênteses logo depois, que é a mesma unidade em outra notação ("LOTE 12 (12A)"). Junto com o nome
# do edifício ou condomínio, o apartamento leva à pessoa pelo registro de imóveis; sem o número,
# não. O nome do edifício fica. Valor logo depois ("LOTE 360,00 M2"), data e parte de número
# maior ("LOTE 1.000 M2") ficam; 5+ algarismos já saem como sequência solta.
_NUMERO_CURTO = r"\d{1,4}[A-Z]?"
_UNIDADE_DO_IMOVEL = re.compile(
    r"(?<![A-Z0-9])(?:APARTAMENTOS?|APTOS?|APS?|LOTES?|LT|QUADRAS?|QD|CASAS?|SALAS?|BLOCOS?|BL"
    r"|UNIDADES?|BOX|VAGAS?)\.?:?\s*(?:N[O0]?S?\.?\s*|NUMEROS?\s*)?"
    rf"({_NUMERO_CURTO}(?:(?:\s?(?:E|A|/|-)\s?|,\s|,(?!\d{{2}}(?!\d))){_NUMERO_CURTO})*"
    rf"(?:\s?\(\s?{_NUMERO_CURTO}\s?\))?)"
    rf"{_FIM_DE_NUMERO}"
)
# Onde a conferência procura: na saída do #340 e no plano da carga (ADR 0017).
_CAMPOS_LIVRES = frozenset(
    {"discriminacao", "beneficiario", "fonte", "relacao", "identificador", "contraparte_nome"}
)
# Nome de outro dossiê da carga: rótulo único, sem dizer de quem é (#346, rodada 2). Não depende
# da ordem dos dossiês nem atribui homônimo a um titular.
ROTULO_ALHEIO = "PESSOA-DE-OUTRO-DOSSIE"
# Detectores da varredura de privacidade da etapa 1 (#18), com os mesmos padrões.
_VARREDURA_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_VARREDURA_TELEFONE = re.compile(r"\(\d{2}\)\s?9?\d{4}-\d{4}")
_VARREDURA_CEP = re.compile(r"(?<!\d)\d{5}-\d{3}(?!\d)")
_FORMATO_CPF = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
_FORMATO_CNPJ = re.compile(r"[0-9A-Z]{2}\.[0-9A-Z]{3}\.[0-9A-Z]{3}/[0-9A-Z]{4}-\d{2}")

# Nome colado a um CPF, antes ("FULANO DE TAL, CPF <cpf:...>") ou depois ("<cpf:...> - FULANO").
_ANTES_DE_CPF = re.compile(
    r"((?:[A-Z]{2,} ){0,11}[A-Z]{2,})"
    r"( ?[,;:(\-]? ?(?:CPF(?:/MF)? ?(?:N[O0]?\.? ?)?[:\-]? ?)?)(?=<cpf:|<DOCUMENTO>)",
    re.IGNORECASE,
)
_DEPOIS_DE_CPF = re.compile(
    r"(<cpf:[0-9a-f]{64}>\)?|<DOCUMENTO>\)?)( ?[,;:(\-/]? ?(?:NOME ?:? ?)?)"
    r"((?:[A-Z]{2,} ){0,11}[A-Z]{2,})",
    re.IGNORECASE,
)


def _conjunto(palavras: str) -> frozenset[str]:
    return frozenset(palavras.split())


_PARTICULAS = _conjunto("DE DA DO DAS DOS E")
_TITULOS = _conjunto("SR SRA DR DRA")
_SUFIXOS = _conjunto("FILHO FILHA JUNIOR JR NETO NETA SOBRINHO SOBRINHA SEGUNDO")
_SEM_NOME = _conjunto(
    "A AO AOS AS O OS PARA COM POR PELO PELA EM NO NA NOS NAS SOB ENTRE CONTRA SR SRA DR DRA "
    "EMPRESTIMO CONTA SALDO IMOVEL APARTAMENTO CASA TERRENO ADQUIRIDO ADQUIRIDA VENDIDO VENDIDA "
    "DOADO DOADA DOACAO RECEBIDO RECEBIDA HERANCA PAGO PAGA CONCEDIDO CONCEDIDA CREDITO DEBITO "
    "DIVIDA MUTUO SOCIO SOCIA CONJUGE FILHO FILHA PAI MAE IRMAO IRMA ESPOSA MARIDO QUOTAS ACOES "
    "VALOR REFERENTE CONFORME LTDA CPF CNPJ MF NOME HERDADO HERDADA COMPRADO COMPRADA QUITADO "
    "QUITADA FINANCIADO FINANCIADA EMPRESTADO EMPRESTADA CEDIDO CEDIDA TRANSFERIDO TRANSFERIDA "
    "COMPRA VENDA CESSAO PAGAMENTO VENDEDOR VENDEDORA COMPRADOR COMPRADORA LOCADOR LOCATARIO "
    "INQUILINO PROPRIETARIO CONTRATO BANCO CORRETORA EMPRESA SOCIEDADE DOC DOCUMENTO "
    "TITULAR DEPENDENTE BENEFICIARIO FONTE TERCEIRO PESSOA"  # os rótulos nunca são nome
)
_ANTES_DO_NUMERO = _conjunto("CPF MF NO NUMERO INSCRITO INSCRITA PORTADOR PORTADORA SOB")


class ChaveAusenteError(ValueError):
    """Sem a chave do ambiente de destino não há pseudônimo (nunca usa um padrão)."""


class EntradaInseguraError(ValueError):
    """O arquivo não permite pseudonimizar com segurança (mensagem sem valores)."""


class GravacaoError(RuntimeError):
    """A saída não pôde ser gravada (mensagem neutra, sem caminho)."""


class RevisaoNecessariaError(RuntimeError):
    """Documento ambíguo ou inválido: a gravação falha fechada e o caso vai para revisão."""

    def __init__(self, pendencias: tuple[str, ...]) -> None:
        self.pendencias = pendencias
        super().__init__("revisão humana necessária: " + "; ".join(pendencias))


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
    # caractere de controle vira espaço: o JSON o escreveria "\u00NN", com algarismos
    return re.sub(r"[\s\x00-\x1f\x7f]+", " ", sem_acento).strip().upper()


def _variantes(nome: str) -> set[str]:
    """Inteiro, sem partículas, primeiro e último (e invertido), dois primeiros, dois últimos."""
    partes = [p for p in nome.split() if p not in _TITULOS]
    nucleo = [p for p in partes if p not in _PARTICULAS | _SUFIXOS]
    v = {" ".join(partes)}
    if len(nucleo) >= 2:
        primeiro, ultimo = nucleo[0], nucleo[-1]
        v |= {" ".join(nucleo), f"{primeiro} {ultimo}", f"{ultimo} {primeiro}"}
        v |= {f"{ultimo}, {primeiro}"}
    if len(nucleo) >= 3:
        v |= {f"{nucleo[0]} {nucleo[1]}", " ".join(nucleo[-2:])}
    return {x for x in v if len(x.split()) >= 2}


def _so_digitos(texto: str) -> str:
    return re.sub(r"[^0-9]", "", texto)


def _contexto(texto: str, inicio: int) -> str:
    """CPF, CNPJ ou nada: o rótulo logo antes do número ("CPF/MF" é CPF; "CPF/CNPJ", nada)."""
    m = _CONTEXTO_DO_DOCUMENTO.search(texto[max(0, inicio - 20) : inicio])
    rotulos = {r.upper() for r in m.groups() if r} - {"MF"} if m else set()
    return rotulos.pop() if len(rotulos) == 1 else ""


def _cnpjs(texto: str) -> list[tuple[int, int, bool]]:
    """As faixas de CNPJ com DV válido e, para cada uma, se é ambígua com um CPF.

    Ambígua: o texto a chama de CPF, ou, sem a forma pontuada e sem rótulo de CNPJ, os 11
    dígitos finais são um CPF válido colados a letras ("CPF" + CPF, "AEA" + CPF) ou a "000".
    """
    faixas = []
    for m in _CNPJ_TEXTO.finditer(texto):
        bruto = m.group(0).upper()
        if cnpj_valido(bruto):
            contexto = _contexto(texto, m.start())
            limpo = re.sub(r"[^0-9A-Z]", "", bruto)
            cauda, cabeca = limpo[-11:], limpo[:3]
            cpf_dentro = cauda.isdigit() and cpf_valido(cauda)
            colado = cpf_dentro and (cabeca.isalpha() or cabeca == "000") and "/" not in bruto
            ambiguo = "CPF" in (contexto, cabeca) or (colado and contexto != "CNPJ")
            faixas.append((m.start(), m.end(), ambiguo))
    return faixas


def _cnpj_pontuado(bruto: str) -> str:
    """A forma canônica do CNPJ, que o reconhecedor de CPF do #288 não confunde com CPF."""
    d = re.sub(r"[^0-9A-Z]", "", bruto.upper())
    return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"


def _padrao_endereco(tipos: Iterable[str], nome: str) -> str:
    alternativas = "|".join(re.escape(t) for t in tipos)
    tipo = rf"(?:{alternativas})\.?\s+" if alternativas else ""
    numero = rf"(?:{_NUMERO_DE_LOGRADOURO})?"
    return rf"(?<![A-Z0-9]){tipo}{re.escape(nome)}{numero}(?![A-Z0-9])"


@dataclass
class Dicionario:
    """Identificadores do dossiê, tirados do DBK. Só em memória; fora do ``repr``."""

    dossie: str
    cpfs: set[str] = field(default_factory=set, repr=False)  # 11 dígitos
    nomes: dict[str, str] = field(default_factory=dict, repr=False)  # variante → rótulo
    datas: set[str] = field(default_factory=set, repr=False)  # DDMMAAAA
    enderecos: set[str] = field(default_factory=set, repr=False)  # padrões
    contas: set[str] = field(default_factory=set, repr=False)  # 5 dígitos ou mais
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
        """CPF, também com zeros à esquerda, e números longos. CNPJ válido não entra."""
        s = bruto.strip().upper()
        d = _so_digitos(s)
        if len(d) == 14 and d.startswith("000") and cpf_valido(d[3:]):
            self.cpfs.add(d[3:])  # se o DV de CNPJ também bater, o caso é ambíguo: protege
        if len(s) == 14 and cnpj_valido(s):
            return
        if len(d) == 11 and cpf_valido(d):
            self.cpfs.add(d)
        if len(d) >= 8:
            self.numeros.add(d)

    def numero(self, bruto: str) -> None:
        d = _so_digitos(bruto)
        if len(d) >= 8 and len(set(d)) > 1:
            self.numeros.add(d)

    def conta(self, numero: str, dv: str) -> None:
        d, v = _so_digitos(numero).lstrip("0"), _so_digitos(dv)
        if len(d) >= 5 and len(set(d)) > 1:
            self.contas |= {d, d + v} if v else {d}

    def incorporar(self, outro: Dicionario) -> None:
        """Os identificadores de outro dossiê (ou de outra versão) da mesma carga, para a limpeza
        deste texto. Os rótulos próprios prevalecem; o nome alheio vira ``ROTULO_ALHEIO``."""
        self.cpfs |= outro.cpfs
        self.numeros |= outro.numeros
        self.contas |= outro.contas
        self.datas |= outro.datas
        self.enderecos |= outro.enderecos
        for variante in outro.nomes:
            self.nomes.setdefault(variante, ROTULO_ALHEIO)

    def data(self, bruto: str) -> None:
        d = _so_digitos(bruto)
        if len(d) == 8 and 1 <= int(d[:2]) <= 31 and 1 <= int(d[2:4]) <= 12:
            self.datas.add(d)

    def endereco(self, tipo: str, nome: str) -> None:
        n, t = normalizar(nome), normalizar(tipo)
        if len(n) < 2:
            return
        grupo = next((g for g in _TIPOS_DE_LOGRADOURO if t in g), (t,) if t else ())
        tipos = grupo or tuple(x for g in _TIPOS_DE_LOGRADOURO for x in g)
        self.enderecos.add(_padrao_endereco(tipos, n))
        if len(n) >= 5:
            self.enderecos.add(_padrao_endereco((), n))


@dataclass(frozen=True)
class Pseudonimizada:
    """O que ``pseudonimizar_dbk`` devolve e o único tipo que ``gravar_saida`` aceita."""

    declaracao: DeclaracaoExtraida
    dicionario: Dicionario = field(repr=False)
    pendencias: tuple[str, ...] = ()  # motivos neutros, sem valores; bloqueiam a gravação


@lru_cache(maxsize=4096)
def _palavras(texto: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Z0-9]){re.escape(texto)}(?![A-Z0-9])")


@lru_cache(maxsize=4096)
def _padrao(fonte: str) -> re.Pattern[str]:
    return re.compile(fonte)


@lru_cache(maxsize=4096)
def _numero(digitos: str) -> re.Pattern[str]:
    """O número com até dois separadores entre os dígitos, mas nunca um valor com centavos."""
    corpo = r"[\s.\-/()]{0,2}".join(digitos)
    return re.compile(rf"(?<!\d){corpo}(?!\d)(?!\s?,\d)")


@lru_cache(maxsize=4096)
def _conta(digitos: str) -> re.Pattern[str]:
    """A conta com ou sem DV, com pontos ou espaços, mas nunca um valor com centavos."""
    corpo = r"[.\s]?".join(digitos)
    return re.compile(rf"(?<!\d)0*{corpo}(?:\s?[-/]\s?[\dX]{{1,2}})?(?!\d)(?!\s?,\d)")


@lru_cache(maxsize=256)
def _data(ddmmaaaa: str) -> re.Pattern[str]:
    dd, mm, aaaa = ddmmaaaa[:2], ddmmaaaa[2:4], ddmmaaaa[4:]
    d, m = f"0?{int(dd)}", f"0?{int(mm)}"
    sep = r"\s?[/.\-]\s?"
    mes = _MESES[int(mm) - 1]
    formas = (
        f"{d}{sep}{m}{sep}(?:{aaaa}|{aaaa[2:]})",
        ddmmaaaa,
        f"{aaaa}{sep}{m}{sep}{d}",
        f"{aaaa}{mm}{dd}",
        rf"{d}\s?(?:DE\s)?{mes}\s?(?:DE\s)?{aaaa}",
        f"{d}{sep}{mes[:3]}{sep}(?:{aaaa}|{aaaa[2:]})",
    )
    return re.compile(rf"(?<![0-9A-Z])(?:{'|'.join(formas)})(?![0-9A-Z])")


def _parece_nome(palavra: str) -> bool:
    w = palavra.upper()
    return w.isalpha() and w not in _SEM_NOME | _PARTICULAS


def _nome_antes_do_cpf(palavras: list[str]) -> tuple[int, int]:
    """O trecho [início, fim) das palavras, contadas do fim, que forma o nome.

    A partícula ("DA SILVA") só fica dentro do nome se a palavra antes dela parece nome.
    """
    fim = len(palavras)
    while fim and palavras[fim - 1].upper() in _ANTES_DO_NUMERO | _PARTICULAS:
        fim -= 1
    inicio, nucleo = fim, 0
    while inicio and fim - inicio < 10:
        w = palavras[inicio - 1].upper()
        if w in _SUFIXOS and nucleo == 0:  # "PEREIRA FILHO": o sufixo fecha o nome
            inicio -= 1
            continue
        if w in _PARTICULAS:
            if nucleo and inicio >= 2 and _parece_nome(palavras[inicio - 2]):
                inicio -= 1
                continue
            break
        if w in _SEM_NOME:
            break
        nucleo += 1
        inicio -= 1
    while inicio < fim and palavras[inicio].upper() in _PARTICULAS:
        inicio += 1
    return inicio, fim


def _nome_depois_do_cpf(palavras: list[str]) -> tuple[int, int]:
    """O trecho [início, fim) das palavras, contadas do começo, que forma o nome."""
    inicio = 0
    while inicio < len(palavras) and palavras[inicio].upper() in _PARTICULAS:
        inicio += 1
    fim, nucleo = inicio, 0
    while fim < len(palavras) and fim - inicio < 10:
        w = palavras[fim].upper()
        if w in _SUFIXOS and nucleo >= 1:
            fim += 1
            continue
        if w in _PARTICULAS:
            if nucleo and fim + 1 < len(palavras) and _parece_nome(palavras[fim + 1]):
                fim += 1
                continue
            break
        if w in _SEM_NOME:
            break
        nucleo += 1
        fim += 1
    while fim > inicio and palavras[fim - 1].upper() in _PARTICULAS:
        fim -= 1
    return inicio, fim


def _trocar_nomes_junto_de_cpf(texto: str) -> tuple[str, list[str]]:
    """O texto com ``<PESSOA>`` no lugar do nome junto de um CPF ou documento, e os nomes."""
    achados: list[str] = []

    def antes(m: re.Match[str]) -> str:
        palavras = m.group(1).split(" ")
        inicio, fim = _nome_antes_do_cpf(palavras)
        if inicio >= fim:
            return m.group(0)
        achados.append(" ".join(palavras[inicio:fim]))
        return " ".join([*palavras[:inicio], "<PESSOA>", *palavras[fim:]]) + m.group(2)

    def depois(m: re.Match[str]) -> str:
        palavras = m.group(3).split(" ")
        inicio, fim = _nome_depois_do_cpf(palavras)
        if inicio >= fim:
            return m.group(0)
        achados.append(" ".join(palavras[inicio:fim]))
        nome = " ".join([*palavras[:inicio], "<PESSOA>", *palavras[fim:]])
        return m.group(1) + m.group(2) + nome

    texto = _ANTES_DE_CPF.sub(antes, texto)
    return _DEPOIS_DE_CPF.sub(depois, texto), achados


def _mascarar(parte: str, dic: Dicionario, chave: SecretStr) -> str:
    """Fora dos tokens: números e contas do dicionário, CPF em formato largo, contatos."""
    for num in sorted(dic.numeros | dic.cpfs, key=len, reverse=True):
        parte = _numero(num).sub("<NUMERO>", parte)
    for conta in sorted(dic.contas, key=len, reverse=True):
        parte = _conta(conta).sub("<CONTA>", parte)

    def cpf(m: re.Match[str]) -> str:
        d = _so_digitos(m.group(0))
        return f"<cpf:{pseudonimizar_cpf(d, chave)}>" if cpf_valido(d) else m.group(0)

    parte = _CPF_AMPLO.sub(cpf, parte)
    parte = _CPF_COM_ZEROS.sub(
        lambda m: f"<cpf:{pseudonimizar_cpf(m[1], chave)}>" if cpf_valido(m[1]) else m[0], parte
    )
    parte = _CPF_FORMATADO.sub("<DOCUMENTO>", parte)  # o válido já virou token: DV inválido
    for email in (_VARREDURA_EMAIL, _EMAIL):
        parte = email.sub("<EMAIL>", parte)
    for cep in (_VARREDURA_CEP, _CEP):
        parte = cep.sub("<CEP>", parte)
    for telefone in (_VARREDURA_TELEFONE, _TELEFONE):
        parte = telefone.sub("<TELEFONE>", parte)
    return _CONTA.sub(lambda m: m.group(0)[: m.start(1) - m.start(0)] + "<CONTA>", parte)


def _limpar(texto: str, dic: Dicionario, chave: SecretStr) -> tuple[str, int, list[str]]:
    """O texto limpo, quantos documentos ambíguos saíram como ``<DOCUMENTO>`` e os nomes
    achados junto de um CPF ou documento. O CNPJ inequívoco sai na forma pontuada."""
    s = normalizar(texto)
    guardados: list[str] = []
    ambiguos, pos, pedacos = 0, 0, []
    for inicio, fim, ambiguo in _cnpjs(s):
        pedacos.append(s[pos:inicio])
        if ambiguo:
            pedacos.append("<DOCUMENTO>")
            ambiguos += 1
        else:
            pedacos.append(chr(_GUARDA + len(guardados)))
            guardados.append(_cnpj_pontuado(s[inicio:fim]))
        pos = fim
    s = "".join([*pedacos, s[pos:]])
    # Nomes viram rótulo ANTES do reconhecedor de CPF: o algarismo do rótulo ("BENEFICIARIO-1")
    # vem depois de letra e hífen e pode abrir um grupo de CPF, mas nunca fechá-lo.
    for nome, rotulo in sorted(dic.nomes.items(), key=lambda x: -len(x[0])):
        s = _palavras(nome).sub(rotulo, s)
    for endereco in sorted(dic.enderecos, key=len, reverse=True):
        s = _padrao(endereco).sub("<ENDERECO>", s)
    for data in dic.datas:
        s = _data(data).sub("<DATA>", s)
    s = pseudonimizar_preservando(s, chave)
    partes = _TOKEN.split(s)
    s = "".join(x if i % 2 else _mascarar(x, dic, chave) for i, x in enumerate(partes))
    s, nomes = _trocar_nomes_junto_de_cpf(s)
    for i, cnpj in enumerate(guardados):
        s = s.replace(chr(_GUARDA + i), cnpj)
    # O CNPJ restaurado pode fechar um CPF com os algarismos de antes ("123.456.789 09.123...").
    # O que o reconhecedor do #288 ainda acha aqui é ambíguo: revisão, nunca resíduo surpresa.
    return s, ambiguos + contar(s).total, nomes


def _solta(m: re.Match[str]) -> bool:
    """O trecho de ``_LIVRE`` é sequência solta (identificador): vira rótulo e é resíduo."""
    if m.group(1):
        return False
    trecho = m.group(2) or m.group(3)
    if len(_so_digitos(trecho)) < 5:
        return False
    if m.group(2):
        return not cnpj_valido(trecho)
    if _DATA_LIVRE.fullmatch(trecho):
        return False
    antes, depois = m.string[max(0, m.start() - 5) : m.start()], m.string[m.end() :]
    return not (
        _FORMA_DE_NUMERO.fullmatch(trecho)
        and (
            _VALOR_DEPOIS.match(depois)
            or _MOEDA_ANTES.search(antes)
            or _UNIDADE_DEPOIS.match(depois)
        )
    )


def mascarar_livre(texto: str, rotulo: str = "<NUMERO>") -> str:
    """Texto livre já limpo (#357): logradouro com número vira ``<ENDERECO>``; o número da
    unidade do imóvel vira ``<NUMERO>``; sequência solta vira ``rotulo`` (``<CONTA>`` nos grupos
    de conta e aplicação, ``<NUMERO>`` nos demais)."""
    texto = _LOGRADOURO_LIVRE.sub("<ENDERECO>", texto)
    texto = _UNIDADE_DO_IMOVEL.sub(
        lambda m: m.group(0)[: m.start(1) - m.start(0)] + "<NUMERO>", texto
    )
    partes, pos = [], 0
    for m in _LIVRE.finditer(texto):
        if m.start() < pos or not _solta(m):
            continue
        # A cadeia ligada por vírgula vai junto: as casas decimais (",67890123 COTAS") sem a parte
        # inteira não são valor, e "<CONTA>,67890123" ou "1234,<CONTA>" seria resto de conta.
        antes = _CADEIA_ANTES.search(texto, pos, m.start())
        depois = _CADEIA_DEPOIS.match(texto, m.end())
        partes += [texto[pos : antes.start() if antes else m.start()], rotulo]
        pos = depois.end() if depois else m.end()
    return "".join([*partes, texto[pos:]])


def contar_livre(texto: str) -> Counter[str]:
    """Os mesmos padrões de ``mascarar_livre``, contados: precisa dar zero no texto publicado."""
    t = normalizar(texto)
    return Counter(
        sequencia_solta=sum(_solta(m) for m in _LIVRE.finditer(t)),
        endereco_livre=len(_LOGRADOURO_LIVRE.findall(t)),
        unidade_do_imovel=len(_UNIDADE_DO_IMOVEL.findall(t)),
    )


def _textos_livres(texto: str) -> list[str]:
    """O texto livre nos bytes: os campos ``_CAMPOS_LIVRES`` do JSON, em qualquer nível. Os
    outros campos (valores em texto, datas, hashes) e o relatório não são texto livre."""
    try:
        dados = json.loads(texto)
    except ValueError:
        return []
    achados: list[str] = []

    def andar(valor: object, chave: str | None) -> None:
        if isinstance(valor, str) and chave in _CAMPOS_LIVRES:
            achados.append(valor)
        elif isinstance(valor, list):
            for x in valor:
                andar(x, chave)
        elif isinstance(valor, dict):
            for k, x in valor.items():
                andar(x, str(k))

    andar(dados, None)
    return achados


def limpar_texto(texto: str, dic: Dicionario, chave: SecretStr) -> str:
    """Texto livre sem nada que o dicionário ou os padrões reconheçam (ver o módulo)."""
    return _limpar(texto, dic, _exigir_chave(chave))[0]


def _guardar_cnpjs(texto: str) -> str:
    """O CNPJ inequívoco trocado pela guarda, como na limpeza (o ambíguo continua à vista)."""
    for inicio, fim, ambiguo in reversed(_cnpjs(texto)):
        if not ambiguo:
            texto = texto[:inicio] + chr(_GUARDA) + texto[fim:]
    return texto


def _faixas(texto: str, *padroes: re.Pattern[str]) -> int:
    return len({m.span() for p in padroes for m in p.finditer(texto)})


def conferir(conteudo: bytes, dic: Dicionario) -> Counter[str]:
    """O que ainda é detectável nos bytes: precisa ser zero antes de qualquer carga.

    ``cpf`` é exatamente ``varredura_cpf.contar`` (#288, todas as formas) sobre o texto inteiro,
    sem exceção: ``conferir`` e ``contar`` nunca divergem. Os padrões largos de CPF, o
    documento ambíguo, e-mail, telefone e CEP (detectores da varredura da etapa 1 e deste
    módulo) e o dicionário (números, contas, nomes, datas e endereços) só somam achados. Na
    discriminação (``_CAMPOS_LIVRES`` do JSON), a sequência solta e o logradouro com número
    também (#357).
    """
    texto = conteudo.decode("utf-8", errors="replace")
    n = normalizar(texto)
    sem = _PROTEGIDO.sub(" ", n)
    c: Counter[str] = Counter()
    c["cpf"] = contar(texto).total
    c["documento_ambiguo"] = sum(ambiguo for _, _, ambiguo in _cnpjs(n))
    c["cpf_formatado"] = len(_CPF_FORMATADO.findall(sem))
    c["cpf_com_zeros"] = sum(1 for m in _CPF_COM_ZEROS.finditer(sem) if cpf_valido(m[1]))
    c["cpf_amplo"] = sum(1 for m in _CPF_AMPLO.finditer(sem) if cpf_valido(_so_digitos(m[0])))
    c["numero_do_dossie"] = sum(len(_numero(x).findall(sem)) for x in dic.numeros | dic.cpfs)
    c["conta_do_dossie"] = sum(len(_conta(x).findall(sem)) for x in dic.contas)
    c["email"] = _faixas(sem, _VARREDURA_EMAIL, _EMAIL)
    c["cep"] = _faixas(sem, _VARREDURA_CEP, _CEP)
    c["telefone"] = _faixas(sem, _VARREDURA_TELEFONE, _TELEFONE)
    c["conta"] = _faixas(sem, _CONTA)
    c["resto_de_conta"] = len(_RESTO_DE_CONTA.findall(sem))
    c["data_de_nascimento"] = sum(len(_data(d).findall(sem)) for d in dic.datas)
    c["nome"] = sum(len(_palavras(v).findall(sem)) for v in dic.nomes)
    c["endereco"] = sum(len(_padrao(e).findall(sem)) for e in dic.enderecos)
    c["nome_junto_de_cpf"] = len(_trocar_nomes_junto_de_cpf(_guardar_cnpjs(n))[1])
    for livre in _textos_livres(texto):
        c.update(contar_livre(livre))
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
    for reg, (numero, dv) in _CONTAS.items():
        for x in (y for y in linhas if y[:2] == reg):
            dic.conta(numero.fatia(x), dv.fatia(x))
    for reg, pares in _TELEFONES.items():
        for x in (y for y in linhas if y[:2] == reg):
            for ddd, tel in pares:
                dic.numero(tel.fatia(x))
                dic.numero(ddd.fatia(x) + tel.fatia(x))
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


def pseudonimizar_dbk(
    conteudo: bytes, chave: SecretStr, dossie: str, outros: Sequence[Dicionario] = ()
) -> Pseudonimizada:
    """Lê o DBK e devolve a declaração pseudonimizada e o dicionário do dossiê.

    ``outros``: os dicionários dos outros dossiês da mesma carga. O texto livre deste dossiê é
    limpo também dos identificadores deles (a conta de um parente citada na discriminação), e o
    dicionário devolvido leva tudo, para a conferência."""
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
    livres = [x.relacao for x in d.dependentes]
    livres += [p.beneficiario for p in d.pagamentos if p.pagina not in benef]
    livres += [r.fonte for r in d.rendimentos_pj if r.pagina not in fontes]
    livres += [b.discriminacao for b in d.bens] + [x.discriminacao for x in d.dividas]
    terceiros = 0  # 1ª passada: o nome junto de um documento entra no dicionário
    for texto in livres:
        for nome in _limpar(texto, dic, chave)[2]:
            if _variantes(normalizar(nome)):
                proposto = f"TERCEIRO-{terceiros + 1}"
                terceiros += dic.nome(nome, proposto) == proposto
    for outro in outros:
        dic.incorporar(outro)
    ambiguos = 0

    def limpar(texto: str, rotulo: str = "<NUMERO>") -> str:
        nonlocal ambiguos
        limpo, n, _ = _limpar(texto, dic, chave)
        ambiguos += n
        return mascarar_livre(limpo, rotulo)

    s = copy.deepcopy(d)
    s.nome = f"TITULAR-{dossie}"
    s.cpf = pseudonimizar_cpf(d.cpf, chave)
    s.nascimento = None
    for x in s.dependentes:
        x.cpf = pseudonimizar_cpf(x.cpf, chave) if _tipo(x.cpf) == "cpf" else ""
        x.nascimento = ""
        x.relacao = limpar(x.relacao)
    for p in s.pagamentos:
        if p.pagina in benef:
            p.beneficiario = benef[p.pagina]
            tipo = _tipo(p.documento)
            p.documento = pseudonimizar_cpf(p.documento, chave) if tipo == "cpf" else ""
        else:
            p.beneficiario = limpar(p.beneficiario)
    for r in s.rendimentos_pj:
        if r.pagina in fontes:
            r.fonte, r.cnpj = fontes[r.pagina], ""
        else:
            r.fonte = limpar(r.fonte)
    for b in s.bens:
        b.discriminacao = limpar(
            b.discriminacao, "<CONTA>" if b.grupo in GRUPOS_DE_CONTA else "<NUMERO>"
        )
    for dv in s.dividas:
        dv.discriminacao = limpar(dv.discriminacao)
    pendencias = []
    if ambiguos:
        pendencias.append("documento ambíguo (CPF ou CNPJ) no texto livre")
    if any(p.pagina in benef and _tipo(p.documento) != "cpf" for p in d.pagamentos):
        pendencias.append("documento de pagamento ambíguo ou inválido")
    if any(r.pagina in fontes and not _tipo(r.cnpj) for r in d.rendimentos_pj):
        pendencias.append("documento de fonte pagadora ambíguo ou inválido")
    if pendencias:
        s.status = "revisao"
        s.divergencias += pendencias
    return Pseudonimizada(s, dic, tuple(pendencias))


def destino_fora_de_repositorio(destino: Path) -> Path:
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


def _sem_controle(valor: object) -> object:
    """Os textos sem caractere de controle, em qualquer nível (inclusive o que não foi limpo)."""
    if isinstance(valor, str):
        return re.sub(r"[\x00-\x1f\x7f]", " ", valor)
    if isinstance(valor, dict):
        return {k: _sem_controle(v) for k, v in valor.items()}
    if isinstance(valor, list | tuple):
        return [_sem_controle(v) for v in valor]
    return valor


def _json_padrao(valor: object) -> str:
    """Decimal com pelo menos 3 casas: "529982247.250", nunca 9 + 2 algarismos com cara de CPF."""
    if isinstance(valor, Decimal):
        inteiro, _, fracao = format(valor, "f").partition(".")
        return f"{inteiro}.{fracao.ljust(3, '0')}"
    return str(valor)


def serializar(resultado: Pseudonimizada) -> bytes:
    """Os bytes do JSON pseudonimizado, sem o nome: o que ``gravar_saida`` grava e o que a carga
    do ADR 0017 usa para o hash do documento. Não confere resíduo (quem grava confere)."""
    dados = dataclasses.asdict(resultado.declaracao)
    dados.pop("nome", None)
    limpos = _sem_controle(dados)
    return json.dumps(limpos, ensure_ascii=False, default=_json_padrao).encode("utf-8")


def gravar_saida(resultado: Pseudonimizada, destino: Path) -> None:
    """Grava o JSON pseudonimizado, só fora de repositório git e só sem resíduo.

    Confere os bytes antes de abrir o arquivo e, de novo, os bytes lidos do disco, antes de pôr o
    arquivo no lugar (troca atômica). Qualquer resíduo apaga o temporário e levanta
    ``ResiduoError``. Pendência de revisão (documento ambíguo) falha fechada antes de tudo,
    com ``RevisaoNecessariaError``. Falha de escrita vira ``GravacaoError`` neutra, sem o caminho.
    Valores ``Decimal`` saem como texto com pelo menos 3 casas; caractere de controle, como espaço.
    """
    if not isinstance(resultado, Pseudonimizada):
        raise TypeError("só a saída de pseudonimizar_dbk pode ser gravada")
    if resultado.pendencias:
        raise RevisaoNecessariaError(resultado.pendencias)
    alvo = destino_fora_de_repositorio(destino)
    conteudo = serializar(resultado)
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
