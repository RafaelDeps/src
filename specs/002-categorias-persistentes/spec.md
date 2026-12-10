# Feature Specification: Categorias inferidas persistentes, CI sem API paga e fallback para modelo local

**Feature Branch**: `002-categorias-persistentes`

**Created**: 2026-12-09

**Status**: Rascunho (clarificado)

**Input**: User description: "Criar um novo spec para não haver a etapa de enriquecimento do CI (a não ser que haja uma solução alternativa gratuita e permanente, sem riscos de APIs gratuitas tornarem-se pagas), de modo a guardar as categorias já inferidas e reaplicá-las a cada semana. Assim, só ações novas ficariam sem categoria. Quando rodando localmente (fora do CI) e encontrarem-se erros na Mistral (por falta de conta paga, por exemplo), usar um modelo local sem problemas de licença."

## Contexto

O enriquecimento preenche, quando vazios no SRC, a "Grande área conhecimento" (tabela CNPq, 9 opções) e a "Área temática principal" (8 opções de extensão), a partir do título e do resumo da ação. O resultado é gravado em campos separados "(inferida)", sem sobrescrever o dado original, e alimenta os gráficos "Grande área" e "Área temática" do painel e a API JSON. Cerca de metade das ações não tem esses campos no SRC (110 de 207 sem grande área; 104 de 207 sem área temática).

O CI semanal reconstrói tudo do zero a cada execução e nada persiste entre semanas: a coleta reescreve integralmente os arquivos de cada ação. Com o provedor de inferência atual exigindo plano pago para uso por API, desde 2026-09-06 o painel publicado passou a ter 0 categorias inferidas (antes, cerca de 85 de grande área e 65 de área temática). Há inferências antigas recuperáveis do histórico do repositório (169 ações no commit `6240c302`, de 2026-08-30).

## Clarifications

### Session 2026-12-09 (revisão pós-avaliação)

- Q: Vale manter o modelo aberto no CI depois da avaliação? → A: Não. Remover a inferência do CI; manter o modelo local como ferramenta opcional do mantenedor (FR-009 revisado).
- Q: Os campos vazios devem ser inferidos em todas as naturezas (ex.: área temática em ações de Ensino)? → A: Sim. Decisão do mantenedor: preencher todo campo vazio sempre que for possível inferir (resposta válida com confiança ≥ `--min-conf`), sem restrição por natureza. Os rótulos oficiais inconsistentes são listados em `auditoria-rotulos-oficiais-2026-12-09.csv`; os campos do SRC não são alterados (FR-004).

### Session 2026-12-09

- Q: O CI deve continuar chamando serviço externo de inferência? → A: Não. O CI não pode depender de nenhuma API externa que possa se tornar paga; só mantém inferência se for feita por modelo de pesos abertos executado dentro do próprio runner, sem API externa. Caso contrário, a etapa é removida do CI.
- Q: Como evitar perder as categorias a cada semana? → A: As categorias já inferidas são guardadas de forma versionada e reaplicadas a cada execução; só ações sem categoria são enviadas a qualquer modelo.
- Q: Qual o fallback local? → A: Em execução fora do CI, tentar o provedor atual e, em erro de acesso/cota/pagamento/rede persistente, usar modelo local com licença permissiva sem restrições de uso (ex.: Apache-2.0 ou MIT). Licenças com restrições de uso (Llama Community, Gemma Terms, "research only") não são aceitáveis.
- Q: O CI semanal deve inferir as ações novas com modelo de pesos abertos rodando dentro do runner do GitHub, ou a inferência deve sair do CI? → A: Inferir no CI com modelo de pesos abertos Apache-2.0/MIT, em versão fixada (~4B parâmetros, quantização de 4 bits), via runtime local (Ollama ou llama.cpp), em passo não bloqueante com timeout, executado só quando há candidatas; o CI commita o arquivo de categorias persistidas. A dependência do download dos pesos (Hugging Face) é mitigada fixando a revisão, com espelho opcional em release do próprio repositório.
- Q: Como as categorias inferidas localmente chegam ao repositório usado pelo CI? → A: O `scripts/atualizar.sh` inclui o arquivo de categorias persistidas no commit+push que já faz.
- Q: Na execução local, se a inferência falhar totalmente, o script deve seguir publicando ou abortar? → A: `src-etl-enrich` sai com código de erro distinto em falha total; o script registra aviso alto e segue publicando com as categorias persistidas.
- Q: Quando título ou resumo de uma ação mudam após a inferência, o sistema detecta automaticamente? → A: Guarda um hash (SHA-256) de título+resumo e apenas sinaliza a divergência no relatório; a reinferência é feita via FR-020.
- Q: Ações que o modelo não consegue categorizar (INDEFINIDO ou confiança abaixo do mínimo) são reenviadas toda semana? → A: Não. A tentativa negativa é registrada (status, modelo, data, confiança), nunca publicada, e só é reenviada por reinferência forçada (FR-020).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Categorias inferidas sobrevivem entre as execuções semanais (Priority: P1)

O mantenedor do painel quer que as categorias já inferidas (grande área e área temática) sejam guardadas e reaplicadas automaticamente a cada execução semanal, de modo que o painel volte a exibir as categorias sem depender de nova inferência. Só ações novas, ou nunca tentadas, ficam candidatas a inferência.

**Why this priority**: Resolve o problema de maior impacto: o painel perdeu todas as categorias inferidas e continuará sem elas enquanto nada persistir. Entrega valor sozinha, mesmo sem nenhum modelo disponível.

**Independent Test**: Com um arquivo de categorias persistidas contendo N ações, rodar o pipeline completo sem acesso a qualquer modelo e confirmar que o painel e a API exibem as N categorias inferidas, que ações não cobertas ficam sem categoria e que nenhuma chamada de inferência foi feita.

**Acceptance Scenarios**:

1. **Given** categorias persistidas para ações já inferidas, **When** o pipeline semanal roda, **Then** cada ação coberta recebe seus campos "(inferida)" idênticos aos persistidos, sem nova inferência, após a coleta e antes da consolidação.
2. **Given** uma ação nova sem registro nas categorias persistidas, **When** o pipeline roda, **Then** ela fica sem categoria inferida e é a única candidata a inferência.
3. **Given** uma ação cujo campo já veio preenchido pelo SRC, **When** as categorias persistidas são reaplicadas, **Then** o dado do SRC prevalece e o campo "(inferida)" não é aplicado para ele.
4. **Given** que o histórico do repositório contém inferências antigas, **When** a carga inicial é feita, **Then** as categorias recuperáveis (169 ações no commit `6240c302`) passam a constar no arquivo de categorias persistidas com origem "histórica".
5. **Given** uma categoria persistida cujo processo não confere com o da ação de mesmo acao_id, **When** a reaplicação roda, **Then** ela não é aplicada e a divergência é sinalizada.

---

### User Story 2 - CI semanal estável, sem depender de API paga (Priority: P1)

O mantenedor quer que a atualização semanal automática conclua com sucesso e publique o painel sem exigir chave ou conta de serviço de inferência, e sem risco de uma API gratuita virar paga e quebrar ou degradar silenciosamente o processo. Ações novas são inferidas no próprio runner por um modelo de pesos abertos, sem API externa.

**Why this priority**: O CI hoje fica verde sem enriquecer nada e sua coleta quebra se a chave for removida. Sem corrigir isso, a persistência (US1) não opera de forma confiável.

**Independent Test**: Rodar o fluxo do CI em ambiente sem nenhuma chave de inferência e sem acesso a APIs de inferência de terceiros, e confirmar que consolida, exporta e publica normalmente, reaplicando as categorias persistidas; repetir com o modelo aberto indisponível e confirmar que a publicação ocorre mesmo assim.

**Acceptance Scenarios**:

1. **Given** um ambiente sem chave de inferência, **When** o CI semanal roda, **Then** a coleta, a consolidação e a publicação concluem sem erro e sem chamar API externa de inferência.
2. **Given** ações candidatas no CI, **When** a inferência no runner roda, **Then** elas são classificadas pelo modelo aberto fixado, persistidas com origem "ci-modelo-aberto" e o arquivo de categorias persistidas é commitado junto com a publicação.
3. **Given** nenhuma ação candidata, **When** o CI roda, **Then** o modelo não é baixado nem executado.
4. **Given** falha, timeout ou indisponibilidade do modelo aberto no CI, **When** a execução termina, **Then** as ações candidatas são publicadas sem categoria, a execução sinaliza a falha (aviso e contagem) e a publicação não é bloqueada.
5. **Given** que o mantenedor consulta a documentação, **When** lê sobre o enriquecimento, **Then** fica explícito como o CI infere (modelo, licença, versão fixada), como a inferência local chega ao repositório e que nenhuma API externa paga é usada no CI.

---

### User Story 3 - Fallback para modelo local quando a API falha, fora do CI (Priority: P2)

Ao rodar localmente, o mantenedor quer que a inferência tente o provedor atual e, se ele falhar por falta de conta paga, acesso negado, cota ou falha persistente de rede, use automaticamente um modelo local de licença permissiva, sem intervenção manual. O modelo local pode ser o mesmo modelo aberto usado no CI.

**Why this priority**: Permite categorizar ações novas sem custo e sem depender de terceiros, mas só é necessário quando há ações novas; a persistência (US1) já cobre o grosso do valor.

**Independent Test**: Simular erro de pagamento/acesso no provedor atual e confirmar que ações candidatas são classificadas pelo modelo local, com o modelo e a origem registrados nos metadados; sem erro, o provedor atual é usado.

**Acceptance Scenarios**:

1. **Given** execução local e provedor retornando erro de pagamento, acesso ou cota, **When** a inferência roda, **Then** o sistema passa ao modelo local sem novas tentativas no provedor e conclui a classificação das ações candidatas.
2. **Given** provedor operando normalmente, **When** a inferência roda localmente, **Then** o provedor atual é usado e o modelo local não é acionado.
3. **Given** ausência de chave do provedor, **When** a inferência roda localmente, **Then** o sistema segue direto ao modelo local, sem abortar o pipeline.
4. **Given** modelo local indisponível (não instalado ou sem recursos) e provedor falhando, **When** a inferência termina, **Then** o comando de enriquecimento sai com código de erro distinto informando o motivo, o script de atualização local registra aviso alto e segue consolidando e publicando com as categorias persistidas, sem corromper nada.
5. **Given** inferências locais novas, **When** o script de atualização local publica, **Then** o arquivo de categorias persistidas entra no mesmo commit+push dos dados publicados.

---

### User Story 4 - Inferência confiável, sem reprocessar e com falhas visíveis (Priority: P2)

O mantenedor quer que a inferência seja segura: respeite o limite de ações por execução, não reenvie ações já tentadas, falhe de forma visível quando nada puder ser inferido e registre de onde veio cada categoria.

**Why this priority**: Evita gasto inútil de tentativas e o falso sucesso atual (execução verde sem nenhum enriquecimento).

**Independent Test**: Executar a inferência com limite N e provedor falhando e confirmar que no máximo N ações são tentadas; executar com falha total e confirmar sinalização de erro; executar duas vezes com uma ação que resulta em INDEFINIDO e confirmar que ela não é reenviada na segunda.

**Acceptance Scenarios**:

1. **Given** um limite de N ações, **When** há erros durante a inferência, **Then** no máximo N ações são tentadas, contando sucessos e falhas.
2. **Given** ao menos uma ação candidata e nenhuma resposta válida de nenhum modelo, **When** a execução local termina, **Then** o comando de enriquecimento sinaliza falha total com código de erro distinto, e não como sucesso.
3. **Given** uma categoria inferida, **When** ela é persistida, **Then** registra modelo, origem, data e confiança, e só é aplicada se atingir a confiança mínima configurada.
4. **Given** uma resposta INDEFINIDO ou abaixo da confiança mínima, **When** ela é persistida, **Then** fica registrada como tentativa negativa (status, modelo, data, confiança), não é publicada e não é reenviada em execuções seguintes, salvo reinferência forçada.
5. **Given** zero ações candidatas, **When** a inferência roda, **Then** a execução é considerada sucesso.

---

### User Story 5 - Privacidade do arquivo de categorias versionado (Priority: P1)

O mantenedor quer que o arquivo de categorias, versionado em repositório público, contenha apenas o necessário para reaplicar as categorias.

**Why this priority**: O repositório é público e a constituição proíbe publicar dados sensíveis.

**Independent Test**: Inspecionar o arquivo e confirmar que só há identificadores da ação (acao_id e processo), hash de conteúdo, categorias e metadados da inferência.

**Acceptance Scenarios**:

1. **Given** o arquivo de categorias persistidas, **When** auditado, **Then** não contém nenhum dado de participantes, título, resumo (em texto) ou credencial.

---

### Edge Cases

- Ação persistida desaparece do SRC: o registro é mantido (não apagado em silêncio) e não é aplicado, até regra de limpeza explícita.
- Ação passa a ter o campo preenchido no SRC: o dado do SRC prevalece; o registro persistido fica obsoleto e é sinalizado no relatório.
- Ação teve título/resumo alterado após a inferência: o hash de título+resumo diverge do persistido; a divergência é sinalizada no relatório, a categoria persistida continua valendo e a reinferência só ocorre via FR-020.
- Processo da ação diverge do processo persistido para o mesmo acao_id: o registro não é aplicado e a divergência é sinalizada.
- Arquivo de categorias persistidas ausente ou vazio: a execução segue sem categorias reaplicadas e avisa.
- Arquivo de categorias persistidas inválido ou corrompido: a execução falha de forma explícita, sem sobrescrever o arquivo.
- Categoria persistida fora das opções válidas das tabelas atuais: não é aplicada nem publicada e é registrada no relatório; a execução do CI não altera o arquivo por esse motivo, e a remoção só ocorre em escrita local explícita.
- Ação já tentada sem sucesso (tentativa negativa registrada): não é reenviada a nenhum modelo, salvo reinferência forçada.
- Modelo aberto do CI indisponível (download falha, cache ausente, timeout): o passo de inferência é não bloqueante; as candidatas ficam sem categoria e a falha é sinalizada.
- Duas execuções concorrentes ou reexecução: o resultado é idempotente e não duplica registros; o CI usa execução não concorrente.
- Repositório local divergente da main remota no momento da publicação local: a publicação local falha de forma explícita, sem perder o arquivo de categorias persistidas local.
- Chave de acesso removida do ambiente local: o pipeline não é interrompido antes de consolidar e exportar.
- Outros usos do provedor atual (temas, sugestões do relatório, resumos de extensionistas): continuam funcionando quando há chave e degradam sem quebrar o pipeline quando não há.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: O sistema MUST guardar, de forma versionada no repositório e em caminho fora dos diretórios de dados não versionados, um arquivo de categorias persistidas com um registro por ação, contendo grande área e área temática inferidas, ou tentativa negativa, com data, modelo, origem e confiança por campo. A confiança MAY ser nula apenas para origem "histórica". A serialização MUST ser estável (ordenada por acao_id) para minimizar diffs e conflitos.
- **FR-002**: O sistema MUST reaplicar as categorias persistidas, a cada execução do pipeline (CI e script de atualização local), aos campos "(inferida)" das ações correspondentes, sem nenhuma chamada a modelo. A reaplicação MUST ocorrer depois da coleta (que reescreve os arquivos das ações) e antes da consolidação.
- **FR-003**: O sistema MUST enviar a qualquer modelo apenas as ações candidatas, por campo: ações sem campo no SRC e sem registro persistido (nem categoria nem tentativa negativa) para aquele campo.
- **FR-004**: O sistema MUST NOT sobrescrever dado preenchido no SRC; categorias inferidas permanecem em campos separados.
- **FR-005**: O sistema MUST permitir carga inicial das inferências antigas recuperáveis do histórico do repositório (commit `6240c302`, 2026-08-30, 169 ações), validando-as contra as opções válidas e registrando-as com origem "histórica", referência ao commit de origem e confiança nula. Registros históricos ficam dispensados da confiança mínima, pois já haviam sido aplicados com o limiar vigente à época.
- **FR-006**: O arquivo de categorias persistidas MUST conter somente acao_id (chave primária), processo (para conferência), hash de título+resumo, categorias e metadados da inferência; MUST NOT conter dados de participantes, título ou resumo em texto, nem credenciais. Um registro cujo processo não confere com o da ação MUST NOT ser aplicado e MUST ser sinalizado.
- **FR-007**: O CI semanal MUST concluir coleta, consolidação, exportação e publicação sem chave de inferência e sem chamar nenhuma API externa de inferência (gratuita ou paga). A chave do provedor atual MUST ser removida da configuração do CI. O CI não faz inferência alguma (FR-009).
- **FR-008**: A ausência de chave do provedor MUST NOT quebrar a execução (no CI nem no script de atualização local), nem interromper o fluxo antes de consolidar e exportar.
- **FR-009** *(revisado em 2026-12-09)*: O CI MUST NOT inferir categorias: nem por API externa, nem por modelo executado no runner. Ele só reaplica as categorias persistidas (FR-003) e publica as ações novas sem categoria até a próxima inferência local (FR-010), que atualiza e commita o arquivo de categorias persistidas. O CI MUST NOT incluir o arquivo de categorias no commit de publicação.

  *Motivo da revisão*: a avaliação com o modelo aberto (46 ações + controle de 20) mostrou que só ~5–12 ações/ano dependem de inferência, com precisão de 43–70% contra as categorias oficiais (limitada pela inconsistência dos próprios rótulos do SRC), o que não justifica baixar ~2,5 GB e executar o runtime no runner a cada semana. A origem "ci-modelo-aberto" permanece no esquema (compatibilidade), mas o CI não a produz.
- **FR-010**: Fora do CI, o sistema MUST tentar o provedor atual e, em erro de acesso, pagamento ou cota, ou em falha persistente de rede, MUST usar automaticamente um modelo local (origem "modelo-local"). A classificação de erros é a seguinte:
  - Erros de autenticação, pagamento ou permissão (401/402/403) e ausência de chave levam ao fallback imediato, sem novas tentativas.
  - Limite de taxa (429), erros 5xx e timeouts MUST ser repetidos com backoff exponencial e limite de tentativas antes do fallback.
  - Após o primeiro fallback, o restante da execução MUST usar o modelo local, sem voltar ao provedor.
- **FR-011**: Todo modelo usado (local ou no CI) MUST ter licença permissiva sem restrições de uso (ex.: Apache-2.0 ou MIT), verificada no cartão do modelo para o tamanho e a variante exatos escolhidos, não pela família (ex.: variantes de uma mesma família podem ter licenças "research"). Licenças com restrições (Llama Community, Gemma Terms, "research only") MUST NOT ser usadas. A licença do modelo e a do runtime MUST ser documentadas.
- **FR-012**: O modelo local MUST rodar na máquina do mantenedor (Linux, 12 núcleos, 14 GB de RAM, sem GPU dedicada) dentro do tempo definido no SC-005.
- **FR-013**: O sistema MUST aplicar a confiança mínima configurada (padrão 0,6) a qualquer modelo (exceto registros de origem "histórica", FR-005) e MUST registrar modelo, origem, data e confiança de cada registro persistido. Resposta INDEFINIDO ou abaixo da confiança mínima MUST ser persistida como tentativa negativa (status, modelo, origem, data, confiança), MUST NOT ser aplicada ou publicada e MUST NOT ser reenviada, salvo reinferência forçada (FR-020).
- **FR-014**: O limite de ações por execução MUST ser respeitado mesmo quando há erros, contando ações tentadas (sucessos, tentativas negativas e erros), não requisições.
- **FR-015**: Falha total de inferência MUST resultar, no comando de enriquecimento, em código de saída de erro distinto, não em sucesso. Falha total significa ao menos uma candidata e nenhuma resposta válida de nenhum modelo. Uma resposta válida abaixo da confiança mínima conta como tentativa concluída, e zero candidatas é sucesso. O script de atualização local MUST tratar esse código como aviso alto e seguir consolidando, exportando e publicando com as categorias persistidas. O CI não infere (FR-009).
- **FR-016**: O sistema MUST relatar, a cada execução:
  - quantas categorias vieram da persistência;
  - quantas foram inferidas agora, por origem;
  - quantas tentativas negativas foram registradas;
  - quantas ações permanecem sem categoria;
  - quantos registros estão obsoletos ou divergentes (SRC preenchido, processo divergente, hash de título+resumo divergente, categoria fora das opções vigentes).
- **FR-017**: O sistema MUST NOT aplicar e MUST registrar categorias persistidas inválidas (fora das opções vigentes) e MUST falhar de forma explícita se o arquivo de categorias persistidas estiver corrompido, sem sobrescrevê-lo. Arquivo ausente ou vazio MUST gerar aviso e permitir seguir sem reaplicação.
- **FR-018**: A leitura de configuração do ambiente local no enriquecimento MUST tratar corretamente valores com aspas e o caractere `#`, de forma consistente com a leitura de credenciais já existente, sem alterar o comportamento de ausência de chave esperado pelos demais usos do provedor (FR-019).
- **FR-019**: Os demais usos do provedor atual (temas, sugestões do relatório, resumos de extensionistas) MUST continuar funcionando com chave e degradar sem quebrar o pipeline quando não houver chave.
- **FR-020**: O sistema MUST permitir ao mantenedor forçar a reinferência de ações específicas, substituindo a categoria persistida ou a tentativa negativa.
- **FR-021**: A atualização das categorias persistidas MUST ser idempotente: reexecuções não duplicam nem alteram registros inalterados.
- **FR-022**: O script de atualização local MUST incluir o arquivo de categorias persistidas no mesmo commit+push que já faz para os dados publicados. Se o repositório local estiver divergente da main remota, a publicação MUST falhar de forma explícita, preservando o arquivo local.
- **FR-023**: Os textos do painel e do relatório que descrevem as categorias inferidas MUST ser neutros quanto à origem ou citar as origens reais (histórica, provedor atual, modelo local, modelo aberto no CI), sem atribuir todas as inferências a um único provedor.
- **FR-024**: O sistema MUST guardar, por registro, um hash de título+resumo calculado no momento da inferência e, a cada execução, MUST sinalizar no relatório os registros cujo hash diverge do conteúdo atual da ação, sem reinferir nem alterar a categoria automaticamente.

### Key Entities

- **Categoria persistida** (registro): identificado por acao_id (chave primária), com processo (conferência), hash de título+resumo, e por campo (grande área, área temática) a categoria inferida ou o status de tentativa negativa, mais metadados: modelo (identificador exato), origem, data e confiança (nula só para origem "histórica"). Sem dados pessoais.
- **Arquivo de categorias persistidas**: artefato versionado no repositório público que contém todos os registros de categoria persistida, com serialização estável.
- **Origem**: um de {"histórica", "provedor-atual", "modelo-local", "ci-modelo-aberto"}; o modelo é registrado à parte com seu identificador e revisão.
- **Tentativa negativa**: resultado INDEFINIDO ou abaixo da confiança mínima; persistido, nunca publicado, não reenviado sem reinferência forçada.
- **Ação**: unidade de extensão do SRC; possui campos originais (que prevalecem) e campos "(inferida)".
- **Opções válidas**: conjunto fechado de categorias (9 grandes áreas CNPq e 8 áreas temáticas de extensão) que valida qualquer categoria aplicada ou persistida.
- **Provedor de inferência**: provedor atual (uso local, com chave), modelo local de licença permissiva (fallback local) ou modelo aberto no runner do CI; os dois últimos MAY ser o mesmo modelo.
- **Relatório de execução**: contagens de categorias reaplicadas, inferidas por origem, tentativas negativas, ações sem categoria e registros obsoletos ou divergentes.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Após a carga inicial, o painel exibe categorias inferidas para pelo menos 169 ações (contra 0 hoje) e esse número não decresce entre execuções semanais.
- **SC-002**: 100% das execuções semanais do CI com arquivo de categorias persistidas válido concluem a publicação com sucesso em ambiente sem chave de inferência, com zero chamadas a API externa de inferência, inclusive quando o modelo aberto do CI falha.
- **SC-003**: Em execução completa, apenas ações candidatas são enviadas a modelos: zero reenvios de ações já categorizadas ou com tentativa negativa registrada (salvo reinferência forçada).
- **SC-004**: Com o provedor atual falhando, 100% das ações candidatas elegíveis em execução local são tentadas pelo modelo local, sem intervenção manual.
- **SC-005**: Inferir as ações novas de uma semana típica (até 20 ações) por modelo local leva menos de 15 minutos na máquina de referência; no runner do CI, o passo de inferência (incluindo download do modelo) respeita o timeout configurado e, com até 5 candidatas, leva menos de 15 minutos.
- **SC-006**: Com limite de N ações e provedor falhando, no máximo N ações são tentadas em 100% das execuções.
- **SC-007**: Auditoria do arquivo versionado encontra 0 campos de dados pessoais, 0 títulos/resumos em texto e 0 credenciais.
- **SC-008**: Uma ação cuja categoria foi persistida mostra exatamente o mesmo valor em todas as execuções subsequentes (estabilidade de 100%), salvo reinferência forçada.
- **SC-009**: Em semanas com zero ações candidatas, o CI não baixa nem executa o modelo aberto.

## Assumptions

- O repositório continua público; o arquivo de categorias persistidas segue as restrições de privacidade (FR-006).
- As inferências antigas do histórico (169 ações) não têm confiança/modelo registrados; são migradas com origem "histórica", confiança nula e referência ao commit `6240c302`.
- Execução local do mantenedor (Linux x86_64, 12 núcleos, 14 GB de RAM, sem GPU) é o ambiente de referência para o modelo local; nenhum runtime de modelo local está instalado hoje, e instalá-lo é pré-requisito operacional.
- Runner do CI é o GitHub-hosted padrão de repositório público (4 vCPU, 16 GB de RAM, 14 GB de SSD), gratuito e sem limite de minutos para repositórios públicos; um modelo de ~4B em 4 bits (~2,5 GB) cabe nesses recursos.
- A restrição do usuário é "nenhuma API externa que possa virar paga". O download dos pesos abertos de um repositório público de modelos (Hugging Face) não é uma API de inferência. Ainda assim é dependência de terceiro, mitigada fixando a revisão dos pesos e, opcionalmente, espelhando-os em release do próprio repositório. O cache de dependências do CI expira após 7 dias sem acesso, então com execução semanal o download é tratado como caminho normal, não como exceção.
- Modelos pequenos têm qualidade inferior e confiança autodeclarada pouco calibrada; a confiança mínima e o registro de origem mitigam, e a reinferência forçada (FR-020) permite corrigir casos pontuais.
- Os dados do SRC permanecem a fonte primária e prevalecem sobre qualquer inferência.
- Fora do escopo: alterar a lista de categorias, reclassificar ações já categorizadas e redesenhar o painel (ajustes de texto do FR-023 não são redesenho).
