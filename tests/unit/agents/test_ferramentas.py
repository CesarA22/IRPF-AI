import pytest

from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes.ferramentas import FERRAMENTAS, catalogo_para_roteador
from irpf_ai.agents.answer.routes.ferramentas.ontologia import ParamsBase
from irpf_ai.agents.answer.routes.tools import ParametroInvalidoError
from tests.unit.agents.test_contexto import LeitorFalso


async def test_criterio_desconhecido_lista_os_validos_sem_consultar() -> None:
    consultas = Consultas(LeitorFalso(), timeout_s=1.0)
    with pytest.raises(ParametroInvalidoError, match="critério desconhecido; use um destes: score"):
        await FERRAMENTAS["ranking_complexidade"].rodar(consultas, {"criterio": "idade"})
    with pytest.raises(ParametroInvalidoError, match="n"):
        await FERRAMENTAS["ranking_complexidade"].rodar(consultas, {"n": 0})
    assert consultas.itens == []


async def test_resultado_vazio_tem_motivo_e_consulta_registrada() -> None:
    consultas = Consultas(LeitorFalso([]), timeout_s=1.0)

    r = await FERRAMENTAS["ranking_complexidade"].rodar(consultas, {})

    assert r.vazio
    assert r.vazio_motivo == "não há dossiês carregados no Grafo 2"
    assert [c.ref for c in r.consultas] == ["Consulta:1"]


def test_so_itens_sem_documento_gera_apontamento() -> None:
    assert [n for n, f in FERRAMENTAS.items() if f.gera_apontamento] == ["itens_sem_documento"]


@pytest.mark.parametrize(("bruto", "codigo"), [("v3", "V03"), ("V03", "V03"), ("12", "V12")])
def test_codigo_de_verificacao_normalizado(bruto: str, codigo: str) -> None:
    assert ParamsBase(codigo=bruto, ano=2025).codigo == codigo


async def test_a_base_nao_assume_ano_nenhum() -> None:
    """O ano fixo no código respondia por 2026 a quem perguntava da declaração de 2025 (#291)."""
    consultas = Consultas(LeitorFalso(), timeout_s=1.0)
    with pytest.raises(ParametroInvalidoError, match="ano"):
        await FERRAMENTAS["base_da_verificacao"].rodar(consultas, {"codigo": "V04"})
    assert consultas.itens == []


@pytest.mark.parametrize(
    ("ano", "vigencia", "motivo"),
    [(2023, (2024, 2025), "a V14 vale a partir do ano-calendário 2024 e não se aplica a 2023"),
     (2024, (2024, 2025), "o grafo ainda não liga dispositivos ou interpretações a V14 vigentes no "
                          "ano-calendário 2024"),
     (2025, (2024, 2025), "o grafo ainda não liga dispositivos ou interpretações a V14 vigentes no "
                          "ano-calendário 2025"),
     (2026, (2024, 2025), "a V14 valeu até o ano-calendário 2025 e não se aplica a 2026"),
     (2025, (None, 0), "a V14 não vale mais")],  # o nó retirado (ADR 0005)
)  # fmt: skip
async def test_a_base_diz_quando_a_verificacao_nao_vale_no_ano(
    ano: int, vigencia: tuple[int | None, int | None], motivo: str
) -> None:
    linha = {"codigo": "V14", "nome": "N", "tipo": "completude", "regra": "R", "status": "aprovado",
             "ano_inicio": vigencia[0], "ano_fim": vigencia[1], "fundamentos": [],
             "vigencias": []}  # fmt: skip
    consultas = Consultas(LeitorFalso([linha]), timeout_s=1.0)

    r = await FERRAMENTAS["base_da_verificacao"].rodar(consultas, {"codigo": "V14", "ano": ano})

    assert (r.vazio, r.vazio_motivo, r.outro_ano) == (True, motivo, None)


async def test_parametros_invalidos_das_ferramentas_da_ontologia() -> None:
    consultas = Consultas(LeitorFalso(), timeout_s=1.0)
    with pytest.raises(ParametroInvalidoError, match="codigo"):
        await FERRAMENTAS["base_da_verificacao"].rodar(consultas, {"codigo": "DROP"})
    with pytest.raises(ParametroInvalidoError, match="tipo"):
        await FERRAMENTAS["verificacoes"].rodar(consultas, {"tipo": "outra"})
    with pytest.raises(ParametroInvalidoError, match="dossie"):
        await FERRAMENTAS["itens_sem_documento"].rodar(consultas, {})
    assert consultas.itens == []


def test_catalogo_para_o_roteador_tem_schema_de_parametros() -> None:
    catalogo = {c["nome"]: c for c in catalogo_para_roteador()}
    assert set(catalogo) == set(FERRAMENTAS)
    ranking = catalogo["ranking_complexidade"]["parametros"]
    assert isinstance(ranking, dict)
    assert set(ranking["properties"]) == {"criterio", "n", "amostra"}  # type: ignore[arg-type]


def _uso(dossie: str, n: int, *, sintetico: bool = False) -> list[list[str | bool]]:
    return [[dossie, f"IT-{dossie}-{i:03d}", sintetico] for i in range(n)]


async def test_tipos_sinaliza_proposto_explicito_e_ausente_no_resumo_e_na_tabela() -> None:
    linhas = [
        {"tipo_codigo": "TI-A", "tipo": "A", "natureza": "ativo", "status": "aprovado",
         "usos": _uso("CT-001", 1)},
        {"tipo_codigo": "TI-B", "tipo": "B", "natureza": "ativo", "status": "proposto",
         "usos": []},
        # O Cypher projeta coalesce(..., 'proposto'); None aqui testa a segunda barreira.
        {"tipo_codigo": "TI-C", "tipo": "C", "natureza": "ativo", "status": None, "usos": []},
    ]  # fmt: skip
    consultas = Consultas(LeitorFalso(linhas), timeout_s=1.0)

    r = await FERRAMENTAS["tipos_de_ativo_e_contribuintes"].rodar(consultas, {})

    resumo = r.fatos[0]
    assert resumo.texto.startswith(
        "A ontologia tem 3 tipos de item patrimonial (2 propostos, ainda não aprovados)"
    )
    assert resumo.sinalizacoes == ["proposto"]
    por_codigo = {f.texto.split("(")[1].split(")")[0]: f for f in r.fatos[1:]}
    assert por_codigo["TI-A"].sinalizacoes == []
    assert por_codigo["TI-B"].sinalizacoes == ["proposto"]
    assert por_codigo["TI-C"].sinalizacoes == ["proposto"]
    status = {linha[1]: linha[3] for linha in r.tabelas[0].linhas}
    assert status == {"TI-A": "aprovado", "TI-B": "proposto", "TI-C": "proposto"}


@pytest.mark.parametrize(("n_itens", "truncado"), [(50, False), (51, True)])
async def test_tipos_marca_truncagem_de_refs_mantendo_a_contagem(
    n_itens: int, truncado: bool
) -> None:
    linhas = [{"tipo_codigo": "TI-A", "tipo": "A", "natureza": "ativo", "status": "aprovado",
               "usos": _uso("CT-001", n_itens)}]  # fmt: skip
    consultas = Consultas(LeitorFalso(linhas), timeout_s=1.0)

    r = await FERRAMENTAS["tipos_de_ativo_e_contribuintes"].rodar(consultas, {})

    [consulta] = r.consultas
    assert consulta.linhas[0]["n_itens"] == n_itens  # contagem exata
    assert len([x for x in consulta.refs_por_linha[0] if x.startswith("ItemPatrimonial:")]) == 50
    assert consulta.truncado is truncado
    assert ("refs_truncadas" in r.fatos[1].sinalizacoes) is truncado


def _dossie(nome: str, n_ativos: int, n_saldos: int = 0) -> dict[str, object]:
    return {
        "dossie": nome, "ano_calendario": 2026, "rotulo": [f"Titular {nome}"],
        "itens": [{"id": f"{nome}-I{i:03d}", "tipo_codigo": "TI-IMOVEL", "natureza": "ativo",
                   "pais": "BR"} for i in range(n_ativos)],
        "saldos": [{"id": f"{nome}-S{i}", "valor": 10.0} for i in range(n_saldos)],
        "fatos": [], "operacoes_familiares": [],
    }  # fmt: skip


@pytest.mark.parametrize(("n_ativos", "truncado"), [(50, False), (51, True)])
async def test_ranking_marca_truncagem_de_refs_por_criterio(n_ativos: int, truncado: bool) -> None:
    consultas = Consultas(LeitorFalso([_dossie("CT-001", n_ativos)]), timeout_s=1.0)

    r = await FERRAMENTAS["ranking_complexidade"].rodar(consultas, {"criterio": "n_ativos"})

    [consulta] = r.consultas
    assert consulta.linhas[0]["n_ativos"] == n_ativos
    assert len(consulta.refs_por_linha[0]) == 1 + 50  # Dossie + 50 itens no máximo
    assert consulta.truncado is truncado
    assert ("refs_truncadas" in r.fatos[1].sinalizacoes) is truncado


@pytest.mark.parametrize(
    ("criterio", "fim"),
    [
        ("n_ativos_passivos", "com 2 ativos e passivos."),
        ("n_ativos", "com 2 ativos."),
        ("n_passivos", "com 0 passivos."),
        ("diversidade_tipos", "com 1 tipo de item."),
        ("naturezas_fatos", "com 0 naturezas de fatos fiscais."),
        ("jurisdicoes", "com 0 jurisdições."),
        ("n_itens_exterior", "com 0 itens no exterior."),
        ("operacoes_familiares", "com 0 operações entre familiares."),
        ("volume_patrimonial", "com volume patrimonial de R$ 30,00."),
        ("score", "com score ponderado de"),
    ],
)
async def test_ranking_diz_a_quantidade_com_a_unidade_logo_depois(criterio: str, fim: str) -> None:
    """ "Com jurisdições igual a 3" fazia a explicação escrever "3 jurisdições", que a
    conferência da grandeza reprovava (#209)."""
    consultas = Consultas(LeitorFalso([_dossie("CT-001", 2, n_saldos=3)]), timeout_s=1.0)

    r = await FERRAMENTAS["ranking_complexidade"].rodar(consultas, {"criterio": criterio})

    assert r.fatos[1].texto.startswith(f"1º: CT-001 (Titular CT-001), {fim}")
    numero = next(v for v in r.fatos[1].valores if v.campo == criterio)
    assert numero.valor in r.fatos[1].texto


def test_toda_metrica_de_contagem_tem_unidade_no_singular_e_no_plural() -> None:
    from irpf_ai.agents.answer.routes.ferramentas.contribuintes import UNIDADES
    from irpf_ai.checks.complexidade import METRICAS

    assert set(UNIDADES) == {k for k, tipo in METRICAS.items() if tipo == "quantidade"}
    assert all(singular != plural for singular, plural in UNIDADES.values())


def _verificacao(codigo: str, tipo: str, status: str = "aprovado") -> dict[str, object]:
    return {"codigo": codigo, "nome": f"Nome {codigo}", "tipo": tipo, "regra": "Regra.",
            "status": status, "confronta": []}  # fmt: skip


@pytest.mark.parametrize(
    ("tipo", "linhas", "total", "propostas"),
    [
        (None, [_verificacao("V01", "completude"), _verificacao("V08", "consistencia")],
         "Há 2 verificações, de completude e de consistência.", 0),
        (None, [_verificacao("V01", "completude")], "Há 1 verificação de completude.", 0),
        (None, [_verificacao("V01", "tipo-novo")], "Há 1 verificação.", 0),
        ("completude", [_verificacao("V01", "completude")], "Há 1 verificação de completude.", 0),
        ("consistencia",
         [_verificacao("V08", "consistencia"), _verificacao("V14", "consistencia", "proposto")],
         "Há 2 verificações de consistência (1 proposta, ainda não aprovada).", 1),
    ],
)  # fmt: skip
async def test_lista_de_verificacoes_abre_com_o_total_contado_em_codigo(
    tipo: str | None, linhas: list[dict[str, object]], total: str, propostas: int
) -> None:
    """Sem o total entre os fatos, a explicação o inventava: a 1ª frase reprovava, e a que ficava
    começava sem sujeito ("Verificam despesas dedutíveis...", smoke do Farol na #19)."""
    consultas = Consultas(LeitorFalso(linhas), timeout_s=1.0)

    r = await FERRAMENTAS["verificacoes"].rodar(consultas, {} if tipo is None else {"tipo": tipo})

    assert r.fatos[0].texto == total
    assert len(r.fatos) == 1 + len(linhas)
    assert r.fatos[0].citacoes == ["Consulta:1"]
    assert r.fatos[0].valores[0].valor == str(len(linhas))
    assert r.fatos[0].sinalizacoes == (["proposto"] if propostas else [])


async def test_secoes_abrem_com_o_total_contado_em_codigo() -> None:
    linhas = [{"numero": n, "nome": f"Seção {n}", "em_escopo": True, "status": "aprovado",
               "documentos": [], "itens": []} for n in range(1, 15)]  # fmt: skip
    consultas = Consultas(LeitorFalso(linhas), timeout_s=1.0)

    r = await FERRAMENTAS["secoes_da_declaracao"].rodar(consultas, {})

    assert r.fatos[0].texto == "A declaração tem 14 seções."
    assert r.fatos[1].texto.startswith("Seção 1, ")
    assert len(r.fatos) == 15


def _pendencia(item: str, grupo: str, *aceitos: tuple[str, str]) -> dict[str, object]:
    return {"item_id": f"CT-001/{item}", "item": item, "tipo_codigo": "TI-IMOVEL",
            "tipo": "Imóvel", "grupo": grupo, "aceitos": [list(a) for a in aceitos]}  # fmt: skip


async def test_pendencia_diz_o_documento_que_falta_sem_o_id_interno_do_grupo() -> None:
    escritura, matricula = ("TD-ESCRITURA", "Escritura"), ("TD-MATRICULA", "Matrícula")
    iptu = ("TD-IPTU", "IPTU")
    linha = {"dossie": "CT-001", "ano_calendario": 2026, "itens": ["CT-001/Casa"],
             "pendencias": [_pendencia("Casa", "G1", escritura, iptu, matricula),
                            _pendencia("Casa", "G2", iptu)]}  # fmt: skip
    consultas = Consultas(LeitorFalso([linha]), timeout_s=1.0)

    r = await FERRAMENTAS["itens_sem_documento"].rodar(consultas, {"dossie": "CT-001"})

    assert [f.texto for f in r.fatos] == [
        "No dossiê CT-001, o item “Casa” (Imóvel) está sem documento exigido; basta um destes: "
        "Escritura (TD-ESCRITURA), IPTU (TD-IPTU) ou Matrícula (TD-MATRICULA).",
        "No dossiê CT-001, o item “Casa” (Imóvel) está sem o documento exigido: IPTU (TD-IPTU).",
    ]
    assert [x[2] for x in r.tabelas[0].linhas] == ["G1", "G2"]  # o grupo continua na tabela


_SEM_DOCUMENTOS = {"dossie": "CT-101", "ano_calendario": 2025, "documentos_carregados": False,
                   "itens": ["CT-101/Casa"],
                   "pendencias": [_pendencia("Casa", "G1", ("TD-IPTU", "IPTU"))]}  # fmt: skip


@pytest.mark.parametrize(
    ("pedido", "texto"),
    [
        ({}, "Os documentos do dossiê CT-101 ainda não foram carregados: a completude (itens sem "
             "documento exigido) só pode ser avaliada depois dessa carga."),
        ({"pedido": "verificacoes"},
         "Os documentos do dossiê CT-101 ainda não foram carregados: as verificações de "
         "completude e de consistência só podem rodar depois dessa carga."),
    ],
)  # fmt: skip
async def test_dossie_sem_documentos_carregados_avisa_e_nao_lista_itens(
    pedido: dict[str, str], texto: str
) -> None:
    consultas = Consultas(LeitorFalso([_SEM_DOCUMENTOS]), timeout_s=1.0)

    r = await FERRAMENTAS["itens_sem_documento"].rodar(consultas, {"dossie": "CT-101", **pedido})

    assert [f.texto for f in r.fatos] == [texto]
    assert r.tabelas == []
    assert r.fatos[0].citacoes == ["Consulta:1", "Dossie:CT-101"]
    assert [v.valor for v in r.fatos[0].valores] == ["CT-101"]
    # A evidência é a marca do dossiê, e nenhum item vira pendência.
    assert r.consultas[0].linhas == [
        {"dossie": "CT-101", "ano_calendario": 2025, "documentos_carregados": False}
    ]
    assert r.consultas[0].refs_por_linha == [["Dossie:CT-101"]]


async def test_verificacoes_de_dossie_com_documentos_abstem_com_motivo() -> None:
    linha = {"dossie": "CT-001", "ano_calendario": 2026, "documentos_carregados": True,
             "itens": ["CT-001/Casa"], "pendencias": []}  # fmt: skip
    consultas = Consultas(LeitorFalso([linha]), timeout_s=1.0)

    r = await FERRAMENTAS["itens_sem_documento"].rodar(
        consultas, {"dossie": "CT-001", "pedido": "verificacoes"}
    )

    assert r.vazio
    assert r.vazio_motivo == (
        "o resultado das verificações por dossiê ainda não está no chat; para a completude, "
        "pergunte o que falta no dossiê CT-001"
    )


async def test_ranking_por_score_nao_perde_as_refs_de_nenhuma_metrica() -> None:
    consultas = Consultas(LeitorFalso([_dossie("CT-001", 60, n_saldos=3)]), timeout_s=1.0)

    r = await FERRAMENTAS["ranking_complexidade"].rodar(consultas, {})

    refs = r.consultas[0].refs_por_linha[0]
    assert [x for x in refs if x.startswith("Saldo:")] == [
        "Saldo:CT-001-S0", "Saldo:CT-001-S1", "Saldo:CT-001-S2"
    ]  # fmt: skip
    assert r.consultas[0].truncado is True  # 60 ativos > 50


@pytest.mark.parametrize("escala", ["linear", "log"])
async def test_texto_do_score_explica_a_escala_configurada_de_cada_criterio(escala: str) -> None:
    from irpf_ai.agents.answer.routes.ferramentas.contribuintes import RankingComplexidade
    from irpf_ai.checks.complexidade import ConfigComplexidade

    config = ConfigComplexidade.model_validate(
        {"versao": "t", "criterios": [
            {"id": "n_ativos", "nome": "Ativos", "descricao": "a", "peso": 1.0},
            {"id": "volume_patrimonial", "nome": "Volume", "descricao": "v", "peso": 2.0,
             "escala": escala},
        ]}
    )  # fmt: skip
    linhas = [
        {**_dossie("CT-001", 2, n_saldos=1)},
        {**_dossie("CT-002", 1, n_saldos=1), "saldos": [{"id": "CT-002-S0", "valor": 99_990.0}]},
    ]
    consultas = Consultas(LeitorFalso(linhas), timeout_s=1.0)

    r = await RankingComplexidade(config).rodar(consultas, {})

    definicao = r.fatos[0].texto
    assert "Ativos (peso 1, valor dividido pelo maior valor)" in definicao
    if escala == "log":
        assert "Volume (peso 2, log10(1 + valor) dividido por log10(1 + maior valor))" in definicao
    else:
        assert "Volume (peso 2, valor dividido pelo maior valor)" in definicao
    # O texto descreve a mesma conta do score: CT-001 = 1·(2/2) + 2·norm(10; 99.990).
    from decimal import Decimal

    from irpf_ai.checks.complexidade import normalizar

    esperado = 1 + 2 * normalizar(Decimal(10), Decimal(99_990), escala)  # type: ignore[arg-type]
    ct1 = next(x for x in r.consultas[0].linhas if x["dossie"] == "CT-001")
    assert Decimal(str(ct1["score"])) == esperado.quantize(Decimal("0.0001"))


async def test_listar_dossies_conta_em_codigo_e_cita_cada_dossie() -> None:
    """#333: "quais são os dossiês disponíveis?" se abstinha, sem ferramenta que os listasse."""
    linhas = [{"dossie": "CT-001", "ano_calendario": 2025, "rotulo": ["Titular 1"], "itens": 7},
              {"dossie": "CT-002", "ano_calendario": 2025, "rotulo": [], "itens": 0}]  # fmt: skip
    consultas = Consultas(LeitorFalso(linhas), timeout_s=1.0)

    r = await FERRAMENTAS["listar_dossies"].rodar(consultas, {})

    assert [f.texto for f in r.fatos] == [
        "Há 2 dossiês em análise.",
        "CT-001 (Titular 1): ano-calendário 2025, 7 itens.",
        "CT-002: ano-calendário 2025, 0 itens.",
    ]
    assert r.fatos[1].citacoes == ["Consulta:1", "Dossie:CT-001"]
    assert {v.valor for v in r.fatos[1].valores} == {"CT-001", "2025", "7"}
    assert all(not f.sinalizacoes for f in r.fatos)  # dossiê não tem ciclo de aprovação
    assert r.tabelas[0].linhas == [
        ["CT-001", "Titular 1", "2025", "7"],
        ["CT-002", "—", "2025", "0"],
    ]
    assert r.consultas[0].refs_por_linha == [["Dossie:CT-001"], ["Dossie:CT-002"]]


async def test_listar_dossies_sem_dossie_tem_motivo() -> None:
    r = await FERRAMENTAS["listar_dossies"].rodar(Consultas(LeitorFalso([]), timeout_s=1.0), {})
    assert r.vazio
    assert r.vazio_motivo == "não há dossiês em análise no Grafo 2"


# ------------------------------------------- agregados: só os reais por padrão (#364)

REAIS_PADRAO = (
    "Considerei só os dossiês reais: os sintéticos (SINT), de demonstração, ficaram de fora"
)


def _amostra(*dossies: tuple[str, int, bool]) -> list[dict[str, object]]:
    """Linhas do ranking: (dossiê, ativos, sintético). O real é simulado, sem dado de ninguém."""
    return [{**_dossie(nome, n), "sintetico": sint} for nome, n, sint in dossies]


RANKING = _amostra(("CT-101", 1, False), ("CT-102", 2, False), ("SINT-CT-006", 9, True))


@pytest.mark.parametrize(
    ("params", "dossies", "frase"),
    [
        ({}, ["CT-102", "CT-101"], REAIS_PADRAO),
        ({"amostra": "sinteticos"}, ["SINT-CT-006"], "Considerei só os dossiês sintéticos (SINT)"),
        ({"amostra": "todos"}, ["SINT-CT-006", "CT-102", "CT-101"],
         "Considerei os dossiês reais e os sintéticos (SINT)"),
    ],
)  # fmt: skip
async def test_ranking_usa_a_amostra_e_diz_qual(
    params: dict[str, object], dossies: list[str], frase: str
) -> None:
    consultas = Consultas(LeitorFalso(RANKING), timeout_s=1.0)

    r = await FERRAMENTAS["ranking_complexidade"].rodar(
        consultas, {"criterio": "n_ativos", **params}
    )

    [consulta] = r.consultas
    assert [linha["dossie"] for linha in consulta.linhas] == dossies
    assert consulta.filtros["amostra"] == params.get("amostra", "reais")
    assert r.fatos[-1].texto.startswith(frase)  # no fim, como a frase do ano
    assert not r.fatos[-1].explicavel  # só o código diz: o modelo nem lê
    assert r.fatos[-1].valores == []  # nenhum número a conferir
    assert not r.abre_com_aviso  # o resumo do modelo continua


async def test_ranking_normaliza_o_score_so_entre_os_reais() -> None:
    """O sintético de fora não puxa o máximo: o real mais complexo tem o score cheio."""
    consultas = Consultas(LeitorFalso(RANKING), timeout_s=1.0)

    r = await FERRAMENTAS["ranking_complexidade"].rodar(consultas, {})

    primeiro = r.consultas[0].linhas[0]
    assert primeiro["dossie"] == "CT-102"
    sozinho = await FERRAMENTAS["ranking_complexidade"].rodar(
        Consultas(LeitorFalso(RANKING[:2]), timeout_s=1.0), {}
    )
    assert primeiro["score"] == sozinho.consultas[0].linhas[0]["score"]


async def test_sem_sintetico_no_grafo_a_resposta_e_a_de_antes() -> None:
    """Como em production: nenhum sintético para deixar de fora, nenhuma frase a mais."""
    reais = Consultas(LeitorFalso(RANKING[:2]), timeout_s=1.0)
    sem_marca = Consultas(LeitorFalso([_dossie("CT-101", 1), _dossie("CT-102", 2)]), timeout_s=1.0)

    for consultas in (reais, sem_marca):
        r = await FERRAMENTAS["ranking_complexidade"].rodar(consultas, {"criterio": "n_ativos"})
        assert all(f.explicavel for f in r.fatos)


async def test_so_sinteticos_no_grafo_o_padrao_se_abstem_e_diz_como_pedir() -> None:
    consultas = Consultas(LeitorFalso(RANKING[2:]), timeout_s=1.0)

    r = await FERRAMENTAS["ranking_complexidade"].rodar(consultas, {})

    assert r.vazio_motivo is not None
    assert r.vazio_motivo.startswith("não há dossiês reais em análise no Grafo 2")
    assert r.vazio_motivo.endswith("para incluí-los, peça os sintéticos")


def _lista(nome: str, sintetico: bool) -> dict[str, object]:
    return {
        "dossie": nome,
        "ano_calendario": 2026,
        "rotulo": [],
        "itens": 1,
        "sintetico": sintetico,
    }


@pytest.mark.parametrize(
    ("linhas", "params", "textos"),
    [
        ([_lista("CT-101", False), _lista("SINT-CT-001", True)], {},
         ["Há 1 dossiê real em análise.", REAIS_PADRAO]),
        ([_lista("CT-101", False), _lista("CT-102", False)], {}, ["Há 2 dossiês em análise."]),
        ([_lista("CT-101", False), _lista("SINT-CT-001", True)], {"amostra": "sinteticos"},
         ["Há 1 dossiê sintético em análise.", "Considerei só os dossiês sintéticos"]),
        ([_lista("CT-101", False), _lista("SINT-CT-001", True)], {"amostra": "todos"},
         ["Há 2 dossiês em análise.", "Considerei os dossiês reais e os sintéticos"]),
    ],
)  # fmt: skip
async def test_lista_dos_dossies_usa_a_amostra(
    linhas: list[dict[str, object]], params: dict[str, object], textos: list[str]
) -> None:
    r = await FERRAMENTAS["listar_dossies"].rodar(Consultas(LeitorFalso(linhas), timeout_s=1.0),
                                                  params)  # fmt: skip

    primeiro_e_ultimo = [r.fatos[0], r.fatos[-1]] if len(textos) == 2 else r.fatos[:1]
    assert [f.texto[: len(t)] for f, t in zip(primeiro_e_ultimo, textos, strict=True)] == textos
    assert len(textos) == 2 or all(f.explicavel for f in r.fatos)


async def test_tipos_contam_so_os_reais_por_padrao() -> None:
    linhas = [{"tipo_codigo": "TI-A", "tipo": "A", "natureza": "ativo", "status": "aprovado",
               "usos": _uso("CT-101", 2) + _uso("SINT-CT-001", 3, sintetico=True)}]  # fmt: skip

    padrao = await FERRAMENTAS["tipos_de_ativo_e_contribuintes"].rodar(
        Consultas(LeitorFalso(linhas), timeout_s=1.0), {}
    )
    todos = await FERRAMENTAS["tipos_de_ativo_e_contribuintes"].rodar(
        Consultas(LeitorFalso(linhas), timeout_s=1.0), {"amostra": "todos"}
    )

    linha = padrao.consultas[0].linhas[0]
    assert (linha["n_itens"], linha["contribuintes"]) == (2, ["CT-101"])
    assert padrao.consultas[0].filtros == {"amostra": "reais"}
    assert todos.consultas[0].filtros == {"amostra": "todos"}
    assert padrao.fatos[-1].texto.startswith(REAIS_PADRAO)
    linha = todos.consultas[0].linhas[0]
    assert (linha["n_itens"], linha["contribuintes"]) == (5, ["CT-101", "SINT-CT-001"])
