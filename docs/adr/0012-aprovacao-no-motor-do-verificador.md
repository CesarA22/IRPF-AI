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
   - o das refs estruturais que o achado cita, e o dos nós `TipoDocumento` que a regra declara confrontar mesmo quando o achado não os cita, tudo resolvido em lote (ausente conta como proposto);
   - o dos `CONFRONTA` da verificação, lidos com ela (`consultas.VERIFICACOES`), em dois casos:
     - os tipos que a regra declara em `confronta: ClassVar[tuple[str, ...]]`, com o vínculo ausente contando como proposto;
     - os tipos que o achado cita, quando a verificação os confronta;
   - os vínculos que só a regra conhece, como o `EXIGE` dos grupos em `regras.exigencias`. Eles chegam em `Achado.vinculos` (relação, pontas e status), e `motivos` nomeia cada um que não está aprovado, por exemplo `EXIGE TipoItem:TI-IMOVEL -> TipoDocumento:TD-MATRICULA proposto`. A âncora da partição da V04 também tem identidade. A consulta devolve, para cada tipo de documento, o `EXIGE` com o seu status. O achado leva esse `EXIGE` em `vinculos` e cita o `TipoDocumento` da âncora. Assim o motor confere e nomeia o nó e o `CONFRONTA` dele: `EXIGE …`, `CONFRONTA V04 -> TipoDocumento:TD-BALANCO-PARTICIPACAO …` ou `TipoDocumento:TD-BALANCO-PARTICIPACAO …`. O `status_grafo1` sem identidade continua valendo no destino, mas só gera o motivo genérico quando nada acima o explica.
2. **A base legal (`FUNDAMENTA`) não é pré-condição.** Sem vínculo aprovado, o apontamento sai normal, como pendente, divergente ou inconclusivo:
   - `base_legal` fica vazia e `base_legal_pendente = true`;
   - a base só proposta vai para `base_legal_proposta`, sinalizada e nunca como base aprovada. Ela vem do `FUNDAMENTA` proposto e não rejeitado, ou da ref de Dispositivo, Interpretacao, Fonte ou Trecho citada que está proposta. O status ausente no nó ou no vínculo conta como proposto: a consulta usa `coalesce` dos dois lados, e o NULL não some da lista.
   - **Base legal rejeitada (confirmação do Maestro na revisão do Lince):** um Dispositivo, Interpretacao, Fonte ou Trecho rejeitado pelo consultor não aparece como base legal de forma alguma. Isso vale mesmo que o próprio achado o cite: ele não entra em `base_legal`, em `base_legal_proposta`, nas refs gravadas do apontamento nem num lado de `ValorComparado` (e, por isso, nem em `valores_json`). A norma some, e os DOCUMENTOS e os VALORES ficam (rodada dirigida do Maestro):
       - sai só a ref do lado do valor comparado, que fica `None`, e o valor continua;
       - todo documento citado, inclusive o do lado oposto, segue em `documentos` (`documentos_confrontados`). Assim a regravação mantém o `FUNDAMENTADO_EM` e a recusa de evidência de outro dossiê continua valendo.

       O motor garante isso para todas as regras, mesmo que nenhuma regra de produção cite base legal num valor hoje. Rejeitado é uma decisão humana, e mostrá-lo como proposto a contradiria.
     - O apontamento não é bloqueado e mantém as citações dos documentos.
     - A referência fica só no rastro da rodada: em `Resultado.base_legal_ignorada` (`<ref> rejeitado`) e no log `verificador_base_legal_ignorada`, sem PII. Assim, quem mantém a regra pode corrigir a referência.
     - Sem outra base aprovada, o apontamento sai com `base_legal_pendente = true`.

Os campos novos vão ao nó `:Apontamento`, à listagem e à API (`AchadoOut`, `ApontamentoOut`). `base_legal_ignorada` fica só no `AchadoOut`, o relatório da rodada, e não vai ao nó. Um nó gravado antes deles é lido como `base_legal_pendente = (base_legal vazia)`. `VERSAO_MOTOR` passa a `verificador-v0.4`.

## Consequências

- No seed, todo `EXIGE` e todo `CONFRONTA` estão aprovados, menos um: o da V15 com as demonstrações da controlada (`TD-DEMONSTRACOES-CONTROLADA`). Ele entra por `confronta_propostos`, no `verificacoes.yaml`, com `status = proposto`; enquanto o consultor não aprovar, a V15 não cobra o documento (#132). A decisão é dele, sobre esse vínculo e sobre qualquer nó ou relação do seed (#219): cada carga guarda em `status_declarado` o status que o YAML declara, e a recarga só muda o `status` quando essa declaração muda (no `CONFRONTA`, pôr o tipo em `confronta` aprova, e em `confronta_propostos` volta a propor). Por isso V02, V03, V04 e V11 continuam apontando o mesmo, e a V01 também (só com a base marcada como pendente). A medição contra o gabarito não muda.
- A V01 pode tirar a conferência própria do `CONFRONTA` e declarar `confronta = fontes.TIPOS` (ajuste do Forja). O checklist do Orquestrador (#169) usa `grafo1.status_da_verificacao` para mostrar o status por linha. Se o módulo sair, a função muda de lugar e não deixa de existir.
