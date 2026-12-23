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

A contraparte (por exemplo, o locatário no informe de aluguéis) é lida só no CAMPO dela:
- do rótulo ("Locatário:") até o próximo rótulo de campo na linha;
- se o campo não traz identificador, a linha seguinte o continua, desde que não abra outro
  campo ("CNPJ ..." continua; "Administradora:" ou "Fiador:" não);
- CNPJ só conta com dígito verificador válido.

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
    """(posição, papel, qualifica_a_parte_anterior) de cada rótulo no trecho normalizado."""
    norm = normalizar(trecho)
    return sorted(
        (m.start(), p.nome, bool(_PARA_TRAS.search(norm[: m.start()])))
        for p in regra.papeis
        for m in p.rotulos.finditer(norm)
    )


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
        (m.end(), p.nome)
        for p in regra.papeis
        for m in p.rotulos.finditer(norm)
        if not _PARA_TRAS.search(norm[: m.start()])
    ]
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
            if sozinho:
                valor = ""
            ultimo = k == len(campos) - 1
            if ultimo and not any(_identificadores(valor, membros)) and i + 1 < len(linhas):
                seguinte = _campos(linhas[i + 1].texto)
                if seguinte and seguinte[0][0] is None:  # continua o campo, sem abrir outro
                    valor = f"{valor} {seguinte[0][1]}"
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
            nome = _antes(regra, linha.texto[inicio : m.start()])
            if nome is None:
                nome = _depois(regra, linha.texto[m.end() : fim])
            if nome is None and j == 0 and not normalizar(linha.texto[: m.start()]) and i > 0:
                nome = _em_aberto(regra, linhas[i - 1].texto)
            if nome is None or nome in achados:
                continue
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
