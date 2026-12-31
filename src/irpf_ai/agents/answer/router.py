"""Roteador por regras (ADR 0002, seção 4, etapa 1): código, ~1 ms, sem LLM.

Decide a ferramenta e extrai os parâmetros quando a pergunta tem os gatilhos certos; pedidos
fora do escopo (calcular imposto, preencher ou transmitir a declaração) viram abstenção. A dúvida
sobre a regra ("como calculo o ganho de capital?") não é um pedido desses. Se nenhuma regra decide,
devolve `None` e quem chama recorre à rota vetorial. A ordem das regras importa: as mais específicas
(dossiê, código de verificação, critério) vêm antes das amplas.
"""

import re
import unicodedata
from dataclasses import dataclass, field

from irpf_ai.agents.answer.routes.tools import normalizar


@dataclass(frozen=True, slots=True)
class Decisao:
    regra: str  # id da regra que decidiu (vai para a trilha)
    ferramenta: str | None = None
    params: dict[str, object] = field(default_factory=dict)
    fora_de_escopo: bool = False
    # Mais de um dossiê (#353): o agente chama a ferramenta uma vez por dossiê, com `dossie`.
    por_dossie: tuple[str, ...] = ()
    # Abstenção com motivo decidida pela regra (#353: recorte da declaração que não dá para atender).
    motivo: str | None = None


# Fora de escopo é pedir a CONTA ou a AÇÃO, e só isso é recusado aqui. "Quem é obrigado a entregar a
# declaração?" e "como calculo o ganho de capital?" são dúvidas de regra: seguem para a busca, que cita
# o texto da fonte ou se abstém (#324). O pedido que escapar daqui também acaba nela.
_ORDEM = r"(?:calculem?|facam? o calculo|preencham?|transmitam?|entreguem? a declaracao)"
_ABRE = r"^(?:(?:ola|oi|bom dia|boa tarde|boa noite|tudo bem|por favor|agora) )*"
_FAZER = r"(?:calcular|preencher|transmitir|entregar a declaracao)"
# O que faz de "pode transmitir a declaração" um pedido, e não a dúvida "pode transmitir a declaração sem
# certificado digital?": o que é de quem pede, "para mim", um dossiê, ou nada depois.
_PESSOAL = (
    r"(?: (?:o |a )?(?:meu|minha|nosso|nossa)\b| .*\b(?:(?:para|pra|por) (?:mim|a gente)|pra gente|ct \d+)\b"
    r"|(?: o imposto| a declaracao)?$)"
)
_FORA = re.compile(
    r"\bquanto (?:vou|vai|devo|deve) pagar\b|\brestituicao de quanto\b"
    # "Qual o valor do imposto do CT-001?", e não "qual o valor do imposto sobre a doação?".
    r"|\bqual (?:\w+ ){0,3}valor d[oa] (?:imposto|restituicao)"
    r"(?: devid[oa]| a (?:pagar|receber|restituir))?(?:$| d[aeo] (?:sint )?ct\b)"
    rf"|{_ABRE}(?:{_ORDEM}|calcula(?! se\b)|preenche|transmite|entrega a declaracao)\b"
    rf"|\b(?:e|me|favor|(?:quero|queria|preciso|gostaria) que(?: voce| vc)?) {_ORDEM}\b"
    # "Você pode calcular?", e não "o procurador pode transmitir a declaração?".
    rf"|\b(?:voces?|vcs?) (?:podem?|poderiam?|conseguem?|sabem?)(?: me)? {_FAZER}\b"
    rf"|{_ABRE}(?:podem?|poderiam?|conseguem?|da para|tem como)(?: me {_FAZER}\b| {_FAZER}{_PESSOAL}"
    r"| fazer o calculo d[oa] (?:(?:meu|minha|nosso|nossa)\b|imposto$))"
    rf"|{_ABRE}(?:(?:quero|queria|preciso|gostaria de) )?calcular (?:o )?(?:meu|nosso) imposto\b"
)
# "CT-001", "ct 1" ou "SINT-CT-001" (sintéticos de development); a ferramenta tenta o id
# exato e, se não existir, o "SINT-" correspondente. Os reais pseudonimizados são CT-101 em
# diante (#344).
_DOSSIE = re.compile(r"\b(SINT[\s-]?)?CT[\s-]?(\d{1,4})\b", re.IGNORECASE)
_PENDENCIA = re.compile(r"\b(falt\w*|pendenc\w*|sem documento\w*|incomplet\w*|ausent\w*)\b")
# Verificações de UM dossiê (#344): vão à ferramenta do dossiê, que avisa quando os documentos
# dele ainda não foram carregados; o catálogo geral de verificações não responde sobre o dossiê.
# "confira", e não "confirme".
_VERIFICA_DOSSIE = re.compile(
    r"\b(verifi\w*|(?:in)?consisten\w*|apontament\w*|diverg\w*|confer\w*|confir[ao]m?)\b"
)
# "completude" (e não "completo") e "pendente(s)", depois do código e das verificações:
# "verificações de completude do CT-001" e "apontamentos pendentes do CT-001" são pedidos de
# verificações, e "a V04 de completude", a base da V04.
_COMPLETUDE = re.compile(r"\b(completude|pendentes?)\b")
_VERIFICACAO = re.compile(r"\bv ?(\d{1,2})\b")
_COMPLEXIDADE = re.compile(r"\b(complex\w*|ranking)\b")
# O ranking só ordena do mais para o menos complexo: pedido do inverso fica sem regra (abstém
# até o roteador LLM, em vez de responder com os maiores).
_MENOS_COMPLEXO = re.compile(
    r"\b(menos complex\w*|menor(?:es)? complexidade|mais simples|menos complicad\w*)\b"
)
_SUPERLATIVO = re.compile(r"\b(mais|maior(?:es)?)\b")
# Ranking implícito só ordena DOSSIÊS: o sujeito precisa ser quem/contribuinte/dossiê, e
# limiar ("mais de 10", "acima de", "pelo menos") é filtro, não ranking.
_SUJEITO = re.compile(
    r"\b(quem|dossies?|contribuintes?|clientes?|declarantes?|titulares?|familias?)\b"
)
_LIMIAR = re.compile(
    r"\b(?:mais|menos|maior(?:es)?|menor(?:es)?) (?:de|do que|que)\b"
    r"|\b(?:acima|abaixo|alem) de\b|\bpelo menos\b|\bno (?:minimo|maximo)\b"
)
# Agregados entre dossiês (#364, decisão do Cesar): por padrão, só os dossiês reais. Os sintéticos
# (SINT), de demonstração, entram quando a pergunta os pede: sozinhos, ou ao lado dos reais. A
# negação vem antes ("sem incluir os sintéticos" é o padrão; "não inclua os reais", só os
# sintéticos), e os dois grupos coordenados ("de reais e sintéticos") antes do "reais" de moeda.
_SINTETICOS = r"(?:sint|sinteticos?|sinteticas?|ficticios?|demonstrac(?:ao|oes)|demo)"
_NEGA = (
    r"(?:sem|exceto|menos|tirando|fora|exclu(?:i|ir|indo|a|am|em|ido|idos|ida|idas)"
    r"|(?:sem|nao|nem) (?:inclu|conta|considera)\w*"
    r"|deixando de fora|deixe de fora)"
)
_ARTIGO = r"(?: (?:os|as|o|a|dos|das|de))?(?: (?:dossies?|contribuintes?|clientes?))?(?: de)?"
_GRUPO = rf"(?:{_SINTETICOS}|reais)"
_PEDE_SINTETICOS = re.compile(rf"\b{_SINTETICOS}\b")
_DEPOIS = r" (?:exclu(?:idos|idas)|de fora)\b"  # "com os sintéticos excluídos", "de fora"
_SEM_SINTETICOS = re.compile(rf"\b{_NEGA}{_ARTIGO} {_SINTETICOS}\b|\b{_SINTETICOS}{_DEPOIS}")
_SO_SINTETICOS = re.compile(
    rf"\b(?:so|apenas|somente|exclusivamente){_ARTIGO} {_SINTETICOS}\b|\b{_NEGA}{_ARTIGO} reais\b"
    rf"|\breais{_DEPOIS}"
)
_DOIS_GRUPOS = (
    rf"\b{_GRUPO} (?:e|ou|quanto|como|mais|com)(?: (?:os|as|dos|das))?(?: dossies)? {_GRUPO}\b"
)
_COM_OS_REAIS = re.compile(
    rf"{_DOIS_GRUPOS}|\b(?:inclu(?:indo|ir|a|am|i|sive)|tambem|junto|alem)\b"
    r"|\b(?<!em )(?<!de )(?<!mil )reais\b"
)
# A amostra dentro da lista: "quantos dossiês SINT", "liste os dossiês sem os sintéticos".
_AMOSTRA_NA_LISTA = (
    rf"(?:(?:{_NEGA}|incluindo|inclusive|inclua|incluir|tambem|so|apenas|somente|exclusivamente"
    r"|entre|com|de)"
    rf"(?: (?:os|as|dos|das))?(?: dossies)? )?{_GRUPO}"
    rf"(?: (?:e|ou) (?:os |as )?(?:dossies )?{_GRUPO})?"
)
# A lista dos dossiês (#333): o pedido inteiro é "quais/liste os dossiês" e, no máximo, onde estão
# e qual amostra. Com condição ("quais contribuintes têm imóvel?") ou superlativo, não casa: é outra
# pergunta.
_LISTA_DOSSIES = re.compile(
    r"^(?:quais|que|liste|listar|lista|mostre|mostrar|quantos|quantas)"
    r"(?: (?:sao|os|as|so|apenas|somente|exclusivamente))*"
    r" (?:dossies?|contribuintes?|clientes?|declarantes?)"
    r"(?: (?:que|estao|sao|ha|existem|existe|temos|tem|carregados?|disponiveis|cadastrados?"
    rf"|em analise|no grafo|no sistema|{_AMOSTRA_NA_LISTA}))*$"
)
# A declaração entregue de um dossiê (#353): só o quadro inteiro, com no máximo um código (dois
# algarismos) e um recorte de exterior ou Brasil, os mesmos para todos os dossiês da pergunta. A
# pergunta inteira precisa caber nisso (palavras do quadro e neutras): subtipo ("veículos",
# "isentos", "médicas"), dois quadros ou filtros diferentes viram abstenção com motivo, e não o
# quadro inteiro no lugar do recorte.
_QUADROS = {
    "bens": frozenset({"bens", "bem", "direitos", "patrimonio", "patrimonial", "ativos", "ativo"}),
    "dividas": frozenset({"dividas", "divida", "onus", "passivos", "passivo"}),
    "rendimentos": frozenset({"rendimentos", "rendimento", "tributaveis", "tributavel"}),
    # O valor pago, não o dedutível: "dedução" e "dedutível" pedem outra medida e se abstêm.
    "pagamentos": frozenset({"pagamentos", "pagamento", "despesas", "despesa", "gastos"}),
    "dependentes": frozenset({"dependentes", "dependente"}),
}  # fmt: skip
# Só os rendimentos são todos de pessoa jurídica: lá "pessoa jurídica" e "fonte pagadora" não recortam.
_DO_QUADRO = {"rendimentos": frozenset({"pessoa", "juridica", "pj", "fonte", "fontes", "pagadora",
                                        "pagadoras", "recebeu", "recebidos", "recebidas"})}  # fmt: skip
_NEUTRAS = frozenset(
    [
        "quais",
        "qual",
        "quanto",
        "quantos",
        "quantas",
        "que",
        "quem",
        "o",
        "a",
        "os",
        "as",
        "do",
        "da",
        "dos",
        "das",
        "de",
        "no",
        "na",
        "nos",
        "nas",
        "ao",
        "aos",
        "e",
        "em",
        "tem",
        "teve",
        "tinha",
        "possui",
        "declarou",
        "declarados",
        "declaradas",
        "declarado",
        "declarada",
        "declara",
        "entregue",
        "declaracao",
        "dossie",
        "dossies",
        "contribuinte",
        "contribuintes",
        "cliente",
        "titular",
        "liste",
        "listar",
        "lista",
        "mostre",
        "mostrar",
        "me",
        "total",
        "totais",
        "valor",
        "valores",
        "soma",
        "sao",
        "foram",
        "ha",
        "existem",
        "todos",
        "todas",
        "seu",
        "seus",
        "sua",
        "suas",
        "pelo",
        "pela",
        "para",
        "por",
        "com",
        "pagou",
        "fez",
        "mais",
        "menos",
        "maior",
        "menor",
        "compare",
        "comparar",
        "comparacao",
        "entre",
        "ou",
        "versus",
        "vs",
        "x",
        "ano",
        "calendario",
        "exercicio",
        "dirpf",
        "reais",
    ]
)
_SUBTIPOS = re.compile(
    r"\b(veicul\w*|carros?|imove\w*|aplicac\w*|contas?|quotas?|acoes|participac\w*|cripto\w*"
    r"|salari\w*|isent\w*|exclusiv\w*|alugue\w*|dividend\w*|juros|medic\w*|saude|educac\w*"
    r"|escola\w*|instrucao|pensao|previdenc\w*|doac\w*|financiament\w*|emprestim\w*|dedu\w*)\b"
)
_CT_NORMAL = re.compile(r"\b(?:sint )?ct ?\d{1,4}\b")
# "Pagou" (#360, modo conservador): com o ano já lido, o papel do dossiê decide o quadro. Só vale na
# mesma oração: quem recebe a renda ("quem pagou rendimentos ao CT-101", "à titular do CT-101") ou
# quem paga a despesa ("o CT-101 pagou", "a titular do CT-101 pagou"). Qualquer outra forma se abstém.
# Lido na pergunta com a pontuação (sem acento, minúscula), porque a vírgula fecha a oração.
_ORACAO = r"[^,;.?!:()]"
_CORTA_A_ORACAO = re.compile("[\u2010-\u2015\u2022\u2190-\u21ff]")  # travessão, marcador, seta
_CT_COM_PONTUACAO = re.compile(r"\b(?:sint[ -]?)?ct[ -]?\d{1,4}\b")
_RECEBE_DE_QUEM_PAGOU = re.compile(rf"\bpagou\b{_ORACAO}* (?:ao|a)(?: titular d[oa])? $")
_SUJEITO_DE_PAGOU = re.compile(
    rf"^(?: (?!{_CT_COM_PONTUACAO.pattern})[^\s,;.?!:()]+){{0,2}} pagou\b"
)
_PAPEL_DE_PAGOU = {"rendimentos": "recebe", "pagamentos": "paga"}
_CODIGOS = re.compile(r"\bcodigos? (\d+)\b")
_ONDE = re.compile(r"\b(?:exterior|brasil|nacionais?)\b")
_ANO_SOLTO = re.compile(r"^(?:19|20)\d\d$")
# Entre os dossiês de uma comparação com filtro, só conectivos: "de código 11 do CT-101 e do
# CT-102" filtra os dois; "todos os bens do CT-102 com os de código 11 do CT-101", não.
_ENTRE_DOSSIES = frozenset(
    [
        "e",
        "do",
        "da",
        "dos",
        "das",
        "de",
        "o",
        "a",
        "os",
        "as",
        "com",
        "ou",
        "versus",
        "vs",
        "x",
        "ao",
        "aos",
        "no",
        "na",
    ]
)
RECORTE_SEM_SUPORTE = (
    "a declaração entregue só responde por quadro inteiro (bens e direitos, dívidas, rendimentos "
    "tributáveis de pessoa jurídica, pagamentos pelo valor pago, não pelo dedutível, ou "
    "dependentes), com no máximo um código de dois algarismos e um recorte de exterior ou Brasil, "
    "os mesmos para todos os dossiês da pergunta"
)
_DOCUMENTO = re.compile(r"\b(documento\w*|comprovante\w*|checklist)\b")
_EXIGENCIA = re.compile(
    r"\b(exig\w*|necessari\w*|precis\w*|ped\w*|pedid\w*|checklist|aceit\w*|requer\w*)\b"
)
_TIPOS = re.compile(
    r"\b(tipos? de (?:ativo|item|itens|bem|bens|passivo)\w*|quais (?:ativos|bens|passivos)"
    r"(?: \w+)? existem)\b"
)
_TERMO = re.compile(
    r"\b(?:para|de|do|da|dos|das|sobre)\s+(?:(?:o|a|os|as|um|uma)\s+)?([^?.!]+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_NUMEROS = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5,
            "seis": 6, "sete": 7, "oito": 8, "nove": 9, "dez": 10}  # fmt: skip
# "o mais complexo", "qual o dossiê mais complexo": um só (sem isto, o padrão é top 5).
_SINGULAR = re.compile(r"\b(?:o|a)\s+(?:(?:dossie|contribuinte|cliente)\s+)?mais\b")
_TOP = re.compile(r"\b(?:top|os|as)\s+(\d{1,2}|" + "|".join(_NUMEROS) + r")\b")

# Palavra-chave (sem acento) -> id do critério em checks/complexidade.yaml. Mais específicas
# primeiro: "ativos e passivos" antes de "ativos".
_CRITERIOS = (
    (r"ativos? e passivos?", "n_ativos_passivos"),
    (r"famil\w*|parente\w*", "operacoes_familiares"),
    (r"exterior", "n_itens_exterior"),
    (r"jurisdi\w*|paises|pais\b", "jurisdicoes"),
    (r"volume|patrimoni\w*", "volume_patrimonial"),
    (r"naturez\w*|fatos? fisca\w*", "naturezas_fatos"),
    (r"diversidade|tipos", "diversidade_tipos"),
    (r"passivos?|dividas?", "n_passivos"),
    (r"ativos?", "n_ativos"),
)


def cita_contribuinte(pergunta: str) -> bool:
    """Pergunta sobre UM contribuinte (dossiê ou CPF já trocado): os textos de orientação não a
    respondem."""
    return _DOSSIE.search(pergunta) is not None or "<cpf:" in pergunta


def dossies_citados(texto: str) -> list[str]:
    """Os dossiês do texto, na ordem, com o número no formato do id ("ct 1" é CT-001)."""
    return [
        f"{'SINT-' if m.group(1) else ''}CT-{int(m.group(2)):03d}" for m in _DOSSIE.finditer(texto)
    ]


def rotear(pergunta: str) -> Decisao | None:
    """Decide por regras ou devolve None (aí o roteador LLM decide)."""
    texto = normalizar(pergunta)
    if not texto:
        return None
    if _FORA.search(texto):
        return Decisao(regra="fora_de_escopo", fora_de_escopo=True)

    if (dossies := dossies_citados(pergunta)) and _PENDENCIA.search(texto):
        return Decisao("itens_sem_documento", "itens_sem_documento", {"dossie": dossies[0]})

    if verificacao := _VERIFICACAO.search(texto):
        # O ano-calendário vem depois, de `ano.py`: a pergunta pode dizer o exercício, ou nada.
        params: dict[str, object] = {"codigo": f"V{int(verificacao.group(1)):02d}"}
        return Decisao("base_da_verificacao", "base_da_verificacao", params)

    if dossies and _VERIFICA_DOSSIE.search(texto):
        params = {"dossie": dossies[0], "pedido": "verificacoes"}
        return Decisao("verificacoes_do_dossie", "itens_sem_documento", params)

    if dossies and _COMPLETUDE.search(texto):
        return Decisao("completude_do_dossie", "itens_sem_documento", {"dossie": dossies[0]})

    if _LISTA_DOSSIES.search(texto):
        return Decisao("listar_dossies", "listar_dossies", _amostra(texto))

    if _MENOS_COMPLEXO.search(texto):
        return None
    if _COMPLEXIDADE.search(texto):
        criterio = next((c for padrao, c in _CRITERIOS if re.search(rf"\b{padrao}", texto)),
                        "score")  # fmt: skip
        params = {"criterio": criterio, **_amostra(texto)}
        if top := _TOP.search(texto):
            bruto = top.group(1)
            params["n"] = int(bruto) if bruto.isdigit() else _NUMEROS[bruto]
        elif _SINGULAR.search(texto):
            params["n"] = 1
        return Decisao("ranking_complexidade", "ranking_complexidade", params)

    if (doc := _DOCUMENTO.search(texto)) and _EXIGENCIA.search(texto):
        params = {}
        # O termo vem do texto original (com acento, para a resposta), depois de "documento".
        if termo := _termo_depois(pergunta, doc.group(1)):
            params["tipo_item"] = termo
        return Decisao("documentos_exigidos", "documentos_exigidos", params)

    if dossies and (declaracao := _declaracao(texto, tuple(dict.fromkeys(dossies)), pergunta)):
        return declaracao

    if _TIPOS.search(texto):
        ativo = re.search(r"\b(ativo|ativos|bem|bens)\b", texto) is not None
        passivo = re.search(r"\b(passivos?|dividas?)\b", texto) is not None
        natureza = (
            "ativo" if ativo and not passivo else "passivo" if passivo and not ativo else None
        )
        params = {} if natureza is None else {"natureza": natureza}
        return Decisao("tipos_de_ativo", "tipos_de_ativo_e_contribuintes", params | _amostra(texto))

    if re.search(r"\bverificac\w*\b", texto):
        tipo = ("completude" if "completude" in texto
                else "consistencia" if "consistencia" in texto else None)  # fmt: skip
        return Decisao("verificacoes", "verificacoes", {} if tipo is None else {"tipo": tipo})

    if re.search(r"\bsec(?:ao|oes)\b", texto):
        return Decisao("secoes", "secoes_da_declaracao")

    # Ranking implícito, por último para não roubar as regras acima: "quem tem mais operações
    # entre familiares?", "quais dossiês têm mais itens no exterior?", "maior volume
    # patrimonial". Exige superlativo, sujeito contribuinte/dossiê, critério conhecido e nada
    # de limiar.
    if _SUPERLATIVO.search(texto) and _SUJEITO.search(texto) and not _LIMIAR.search(texto):
        implicito = next((c for padrao, c in _CRITERIOS if re.search(rf"\b{padrao}", texto)), None)
        if implicito is not None:
            params = {"criterio": implicito, **_amostra(texto)}
            if top := _TOP.search(texto):
                bruto = top.group(1)
                params["n"] = int(bruto) if bruto.isdigit() else _NUMEROS[bruto]
            return Decisao("ranking_implicito", "ranking_complexidade", params)
    return None


def _amostra(texto: str) -> dict[str, object]:
    """Os dossiês de um agregado: vazio é o padrão, só os reais (a ferramenta já o assume)."""
    if _SO_SINTETICOS.search(texto):  # "só os sintéticos", "não inclua os reais"
        return {"amostra": "sinteticos"}
    if not _PEDE_SINTETICOS.search(texto) or _SEM_SINTETICOS.search(texto):
        return {}
    return {"amostra": "todos" if _COM_OS_REAIS.search(texto) else "sinteticos"}


def _declaracao(texto: str, dossies: tuple[str, ...], pergunta: str = "") -> Decisao | None:
    """O quadro da declaração entregue e os filtros, ou a abstenção com motivo (#353). None: a
    pergunta não fala de quadro nenhum."""
    resto = _CT_NORMAL.sub(" ", texto)
    codigos = set(_CODIGOS.findall(resto))
    resto = _CODIGOS.sub(" ", resto)
    onde = {m.group(0).removesuffix("s") for m in _ONDE.finditer(resto)}
    palavras = _ONDE.sub(" ", resto).split()
    quadros = [q for q, termos in _QUADROS.items() if termos & set(palavras)]
    if not quadros and not _SUBTIPOS.search(texto):
        return None
    recusa = Decisao("recorte_da_declaracao", motivo=RECORTE_SEM_SUPORTE)
    if len(quadros) != 1 or _SUBTIPOS.search(texto):
        return recusa
    quadro = quadros[0]
    aceitas = _NEUTRAS | _QUADROS[quadro] | _DO_QUADRO.get(quadro, frozenset())
    if any(p not in aceitas and not _ANO_SOLTO.match(p) for p in palavras):
        return recusa
    if "pagou" in palavras and quadro in _PAPEL_DE_PAGOU:
        sem_traco = _CORTA_A_ORACAO.sub(" , ", unicodedata.normalize("NFC", pergunta))
        bruto = " ".join(
            unicodedata.normalize("NFKD", sem_traco)
            .encode("ascii", "ignore")
            .decode()
            .lower()
            .split()
        )
        cts = list(_CT_COM_PONTUACAO.finditer(bruto))
        if not cts or any(_papel_com_pagou(bruto, m) != _PAPEL_DE_PAGOU[quadro] for m in cts):
            return recusa
    if len(dossies) > 1 and (codigos or onde) and not _filtro_comum(texto):
        return recusa
    params: dict[str, object] = {"quadro": quadro}
    if codigos:
        if len(codigos) > 1 or quadro not in ("bens", "dividas", "pagamentos"):
            return recusa
        if len(codigo := codigos.pop()) > 2:
            return recusa
        params["codigo"] = f"{int(codigo):02d}"
    if onde:
        if (len(onde) > 1 and not onde <= {"brasil", "nacional"}) or quadro not in (
            "bens",
            "dividas",
        ):
            return recusa
        params["exterior"] = "exterior" in onde
    if len(dossies) == 1:
        return Decisao(
            "declaracao_entregue", "declaracao_entregue", {"dossie": dossies[0], **params}
        )
    return Decisao("comparar_declaracoes", "declaracao_entregue", params, por_dossie=dossies)


def _papel_com_pagou(texto: str, m: re.Match[str]) -> str | None:
    """O dossiê recebe ("pagou ... ao CT") ou paga ("o CT pagou")? None, se a oração não diz."""
    if _RECEBE_DE_QUEM_PAGOU.search(texto[: m.start()]):
        return "recebe"
    if _SUJEITO_DE_PAGOU.match(texto[m.end() :]):
        return "paga"
    return None


def _filtro_comum(texto: str) -> bool:
    """Os dossiês aparecem juntos, só com conectivos entre eles: o filtro vale para todos."""
    cts = list(_CT_NORMAL.finditer(texto))
    entre = _CT_NORMAL.sub(" ", texto[cts[0].end() : cts[-1].start()]).split()
    return all(p in _ENTRE_DOSSIES for p in entre)


def _termo_depois(pergunta: str, gatilho: str) -> str | None:
    """Termo depois da primeira preposição que segue o gatilho ("documentos ... para X")."""
    palavras = pergunta.split()
    indice = next((i for i, p in enumerate(palavras) if normalizar(p).startswith(gatilho)), None)
    if indice is None:
        return None
    match = _TERMO.search(" ".join(palavras[indice + 1 :]))
    if match is None:
        return None
    # "exigidos para declarar imóvel" -> "imóvel": verbos comuns antes do termo saem.
    termo = re.sub(r"^(?:declarar|comprovar|informar)\s+", "", match.group(1).strip(), flags=re.I)
    return termo or None
