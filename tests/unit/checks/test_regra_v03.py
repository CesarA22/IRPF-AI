"""V03 (#132): DARFs sem comprovante, com o leitor falso (contrato do ADR 0010)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, LiteralString

import pytest

from irpf_ai.checks.verificador.regras.v03 import V03

RELACAO = "r" * 64


def _esperado(n: int, **kw: Any) -> dict[str, Any]:
    base = {"id": f"D/documento/rel/linha-{n:02d}", "codigo": "0190", "periodo": "2026-05",
            "valor": "1830.0", "data": "2026-06-30", "relacao": RELACAO}  # fmt: skip
    return {**base, **kw}


def _comprovante(n: int, **kw: Any) -> dict[str, Any]:
    base = {"id": f"D/fato/darf-{n}", "codigo": "0190", "periodo": "2026-05", "valor": "1830.00",
            "data": "2026-06-30", "tipo": "TD-DARF", "hash": f"{n}" * 64}  # fmt: skip
    return {**base, **kw}


class _Leitor:
    def __init__(
        self,
        esperados: list[dict[str, Any]],
        recebidos: list[dict[str, Any]],
        *,
        codigos: tuple[str, ...] = ("0190", "0246", "4600", "6015"),
        status: tuple[str, str] = ("aprovado", "aprovado"),
        ancora: list[list[str]] | None = None,
        status_verificacao: str = "aprovado",
    ) -> None:
        self.linha = {
            "codigos": list(codigos),
            "status_verificacao": status_verificacao,
            "ancora": [["aprovado", "aprovado"]] if ancora is None else ancora,
            "confrontados": [{"tipo": "TD-DARF", "status": list(status)}],
            "esperados": esperados,
            "recebidos": recebidos,
        }

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Any]:
        return [self.linha]


async def _avaliar(esperados: list[Any], recebidos: list[Any], **kw: Any) -> list[Any]:
    return await V03().avaliar(_Leitor(esperados, recebidos, **kw), "D")


async def test_linha_com_comprovante_nao_tem_achado() -> None:
    assert await _avaliar([_esperado(1)], [_comprovante(1)]) == []


async def test_linha_sem_comprovante_e_pendente() -> None:
    (a,) = await _avaliar([_esperado(1)], [])
    assert (a.situacao, a.alvo) == ("pendente", "FatoFiscal:D/documento/rel/linha-01")
    assert a.documentos == (f"Documento:{RELACAO}",)
    assert a.refs == ("TipoDocumento:TD-DARF",)
    assert a.status_grafo1 == ("aprovado",)


async def test_valor_diferente_nao_casa_e_codigo_ou_periodo_diferente_e_redarf() -> None:
    (a,) = await _avaliar([_esperado(1)], [_comprovante(1, valor="1830.02")])
    assert a.situacao == "pendente"
    for diferente in ({"periodo": "2026-06"}, {"codigo": "0246"}):
        # o MESMO pagamento (valor e data) com outro código ou período: REDARF, é da V10
        assert await _avaliar([_esperado(1)], [_comprovante(1, **diferente)]) == [], diferente
        # outra data: não é o mesmo pagamento, continua pendente
        outro_dia = {**diferente, "data": "2026-07-01"}
        (a,) = await _avaliar([_esperado(1)], [_comprovante(1, **outro_dia)])
        assert a.situacao == "pendente", diferente
    # um centavo de tolerância, em Decimal
    assert await _avaliar([_esperado(1)], [_comprovante(1, valor="1830.01")]) == []


async def test_redarf_com_dois_candidatos_e_inconclusivo_e_aparece_no_conferir() -> None:
    from irpf_ai.checks.verificador.regras.v03 import conferir

    dois = [_comprovante(1, codigo="0246"), _comprovante(2, periodo="2026-04")]
    (a,) = await _avaliar([_esperado(1)], dois)
    assert a.situacao == "inconclusivo"  # nunca pendente: há comprovante possível
    um = await conferir(_Leitor([_esperado(1)], [_comprovante(1, codigo="0246")]), "D")
    assert um is not None
    (c,) = um.linhas
    assert (c.desfecho, [x.id for x in c.comprovantes]) == ("redarf", ["D/fato/darf-1"])
    # comprovante já usado no estágio 1 não serve ao REDARF de outra linha
    usado = await _avaliar([_esperado(1), _esperado(2, codigo="0246")], [_comprovante(1)])
    assert [(x.situacao, x.alvo.rsplit("/", 1)[1]) for x in usado] == [("pendente", "linha-02")]


async def test_pago_duas_vezes_a_guia_sem_comprovante_e_pendente() -> None:
    # SINT-CT-008: duas linhas, datas diferentes, um comprovante com a data da primeira
    linhas = [_esperado(1), _esperado(2, data="2026-04-10")]
    (a,) = await _avaliar(linhas, [_comprovante(1)])
    assert (a.situacao, a.alvo) == ("pendente", "FatoFiscal:D/documento/rel/linha-02")


async def test_linhas_iguais_inclusive_na_data_com_um_comprovante_sao_inconclusivas() -> None:
    # SINT-CT-004: não dá para saber de qual linha é o comprovante
    achados = await _avaliar([_esperado(1), _esperado(2)], [_comprovante(1)])
    assert [a.situacao for a in achados] == ["inconclusivo", "inconclusivo"]
    assert all(a.motivo for a in achados)
    assert all("FatoFiscal:D/fato/darf-1" in a.refs for a in achados)
    assert all(f"Documento:{'1' * 64}" in a.documentos for a in achados)


async def test_linhas_iguais_com_um_comprovante_para_cada_casam() -> None:
    assert await _avaliar([_esperado(1), _esperado(2)], [_comprovante(1), _comprovante(2)]) == []


async def test_codigo_fora_da_v03_nao_e_esperado() -> None:
    assert await _avaliar([_esperado(1, codigo="0211")], []) == []
    assert await _avaliar([_esperado(1)], [], codigos=("4600",)) == []


async def test_comprovante_de_tipo_fora_do_confronta_nao_conta() -> None:
    (a,) = await _avaliar([_esperado(1)], [_comprovante(1, tipo="TD-RELACAO-DARFS")])
    assert a.situacao == "pendente"


async def test_linha_sem_valor_e_inconclusiva() -> None:
    (a,) = await _avaliar([_esperado(1, valor=None)], [_comprovante(1)])
    assert a.situacao == "inconclusivo"
    assert a.motivo is not None


async def test_confronta_proposto_vai_no_status() -> None:
    (a,) = await _avaliar([_esperado(1)], [], status=("proposto", "aprovado"))
    assert a.status_grafo1 == ("aprovado", "proposto")


async def test_sem_v03_no_grafo_nao_ha_achado() -> None:
    class _Vazio(_Leitor):
        async def read(self, *_: Any, **__: Any) -> list[Any]:
            return []

    assert await V03().avaliar(_Vazio([], []), "D") == []


# ---------------------------------------------------------- rodada 1 do Lince (#156)


def _valores(*vs: str, base: str = "esperado") -> list[dict[str, Any]]:
    f = _esperado if base == "esperado" else _comprovante
    return [f(n, valor=v) for n, v in enumerate(vs, start=1)]


async def test_comprovante_compartilhado_pela_tolerancia_deixa_as_duas_inconclusivas() -> None:
    # 100,01 é compatível com 100,00 e com 100,02, mas cobre uma só
    for ordem in (("100.00", "100.02"), ("100.02", "100.00")):
        achados = await _avaliar(_valores(*ordem), _valores("100.01", base="comprovante"))
        assert [a.situacao for a in achados] == ["inconclusivo", "inconclusivo"], ordem


async def test_tolerancia_nao_e_transitiva() -> None:
    # 100,02 só é compatível com 100,01: só 100,00 fica pendente, nas duas ordens
    for ordem in (("100.00", "100.01"), ("100.01", "100.00")):
        achados = await _avaliar(_valores(*ordem), _valores("100.02", base="comprovante"))
        assert [(a.situacao, a.alvo) for a in achados] == [
            ("pendente", f"FatoFiscal:D/documento/rel/linha-0{ordem.index('100.00') + 1}")
        ], ordem


async def test_inconclusivo_cita_so_os_candidatos_restantes() -> None:
    linhas = [_esperado(1, data="2026-06-10"), _esperado(2, data="2026-06-20"),
              _esperado(3, data="2026-06-20"), _esperado(4, data="2026-06-30")]  # fmt: skip
    recebidos = [_comprovante(1, data="2026-06-10"), _comprovante(2, data="2026-06-20")]
    achados = await _avaliar(linhas, recebidos)
    situacoes = {a.alvo.rsplit("-", 1)[-1]: a for a in achados}
    # o do dia 10 casa; o do dia 20 cobre uma das duas linhas do dia 20 (empate); a do dia 30
    # fica de fora em toda solução ótima (a data desempata contra ela)
    assert sorted(situacoes) == ["02", "03", "04"]
    for n in ("02", "03"):
        assert situacoes[n].situacao == "inconclusivo"
        assert situacoes[n].refs == ("FatoFiscal:D/fato/darf-2",)  # o do dia 10 já casou
        assert situacoes[n].motivo is not None
        assert "datas" not in situacoes[n].motivo
    assert situacoes["04"].situacao == "pendente"


@pytest.mark.parametrize(
    ("ancora", "esperado"),
    [
        ([["proposto", "aprovado"]], ("aprovado", "proposto")),
        ([["aprovado", "proposto"]], ("aprovado", "proposto")),
        ([], ("aprovado", "proposto")),  # âncora ausente conta como proposta
    ],
)
async def test_ancora_da_relacao_vai_no_status(
    ancora: list[list[str]], esperado: tuple[str, ...]
) -> None:
    (a,) = await _avaliar([_esperado(1)], [], ancora=ancora)
    assert a.status_grafo1 == esperado


@pytest.mark.parametrize("ancora", [[["rejeitado", "aprovado"]], [["aprovado", "rejeitado"]]])
async def test_ancora_rejeitada_nao_aponta(ancora: list[list[str]]) -> None:
    assert await _avaliar([_esperado(1)], [], ancora=ancora) == []


@pytest.mark.parametrize(
    ("ancora", "destino"),
    [
        ([["aprovado", "aprovado"]], "apontamentos"),
        ([["proposto", "aprovado"]], "sinalizados"),
        ([["aprovado", "rejeitado"]], None),
    ],
)
async def test_motor_respeita_a_ancora_da_relacao(
    ancora: list[list[str]], destino: str | None
) -> None:
    from irpf_ai.checks.verificador.motor import rodar

    class _LeitorMotor(_Leitor):
        async def read(
            self,
            cypher: LiteralString,
            params: Mapping[str, Any] | None = None,
            *,
            timeout_s: float | None = None,
        ) -> list[Any]:
            if "RETURN d.id AS id" in cypher:
                return [{"id": "D", "ano_calendario": 2026}]
            if "MATCH (v:Verificacao" in cypher and "codigos_receita" not in cypher:
                return [{"codigo": "V03", "nome": "x", "tipo": "completude",
                         "status": "aprovado", "base_legal": [], "ano_inicio": None,
                         "ano_fim": None}]  # fmt: skip
            return [self.linha]

    async def aprovado(_leitor: Any, refs: list[str], _timeout_s: float) -> Mapping[str, str]:
        return dict.fromkeys(refs, "aprovado")

    relatorio = await rodar(
        _LeitorMotor([_esperado(1)], [], ancora=ancora),
        "D",
        regras={"V03": V03()},
        resolver=aprovado,
    )
    total = len(relatorio.apontamentos) + len(relatorio.sinalizados)
    if destino is None:
        assert total == 0  # rejeição nunca vira pendência
    else:
        assert len(getattr(relatorio, destino)) == 1
        assert total == 1


# ---------------------------------------------------------- rodada 2 do Lince (#156)


async def test_cobertura_maxima_vem_antes_da_data() -> None:
    # 100,00 (dia 10) e 100,02 (dia 20) contra 100,01 (dia 10) e 100,00 (dia 30): a única
    # cobertura completa é 100,00↔100,00 e 100,02↔100,01; a data não pode quebrá-la
    linhas = [_esperado(1, valor="100.00", data="2026-06-10"),
              _esperado(2, valor="100.02", data="2026-06-20")]  # fmt: skip
    recebidos = [_comprovante(1, valor="100.01", data="2026-06-10"),
                 _comprovante(2, valor="100.00", data="2026-06-30")]  # fmt: skip
    assert await _avaliar(linhas, recebidos) == []
    assert await _avaliar(list(reversed(linhas)), list(reversed(recebidos))) == []


async def test_tres_por_tres_em_que_a_gulosa_erra() -> None:
    # gulosa: 100,00→100,01, 100,02→100,03 e 100,04 sem par; o máximo cobre as três
    linhas = _valores("100.00", "100.02", "100.04")
    recebidos = _valores("100.01", "99.99", "100.03", base="comprovante")
    assert await _avaliar(linhas, recebidos) == []
    assert await _avaliar(list(reversed(linhas)), list(reversed(recebidos))) == []


async def test_data_desempata_so_entre_coberturas_maximas() -> None:
    # duas linhas compatíveis com um comprovante só: a da mesma data fica coberta
    linhas = [_esperado(1, data="2026-06-10"), _esperado(2, data="2026-06-25")]
    (a,) = await _avaliar(linhas, [_comprovante(1, data="2026-06-24")])
    assert (a.situacao, a.alvo) == ("pendente", "FatoFiscal:D/documento/rel/linha-01")


async def test_acima_do_limite_vale_so_a_cobertura_maxima() -> None:
    from irpf_ai.checks.verificador.regras.v03 import LIMITE

    linhas = [_esperado(n) for n in range(1, LIMITE + 2)]  # iguais, inclusive na data
    achados = await _avaliar(linhas, [_comprovante(1)])
    assert len(achados) == LIMITE + 1
    assert {a.situacao for a in achados} == {"inconclusivo"}


# ---------------------------------------------- #168: o limite com datas distintas (Lince)


def _dias(n: int) -> list[str]:
    return [f"2026-06-{d:02d}" for d in range(1, n + 1)]


async def test_no_limite_a_data_desempata_e_acima_dele_nao() -> None:
    from irpf_ai.checks.verificador.regras.v03 import LIMITE

    # linhas iguais no valor, cada uma num dia; um comprovante só, do dia 1
    no_limite = [_esperado(n, data=d) for n, d in enumerate(_dias(LIMITE), start=1)]
    achados = await _avaliar(no_limite, [_comprovante(1, data="2026-06-01")])
    # enumeração exata: a do dia 1 casa pela data, as outras ficam pendentes
    assert len(achados) == LIMITE - 1
    assert {a.situacao for a in achados} == {"pendente"}
    assert "FatoFiscal:D/documento/rel/linha-01" not in {a.alvo for a in achados}

    acima = [_esperado(n, data=d) for n, d in enumerate(_dias(LIMITE + 1), start=1)]
    achados = await _avaliar(acima, [_comprovante(1, data="2026-06-01")])
    # acima do limite a data não desempata: todas dependem da escolha
    assert len(achados) == LIMITE + 1
    assert {a.situacao for a in achados} == {"inconclusivo"}


# ------------------------------------- conferência por linha, para o checklist (#169, Coruja)


async def _conferir(esperados: list[Any], recebidos: list[Any], **kw: Any) -> Any:
    from irpf_ai.checks.verificador.regras.v03 import conferir

    return await conferir(_Leitor(esperados, recebidos, **kw), "D")


async def test_conferir_cita_o_comprovante_que_cobre_a_linha() -> None:
    a = await _conferir([_esperado(1), _esperado(2, valor="99.00")], [_comprovante(7)])
    coberta, pendente = a.linhas
    assert (coberta.desfecho, pendente.desfecho) == ("coberta", "pendente")
    assert coberta.documentos == (f"Documento:{'7' * 64}", f"Documento:{RELACAO}")
    assert pendente.documentos == (f"Documento:{RELACAO}",)


async def test_conferir_separa_o_codigo_fora_da_v03_e_a_linha_sem_valor() -> None:
    a = await _conferir([_esperado(1, codigo="0211"), _esperado(2, valor=None)], [])
    assert [c.desfecho for c in a.linhas] == ["fora_da_v03", "sem_valor"]


async def test_conferir_traz_o_status_da_verificacao_e_dos_tipos() -> None:
    a = await _conferir([_esperado(1)], [], status=("proposto", "aprovado"),
                        status_verificacao="proposto")  # fmt: skip
    assert (a.status_verificacao, a.status, a.tipos) == (
        "proposto",
        ("aprovado", "proposto"),
        ("TD-DARF",),
    )


@pytest.mark.parametrize(
    "kw",
    [{"ancora": [["rejeitado", "aprovado"]]}, {"status": ("rejeitado", "aprovado")}],
)
async def test_conferir_sem_avaliacao_e_none(kw: dict[str, Any]) -> None:
    class _SemTipo(_Leitor):
        def __init__(self, *a: Any, **k: Any) -> None:
            super().__init__(*a, **k)
            if k.get("status", ("",))[0] == "rejeitado":
                self.linha["confrontados"] = []  # a consulta tira o CONFRONTA rejeitado

    from irpf_ai.checks.verificador.regras.v03 import conferir

    assert await conferir(_SemTipo([_esperado(1)], [_comprovante(1)], **kw), "D") is None


async def test_conferir_acima_do_limite_tambem_cita_quem_cobre() -> None:
    from irpf_ai.checks.verificador.regras.v03 import LIMITE

    linhas = [_esperado(n, valor=f"{n}.00") for n in range(1, LIMITE + 2)]
    comprovantes = [_comprovante(n, valor=f"{n}.00") for n in range(1, LIMITE + 2)]
    a = await _conferir(linhas, comprovantes)
    assert {c.desfecho for c in a.linhas} == {"coberta"}
    assert all(len(c.comprovantes) == 1 for c in a.linhas)


async def test_ambiguidade_do_redarf_tem_texto_neutro_nos_dois_sentidos() -> None:
    # revisão do Coruja (#190, item 4): 1 linha e 2 candidatos REDARF (nenhum bate no código),
    # e 2 linhas para 1 candidato. A V03 se abstém sem afirmar o que confere.
    um_dois = await _avaliar(
        [_esperado(1, codigo="0246")], [_comprovante(1), _comprovante(2, codigo="4600")]
    )
    dois_um = await _avaliar(
        [_esperado(1, codigo="0246"), _esperado(2, codigo="4600")], [_comprovante(1)]
    )
    for achados in (um_dois, dois_um):
        assert achados
        for a in achados:
            assert a.situacao == "inconclusivo"
            assert "código, período e valor" not in a.explicacao
            assert "faltam" not in (a.motivo or "")


def test_versao_da_v03_muda_com_o_redarf() -> None:
    assert V03.versao == "v03-0.4"  # contrato.py: a versão muda quando muda o que aponta


def test_checklist_nao_promete_apontamento_da_v10() -> None:
    from irpf_ai.agents.orquestrador import checklist

    situacao, motivo = checklist.DESFECHO_V03["redarf"]
    assert situacao == "recebido"
    assert motivo is not None
    assert "aponta" not in motivo
