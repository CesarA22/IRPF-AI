# ADR 0005: legislação no Grafo 1 (URN LexML, redações e vigência)

- Status: aceito
- Data: 2026-12-22
- Participantes: Garimpo (carga), Sinapse (base da verificação), Maestro (fonte)
- Base: nota técnica (seções 5.3 e 5.6), issue #74

## Contexto

V14 e V15 (Lei nº 15.270/2025) não têm base nas fontes da Receita. A legislação entra a partir
do texto compilado oficial do planalto.gov.br, que recusa conexão do nosso cliente. Por isso,
por decisão do Maestro (opção A), o HTML é salvo no navegador em
`<KNOWLEDGE_DIR>/legislacao/`; o pipeline registra URL de origem, data de captura e hash.

## Decisão

1. **Fonte** = a lei: `id` = URN LexML (`urn:lex:br:federal:lei:AAAA-MM-DD;N`), `tipo` = `lei`,
   `autoridade` = 1, `situacao` = `vigente`. Data e número saem do título do próprio HTML.
2. **Dispositivo** = artigo (caput), parágrafo, inciso e alínea, com id URN LexML com fragmento:
   `!art25_cpt`, `!art25_par1`, `!art25_cpt_inc2_ali1`, parágrafo único `_par1u`, artigo com
   letra `art6-A`. `referencia` legível ("Lei nº 9.250/1995, art. 25, § 1º, II, a").
3. **Redações no texto compilado:** trecho riscado seguido de nova redação do mesmo rótulo é
   `redacao_anterior` (`<urn>@redacao<n>`); riscado sem nova redação é `revogado`.
4. **Vigência em ano-calendário pela anterioridade do IR:** a regra incluída ou com nova redação
   por lei de AAAA vale a partir de AAAA+1 (`ano_inicio`); a substituída ou revogada vale até
   AAAA (`ano_fim`). Sem ano explícito, um revogado recebe `ano_fim` = ano da própria lei
   (conservador: nunca vigente hoje). É aproximação; a curadoria corrige onde a lei disser outra
   coisa. A ferramenta `base_da_verificacao` já filtra por `ano_inicio`/`ano_fim`, então redação
   anterior e revogado não fundamentam verificação de ano posterior.
5. **ALTERA:** `(Fonte alteradora)-[:ALTERA {tipo: redacao|inclusao|revogacao, ano}]->(Dispositivo)`
   quando o texto compilado indica a alteração e a lei alteradora também está carregada.
6. Dono explícito `carga = legislacao`, com as mesmas regras do #55 (vínculo alheio preservado,
   varredura só do que é desta carga).

## Consequências

- O FUNDAMENTA manual de V14/V15 aponta para dispositivos vigentes desta carga, `proposto`,
  e entra no relatório de aprovação do escritório.
- RIR (Decreto 9.580/2018) e IN RFB 1.500/2014 ficam para a segunda etapa.
