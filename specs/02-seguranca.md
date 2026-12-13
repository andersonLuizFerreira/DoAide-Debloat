# SPEC 02 — Proteção e aplicação fail-closed
Status: Correção legada entregue para verificação (rodada histórica 7) | Dependência: 01

## Requisitos
- Política conservadora centralizada aplicada em `plan`, `apply`, `check --fix` e demais caminhos de mutação do fork. Desabilitar fluxo de desinstalação de usuário e impedir `--broad` no fluxo Motorola. Modos parent/xray fora do escopo e sem uso automático; impedir modos de modificação alternativos de contornar política.
- Reforçar `never-disable` para serviços fundamentais, incluindo OTA, proteção/contas, backup, localização de aparelho perdido, BLE, permissões, notificações, energia e o app de carga quando identificado. Não inventar nomes; usar fontes e inventário. Bloquear classificações Expert/Unsafe e dependências essenciais; desconhecido fica para investigação sem alteração. `--keep` prevalece inclusive sobre `--remove` conflitante.
- Exigir hash de aparelho válido e obrigatório (não aceitar vazio), esquema e versão de plano, identidade do firmware, conjunto elegível e revalidação do estado imediatamente antes de escrever; `check --fix` deve validar aparelho e política. Validar estritamente identificadores em JSON e argumentos ADB; não executar conteúdo arbitrário, inclusive em restore. Recusar estado essencial indeterminado, planos adulterados, perfis incongruentes ou dependências desconhecidas no fluxo conservador. Não afirmar que hash simples autentica um plano.
- Mostrar plano e pedir autorização explícita; dry-run não escreve no telefone. Não confiar somente na saída textual de sucesso: conferir estado real. Permitir cancelamento seguro. Verificar que o aparelho permanece acessível e funções básicas continuam presentes; teste físico separado.

## Aceitação
Testes para pacote protegido, plano/record de outro dispositivo, hash ausente, injeção de caracteres, firmware divergente, conflito keep/remove, dependência, erro de leitura, `check --fix`, tentativa de desinstalação e dry-run. Nenhum comando de alteração quando condição de segurança falhar. Documentar limites e políticas.

## Evidências — rodada 2

- Plano serializado agora declara esquema/versão, hash não vazio do aparelho,
  identidade de firmware e hash do conjunto elegível. `apply` revalida todos
  eles imediatamente antes de qualquer escrita; isto é uma verificação de
  integridade, não autenticação do plano.
- O fluxo conservador recusa `--allow-uninstall`, valida nomes de pacote antes
  de montar comandos ADB e também valida-os ao restaurar ou corrigir drift.
  `check --fix` exige proteção essencial completa e o mesmo aparelho do record.
- Para Motorola, `plan --broad` é recusado. `--keep` prevalece quando também
  aparece em `--remove`; entradas UAD marcadas `Expert` ou `Unsafe` são
  recusadas.
- Testes offline executados em Windows, sem aparelho/ADB real:
  `python -m unittest discover -s tests -v` (108 testes),
  `python tools/validate_lists.py`,
  `python -m py_compile tools/debloat.py tools/parent.py tools/xray.py` e
  `git diff --check`, todos aprovados.
- A seleção do plano passa a guardar apenas os parâmetros revisados (`keep`,
  `remove` e `broad`) e é reconstruída localmente, contra inventário e perfis
  atuais, antes de qualquer escrita. Alterações de itens, perfil/OEM, exclusões
  ou dependências habilitadas recusam o lote inteiro. Seleção ampla depende de
  dados locais; nunca baixa uma lista durante `apply`.
- Após a confirmação, `apply` consulta novamente aparelho, firmware, inventário
  e proteções; cada resposta de desativação é conferida no estado real. Uma
  divergência interrompe o restante do lote. `check --fix` agora requer
  consentimento explícito e reavalia a elegibilidade local.
- Records agora têm estrutura/versionamento e hash de aparelho obrigatórios;
  restore e backup recusam vínculo ausente, diferente ou campos de pacote
  inválidos antes de escrever. O caminho de desativação no modo `parent` é
  recusado para não contornar o fluxo de plano conservador.
- Limites: `never-disable` permanece deliberadamente baseado em lista e leitura
  ao vivo, sem inferência por nome de fabricante; homologação física continua
  separada e não foi realizada.

## Evidências — rodada 3

- A aplicação agora lê o estado real após toda tentativa de desativação. Caso
  uma mudança seja confirmada mas a verificação das funções essenciais falhe,
  ela continua registrada como recuperável, o lote para e o CLI restaura as
  mudanças confirmadas; resposta textual favorável sem alteração real falha.
- `check --fix` reconfere o aparelho após cada ação e interrompe na primeira
  divergência. A seleção conservadora usa os metadados UAD apenas do cache
  local quando disponíveis e não permite que `--remove` transforme pacote
  instalado, porém não classificado no perfil local, em candidato.
- No fluxo Motorola, mutações de permissões, acessibilidade e notificações do
  modo `parent` também são recusadas para não criar caminho alternativo ao
  plano revisado. Não há acesso a aparelho físico.
- Testes offline executados em Windows, somente com ADB simulado:
  `python -m unittest discover -s tests -v` (110 testes),
  `python tools/validate_lists.py`,
  `python -m py_compile tools/debloat.py tools/parent.py tools/xray.py` e
  `git diff --check`.

## Evidências — rodada 4

- O record separa alteração observada de divergência de verificação. Em
  `apply`, tanto o falso sucesso (pacote continua habilitado) quanto a recusa
  textual com alteração real interrompem o lote e retornam falha; alterações
  observadas ou de estado desconhecido permanecem candidatas à recuperação. A
  restauração relê o estado do pacote após cada tentativa de reativação.
- No perfil Motorola, uma seleção só é construída se cada alvo tiver metadados
  locais explícitos e estruturados de dependências e de dependentes. Cache
  ausente, truncado ou sem esses campos recusa o plano; ausência não é tratada
  como lista vazia. Não há download durante `apply` ou `check --fix`.
- `parent apply` e `parent finish` recusam o perfil Motorola antes de criar
  record/backup ou escrever permissões, fontes desconhecidas, acessibilidade,
  notificações ou configurações de depuração.
- Testes offline executados em Windows, somente com ADB simulado:
  `python -m unittest discover -s tests -v` (115 testes),
  `python tools/validate_lists.py`,
  `python -m py_compile tools/debloat.py tools/parent.py tools/xray.py` e
  `git diff --check`. Homologação física não foi realizada.

## Evidências — rodada 5

- `check --fix` agora verifica dependências contra o subconjunto efetivo de
  drift, não contra todos os itens do plano. Portanto não desabilita uma
  dependência se o dependente continuará habilitado. A aplicação e o plano
  usam a mesma checagem de dependentes habilitados.
- Para Motorola, a evidência UAD local deve ter classificação não vazia e
  reconhecida, campos explícitos de dependências/dependentes e somente
  identificadores de pacote válidos. Cache truncado, classificação ausente ou
  metadado inválido falham antes de escrever. A lista `never-disable` continua
  a camada local adicional, baseada em papéis lidos ao vivo e em componentes
  fundamentais documentados pelo Android (papéis:
  <https://developer.android.com/reference/android/app/role/RoleManager>,
  permissões: <https://source.android.com/docs/core/permissions>); não se
  deduzem pacotes Motorola por marca.
- `parent restore` exige vínculo válido ao aparelho e recusa qualquer mutação
  quando fabricante/marca forem inconclusivos, além do bloqueio Motorola. A
  recuperação de record ou backup relê o inventário: pacote ausente ou ainda
  desabilitado é falha, mesmo que o comando tenha exibido sucesso.
- Testes offline executados em Windows, somente com ADB simulado:
  `python -m unittest discover -s tests -v` (119 testes),
  `python tools/validate_lists.py`,
  `python -m py_compile tools/debloat.py tools/parent.py tools/xray.py` e
  `git diff --check`, todos aprovados. Homologação física não foi realizada.

## Evidências — rodada 6

- A ordem do lote agora é topológica: dependentes são desativados antes de suas
  dependências. Ciclos são recusados, e uma recusa do dependente bloqueia a
  dependência ainda habilitada. A mesma ordem é usada para `check --fix`.
- Registros de parent validam o estado anterior por tipo. Componentes válidos
  de acessibilidade/listener, inclusive `/`, `:` e `$`, continuam restauráveis;
  argumentos de pacote, permissão e configurações mantêm validação estrita.
- Após rollback de `apply`, o resultado é distinguido entre recuperação
  comprovada e recuperação incompleta/desconhecida, incluindo releitura das
  funções essenciais. A lista local `never-disable` reforça componentes Android
  de atualização, inicialização, backup e autenticação Google sem inferir
  pacotes por marca.
- Homologação física não foi realizada.

  Validação da rodada 6 em Windows, apenas ADB simulado:
  `python -m unittest discover -s tests -v` (121 testes),
  `python tools/validate_lists.py`,
  `python -m py_compile tools/debloat.py tools/parent.py tools/xray.py` e
  `git diff --check`, todos aprovados.

## Evidências — rodada 7

- Antes de cada `pm disable-user`, `apply` agora reconstrói a elegibilidade do
  alvo a partir da leitura imediatamente anterior à escrita: vínculo, papéis
  essenciais, proteção, inventário e metadados locais são rechecados. Em
  `check --fix`, a mesma releitura é feita para cada item de drift; uma dúvida
  ou mudança de proteção interrompe o lote antes do próximo comando.
- O parser de records parent aceita histórico legítimo de listeners que mistura
  entrada de pacote e componente, e estados anteriores vazios de ações puladas.
  Os argumentos que podem ser enviados ao ADB permanecem estritamente
  validados; registros adulterados continuam recusados antes de escrita.
- Testes de regressão cobrem leitura essencial inconclusiva imediatamente antes
  da escrita e serialização de record parent com listener misto e ação pulada.
  Homologação física não foi realizada.

## Correção legada V2 — PR #2, parecer 7677950046

- Interrupção antes do segundo comando (launcher ou leitura essencial inconclusiva)
  e erro na leitura final preservam o registro. A recuperação automática confere
  vínculo, firmware e proteções antes de cada reversão. Se inconclusiva, indica
  recuperação pendente com caminho do registro. Outro aparelho não recebe escritas.
- Apply e check --fix recusam perda de fabricante e marca Motorola e mudança de
  perfil. Os testes preservam serial, firmware e inventário e cobrem leitura
  essencial incompleta e recusa do dependente sem desativar a dependência.
- Parent restaura o JSON gravado com ação pulada e histórico misto. Argumento
  inválido e registro estrangeiro resultam em zero escritas.
- Windows, ADB simulado, sem aparelho físico. Passaram
  `python -m unittest discover -s tests -v` (127 testes),
  `python tools/validate_lists.py` offline, `python -m compileall -q tools tests`
  e `git diff --check`. CI remoto e homologação física não comprovados.
