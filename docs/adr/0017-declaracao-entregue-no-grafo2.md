# ADR 0017: Declaração entregue do próprio ano no Grafo 2 (#343)

- Status: proposto
- Data: 2026-12-30
- Contexto: issue #343. O leitor do arquivo do programa (DBK, #336, ADR 0016) e a pseudonimização local com a chave do destino (#340) já existem. Falta levar ao Grafo 2 a declaração **entregue do mesmo ano-calendário** do dossiê. Ela serve de referência do que foi declarado, enquanto os documentos de comprovação ainda não entraram. Este ADR estende o ADR 0006, que trata só da declaração do exercício **anterior**, e mantém o contrato do ADR 0003.

## Decisões

1. **Um `Dossie` por titular e exercício.**
   - O id `CT-1NN` vem de um manifesto local. O mapa entre esse id e a origem do material nunca entra no repositório nem no grafo.
   - Atributos: `exercicio` e `ano_calendario` da declaração, `status = aberto` e `documentos_carregados = false`, porque os documentos de comprovação ainda não foram carregados.
   - `status` e `documentos_carregados` só são gravados quando o dossiê não os tem. Depois disso, o status é de quem conduz o dossiê e a marca é da carga dos documentos. O dossiê é gravado com `SET +=` e uma recarga não apaga o que outras etapas gravaram nele.
   - Com o Sinapse ficou combinado: marca ausente vale `true`. Com `false`, pendências, completude e verificações dizem "os documentos do dossiê CT-1NN ainda não foram carregados" e citam o `Dossie`, em vez de listar cada item sem documento.
2. **O DBK vira um `Documento` com `tipo_codigo = TD-DECLARACAO-ENTREGUE`.**
   - A chave é o sha256 do JSON pseudonimizado (`serializar`, #340), por isso muda com a chave do ambiente. O original nunca é chave nem sai da máquina.
   - O documento `INTEGRA` o dossiê, fica `EM_NOME_DE` o titular, `REFERE_SE_A` cada item que declara e é a origem (`EXTRAIDO_DE`, confiança 1,0) dos saldos e dos fatos.
   - O tipo entra no seed com `classificavel: false`. Só esta carga determinística o produz, e ele não é classe do Classificador (`taxonomia.de_seed` e a consulta da taxonomia o deixam de fora). A cobertura de cenários dos evals passa a exigir só os tipos classificáveis.
3. **Pessoas e isolamento.**
   - Titular e dependentes são `PessoaFisica {id_pseudonimo, rotulo}`. O `id_pseudonimo` é o HMAC com a chave do destino, já calculado pelo #340. Nome nunca entra.
   - A pessoa é a única coisa compartilhada entre dossiês: quem é titular num dossiê e dependente noutro é um nó só, com o rótulo de titular. Pessoas não levam escopo de dossiê e são gravadas com `SET +=`.
   - **Toda chave própria leva o dossiê e a versão** (`<CT>/<versão>/...`; a versão vem do hash do documento, escrita sem algarismos). Nenhum item, fonte ou pagamento de um titular se funde com o de outro, nem uma versão com outra. É a regra do Maestro na rodada 1 do #346.
   - A fonte pagadora e o beneficiário não viram nó compartilhado. O CNPJ (só letras e algarismos) e o nome da empresa vão no próprio fato, em `contraparte_cnpj` e `contraparte_nome`, o mesmo campo que o Extrator usa. O beneficiário PF vai em `contraparte_pseudonimo`. Só a pessoa que também é titular ou dependente na carga ganha a relação `CONTRAPARTE`, para as operações entre familiares (C6).
4. **Bens e dívidas.**
   - Cada um vira `ItemPatrimonial` do titular (`POSSUI {percentual: 100}`), com `tipo_codigo` pela tabela versionada grupo/código → `TipoItem` (`data/seed/declaracao/mapeamento.yaml`), por correspondência exata.
   - Sem tipo no núcleo, `tipo_codigo` fica nulo: é candidato para a evolução da ontologia, contado no relatório.
   - O país vem só pelo código do programa e precisa estar na tabela; senão, a carga recusa. O código 077 (Bahamas) entrou pela tabela pública de países do programa.
   - Cada item tem os saldos de 31/12 dos dois anos da ficha, com `fonte_dado = declaracao`, `base = custo` e `moeda = BRL`. O saldo do ano-calendário põe o item no escopo do dossiê (ADR 0003).
   - Os ids dos itens e dos fatos usam sufixo sem algarismos, para nunca formar um CPF com o vizinho.
5. **Fatos.**
   - Rendimentos de PJ e pagamentos viram `FatoFiscal`: `natureza` `rendimento_tributavel_pj` ou `pagamento_dedutivel`, `fonte_dado = declaracao`, o `ano_calendario`, o código exato da Receita no pagamento e a `secao`: o número da `SecaoDeclaracao`, 3 para rendimentos de PJ e 9 para pagamentos.
   - As relações seguem o #11: `CONTEM` do dossiê e `BENEFICIARIO` para o titular. A contraparte segue o item 3.
   - Nesta versão, o pagamento feito por dependente ou alimentando também aponta o titular como `BENEFICIARIO`, porque o campo do DBK que diz quem pagou ainda não é lido.
6. **Grafo 1 por código exato.** O plano cita o Grafo 1 só por código: o `TipoDocumento`, os `TipoItem` e as `SecaoDeclaracao` dos fatos. Uma guarda de existência aborta a transação se algum deles faltar no destino. Por isso o seed com `TD-DECLARACAO-ENTREGUE` precisa estar carregado antes, também em production.
7. **Uma versão por titular e exercício.**
   - Na ordem: a versão confirmada pelo escritório (`confirmado`, o sha256 do DBK no manifesto); depois a retificadora; depois a data do arquivo mais recente.
   - Cópias idênticas contam como uma versão, com a data da cópia mais recente, para a escolha não depender da ordem dos arquivos. Empate recusa. Versões de titulares diferentes no mesmo dossiê recusam.
   - O relatório registra o motivo ("versão única", "retificadora", "escolhido pela data do arquivo", "versão confirmada pelo escritório") e as versões descartadas, só pelo prefixo do hash e pela data.
   - **Em production**, dossiê com mais de uma versão e sem confirmação fica fora da carga ("versão a confirmar"). A entrada oficial (#303) não apaga, e trocar a versão depois deixaria itens da versão errada.
8. **Só `ok` e sem pendência carregam.** Declaração com `status` diferente de `ok`, ou saída do #340 com pendência de revisão, recusa antes de qualquer plano. Antes de mapear, os bytes do JSON passam de novo pela mesma conferência do #340.
9. **Carga.**
   - Um plano só para todos os dossiês do manifesto, `carga = declaracao_entregue`, `versao_carga` pelo hash do conteúdo, `MERGE` pelas chaves do ADR 0001 e relações marcadas com o dono.
   - Os nós próprios do dossiê levam `escopo_carga = <id do dossiê>`.
   - Guardas abortam a transação antes de qualquer `MERGE` nestes casos:
     - um nó do plano já existe com outro dono;
     - um nó próprio existe sem dono e não foi retirado por esta carga;
     - o nó é sintético (#11);
     - também contra o que já está no grafo, o dossiê já tem outro titular ou outro exercício, ou o titular já tem outro dossiê no exercício (ser dependente em outro dossiê continua valendo);
     - **em production**, o dossiê já tem declaração entregue de outro hash.
   - Em development e staging, o que saiu do plano é retirado (varredura do dono). Uma nova versão do mesmo titular entra com chaves novas e a anterior sai inteira. Na reinclusão, o nó retirado por esta carga e preservado por vínculo externo perde as marcas de retirada (ADR 0006).
   - **Em production, o plano vai sem varredura** e passa pela entrada oficial do #303, que desfaz a transação se algo for apagado ou perder propriedade. O teste de integração aplica o plano de production por essa entrada.
10. **Privacidade.**
    - A chave vem das variáveis do ambiente de destino (`railway run -e <env>`), fica só em memória e é recusada se `APP_ENV` não for o destino.
    - O texto livre de cada dossiê é limpo também com os identificadores dos outros dossiês da mesma carga (duas passadas: a conta de um parente citada numa discriminação vira `<CONTA>`). Agência e conta em texto livre, com ou sem a outra palavra (agência e conta, C/P, poupança), entram na limpeza e no detector.
    - O plano e o relatório só são gravados fora de repositório git, por troca atômica, e só se a conferência do #340 der zero nos bytes, antes e depois do disco, com o dicionário de cada dossiê.
    - No plano, o JSON é lido e só os tokens que o código gera viram marcador: números e textos que são exatamente um hash de 64 hex. Todo outro texto passa inteiro. O relatório é conferido como texto, e nele só os hashes de 64 hex viram marcador.
    - A saída do comando traz só ids de dossiê, motivos, contagens, hashes e o caminho do plano. Erro inesperado sai só com o tipo.
    - Production nunca é carregado pelo comando: o plano, com o SHA-256, vai para o roteiro da entrega e o Farol o aplica (#301).

## Consequências

- Os dossiês reais pseudonimizados entram no Grafo 2 sem documentos de comprovação. Enquanto `documentos_carregados = false`, o Verificador não pode apontar falta de documento item a item. Isso é tratado no motor do Verificador, num PR próprio, antes de qualquer carga em production.
- Bens sem `TipoItem` no núcleo ficam com tipo nulo. Eles alimentam o relatório de evolução da ontologia, e um tipo novo só entra com aprovação.
- Uma nova versão confirmada pelo escritório para um dossiê já carregado em production precisa de decisão do Maestro e do Cesar, porque a entrada oficial não retira os itens da versão anterior.
