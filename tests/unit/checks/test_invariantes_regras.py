"""Invariantes ENTRE as regras do Verificador (#132), conferidas no CI.

- (a) A V03 e a V10 casam a relação de DARFs do e-CAC com os comprovantes dos tipos que cada
  uma CONFRONTA (``regras.darfs``). É isso que impede um alvo de cair nas duas: a linha sem
  comprovante é da V03; a coberta ou REDARF, da V10. Se os CONFRONTA de comprovantes
  divergirem no seed, uma linha pode ficar "sem comprovante" numa e "coberta" na outra.
- (b) Nenhum alvo aparece em duas regras. A integração (``test_regras_ecac``) roda todas as
  regras registradas sobre os 8 SINT-CT com ``alvos_repetidos``; aqui, a função é conferida
  com achados falsos, inclusive a ÚNICA exceção (decisão do Maestro na #132).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from irpf_ai.checks.verificador.contrato import Achado
from irpf_ai.checks.verificador.regras import v03, v10
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed

# A ÚNICA exceção (#132, decisão do Maestro): o item pode estar na V02 ou na V04 e também na
# V11 SÓ quando o achado da V02/V04 é INCONCLUSIVO com o motivo de período que remete à V11
# (``regras.exigencias``: "documento do tipo exigido ... outro ano-calendário ...: o período é
# da V11"). A V02/V04 diz que não pode conferir a completude do ano; a V11 aponta o período.
# Qualquer outra repetição falha: V03 com V10, e V02/V04 com V11 com outra situação ou motivo.
COM_A_V11 = frozenset({"V02", "V04"})
PERIODO_DA_V11 = "o período é da V11"


def _excecao(por_regra: Mapping[str, Achado]) -> bool:
    regras = set(por_regra)
    if len(regras) != 2 or "V11" not in regras or not (regras - {"V11"}) <= COM_A_V11:
        return False
    (outra,) = regras - {"V11"}
    a = por_regra[outra]
    return a.situacao == "inconclusivo" and PERIODO_DA_V11 in (a.motivo or "")


def alvos_repetidos(
    achados: Mapping[str, Sequence[Achado]],
) -> dict[str, list[str]]:
    """``{regra: achados}`` de UM dossiê → ``{alvo: regras}`` dos alvos em mais de uma regra,
    fora a exceção acima. Vazio é o esperado."""
    por_alvo: dict[str, dict[str, Achado]] = {}
    for regra, lista in achados.items():
        for a in lista:
            por_alvo.setdefault(a.alvo, {})[regra] = a
    return {
        alvo: sorted(por_regra)
        for alvo, por_regra in sorted(por_alvo.items())
        if len(por_regra) > 1 and not _excecao(por_regra)
    }


# ------------------------------------------------------------------------------- (a)


def test_v03_e_v10_confrontam_os_mesmos_comprovantes_no_seed() -> None:
    seed = {v.codigo: v for v in carregar_seed(DIR_PADRAO).verificacoes}
    assert v03.RELACAO == v10.RELACAO  # a mesma âncora (a relação de DARFs do e-CAC)
    for codigo in ("V03", "V10"):
        assert v03.RELACAO in seed[codigo].confronta, f"{codigo} sem a âncora"
    comprovantes = {c: set(seed[c].confronta) - {v03.RELACAO} for c in ("V03", "V10")}
    assert comprovantes["V03"], "a V03 precisa confrontar algum comprovante"
    assert comprovantes["V03"] == comprovantes["V10"]


# ------------------------------------------------------------------------------- (b)


def _achado(regra: str, alvo: str, situacao: str = "pendente", motivo: str | None = None) -> Achado:
    return Achado(verificacao=regra, alvo=alvo, situacao=situacao,  # type: ignore[arg-type]
                  explicacao="sintético", motivo=motivo)  # fmt: skip


ITEM = "ItemPatrimonial:D/acoes"
LINHA = "FatoFiscal:D/documento/rel/linha-01"
MOTIVO_V04 = "documento do tipo exigido só com outro ano-calendário: o período é da V11"


def test_alvo_em_regras_diferentes_e_apontado() -> None:
    v03_e_v10 = {"V03": [_achado("V03", LINHA)], "V10": [_achado("V10", LINHA, "divergente")]}
    assert alvos_repetidos(v03_e_v10) == {LINHA: ["V03", "V10"]}
    assert alvos_repetidos({"V03": [_achado("V03", LINHA)], "V10": []}) == {}


def test_a_excecao_vale_so_para_o_inconclusivo_de_periodo_da_v02_ou_v04_com_a_v11() -> None:
    v11 = _achado("V11", ITEM, "divergente")
    for regra in ("V02", "V04"):
        ok = {regra: [_achado(regra, ITEM, "inconclusivo", MOTIVO_V04)], "V11": [v11]}
        assert alvos_repetidos(ok) == {}
        pendente = {regra: [_achado(regra, ITEM)], "V11": [v11]}
        assert alvos_repetidos(pendente) == {ITEM: [regra, "V11"]}
        outro_motivo = {
            regra: [_achado(regra, ITEM, "inconclusivo", "dossiê sem ano-calendário")],
            "V11": [v11],
        }
        assert alvos_repetidos(outro_motivo) == {ITEM: [regra, "V11"]}
    # a exceção é de um par: com uma terceira regra, ou fora da V11, a repetição aparece
    tres = {"V02": [_achado("V02", ITEM, "inconclusivo", MOTIVO_V04)],
            "V04": [_achado("V04", ITEM, "inconclusivo", MOTIVO_V04)], "V11": [v11]}  # fmt: skip
    assert alvos_repetidos(tres) == {ITEM: ["V02", "V04", "V11"]}
    sem_v11 = {"V04": [_achado("V04", ITEM, "inconclusivo", MOTIVO_V04)],
               "V09": [_achado("V09", ITEM, "divergente")]}  # fmt: skip
    assert alvos_repetidos(sem_v11) == {ITEM: ["V04", "V09"]}
