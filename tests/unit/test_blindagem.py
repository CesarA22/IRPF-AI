"""Retrato público por BLOCO visível (#193), com as fixtures comuns ao web (#186).

As fixtures (`data/seed/privacidade/retrato_publico_casos.json`, do Vitral) definem a regra de
números e de pseudônimo. Aqui a saída em markdown é RENDERIZADA em HTML e conferida como a pessoa
a vê: o texto visível e todos os atributos. `esconde` não pode aparecer (nem no markdown que
sai na API), comparado na forma junta (NFKC, minúsculas, só [0-9a-z:]); `mostra` tem de estar no
texto visível. A máscara completa do retrato (com contato e nome) é conferida à parte.
"""

from __future__ import annotations

import html
import json
import re
import unicodedata
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote, unquote_plus

import pytest
from markdown_it import MarkdownIt

from irpf_ai.api import blindagem
from irpf_ai.api.blindagem import (
    OMITIDO,
    Faixa,
    blindar_simples,
    com_itens_conferidos,
    escapar,
    faixas_numeros,
    mascarar_numeros,
    por_bloco,
)
from irpf_ai.api.publico import retrato_vigente, snapshot_publico

FIXTURES = json.loads(
    Path("data/seed/privacidade/retrato_publico_casos.json").read_text(encoding="utf-8")
)
CASOS = FIXTURES["casos"]
# O grupo "nome" sai pelo eco das perguntas da conversa (#272): os testes só da regra de números
# o pulam, e `test_caso_com_perguntas_pelo_retrato_com_elas` o confere.
_SO_PELO_ECO = "o nome sai pelo eco das perguntas: conferido pelo retrato com elas"
_DO_WEB = Path("web/src/test/retrato-publico.casos.json")


def test_fixtures_da_api_iguais_as_do_web() -> None:
    """As fixtures comuns do web (dev) são a verdade (decisão do Maestro no #210): a cópia da
    API é idêntica, byte a byte."""
    assert Path("data/seed/privacidade/retrato_publico_casos.json").read_bytes() == (
        _DO_WEB.read_bytes()
    )
    assert len(CASOS) == 231


_HTML = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
_ROTULOS = ("[CPF]", "[CNPJ]", "[número]")
AGORA = datetime(2026, 12, 22, 13, 0, tzinfo=UTC)


def _junto(texto: str) -> str:
    return re.sub(r"[^0-9a-z:]", "", unicodedata.normalize("NFKC", texto).lower())


def _reduzido(texto: str) -> str:
    """O critério das fixtures: NFKC e só [0-9A-Za-z:], diferenciando maiúsculas."""
    return re.sub(r"[^0-9A-Za-z:]", "", unicodedata.normalize("NFKC", texto))


# Casos em que o `blocos` das fixtures depende do GFM do web (nota de rodapé e caixa de tarefa,
# que a página escreve como "feito"); neles a API confere só `esconde` e `mostra`.
_BLOCOS_SO_DO_WEB = frozenset({"cpf_no_rotulo_de_nota", "cpf_em_lista_numerada_de_tarefas"})
_ELEMENTOS_DE_BLOCO = frozenset({"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "td", "th", "pre"})


class _Blocos(HTMLParser):
    """O texto de cada bloco visível do HTML, na ordem, como o navegador o escreve: o item de
    lista numerada começa pelo número (start + posição)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocos: list[str] = []
        self._pilha: list[list[str]] = []
        self._listas: list[list[int]] = []  # [próximo número] por <ol>; [] por <ul>

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "ol":
            self._listas.append([int(dict(attrs).get("start") or 1)])
        elif tag == "ul":
            self._listas.append([])
        if tag in _ELEMENTOS_DE_BLOCO:
            prefixo = ""
            if self._pilha:  # o bloco de fora fecha antes do de dentro (li com p ou lista)
                if not "".join(self._pilha[-1][1:]).strip():
                    prefixo = self._pilha[-1][0]  # o número do item vai para o 1º bloco dele
                    self._pilha[-1][0] = ""
                self._fechar()
            if tag == "li" and self._listas and self._listas[-1]:
                prefixo = f"{self._listas[-1][0]}. "
                self._listas[-1][0] += 1
            self._pilha.append([prefixo])

    def handle_endtag(self, tag: str) -> None:
        if tag in _ELEMENTOS_DE_BLOCO and self._pilha:
            self._fechar()
        if tag in ("ol", "ul") and self._listas:
            self._listas.pop()

    def handle_data(self, data: str) -> None:
        if self._pilha:
            self._pilha[-1].append(data)

    def _fechar(self) -> None:
        texto = re.sub(r"\s+", " ", "".join(self._pilha.pop())).strip()
        if texto and not re.fullmatch(r"\d+\. ?", texto):
            self.blocos.append(texto)


def _blocos_renderizados(markdown: str) -> list[str]:
    leitor = _Blocos()
    leitor.feed(_HTML.render(markdown))
    leitor.close()
    return leitor.blocos


def _decodificado(valor: str) -> str:
    for _ in range(3):
        valor = unquote_plus(unquote(valor))
    return valor


def _como_se_ve(markdown: str) -> tuple[str, list[str]]:
    """(texto visível, atributos) do markdown renderizado em HTML."""
    pagina = _HTML.render(markdown)
    atributos = [_decodificado(html.unescape(v)) for v in re.findall(r'="([^"]*)"', pagina)]
    texto = html.unescape(re.sub(r"<[^>]+>", " ", pagina))
    return re.sub(r"\s+", " ", texto).strip(), atributos


def _so_numeros(texto: str) -> str:
    """A regra das fixtures num texto plano: número e pseudônimo, nas duas formas."""
    return blindar_simples(texto)


def _blindado(markdown: str) -> str:
    """A regra das fixtures: só número e pseudônimo, por bloco."""
    return por_bloco(markdown, faixas_numeros)


def _faixas_com_fulano(texto: str) -> list[Faixa]:
    nomes = [(m.start(), m.end(), "[nome]") for m in re.finditer("Fulano", texto)]
    return [*faixas_numeros(texto), *nomes]


@pytest.mark.parametrize(
    ("texto", "linha", "escrito", "esperado"),
    [
        ("- a\n- b\n- Fulano", 1, "- Fulano", ("- a\n- Fulano\n- [nome]", {1: (1, "- Fulano")})),
        # O item de cima vira parágrafo, com uma linha em branco depois dele.
        ("- 529.982.247-25\n- b", 1, "- Fulano", ("[CPF]\n\n- Fulano", {1: (2, "- Fulano")})),
        # O que foi escrito não volta como um item só: vale a máscara.
        ("- a", 0, "- Fulano\n\nFulano", ("- [nome]\n\n[nome]", {})),
        ("- a\n- Fulano", 7, "- Fulano", ("- a\n- [nome]", {})),
    ],
)
def test_o_item_conferido_fica_fora_da_mascara_e_diz_onde_ficou(
    texto: str, linha: int, escrito: str, esperado: tuple[str, dict[int, tuple[int, str]]]
) -> None:
    saida, itens = com_itens_conferidos(texto, _faixas_com_fulano, {linha: lambda *_: escrito})

    assert (saida.replace("\\[nome]", "[nome]"), itens) == esperado


def test_sem_estabilizar_sai_tudo_omitido_e_nenhum_item_conferido(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(blindagem, "LIMITE_DE_VOLTAS", 1)  # a primeira volta troca, falta conferir

    saida = com_itens_conferidos("- a\n- Fulano", _faixas_com_fulano, {0: lambda *_: "- a"})

    assert saida == (OMITIDO, {})


def _inteiros(caso: dict[str, Any]) -> list[str]:
    """Do `esconde`, só o número inteiro (11+ algarismos) e o pseudônimo. Os pedaços ao lado do
    rótulo ("CPF529", "pagadora12") descrevem o markdown renderizado."""
    return [e for e in caso["esconde"] if re.fullmatch(r"\d{11,}", e) or e.startswith("cpf:")]


def _id(caso: dict[str, Any]) -> str:
    return str(caso["id"])


def _sem_o_que_esconde(caso: dict[str, Any], saida: str) -> None:
    texto, atributos = _como_se_ve(saida)
    for escondido in caso["esconde"]:
        alvo = _reduzido(escondido)
        assert alvo not in _reduzido(texto), (escondido, texto)
        assert all(alvo not in _reduzido(a) for a in atributos), (escondido, atributos)
        assert alvo not in _reduzido(_decodificado(saida)), (escondido, saida)


@pytest.mark.parametrize("caso", CASOS, ids=_id)
def test_caso_das_fixtures_no_markdown_da_resposta(caso: dict[str, Any]) -> None:
    if caso["grupo"] == "nome":
        pytest.skip(_SO_PELO_ECO)
    saida = _blindado(caso["markdown"])

    _sem_o_que_esconde(caso, saida)
    texto, _ = _como_se_ve(saida)
    for mostrado in caso["mostra"]:
        assert mostrado in texto, (mostrado, texto, saida)
    if caso["grupo"] == "fica":
        assert not any(r in texto for r in _ROTULOS), texto
        assert saida == caso["markdown"]  # nada muda


@pytest.mark.parametrize("caso", CASOS, ids=_id)
def test_blocos_visiveis_iguais_aos_do_web(caso: dict[str, Any]) -> None:
    """O texto EXATO de cada bloco visível da saída, renderizada, é o das fixtures."""
    if caso["id"] in _BLOCOS_SO_DO_WEB:
        pytest.skip("o bloco depende do GFM do web (nota de rodapé, caixa de tarefa)")
    if caso["grupo"] == "nome":
        pytest.skip(_SO_PELO_ECO)
    assert _blocos_renderizados(_blindado(caso["markdown"])) == caso["blocos"]


@pytest.mark.parametrize("caso", CASOS, ids=_id)
def test_caso_das_fixtures_como_texto_plano(caso: dict[str, Any]) -> None:
    """Título, pergunta, texto e ref das citações: o web mostra como veio. O grupo "lista" é do
    markdown (o número do item só existe renderizado)."""
    if caso["grupo"] == "lista":
        pytest.skip("o número do item da lista só existe no markdown renderizado")
    saida = _so_numeros(caso["markdown"])

    assert _so_numeros(saida) == saida  # pela regra, nada mais a trocar
    for escondido in _inteiros(caso):
        assert _reduzido(escondido) not in _reduzido(saida), (escondido, saida)
    # No texto plano, a sintaxe aparece como veio: "| 2024 | 2025 |" junta, pela regra. Só o
    # caso de uma linha, sem estrutura de markdown, fica igual.
    if caso["grupo"] == "fica" and "\n" not in caso["markdown"]:
        assert saida == caso["markdown"]


@pytest.mark.parametrize("caso", CASOS, ids=_id)
def test_caso_das_fixtures_pelo_retrato_inteiro(caso: dict[str, Any]) -> None:
    """Pela máscara completa (com contato e nome), em todos os campos do retrato e na
    releitura: o que as fixtures escondem não sai em parte nenhuma."""
    if caso["grupo"] == "nome":
        pytest.skip(_SO_PELO_ECO)  # aqui a pergunta é o próprio markdown, sem as do caso
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": caso["markdown"]}
    linhas = [
        {"papel": "user", "conteudo": caso["markdown"], "criada_em": AGORA, "resultado": None},
        {"papel": "assistant", "conteudo": caso["markdown"], "criada_em": AGORA,
         "resultado": {"citations": [citacao]}},
    ]  # fmt: skip
    snapshot = snapshot_publico(caso["markdown"], linhas)
    gravado_antigo = {
        "titulo": caso["markdown"],
        "mensagens": [
            {"papel": "user", "conteudo": caso["markdown"], "resumida": True,
             "criada_em": AGORA.isoformat(), "citacoes": []},
            {"papel": "assistant", "conteudo": caso["markdown"], "resumida": False,
             "criada_em": AGORA.isoformat(),
             "citacoes": [{**citacao, "status": None}]},
        ],
    }  # fmt: skip

    for retrato in (snapshot, retrato_vigente(gravado_antigo, [caso["markdown"]])):
        assistente = retrato["mensagens"][1]
        _sem_o_que_esconde(caso, assistente["conteudo"])
        # Os campos de texto plano: pela regra, nada mais a trocar (o título e o resumo da
        # pergunta são gerados pela API e podem listar termos separados por vírgula).
        planos = [retrato["titulo"], retrato["mensagens"][0]["conteudo"]]
        planos += [c[k] for c in assistente["citacoes"] for k in ("texto", "ref", "label")]
        for plano in planos:
            assert blindar_simples(plano) == plano, plano
        if caso["grupo"] != "lista":  # o número do item só existe no markdown renderizado
            for escondido in _inteiros(caso):
                for citacao in assistente["citacoes"]:
                    assert _reduzido(escondido) not in _reduzido(citacao["texto"]), escondido


@pytest.mark.parametrize("caso", [c for c in CASOS if "perguntas" in c], ids=_id)
def test_caso_com_perguntas_pelo_retrato_com_elas(caso: dict[str, Any]) -> None:
    """#272: as perguntas da conversa trazem o nome, e a resposta não pode repeti-lo. O que as
    fixtures escondem não sai da resposta nem da citação; os blocos visíveis da resposta são os
    das fixtures; e a releitura não muda nada."""
    citacao = {"ref": "Documento:x", "label": "Documento", "texto": caso["markdown"]}
    linhas = [
        *({"papel": "user", "conteudo": p, "criada_em": AGORA, "resultado": None}
          for p in caso["perguntas"]),
        {"papel": "assistant", "conteudo": caso["markdown"], "criada_em": AGORA,
         "resultado": {"citations": [citacao]}},
    ]  # fmt: skip
    snapshot = snapshot_publico("Conversa", linhas)
    assistente = snapshot["mensagens"][-1]

    _sem_o_que_esconde(caso, assistente["conteudo"])
    for escondido in caso["esconde"]:
        assert _reduzido(escondido) not in _reduzido(assistente["citacoes"][0]["texto"]), escondido
    texto, _ = _como_se_ve(assistente["conteudo"])
    for mostrado in caso["mostra"]:
        assert mostrado in texto, (mostrado, texto)
    assert _blocos_renderizados(assistente["conteudo"]) == caso["blocos"]
    assert retrato_vigente(snapshot, caso["perguntas"]) == snapshot


def test_releitura_do_retrato_novo_nao_muda() -> None:
    """A máscara por bloco é idempotente: o retrato montado agora passa pela leitura igual."""
    for caso in CASOS:
        linhas = [
            {"papel": "user", "conteudo": "Quais documentos?", "criada_em": AGORA,
             "resultado": None},
            {"papel": "assistant", "conteudo": caso["markdown"], "criada_em": AGORA,
             "resultado": {"citations": [{"ref": "Documento:x", "label": "Documento",
                                          "texto": caso["markdown"]}]}},
        ]  # fmt: skip
        snapshot = snapshot_publico("Documentos", linhas)

        assert retrato_vigente(snapshot, ["Quais documentos?"]) == snapshot, caso["id"]


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("[nome]: 2 [nome] pagadoras.", "[nome]: 2 [nome] pagadoras."),
        ("7. texto [nome]", "7\\. texto [nome]"),
        ("- a", "\\- a"),
        ("R$ 1.234,00 e CT-004.", "R$ 1.234,00 e CT-004."),
        ("A [nome](x) b", "A [nome]\\(x) b"),
    ],
)
def test_escape_mostra_exatamente_o_texto_plano(texto: str, esperado: str) -> None:
    saida = escapar(texto)

    assert saida == esperado
    assert _como_se_ve(saida)[0] == texto


@pytest.mark.parametrize("texto", ["[nome]: http://x", "# título", "> citação", "| a | b |"])
def test_escape_que_abriria_sintaxe_cai_no_escape_completo(texto: str) -> None:
    assert _como_se_ve(escapar(texto))[0] == texto


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Documento:52998224725", "Documento:[CPF]"),
        ("Documento:SINT-DOC-0001", "Documento:SINT-DOC-0001"),
        ("pessoa-1", "pessoa-1"),
    ],
)
def test_ref_e_label_so_perdem_numero_e_pseudonimo(texto: str, esperado: str) -> None:
    assert blindar_simples(texto) == esperado


def test_rotulo_ligado_a_algarismo_vira_numero_e_sozinho_fica() -> None:
    assert mascarar_numeros("Conta 12.[número] e [CPF] 1987.") == "Conta [número] e [número]."
    assert mascarar_numeros("O [CPF] consta.") == "O [CPF] consta."


# ------------ regra generalizada (decisão do Maestro, #186 rodada 4, vale para a #193)


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        # qualquer caractere que não seja letra, algarismo nem vírgula liga (até 3 seguidos)
        ('CPF 529"982"247"25 fim.', "CPF [CPF] fim."),
        ("CPF 529+982=247#25 fim.", "CPF [CPF] fim."),
        ("CPF 529\u00b7982\u00b7247\u221225 fim.", "CPF [CPF] fim."),
        ("CNPJ 12**.345**.678/0001-00 fim.", "CNPJ [CNPJ] fim."),
        ("CNPJ 12~~.345~~.678/0001-00 fim.", "CNPJ [CNPJ] fim."),
        ("CNPJ 12`.345`.678/0001-00 fim.", "CNPJ [CNPJ] fim."),
        ("Conta 123456 * 789012 fim.", "Conta [número] fim."),
        ("CPF 529.982.\n247-25 fim.", "CPF [CPF] fim."),  # o espaço colapsado conta um
        # a vírgula corta; 4 separadores cortam; letra corta
        ("R$ 1.234.567,89 e R$ 2.998.224,72.", "R$ 1.234.567,89 e R$ 2.998.224,72."),
        ("Lotes 1234567 ** 8901.", "Lotes 1234567 ** 8901."),
        ("Anos 2024 e 2025 e 2026.", "Anos 2024 e 2025 e 2026."),
        # marca de HTML escrita como texto é transparente e o miolo dela não conta
        ("CPF 529<br>982<br>247<br>25 fim.", "CPF [CPF] fim."),
        ("CPF 529<!-- x 1 -->982.247-25 fim.", "CPF [CPF] fim."),
        ("CPF 529&nbsp;&nbsp;982&#32;247-25 fim.", "CPF [CPF] fim."),
        ("CPF 529\\<br\\>982.247-25 fim.", "CPF [CPF] fim."),
        ("CPF 529<b>.</b>982<i>.</i>247-25 fim.", "CPF [CPF] fim."),
        # o miolo da marca é conferido sozinho antes
        ('Veja <span title="529.982.247-25">o titular</span>.',
         'Veja <span title="[CPF]">o titular</span>.'),
        # "a < b" não é marca; a entidade é zona e o algarismo dela conta (são poucos aqui)
        ("Se 5 < 6 e 7 > 2, ok.", "Se 5 < 6 e 7 > 2, ok."),
        ("Código &#53;&#50; e 2024.", "Código &#53;&#50; e 2024."),
        # ajuste do Vitral: o algarismo dentro da marca conta; a marca antes da 1ª parte fica
        ("CPF 529<982>247<b>25 fim.", "CPF [CPF] fim."),
        ("CPF <b>529</b>.982.247-25 fim.", "CPF <b>[CPF] fim."),
        # rótulo ligado por dois-pontos; letra modificadora (Lm) liga
        ("[número]: 3 documentos", "[número] documentos"),
        ("CPF 529\u02bc982\u02bc247\u02bc25 fim.", "CPF [CPF] fim."),
        ("[numero] 12 e [CPF] sozinho", "[número] e [CPF] sozinho"),
    ],
)  # fmt: skip
def test_regra_generalizada_de_separadores_e_marcas(texto: str, esperado: str) -> None:
    assert _so_numeros(texto) == esperado


@pytest.mark.parametrize(
    "markdown",
    [
        "O CPF 529<br>982<br>247<br>25 consta.",
        "O CPF 529\\<br\\>982.247-25 consta.",
        "| a | 529<!-- -->982.247-25 |\n|---|---|\n| b | c |",
        "O CNPJ 12**.345**.678/0001-00 consta.",
    ],
)
def test_marca_transparente_no_markdown_da_resposta(markdown: str) -> None:
    saida = _blindado(markdown)

    texto, atributos = _como_se_ve(saida)
    for visto in (texto, *atributos, saida):
        assert "52998224725" not in _junto(visto)
        assert "12345678000100" not in _junto(visto)


# ------------ bloqueantes do Lince no #210 (5a711ec)


@pytest.mark.parametrize("caso", CASOS, ids=_id)
def test_saida_e_estavel_na_releitura(caso: dict[str, Any]) -> None:
    """Mascarar de novo o que já saiu não muda nada (o código não ganha recuo a cada leitura)."""
    saida = _blindado(caso["markdown"])

    assert _blindado(saida) == saida


@pytest.mark.parametrize(
    "texto",
    [
        "Titular c\u200bpf:" + "9f2c" * 16 + ", do dossiê.",
        "Titular C\u200bP\u2060F:" + "9f2c" * 16 + ".",
        "Titular \uff43\uff50\uff46\uff1a" + "9f2c" * 16 + ".",  # largura inteira
        "Titular \uff1c\uff43\uff50\uff46\uff1a9f2c\uff1e.",
    ],
)
def test_pseudonimo_com_invisivel_ou_largura_inteira_no_texto_plano(texto: str) -> None:
    saida = blindar_simples(texto)

    assert "[CPF]" in saida
    assert "9f2c" not in _junto(saida)


def test_tabela_legada_com_celula_excedente_sai_sem_o_excedente() -> None:
    """O parser descarta a célula excedente, mas a linha ficaria no JSON: ela sai."""
    saida = _blindado("| Item |\n|---|\n| Item | 2024 sem número longo |")

    assert "2024" not in saida
    assert _blocos_renderizados(saida) == ["Item", "Item"]


# ------------ bloqueantes do Lince no #210 (36a6228): a saída do bloco marcado é GERADA DE NOVO

_URL_CODIFICADA = "https://example.com/529%2E982%2E247%2D25"
_PSEUDO = "9f2c" * 16
SAIDA_GERADA_DE_NOVO = [
    # URL escrita como texto, codificada: sai inteira como [link] (no parágrafo, na célula, no
    # código), também quando outro dado do bloco já o marcava
    (f"Consulte {_URL_CODIFICADA}", "Consulte [link]"),
    (f"| Fonte | Endereço |\n|---|---|\n| Banco | {_URL_CODIFICADA} |",
     "Fonte\n\nEndereço\n\nBanco\n\n[link]"),
    (f"```\nConsulte {_URL_CODIFICADA}\n```", "Consulte [link]"),
    (f"Consulte https://example.com/?id=cpf%3A{_PSEUDO}", "Consulte [link]"),
    (f"O CPF 529.982.247-25 e {_URL_CODIFICADA}", "O CPF [CPF] e [link]"),
    # o texto codificado fora de URL sai decodificado e mascarado
    ("Código 529%2E982%2E247%2D25 consta.", "Código [CPF] consta."),
    # o número ESCRITO do item entra no texto: com ele, a lista perde a numeração
    ("1. item correto\n529. 98224725", "-  item correto\n\n[CPF]"),
    ("1. item correto\n529. 98224725\n3. terceiro", "-  item correto\n\n[CPF]\n\n-  terceiro"),
    # controles que já passavam
    ("[a fonte](https://example.com/?cpf=52998224725) consta.", "a fonte consta."),
    ("[doc]:\n  https://example.com/529%2E982%2E247%2D25\n  \"t\"\n\nVeja [doc].",
     "\n\n\n\nVeja doc."),
]  # fmt: skip


@pytest.mark.parametrize(("markdown", "esperado"), SAIDA_GERADA_DE_NOVO)
def test_bloco_marcado_e_gerado_de_novo_sem_sintaxe(markdown: str, esperado: str) -> None:
    saida = _blindado(markdown)

    assert saida == esperado
    for forma in (saida, _decodificado(saida)):
        assert "52998224725" not in _reduzido(forma)
        assert "9f2c9f2c" not in _reduzido(forma)
    assert _blindado(saida) == saida
