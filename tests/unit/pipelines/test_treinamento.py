from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from irpf_ai.llm import (
    FakeCall,
    FakeLLMGateway,
    LLMConfigError,
    LLMQuotaError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMRequestError,
    LLMTimeoutError,
    StructuredResult,
    load_prompt,
)
from irpf_ai.pipelines.extracao.treinamento import (
    PROMPT_VISAO,
    CacheLeituras,
    ConfigTreinamento,
    LeituraSlide,
    extrair_treinamento,
    ler_slides,
    localizar_arquivo,
)
from tests.unit.pipelines.apoio import pdf_de_slides, pdf_de_slides_com_print, slides_sinteticos

LEITURA = LeituraSlide(
    titulo="Bens e Direitos no programa",
    texto_visivel="Grupo 01 \u2013 Bens Imóveis",
    descricao="Tela da ficha Bens e Direitos.",
    itens=["Informar o custo de aquisição"],
)


def _fake(resposta: object = LEITURA) -> FakeLLMGateway:
    return FakeLLMGateway({PROMPT_VISAO[0]: resposta})  # type: ignore[dict-item]


@pytest.fixture
def pdf(tmp_path: Path) -> Path:
    destino = tmp_path / "conhecimento" / "Treinamento DIRPF 2026 - teste.pdf"
    destino.parent.mkdir()
    destino.write_bytes(slides_sinteticos())
    return destino


def test_so_slide_de_print_vai_para_visao(pdf: Path) -> None:
    slides = ler_slides(pdf.read_bytes(), ConfigTreinamento())
    assert [s.png is not None for s in slides] == [False, True, False]
    assert slides[1].area_imagem > 0.3
    assert slides[2].area_imagem == 0  # logo pequeno não conta


def test_extrai_com_visao_e_proveniencia(pdf: Path) -> None:
    gateway = _fake()
    prompt = load_prompt(*PROMPT_VISAO)
    unidades, rel = asyncio.run(
        extrair_treinamento(pdf, ConfigTreinamento(), gateway=gateway, prompt=prompt)
    )
    assert (rel.slides, rel.via_visao, rel.pendentes_visao) == (3, 1, 0)
    [chamada] = gateway.calls
    assert chamada.kind == "vision"
    assert (chamada.prompt_id, chamada.prompt_version) == PROMPT_VISAO
    assert chamada.variables["numero_slide"] == 2
    assert chamada.rendered is not None
    assert "<slide>" in chamada.rendered.user  # prompt renderizado de verdade pelo gateway
    assert chamada.cache is False  # leitura confidencial nunca vai para o Redis do gateway
    [imagem] = chamada.images
    assert (imagem.mime, imagem.detail) == ("image/png", "high")
    assert imagem.data.startswith(b"\x89PNG")
    s2 = unidades[1]
    assert s2.id == "cp:treinamento-dirpf-2026:s02"
    assert s2.fonte_id == "cp:manual-interno"
    assert s2.slide == 2
    assert s2.metodo == "pdf_texto+visao"
    assert s2.titulo == "Bens e Direitos no programa"
    assert "Ficha Bens e Direitos" in s2.texto
    assert "Grupo 01 \u2013 Bens Imóveis" in s2.texto
    assert "- Informar o custo de aquisição" in s2.texto
    assert unidades[0].metodo == "pdf_texto"
    assert unidades[0].titulo == "Regras gerais"
    assert len({u.hash_origem for u in unidades}) == 1


def test_sem_gateway_ou_com_falha_transitoria_slide_fica_pendente(pdf: Path) -> None:
    unidades, rel = asyncio.run(extrair_treinamento(pdf, ConfigTreinamento()))
    assert rel.pendentes_visao == 1
    assert unidades[1].pendente_visao
    assert unidades[1].metodo == "pdf_texto"

    gateway = _fake(LLMTimeoutError("simulado"))
    cfg = ConfigTreinamento(espera_retentativa_s=0)
    unidades, rel = asyncio.run(
        extrair_treinamento(pdf, cfg, gateway=gateway, prompt=load_prompt(*PROMPT_VISAO))
    )
    assert rel.falhas_visao == [2]
    assert unidades[1].pendente_visao


def test_erro_de_configuracao_aborta_em_vez_de_marcar_pendente(pdf: Path) -> None:
    """Modelo ausente não é transitório: marcar 32 slides pendentes esconderia o problema."""
    gateway = _fake(LLMConfigError("OPENAI_MODEL_VISION ausente"))
    with pytest.raises(LLMConfigError):
        asyncio.run(
            extrair_treinamento(
                pdf, ConfigTreinamento(), gateway=gateway, prompt=load_prompt(*PROMPT_VISAO)
            )
        )


def test_gateway_sem_prompt_e_erro(pdf: Path) -> None:
    with pytest.raises(ValueError, match="prompt"):
        asyncio.run(extrair_treinamento(pdf, ConfigTreinamento(), gateway=_fake()))


def test_localiza_arquivo_pelo_padrao(pdf: Path, tmp_path: Path) -> None:
    assert localizar_arquivo(tmp_path, ConfigTreinamento()) == pdf
    with pytest.raises(FileNotFoundError):
        localizar_arquivo(tmp_path / "vazio", ConfigTreinamento())


def test_prompt_de_visao_carrega_pelo_gateway() -> None:
    prompt = load_prompt(*PROMPT_VISAO)
    assert prompt.placeholders == {"numero_slide", "texto_slide"}


def test_limita_chamadas_de_visao_simultaneas(tmp_path: Path) -> None:
    class GatewayLento(FakeLLMGateway):
        em_voo = 0
        pico = 0

        async def vision(self, **kwargs: object) -> StructuredResult[LeituraSlide]:  # type: ignore[override]
            GatewayLento.em_voo += 1
            GatewayLento.pico = max(GatewayLento.pico, GatewayLento.em_voo)
            await asyncio.sleep(0.01)
            GatewayLento.em_voo -= 1
            return await super().vision(**kwargs)  # type: ignore[arg-type]

    def responder(_chamada: FakeCall) -> LeituraSlide:
        return LEITURA

    arquivo = tmp_path / "t.pdf"
    arquivo.write_bytes(pdf_de_slides_com_print(6))
    gateway = GatewayLento({PROMPT_VISAO[0]: responder})
    cfg = ConfigTreinamento(max_visao_simultanea=2)
    _, rel = asyncio.run(
        extrair_treinamento(arquivo, cfg, gateway=gateway, prompt=load_prompt(*PROMPT_VISAO))
    )
    assert rel.via_visao == 6
    assert GatewayLento.pico == 2


def test_transcricao_nao_repete_linhas_do_texto_nativo(pdf: Path) -> None:
    repetida = LEITURA.model_copy(
        update={"texto_visivel": "Ficha Bens e Direitos\nGrupo 01 \u2013 Bens Imóveis"}
    )
    unidades, _ = asyncio.run(
        extrair_treinamento(
            pdf, ConfigTreinamento(), gateway=_fake(repetida), prompt=load_prompt(*PROMPT_VISAO)
        )
    )
    linhas = unidades[1].texto.splitlines()
    assert linhas.count("Ficha Bens e Direitos") == 1
    assert "Grupo 01 \u2013 Bens Imóveis" in linhas


def test_leituras_ficam_em_cache_e_reexecucao_nao_paga_de_novo(pdf: Path, tmp_path: Path) -> None:
    cache = CacheLeituras(tmp_path / "cache-visao")
    prompt = load_prompt(*PROMPT_VISAO)
    primeiro = _fake()
    asyncio.run(
        extrair_treinamento(
            pdf, ConfigTreinamento(), gateway=primeiro, prompt=prompt, cache=cache, modelo="m1"
        )
    )
    assert len(primeiro.calls) == 1

    # reexecução com o modelo fora do ar: a leitura vem do cache e nada vira pendente
    fora = _fake(LLMRateLimitError("simulado"))
    cfg = ConfigTreinamento(espera_retentativa_s=0)
    unidades, rel = asyncio.run(
        extrair_treinamento(pdf, cfg, gateway=fora, prompt=prompt, cache=cache, modelo="m1")
    )
    assert fora.calls == []
    assert (rel.via_visao, rel.leituras_em_cache, rel.pendentes_visao) == (1, 1, 0)
    assert unidades[1].metodo == "pdf_texto+visao"

    # sem gateway (--sem-visao) o cache também serve; modelo diferente não reaproveita
    _, rel = asyncio.run(extrair_treinamento(pdf, ConfigTreinamento(), prompt=prompt, cache=cache))
    assert rel.via_visao == 1
    outro = _fake()
    asyncio.run(
        extrair_treinamento(
            pdf, ConfigTreinamento(), gateway=outro, prompt=prompt, cache=cache, modelo="m2"
        )
    )
    assert len(outro.calls) == 1


def test_falha_transitoria_tem_segunda_tentativa(pdf: Path) -> None:
    tentativas: list[int] = []

    def instavel(_chamada: FakeCall) -> LeituraSlide | Exception:
        tentativas.append(1)
        return LLMRateLimitError("429") if len(tentativas) == 1 else LEITURA

    gateway = FakeLLMGateway({PROMPT_VISAO[0]: instavel})
    cfg = ConfigTreinamento(espera_retentativa_s=0)
    _, rel = asyncio.run(
        extrair_treinamento(pdf, cfg, gateway=gateway, prompt=load_prompt(*PROMPT_VISAO))
    )
    assert len(tentativas) == 2
    assert (rel.via_visao, rel.falhas_visao, rel.pendentes_visao) == (1, [], 0)


# ---------------------------------------------------- review 6448643043 do #31 (Lince)

CPF_FICTICIO = "529.982.247-25"  # CPF sintético de exemplo (DV válido), não é de ninguém
DIGITOS_CPF = "52998224725"


def _arquivo(tmp_path: Path, slides: list[tuple[str | None, bool]]) -> Path:
    destino = tmp_path / "t.pdf"
    destino.write_bytes(pdf_de_slides(slides))
    return destino


def _sem_cpf(texto: str) -> bool:
    return CPF_FICTICIO not in texto and DIGITOS_CPF not in texto.replace(".", "").replace("-", "")


def test_identificador_no_texto_nativo_e_mascarado_e_print_nao_vai_ao_modelo(
    tmp_path: Path,
) -> None:
    arquivo = _arquivo(
        tmp_path, [(f"Informe do cliente CPF {CPF_FICTICIO}", True), (f"CPF {CPF_FICTICIO}", False)]
    )
    gateway = _fake()
    unidades, rel = asyncio.run(
        extrair_treinamento(
            arquivo, ConfigTreinamento(), gateway=gateway, prompt=load_prompt(*PROMPT_VISAO)
        )
    )
    assert gateway.calls == []  # o PNG não tratado não sai
    assert rel.revisao_identificador == [1]
    assert all(_sem_cpf(u.texto) and _sem_cpf(u.titulo) for u in unidades)
    s1 = unidades[0]
    assert (s1.pendente_visao, s1.motivo_pendencia) == (True, "identificador_no_slide")
    assert "<cpf>" in s1.texto


def test_leitura_do_modelo_e_cache_sao_mascarados(tmp_path: Path) -> None:
    vazada = LEITURA.model_copy(
        update={"texto_visivel": f"Titular CPF {CPF_FICTICIO}", "itens": [f"CPF {CPF_FICTICIO}"]}
    )
    cache = CacheLeituras(tmp_path / "cache")
    arquivo = _arquivo(tmp_path, [("Ficha Bens e Direitos", True)])
    prompt = load_prompt(*PROMPT_VISAO)
    unidades, _ = asyncio.run(
        extrair_treinamento(
            arquivo, ConfigTreinamento(), gateway=_fake(vazada), prompt=prompt, cache=cache
        )
    )
    assert _sem_cpf(unidades[0].texto)
    for registro in (tmp_path / "cache").glob("*.json"):
        assert _sem_cpf(registro.read_text(encoding="utf-8"))
    # cache antigo, gravado sem máscara: mascarado ao reaproveitar
    [registro] = list((tmp_path / "cache").glob("*.json"))
    registro.write_text(
        registro.read_text(encoding="utf-8").replace("<cpf>", CPF_FICTICIO), encoding="utf-8"
    )
    unidades, rel = asyncio.run(
        extrair_treinamento(arquivo, ConfigTreinamento(), prompt=prompt, cache=cache)
    )
    assert rel.leituras_em_cache == 1
    assert _sem_cpf(unidades[0].texto)


def test_cache_invalido_vira_miss_sem_vazar_conteudo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cache = CacheLeituras(tmp_path / "cache")
    arquivo = _arquivo(tmp_path, [("Ficha", True)])
    prompt = load_prompt(*PROMPT_VISAO)
    asyncio.run(
        extrair_treinamento(
            arquivo, ConfigTreinamento(), gateway=_fake(), prompt=prompt, cache=cache
        )
    )
    [registro] = list((tmp_path / "cache").glob("*.json"))
    registro.write_text(
        '{"modelo": "m", "leitura": {"titulo": "MARCADOR-SECRETO"}}', encoding="utf-8"
    )
    gateway = _fake()
    _, rel = asyncio.run(
        extrair_treinamento(
            arquivo, ConfigTreinamento(), gateway=gateway, prompt=prompt, cache=cache
        )
    )
    assert (rel.via_visao, rel.leituras_em_cache, len(gateway.calls)) == (1, 0, 1)
    saida = capsys.readouterr()
    assert "MARCADOR-SECRETO" not in saida.out + saida.err


def test_pagina_so_com_imagem_vira_unidade_pendente(tmp_path: Path) -> None:
    arquivo = _arquivo(tmp_path, [(None, True)])
    for kwargs in (
        {},
        {"gateway": _fake(LLMTimeoutError("persistente")), "prompt": load_prompt(*PROMPT_VISAO)},
    ):
        cfg = ConfigTreinamento(espera_retentativa_s=0)
        unidades, rel = asyncio.run(extrair_treinamento(arquivo, cfg, **kwargs))  # type: ignore[arg-type]
        assert rel.pendentes_visao == 1
        [u] = unidades
        assert (u.id, u.pagina, u.slide, u.texto) == ("cp:treinamento-dirpf-2026:s01", 1, 1, "")
        assert u.pendente_visao
        assert u.hash_origem
        assert u.capturado_em


@pytest.mark.parametrize("erro", [LLMRequestError("400"), LLMRefusalError("recusa")])
def test_erro_definitivo_nao_e_repetido(tmp_path: Path, erro: Exception) -> None:
    arquivo = _arquivo(tmp_path, [("Tela 1", True), ("Tela 2", True)])
    gateway = _fake(erro)
    cfg = ConfigTreinamento(espera_retentativa_s=0)
    _, rel = asyncio.run(
        extrair_treinamento(arquivo, cfg, gateway=gateway, prompt=load_prompt(*PROMPT_VISAO))
    )
    assert len(gateway.calls) == 2  # uma por slide, sem segunda rodada
    assert rel.falhas_visao == [1, 2]


def test_erro_inesperado_propaga(tmp_path: Path) -> None:
    arquivo = _arquivo(tmp_path, [("Tela 1", True)])
    with pytest.raises(RuntimeError, match="inesperado"):
        asyncio.run(
            extrair_treinamento(
                arquivo,
                ConfigTreinamento(espera_retentativa_s=0),
                gateway=_fake(RuntimeError("inesperado")),
                prompt=load_prompt(*PROMPT_VISAO),
            )
        )


def test_cota_esgotada_para_o_lote_sem_iniciar_a_fila(tmp_path: Path) -> None:
    arquivo = tmp_path / "t.pdf"
    arquivo.write_bytes(pdf_de_slides_com_print(6))
    gateway = _fake(LLMQuotaError("insufficient_quota"))
    cfg = ConfigTreinamento(max_visao_simultanea=2, espera_retentativa_s=0)
    with pytest.raises(LLMQuotaError):
        asyncio.run(
            extrair_treinamento(arquivo, cfg, gateway=gateway, prompt=load_prompt(*PROMPT_VISAO))
        )
    assert len(gateway.calls) <= cfg.max_visao_simultanea


def test_cota_esgotada_informa_os_prints_sem_leitura_persistida(tmp_path: Path) -> None:
    """Critério do #32: abortar na hora, sem parcial, e informar quantos ficaram pendentes."""
    from irpf_ai.pipelines.extracao.treinamento import CotaEsgotadaError

    arquivo = tmp_path / "t.pdf"
    arquivo.write_bytes(pdf_de_slides([(f"Tela {i}", True) for i in range(6)]))
    cache = CacheLeituras(tmp_path / "cache")
    prompt = load_prompt(*PROMPT_VISAO)
    # 2 hits de cache (slides 1 e 2 lidos antes)
    from irpf_ai.pipelines.extracao.treinamento import ler_slides as _ler

    for s in _ler(arquivo.read_bytes(), ConfigTreinamento())[:2]:
        assert s.png is not None
        cache.gravar(CacheLeituras.chave(s.png, prompt), "m", LEITURA)

    chamadas: list[int] = []

    def primeira_ok(_c: FakeCall) -> LeituraSlide | Exception:
        chamadas.append(1)
        return LEITURA if len(chamadas) == 1 else LLMQuotaError("insufficient_quota")

    gateway = FakeLLMGateway({PROMPT_VISAO[0]: primeira_ok})
    cfg = ConfigTreinamento(max_visao_simultanea=2, espera_retentativa_s=0)
    with pytest.raises(CotaEsgotadaError) as erro:
        asyncio.run(
            extrair_treinamento(
                arquivo, cfg, gateway=gateway, prompt=prompt, cache=cache, modelo="m"
            )
        )
    # 6 prints - 2 hits - 1 lido antes da cota (persistido) = 3 pendentes
    assert erro.value.pendentes == 3
    assert len(list((tmp_path / "cache").glob("*.json"))) == 3
    assert len(chamadas) <= cfg.max_visao_simultanea
