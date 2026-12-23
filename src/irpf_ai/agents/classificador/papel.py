"""Papel do titular no documento (#92): o pseudônimo dos membros do dossiê contra os rótulos.

Exemplos de papel: vendedor ou comprador, doador ou donatário, mutuante ou mutuário,
locador ou locatário. O papel restringe as seções ao subconjunto do ``SUBSIDIA`` que vale
para ele. Tudo é feito em código, sem LLM: o texto da ingestão traz o CPF como
``<cpf:HEX64>`` (o mesmo HMAC do ``id_pseudonimo``), e aqui só se compara esse token com os
pseudônimos dos membros do dossiê (titular e dependentes).

Para cada ocorrência de um membro, o rótulo do papel vem do primeiro lugar onde aparece:
1. antes do token, no trecho da linha desde o token anterior ("Outorgado comprador: <cpf>");
2. depois do token, até o próximo, mas só quando o rótulo QUALIFICA o membro ("<cpf>,
   doravante denominado MUTUÁRIO", "na qualidade de DOADOR"). Rótulo solto depois do token
   apresenta a parte seguinte ("<cpf> e MUTUÁRIO: <outro>") e não conta;
3. no fim da linha anterior, depois do último token dela, quando o token abre a linha e o
   rótulo ficou em aberto ("DOADOR:" numa linha e o nome na seguinte). Rótulo já ligado a
   outra pessoa ("DOADOR: <outro>") não passa para a linha de baixo.

Um rótulo depois de "doravante denominado" (ou "denominada", "designado", "chamado", "na
qualidade de", "na condição de") qualifica a parte de ANTES dele: só vale no passo 2.

Rótulo de TERCEIRO (fiador, avalista, procurador, representante, administradora, imobiliária,
corretor, testemunha, interveniente, anuente; #123) conta como rótulo nos três passos, mas
não dá papel: o membro com esse rótulo fica sem papel. Também são de terceiro:
- o rótulo de papel com um termo de terceiro até quatro palavras antes ("representante do
  locador", "representante legal da empresa locatária", "procurador constituído pela pessoa
  jurídica doadora");
- quem vem depois de "representado por", "neste ato representada por" ou "na pessoa de"
  (quem representa a parte não tem o papel dela);
- o membro qualificado como terceiro logo depois do token ("Locatário: T (fiador)") e o
  rótulo de terceiro que começa na linha de cima ("Representante do" e, embaixo,
  "locatário: T"). Em "Locatário: T - Fiador: X", o fiador é o X: T continua locatário.

A contraparte (por exemplo, o locatário no informe de aluguéis) é lida só no CAMPO dela:
- do rótulo ("Locatário:") até o próximo rótulo de campo na linha;
- campo que diz que a contraparte falta ("não informado") não decide nada;
- o campo termina no primeiro rótulo de terceiro, com ou sem dois-pontos ("Locatária: Empresa,
  representada por X" e "Locatário: X - Fiador: Y" só valem até o terceiro);
- identificador qualificado como terceiro logo depois ("X (fiador)", "X, brasileiro, fiador")
  não conta;
- campo cujo rótulo é de terceiro não é o da contraparte, inclusive quando o rótulo quebra de
  linha ("Representante do" numa linha e "locatário: X" na seguinte);
- se o campo não traz identificador, a linha seguinte o continua, desde que não abra outro
  campo ("CNPJ ..." continua; "Administradora:" ou "Fiador — X" não);
- CNPJ só conta com dígito verificador válido.
Sem identificação da contraparte, ficam todas as seções do papel: nunca uma só por chute.

Membros em papéis diferentes (por exemplo, uma doação entre titular e dependente) somam as
seções dos papéis. O resultado diz só o papel, a página e a linha: nunca o texto.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from irpf_ai.agents.classificador.modelos import Evidencia
from irpf_ai.agents.classificador.regras import Contraparte, RegraTipo, normalizar
from irpf_ai.core.security import cnpj_valido

TOKEN = re.compile(r"<cpf:([0-9a-f]{64})>")
# Fim de texto normalizado que liga o rótulo seguinte à parte anterior.
_PARA_TRAS = re.compile(
    r"\b(DORAVANTE|DENOMINAD[OA]S?|DESIGNAD[OA]S?|CHAMAD[OA]S?|QUALIDADE DE|CONDICAO DE)"
    r"( [A-Z]+)?\s*$"
)
_CNPJ = re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b")
# "Rótulo:" que abre um campo. Não começa dentro de palavra nem do token "<cpf:...>".
_MARCA = re.compile(r"(?<![<\w])([^\W\d_][^\W\d_ /.]*(?:[ /.]+[^\W\d_]+)*)\s*:")
# Rótulo de identificação da MESMA parte ("CNPJ:", "CPF/CNPJ:", "CNPJ/MF:", "inscrita no
# CNPJ:", "portador do CPF:"): fica dentro do campo. Qualquer outra palavra antes do CPF/CNPJ
# ("Administradora CNPJ:", "Fiador CPF:") abre o campo de outra parte.
_IDENTIFICADOR = re.compile(
    r"(?:(?:INSCRIT[OA]S?|PORTADOR(?:A|ES|AS)?) (?:NO|DO|SOB O) )?(?:CPF|CNPJ)(?: (?:CPF|CNPJ|MF))*"
)
# Rótulo de terceiro (#123). Vale no texto normalizado e no bruto (sem distinguir caixa).
_TERMOS_DE_TERCEIRO = (
    r"FIADOR(?:A|ES|AS)?|AVALISTAS?|PROCURADOR(?:A|ES|AS)?|REPRESENTANTES?|"
    r"ADMINISTRADOR(?:A|ES|AS)?|IMOBILI[AÁ]RIAS?|CORRETOR(?:A|ES|AS)?|TESTEMUNHAS?|"
    r"INTERVENIENTES?|ANUENTES?"
)
# Quem vem depois destes representa a parte de antes: é terceiro.
_REPRESENTADO_POR = r"REPRESENTAD[OA]S?(?:\s+(?:NESTE\s+ATO|LEGALMENTE))?\s+(?:POR|PEL[OA]S?)|NA\s+PESSOA\s+D[EOA]S?"
_TERCEIRO = re.compile(rf"\b(?:{_TERMOS_DE_TERCEIRO})\b", re.IGNORECASE)
_MARCA_DE_TERCEIRO = re.compile(
    rf"\b(?:{_TERMOS_DE_TERCEIRO}|{_REPRESENTADO_POR})\b", re.IGNORECASE
)
# Termo de terceiro até quatro palavras antes de um rótulo de papel ("REPRESENTANTE LEGAL DA
# EMPRESA" antes de "LOCATARIA"): o rótulo inteiro é do terceiro. Também vale para o fim da
# linha anterior, quando o rótulo quebra de linha.
_DE_TERCEIRO = re.compile(rf"\b(?:{_TERMOS_DE_TERCEIRO})\b(?: \w+){{0,4}}\s*$")
# Rótulo de terceiro INACABADO no fim da linha, que continua na linha de baixo: termina num
# conector ("REPRESENTANTE DO", "REPRESENTANTE LEGAL DA EMPRESA"). Um nome no cabeçalho
# ("IMOBILIARIA SINTETICA LTDA") não continua nada.
_TERCEIRO_INACABADO = re.compile(
    rf"\b(?:{_TERMOS_DE_TERCEIRO})\b(?: \w+){{0,3}} (?:D[AEO]S?|LEGAL|EMPRESA|PESSOA|JURIDICA)\s*$"
)
# Identificador seguido do termo de terceiro ("X (FIADOR)", "X, BRASILEIRO, FIADOR", "X, NA
# QUALIDADE DE FIADOR", "X, COMO SEU PROCURADOR").
_QUALIFICA_COMO_TERCEIRO = re.compile(
    r"^(?:\w+ )?(?:(?:NA QUALIDADE|NA CONDICAO) DE |COMO )?(?:SEUS? |SUAS? )?"
    rf"(?:{_TERMOS_DE_TERCEIRO})\b"
)
_IDENTIFICADOR_NO_VALOR = re.compile(rf"{TOKEN.pattern}|{_CNPJ.pattern}")
# Campo que diz que a contraparte não está identificada: a linha de baixo não o continua.
_AUSENTE = re.compile(r"\b(?:N[AÃ]O|SEM|NENHUM[AO]?)\b", re.IGNORECASE)
TERCEIRO = "<terceiro>"  # nome reservado: nunca é papel do regras.yaml


@dataclass(frozen=True)
class PapelAchado:
    papel: str
    secoes: tuple[int, ...]
    evidencia: Evidencia


@dataclass(frozen=True)
class _Linha:
    pagina: int
    numero: int
    texto: str


def _linhas(paginas: tuple[str, ...]) -> list[_Linha]:
    return [
        _Linha(p, n, linha)
        for p, texto in enumerate(paginas, start=1)
        for n, linha in enumerate(texto.splitlines(), start=1)
        if linha.strip()
    ]


def _rotulos(regra: RegraTipo, trecho: str) -> list[tuple[int, str, bool]]:
    """(posição, papel, qualifica_a_parte_anterior) de cada rótulo no trecho normalizado. O
    rótulo de terceiro entra com o nome ``TERCEIRO``."""
    norm = normalizar(trecho)
    achados = [
        (m.start(), TERCEIRO if _DE_TERCEIRO.search(norm[: m.start()]) else p.nome)
        for p in regra.papeis
        for m in p.rotulos.finditer(norm)
    ]
    achados += [(m.start(), TERCEIRO) for m in _MARCA_DE_TERCEIRO.finditer(norm)]
    return sorted((pos, nome, bool(_PARA_TRAS.search(norm[:pos]))) for pos, nome in set(achados))


def _antes(regra: RegraTipo, trecho: str) -> str | None:
    """O último rótulo que introduz quem vem depois (nunca o de "doravante denominado")."""
    abertos = [nome for _, nome, para_tras in _rotulos(regra, trecho) if not para_tras]
    return abertos[-1] if abertos else None


def _depois(regra: RegraTipo, trecho: str) -> str | None:
    """O primeiro rótulo que qualifica o membro ("doravante denominado X")."""
    return next((nome for _, nome, para_tras in _rotulos(regra, trecho) if para_tras), None)


def _em_aberto(regra: RegraTipo, linha_anterior: str) -> str | None:
    """Rótulo deixado em aberto na linha anterior: depois do último token dela E no fim do
    texto. "DOADOR:" está em aberto; "MUTUANTE: Empresa, CNPJ ..." já foi preenchido."""
    tokens = list(TOKEN.finditer(linha_anterior))
    norm = normalizar(linha_anterior[tokens[-1].end() :] if tokens else linha_anterior)
    abertos = [
        (m.end(), TERCEIRO if _DE_TERCEIRO.search(norm[: m.start()]) else p.nome)
        for p in regra.papeis
        for m in p.rotulos.finditer(norm)
        if not _PARA_TRAS.search(norm[: m.start()])
    ]
    abertos += [(m.end(), TERCEIRO) for m in _MARCA_DE_TERCEIRO.finditer(norm)]
    if not abertos:
        return None
    fim, nome = max(abertos)
    return nome if fim == len(norm) else None


def _campos(texto: str) -> list[tuple[str | None, str]]:
    """A linha em (rótulo normalizado, valor), cortada a cada "Rótulo:". O texto antes do
    primeiro rótulo vem com rótulo None. Rótulos de identificador ficam dentro do valor."""
    partes: list[tuple[str | None, str]] = []
    rotulo: str | None = None
    pos = 0
    for m in _MARCA.finditer(texto):
        nome = normalizar(m.group(1))
        if _IDENTIFICADOR.fullmatch(nome):
            continue
        partes.append((rotulo, texto[pos : m.start()]))
        rotulo, pos = nome, m.end()
    partes.append((rotulo, texto[pos:]))
    return [(r, v) for r, v in partes if r is not None or v.strip()]


def _identificadores(valor: str, membros: frozenset[str]) -> tuple[bool, bool]:
    """(tem pessoa física de fora do dossiê, tem CNPJ com DV válido)."""
    pf = any(t not in membros for t in TOKEN.findall(valor))
    sem_tokens = TOKEN.sub(" ", valor)
    pj = any(cnpj_valido(re.sub(r"\D", "", m)) for m in _CNPJ.findall(sem_tokens))
    return pf, pj


def _da_parte(valor: str) -> tuple[str, bool]:
    """O que do valor é da própria contraparte, e se o campo acabou ali (ausência declarada
    ou terceiro). Tira o identificador qualificado como terceiro e corta no primeiro termo de
    terceiro."""
    if _AUSENTE.search(valor):
        return "", True
    achados = list(_IDENTIFICADOR_NO_VALOR.finditer(valor))
    limpo = valor
    for j, m in enumerate(achados):
        fim = achados[j + 1].start() if j + 1 < len(achados) else len(valor)
        if _qualificado_como_terceiro(valor[m.end() : fim]):
            limpo = limpo[: m.start()] + " " * (m.end() - m.start()) + limpo[m.end() :]
    corte = _MARCA_DE_TERCEIRO.search(limpo)
    return (limpo, False) if corte is None else (limpo[: corte.start()], True)


def _qualificado_como_terceiro(depois: str) -> bool:
    """O texto logo depois de um identificador o qualifica como terceiro ("X (fiador)", "X,
    brasileiro, fiador"). Só até o próximo "Rótulo:": em "X - Fiador: Y", o fiador é o Y."""
    marca = _MARCA.search(depois)
    trecho = depois[: marca.start()] if marca else depois
    return bool(_QUALIFICA_COMO_TERCEIRO.match(normalizar(trecho)))


def _terceiro_em_aberto(linha_anterior: str) -> str | None:
    """O fim da linha anterior, quando ele é um rótulo de terceiro que continua na linha de
    baixo ("Representante legal da" e, embaixo, "empresa locatária: X"); senão None."""
    tokens = list(TOKEN.finditer(linha_anterior))
    resto = linha_anterior[tokens[-1].end() :] if tokens else linha_anterior
    resto = resto.rsplit(":", 1)[-1]
    return resto if _TERCEIRO_INACABADO.search(normalizar(resto)) else None


def _contraparte(c: Contraparte, linhas: list[_Linha], membros: frozenset[str]) -> set[int]:
    """Seções que a outra parte decide, lidas só no campo dela: pf se ela tem pseudônimo de
    CPF de fora do dossiê, pj se tem CNPJ válido."""
    secoes: set[int] = set()
    for i, linha in enumerate(linhas):
        campos = _campos(linha.texto)
        for k, (rotulo, valor) in enumerate(campos):
            sozinho = rotulo is None and c.rotulos.fullmatch(normalizar(valor)) is not None
            if not sozinho and (rotulo is None or not c.rotulos.search(rotulo)):
                continue
            if rotulo is not None and _MARCA_DE_TERCEIRO.search(rotulo):
                continue  # "Representante do locatário:" é campo do terceiro
            if k == 0 and i > 0 and _terceiro_em_aberto(linhas[i - 1].texto) is not None:
                continue  # o rótulo de terceiro começou na linha de cima
            if sozinho:
                valor = ""
            valor, acabou = _da_parte(valor)
            continua = (
                k == len(campos) - 1
                and not acabou
                and not any(_identificadores(valor, membros))
                and i + 1 < len(linhas)
            )
            if continua:
                seguinte = _campos(linhas[i + 1].texto)
                if seguinte and seguinte[0][0] is None:  # continua o campo, sem abrir outro
                    valor = f"{valor} {_da_parte(seguinte[0][1])[0]}"
            pf, pj = _identificadores(valor, membros)
            if pf:
                secoes.update(c.pf)
            if pj:
                secoes.update(c.pj)
    return secoes


def detectar(
    paginas: tuple[str, ...], membros: frozenset[str], regra: RegraTipo
) -> list[PapelAchado]:
    """Papéis dos membros do dossiê no documento, na ordem em que aparecem (sem repetir)."""
    if not membros or not regra.papeis:
        return []
    por_nome = {p.nome: p for p in regra.papeis}
    linhas = _linhas(paginas)
    achados: dict[str, PapelAchado] = {}
    for i, linha in enumerate(linhas):
        tokens = list(TOKEN.finditer(linha.texto))
        for j, m in enumerate(tokens):
            if m.group(1) not in membros:
                continue
            inicio = tokens[j - 1].end() if j > 0 else 0
            fim = tokens[j + 1].start() if j + 1 < len(tokens) else len(linha.texto)
            if _qualificado_como_terceiro(linha.texto[m.end() : fim]):
                continue  # "Locatário: T (fiador)": o membro é o terceiro
            antes = linha.texto[inicio : m.start()]
            if j == 0 and i > 0:
                # o rótulo de terceiro que começa na linha de cima vale inteiro
                aberto = _terceiro_em_aberto(linhas[i - 1].texto)
                if aberto is not None:
                    antes = f"{aberto} {antes}"
            nome = _antes(regra, antes)
            if nome is None:
                nome = _depois(regra, linha.texto[m.end() : fim])
            if nome is None and j == 0 and not normalizar(linha.texto[: m.start()]) and i > 0:
                anterior = linhas[i - 1].texto
                # rótulo em três linhas: "Representante do" / "locatário:" / "T"
                aberto = _terceiro_em_aberto(linhas[i - 2].texto) if i > 1 else None
                if aberto is not None and TOKEN.search(anterior) is None:
                    anterior = f"{aberto} {anterior}"
                nome = _em_aberto(regra, anterior)
            if nome is None or nome == TERCEIRO or nome in achados:
                continue  # sem rótulo, rótulo de terceiro ou papel já achado
            papel = por_nome[nome]
            secoes = set(papel.secoes)
            if papel.contraparte is not None:
                # A contraparte decide só as suas seções; as outras do papel ficam.
                decididas = _contraparte(papel.contraparte, linhas, membros)
                if decididas:
                    c = papel.contraparte
                    secoes = (secoes - set(c.pf) - set(c.pj)) | decididas
            evidencia = Evidencia(linha.pagina, linha.numero, f"{regra.codigo}/papel-{nome}")
            achados[nome] = PapelAchado(nome, tuple(sorted(secoes)), evidencia)
    return list(achados.values())
