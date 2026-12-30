# ADR 0015: contas, papéis e operação (contrato da API)

- Status: aceito como CONTRATO; a implementação vem em #201 (contas), #202 (telemetria e estatísticas) e #203 (fixar e exportar).
- Participantes:
  - Forja (API, gravação e segurança);
  - Vitral (telas: #204 e a parte web do #203);
  - Sinapse (telemetria do agente, #215);
  - Lince (revisão de segurança) e Coruja (revisão do #202 e do #203).
- Contexto:
  - A PoC tem um usuário só (`APP_USER`/`APP_PASSWORD`, #59). O Cesar pediu, em 23/12/2026, contas com papéis, troca obrigatória de senha, redefinição pelo admin, painel de admin com uso e estatísticas, e conversas fixadas e exportáveis.
  - Este ADR fecha o contrato antes da implementação, para o Vitral montar as telas contra ele. As rotas já estão no OpenAPI (`/openapi.json`) e respondem 501 `nao_implementado` até a issue de cada uma entrar. Os modelos são os definitivos.

## Decisão

1. **Contas e papéis** (#201).
   - Papéis: `admin` e `usuario`. O admin faz tudo o que o usuário faz e, além disso, gerencia as contas e vê as estatísticas.
   - Conta: `id` (hexadecimal de 32), `usuario` (o login: 3 a 64 caracteres de `a-z`, `0-9`, `.`, `_` e `-`, guardado em minúsculas e único), `nome` (o de exibição, de 1 a 120 caracteres, que o web usa na saudação), `papel`, `ativa` e `troca_de_senha_obrigatoria`, mais as datas de criação, do último acesso e da última troca de senha.
   - Conta (cont.): `senha_temporaria_expira_em`, a validade da temporária pendente (null se não há).
   - **Senha** (decisão do Maestro no #251; NIST SP 800-63B-4, para login de fator único):
     - hash **argon2id** (`argon2-cffi`), nunca em log, resposta, auditoria nem mensagem de erro;
     - de **15 a 128** caracteres, com espaço e qualquer Unicode imprimível, normalizada em **NFKC antes do hash** (também no login);
     - **sem** regra de composição (maiúscula, símbolo) e **sem** troca periódica: a troca é só no primeiro login, na redefinição pelo admin ou por suspeita;
     - recusa a senha de uma **lista local de senhas comuns ou vazadas**, versionada no repositório, a senha igual ou contida no login ou no nome, e a igual à temporária;
     - **regras da implementação** (`core/senha.py`, PR A1 da #201; decisões do Maestro na #201):
       - as comparações são na forma de comparação (NFKC, sem caixa, sem acento — sem marcas combinantes de qualquer tipo, categoria M, o que inclui o seletor de variação do emoji —, sem espaço, invisível de formatação Cf nem separador: `.`, `_`, `-`, apóstrofo, crase e travessões), contra a senha INTEIRA, nunca por pedaço da lista (NIST). Na forma de comparação, os algarismos valem pelo valor em TODAS as regras: os derivados do login e do nome, a igualdade com a temporária e a atual, a lista, a repetição, a sequência e a contagem dos 8 úteis. Convertem para o algarismo ASCII os caracteres com valor de dígito no Unicode: `Nd` (arábico-índicos, devanágari, largura cheia) e os `No` que têm a propriedade de dígito ("❶" vira "1"). Numerais sem valor de dígito (a fração "½", os romanos) não convertem e seguem as outras regras. Com o login `teste2026`, as grafias ASCII, largura cheia e arábico-índica dão o mesmo `senha_igual_usuario`. A ORDEM é: o caractere ORIGINAL com valor de dígito vira o algarismo ASCII e, DEPOIS, a NFKC, só na comparação. Assim "⑴" (U+2474 a U+247C) é 1, e não "(1)", e U+1F101 a U+1F10A é o algarismo, e não ele seguido de vírgula: a pontuação que a própria normalização criaria não conta como útil (19 dos 808 caracteres com valor de dígito do Python 3.12). As partes do nome e do login também se dividem depois da conversão. O hash e o comprimento (o mínimo de 15) continuam só com a NFKC: a senha gravada não muda, só a forma usada para comparar (decisões do Maestro na #201);
       - **`senha_curta`** também quando sobram menos de 8 caracteres úteis NA FORMA DE COMPARAÇÃO (sem espaços, Cf, separadores e marcas combinantes, categoria M): para a pessoa, o motivo é tamanho. Os 15 continuam contando os espaços, em *code points* depois do NFKC;
       - **`senha_igual_usuario`** também para a senha que CONTÉM o login, uma parte do login, o nome inteiro ou uma parte do nome com 6 ou mais caracteres (os derivados do username que a NIST manda recusar; o hífen e o apóstrofo separam as partes). Com 6, o login curto não recusa frase legítima ("sala" em "uma salada");
         - **limite conhecido:** o nome de partes curtas em outra ordem ("souzaanalia" para "Ana Lia Souza", todas as partes com menos de 6) não é derivado. Valem o nome inteiro na ordem, as partes com 6 ou mais e o que está contido no nome: detectar permutações daria mais falso positivo do que protege (decisão do Maestro na #201);
       - **`senha_comum`**:
         - a lista, com as senhas comuns curtas (a senha completada com espaços ou separadores reduz a elas), os nomes e os clichês comuns no Brasil ("eu te amo muito") e os prefixos de 15 das entradas longas;
         - a palavra comum com o resto simples, antes ou depois. A palavra é da lista ou das bases, que incluem as palavras do contexto (o serviço e o escritório), também em leet, até sem nenhuma letra (`p4ssw0rd`, `7357`): o leet procura só essas palavras, de 4 ou mais letras. O trecho do teclado e a sequência de letras também valem como palavra, sem leet. O resto simples é: símbolos e até 4 algarismos quaisquer, ou uma contagem, sequência, repetição, data ou anos ("Senha123!@#$%^&", "!!p4ssw0rd2026!!", "flamengo15031985", "a1b2c3d4e5f6g7h8");
         - o teclado (fileiras e diagonais QWERTY, AZERTY e ABNT2) e as fileiras de símbolos com shift;
         - a repetição de uma unidade de qualquer tamanho até a metade, com até 2 caracteres a mais nas pontas ("senha123senha123");
         - a sequência no esqueleto alfanumérico: pura ou em pares, também com vírgulas, parênteses e outros sinais no meio ("1,2,3,4,5,6,7,8");
         - o palíndromo de uma metade esperada, com até 2 caracteres a mais nas pontas ("12345678987654321", "qwertyuioppoiuytrewq");
         - o mesmo caractere 5 vezes seguidas (o enchimento), na NFKC dos algarismos pelo valor, com os espaços e os sinais: dois 1 ASCII, dois 1 arábico-índicos e mais um 1 são 5 iguais;
       - a temporária e a atual são comparadas na forma de comparação, e a senha nova que as contém também é recusada (`senha_igual_temporaria`, `senha_igual_atual`);
       - a forma tem de ser estável (UAX #15, §12.1, como a NIST pede): code point não atribuído ou surrogate isolado é requisição malformada, 422 `validation_error`, sem código novo. O caractere de controle (Cc, inclusive tab e quebra de linha) também: não se digita numa senha, e um formulário pode tirá-lo sem avisar (decisão do Maestro na #201);
       - a senha com mais de 128 depois do NFKC é recusada (`senha_longa`) antes de ser percorrida: a entrada que o NFKC expande (até 18 vezes por caractere) custa só o NFKC;
       - o argon2 (64 MiB por cálculo) roda num executor próprio de 2 threads, sem ocupar o executor padrão; o hash fictício da conta inexistente é calculado na subida, e o hash gravado inválido (corrompido, nulo ou não ASCII) também paga o custo, para o tempo não revelar nada;
       - **casos compartilhados:** `data/seed/senha/politica_de_senha_casos.json` traz, para cada caso sintético, a entrada, a forma reduzida, os úteis e o código esperado. A verdade é a da API, e os testes dela leem o arquivo. A cópia do web (`web/src/test/politica-de-senha.casos.json`) é idêntica byte a byte, e um teste falha se divergir: as telas do #204 leem a mesma conta (decisão do Maestro na #201);
     - o 422 tem UM contrato (`ErrorResponse`), com um código estável por regra, sem ecoar a senha: `senha_curta`, `senha_longa`, `senha_comum`, `senha_igual_usuario`, `senha_igual_temporaria` e `senha_igual_atual` (na troca voluntária, a nova igual à atual). O tamanho conta os *code points* DEPOIS do NFKC (a tela faz a mesma conta). O schema publica os limites (`minLength` 15, `maxLength` 128); acima de 1.024 caracteres, a requisição é malformada (`validation_error`).
   - **Senha temporária:** é do SISTEMA, nunca digitada pelo admin. Aleatória (`secrets`), com 20 caracteres ou mais, e expira em 72 h. Vale para entrar ATÉ A TROCA (dentro do prazo): a sessão aberta com ela só serve para trocar a senha, e quem fecha a aba antes de escolher a nova entra de novo com ela; depois da troca, nunca mais. Aparece só na resposta que a cria, e é gravada só como hash. Vale até a troca ou até a expiração, o que vier primeiro. Vencida e CERTA, o login dá 401 `senha_temporaria_expirada`, que só aparece depois que a senha confere (não revela quais contas existem) e conta no limite de tentativas, como qualquer falha de login; o admin vê a validade na conta (sugestão do Vitral, decisão do Maestro no #251).
   - **Limite bruto da requisição:** 1.024 caracteres no login, igual ao da troca (o NFKC encolhe a entrada: uma senha aceita na troca precisa caber no login).
   - **Bootstrap, regras da implementação** (decisões do Maestro na #201):
     - o nome é o `APP_USER` como configurado, o login é ele em minúsculas, e a troca não é obrigatória;
     - sem NENHUM admin ativo, a conta `APP_USER` que já existe volta como admin ativo, sem tocar na senha (a porta de emergência de quem controla as variáveis), com log e auditoria;
     - a `APP_PASSWORD` vale só na criação. Fora da política, sai um aviso no log, sem o valor;
     - `APP_USER` fora do formato, ou com cara de documento, derruba a subida sem repetir o valor. O Postgres fora do ar não derruba.
   - **Bootstrap idempotente:** na subida da api, se não existir nenhum admin ativo, cria o admin de `APP_USER`/`APP_PASSWORD`. Se ele já existe, não muda nada, nem a senha. As conversas de antes das contas passam a esse admin na migração.
   - Não há exclusão de conta: desativar mantém a auditoria e as conversas.
2. **Sessão** (o cookie e o CSRF de hoje continuam).
   - `POST /v1/sessao` com `usuario` e `senha`. Conta inativa, usuário inexistente e senha errada dão a mesma resposta, 401 `credenciais_invalidas`, no mesmo tempo (o usuário inexistente também passa por uma verificação argon2). O limite por IP do #95 continua.
   - A resposta (`SessaoResponse`) ganha o `id` da conta (a gestão de usuários reconhece a linha da própria pessoa), `nome`, `papel` e `troca_de_senha_obrigatoria`; o `usuario` é o login canônico, em minúsculas. `GET /v1/sessao` devolve o mesmo.
   - **Troca obrigatória:** enquanto `troca_de_senha_obrigatoria` for verdadeiro, a sessão só serve para `GET` e `DELETE /v1/sessao` e para `POST /v1/sessao/senha`. Todo o resto responde 403 `troca_de_senha_obrigatoria`.
   - **Troca pelo próprio usuário:** `POST /v1/sessao/senha` com `senha_atual` e `senha_nova`. A senha atual errada responde 403 `senha_atual_incorreta` e conta no mesmo limite do login (429 `muitas_tentativas`, com `Retry-After`). Com sucesso, TODAS as sessões do usuário, inclusive a atual, deixam de valer, e a resposta grava um cookie novo e devolve a `SessaoResponse` nova, com outro CSRF.
   - **Implementação** (decisões do Maestro na #201):
     - a sessão no Redis leva o id e a versão da conta; o contador fica no Postgres (`usuarios.versao_sessao`) e sobe na mesma transação da mudança e da auditoria;
     - a cada requisição, a conta é lida pela chave primária: o nome, o papel e a troca pendente são sempre os atuais. Desativada ou com outra versão, 401 `sessao_necessaria`;
     - o 403 `troca_de_senha_obrigatoria` vale também para `/openapi.json` e `/docs`.
   - A sessão no Redis passa a levar o id da conta. Uma versão de sessão por conta (contador) invalida todas as sessões dela de uma vez: na troca de senha, na redefinição pelo admin, na desativação e na **mudança de papel** (o admin que passa a usuário não fica com a autorização antiga numa sessão aberta; a #201 prova com a sessão já aberta no momento da mudança).
3. **Administração das contas** (só admin; o usuário recebe 403 `papel_insuficiente`).
   - `GET /v1/admin/usuarios`: as contas, em ordem de nome, sem paginação (é uma PoC de escritório).
   - O `nome` é gravado sem espaços nas pontas e recusado se ficar vazio (422 `validation_error`), como o título da conversa.
   - `POST /v1/admin/usuarios`: cria com `usuario`, `nome` e `papel`, sem senha. A resposta (`ContaCriada`) traz a conta, a `senha_temporaria` e o `expira_em`; a conta nasce com troca obrigatória. O login repetido dá 409 `usuario_existente`.
   - `PATCH /v1/admin/usuarios/{usuario_id}`: muda `nome`, `papel` e `ativa`. Mudar o papel ou desativar invalida as sessões da conta. O admin não muda o próprio papel nem desativa a si mesmo (409 `proprio_usuario`), e o sistema nunca fica sem admin ativo (409 `ultimo_admin`).
   - `POST /v1/admin/usuarios/{usuario_id}/senha`: a redefinição, sem corpo. Gera uma temporária nova (`SenhaTemporaria`), marca a troca obrigatória e invalida todas as sessões da conta. A própria senha não se redefine por aqui (409 `proprio_usuario`): a troca é por `POST /v1/sessao/senha`, que exige a atual.
   - O id desconhecido dá 404 `usuario_nao_encontrado`.
   - **Implementação** (#201): o login e o nome com cara de documento (CPF, CNPJ ou 11 algarismos), e o nome com caractere de controle, dão 422 `validation_error`. As mudanças de papel e de situação passam por uma trava: dois admins que se desativam ao mesmo tempo nunca deixam o sistema sem admin. Toda resposta de `/v1/admin/` sai com `Cache-Control: no-store`.
4. **Isolamento por dono.**
   - Toda conversa tem dono. Listar, ler, renomear, arquivar, excluir, restaurar, compartilhar, fixar e exportar valem só para as conversas do próprio dono, também para o admin: o painel mostra números, nunca conteúdo.
   - A conversa de outro dono responde 404 `conversa_nao_encontrada`, igual à inexistente, sem revelar que existe.
   - O chat grava o turno na conversa do dono da sessão. O `conversation_id` de outro dono é tratado como inexistente.
   - O link público (#59) continua sem sessão; revogar e criar continuam com o dono.
   - **Implementação** (#201): `conversas.dono_id`. As conversas de antes das contas passam à conta `APP_USER` na SUBIDA da api (a migração roda antes de ela existir), e só quando ela é admin ativo. Senão ficam sem dono, invisíveis para todos, com aviso no log só da quantidade; nunca vão para outro admin (decisão do Maestro no #317). A memória do chat no Redis é por dono e conversa: o id pode ser reusado por outra conta. O playground não tem conta: as conversas dele ficam sem dono e passam ao admin na subida seguinte.
5. **Auditoria das contas.**
   - Tabela própria, só de inclusão. Eventos: `login`, `login_falhou`, `logout`, `senha_trocada`, `senha_redefinida`, `usuario_criado`, `usuario_alterado` (quais campos, sem valores), `sessoes_invalidadas` e `conversa_exportada`.
   - Cada evento grava quem fez, sobre quem e quando. Nunca a senha, o hash, o token nem o login digitado numa falha.
6. **Telemetria e estatísticas** (#202).
   - **Gravação:** um registro por turno em `turno_telemetria`, com conversa, turno, conta, data e o JSON de `TelemetriaTurno` (`agents/answer/telemetria.py`, #215), que não tem texto livre.
   - **Sem duplicar:** `mensagens.resultado` e `chat_audit.result` deixam de levar `usage` e `usage_calls`. O que é medida mora só na telemetria. Um teste confere as três gravações.
   - **API:** `GET /v1/admin/estatisticas?de=&ate=&usuario_id=`, só admin.
     - Período em dias de BRASÍLIA (`America/Sao_Paulo`), com os dois extremos inclusos; o padrão são os últimos 30 dias, incluindo `ate` (`de` = `ate` menos 29 dias; `ate` = hoje em Brasília), e o máximo, 366. A pergunta das 21h30 conta no dia em que foi feita (pedido do Vitral).
     - Devolve `geral`, `por_usuario` (todas as contas, com zero quando não há uso, em ordem de nome) e `por_dia` (todos os dias do intervalo, com zero). Com `usuario_id`, os três são só dessa conta; id desconhecido dá 404 `usuario_nao_encontrado`. O `ultimo_uso_em` é o de sempre, não só do período.
     - Indicadores: turnos, conversas, contas com uso, abstenções e os motivos, acertos de cache, a mediana da confiança das respostas (sem as abstenções; `null` sem respostas), latência total do turno (p50 e p95), tokens (entrada, entrada em cache e saída), custo em dólares, erros do provedor por classe e citações por status. Os mapas trazem só as chaves que ocorreram.
     - **Medição incompleta:** os turnos gravados antes da telemetria (#215, #252) contam em `turnos` e em `turnos_sem_medicao`, mas não em tokens, custo nem erros: a ausência de medição nunca vira zero (sugestão do Lince). O `custo_usd` é a soma das chamadas COM preço, e `chamadas_sem_preco` diz quantas ficaram de fora (a tela: "US$ 12,40, sem contar 3 chamadas sem preço").
     - Nada de texto: nem pergunta, nem resposta, nem título.
7. **Fixar** (#203).
   - `PATCH /v1/conversas/{id}` ganha `fixada` (verdadeiro ou falso), e a `ConversaResumo`, o campo `fixada`.
   - **Ordem da lista:** primeiro as fixadas, em ordem alfabética do título (sem acento e sem caixa, com desempate pelo id), todas na primeira página e FORA do `limite`; depois as outras, como hoje (`atualizada_em`, pelo cursor). As páginas seguintes têm só as não fixadas. Com `q`, as fixadas que casam também vêm na frente, na mesma ordem.
   - No máximo 20 fixadas por dono: a 21ª dá 409 `limite_de_fixadas`.
   - Arquivar desfixa. A conversa arquivada não pode ser fixada: 409 `conversa_arquivada`. O `PATCH` julga o estado FINAL: `{"arquivada": false, "fixada": true}` desarquiva e fixa (o "Desfazer" de arquivar uma fixada).
   - Restaurar uma fixada excluída nunca falha: ela volta fixada, ou sem fixar se o dono já tem 20.
   - `fixada` é obrigatória na `ConversaResumo` (sem valor padrão, para o tipo gerado não sair opcional).
8. **Exportar** (#203).
   - `GET /v1/conversas/{id}/exportacao?formato=txt|json`: o arquivo para baixar (`Content-Disposition: attachment`, com `conversa-<id>.txt` ou `.json`).
   - O conteúdo é o mesmo da leitura da conversa (`GET /v1/conversas/{id}`), com o CPF já pseudonimizado como foi gravado.
   - **JSON** (`ConversaExportada`, `versao` = `exportacao-1`): título, datas e as mensagens, com papel, conteúdo, data, o `estado` da pergunta (`erro`, `interrompida`...), a `abstencao` da resposta, as `afirmacoes` (cada frase com as suas refs) e as citações (ref, label, texto e status).
   - **TXT:** para ser lido por gente. Um cabeçalho (título, data da conversa e da exportação), datas no horário de Brasília, sem a marcação do markdown (`**`, `|---|`), e, para cada turno, "Pergunta:", "Resposta:" e "Fontes:" numeradas, com cada frase levando o número das suas. O estado da pergunta e a abstenção vêm por extenso.
   - Exportar fica na auditoria.

9. **Erros.** Todo 422 destas rotas é `ErrorResponse`, nunca o `HTTPValidationError` padrão do FastAPI: `validation_error` para a requisição malformada, os códigos da senha (item 1) e `periodo_invalido` nas estatísticas.

## Consequências

- O web gera os tipos destas rotas pelo OpenAPI publicado pela api (`openapi-typescript`), em vez de escrevê-los à mão.
- Até cada issue entrar, a rota responde 501 `nao_implementado`, com sessão, CSRF e papel conferidos como na implementação. O campo novo da sessão (`papel`) já vem preenchido: com o usuário único de hoje, `admin`.
- Mudar um modelo daqui é mudança de contrato: o teste `tests/unit/test_contrato_operacao.py` confere caminhos, métodos, respostas e campos obrigatórios, e falha antes de o web descobrir.
- A troca de senha invalida todas as sessões da conta, também a de outro navegador. É o comportamento esperado de quem troca a senha porque desconfia de algo.
- Sem exclusão de conta, o número de contas só cresce. Para uma PoC de escritório, isso é aceitável.
