# SPEC 04 — Perfil Motorola conservador
Status: Pendente | Dependência: 03

## Requisitos
- Alvo presumido Motorola One Fusion, Android 10/API 29; não confundir com G8 Plus. A confirmação do modelo e build será feita em homologação, sem enviar identificadores para GitHub. Se diferente, não aplicar perfil específico automaticamente.
- Implementar inventário somente leitura, por usuário, com pacote, estado, origem quando disponível, papel e descrição/fonte. Classificar como protegido, candidato a desativação, opcional ou desconhecido. Não adicionar nomes não constatados em aparelho ou fonte confiável; usar fixtures sintéticas no Git.
- Auditar `generic.txt` e `motorola.txt`. Candidatos existentes `com.motorola.demo`, `com.motorola.ccc.notification`, `com.glance.internet` e stubs Facebook exigem confirmação de existência e função no firmware. Notificações promocionais podem compartilhar serviços úteis; não assumir inocuidade. Preservar `com.motorola.ccc.ota` e componentes de segurança. Apps de usuário e todos os desconhecidos ficam mantidos por padrão.
- Proteger o gerenciador de carga (identificar pacote no aparelho), app/serviço de execução, Bluetooth/BLE, rede, carregamento, notificações, energia e demais funções usadas. Não alterar permissões, otimização de bateria ou configurações de carga. Plano deve mostrar justificativa e permitir exclusão de qualquer candidato.
- Aplicar em pequenos lotes somente após revisão humana; a execução física não faz parte desta SPEC.

## Aceitação
Testes de filtro por modelo, versão, pacotes presentes/ausentes, app de carga, serviços OTA, desconhecidos, recusa de remoção, perfil genérico e lote conservador. Entregar modelo de relatório de inventário sem dados reais.
