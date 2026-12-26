# Segurança e LGPD

Regras curtas e o que o código já garante. Detalhes de implementação ficam em
`src/irpf_ai/core/security.py` e `src/irpf_ai/core/logging.py`.

## Dados que entram no sistema

- **Só dados sintéticos ou pseudonimizados.** As 16 declarações reais chegam anonimizadas pelo
  escritório e só nessa forma entram no sistema. Nada de dado real de cliente em git, fixtures,
  prompts de teste, logs ou no Neo4j de development e staging.
- Testes usam CPFs/CNPJs sintéticos (ex.: `529.982.247-25`, `11.222.333/0001-81`).

## CPF: pseudonimização

- CPF em claro só existe na borda de entrada. Ao passar pela camada de segurança, vira
  `pseudonimizar_cpf(cpf)`: **HMAC-SHA256** com a chave `PSEUDONIMO_KEY` sobre `cpf:<11 dígitos>`,
  em hex (64 caracteres).
  - **Estável**: mesmo CPF e mesma chave dão sempre o mesmo pseudônimo. É ele que vai em
    `PessoaFisica.id_pseudonimo` no grafo.
  - **Não reversível** sem a chave. Como o espaço de CPFs é pequeno, um hash sem chave seria
    quebrado por força bruta; por isso usamos HMAC com segredo.
  - Antes de pseudonimizar, o CPF é validado pelos dígitos verificadores. CPF inválido levanta
    `DocumentoInvalidoError`, cuja mensagem nunca traz o valor.
- **Texto livre** (ex.: pergunta do chat): `pseudonimizar_texto` troca cada CPF válido,
  pontuado ou não, por `<cpf:HEX64>` **antes** de gravar histórico, consultar cache, chamar LLM,
  auditar ou logar.
- **Trocar a `PSEUDONIMO_KEY` invalida todos os pseudônimos já gravados.** Ela é gerada uma
  vez por ambiente e não é rotacionada sem plano de migração.

## Logs

- Formato JSON (structlog) fora do ambiente local, com `request_id` em toda linha.
- **Mascaramento automático** (último passo antes de escrever, para structlog e para a stdlib):
  - Padrões de CPF/CNPJ (pontuados, só dígitos e CNPJ alfanumérico) viram `<cpf>`/`<cnpj>`
    em qualquer valor, inclusive aninhado. Sequências de 11 ou 14 dígitos são escondidas mesmo
    com DV inválido: na dúvida, esconde.
  - Números (inteiros ou float, como os de planilha importada) com 11 ou 14 dígitos na parte
    inteira viram `<cpf>`/`<cnpj>`, em valores e em chaves.
  - Campos com nome sensível (`cpf`, `cnpj`, `senha`, `password`, `token`, `secret`,
    `authorization`, `cookie`, `*_key`, `api_key`...) têm o valor trocado por `***`. Vale
    também dentro de mapas, dataclasses, modelos Pydantic e NamedTuples.
  - Objeto estruturado ou desconhecido usado como **chave** de mapa vira só o rótulo do tipo
    (`<Credencial>`), porque o texto dele perderia os nomes dos campos.
  - Registros da **stdlib** são formatados por um filtro do handler antes de qualquer
    renderização: mapas e objetos nos argumentos (`log.warning("cfg %s", dados)`) são
    sanitizados pelo nome dos campos; escalares (texto, inteiros, float, `Decimal`) nunca
    mudam de tipo, para `%d`/`%.2f` funcionarem; a string final é mascarada e os argumentos
    são descartados. Se a formatação falhar (placeholder incompatível, campo sensível em
    `%(cpf)d`), a mensagem vira `<mensagem de log não formatável: TypeError>`, sem argumentos.
  - O diagnóstico de erro de logging da stdlib (`logging.raiseExceptions`), que despeja os
    argumentos crus no stderr, fica desligado fora do ambiente de testes.
- **Exceções** são registradas só com `error_type` e `error_frames` (arquivo:linha:função),
  nunca com a mensagem nem com variáveis locais.
- O log de acesso usa a **rota-modelo** (`/v1/documents/{id}`), nunca o path cru.
  `X-Request-ID` com cara de documento (11 ou mais dígitos) é descartado.
- Clientes HTTP (`httpx`) só logam a partir de WARNING, porque em INFO logam a URL completa.
- O protocolo do driver Neo4j (`neo4j.io`) só loga a partir de WARNING, porque em DEBUG
  escreve cada `RUN` com os parâmetros.
- **Notificações do servidor Neo4j** (`neo4j.notifications`, ex.: label ou propriedade que não
  existe) têm tratamento próprio, antes da regra geral (#44). O driver loga um objeto cujo
  texto traz a consulta inteira. Um filtro dedicado troca a mensagem pelo evento
  `neo4j_notificacao` e lê do `GqlStatusObject`, um a um, só os campos conhecidos:
  - `neo4j_gql_status`;
  - `neo4j_descricao`, a descrição do servidor, SÓ para a lista fechada de status que citam
    apenas um nome do esquema: label (01N50), tipo de relação (01N51) e propriedade (01N52) que
    não existem. A descrição é mascarada inteira e só depois cortada em 500 caracteres. Nos
    demais status (ex.: 03N90, produto cartesiano; 03N91; 01N63), a descrição traz o padrão
    da consulta com literais e fica de fora;
  - `neo4j_severidade` e `neo4j_classificacao`;
  - `neo4j_linha`, `neo4j_coluna` e `neo4j_offset`.

  Os de nome inexistente (01N50, 01N51 e 01N52) saem em DEBUG: as consultas leem de propósito o
  que pode ainda não existir num ambiente (ex.: o `Apontamento` antes da primeira rodada do
  Verificador), e cada leitura gerava um aviso. Os demais seguem no nível do servidor.

  O texto da consulta, os parâmetros e o `str()`/`repr()` do objeto nunca saem. Se o driver
  mudar o objeto, o evento sai sem campos. Só esse logger ganha os campos; nos demais, objeto
  desconhecido continua virando o rótulo do tipo.
- O mascaramento é uma rede de proteção, não autorização: **não logue** payloads, textos de
  documento, perguntas ou respostas do chat. Para isso existe a auditoria no Postgres (#6), com
  o conteúdo pseudonimizado.

## Respostas da API

- Erro no formato `{"error": {code, message, request_id, details}}`, sem stack trace.
- 422 não devolve o valor enviado (`input`), que pode conter CPF.

## Link público (retrato da conversa)

O retrato público de uma conversa (`api/publico.py`, ADR 0013) só mostra o título, as perguntas resumidas, as respostas e as citações. Não leva custo, Cypher, verificação nem id interno, e passa por estas máscaras:
- **Ids pessoais** (pseudônimo de CPF, `PessoaFisica:<hex>`) viram apelido (`[pessoa-1]`) ou `[CPF]`. Documento, e-mail e telefone viram marcador.
- **Nome:** toda palavra igual a uma parte de nome ecoada das perguntas da conversa vira `[nome]`, mesmo que seja palavra comum.
  - A comparação ignora caixa, acento e as variantes de apóstrofo, hífen e espaço.
  - A palavra composta com uma parte assim sai inteira.
  - Os códigos do domínio (lista exata do seed) nunca são mascarados.
  - A palavra com forma de nome (maiúscula depois de pista de pessoa, sequência de maiúsculas) também sai.
  - **Única exceção** (#267): a citação literal da Receita, entre aspas, sai com as palavras da fonte. A cada leitura, a rota confere no grafo se o texto ainda é público, aprovado e igual ao citado (hash guardado no retrato). Sem essa confirmação, ou com o grafo fora do ar, ele sai mascarado como o resto. A regra de números vale também na citação.
- **Leitura:** o retrato é congelado na criação, mas o `GET /v1/compartilhados/{token}` aplica a máscara **vigente** ao retrato gravado.
  - A leitura só substitui por marcadores, nunca regenera conteúdo.
  - As perguntas da conversa servem só de fonte de ecos, inclusive as que ficaram fora do retrato.
  - O gravado não muda.
- **Números** (#193):
  - Toda sequência máxima de 11+ algarismos, com até 3 caracteres que não sejam letra nem vírgula entre um e o seguinte, é mascarada: `[CPF]` (11), `[CNPJ]` (14), `[número]` (12+).
  - No markdown da resposta, a regra vale por bloco visível, e o bloco proibido vira texto plano mascarado.
- Vale só no link público: o chat privado mostra o texto como é.

## Segredos

- Só em **variáveis do Railway** (por ambiente). Nunca em arquivo, código, commit, issue, PR,
  log ou mensagem.
- Para rodar algo com os segredos reais de um ambiente, use o Railway sem gravar nada em disco:
  `railway run -e development -- <comando>`.
- O `.env` local (ignorado pelo git, assim como `.env*` exceto `.env.example`) é só para
  **valores fictícios** de desenvolvimento: serviços locais em Docker e chaves inventadas.
  Nunca copie para ele um valor real do Railway.
- `Settings` guarda segredos como `SecretStr` (não aparecem em `repr`), e um erro de
  validação não ecoa o valor recebido.
- `gitleaks` roda no pre-commit e no CI (histórico completo).
- `OPENAI_API_KEY` e as credenciais do Neo4j Aura são colocadas pelos responsáveis
  (Cesar e Maestro), não pelos agentes.
