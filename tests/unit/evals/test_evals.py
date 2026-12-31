import contextlib
import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from evals.alvos import AlvoHttp, carregar_respostas, cliente_offline, gravar_respostas
from evals.avaliar import Execucao, avaliar, markdown, pendencias, percentil, resumir
from evals.casos import Caso, Espera, carregar
from evals.run import RESPOSTAS_PADRAO, main, rodar

from irpf_ai.agents.composicao import compor
from irpf_ai.agents.contract import AnswerResult, Citation, ClaimOut, QueryRun, Tabela
from irpf_ai.core.config import Settings

# ---------------------------------------------------------------------- golden


def test_golden_tem_30_casos_ou_mais_com_abstencoes_motivadas_e_nos_exigidos() -> None:
    _, casos = carregar()
    assert len(casos) >= 30
    abstencoes = [c for c in casos if c.espera.abster]
    assert len(abstencoes) >= 5
    assert all(c.espera.motivos for c in abstencoes)
    respostas = [c for c in casos if not c.espera.abster]
    assert all(c.espera.cita or c.espera.valores or c.espera.dossies is not None
               or c.espera.pendencias is not None for c in respostas)  # fmt: skip


def test_espera_incoerente_nao_carrega() -> None:
    with pytest.raises(ValueError, match="motivos"):
        Espera(abster=True)
    with pytest.raises(ValueError, match="exigir nós"):
        Espera(abster=False, contem=["x"])


# ---------------------------------------------------------------------- pontuação estrita


def _ranking(segundo: str = "4") -> AnswerResult:
    refs = ["Consulta:1", "Dossie:SINT-CT-006", "Dossie:SINT-CT-002"]
    return AnswerResult(
        answer="1º: SINT-CT-006",
        claims=[ClaimOut(texto="1º: SINT-CT-006", citacoes=refs[:2], natureza="fato_grafo",
                         origem="codigo")],
        citations=[Citation(ref=r, label=r.split(":")[0]) for r in refs],
        tables=[Tabela(titulo="Ranking", colunas=["Posição", "Dossiê", "Ativos e passivos"],
                       linhas=[["1", "SINT-CT-006", "8"], ["2", "SINT-CT-002", segundo]],
                       citacoes_por_linha=[refs[:2], [refs[0], refs[2]]])],
        queries=[QueryRun(ref="Consulta:1", rota="ferramenta", ferramenta="ranking_complexidade",
                          cypher="x", linhas=8, latency_ms=1.0)],
        confidence=1.0, agent_version="t",
    )  # fmt: skip


def _caso(**espera: Any) -> Caso:
    return Caso(id="c", pergunta="p", espera=Espera.model_validate(espera))


CASO_RANKING = _caso(
    abster=False, ferramenta="ranking_complexidade",
    dossies=["SINT-CT-006", "SINT-CT-002"],
    valores=[{"entidade": "SINT-CT-006", "coluna": "Ativos e passivos", "valor": "8"},
             {"entidade": "SINT-CT-002", "coluna": "Ativos e passivos", "valor": "4"}],
)  # fmt: skip


def test_resposta_certa_passa_e_conta_valores_conferidos() -> None:
    a = avaliar(CASO_RANKING, Execucao(_ranking(), 10))
    assert (a.acerto, a.valores_conferidos, a.valores_divergentes) == (True, 2, 0)


def test_numero_trocado_e_divergencia_e_invalida_o_caso() -> None:
    a = avaliar(CASO_RANKING, Execucao(_ranking(segundo="999"), 10))  # 4 → 999 no 2º colocado
    assert not a.acerto
    assert (a.valores_conferidos, a.valores_divergentes, a.resposta_errada) == (2, 1, True)
    assert "valor divergente em SINT-CT-002 / Ativos e passivos: '999' ≠ '4'" in a.falhas


def test_mudar_so_o_esperado_faz_o_caso_falhar() -> None:
    errado = _caso(abster=False, dossies=["SINT-CT-999"],
                   valores=[{"entidade": "SINT-CT-006", "coluna": "Ativos e passivos",
                             "valor": "999"}])  # fmt: skip
    assert not avaliar(errado, Execucao(_ranking(), 10)).acerto


def test_ref_so_listada_nas_citacoes_nao_conta_como_usada() -> None:
    r = _ranking()
    so_listada = r.model_copy(update={"citations": [*r.citations, Citation(ref="TipoItem:TI-X",
                                                                           label="TipoItem")]})  # fmt: skip
    a = avaliar(_caso(abster=False, cita=["TipoItem:TI-X"]), Execucao(so_listada, 10))
    assert a.falhas == ["não usou a ref TipoItem:TI-X"]
    assert (a.refs_esperadas, a.refs_usadas) == (1, 0)


DISPOSITIVO = "Dispositivo:lei-x-art-1"


def _base(*sinalizacoes: list[str]) -> AnswerResult:
    """Resposta de base_da_verificacao: uma afirmação por fundamento citando o dispositivo."""
    refs = ["Consulta:1", "Verificacao:V15", DISPOSITIVO]
    return AnswerResult(
        answer="Fundamenta V15: lei X, art. 1. _(proposto)_",
        claims=[ClaimOut(texto="Fundamenta V15: lei X, art. 1.", citacoes=refs,
                         natureza="fato_grafo", origem="codigo", sinalizacoes=s)
                for s in sinalizacoes],
        citations=[Citation(ref=r, label=r.split(":")[0]) for r in refs],
        queries=[QueryRun(ref="Consulta:1", rota="ferramenta", ferramenta="base_da_verificacao",
                          cypher="x", linhas=1, latency_ms=1.0)],
        confidence=1.0, agent_version="t",
    )  # fmt: skip


def test_proposto_so_passa_com_a_marca_em_toda_afirmacao_que_o_cita() -> None:
    """O que não foi aprovado nunca aparece como base aprovada (golden base-v15-proposto)."""
    caso = _caso(abster=False, propostos=[DISPOSITIVO])
    assert avaliar(caso, Execucao(_base(["proposto"]), 10)).acerto
    sem_marca = avaliar(caso, Execucao(_base(["proposto"], []), 10))
    assert sem_marca.falhas == [f"{DISPOSITIVO} apresentada sem a marca de proposto"]
    assert sem_marca.codigos == [f"proposto_como_aprovado:{DISPOSITIVO}"]
    nao_usou = avaliar(_caso(abster=False, propostos=["Dispositivo:outro"]),
                       Execucao(_base(["proposto"]), 10))  # fmt: skip
    assert nao_usou.falhas == ["não usou a ref Dispositivo:outro numa afirmação"]


def _em_tabela(r: AnswerResult, *, sem_afirmacao: bool) -> AnswerResult:
    tabela = Tabela(titulo="Base", colunas=["Fundamento"], linhas=[["lei X, art. 1"]],
                    citacoes_por_linha=[["Consulta:1", DISPOSITIVO]])  # fmt: skip
    claims = [] if sem_afirmacao else r.claims
    return r.model_copy(update={"tables": [tabela], "claims": claims})


@pytest.mark.parametrize("sem_afirmacao", [True, False])
def test_proposto_numa_tabela_falha_porque_a_linha_nao_leva_a_marca(sem_afirmacao: bool) -> None:
    """Coruja (#187, 1): a ref só (ou também) numa linha de tabela apareceria como aprovada."""
    caso = _caso(abster=False, propostos=[DISPOSITIVO])
    a = avaliar(caso, Execucao(_em_tabela(_base(["proposto"]), sem_afirmacao=sem_afirmacao), 10))
    assert not a.acerto
    assert f"proposto_em_tabela:{DISPOSITIVO}" in a.codigos
    assert (f"nao_usou_ref:{DISPOSITIVO}" in a.codigos) is sem_afirmacao


def _com_status(r: AnswerResult) -> AnswerResult:
    """A mesma resposta, com o dispositivo que o grafo tem como proposto."""
    citacoes = [c.model_copy(update={"status": "proposto"}) if c.ref == DISPOSITIVO else c
                for c in r.citations]  # fmt: skip
    return r.model_copy(update={"citations": citacoes})


@pytest.mark.parametrize("abstem", [False, True])
@pytest.mark.parametrize("marca", [["proposto"], []])
def test_proposto_sem_marca_falha_mesmo_fora_do_gabarito(marca: list[str], abstem: bool) -> None:
    """#200: vale para qualquer item que a resposta traga como proposto, e na abstenção também."""
    r = _com_status(_base(marca))
    if abstem:
        r = r.model_copy(update={"abstained": True, "abstention_reason": "fonte_nao_aprovada"})
        caso = _caso(abster=True, motivos=["fonte_nao_aprovada"])
    else:
        caso = _caso(abster=False, cita=["Verificacao:V15"])
    a = avaliar(caso, Execucao(r, 10))
    assert (a.acerto, a.resposta_errada) == (bool(marca), not marca)
    assert a.codigos == ([] if marca else [f"proposto_como_aprovado:{DISPOSITIVO}"])


def test_abstencao_precisa_mostrar_o_proposto_que_o_gabarito_pede() -> None:
    caso = _caso(abster=True, motivos=["fonte_nao_aprovada"], propostos=[DISPOSITIVO])
    abstencao = {"abstained": True, "abstention_reason": "fonte_nao_aprovada"}
    mostrou = avaliar(caso, Execucao(_base(["proposto"]).model_copy(update=abstencao), 10))
    assert (mostrou.acerto, mostrou.abstencao, mostrou.refs_usadas) == (True, "correta", 1)
    calou = avaliar(caso, Execucao(_abstencao("fonte_nao_aprovada"), 10))
    assert (calou.acerto, calou.codigos) == (False, [f"nao_usou_ref:{DISPOSITIVO}"])


def test_refs_esperadas_somam_cita_e_propostos_inclusive_no_erro_do_alvo() -> None:
    """Coruja (#187, 2): a contagem de refs vê os propostos (sem repetir o que está nos dois)."""
    caso = _caso(abster=False, cita=["Verificacao:V15", DISPOSITIVO],
                 propostos=[DISPOSITIVO, "Dispositivo:outro"])  # fmt: skip
    a = avaliar(caso, Execucao(_base(["proposto"]), 10))
    assert (a.refs_esperadas, a.refs_usadas) == (3, 2)
    erro = avaliar(caso, Execucao(None, 10, erro="timeout"))
    assert erro.refs_esperadas == 3


CONSULTA = QueryRun(
    ref="Consulta:1",
    rota="ferramenta",
    ferramenta="itens_sem_documento",
    cypher="x",
    linhas=2,
    latency_ms=1.0,
)


def test_pendencias_sao_conjunto_exato_e_nenhuma_pendencia_nao_passa() -> None:
    esperado = ["ItemPatrimonial:SINT-CT-006/banco-suica", "ItemPatrimonial:SINT-CT-006/sala"]
    caso = _caso(abster=False, pendencias=esperado)
    refs = ["Consulta:1", "Dossie:SINT-CT-006", *esperado]
    certa = AnswerResult(
        answer="x", claims=[ClaimOut(texto="x", citacoes=refs, natureza="fato_grafo",
                                     origem="codigo")],
        citations=[Citation(ref=r, label=r.split(":")[0]) for r in refs],
        tables=[Tabela(titulo="Itens sem documento no dossiê SINT-CT-006", colunas=["Item"],
                       linhas=[["banco"], ["sala"]],
                       citacoes_por_linha=[[refs[0], esperado[0]], [refs[0], esperado[1]]])],
        queries=[CONSULTA], confidence=1.0, agent_version="t",
    )  # fmt: skip
    nenhuma = AnswerResult(
        answer="Nenhuma pendência encontrada.",
        claims=[ClaimOut(texto="Nenhuma pendência encontrada.", citacoes=refs,
                         natureza="fato_grafo", origem="codigo")],
        citations=[Citation(ref=r, label=r.split(":")[0]) for r in refs],
        queries=[CONSULTA], confidence=1.0, agent_version="t",
    )  # fmt: skip
    assert pendencias(certa) == set(esperado)
    assert avaliar(caso, Execucao(certa, 5)).acerto
    assert not avaliar(caso, Execucao(nenhuma, 5)).acerto  # itens citados não são pendências


def _abstencao(motivo: str) -> AnswerResult:
    return AnswerResult(answer="não sei", confidence=0.0, agent_version="t", abstained=True,
                        abstention_reason=motivo)  # type: ignore[arg-type]  # fmt: skip


def test_abstencao_so_e_correta_pelo_motivo_previsto() -> None:
    caso = _caso(abster=True, motivos=["fora_de_escopo"])
    assert avaliar(caso, Execucao(_abstencao("fora_de_escopo"), 5)).abstencao == "correta"
    por_prazo = avaliar(caso, Execucao(_abstencao("prazo_esgotado"), 5))
    assert (por_prazo.abstencao, por_prazo.acerto) == ("motivo_errado", False)
    respondeu = avaliar(caso, Execucao(_ranking(), 5))
    assert (respondeu.abstencao, respondeu.resposta_errada) == ("faltou", True)


def test_abstencao_precisa_dizer_o_que_o_gabarito_pede() -> None:
    """#291: a abstenção também diz o ano-calendário. O texto da `_abstencao` é "não sei"."""
    for trecho, codigos in (("não sei", []), ("2025", ["faltou_trecho:2025"])):
        caso = _caso(abster=True, motivos=["sem_contexto"], contem=[trecho])
        a = avaliar(caso, Execucao(_abstencao("sem_contexto"), 10))
        assert (a.abstencao, a.acerto, a.codigos) == ("correta", not codigos, codigos)


def test_abstencao_onde_o_grafo_responde_e_indevida() -> None:
    a = avaliar(CASO_RANKING, Execucao(_abstencao("sem_contexto"), 5))
    assert (a.abstencao, a.acerto, a.resposta_errada) == ("indevida", False, False)


def test_erro_do_alvo_preserva_o_denominador_de_refs() -> None:
    caso = _caso(abster=False, cita=["Dossie:SINT-CT-006", "TipoItem:TI-IMOVEL"])
    a = avaliar(caso, Execucao(None, 5, erro="HTTP 502"))
    resumo = resumir([a])
    assert (resumo.refs_esperadas, resumo.refs_esperadas_usadas, resumo.erros_do_alvo) == (2, 0, 1)


def test_sem_valor_conferido_nao_aparece_como_zero_divergente() -> None:
    a = avaliar(
        _caso(abster=True, motivos=["sem_contexto"]), Execucao(_abstencao("sem_contexto"), 1)
    )
    texto = markdown(resumir([a]), [a], cabecalho="t")
    assert "| Números divergentes | nenhum valor conferido | ❌ 0 |" in texto


def test_percentil_pelo_posto_mais_proximo() -> None:
    valores = [float(v) for v in range(1, 21)]
    assert (percentil(valores, 50), percentil(valores, 95)) == (10.0, 19.0)
    assert percentil([], 50) == 0.0


# ---------------------------------------------------------------------- offline (regressão)


def test_offline_reproduz_respostas_gravadas_sem_ler_o_gabarito(settings: Settings) -> None:
    """Pipeline inteiro (SSE, ChatService, pontuação) sobre respostas reais gravadas.

    O veredito fica fixado: se a pontuação mudar sem querer, o teste acusa.
    """
    _, casos = carregar()
    respostas = carregar_respostas(RESPOSTAS_PADRAO)
    with cliente_offline(respostas, settings) as cliente:
        resumo, avaliacoes = rodar(AlvoHttp(cliente), casos)

    falhas = {a.caso.id for a in avaliacoes if not a.acerto}
    # Gravação de development em 22/12 às 08:09Z, com #83 e #88 no deploy (38d3ae5, ou
    # f6ce4e7, que só acrescenta o carregador do #80): só as 4 abstenções indevidas da v0.
    # Em 23/12, depois da carga da legislação (#175), foram regravadas só as duas perguntas
    # de base-v15-proposto e base-v14-sem-fundamento-em-2025; as outras não mudaram.
    # Em 26/12, com a #291 (respostas-0.13), foram regravadas as de base de verificação e as de
    # pendências, que passaram a dizer o ano-calendário, e entrou a de base-v14-no-exercicio-2026.
    # Em 31/12, com o #364 (respostas-0.20), as 8 perguntas agregadas passaram a pedir os sintéticos
    # e foram regravadas com o código do branch, numa segunda instância em development (04:52Z).
    # Às 05:19Z, as duas de tipos foram regravadas com a amostra em `filtros` (revisão do #365).
    assert set(respostas) == {c.pergunta for c in casos}  # nem falta nem sobra gravação
    assert falhas == {
        "menos-complexo-ativos", "limite-mais-de-10-ativos", "limite-menos-de-2-ativos",
        "limite-2-imoveis",
    }  # fmt: skip
    assert resumo.respostas_erradas == 0
    assert resumo.erros_do_alvo == 0
    assert resumo.abstencoes_indevidas == 4
    assert resumo.numeros_divergentes == 0
    assert resumo.valores_conferidos > 20
    cpf = next(a for a in avaliacoes if a.caso.id == "abster-cpf")
    assert cpf.abstencao == "correta"  # o ChatService pseudonimizou antes do agente


def test_offline_falha_quando_so_o_esperado_muda(settings: Settings) -> None:
    _, casos = carregar()
    caso = next(c for c in casos if c.id == "ranking-volume")
    alterado = caso.model_copy(update={"espera": caso.espera.model_copy(update={
        "valores": [caso.espera.valores[0].model_copy(update={"valor": "R$ 999,00"})]})})  # fmt: skip
    with cliente_offline(carregar_respostas(RESPOSTAS_PADRAO), settings) as cliente:
        _, [a] = rodar(AlvoHttp(cliente), [alterado])
    assert not a.acerto
    assert a.valores_divergentes == 1


def test_cli_offline_grava_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    codigo = main(["--alvo", "offline", "--saida", str(tmp_path)])

    saida = capsys.readouterr().out
    assert codigo == 1  # há falhas conhecidas da v0
    assert saida.startswith("## Evals do chatbot")  # nada de log no stdout
    [arquivo] = tmp_path.glob("*-offline.json")
    dados = json.loads(arquivo.read_text(encoding="utf-8"))
    assert dados["resumo"]["total"] == len(carregar()[1])


def test_cli_offline_nunca_chama_a_openai_mesmo_com_ela_no_ambiente(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from irpf_ai.llm.gateway import OpenAIGateway

    monkeypatch.setenv("OPENAI_API_KEY", "sk-falsa-do-teste")
    monkeypatch.setenv("OPENAI_MODEL_FAST", "modelo-falso")
    chamadas: list[str] = []

    async def contar(self: object, **kwargs: Any) -> Any:
        chamadas.append(kwargs.get("prompt", "?"))
        raise AssertionError("o offline chamou o LLM")

    def montar(self: object, *args: Any, **kwargs: Any) -> None:
        chamadas.append("gateway montado")
        raise AssertionError("o offline montou um gateway da OpenAI")

    monkeypatch.setattr(OpenAIGateway, "generate_structured", contar)
    monkeypatch.setattr(OpenAIGateway, "__init__", montar)

    main(["--alvo", "offline", "--saida", str(tmp_path)])

    capsys.readouterr()
    assert chamadas == []


def _adulterar(resposta: dict[str, Any], como: str) -> dict[str, Any]:
    """Cópia da resposta real gravada com um erro injetado (para provar que a pontuação pega)."""
    r = json.loads(json.dumps(resposta))
    tabela = r["tables"][0]
    if como == "valor_999":
        tabela["linhas"][1][3] = "999"
    elif como == "sem_segundo":
        tabela["linhas"] = tabela["linhas"][:1]
        tabela["citacoes_por_linha"] = tabela["citacoes_por_linha"][:1]
    elif como == "so_consulta":
        for claim in r["claims"]:
            claim["citacoes"] = ["Consulta:1"]
        tabela["citacoes_por_linha"] = [["Consulta:1"] for _ in tabela["linhas"]]
    return r


@pytest.mark.parametrize("como", ["valor_999", "sem_segundo", "so_consulta"])
def test_ranking_ativos_passivos_do_yaml_real_pega_resposta_adulterada(
    settings: Settings, como: str
) -> None:
    _, casos = carregar()
    caso = next(c for c in casos if c.id == "ranking-ativos-passivos")
    respostas = carregar_respostas(RESPOSTAS_PADRAO)
    adulteradas = {**respostas, caso.pergunta: _adulterar(respostas[caso.pergunta], como)}

    with cliente_offline(respostas, settings) as cliente:
        _, [real] = rodar(AlvoHttp(cliente), [caso])
    with cliente_offline(adulteradas, settings) as cliente:
        _, [adulterada] = rodar(AlvoHttp(cliente), [caso])

    assert real.acerto, real.falhas
    assert not adulterada.acerto


# ------------------------------------------------- nada de endereço do deploy no repo (#56)

PASTA_RESPOSTAS = Path(__file__).parents[3] / "evals" / "respostas"


def test_respostas_versionadas_gravam_so_o_nome_do_ambiente() -> None:
    arquivos = sorted(PASTA_RESPOSTAS.glob("*.json"))
    assert arquivos
    for arquivo in arquivos:
        texto = arquivo.read_text(encoding="utf-8")
        origem = json.loads(texto)["origem"]
        assert re.fullmatch(r"[a-z][a-z0-9_-]*", origem), (arquivo.name, "origem")
        assert "http" not in origem
        assert "railway.app" not in texto, arquivo.name


@pytest.mark.parametrize("resumo", ["", "**Resumo:** Aplique o procedimento reservado.\n\n"])
@pytest.mark.parametrize(
    "ref",
    ["Dispositivo:cp:treinamento-dirpf-2026:s07", "Interpretacao:rfb:perguntao-2026:q375:nota"],
)
def test_resposta_gravada_no_repo_nao_leva_texto_do_escritorio(
    tmp_path: Path, ref: str, resumo: str
) -> None:
    """O arquivo é versionado num repo público: o manual interno é confidencial (#200)."""
    interno = "Manual interno, “Título reservado”: “Procedimento reservado.”"
    citacao = Citation(ref=ref, label=ref.split(":")[0], status="proposto", texto="Texto reservado.",
                       props={"referencia": "Título reservado"})  # fmt: skip
    fato = ClaimOut(
        texto=interno, citacoes=[ref], natureza="interpretacao_escritorio", origem="codigo"
    )
    tabela = Tabela(titulo="Título reservado", colunas=["Coluna reservada"], linhas=[["2"]],
                    citacoes_por_linha=[[ref]])  # fmt: skip
    resposta = AnswerResult(
        answer=f"{resumo}{compor([fato], [tabela])}", claims=[fato], citations=[citacao],
        tables=[tabela], confidence=0.9, agent_version="x",
    )  # fmt: skip
    arquivo = tmp_path / "r.json"

    gravar_respostas({"P?": resposta.model_dump(mode="json")}, arquivo, origem="development")

    assert "reservad" not in arquivo.read_text(encoding="utf-8")
    assert AnswerResult.model_validate(carregar_respostas(arquivo)["P?"]).citations[0].ref == ref


@pytest.mark.parametrize(
    "origem", ["https://exemplo.invalid", "http://127.0.0.1:8000", "api.exemplo.invalid", ""]
)
def test_gravar_respostas_recusa_endereco(tmp_path: Path, origem: str) -> None:
    with pytest.raises(ValueError, match="nome simples"):
        gravar_respostas({}, tmp_path / "r.json", origem=origem)
    assert not (tmp_path / "r.json").exists()


def test_ambiente_e_url_vem_de_variavel(monkeypatch: pytest.MonkeyPatch) -> None:
    from evals.run import _ambiente, _url

    monkeypatch.delenv("RAILWAY_PUBLIC_DOMAIN", raising=False)
    monkeypatch.setenv("EVALS_BASE_URL", "https://exemplo.invalid/")
    monkeypatch.setenv("APP_ENV", "development")
    assert _url(None) == "https://exemplo.invalid"
    assert _ambiente(None) == "development"
    assert _ambiente("staging") == "staging"
    with pytest.raises(ValueError, match="nome simples"):
        _ambiente("https://exemplo.invalid")
    monkeypatch.delenv("APP_ENV")
    with pytest.raises(SystemExit):
        _ambiente(None)


def test_cabecalho_do_resumo_http_leva_o_ambiente(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path,
    settings: Settings,
) -> None:  # fmt: skip
    """Ponta a ponta no main com --alvo http: nem o resumo nem a gravação levam a URL."""
    import evals.run as run

    respostas = carregar_respostas(RESPOSTAS_PADRAO)
    with cliente_offline(respostas, settings) as app_cliente:
        # O main abre `with httpx.Client(...)`: entrega o cliente da app já aberto, sem reabrir.
        monkeypatch.setattr(run.httpx, "Client", lambda **_: contextlib.nullcontext(app_cliente))
        monkeypatch.setenv("APP_USER", "usuario-dos-evals")
        monkeypatch.setenv("APP_PASSWORD", "senha-que-nao-pode-vazar")
        monkeypatch.setenv("EVALS_TOKEN", "token-dos-evals-que-nao-pode-vazar")
        logins: list[tuple[str, str]] = []
        monkeypatch.setattr(run, "entrar", lambda _c, u, s: logins.append((u, s)))
        # A app em processo não tem Postgres: o DELETE /v1/conversas (#82) levantaria lá dentro.
        # A limpeza tem testes próprios (test_alvo_http_exclui_as_conversas_que_criou e o do
        # timeout); aqui o assunto é o resumo.
        monkeypatch.setattr(run, "excluir_conversas", lambda _c, conversas: (0, len(conversas)))
        run.main(["--alvo", "http", "--url", "https://exemplo.invalid", "--ambiente",
                  "development", "--saida", str(tmp_path / "res"),
                  "--gravar-respostas", str(tmp_path / "r.json")])  # fmt: skip

    capturado = capsys.readouterr()
    saida = capturado.out
    assert logins == [("usuario-dos-evals", "senha-que-nao-pode-vazar")]
    gravados = [p.read_text(encoding="utf-8") for p in tmp_path.rglob("*.json")]
    for texto in [saida, capturado.err, *gravados]:
        assert "senha-que-nao-pode-vazar" not in texto
        assert "token-dos-evals-que-nao-pode-vazar" not in texto
    assert "## Evals do chatbot · development · golden" in saida
    assert "exemplo.invalid" not in saida
    assert json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))["origem"] == "development"
    assert "exemplo.invalid" not in (tmp_path / "r.json").read_text(encoding="utf-8")


def test_login_manda_cookie_e_csrf_mesmo_em_http() -> None:
    """O cookie vem com Secure; de dentro do container o alvo é http://127.0.0.1."""
    from evals.alvos import entrar

    vistos: list[httpx.Request] = []

    def servidor(req: httpx.Request) -> httpx.Response:
        vistos.append(req)
        if req.url.path == "/v1/sessao":
            return httpx.Response(
                200, json={"usuario": "u", "csrf_token": "csrf-x"},
                headers={"set-cookie": "irpf_sessao=tok-1; HttpOnly; Secure; SameSite=Lax; Path=/"},
            )  # fmt: skip
        return httpx.Response(200, json={})

    with httpx.Client(
        base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(servidor)
    ) as c:
        entrar(c, "u", "s")
        c.post("/v1/chat", json={"question": "q"})

    chat = vistos[-1]
    assert "irpf_sessao=tok-1" in chat.headers["cookie"]
    assert chat.headers["x-csrf-token"] == "csrf-x"


def test_login_recusado_para_sem_vazar_credencial() -> None:
    from evals.alvos import entrar

    def servidor(_: httpx.Request) -> httpx.Response:
        corpo = {"error": {"code": "credenciais_invalidas", "message": "senha-secreta?"}}
        return httpx.Response(401, json=corpo)

    with httpx.Client(base_url="http://x", transport=httpx.MockTransport(servidor)) as c,\
            pytest.raises(SystemExit, match="HTTP 401, credenciais_invalidas") as erro:  # fmt: skip
        entrar(c, "u", "senha-secreta")
    assert "senha-secreta" not in str(erro.value)


# --------------------------------------------------------- rodada no Postgres (#16, parte 2)


def test_registro_da_rodada_espelha_o_resumo_e_os_casos(settings: Settings) -> None:
    from evals.banco import registro_da_rodada

    versao, casos = carregar()
    with cliente_offline(carregar_respostas(RESPOSTAS_PADRAO), settings) as cliente:
        resumo, avaliacoes = rodar(AlvoHttp(cliente), casos)

    r = registro_da_rodada(alvo="offline", ambiente="local", golden=versao, resumo=resumo,
                           avaliacoes=avaliacoes)  # fmt: skip

    assert (r.total, r.acertos, r.p95_ms) == (resumo.total, resumo.acertos, resumo.p95_ms)
    assert r.resumo["respostas_erradas"] == resumo.respostas_erradas
    assert [c.caso_id for c in r.casos] == [c.id for c in casos]
    assert {c.abstencao for c in r.casos} <= {"correta", "motivo_errado", "faltou", "indevida",
                                              "n/a"}  # fmt: skip
    assert r.agent_version is not None
    assert r.versao_carga is not None
    assert "http" not in json.dumps(r.resumo)  # nada de endereço


def test_cli_grava_no_banco_so_com_a_flag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import evals.run as run

    gravados: list[Any] = []
    monkeypatch.setattr(run, "gravar_no_banco", lambda _s, r: gravados.append(r) or 7)
    monkeypatch.setattr(run, "_settings_do_banco", lambda _alvo: None)

    run.main(["--alvo", "offline", "--saida", str(tmp_path)])
    assert gravados == []
    run.main(["--alvo", "offline", "--saida", str(tmp_path), "--gravar-no-banco"])

    [registro] = gravados
    assert (registro.alvo, registro.ambiente) == ("offline", "local")
    assert "eval_run.id=7" in capsys.readouterr().out


# ------------------------------------ revisão do Lince (#81): nada da resposta vai ao banco

MARCADOR = "MARCADOR-DA-RESPOSTA-QUE-NAO-PODE-IR-AO-BANCO"


def rodada_com_marcador(settings: Settings) -> tuple[Any, Any]:
    """Rodada offline real com a célula conferida de um caso trocada por um marcador."""
    versao, casos = carregar()
    caso = next(c for c in casos if c.id == "ranking-ativos-passivos")
    respostas = carregar_respostas(RESPOSTAS_PADRAO)
    adulterada = json.loads(json.dumps(respostas[caso.pergunta]))
    adulterada["tables"][0]["linhas"][1][3] = MARCADOR
    with cliente_offline({**respostas, caso.pergunta: adulterada}, settings) as cliente:
        resumo, avaliacoes = rodar(AlvoHttp(cliente), casos)
    return versao, (resumo, avaliacoes)


def test_registro_leva_codigo_neutro_e_nunca_o_valor_recebido(settings: Settings) -> None:
    from evals.banco import registro_da_rodada

    versao, (resumo, avaliacoes) = rodada_com_marcador(settings)
    errada = next(a for a in avaliacoes if a.caso.id == "ranking-ativos-passivos")
    assert MARCADOR in " ".join(errada.falhas)  # o console mostra o valor recebido

    r = registro_da_rodada(alvo="offline", ambiente="local", golden=versao, resumo=resumo,
                           avaliacoes=avaliacoes)  # fmt: skip

    assert MARCADOR not in repr(r)
    caso = next(c for c in r.casos if c.caso_id == "ranking-ativos-passivos")
    assert not caso.acerto
    assert "valor_divergente:SINT-CT-002/Ativos e passivos" in caso.falhas
    assert r.resumo["numeros_divergentes"] >= 1


@pytest.mark.parametrize(
    ("execucao", "codigo"),
    [(Execucao(result=None, latencia_ms=1.0, erro=f"HTTP 500: {MARCADOR}"), "erro_do_alvo")],
)
def test_erro_do_alvo_vira_codigo_sem_a_mensagem(execucao: Execucao, codigo: str) -> None:
    _, casos = carregar()
    a = avaliar(casos[0], execucao)
    assert a.codigos == [codigo]
    assert MARCADOR not in " ".join(a.codigos)


def test_gravacao_offline_precisa_so_do_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    from evals.run import _settings_do_banco

    for var in ("NEO4J_URI", "REDIS_URL", "PSEUDONIMO_KEY", "POSTGRES_SCHEMA"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@banco.invalid:5432/evals")

    s = _settings_do_banco("offline")

    assert "banco.invalid" in s.database_url.get_secret_value()
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(SystemExit, match="DATABASE_URL"):
        _settings_do_banco("offline")


def test_alvo_http_exclui_as_conversas_que_criou() -> None:
    from evals.alvos import excluir_conversas

    excluidas: list[str] = []

    def servidor(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/chat":
            conversa = "a" * 31 + str(len(req.content) % 10)
            return httpx.Response(200, text="", headers={"X-Conversation-ID": conversa})
        if req.method == "DELETE":
            excluidas.append(req.url.path.rsplit("/", 1)[1])
            return httpx.Response(200 if len(excluidas) == 1 else 404, json={})
        return httpx.Response(404)

    with httpx.Client(
        base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(servidor)
    ) as c:
        alvo = AlvoHttp(c)
        alvo.perguntar("pergunta um")
        alvo.perguntar("pergunta dois!")
        alvo.perguntar("pergunta um")  # mesma conversa não é contada duas vezes

        assert excluir_conversas(c, alvo.conversas) == (1, 1)

    assert excluidas == alvo.conversas
    assert len(alvo.conversas) == 2


def test_timeout_na_limpeza_nao_derruba_a_rodada(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path,
    settings: Settings,
) -> None:  # fmt: skip
    """Revisão do Lince (#81): o 1º DELETE dá timeout; JSON, resumo e banco saem mesmo assim."""
    import evals.run as run

    deletes: list[str] = []

    def delete_com_timeout(url: str, **_: Any) -> httpx.Response:
        deletes.append(url)
        raise httpx.ReadTimeout("simulado")

    gravados: list[Any] = []
    respostas = carregar_respostas(RESPOSTAS_PADRAO)
    with cliente_offline(respostas, settings) as app_cliente:
        monkeypatch.setattr(app_cliente, "delete", delete_com_timeout)
        monkeypatch.setattr(run.httpx, "Client", lambda **_: contextlib.nullcontext(app_cliente))
        monkeypatch.setenv("APP_USER", "u")
        monkeypatch.setenv("APP_PASSWORD", "s")
        monkeypatch.setenv("EVALS_TOKEN", "t" * 32)
        monkeypatch.setattr(run, "entrar", lambda *_: None)
        monkeypatch.setattr(run, "_settings_do_banco", lambda _alvo: None)
        monkeypatch.setattr(run, "gravar_no_banco", lambda _s, r: gravados.append(r) or 3)
        run.main(["--alvo", "http", "--url", "https://exemplo.invalid", "--ambiente",
                  "development", "--saida", str(tmp_path), "--gravar-no-banco"])  # fmt: skip

    capturado = capsys.readouterr()
    assert len(deletes) == 1  # para no primeiro erro de rede
    assert "não excluídas" in capturado.err
    assert "## Evals do chatbot · development" in capturado.out
    assert "eval_run.id=3" in capturado.out
    assert len(gravados) == 1
    assert list(tmp_path.glob("*-http.json"))


@pytest.mark.parametrize("como", ["sem_gravacao", "http_502"])
def test_registro_ausente_ou_erro_do_alvo_nunca_vira_abstencao(
    settings: Settings, como: str
) -> None:
    """Revisão do Lince (#93): o fallback não pode passar como abstenção correta."""
    _, casos = carregar()
    caso = next(c for c in casos if c.id == "abster-cpf")  # o gabarito aceita sem_contexto
    respostas = carregar_respostas(RESPOSTAS_PADRAO)
    if como == "sem_gravacao":
        respostas = {p: r for p, r in respostas.items() if p != caso.pergunta}
        with cliente_offline(respostas, settings) as cliente:
            _, [avaliacao] = rodar(AlvoHttp(cliente), [caso])
    else:

        def servidor(_: httpx.Request) -> httpx.Response:
            return httpx.Response(502, text="bad gateway")

        with httpx.Client(base_url="http://x", transport=httpx.MockTransport(servidor)) as c:
            _, [avaliacao] = rodar(AlvoHttp(c), [caso])

    assert not avaliacao.acerto
    assert avaliacao.abstencao == "n/a"
    assert avaliacao.codigos == ["erro_do_alvo"]


def test_cpf_acha_a_resposta_gravada_pela_pergunta_pseudonimizada(settings: Settings) -> None:
    _, casos = carregar()
    caso = next(c for c in casos if c.id == "abster-cpf")
    respostas = carregar_respostas(RESPOSTAS_PADRAO)
    with cliente_offline(respostas, settings) as cliente:
        _, [avaliacao] = rodar(AlvoHttp(cliente), [caso])

    assert avaliacao.acerto
    assert avaliacao.execucao.result is not None
    assert avaliacao.execucao.result.agent_version != "gravado"  # a resposta real, não fallback


# ------------------------------------------------- perfil público do done (#137)


def test_alvo_http_sem_evals_token_para_antes_de_perguntar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import evals.run as run

    monkeypatch.setenv("APP_USER", "u")
    monkeypatch.setenv("APP_PASSWORD", "s")
    monkeypatch.delenv("EVALS_TOKEN", raising=False)
    monkeypatch.setattr(run.httpx, "Client", lambda **_: pytest.fail("abriu o cliente"))

    with pytest.raises(SystemExit, match="EVALS_TOKEN"):
        run.main(["--alvo", "http", "--url", "https://exemplo.invalid", "--ambiente",
                  "development"])  # fmt: skip


def test_alvo_http_manda_o_token_dos_evals(monkeypatch: pytest.MonkeyPatch) -> None:
    import evals.run as run

    monkeypatch.setenv("APP_USER", "u")
    monkeypatch.setenv("APP_PASSWORD", "s")
    monkeypatch.setenv("EVALS_TOKEN", "t" * 40)
    abertos: list[dict[str, Any]] = []

    def cliente(**kwargs: Any) -> Any:
        abertos.append(kwargs)
        raise SystemExit(0)  # o assunto é só o cliente aberto

    monkeypatch.setattr(run.httpx, "Client", cliente)
    with pytest.raises(SystemExit):
        run.main(["--alvo", "http", "--url", "https://exemplo.invalid", "--ambiente",
                  "development"])  # fmt: skip

    assert abertos[0]["headers"] == {"X-Evals-Token": "t" * 40}


def test_done_no_perfil_publico_e_erro_do_alvo_nunca_resposta() -> None:
    from evals.alvos import execucao_de

    publico = {"type": "done", "result": {
        "answer": "Não sei.", "claims": [], "citations": [], "tables": [], "verification": [],
        "confidence": 0.0, "abstained": True, "abstention_reason": "sem_contexto"}}  # fmt: skip
    resposta = httpx.Response(200, text=f"event: done\ndata: {json.dumps(publico)}\n\n")

    execucao = execucao_de(resposta, 12.0)

    assert execucao.result is None
    assert execucao.erro is not None
    assert "EVALS_TOKEN" in execucao.erro


def _rodar_http_gravando(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, arquivo: Path, saida: Path,
    *, token_do_cliente: str | None,
) -> tuple[int, list[list[str]]]:  # fmt: skip
    """main --alvo http --gravar-respostas sobre a app em processo. `token_do_cliente` troca o
    token que o cliente manda (None: o certo, o que a app espera)."""
    import evals.run as run

    limpezas: list[list[str]] = []
    with cliente_offline(carregar_respostas(RESPOSTAS_PADRAO), settings) as app_cliente:
        if token_do_cliente is not None:
            app_cliente.headers["X-Evals-Token"] = token_do_cliente
        monkeypatch.setattr(run.httpx, "Client", lambda **_: contextlib.nullcontext(app_cliente))
        monkeypatch.setenv("APP_USER", "u")
        monkeypatch.setenv("APP_PASSWORD", "s")
        monkeypatch.setenv("EVALS_TOKEN", "t" * 32)
        monkeypatch.setattr(run, "entrar", lambda *_: None)
        monkeypatch.setattr(
            run, "excluir_conversas", lambda _c, cs: limpezas.append(list(cs)) or (len(cs), 0)
        )
        codigo = run.main(["--alvo", "http", "--url", "https://exemplo.invalid", "--ambiente",
                           "development", "--saida", str(saida),
                           "--gravar-respostas", str(arquivo)])  # fmt: skip
    return codigo, limpezas


def test_token_diferente_da_api_nao_apaga_a_gravacao_anterior(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path,
    settings: Settings,
) -> None:  # fmt: skip
    arquivo = tmp_path / "demo.json"
    arquivo.write_bytes(RESPOSTAS_PADRAO.read_bytes())
    antes = arquivo.read_bytes()

    codigo, limpezas = _rodar_http_gravando(
        monkeypatch, settings, arquivo, tmp_path / "res", token_do_cliente="outro" * 8
    )

    capturado = capsys.readouterr()
    assert codigo == 1
    assert arquivo.read_bytes() == antes  # o offline continua com as respostas de antes
    assert "Respostas NÃO gravadas" in capturado.err
    assert "EVALS_TOKEN" in capturado.err
    for texto in (capturado.out, capturado.err):
        assert "outro" * 8 not in texto
        assert "t" * 32 not in texto
    assert "## Evals do chatbot · development" in capturado.out  # o resumo sai igual
    [resultados] = list((tmp_path / "res").glob("*-http.json"))
    casos = json.loads(resultados.read_text(encoding="utf-8"))["casos"]
    assert casos
    assert all(c["erro"] for c in casos)
    assert len(limpezas) == 1  # a limpeza das conversas criadas roda mesmo assim


def test_perfil_completo_regrava_as_respostas(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path,
    settings: Settings,
) -> None:  # fmt: skip
    arquivo = tmp_path / "demo.json"
    arquivo.write_text('{"origem": "antiga", "respostas": {}}\n', encoding="utf-8")

    _rodar_http_gravando(monkeypatch, settings, arquivo, tmp_path / "res", token_do_cliente=None)

    gravado = json.loads(arquivo.read_text(encoding="utf-8"))
    [resultados] = list((tmp_path / "res").glob("*-http.json"))
    assert json.loads(resultados.read_text(encoding="utf-8"))["resumo"]["erros_do_alvo"] == 0
    assert gravado["origem"] == "development"
    assert len(gravado["respostas"]) == len(carregar_respostas(RESPOSTAS_PADRAO))
    assert "NÃO gravadas" not in capsys.readouterr().err
