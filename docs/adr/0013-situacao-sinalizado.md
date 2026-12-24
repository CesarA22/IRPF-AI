# ADR 0013: situação `sinalizado` do achado

- Status: aceito (pedido do Maestro, #132).
- Participantes:
  - Sinapse (motor e contrato);
  - Garimpo (primeiro uso, a V15);
  - Coruja (revisão).
- Contexto: algumas verificações acham algo que exige atenção humana, mas que não é falta de documento nem divergência de valor. O primeiro caso é a V15: um contribuinte com rendimentos totais acima de R$ 600 mil fica sujeito à tributação mínima, e a PoC não calcula esse imposto. Tratar isso como `pendente` poria o caso na minuta do e-mail ao cliente e distorceria a precisão das pendências.

## Decisão

1. **Situação nova no contrato:** `Situacao = pendente | divergente | inconclusivo | sinalizado`. O `sinalizado` não leva `motivo`, que continua só no `inconclusivo`. Constantes em `contrato.py`:
   - `PENDENCIAS = {pendente, divergente}`: o que é pendência;
   - `ATENCAO = sinalizado`.
2. **No motor, destino como o dos outros.** Com tudo aprovado, o achado `sinalizado` vira apontamento: é gravado no Grafo 2 com `situacao = 'sinalizado'` e aparece na API. Com elemento só proposto, vai para o DESTINO `sinalizados`, como qualquer achado. São coisas diferentes:
   - a SITUAÇÃO `sinalizado` diz o que a regra achou;
   - o DESTINO `sinalizados` diz que um elemento do Grafo 1 ainda não está aprovado (ADR 0012).
3. **Decisão humana, como nos outros.** O consultor marca "ciente", que é a confirmação (`decisao = confirmado`), ou descarta com motivo. A rota de decisão é a mesma.
4. **Não é pendência:**
   - não entra na minuta do e-mail de pendências do Orquestrador (#169, parte 4: a minuta usa só `PENDENCIAS`);
   - não conta como pendência no checklist (o checklist vem do EXIGE e do e-CAC, não dos apontamentos);
   - aparece no relatório do dossiê numa seção própria (#169, parte 3).
5. **Métricas:** fica fora da detecção e da precisão de pendências e divergências e é contado à parte. `GET /v1/verificador/precisao` traz `atencao`, no total e por verificação, com cientes, descartados e abertos. A medição contra o gabarito (Garimpo) separa o sinalizado das supressões e divergências do mesmo modo.

## Consequências

- A V15 (Garimpo) pode emitir `situacao = 'sinalizado'` sem tocar no motor.
- O relatório e a minuta do Orquestrador, ainda por fazer, usam `PENDENCIAS` e `ATENCAO`, e nunca a lista de situações escrita à mão.
- Um apontamento gravado antes desta mudança nunca é `sinalizado`, então a leitura e a precisão antigas não mudam.
