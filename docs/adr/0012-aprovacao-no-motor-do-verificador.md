# ADR 0012: aprovação do Grafo 1 no motor do Verificador

- Status: aceito (decisão do Maestro, #132).
- Participantes:
  - Sinapse (motor);
  - Forja (revisão e ajuste da V01);
  - Lince (revisão).
- Contexto: a regra de produto 5 diz que só elementos aprovados geram apontamentos. Cada regra conferia parte dessa aprovação por conta própria: a V01 usava `regras/grafo1.py` e o motor via a Verificação e as refs citadas. Com isso, a mesma conferência ficava em mais de um lugar. Também não havia regra explícita para a base legal sem vínculo aprovado.

## Decisão

A conferência fica no motor (`checks/verificador/motor.py`), para todas as verificações e num lugar só. Ela separa dois casos.

1. **Elementos estruturais precisam estar aprovados:** `Verificacao`, `CONFRONTA`, `EXIGE`, `TipoItem` e `TipoDocumento`. Se um deles não estiver aprovado, o achado não vira apontamento. Ele vai para `sinalizados` (proposto ou ausente) ou para `rejeitados`, e `Resultado.motivos` diz qual elemento e em que status. O motor confere:
   - o status da Verificação;
   - o das refs estruturais que o achado cita, resolvidas em lote (ausente conta como proposto);
   - o dos `CONFRONTA` da verificação, lidos com ela (`consultas.VERIFICACOES`), em dois casos:
     - os tipos que a regra declara em `confronta: ClassVar[tuple[str, ...]]`, com o vínculo ausente contando como proposto;
     - os tipos que o achado cita, quando a verificação os confronta;
   - o `status_grafo1` da regra, para os vínculos que só ela conhece (o `EXIGE` dos grupos, em `regras.exigencias`).
2. **A base legal (`FUNDAMENTA`) não é pré-condição.** Sem vínculo aprovado, o apontamento sai normal, como pendente, divergente ou inconclusivo:
   - `base_legal` fica vazia e `base_legal_pendente = true`;
   - a base só proposta vai para `base_legal_proposta`, sinalizada e nunca como base aprovada. Ela vem do `FUNDAMENTA` proposto e não rejeitado, ou da ref de Dispositivo, Interpretacao, Fonte ou Trecho citada que não está aprovada.

Os campos novos vão ao nó `:Apontamento`, à listagem e à API (`AchadoOut`, `ApontamentoOut`). Um nó gravado antes deles é lido como `base_legal_pendente = (base_legal vazia)`. `VERSAO_MOTOR` passa a `verificador-v0.4`.

## Consequências

- No seed, todo `CONFRONTA` e todo `EXIGE` está aprovado. Por isso V02, V03, V04 e V11 continuam apontando o mesmo, e a V01 também (só com a base marcada como pendente). A medição contra o gabarito não muda.
- A V01 pode tirar a conferência própria do `CONFRONTA` e declarar `confronta = fontes.TIPOS` (ajuste do Forja). O checklist do Orquestrador (#169) usa `grafo1.status_da_verificacao` para mostrar o status por linha. Se o módulo sair, a função muda de lugar e não deixa de existir.
