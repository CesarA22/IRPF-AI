# ADR 0011: Orquestrador v0, do checklist à minuta de pendências

- Status: aceito (parte 1, o checklist; parte 2, a execução encadeada); as partes 3 e 4 entram nos PRs seguintes da #169.
- Participantes:
  - Sinapse (domínio e rotas);
  - Forja (padrão da API, motor e apontamentos do Verificador);
  - Garimpo (gabaritos sintéticos).
- Contexto: o Marco 2 pede o agente da proposta que monta o checklist de documentos esperados por contribuinte, encadeia os agentes e consolida o relatório e a minuta do e-mail de pendências.

## Decisão

1. **Checklist esperado x recebido** (`agents/orquestrador/checklist.py`). É determinístico, sem LLM e sem CPF.
   - **Patrimônio:**
     - Cada item do dossiê (`ITEM_DO_DOSSIE`) entra com os grupos do `EXIGE` do seu `TipoItem`. Os documentos de um mesmo grupo são alternativos; grupos diferentes são todos exigidos.
     - Rejeitado no Grafo 1 fica fora. Proposto entra, com o status em `status_grafo1`.
     - A agregação por item e grupo é a do Verificador (`regras.exigencias.agrupar`), sem cópia.
   - **Situação do grupo:**
     - `recebido`: documento do ano-calendário do dossiê.
     - `faltando`: nenhum documento do grupo.
     - `outro_ano`: só documento de outro ano.
     - `sem_ano`: só documento sem ano.
     - `nao_exigido`: condição que não ocorreu.
     - `a_conferir`: condição sem regra no código, ou dossiê sem ano. Sem o ano, a consulta não traz movimento do ano, e isso não prova que a condição não ocorreu: a exigência condicional fica `exigido = None`, nunca `nao_exigido`.
     - Toda linha `a_conferir` traz `motivo`, uma frase fixa sem dado do contribuinte.
   - **Condições:** são avaliadas pelos movimentos do ano, com as condições que o Verificador sabe avaliar (`regras.v04.CONDICOES`, alteração societária). A de pagamento de lucros (V14) fica `a_conferir` até a regra existir. O movimento que aciona a condição é citado.
   - **e-CAC:** cada fonte pagadora do relatório pede o informe de rendimentos, e cada DARF da relação pede o comprovante. A fonte é a da V01 (`regras.fontes`): CNPJ, ano e pessoa, com as linhas da mesma fonte juntas. O 13º sozinho também é fonte e pede o informe, e as duas parcelas geram um pedido só.
     - `recebido` só sai com cobertura comprovada e cita o comprovante. A ausência de achado não basta, porque a linha pode nem ter sido avaliada (revisão do Coruja no #173).
     - DARF: o checklist usa o casamento da V03 linha a linha (`v03.conferir`), o mesmo de onde saem os achados, sem refazê-lo.
       - Linha coberta vira `recebido`, citando o comprovante.
       - Pendente vira `faltando`.
       - Ambígua, sem valor, com código fora da V03 ou com a V03 sem avaliação (rejeitada, ausente ou sem âncora) vira `a_conferir`, com o motivo.
     - Fonte: o checklist usa a cobertura da V01 (`fontes.Dados.cobrem`) e os achados de `v01.avaliar_dados`, sem refazê-los.
       - Fonte coberta por informe vira `recebido`, citando o informe.
       - Pendente vira `faltando`.
       - Em dúvida, de outro ano, sem CNPJ legível ou com a V01 (ou um vínculo dela) rejeitada vira `a_conferir`, com o motivo.
     - `status_grafo1` junta o status da Verificação, o dos tipos confrontados e o dos `CONFRONTA` (o ausente conta como proposto), como no motor. Vale inclusive na linha sem achado e quando a V03 ou a V01 não avaliam: o status do tipo ou vínculo que impediu a avaliação continua na linha.
   - **O que o checklist não faz:** não decide apontamento, que é do Verificador, e não avalia titularidade nem valor.
2. **Rotas** (padrão do `routers/verificador.py`, combinado com o Forja): sessão, CSRF nas mutações e `404 dossie_nao_encontrado`.
   - Parte 1: `GET /v1/dossies/{id}/checklist`.
   - Parte 2: `POST /v1/dossies/{id}/orquestracao` (`agents/orquestrador/execucao.py`). Cada chamada faz um passo:
     - até `limite` documentos PENDENTES do dossiê (1 a 50, padrão 10) saem da fila, com `FOR UPDATE SKIP LOCKED`, e passam pelo Extrator e pelo Classificador, no mesmo laço;
     - o Verificador roda e grava, de forma idempotente, só quando o dossiê não tem documento pendente nem em andamento;
     - a resposta traz o estado de cada etapa (ingestão, extrator, classificador e verificador) e `chamar_de_novo`;
     - chamar de novo sem nada pendente não reprocessa documento e só refaz a rodada;
     - documento `em_andamento` há mais de 15 minutos, sem ninguém o processando, volta à fila, porque a chamada que o reservou morreu. Sem isso, o cliente chamaria para sempre e o Verificador nunca rodaria. O maior lote (50) levou 30 s na medição local, e reextrair é seguro (ADR 0009). Não há limite de tentativas: isso pediria uma coluna nova na fila;
     - o classificador só sai `concluida` com todo documento da ingestão classificado ou em abstenção. Documento que saiu da fila sem isso dá `com_erro`, e o dossiê não fica `completa`. O estado no grafo e o estado na fila se cruzam documento a documento: comparar só as contagens deixaria um documento à espera do grafo esconder a falha de outro. A resposta leva só contagens;
     - production responde `503 orquestracao_indisponivel`: a cadeia grava pelo Extrator, que não roda lá (ADR 0009).
   - Próximas partes:
     - `GET /v1/dossies/{id}/relatorio?formato=json|md|xlsx`;
     - `GET /v1/dossies/{id}/minuta`: montada por código a partir dos apontamentos `decisao = 'confirmado'` e `vigente = true`.
3. **Chamadas concorrentes** (revisão do Coruja no #217). Duas chamadas para o mesmo dossiê podem correr juntas, e uma delas pode ser lenta. A mais antiga nunca desfaz o que a mais nova gravou.
   - **Posse do documento** (`db.documentos.posse`):
     - A tentativa é o id do documento mais o instante da reserva. A marcação de `concluida` ou `erro` só vale para a tentativa que ainda tem o documento.
     - Durante o processamento, uma trava do Postgres por documento fica aberta numa transação própria. O documento travado não volta à fila, por mais lenta que seja a chamada.
     - A posse é conferida de novo antes do Classificador e antes da gravação dos fatos.
     - Se o processo morre, a trava cai na hora. Se a chamada pendura, o Postgres a derruba depois de 15 minutos sem uso.
     - Cada documento em processamento usa até duas conexões: a da posse, do começo ao fim, e a do trabalho (leituras, Classificador e marcação). Por isso são no máximo 4 posses ao mesmo tempo por processo, e nunca mais que a metade do pool (`POSTGRES_POOL_SIZE` + `POSTGRES_MAX_OVERFLOW`). Sem esse teto, uma rajada de chamadas ficaria com o pool inteiro só para as posses e nenhuma terminaria.
     - Com uma conexão só no pool, a extração é recusada antes de reservar documento: `503 orquestracao_indisponivel` na rota, saída 2 no comando.
     - Se a conexão não vier no prazo, o documento volta à fila (`devolvidos`). Falta de capacidade não é defeito do documento e não vira `erro`.
   - **Rodada do Verificador** (`Dossie.verificado_em`):
     - O motor lê a marca da última rodada antes dos fatos. `gravar` a confere e a troca com o nó do dossiê travado, na mesma transação dos apontamentos.
     - Se outra rodada gravou no meio, o relatório é velho e é recusado inteiro: ele encerraria o que a outra apontou e reabriria o que ela encerrou.
     - A orquestração responde com o verificador `pendente` e `chamar_de_novo`. A rota `POST /v1/dossies/{id}/verificacoes` lê o dossiê de novo, até 3 vezes, e só então responde `409 verificacao_concorrente`.
     - Alternativa descartada: travar o dossiê durante a leitura e a gravação. Uma rodada parada seguraria todas as outras.
   - **O que sobra:** se a conexão da trava cair enquanto a gravação dos fatos está em curso, essa gravação ainda termina. Outra chamada só pega o documento depois dos 15 minutos, e gravar os mesmos fatos duas vezes não os duplica (ADR 0009).

## Medição

O gabarito é derivado no teste, como combinado com o Garimpo, a partir de três fontes:
- o `dossies.yaml`, com os documentos de cada item;
- o `gabarito.yaml`, só com as supressões de ITEM, porque as de fato (V05, V06) não são do checklist;
- o `gabarito_ecac.yaml`.

Nos 8 SINT-CT com o e-CAC carregado:
- os grupos `faltando` do patrimônio são exatamente as supressões de item;
- todo documento criado aparece `recebido` (ou `outro_ano` no caso de período da V11);
- a condicional da quotas-beta cita o movimento;
- os DARFs seguem a V03, com os pendentes do gabarito como `faltando`, e o `recebido` cita o comprovante;
- as fontes seguem a V01, com os pendentes do gabarito como `faltando` e o inconclusivo do CT-005 como `a_conferir`.

Com o grafo alterado e depois restaurado, a integração também cobre estes casos:
- V03 ou o CONFRONTA de TD-DARF rejeitado;
- código fora da V03;
- V03 proposta;
- dossiê sem ano;
- fonte só com 13º.
