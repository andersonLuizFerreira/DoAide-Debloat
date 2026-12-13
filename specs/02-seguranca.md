# SPEC 02 — Proteção e aplicação fail-closed
Status: Pendente | Dependência: 01

## Requisitos
- Política conservadora centralizada aplicada em `plan`, `apply`, `check --fix` e demais caminhos de mutação do fork. Desabilitar fluxo de desinstalação de usuário e impedir `--broad` no fluxo Motorola. Modos parent/xray fora do escopo e sem uso automático; impedir modos de modificação alternativos de contornar política.
- Reforçar `never-disable` para serviços fundamentais, incluindo OTA, proteção/contas, backup, localização de aparelho perdido, BLE, permissões, notificações, energia e o app de carga quando identificado. Não inventar nomes; usar fontes e inventário. Bloquear classificações Expert/Unsafe e dependências essenciais; desconhecido fica para investigação sem alteração. `--keep` prevalece inclusive sobre `--remove` conflitante.
- Exigir hash de aparelho válido e obrigatório (não aceitar vazio), esquema e versão de plano, identidade do firmware, conjunto elegível e revalidação do estado imediatamente antes de escrever; `check --fix` deve validar aparelho e política. Validar estritamente identificadores em JSON e argumentos ADB; não executar conteúdo arbitrário, inclusive em restore. Recusar estado essencial indeterminado, planos adulterados, perfis incongruentes ou dependências desconhecidas no fluxo conservador. Não afirmar que hash simples autentica um plano.
- Mostrar plano e pedir autorização explícita; dry-run não escreve no telefone. Não confiar somente na saída textual de sucesso: conferir estado real. Permitir cancelamento seguro. Verificar que o aparelho permanece acessível e funções básicas continuam presentes; teste físico separado.

## Aceitação
Testes para pacote protegido, plano/record de outro dispositivo, hash ausente, injeção de caracteres, firmware divergente, conflito keep/remove, dependência, erro de leitura, `check --fix`, tentativa de desinstalação e dry-run. Nenhum comando de alteração quando condição de segurança falhar. Documentar limites e políticas.
