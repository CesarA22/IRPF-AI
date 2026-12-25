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
   `redacao_anterior` (`<urn>@redacao<n>`); riscado sem nova redação, ou com "(Revogado…)"
   mesmo sem número ou ano, é `revogado`. O compilado às vezes deixa SEM riscar redações já
   substituídas: na Lei nº 9.250/1995, 7 rótulos têm duas ou três redações não riscadas (a
   alínea da medida provisória e a da lei de conversão, por exemplo). Revisão de 2026-12-23
   (decisão do Maestro), com mais de uma redação não riscada do mesmo rótulo:
   - a REVOGAÇÃO prevalece sobre redação anterior, qualquer que seja a ordem no texto; só uma
     reinclusão comprovadamente posterior (ano maior que o da revogação) a supera. Revogação
     sem ano prevalece (nunca vigente);
   - sem revogação, vale a de anotação mais recente (o ano mais recente das anotações da
     linha); no mesmo ano, a lei de conversão prevalece sobre a medida provisória;
   - o resto é ambíguo e ABORTA com o rótulo no erro, sem escolher: revogação e redação no
     mesmo ano, duas redações do mesmo ano e instrumento, nenhuma com ano.
   As demais viram `redacao_anterior`, e o `ALTERA` de revogação vai para a URN principal. Cada versão começa no ano seguinte à própria anotação
   e termina no ano da redação seguinte (ou da sua revogação). Ordinal em tag separada
   (`6<sup>o</sup>-A`) é normalizado antes do reconhecimento.
4. **Vigência em ano-calendário pela anterioridade do IR:** a regra incluída ou com nova redação
   por lei de AAAA vale a partir de AAAA+1 (`ano_inicio`); a substituída ou revogada vale até
   AAAA (`ano_fim`). Sem ano explícito, um revogado recebe `ano_fim` = ano da própria lei
   (conservador: nunca vigente hoje). É aproximação; a curadoria corrige onde a lei disser outra
   coisa. A ferramenta `base_da_verificacao` já filtra por `ano_inicio`/`ano_fim`, então redação
   anterior e revogado não fundamentam verificação de ano posterior.
5. **ALTERA:** `(Fonte alteradora)-[:ALTERA {tipo: redacao|inclusao|revogacao, ano}]->(Dispositivo)`
   quando o texto compilado indica a alteração e a lei alteradora também está carregada.
6. Dono explícito `carga = legislacao`, com as mesmas regras do #55 (vínculo alheio preservado,
   varredura só do que é desta carga). Dispositivo que some do texto mas tem vínculo externo
   (ex.: FUNDAMENTA) fica, com `situacao = retirado` e `ano_fim = 0` (fora de qualquer vigência,
   não fundamenta); a reinclusão limpa `retirado_da_carga` e volta a vigência pelo texto.
7. **Carga parcial** (revisão de 2026-12-23, decisão do Maestro): a carga leva as leis que
   estiverem na pasta. A varredura vale só para as leis PRESENTES. Uma relação desta carga só
   sai quando as duas pontas são de leis presentes, então o `ALTERA` de uma lei alteradora
   ausente e tudo da lei ausente ficam como estão. Lei sem artigo reconhecido e duas redações
   vigentes do mesmo rótulo, sem ano de anotação na vencedora (sem como decidir), abortam
   antes de gravar.
8. **Lei alteradora** (ex.: Lei nº 15.270/2025): só os artigos PRÓPRIOS dela viram dispositivo.
   Os blocos citados entre aspas (o texto novo de outra lei) e as linhas só com pontos
   (`Art. 10. .....`) ficam de fora. Os dispositivos alterados vêm do texto compilado da lei
   alterada (a 9.250 traz os arts. 6º-A e 16-A, incluídos pela 15.270, com vigência), ligados
   pelo `ALTERA {tipo: inclusao, ano: 2025}` das anotações. O `ALTERA` só nasce quando a lei
   alterada e a alteradora estão NO MESMO LOTE (a alteradora é procurada entre as leis da
   carga atual); depois, as cargas parciais o preservam. Carregar cada lei num lote separado,
   a partir do banco vazio, não cria `ALTERA`.
   O bloco citado abre no parágrafo que começa com aspas e fecha na aspa depois de pontuação,
   na aspa seguida de "(NR)"/"(AC)" ou na aspa sozinha, com pontuação final opcional. Bloco
   sem fecho reconhecido (nova abertura com o bloco aberto, ou aberto até o fim) aborta a
   leitura antes do plano: os artigos próprios depois dele nunca se perdem em silêncio. A mesma regra corrigiu a 14.754: os parágrafos citados de outras leis nos
   arts. 41 a 43 deixaram de ser atribuídos a ela. O parser de lei alteradora, para normas sem
   texto compilado, fica para uma issue.

## Consequências

- O FUNDAMENTA manual de V14 aponta para o art. 6º-A (caput e § 3º) e o de V15 para o
  art. 16-A (caput e § 1º) da Lei nº 9.250 compilada, `proposto` e `curador=garimpo`, e entra
  no relatório de aprovação do escritório (`data/seed/curadoria/fundamenta.yaml`).
- RIR (Decreto 9.580/2018) e IN RFB 1.500/2014 ficam para a segunda etapa.
