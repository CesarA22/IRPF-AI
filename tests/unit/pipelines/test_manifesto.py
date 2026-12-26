from __future__ import annotations

from pathlib import Path

import pytest

from irpf_ai.pipelines.__main__ import main
from irpf_ai.pipelines.comum import agora, sha256_bytes
from irpf_ai.pipelines.manifesto import (
    RegistroCarga,
    classificar,
    gerar_manifesto,
    registrar_carga,
    resumo,
    salvar_manifesto,
)

ARQUIVOS = {
    "conhecimento/Treinamento DIRPF 2026 - Rev.pptx.pdf": b"%PDF treinamento",
    "REUNIAO 21dez.txt": b"transcricao ficticia",
    "Neo4j-0a1b2c3d-Created-2026-01-01.txt": b"NEO4J_PASSWORD=ficticia",
    "Proposta tecnica Rev3.pdf": b"%PDF proposta",
    "casos/E-mail dividendos 2025.eml": b"From: ficticio",
    "declaracoes_anonimizadas/D01.pdf": b"%PDF declaracao",
    "planilha solta.xlsx": b"xlsx",
    ".oculto/segredo.txt": b"nao listar",
    "~$temporario.docx": b"lock do office",
}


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
    m = gerar_manifesto(pasta, tmp_path / "data")
    itens = {i.caminho: i for i in m.itens}

    assert set(itens) == {k for k in ARQUIVOS if not k.startswith((".", "~$"))}
    assert "Neo4j-0a1b2c3d-Created-2026-01-01.txt" not in lidos
    assert "REUNIAO 21dez.txt" not in lidos
    cred = itens["Neo4j-0a1b2c3d-Created-2026-01-01.txt"]
    assert (cred.status, cred.sha256) == ("ignorado", None)
    assert itens["REUNIAO 21dez.txt"].status == "ignorado"
    assert itens["Proposta tecnica Rev3.pdf"].status == "ignorado"
    assert itens["planilha solta.xlsx"].motivo is not None
    treino = itens["conhecimento/Treinamento DIRPF 2026 - Rev.pptx.pdf"]
    assert (treino.status, treino.tipo, treino.novidade) == ("pendente", "pdf", "novo")
    assert treino.sha256 == sha256_bytes(
        ARQUIVOS["conhecimento/Treinamento DIRPF 2026 - Rev.pptx.pdf"]
    )
    assert itens["casos/E-mail dividendos 2025.eml"].status == "pendente"
    assert itens["declaracoes_anonimizadas/D01.pdf"].status == "pendente"


def test_carga_registrada_novo_alterado_e_removido(pasta: Path, tmp_path: Path) -> None:
    data = tmp_path / "data"
    rel = "conhecimento/Treinamento DIRPF 2026 - Rev.pptx.pdf"
    registrar_carga(
        data,
        [
            RegistroCarga(
                caminho=rel,
                sha256=sha256_bytes(ARQUIVOS[rel]),
                versao_carga="v1",
                carregado_em=agora(),
            )
        ],
    )
    primeiro = gerar_manifesto(pasta, data)
    assert next(i for i in primeiro.itens if i.caminho == rel).status == "carregado@v1"
    salvar_manifesto(data, primeiro)

    (pasta / rel).write_bytes(b"%PDF treinamento revisado")
    (pasta / "REUNIAO 28dez.txt").write_bytes(b"nova reuniao")
    (pasta / "planilha solta.xlsx").unlink()
    segundo = gerar_manifesto(pasta, data)
    itens = {i.caminho: i for i in segundo.itens}
    assert (itens[rel].status, itens[rel].novidade) == ("pendente", "alterado")
    assert itens[rel].motivo == "alterado desde a carga v1"
    assert itens["REUNIAO 28dez.txt"].novidade == "novo"
    assert itens["Proposta tecnica Rev3.pdf"].novidade == "sem_mudanca"
    assert segundo.removidos == ["planilha solta.xlsx"]

    texto = resumo(segundo)
    assert "alterado: conhecimento/Treinamento DIRPF 2026 - Rev.pptx.pdf" in texto
    assert "removido: planilha solta.xlsx" in texto
    assert "Pendentes de carga:" in texto


def test_cli_salva_em_cache_e_imprime_resumo(
    pasta: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "data"
    argv = ["manifesto", "--knowledge-dir", str(pasta), "--data-dir", str(data), "--resumo"]
    assert main(argv) == 0
    assert (data / "cache" / "manifesto.json").exists()
    assert capsys.readouterr().out.startswith("Manifesto da pasta de conhecimento: 7 arquivos")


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
    itens = {i.caminho: i for i in gerar_manifesto(raiz, tmp_path / "data").itens}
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
    antes = (data / "cache" / "manifesto.json").read_text(encoding="utf-8")
    alvo = str(tmp_path / raiz) if raiz == "inexistente" else raiz
    monkeypatch.chdir(pasta)  # raiz vazia nunca pode virar "." e varrer o diretório atual
    with pytest.raises(SystemExit) as erro:
        main(["manifesto", "--knowledge-dir", alvo, "--data-dir", str(data)])
    assert erro.value.code not in (0, None)
    assert (data / "cache" / "manifesto.json").read_text(encoding="utf-8") == antes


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
    antes = (data / "cache" / "manifesto.json").read_text(encoding="utf-8")
    vazia = tmp_path / "vazia"
    vazia.mkdir()
    with pytest.raises(SystemExit, match="sem arquivos"):
        main(["manifesto", "--knowledge-dir", str(vazia), "--data-dir", str(data)])
    assert (data / "cache" / "manifesto.json").read_text(encoding="utf-8") == antes
