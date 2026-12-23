"""Papel do titular no documento (#92): pseudônimo dos membros contra os rótulos, sem LLM."""

from __future__ import annotations

from typing import Any

from irpf_ai.agents.classificador import papel, regras, taxonomia
from irpf_ai.agents.classificador.classificador import Classificador
from irpf_ai.agents.classificador.modelos import DocumentoParaClassificar
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed

SEED = carregar_seed(DIR_PADRAO)
TITULAR, DEPENDENTE, OUTRO = "a" * 64, "b" * 64, "c" * 64
MEMBROS = frozenset({TITULAR, DEPENDENTE})


def tk(h: str) -> str:
    return f"<cpf:{h}>"


def _regra(codigo: str) -> regras.RegraTipo:
    return next(r for r in regras.carregar().tipos if r.codigo == codigo)


def _papeis(codigo: str, texto: str, membros: frozenset[str] = MEMBROS) -> list[str]:
    return [p.papel for p in papel.detectar((texto,), membros, _regra(codigo))]


def _classificar(*paginas: str, membros: frozenset[str] = MEMBROS, **kw: Any) -> Any:
    doc = DocumentoParaClassificar(id="d", paginas=paginas, membros=membros, **kw)
    return Classificador(taxonomia.de_seed(SEED)).classificar(doc)


# ---------------------------------------------------------------- onde está o rótulo


def test_rotulo_antes_do_token() -> None:
    texto = f"Outorgante vendedor: {tk(OUTRO)}\nOutorgado comprador: {tk(TITULAR)}"
    assert _papeis("TD-ESCRITURA", texto) == ["comprador"]


def test_dois_tokens_na_mesma_linha_usam_o_trecho_de_cada_um() -> None:
    texto = f"Outorgante vendedor: {tk(TITULAR)} e outorgado comprador: {tk(OUTRO)}"
    assert _papeis("TD-ESCRITURA", texto) == ["vendedor"]
    texto = f"Outorgante vendedor: {tk(OUTRO)} e outorgado comprador: {tk(TITULAR)}"
    assert _papeis("TD-ESCRITURA", texto) == ["comprador"]


def test_rotulo_depois_do_token_doravante_denominado() -> None:
    texto = (
        f"{tk(OUTRO)}, brasileiro, doravante denominado MUTUANTE, e "
        f"{tk(TITULAR)}, brasileira, doravante denominada MUTUÁRIA"
    )
    assert _papeis("TD-CONTRATO-MUTUO", texto) == ["mutuario"]


def test_doravante_da_linha_de_cima_e_da_parte_anterior() -> None:
    texto = (
        f"{tk(OUTRO)}, brasileiro, doravante denominado MUTUANTE, e\n"
        f"{tk(TITULAR)}, brasileira, residente nesta capital"
    )
    assert _papeis("TD-CONTRATO-MUTUO", texto) == []


def test_rotulo_na_linha_de_cima() -> None:
    texto = f"DOADOR:\n{tk(TITULAR)}, brasileiro\nDONATÁRIO:\n{tk(OUTRO)}, solteiro"
    assert _papeis("TD-INSTRUMENTO-DOACAO", texto) == ["doador"]


def test_linha_de_cima_so_vale_se_o_token_abre_a_linha() -> None:
    texto = f"DOADOR:\nRecebido de {tk(TITULAR)} o valor combinado"
    assert _papeis("TD-INSTRUMENTO-DOACAO", texto) == []


def test_token_de_fora_do_dossie_e_ignorado() -> None:
    assert _papeis("TD-INSTRUMENTO-DOACAO", f"Doador: {tk(OUTRO)}") == []


def test_sem_membros_nao_ha_papel() -> None:
    assert _papeis("TD-INSTRUMENTO-DOACAO", f"Doador: {tk(TITULAR)}", frozenset()) == []


def test_dependente_tambem_e_membro_e_os_papeis_somam() -> None:
    texto = f"Doador: {tk(TITULAR)}\nDonatária: {tk(DEPENDENTE)}"
    assert _papeis("TD-INSTRUMENTO-DOACAO", texto) == ["doador", "donatario"]
    c = _classificar("Recibo de doação\n" + texto)
    assert c.secoes == (5, 10)


def test_caixa_e_acento_nao_importam() -> None:
    assert _papeis("TD-CONTRATO-MUTUO", f"mutuaria: {tk(TITULAR)}") == ["mutuario"]


# ---------------------------------------------------------------- seções


def test_papel_restringe_as_secoes_com_evidencia_e_frase_fixa() -> None:
    c = _classificar(
        f"Escritura pública de compra e venda\nOutorgado comprador: {tk(TITULAR)}\nFulano Sintético"
    )
    assert c.tipo_codigo == "TD-ESCRITURA"
    assert c.secoes == (11,)
    assert "Papel do titular ou dependente no documento: comprador." in c.justificativa
    regra_papel = [e for e in c.evidencias if e.regra.endswith("papel-comprador")]
    assert [(e.pagina, e.linha) for e in regra_papel] == [(1, 2)]
    tudo = " ".join((*c.justificativa, *c.fontes, *(e.regra for e in c.evidencias)))
    assert "Fulano" not in tudo
    assert "aaaa" not in tudo


def test_sem_papel_achado_fica_o_subsidia() -> None:
    c = _classificar(f"Escritura pública de compra e venda\nAs partes: {tk(TITULAR)}")
    assert c.secoes == (11, 13)


def test_locador_com_locatario_pf_ou_pj_e_taxa_na_9() -> None:
    pf = f"Informe anual de aluguéis\nLocador: {tk(TITULAR)}\nLocatário: {tk(OUTRO)}"
    assert _classificar(pf).secoes == (4, 9)
    pj = (
        f"Informe anual de aluguéis\nLocador: {tk(TITULAR)}\nLocatária: Empresa Sintética\n"
        "CNPJ 11.222.333/0001-81"
    )
    assert _classificar(pj).secoes == (3, 9)
    sem_contraparte = f"Informe anual de aluguéis\nLocador: {tk(TITULAR)}"
    assert _classificar(sem_contraparte).secoes == (3, 4, 9)


def test_locatario_membro_nao_conta_como_contraparte_pf() -> None:
    texto = f"Informe anual de aluguéis\nLocador: {tk(TITULAR)}\nLocatário: {tk(DEPENDENTE)}"
    c = _classificar(texto)
    # o dependente locatário é membro: papel locatário (9) e o locador sem contraparte decidida
    assert c.secoes == (3, 4, 9)


def test_locatario_titular_fica_so_na_9() -> None:
    texto = f"Informe anual de aluguéis pagos\nLocatário: {tk(TITULAR)}\nLocador: {tk(OUTRO)}"
    assert _classificar(texto).secoes == (9,)


def test_papel_com_secao_fora_do_subsidia_mantem_as_secoes() -> None:
    tax = taxonomia.de_seed(SEED)
    t = tax.tipos["TD-CONTRATO-MUTUO"]
    so_12 = type(tax)(
        {**tax.tipos, t.codigo: type(t)(t.codigo, t.nome, (12,), None)}, tax.fora_do_escopo
    )
    doc = DocumentoParaClassificar(
        id="d", paginas=(f"Contrato de mútuo\nMutuante: {tk(TITULAR)}",), membros=MEMBROS
    )
    c = Classificador(so_12).classificar(doc)
    assert c.secoes == (12,)
    assert "Papel (mutuante) sem seção no SUBSIDIA: seções mantidas." in c.justificativa


def test_papeis_das_regras_ficam_dentro_do_subsidia() -> None:
    subsidia = {t.codigo: set(t.subsidia) for t in SEED.tipos_documento}
    for r in regras.carregar().tipos:
        for p in r.papeis:
            assert set(p.secoes) <= subsidia[r.codigo], (r.codigo, p.nome)
            if p.contraparte is not None:
                assert set(p.contraparte.pf) | set(p.contraparte.pj) <= set(p.secoes)


# ---------------------------------------------------------------- rodada 1 do Coruja (#115)


def test_rotulo_depois_do_token_que_apresenta_a_proxima_parte_nao_conta() -> None:
    texto = f"MUTUANTE:\n{tk(TITULAR)} e MUTUÁRIO: {tk(OUTRO)}"
    assert _papeis("TD-CONTRATO-MUTUO", texto) == ["mutuante"]
    assert _classificar("Contrato de mútuo\n" + texto).secoes == (11,)
    texto = f"VENDEDOR:\n{tk(TITULAR)} e COMPRADOR: {tk(OUTRO)}"
    assert _papeis("TD-ESCRITURA", texto) == ["vendedor"]
    assert _classificar("Escritura pública de compra e venda\n" + texto).secoes == (11, 13)


def test_qualificacao_depois_do_token_conta() -> None:
    texto = f"{tk(TITULAR)}, na qualidade de DOADOR, e {tk(OUTRO)}, na qualidade de DONATÁRIO"
    assert _papeis("TD-INSTRUMENTO-DOACAO", texto) == ["doador"]


def test_rotulo_da_linha_de_cima_ja_ligado_a_outra_pessoa_nao_desce() -> None:
    texto = f"DOADOR: {tk(OUTRO)}\n{tk(TITULAR)}, na qualidade de testemunha"
    assert _papeis("TD-INSTRUMENTO-DOACAO", texto) == []
    assert _classificar("Contrato de doação\n" + texto).secoes == (5, 10)


def test_rotulo_em_aberto_depois_do_ultimo_token_da_linha_de_cima() -> None:
    texto = f"MUTUANTE: {tk(OUTRO)} e MUTUÁRIO:\n{tk(TITULAR)}, brasileira"
    assert _papeis("TD-CONTRATO-MUTUO", texto) == ["mutuario"]


CNPJ_OK = "11.222.333/0001-81"
CNPJ_DV_ERRADO = "11.222.333/0001-00"


def _aluguel(*linhas: str) -> tuple[int, ...]:
    texto = "\n".join(("Informe anual de aluguéis", f"Locador: {tk(TITULAR)}", *linhas))
    return _classificar(texto).secoes


def test_identificador_da_administradora_ou_do_fiador_nao_decide_o_locatario() -> None:
    assert _aluguel("Locatário: não informado", f"Administradora: CNPJ {CNPJ_OK}") == (3, 4, 9)
    assert _aluguel("Locatário: não informado", f"Fiador: {tk(OUTRO)}") == (3, 4, 9)
    assert _aluguel(f"Locatário: {tk(OUTRO)}   Fiador: CNPJ {CNPJ_OK}") == (4, 9)


def test_continuacao_legitima_do_campo_do_locatario() -> None:
    assert _aluguel("Locatária: Empresa Sintética", f"CNPJ {CNPJ_OK}") == (3, 9)
    assert _aluguel("Locatária: Empresa Sintética", f"CNPJ: {CNPJ_OK}") == (3, 9)
    assert _aluguel("LOCATÁRIO", f"{tk(OUTRO)}, brasileiro") == (4, 9)


def test_cnpj_com_dv_invalido_nao_decide() -> None:
    assert _aluguel("Locatária: Empresa Sintética", f"CNPJ {CNPJ_DV_ERRADO}") == (3, 4, 9)


# ---------------------------------------------------------------- rodada 2 do Coruja (#115)


def test_rotulo_da_linha_de_cima_preenchido_por_empresa_nao_desce() -> None:
    texto = (
        f"MUTUANTE: Empresa Sintética Ltda., CNPJ {CNPJ_OK}\n"
        f"{tk(TITULAR)}, na qualidade de testemunha"
    )
    assert _papeis("TD-CONTRATO-MUTUO", texto) == []
    assert _classificar("Contrato de mútuo\n" + texto).secoes == (11, 12)
    # os rótulos realmente em aberto continuam valendo
    assert _papeis("TD-INSTRUMENTO-DOACAO", f"DOADOR:\n{tk(TITULAR)}") == ["doador"]
    texto = f"MUTUANTE: {tk(OUTRO)} e MUTUÁRIO:\n{tk(TITULAR)}"
    assert _papeis("TD-CONTRATO-MUTUO", texto) == ["mutuario"]


def test_rotulo_de_terceiro_com_cpf_ou_cnpj_abre_outro_campo() -> None:
    assert _aluguel("Locatário: não informado", f"Administradora CNPJ: {CNPJ_OK}") == (3, 4, 9)
    assert _aluguel("Locatário: não informado", f"Fiador CPF: {tk(OUTRO)}") == (3, 4, 9)


def test_rotulos_de_identificacao_da_mesma_parte_continuam_o_campo() -> None:
    assert _aluguel("Locatária: Empresa Sintética", f"CPF/CNPJ: {CNPJ_OK}") == (3, 9)
    assert _aluguel("Locatária: Empresa Sintética", f"CNPJ/MF: {CNPJ_OK}") == (3, 9)
    assert _aluguel(f"Locatária: Empresa Sintética, inscrita no CNPJ: {CNPJ_OK}") == (3, 9)
    assert _aluguel("Locatário: Fulano Sintético", f"CPF: {tk(OUTRO)}") == (4, 9)


# ---------------------------------------------------------------- #123: rótulos de terceiros


def test_terceiro_na_linha_seguinte_nao_decide_o_locatario_nao_informado() -> None:
    # Sem identificação do locatário, ficam (3, 4, 9): nunca uma só, por rótulo de terceiro.
    assert _aluguel("Locatário: não informado", f"Fiador — {tk(OUTRO)}") == (3, 4, 9)
    assert _aluguel("Locatário: não informado", f"Fiador {tk(OUTRO)}") == (3, 4, 9)
    assert _aluguel("Locatário: não informado", f"Administradora - CNPJ {CNPJ_OK}") == (3, 4, 9)
    assert _aluguel("Locatário: não informado", f"Imobiliária Sintética CNPJ {CNPJ_OK}") == (
        3,
        4,
        9,
    )
    assert _aluguel("Locatário: não informado", f"{tk(OUTRO)}, brasileiro") == (3, 4, 9)


def test_campo_de_terceiro_com_o_nome_da_contraparte_nao_e_o_da_contraparte() -> None:
    assert _aluguel("Locatário: não informado", f"Representante do locatário: {tk(OUTRO)}") == (
        3,
        4,
        9,
    )
    assert _aluguel(f"Procurador da locatária: Escritório Sintético, CNPJ {CNPJ_OK}") == (3, 4, 9)


def test_terceiro_no_mesmo_campo_corta_o_valor_da_contraparte() -> None:
    assert _aluguel(f"Locatário: não informado - Administradora Sintética CNPJ {CNPJ_OK}") == (
        3,
        4,
        9,
    )
    # o que vem antes do terceiro continua valendo
    assert _aluguel(f"Locatário: {tk(OUTRO)} - fiador: Empresa Sintética CNPJ {CNPJ_OK}") == (4, 9)


def test_membro_com_rotulo_de_terceiro_nao_tem_papel() -> None:
    assert _papeis("TD-INFORME-ALUGUEIS", f"Representante do locador: {tk(TITULAR)}") == []
    assert _papeis("TD-INFORME-ALUGUEIS", f"Locador: {tk(OUTRO)}   Fiador: {tk(TITULAR)}") == []
    assert _papeis("TD-INFORME-ALUGUEIS", f"Locador: Empresa Sintética Fiador {tk(TITULAR)}") == []
    assert _papeis("TD-INSTRUMENTO-DOACAO", f"Procurador do doador: {tk(TITULAR)}") == []
    assert _papeis("TD-INSTRUMENTO-DOACAO", f"{tk(TITULAR)}, na qualidade de procurador") == []
    assert _papeis("TD-INSTRUMENTO-DOACAO", f"FIADOR:\n{tk(TITULAR)}, brasileiro") == []
    texto = "Contrato de doação\n" + f"Procurador do doador: {tk(TITULAR)}"
    assert _classificar(texto).secoes == (5, 10)  # sem papel: o SUBSIDIA inteiro


def test_parte_com_terceiro_depois_continua_com_o_papel() -> None:
    texto = f"Doador: {tk(TITULAR)}, representado por seu procurador {tk(OUTRO)}"
    assert _papeis("TD-INSTRUMENTO-DOACAO", texto) == ["doador"]
    assert _papeis("TD-INFORME-ALUGUEIS", f"Locador: {tk(TITULAR)}   Fiador: {tk(OUTRO)}") == [
        "locador"
    ]


# ---------------------------------------------------------------- rodada 1 do Coruja (#129)


def test_rotulo_composto_de_terceiro_nao_da_papel() -> None:
    texto = f"Representante legal da empresa locatária: {tk(TITULAR)}"
    assert _papeis("TD-INFORME-ALUGUEIS", texto) == []
    texto = f"Representante legal da empresa locatária:\n{tk(TITULAR)}, brasileira"
    assert _papeis("TD-INFORME-ALUGUEIS", texto) == []
    texto = f"Procurador constituído pela pessoa jurídica doadora: {tk(TITULAR)}"
    assert _papeis("TD-INSTRUMENTO-DOACAO", texto) == []
    assert _classificar(
        f"Informe de aluguéis\nRepresentante legal da empresa locatária: {tk(TITULAR)}"
    ).secoes == (3, 4, 9)


def test_quem_representa_a_parte_nao_tem_o_papel_dela() -> None:
    texto = f"Locadora: Empresa Sintética Ltda., representada por {tk(TITULAR)}"
    assert _papeis("TD-INFORME-ALUGUEIS", texto) == []
    texto = f"Donatário: {tk(DEPENDENTE)}, menor, neste ato representado por {tk(TITULAR)}"
    assert _papeis("TD-INSTRUMENTO-DOACAO", texto) == ["donatario"]


def test_rotulo_de_terceiro_quebrado_na_linha_nao_decide_o_locatario() -> None:
    assert _aluguel("Locatário: não informado", "Representante do", f"locatário: {tk(OUTRO)}") == (
        3,
        4,
        9,
    )
    assert _aluguel("Representante legal da", f"locatária: {tk(OUTRO)}") == (3, 4, 9)


def test_identificador_qualificado_como_terceiro_nao_decide_o_locatario() -> None:
    assert _aluguel(f"Locatário: não informado - {tk(OUTRO)} (fiador)") == (3, 4, 9)
    assert _aluguel(f"Locatário: {tk(OUTRO)} (fiador)") == (3, 4, 9)
    assert _aluguel(f"Locatário: {tk(OUTRO)}, brasileiro, fiador") == (3, 4, 9)
    assert _aluguel(f"Locatária: Empresa Sintética Ltda., representada por {tk(OUTRO)}") == (
        3,
        4,
        9,
    )
    assert _aluguel(f"Locatária: Empresa Sintética Ltda., na pessoa de {tk(OUTRO)}") == (3, 4, 9)


def test_locatario_identificado_com_terceiro_depois_continua_decidindo() -> None:
    assert _aluguel(f"Locatário: {tk(OUTRO)} - Fiador: {tk(DEPENDENTE)}") == (4, 9)
    texto = f"Locatário: {tk(OUTRO)}, representado por seu procurador Escritório Sintético"
    assert _aluguel(texto) == (4, 9)
    texto = f"Locatária: Empresa Sintética Ltda., CNPJ {CNPJ_OK}, representada por {tk(OUTRO)}"
    assert _aluguel(texto) == (3, 9)


# ---------------------------------------------------------------- rodada 2 do Coruja (#129)


def test_membro_com_rotulo_de_terceiro_quebrado_ou_posposto_nao_tem_papel() -> None:
    for texto in (
        f"Informe de aluguéis\nRepresentante do\nlocatário: {tk(TITULAR)}",
        f"Informe de aluguéis\nRepresentante legal da\nempresa locatária: {tk(TITULAR)}",
        f"Informe de aluguéis\nLocatário: {tk(TITULAR)} (fiador)",
        f"Informe de aluguéis\nLocatário: não informado - {tk(TITULAR)} (fiador)",
        f"Informe de aluguéis\nLocatário: {tk(TITULAR)}, brasileiro, fiador",
        f"Informe de aluguéis\nLocatário: {tk(TITULAR)}, na qualidade de fiador",
        f"Informe de aluguéis\nLocatário (fiador): {tk(TITULAR)}",
        f"Informe de aluguéis\nFiador:\n{tk(TITULAR)}, brasileiro",
        f"Informe de aluguéis\nLocatária: Empresa Sintética, representada por\n{tk(TITULAR)}",
    ):
        c = _classificar(texto)
        assert c.secoes == (3, 4, 9), texto
        assert not any("papel" in e.regra for e in c.evidencias), texto


def test_membro_com_o_campo_do_terceiro_depois_continua_com_o_papel() -> None:
    assert _classificar(
        f"Informe de aluguéis\nLocatário: {tk(TITULAR)} - Fiador: {tk(OUTRO)}"
    ).secoes == (9,)
    assert _papeis("TD-INFORME-ALUGUEIS", f"Locatário: {tk(TITULAR)} - Fiador: {tk(OUTRO)}") == [
        "locatario"
    ]


def test_contraparte_qualificada_como_terceiro_nao_decide() -> None:
    assert _aluguel(f"Locatário: {tk(OUTRO)}, na qualidade de fiador") == (3, 4, 9)
    assert _aluguel(f"Locatário: {tk(OUTRO)}, como seu procurador") == (3, 4, 9)
    assert _aluguel(f"Locatário: {tk(OUTRO)} e fiador: {tk(DEPENDENTE)}") == (4, 9)


def test_nome_de_terceiro_no_cabecalho_nao_continua_na_linha_de_baixo() -> None:
    texto = f"Informe anual de aluguéis\nImobiliária Sintética Ltda.\nLocador: {tk(TITULAR)}"
    assert _classificar(texto + f"\nLocatário: {tk(OUTRO)}").secoes == (4, 9)
    texto = f"Informe anual de aluguéis\nImobiliária Sintética Ltda.\nLocatário: {tk(TITULAR)}"
    assert _classificar(texto).secoes == (9,)


# ---------------------------------------------------------------- acompanhamento do #129


def test_rotulo_de_terceiro_em_tres_linhas_nao_da_papel() -> None:
    texto = f"Informe de aluguéis\nRepresentante do\nlocatário:\n{tk(TITULAR)}"
    c = _classificar(texto)
    assert c.secoes == (3, 4, 9)
    assert not any("papel" in e.regra for e in c.evidencias)
    # o rótulo em aberto legítimo, sem terceiro em cima, continua valendo
    texto = f"Informe de aluguéis\nImobiliária Sintética Ltda.\nLocatário:\n{tk(TITULAR)}"
    assert _classificar(texto).secoes == (9,)
