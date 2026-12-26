from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import structlog

from irpf_ai.pipelines import manifesto
from irpf_ai.pipelines.__main__ import main
from irpf_ai.pipelines.carga import PlanoInvalidoError
from irpf_ai.pipelines.comum import sha256_bytes
from irpf_ai.pipelines.manifesto import (
    ItemManifesto,
    Manifesto,
    classificar,
    gerar_manifesto,
    resumo,
    salvar_manifesto,
)

TREINO = "conhecimento/Treinamento DIRPF 2026 - Rev.pptx.pdf"
EMAIL = "casos/E-mail dividendos 2025.eml"
DECLARACAO = "declaracoes_anonimizadas/D01.pdf"
ARQUIVOS = {
    TREINO: b"%PDF treinamento",
    "REUNIAO 21dez.txt": b"transcricao ficticia",
    "Neo4j-0a1b2c3d-Created-2026-01-01.txt": b"NEO4J_PASSWORD=ficticia",
    "Proposta tecnica Rev3.pdf": b"%PDF proposta",
    EMAIL: b"From: ficticio",
    DECLARACAO: b"%PDF declaracao",
    "legislacao/L7713compilada_files/brasao.gif": b"GIF89a",
    "legislacao/L7713compilada_arquivos/icone-email.svg": b"<svg/>",
    "casos/artigo_files/avatar.png": b"PNG",
    "planilha solta.xlsx": b"xlsx",
    ".oculto/segredo.txt": b"nao listar",
    "~$temporario.docx": b"lock do office",
}


def _grafo(cargas: dict[str, str] | None) -> Callable[[list[str], str], dict[str, str] | None]:
    """O que o grafo do ambiente já tem (``None``: sem acesso a ele)."""

    def consultar(hashes: list[str], ambiente: str) -> dict[str, str] | None:
        return None if cargas is None else {h: v for h, v in cargas.items() if h in hashes}

    return consultar


def _itens(m: Manifesto) -> dict[str, ItemManifesto]:
    return {i.caminho: i for i in m.itens}


@pytest.fixture(autouse=True)
def railway(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Nenhum teste chega ao Railway: a consulta responde que o grafo só tem o treinamento."""
    planos: list[dict[str, Any]] = []

    def executar(plano: dict[str, Any], ambiente: str) -> dict[str, Any]:
        planos.append(plano)
        cargas = [{"sha256": sha256_bytes(ARQUIVOS[TREINO]), "versao": "g1-1"}]
        return {"resultados": {"cargas": cargas}}

    monkeypatch.setattr(manifesto, "executar_no_railway", executar)
    return planos


@pytest.fixture
def pasta(tmp_path: Path) -> Path:
    raiz = tmp_path / "conhecimento do projeto"
    for rel, conteudo in ARQUIVOS.items():
        (raiz / rel).parent.mkdir(parents=True, exist_ok=True)
        (raiz / rel).write_bytes(conteudo)
    return raiz


@pytest.mark.parametrize(
    ("caminho", "esperado"),
    [
        ("conhecimento/Treinamento DIRPF 2026 - Rev.pptx.pdf", "fonte_normativa"),
        ("REUNIÃO 28dez.txt", "transcricao_reuniao"),
        ("Neo4j-0a1b2c3d-Created-2026-01-01.txt", "credencial"),
        (".env.production", "credencial"),
        ("chaves/api_key.txt", "credencial"),
        ("Proposta técnica_PoC_Rev3.pdf", "documento_projeto"),
        ("Grafos_de_conhecimento_PoC_IRPF_v5.pdf", "documento_projeto"),
        ("casos/E-mail dividendos.eml", "caso_interno"),
        ("declaracoes_anonimizadas/D01.pdf", "declaracao_anonimizada"),
        ("ata de reunião com o escritório - manual.pdf", "transcricao_reuniao"),
        ("planilha solta.xlsx", "outro"),
        # review da Coruja no #33: variantes que antes viravam fonte carregável
        ("conhecimento/credentials.json", "credencial"),
        ("conhecimento/Reuniões/28dez.txt", "transcricao_reuniao"),
        ("conhecimento/secrets/railway.txt", "credencial"),
        ("conhecimento/id_rsa", "credencial"),
        ("declarações não anonimizadas/ir.pdf", "declaracao_nao_anonimizada"),
        ("a_anonimizar/D02.pdf", "declaracao_nao_anonimizada"),
        ("conhecimento/declaracao cliente 2025.pdf", "declaracao_nao_anonimizada"),
        ("conhecimento/declaracoes anonimizadas/D03.pdf", "declaracao_anonimizada"),
        # o que o navegador salva junto com a página não é fonte, qualquer que seja o nome;
        # credencial e documento de verdade numa pasta assim continuam sendo o que são
        ("legislacao/L7713compilada.htm", "fonte_normativa"),
        ("legislacao/L7713compilada_files/brasao.gif", "recurso_de_pagina"),
        ("legislacao/Lei 9250_arquivos/estilo.css", "recurso_de_pagina"),
        ("legislacao/L7713compilada_files/email.png", "recurso_de_pagina"),
        ("legislacao/L7713compilada_arquivos/icone-email.svg", "recurso_de_pagina"),
        ("casos/artigo_files/avatar.png", "recurso_de_pagina"),
        ("noticia_files/dados-anonimizados.js.download", "recurso_de_pagina"),
        ("legislacao/L7713compilada_files/token.txt", "credencial"),
        ("recebidos_arquivos/declaração do cliente.pdf", "declaracao_nao_anonimizada"),
        ("recebidos_arquivos/declaração anonimizada D04.pdf", "declaracao_anonimizada"),
        ("recebidos_arquivos/dúvida sobre dividendos.eml", "caso_interno"),
    ],
)
def test_classificacao_por_nome(caminho: str, esperado: str) -> None:
    assert classificar(caminho) == esperado


def test_manifesto_status_e_nao_le_credencial_nem_transcricao(
    pasta: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lidos: list[str] = []
    original = Path.read_bytes

    def espiao(self: Path) -> bytes:
        lidos.append(self.name)
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", espiao)
    itens = _itens(gerar_manifesto(pasta, tmp_path / "data", "development", _grafo({})))

    assert set(itens) == {k for k in ARQUIVOS if not k.startswith((".", "~$"))}
    assert "Neo4j-0a1b2c3d-Created-2026-01-01.txt" not in lidos
    assert "REUNIAO 21dez.txt" not in lidos
    cred = itens["Neo4j-0a1b2c3d-Created-2026-01-01.txt"]
    assert (cred.status, cred.sha256) == ("ignorado", None)
    assert itens["REUNIAO 21dez.txt"].status == "ignorado"
    assert itens["Proposta tecnica Rev3.pdf"].status == "ignorado"
    assert itens["planilha solta.xlsx"].motivo is not None
    recursos = [i for i in itens.values() if i.classificacao == "recurso_de_pagina"]
    assert [(i.status, bool(i.motivo)) for i in recursos] == [("ignorado", True)] * 3
    treino = itens[TREINO]
    assert (treino.status, treino.tipo, treino.novidade) == ("pendente", "pdf", "novo")
    assert treino.sha256 == sha256_bytes(ARQUIVOS[TREINO])
    assert itens[EMAIL].status == "pendente"
    assert itens[DECLARACAO].status == "pendente"


def test_o_grafo_diz_o_que_ja_foi_carregado(pasta: Path, tmp_path: Path) -> None:
    data = tmp_path / "data"

    def rodar(cargas: dict[str, str] | None, ambiente: str = "development") -> Manifesto:
        m = gerar_manifesto(pasta, data, ambiente, _grafo(cargas))
        salvar_manifesto(data, m)
        return m

    v1 = {sha256_bytes(ARQUIVOS[TREINO]): "v1"}
    primeiro = _itens(rodar(v1))
    assert (primeiro[TREINO].status, primeiro[TREINO].motivo) == ("carregado@v1", None)
    assert primeiro[EMAIL].status == "pendente"

    novo = b"%PDF treinamento revisado"
    (pasta / TREINO).write_bytes(novo)
    (pasta / "REUNIAO 28dez.txt").write_bytes(b"nova reuniao")
    (pasta / "planilha solta.xlsx").unlink()
    segundo = rodar(v1)
    itens = _itens(segundo)
    assert (itens[TREINO].status, itens[TREINO].novidade) == ("pendente", "alterado")
    assert itens[TREINO].motivo == "última carga: v1"
    assert itens["REUNIAO 28dez.txt"].novidade == "novo"
    assert itens["Proposta tecnica Rev3.pdf"].novidade == "sem_mudanca"
    assert segundo.removidos == ["planilha solta.xlsx"]
    texto = resumo(segundo)
    assert f"alterado: {TREINO}" in texto
    assert "removido: planilha solta.xlsx" in texto
    assert "Pendentes de carga:" in texto
    assert f"\n  {TREINO} [fonte_normativa] (última carga: v1)" in texto

    # cada ambiente tem o seu manifesto, e a versão anterior não se perde nas rodadas seguintes,
    # nem na que ficou sem o grafo
    assert _itens(rodar({}, "staging"))[TREINO].motivo is None
    rodar(None)
    assert _itens(rodar(v1))[TREINO].motivo == "última carga: v1"
    depois = _itens(rodar({**v1, sha256_bytes(novo): "v2"}))[TREINO]
    assert (depois.status, depois.motivo) == ("carregado@v2", None)


def test_sem_acesso_ao_grafo_o_manifesto_diz_que_nao_sabe(pasta: Path, tmp_path: Path) -> None:
    m = gerar_manifesto(pasta, tmp_path / "data", "development", _grafo(None))
    itens = _itens(m)
    assert (itens[TREINO].status, itens[TREINO].motivo) == (
        "desconhecido",
        "sem acesso ao grafo de development",
    )
    assert itens["REUNIAO 21dez.txt"].status == "ignorado"  # este nunca depende do grafo
    texto = resumo(m)
    assert "Pendentes de carga:" not in texto
    assert "Não se sabe se já foram carregados:" in texto
    assert f"  {TREINO} [fonte_normativa] (sem acesso ao grafo de development)" in texto


def _cli(pasta: Path, data: Path, *opcoes: str) -> int:
    return main(["manifesto", "--knowledge-dir", str(pasta), "--data-dir", str(data), *opcoes])


@pytest.mark.parametrize(
    "resposta",
    [
        PlanoInvalidoError("carga falhou (1): SEGREDO no stderr"),
        OSError("sem rede"),
        subprocess.TimeoutExpired("ssh", 600),
        json.JSONDecodeError("cortado", '{"resultados": SEGREDO', 15),
        {"resultados": {}},
        {"resultados": {"cargas": [{"versao": "g1-1"}]}},
        {"resultados": {"cargas": None}},
    ],
)
def test_falha_ou_resposta_invalida_do_grafo_e_falta_de_acesso(
    pasta: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    resposta: Exception | dict[str, Any],
) -> None:
    def responder(plano: dict[str, Any], ambiente: str) -> dict[str, Any]:
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    monkeypatch.setattr(manifesto, "executar_no_railway", responder)
    with structlog.testing.capture_logs() as logs:
        assert _cli(pasta, tmp_path / "data") == 0
    saida = json.loads(capsys.readouterr().out)
    assert (saida["pendentes"], saida["sem_estado"]) == ([], [EMAIL, TREINO, DECLARACAO])
    (aviso,) = [x for x in logs if x["event"] == "manifesto_sem_grafo"]
    assert aviso["ambiente"] == "development"
    assert "SEGREDO" not in str(aviso)  # do erro remoto, o log só leva o tipo


def test_cli_salva_em_cache_e_imprime_resumo(
    pasta: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    railway: list[dict[str, Any]],
) -> None:
    data = tmp_path / "data"
    assert _cli(pasta, data, "--resumo") == 0
    assert (data / "cache" / "manifesto-development.json").exists()
    texto = capsys.readouterr().out
    assert texto.startswith("Manifesto da pasta de conhecimento: 10 arquivos")
    assert "Situação em development: carregado 1, ignorado 7, pendente 2" in texto
    # só leitura, no ambiente pedido, e só com o hash do que é carregável
    (plano,) = railway
    assert (plano["ambiente"], plano["modo"]) == ("development", "consulta")
    (consulta,) = plano["consultas"]
    carregaveis = [EMAIL, TREINO, DECLARACAO]
    assert consulta["params"] == {"hashes": [sha256_bytes(ARQUIVOS[c]) for c in carregaveis]}
    assert _cli(pasta, data) == 0
    saida = json.loads(capsys.readouterr().out)
    assert (saida["pendentes"], saida["sem_estado"]) == ([EMAIL, DECLARACAO], [])


def test_credencial_transcricao_e_declaracao_real_nunca_sao_lidas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raiz = tmp_path / "conhecimento do projeto"
    arquivos = {
        "conhecimento/credentials.json": b'{"token": "ficticio"}',
        "conhecimento/Reuni\u00f5es/28dez.txt": b"transcricao ficticia",
        "declara\u00e7\u00f5es n\u00e3o anonimizadas/ir.pdf": b"%PDF real ficticio",
        "a_anonimizar/D02.pdf": b"%PDF real ficticio",
        "declaracoes_anonimizadas/D01.pdf": b"%PDF anonimizada",
    }
    for rel, conteudo in arquivos.items():
        (raiz / rel).parent.mkdir(parents=True, exist_ok=True)
        (raiz / rel).write_bytes(conteudo)
    lidos: list[str] = []
    original = Path.read_bytes

    def espiao(self: Path) -> bytes:
        lidos.append(self.name)
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", espiao)
    itens = _itens(gerar_manifesto(raiz, tmp_path / "data", "development", _grafo({})))
    assert lidos == ["D01.pdf"]
    for rel in list(arquivos)[:4]:
        item = itens[rel]
        assert (item.status, item.sha256) == ("ignorado", None), rel
        assert item.motivo, rel
    assert itens["declaracoes_anonimizadas/D01.pdf"].status == "pendente"


@pytest.mark.parametrize("raiz", ["inexistente", "", "   "])
def test_raiz_invalida_falha_e_preserva_o_manifesto(
    pasta: Path, tmp_path: Path, raiz: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    assert main(["manifesto", "--knowledge-dir", str(pasta), "--data-dir", str(data)]) == 0
    antes = (data / "cache" / "manifesto-development.json").read_text(encoding="utf-8")
    alvo = str(tmp_path / raiz) if raiz == "inexistente" else raiz
    monkeypatch.chdir(pasta)  # raiz vazia nunca pode virar "." e varrer o diretório atual
    with pytest.raises(SystemExit) as erro:
        main(["manifesto", "--knowledge-dir", alvo, "--data-dir", str(data)])
    assert erro.value.code not in (0, None)
    assert (data / "cache" / "manifesto-development.json").read_text(encoding="utf-8") == antes


def test_knowledge_dir_vazio_no_ambiente_falha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KNOWLEDGE_DIR", "")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as erro:
        main(["manifesto", "--data-dir", str(tmp_path / "data")])
    assert erro.value.code not in (0, None)
    assert not (tmp_path / "data").exists()


def test_raiz_sem_arquivos_nao_apaga_o_inventario(pasta: Path, tmp_path: Path) -> None:
    data = tmp_path / "data"
    assert main(["manifesto", "--knowledge-dir", str(pasta), "--data-dir", str(data)]) == 0
    antes = (data / "cache" / "manifesto-development.json").read_text(encoding="utf-8")
    vazia = tmp_path / "vazia"
    vazia.mkdir()
    with pytest.raises(SystemExit, match="sem arquivos"):
        main(["manifesto", "--knowledge-dir", str(vazia), "--data-dir", str(data)])
    assert (data / "cache" / "manifesto-development.json").read_text(encoding="utf-8") == antes
